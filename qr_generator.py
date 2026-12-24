"""Local QR code creation for the Studio Tools UI."""
from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageColor, ImageOps
import qrcode
from qrcode.constants import ERROR_CORRECT_H, ERROR_CORRECT_M
from qrcode.exceptions import DataOverflowError

BORDER = 4
LOGO_SHARE = 0.2


def wifi_payload(name: str, password: str = "", security: str = "WPA", hidden: bool = False) -> str:
    """The Wi-Fi format phone cameras recognize."""
    if not name.strip():
        raise ValueError("Enter the Wi-Fi network name.")
    if security != "None" and not password:
        raise ValueError("Enter the Wi-Fi password, or set security to None.")

    def escape(value: str) -> str:
        return "".join("\\" + char if char in '\\;,":' else char for char in value)

    kind = "nopass" if security == "None" else security
    return (f"WIFI:T:{kind};S:{escape(name)};" + (f"P:{escape(password)};" if security != "None" else "")
            + ("H:true;" if hidden else "") + ";")


def contact_payload(name: str, *, company: str = "", title: str = "", phone: str = "", email: str = "",
                    website: str = "") -> str:
    """A vCard that phones can save as a contact."""
    if not name.strip():
        raise ValueError("Enter the contact's name.")

    def escape(value: str) -> str:
        value = " ".join(value.split())
        return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")

    first, _, last = name.strip().rpartition(" ")
    if not first:
        first, last = last, ""
    lines = ["BEGIN:VCARD", "VERSION:3.0", f"N:{escape(last)};{escape(first)};;;", f"FN:{escape(name)}"]
    for key, value in (("ORG", company), ("TITLE", title), ("TEL", phone), ("EMAIL", email), ("URL", website)):
        if value.strip():
            lines.append(f"{key}:{escape(value)}")
    return "\r\n".join([*lines, "END:VCARD"])


def _luminance(color: str) -> float:
    channels = [value / 255 for value in ImageColor.getrgb(color)[:3]]
    red, green, blue = (value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def check_colors(color: str, background: str | None) -> None:
    """Scanners need dark squares on a clearly lighter background."""
    try:
        dark, light = _luminance(color), _luminance(background or "#FFFFFF")
    except ValueError as exc:
        raise ValueError("Use colors such as #1A1A1A.") from exc
    if (light + 0.05) / (dark + 0.05) < 4:
        raise ValueError("These colors may not scan. Use a darker code color or a lighter background.")


def _matrix(content: str, logo: bool) -> list[list[bool]]:
    if not content.strip():
        raise ValueError("Enter text or a URL to encode.")
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_H if logo else ERROR_CORRECT_M, box_size=1, border=BORDER)
    qr.add_data(content)
    try:
        qr.make(fit=True)
    except (DataOverflowError, ValueError) as exc:
        raise ValueError("This text is too long for a QR code.") from exc
    return qr.get_matrix()


def _open_logo(path: Path) -> Image.Image:
    try:
        with Image.open(path) as image:
            return ImageOps.exif_transpose(image).convert("RGBA")
    except (OSError, ValueError) as exc:
        raise ValueError("The logo could not be opened. Choose a PNG, JPEG, or WebP image.") from exc


def create_qr_image(content: str, *, pixel_size: int = 1024, color: str = "#000000",
                    background: str | None = "#FFFFFF", logo: Path | None = None) -> Image.Image:
    """Render an exact-size QR image with crisp, whole-pixel modules.

    ``background=None`` makes a transparent image.
    """
    if not 256 <= pixel_size <= 4096:
        raise ValueError("PNG size must be between 256 and 4096 pixels.")
    check_colors(color, background)
    matrix = _matrix(content, logo is not None)
    count = len(matrix)
    scale = pixel_size // count
    if scale < 1:
        raise ValueError("Choose a larger PNG size for this much text.")
    mask = Image.new("L", (count, count))
    mask.putdata([255 if cell else 0 for row in matrix for cell in row])
    mask = mask.resize((count * scale, count * scale), Image.Resampling.NEAREST)
    mode = "RGB" if background else "RGBA"
    image = Image.new(mode, (pixel_size, pixel_size), background or (255, 255, 255, 0))
    offset = (pixel_size - count * scale) // 2
    image.paste(Image.new(mode, mask.size, color), (offset, offset), mask)
    if logo is not None:
        side = round((count - 2 * BORDER) * scale * LOGO_SHARE)
        pad = max(1, scale)
        plate = Image.new("RGBA", (side + 2 * pad, side + 2 * pad), background or "#FFFFFF")
        art = ImageOps.contain(_open_logo(logo), (side, side), Image.Resampling.LANCZOS)
        plate.alpha_composite(art, ((plate.width - art.width) // 2, (plate.height - art.height) // 2))
        corner = (pixel_size - plate.width) // 2
        image.paste(plate.convert(mode), (corner, corner))
    return image


def create_qr_svg(content: str, *, color: str = "#000000", background: str | None = "#FFFFFF",
                  logo: Path | None = None) -> str:
    """A vector QR code that stays sharp at any print size."""
    check_colors(color, background)
    matrix = _matrix(content, logo is not None)
    count = len(matrix)
    runs = []
    for y, row in enumerate(matrix):
        x = 0
        while x < count:
            if row[x]:
                end = x
                while end < count and row[end]:
                    end += 1
                runs.append(f"M{x} {y}h{end - x}v1h-{end - x}z")
                x = end
            else:
                x += 1
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {count} {count}" shape-rendering="crispEdges">']
    if background:
        parts.append(f'<rect width="{count}" height="{count}" fill="{background}"/>')
    parts.append(f'<path fill="{color}" d="{"".join(runs)}"/>')
    if logo is not None:
        side = (count - 2 * BORDER) * LOGO_SHARE
        start = (count - side) / 2
        art = ImageOps.contain(_open_logo(logo), (1024, 1024), Image.Resampling.LANCZOS)
        buffer = BytesIO()
        art.save(buffer, "PNG")
        parts.append(f'<rect x="{start - 1:g}" y="{start - 1:g}" width="{side + 2:g}" height="{side + 2:g}" '
                     f'fill="{background or "#FFFFFF"}"/>')
        parts.append(f'<image x="{start:g}" y="{start:g}" width="{side:g}" height="{side:g}" '
                     f'href="data:image/png;base64,{base64.b64encode(buffer.getvalue()).decode()}"/>')
    return "".join([*parts, "</svg>"])


def save_qr(content: str, destination: Path, *, pixel_size: int = 1024, color: str = "#000000",
            background: str | None = "#FFFFFF", logo: Path | None = None) -> Path:
    extension = destination.suffix.lower()
    if extension == ".svg":
        destination.write_text(create_qr_svg(content, color=color, background=background, logo=logo), encoding="utf-8")
    elif extension == ".png":
        create_qr_image(content, pixel_size=pixel_size, color=color, background=background, logo=logo).save(destination, "PNG")
    else:
        raise ValueError("Save the QR code as a PNG or SVG file.")
    return destination


def save_qr_png(content: str, destination: Path, *, pixel_size: int = 1024) -> Path:
    if destination.suffix.lower() != ".png":
        raise ValueError("Save the QR code as a PNG file.")
    return save_qr(content, destination, pixel_size=pixel_size)
