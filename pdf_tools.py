"""Non-destructive PDF operations and local page rendering."""
from __future__ import annotations

import io
import math
from pathlib import Path
import tempfile
import threading
from typing import Callable
from unicodedata import normalize
import zipfile

from studio_runtime import check_cancel
from utils import publish_output_file, reserve_output_path, release_output_path

_render_lock = threading.Lock()  # PDFium's C API is not thread safe
PDF_COMPRESSION_LEVELS = {"Auto": None, "Balanced": (150, 300), "Strong": (96, 200), "Lossless": None}


def parse_pages(value: str, count: int) -> list[int]:
    """One-based inclusive UI ranges to ordered zero-based indices."""
    if not value.strip() or value.strip().lower() == "all":
        return list(range(count))
    result = []
    for part in value.split(","):
        limits = part.strip().split("-")
        if len(limits) > 2 or not all(n.strip().isdigit() for n in limits):
            raise ValueError("Use page numbers and ranges, such as 1,3-5")
        first = int(limits[0])
        last = int(limits[-1])
        if first < 1 or last < first or last > count:
            raise ValueError(f"Page range must be between 1 and {count}")
        for index in range(first - 1, last):
            if index not in result:
                result.append(index)
    return result


def read_pdf(path: Path, password: str | None = None):
    from pypdf import PdfReader
    reader = PdfReader(path)
    if reader.is_encrypted and not reader.decrypt(password or ""):
        raise ValueError("The password is incorrect." if password else
                         "This PDF is password-protected. Enter its password, or unlock it in PDF Tools first.")
    return reader


def render_pdf_page(source: Path | bytes, index: int = 0, scale: float = 1.4, password: str | None = None):
    import pypdfium2 as pdfium
    if not 0.1 <= scale <= 4:
        raise ValueError("Render scale must be between 0.1 and 4")
    with _render_lock:
        with pdfium.PdfDocument(str(source) if isinstance(source, Path) else source, password=password) as document:
            count = len(document)
            if index < 0 or index >= count:
                raise ValueError("Page number is out of range")
            page = document[index]
            try:
                # Bound output allocation for PDFs with oversized page boxes.
                width, height = page.get_size()
                scale = min(scale, 2400 / max(width, height))
                bitmap = page.render(scale=scale)
                try:
                    return bitmap.to_pil().copy(), count
                finally:
                    bitmap.close()
            finally:
                page.close()


def _lossy_blocker(reader, fields, cancel_check):
    catalog = reader.root_object
    form = catalog["/AcroForm"] if "/AcroForm" in catalog else {}
    if fields or (hasattr(form, "get") and (form.get("/Fields") or "/XFA" in form)):
        return "interactive form fields"
    names = catalog["/Names"] if "/Names" in catalog else {}
    if not hasattr(names, "get"):
        names = {}
    if any(key in catalog for key in ("/AF", "/OCProperties", "/Collection")) or "/EmbeddedFiles" in names:
        return "attachments or layers"
    if any(key in catalog for key in ("/StructTreeRoot", "/Outlines", "/PageLabels", "/Dests", "/OpenAction", "/AA")) or any(
        key in names for key in ("/Dests", "/JavaScript")
    ):
        return "accessibility tags, bookmarks, or document actions"
    for page in reader.pages:
        check_cancel(cancel_check)
        if ("/Annots" in page and page["/Annots"]) or "/AF" in page or "/AA" in page:
            return "links, comments, or other annotations"
    return None


def has_large_pdf_image(pages, cancel_check, *, minimum_pixels=1_000_000):
    """Find sizeable image objects without decoding image data."""
    seen = set()
    for page in pages:
        pending = [page]
        while pending:
            check_cancel(cancel_check)
            container = pending.pop()
            resources = container.get("/Resources")
            if resources is None or not hasattr(resources.get_object(), "get"):
                continue
            objects = resources.get_object().get("/XObject")
            if objects is None or not hasattr(objects.get_object(), "values"):
                continue
            for ref in objects.get_object().values():
                obj = ref.get_object()
                reference = getattr(obj, "indirect_reference", None)
                key = (reference.idnum, reference.generation) if reference else id(obj)
                if key in seen or not hasattr(obj, "get"):
                    continue
                seen.add(key)
                if obj.get("/Subtype") == "/Form":
                    pending.append(obj)
                elif obj.get("/Subtype") == "/Image":
                    try:
                        if int(obj["/Width"]) * int(obj["/Height"]) >= minimum_pixels:
                            return True
                    except (KeyError, TypeError, ValueError):
                        continue
    return False


def _copy_pdf_bytes(source, temporary, cancel_check):
    with source.open("rb") as original, temporary.open("wb") as copy:
        while chunk := original.read(8 * 1024 * 1024):
            check_cancel(cancel_check)
            copy.write(chunk)


def _write_lossless_pdf(reader, temporary, indices, cancel_check):
    from pypdf import PdfWriter

    writer = PdfWriter(clone_from=reader)
    try:
        for index in indices:
            check_cancel(cancel_check)
            writer.pages[index].compress_content_streams()
        writer.write(temporary)
    finally:
        writer.close()


def _check_pdf_rewrite(original, rewritten, cancel_check):
    from pypdf import PdfReader

    with rewritten.open("rb") as stream:
        pages = PdfReader(stream).pages
        if len(pages) != len(original.pages):
            raise RuntimeError("The compressed PDF has a different page count.")
        for before, after in zip(original.pages, pages):
            check_cancel(cancel_check)
            boxes = ((before.mediabox, after.mediabox), (before.cropbox, after.cropbox))
            if before.rotation != after.rotation or any(
                not math.isclose(float(old), float(new), abs_tol=0.02)
                for source_box, result_box in boxes for old, new in zip(source_box, result_box)
            ):
                raise RuntimeError("The compressed PDF changed a page size, crop, or rotation.")
            original_text = "".join(normalize("NFKC", before.extract_text()).split())
            if original_text and original_text != "".join(normalize("NFKC", after.extract_text()).split()):
                raise RuntimeError("The compressed PDF changed its searchable text.")


def _compress_pdf(source: Path, temporary: Path, pages: str, level: str,
                  cancel_check: Callable[[], bool] | None) -> tuple[str, str]:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    from print_tools import downsample_pdf, ghostscript_path

    method, reason = level, ""
    with source.open("rb") as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted:
            raise ValueError("Unlock the PDF in Advanced tools before compressing it.")
        catalog = reader.root_object
        fields = reader.get_fields() or {}
        if "/Perms" in catalog or any(field.get("/FT") == "/Sig" and field.get("/V")
                                      for field in fields.values()):
            if level == "Auto":
                _copy_pdf_bytes(source, temporary, cancel_check)
                return "Original copy", "Digital signature kept intact"
            raise ValueError("Compressing this PDF would invalidate its digital signature.")
        indices = parse_pages(pages, len(reader.pages))
        whole_pdf = indices == list(range(len(reader.pages)))
        if level in {"Balanced", "Strong"}:
            if not whole_pdf:
                raise ValueError("Balanced and Strong compress the whole PDF. Choose Lossless to use a page range.")
            blocker = _lossy_blocker(reader, fields, cancel_check)
            if blocker:
                raise ValueError(f"Choose Lossless for a PDF with {blocker}.")
            downsample_pdf(source, temporary, *PDF_COMPRESSION_LEVELS[level], cancel_check=cancel_check)
            _check_pdf_rewrite(reader, temporary, cancel_check)
        else:
            method = "Lossless"
            _write_lossless_pdf(reader, temporary, indices, cancel_check)
            if level == "Auto":
                blocker = _lossy_blocker(reader, fields, cancel_check)
                if blocker:
                    reason = f"Preserved {blocker}"
                elif not whole_pdf or not has_large_pdf_image(reader.pages, cancel_check):
                    reason = "Kept the original image resolution"
                elif not ghostscript_path():
                    reason = "Image downsampling is unavailable on this computer"
                else:
                    candidate = temporary.with_name("balanced.pdf")
                    try:
                        downsample_pdf(source, candidate, *PDF_COMPRESSION_LEVELS["Balanced"], cancel_check=cancel_check)
                        _check_pdf_rewrite(reader, candidate, cancel_check)
                        lossless_size = min(temporary.stat().st_size, source.stat().st_size)
                        if lossless_size - candidate.stat().st_size >= max(16384, 0.05 * lossless_size):
                            candidate.replace(temporary)
                            method, reason = "Balanced", "Reduced large images"
                        else:
                            reason = "Image downsampling offered little extra savings"
                    except (PyPdfError, OSError, RuntimeError, ValueError):
                        reason = "Kept a lossless copy because the image rewrite could not be verified"
    check_cancel(cancel_check)
    if temporary.stat().st_size >= source.stat().st_size:
        _copy_pdf_bytes(source, temporary, cancel_check)
        return "Original copy", reason or "Compression did not reduce the size"
    return method, reason


def process_pdf(sources: list[Path], destination: Path, operation: str = "merge",
                pages: str = "all", rotation: int = 90, overwrite: bool = False,
                cancel_check: Callable[[], bool] | None = None, *, compression: str = "Lossless",
                compression_report: dict[str, str] | None = None) -> Path:
    """Merge, extract, rotate, compress, or export page PNGs as ZIP."""
    if not sources or operation not in {"merge", "extract", "rotate", "compress", "images"}:
        raise ValueError("Choose PDF inputs and a supported operation")
    if operation != "merge" and len(sources) != 1:
        raise ValueError("Select one PDF for this operation")
    expected = ".zip" if operation == "images" else ".pdf"
    if destination.suffix.lower() != expected:
        raise ValueError(f"This operation requires a {expected} output")
    if rotation not in {90, 180, 270}:
        raise ValueError("Rotation must be 90, 180, or 270 degrees")
    if operation == "compress" and compression not in PDF_COMPRESSION_LEVELS:
        raise ValueError("Choose Auto, Balanced, Strong, or Lossless compression")
    if destination.resolve() in {source.resolve() for source in sources}:
        raise ValueError("Choose a new output path to keep your original PDFs")
    from pypdf import PdfWriter
    destination.parent.mkdir(parents=True, exist_ok=True)
    reservations: set[Path] = set()
    output = reserve_output_path(destination, overwrite, reservations)
    try:
        with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".shadow-pdf-") as td:
            temporary = Path(td) / ("result" + expected)
            check_cancel(cancel_check)
            if operation == "images":
                reader = read_pdf(sources[0])
                indices = parse_pages(pages, len(reader.pages))
                with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for index in indices:
                        check_cancel(cancel_check)
                        image, _ = render_pdf_page(sources[0], index, scale=2)
                        try:
                            buffer = io.BytesIO()
                            image.save(buffer, format="PNG")
                            archive.writestr(f"page-{index + 1:04}.png", buffer.getvalue())
                        finally:
                            image.close()
            elif operation == "compress":
                method, reason = _compress_pdf(sources[0], temporary, pages, compression, cancel_check)
            else:
                original = read_pdf(sources[0]) if operation == "rotate" else None
                writer = PdfWriter(clone_from=original) if original is not None else PdfWriter()
                try:
                    if original is not None:
                        for index in parse_pages(pages, len(writer.pages)):
                            check_cancel(cancel_check)
                            writer.pages[index].rotate(rotation)
                    else:
                        for source in sources:
                            check_cancel(cancel_check)
                            reader = read_pdf(source)
                            for index in parse_pages(pages, len(reader.pages)):
                                check_cancel(cancel_check)
                                writer.add_page(reader.pages[index])
                    with temporary.open("wb") as stream:
                        writer.write(stream)
                finally:
                    writer.close()
            check_cancel(cancel_check)
            result = publish_output_file(temporary, output, overwrite, reservations)
            if operation == "compress" and compression_report is not None:
                compression_report.update(method=method, reason=reason)
            return result
    finally:
        release_output_path(output, reservations)
