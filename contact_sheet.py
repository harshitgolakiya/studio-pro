"""Lay out a set of images on numbered pages for client review."""
from __future__ import annotations

from io import BytesIO
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

import converter  # noqa: F401  Registers HEIC and the other optional image decoders.
from studio_runtime import StagedOutput, check_cancel, resource_root

DPI = 200
PAGES = {"A4 landscape": (11.69, 8.27), "A4 portrait": (8.27, 11.69),
         "Letter landscape": (11.0, 8.5), "Letter portrait": (8.5, 11.0)}
COLUMNS = ("Auto", "1", "2", "3", "4", "5", "6")
INK, MUTED, LINE, PANEL = "#22222B", "#6B6978", "#DEDBE6", "#F5F4F8"


def _font(size: int, bold: bool = False):
    return ImageFont.truetype(str(resource_root() / "assets" / "fonts" / f"Inter-{'Bold' if bold else 'Regular'}.ttf"), size)


def _fit(draw, text: str, font, width: int) -> str:
    """Shorten the middle of a long name so its number and extension stay visible."""
    if draw.textlength(text, font=font) <= width:
        return text
    for keep in range(len(text) - 1, 1, -1):
        short = text[:(keep + 1) // 2] + "…" + text[-(keep // 2):]
        if draw.textlength(short, font=font) <= width:
            return short
    return "…"


def layout(count: int, size: tuple[int, int], columns: str = "Auto") -> tuple[int, int]:
    """Columns and rows per page. Auto keeps cells near 4:3 and thumbnails readable."""
    width, height = size
    across = int(columns) if columns != "Auto" else min(
        4 if width > height else 3, max(1, math.ceil(math.sqrt(count * width / height * 0.75))))
    return across, max(1, round(height * across / width / 0.85))


def create_contact_sheet(sources: list[Path], output_dir: Path, *, title: str = "", page: str = "A4 landscape",
                         columns: str = "Auto", show_names: bool = True, fmt: str = "PDF",
                         cancel_check=None, progress=None) -> tuple[list[Path], dict]:
    if not sources:
        raise ValueError("Choose images for the contact sheet.")
    page_size = tuple(round(inches * DPI) for inches in PAGES[page])
    width, height = page_size
    margin, gap = round(DPI * 0.45), round(DPI * 0.16)
    header = round(DPI * 0.5) if title.strip() else 0
    footer, caption = round(DPI * 0.25), round(DPI * 0.24)
    area = (width - 2 * margin, height - 2 * margin - header - footer)
    across, down = layout(len(sources), area, columns)
    cell = ((area[0] - gap * (across - 1)) // across, (area[1] - gap * (down - 1)) // down)
    frame = (cell[0], cell[1] - caption)
    per_page = across * down
    total = math.ceil(len(sources) / per_page)
    name_font, title_font = _font(round(DPI * 0.115)), _font(round(DPI * 0.2), True)
    problems = []

    def render(index: int) -> Image.Image:
        sheet = Image.new("RGB", page_size, "white")
        draw = ImageDraw.Draw(sheet)
        if header:
            draw.text((margin, margin), _fit(draw, title.strip(), title_font, area[0]), font=title_font, fill=INK)
        for slot, source in enumerate(sources[index * per_page:(index + 1) * per_page]):
            check_cancel(cancel_check)
            number = index * per_page + slot + 1
            if progress:
                progress(f"Placing image {number} of {len(sources)}…")
            left = margin + slot % across * (cell[0] + gap)
            top = margin + header + slot // across * (cell[1] + gap)
            box = (left, top, left + frame[0] - 1, top + frame[1] - 1)
            draw.rectangle(box, fill=PANEL, outline=LINE, width=2)
            try:
                with Image.open(source) as original:
                    original.draft("RGB", (frame[0] * 2, frame[1] * 2))
                    image = ImageOps.exif_transpose(original).convert("RGBA")
                image = ImageOps.contain(image, (frame[0] - 12, frame[1] - 12), Image.Resampling.LANCZOS)
                sheet.paste(image, (left + (frame[0] - image.width) // 2, top + (frame[1] - image.height) // 2), image)
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
                problems.append({"file": source.name, "error": str(exc)})
                draw.text((left + 14, top + 14), "Could not open this image", font=name_font, fill=MUTED)
            label = f"{number}   {source.name}" if show_names else str(number)
            draw.text((left, top + frame[1] + 8), _fit(draw, label, name_font, cell[0]), font=name_font, fill=INK)
        draw.text((width - margin, height - margin), f"{index + 1} / {total}", font=name_font, fill=MUTED, anchor="rs")
        return sheet

    outputs = []
    if fmt == "PDF":
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen.canvas import Canvas

        points = tuple(inches * 72 for inches in PAGES[page])
        with StagedOutput(output_dir / "contact-sheet.pdf") as stage:
            canvas = Canvas(str(stage.path), pagesize=points)
            canvas.setTitle(title.strip() or "Contact sheet")
            for index in range(total):
                buffer = BytesIO()
                render(index).save(buffer, "JPEG", quality=90, subsampling=0)
                buffer.seek(0)
                canvas.drawImage(ImageReader(buffer), 0, 0, *points)
                canvas.showPage()
            canvas.save()
        outputs.append(stage.output)
    else:
        for index in range(total):
            with StagedOutput(output_dir / (f"contact-sheet-{index + 1:02}.png" if total > 1 else "contact-sheet.png")) as stage:
                render(index).save(stage.path, "PNG", dpi=(DPI, DPI))
            outputs.append(stage.output)
    return outputs, {"images": len(sources) - len(problems), "pages": total, "layout": f"{across} × {down}",
                     **({"could_not_open": problems} if problems else {})}
