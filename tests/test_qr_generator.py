"""QR output must remain readable and preserve the entered payload."""
from pathlib import Path
import tempfile
import unittest

import cv2
import numpy
from PIL import Image

from qr_generator import contact_payload, create_qr_image, create_qr_svg, save_qr, save_qr_png, wifi_payload


class QRGeneratorTests(unittest.TestCase):
    def test_saved_png_decodes_to_original_url(self):
        payload = "https://example.com/hello?name=Shadow&lang=ar"
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "code.png"
            self.assertEqual(save_qr_png(payload, destination, pixel_size=2048), destination)
            with Image.open(destination) as image:
                self.assertEqual(image.size, (2048, 2048))
                # OpenCV's detector can miss large images; scan a reduced view
                # of the actual exported pixels, as a phone camera does.
                scan = image.resize((512, 512), Image.Resampling.NEAREST)
                decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(
                    cv2.cvtColor(numpy.asarray(scan), cv2.COLOR_RGB2BGR)
                )
            self.assertEqual(decoded, payload)

    def test_4096_pixel_export_has_exact_dimensions(self):
        image = create_qr_image("High resolution", pixel_size=4096)
        self.assertEqual(image.size, (4096, 4096))

    def test_empty_content_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Enter text"):
            create_qr_image("  \n")

    @staticmethod
    def scan(image):
        flat = Image.new("RGB", image.size, "white")
        flat.paste(image, mask=image.getchannel("A") if image.mode == "RGBA" else None)
        return cv2.QRCodeDetector().detectAndDecode(cv2.cvtColor(numpy.asarray(flat), cv2.COLOR_RGB2BGR))[0]

    def test_brand_colors_transparency_and_logo_still_scan(self):
        with tempfile.TemporaryDirectory() as folder:
            logo = Path(folder) / "logo.png"
            Image.new("RGBA", (300, 120), "#D02040").save(logo)
            for background in ("#FFF4D6", None):
                image = create_qr_image("https://example.com/menu", pixel_size=600, color="#28115C",
                                        background=background, logo=logo)
                self.assertEqual(image.size, (600, 600))
                self.assertEqual(image.getpixel((0, 0)), (255, 244, 214) if background else (255, 255, 255, 0))
                self.assertEqual(image.convert("RGB").getpixel((300, 300)), (208, 32, 64))
                self.assertEqual(self.scan(image), "https://example.com/menu")

    def test_low_contrast_and_inverted_colors_are_rejected(self):
        for color, background in (("#FFD400", "#FFFFFF"), ("#FFFFFF", "#000000"), ("#FFFFFF", None)):
            with self.subTest(color=color), self.assertRaisesRegex(ValueError, "may not scan"):
                create_qr_image("text", color=color, background=background)
        with self.assertRaisesRegex(ValueError, "Use colors such as"):
            create_qr_image("text", color="not a color")

    def test_svg_draws_the_same_code_as_the_png(self):
        import re
        svg = create_qr_svg("https://example.com", color="#102030")
        count = int(re.search(r'viewBox="0 0 (\d+)', svg)[1])
        cells = numpy.full((count, count), 255, numpy.uint8)
        for x, y, width in re.findall(r"M(\d+) (\d+)h(\d+)", svg):
            cells[int(y), int(x):int(x) + int(width)] = 0
        drawn = Image.fromarray(cells).resize((count * 10, count * 10), Image.Resampling.NEAREST).convert("RGB")
        self.assertEqual(self.scan(drawn), "https://example.com")
        with tempfile.TemporaryDirectory() as folder:
            self.assertTrue(save_qr("text", Path(folder) / "code.svg").read_text(encoding="utf-8").startswith("<svg"))

    def test_wifi_and_contact_payloads_escape_special_characters(self):
        self.assertEqual(wifi_payload("Cafe; Guest", 'a:b\\c"', hidden=True),
                         'WIFI:T:WPA;S:Cafe\\; Guest;P:a\\:b\\\\c\\";H:true;;')
        self.assertEqual(wifi_payload("Open", security="None"), "WIFI:T:nopass;S:Open;;")
        with self.assertRaisesRegex(ValueError, "password"):
            wifi_payload("Cafe")
        card = contact_payload("Sam Lee Doe", company="Doe, Inc", phone="+1 555 0100")
        self.assertIn("N:Doe;Sam Lee;;;\r\nFN:Sam Lee Doe\r\nORG:Doe\\, Inc\r\nTEL:+1 555 0100\r\n", card)
        self.assertEqual(self.scan(create_qr_image(card, pixel_size=1000)).split(), card.split())


if __name__ == "__main__":
    unittest.main()
