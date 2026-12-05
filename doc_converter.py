from __future__ import annotations

import html as html_module
import os
from pathlib import Path
import re
import tempfile
from typing import Callable

from office_engine import OFFICE_EXTENSIONS, PDF_IMPORT_FILTERS, office_family, office_targets, render_office
from studio_runtime import StudioCancelled, check_cancel, find_libreoffice

from converter import ConversionResult
from utils import (
    build_destination_filename,
    format_saved_percentage,
    publish_output_file,
    release_output_path,
    reserve_output_path,
)

SUPPORTED_DOCUMENT_EXTENSIONS = OFFICE_EXTENSIONS | {".pdf", ".html", ".htm", ".txt", ".md", ".markdown"}

TARGET_EXT_MAP = {
    "MD": ".md",
    "DOCX": ".docx",
    "PDF": ".pdf",
    "HTML": ".html",
    "TXT": ".txt",
    **{key: f".{key.lower()}" for key in ("DOC", "ODT", "RTF", "PPT", "PPTX", "ODP", "XLS", "XLSX", "ODS", "CSV", "TSV")},
}


def document_targets(source: Path) -> tuple[str, ...]:
    """Return meaningful routes rather than promising every extension pair."""
    family = office_family(source)
    if family:
        return tuple(dict.fromkeys((*office_targets(source), "MD", "TXT", "HTML")))
    if source.suffix.lower() == ".pdf":
        # Layout import for Word/PowerPoint families; detected tables for Excel.
        return ("MD", "DOCX", "ODT", "PPTX", "ODP", "XLSX", "PDF", "HTML", "TXT")
    return ("MD", "DOCX", "PDF", "HTML", "TXT")


def normalize_document_target(value: str) -> str:
    target = value.split(":", 1)[-1].strip().upper()
    if target == "MARKDOWN":
        target = "MD"
    if target not in TARGET_EXT_MAP:
        raise ValueError(f"Unsupported target document format: {value}")
    return target


def _read_text_file(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _docx_to_html(path: Path) -> str:
    import mammoth

    with path.open("rb") as f:
        result = mammoth.convert_to_html(f)
    return result.value


def _pdf_to_markdown(path: Path, cancel_check: Callable[[], bool] | None = None) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    paragraphs = []
    for page in reader.pages:
        text = (page.extract_text() or "").strip()
        if text:
            paragraphs.append(text)
    if not paragraphs:
        # A scan has no text layer; read it with the local OCR engine instead.
        try:
            from ocr_engine import extract_text
            records = extract_text(path, cancel_check=cancel_check)
        except (ImportError, RuntimeError) as exc:
            raise ValueError(f"No extractable text found in this PDF (it may be a scanned image). {exc}")
        paragraphs = [record["text"].strip() for record in records if record["text"].strip()]
        if not paragraphs:
            raise ValueError("No text could be extracted or recognized in this PDF.")
    return "\n\n".join(paragraphs)


def _html_to_markdown(html_text: str) -> str:
    from markdownify import markdownify as html2md

    return html2md(html_text, heading_style="ATX").strip() + "\n"


def to_markdown(source_path: Path, cancel_check: Callable[[], bool] | None = None) -> str:
    """Extract the contents of a supported document as Markdown text."""
    check_cancel(cancel_check)
    ext = source_path.suffix.lower()
    if ext in (".md", ".markdown", ".txt"):
        return _read_text_file(source_path)
    if ext in (".html", ".htm"):
        return _html_to_markdown(_read_text_file(source_path))
    if ext == ".docx":
        return _html_to_markdown(_docx_to_html(source_path))
    if ext == ".pdf":
        return _pdf_to_markdown(source_path, cancel_check)
    if ext == ".pptx":
        from pptx import Presentation
        sections = []
        for index, slide in enumerate(Presentation(str(source_path)).slides, 1):
            check_cancel(cancel_check)
            text = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    text.append(shape.text)
                elif shape.has_table:
                    text.extend(" | ".join(cell.text for cell in row.cells) for row in shape.table.rows)
            sections.append(f"## Slide {index}\n\n" + "\n\n".join(text))
        return "\n\n".join(sections)
    if ext == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(source_path, read_only=True, data_only=False)
        try:
            sections = []
            for sheet in book.worksheets:
                check_cancel(cancel_check)
                rows = [" | ".join(str(v) if v is not None else "" for v in row)
                        for row in sheet.iter_rows(values_only=True)]
                sections.append(f"## {sheet.title}\n\n" + "\n".join(rows))
            return "\n\n".join(sections)
        finally:
            book.close()
    if ext in {".csv", ".tsv"}:
        return _read_text_file(source_path)
    if ext in OFFICE_EXTENSIONS:
        canonical = {"writer": "DOCX", "presentation": "PPTX", "spreadsheet": "XLSX", "drawing": "PDF"}[office_family(source_path)]
        with tempfile.TemporaryDirectory(prefix="shadow-extract-") as td:
            intermediate = Path(td) / f"content.{canonical.lower()}"
            render_office(source_path, intermediate, canonical, cancel_check)
            return to_markdown(intermediate, cancel_check)
    raise ValueError(f"Unsupported document format: {ext}")


def _markdown_to_html(md_text: str) -> str:
    import markdown as md_lib

    return md_lib.markdown(
        md_text,
        extensions=["extra", "sane_lists", "toc"],
        output_format="html5",
    )


def _markdown_to_txt(md_text: str) -> str:
    """Render Markdown to plain text by stripping the HTML it renders to."""
    html_text = _markdown_to_html(md_text)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html_text, flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(p|div|h[1-6]|li|tr)>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_module.unescape(text)

    cleaned_lines: list[str] = []
    blank_run = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line == "":
            blank_run += 1
            if blank_run > 1:
                continue
        else:
            blank_run = 0
        cleaned_lines.append(line)
    return "\n".join(cleaned_lines).strip() + "\n"


def to_plain_text(source_path: Path, cancel_check: Callable[[], bool] | None = None) -> str:
    """Read a document's text without carrying over Markdown formatting."""
    text = to_markdown(source_path, cancel_check)
    if source_path.suffix.lower() in {".txt", ".csv", ".tsv"}:
        return text
    check_cancel(cancel_check)
    return _markdown_to_txt(text)


def _markdown_to_pdf_bytes(md_text: str) -> bytes:
    import io

    from xhtml2pdf import pisa

    body = _markdown_to_html(md_text)
    wrapped = f"<html><body>{body}</body></html>"
    buf = io.BytesIO()
    status = pisa.CreatePDF(wrapped, dest=buf)
    if status.err:
        raise RuntimeError("Failed to render PDF from Markdown content")
    return buf.getvalue()


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBERED_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_INLINE_SPLIT_RE = re.compile(
    r"(\*\*\*.+?\*\*\*|___.+?___|\*\*.+?\*\*|__.+?__|\*[^*\s].*?\*|_[^_\s].*?_)"
)


def _add_inline_runs(paragraph, text: str) -> None:
    """Apply basic **bold** / *italic* / ***bold italic*** inline formatting to a docx paragraph."""
    for part in _INLINE_SPLIT_RE.split(text):
        if not part:
            continue
        if part.startswith(("***", "___")) and part.endswith(("***", "___")):
            run = paragraph.add_run(part[3:-3])
            run.bold = True
            run.italic = True
        elif part.startswith(("**", "__")) and part.endswith(("**", "__")):
            run = paragraph.add_run(part[2:-2])
            run.bold = True
        elif part.startswith(("*", "_")) and part.endswith(("*", "_")):
            run = paragraph.add_run(part[1:-1])
            run.italic = True
        else:
            paragraph.add_run(part)


def _markdown_to_docx_bytes(md_text: str) -> bytes:
    """Render a practical subset of Markdown (headings, lists, bold/italic, fenced code) to .docx.

    This is a deliberately simple line-based renderer rather than a full
    CommonMark implementation -- it covers what people actually write in
    notes/docs. Anything it doesn't recognize is emitted as a plain
    paragraph, so content is never dropped, just under-formatted.
    """
    import io

    from docx import Document

    doc = Document()
    lines = md_text.splitlines()
    i = 0
    in_code_block = False
    code_lines: list[str] = []

    while i < len(lines):
        line = lines[i]

        if line.strip().startswith("```"):
            if not in_code_block:
                in_code_block = True
                code_lines = []
            else:
                in_code_block = False
                run = doc.add_paragraph().add_run("\n".join(code_lines))
                run.font.name = "Consolas"
            i += 1
            continue

        if in_code_block:
            code_lines.append(line)
            i += 1
            continue

        heading_match = _HEADING_RE.match(line)
        bullet_match = _BULLET_RE.match(line)
        numbered_match = _NUMBERED_RE.match(line)

        if heading_match:
            level = min(len(heading_match.group(1)), 6)
            doc.add_heading(heading_match.group(2).strip(), level=level)
        elif bullet_match:
            _add_inline_runs(doc.add_paragraph(style="List Bullet"), bullet_match.group(1))
        elif numbered_match:
            _add_inline_runs(doc.add_paragraph(style="List Number"), numbered_match.group(1))
        elif line.strip() == "":
            pass
        else:
            _add_inline_runs(doc.add_paragraph(), line.strip())
        i += 1

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def convert_document(
    source_path: Path,
    output_directory: Path,
    target_format: str = "MD",
    overwrite: bool = False,
    reserved_paths: set[Path] | None = None,
    slugify_names: bool = False,
    filename_prefix: str = "",
    filename_suffix: str = "",
    replace_source: bool = False,
    cancel_check: Callable[[], bool] | None = None,
) -> ConversionResult:
    """Convert Office layouts natively; use explicit text extraction for text routes."""
    original_size = None
    output_path: Path | None = None
    try:
        check_cancel(cancel_check)
        ext = source_path.suffix.lower()
        if ext not in SUPPORTED_DOCUMENT_EXTENSIONS:
            raise ValueError("Unsupported document format")
        if not source_path.is_file():
            raise FileNotFoundError("The selected document no longer exists")

        original_size = source_path.stat().st_size
        output_directory.mkdir(parents=True, exist_ok=True)

        fmt = normalize_document_target(target_format)
        if fmt not in document_targets(source_path):
            raise ValueError(f"{ext} cannot be converted to {fmt}. Choose: {', '.join(document_targets(source_path))}")
        dest_ext = TARGET_EXT_MAP[fmt]

        dest_filename = build_destination_filename(
            stem=source_path.stem,
            ext=dest_ext,
            slugify=slugify_names,
            prefix=filename_prefix,
            suffix=filename_suffix,
        )
        proposed = output_directory / dest_filename
        # Never overwrite the input before conversion has safely completed.
        output_path = reserve_output_path(proposed, overwrite and proposed.resolve() != source_path.resolve(), reserved_paths)
        native = fmt in office_targets(source_path) and fmt not in {"TXT", "HTML"}
        # PDF pages keep their layout through the Office engine. Without it,
        # DOCX still works as plain text reflow.
        layout_import = ext == ".pdf" and fmt in PDF_IMPORT_FILTERS and (fmt != "DOCX" or find_libreoffice() is not None)
        pdf_tables = ext == ".pdf" and fmt == "XLSX"
        md_text = "" if native or layout_import or pdf_tables else to_markdown(source_path, cancel_check)

        temp_fd, temp_name = tempfile.mkstemp(suffix=f".tmp{dest_ext}", dir=str(output_directory))
        os.close(temp_fd)
        temporary_path = Path(temp_name)
        try:
            if native or layout_import:
                render_office(source_path, temporary_path, fmt, cancel_check)
            elif pdf_tables:
                from pdf_advanced import extract_tables
                extract_tables(source_path, temporary_path, overwrite=True, cancel_check=cancel_check)
            elif fmt == "MD":
                temporary_path.write_text(md_text, encoding="utf-8")
            elif fmt == "TXT":
                temporary_path.write_text(_markdown_to_txt(md_text), encoding="utf-8")
            elif fmt == "HTML":
                body = _markdown_to_html(md_text)
                temporary_path.write_text(
                    "<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\">"
                    f"<title>{html_module.escape(source_path.stem)}</title></head><body>\n{body}\n</body></html>",
                    encoding="utf-8",
                )
            elif fmt == "DOCX":
                temporary_path.write_bytes(_markdown_to_docx_bytes(md_text))
            elif fmt == "PDF":
                temporary_path.write_bytes(_markdown_to_pdf_bytes(md_text))
            else:
                raise ValueError(f"Unsupported target document format: {target_format}")

            check_cancel(cancel_check)
            output_path = publish_output_file(
                temporary_path,
                output_path,
                overwrite,
                reserved_paths,
            )
        finally:
            if temporary_path.exists():
                temporary_path.unlink(missing_ok=True)

        output_size = output_path.stat().st_size
        if native:
            note = "Layout-preserving Office conversion"
        elif layout_import:
            note = "PDF layout import; text and graphics are placed as on the page — review before editing"
        elif pdf_tables:
            note = "Tables detected in the PDF, one sheet per table; other page content is not included"
        else:
            note = "Text conversion; original page layout and embedded media are not retained"
        if fmt in {"CSV", "TSV"}:
            note += "; delimited export includes the active sheet only"
        if replace_source and source_path.resolve() != output_path.resolve():
            try:
                source_path.unlink()
                note += "; original removed after successful conversion"
            except OSError as exc:
                note += f"; could not remove original: {exc}"
        return ConversionResult(
            source_path,
            output_path,
            original_size,
            output_size,
            format_saved_percentage(original_size, output_size),
            "Completed",
            note=note,
        )
    except StudioCancelled:
        if output_path is not None:
            release_output_path(output_path, reserved_paths)
        return ConversionResult(source_path, None, original_size, None, "-", "Cancelled")
    except Exception as error:
        if output_path is not None and not output_path.exists():
            release_output_path(output_path, reserved_paths)
        return ConversionResult(source_path, None, original_size, None, "-", "Failed", str(error))
