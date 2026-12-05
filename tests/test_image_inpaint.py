from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from image_inpaint import inpaint_region, paint_mask, remove_objects


class InpaintingTests(unittest.TestCase):
    def test_painted_stroke_fills_only_selected_pixels_and_preserves_alpha(self):
        image = Image.new("RGBA", (180, 92), (45, 65, 150, 160))
        mask = paint_mask(image.size, [(0.08, [(0.05, 0), (0.1, 0.2), (0.3, 0.3)])])

        def predict(tensor):
            self.assertEqual(tensor.shape, (1, 4, 512, 512))
            selected = tensor[0, 3] == 1
            self.assertTrue(selected.any())
            self.assertTrue((tensor[0, :3][:, selected] == 0).all())
            return np.ones((1, 3, 512, 512), dtype=np.float32)

        result = np.asarray(inpaint_region(image, mask, predict))
        original = np.asarray(image)
        selection = np.asarray(mask) > 127
        self.assertTrue(np.array_equal(result[~selection], original[~selection]))
        self.assertTrue((result[selection, :3] == 255).all())
        self.assertTrue(np.array_equal(result[:, :, 3], original[:, :, 3]))

    def test_mask_validation_runs_before_model_inference(self):
        image = Image.new("RGB", (50, 40))
        for mask in (Image.new("L", (50, 40)), Image.new("L", (50, 40), 255), Image.new("L", (51, 40))):
            with self.subTest(mask=mask), self.assertRaises(ValueError):
                inpaint_region(image, mask, lambda _: self.fail("Invalid mask reached the model"))

    def test_worker_reports_missing_model_without_creating_an_output(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            with patch("image_inpaint.image_model_path", return_value=root / "absent.onnx"):
                with self.assertRaisesRegex(RuntimeError, "Download Object removal"):
                    remove_objects(root / "source.png", root, strokes=[])
            self.assertEqual(list(root.iterdir()), [])
