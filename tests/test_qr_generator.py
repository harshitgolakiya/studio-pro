"""QR output must remain readable and preserve the entered payload."""
from pathlib import Path
import tempfile
import unittest

import cv2
import numpy
from PIL import Image

from qr_generator import create_qr_image, save_qr_png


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


if __name__ == "__main__":
    unittest.main()
