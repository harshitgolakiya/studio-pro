"""Local QR code creation for the Studio Tools UI."""
from __future__ import annotations

from pathlib import Path

from PIL import Image
import qrcode
from qrcode.constants import ERROR_CORRECT_M
from qrcode.exceptions import DataOverflowError


def create_qr_image(content: str, *, pixel_size: int = 1024) -> Image.Image:
    """Render an exact-size QR PNG with crisp, whole-pixel modules."""
    if not content.strip():
        raise ValueError("Enter text or a URL to encode.")
    if not 256 <= pixel_size <= 4096:
        raise ValueError("PNG size must be between 256 and 4096 pixels.")
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=1, border=4)
    qr.add_data(content)
    try:
        qr.make(fit=True)
    except DataOverflowError as exc:
        raise ValueError("This text is too long for a QR code.") from exc
    module_count = qr.modules_count + 2 * qr.border
    qr.box_size = pixel_size // module_count
    code = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    image = Image.new("RGB", (pixel_size, pixel_size), "white")
    offset = (pixel_size - code.width) // 2
    image.paste(code, (offset, offset))
    return image


def save_qr_png(content: str, destination: Path, *, pixel_size: int = 1024) -> Path:
    if destination.suffix.lower() != ".png":
        raise ValueError("Save the QR code as a PNG file.")
    image = create_qr_image(content, pixel_size=pixel_size)
    image.save(destination, format="PNG")
    return destination
