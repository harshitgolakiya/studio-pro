from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from urllib.parse import unquote

from PIL import Image, ImageDraw

from studio_actions import run_action


class ImageExportTests(unittest.TestCase):
    def test_cutout_cleanup_reduces_spill_and_keeps_alpha_across_tile_boundaries(self):
        from image_exports import _clean_cutout_edges

        image = Image.new("RGBA", (790, 20), (48, 160, 60, 255))
        image.paste((230, 30, 20, 255), (0, 0, 767, 20))
        image.paste((139, 95, 40, 255), (767, 0, 769, 20))
        image.putpixel((768, 5), (139, 95, 40, 127))
        mask = Image.new("L", image.size, 0)
        mask.paste(255, (0, 0, 767, 20))
        mask.paste(128, (767, 0, 769, 20))
        original_alpha = image.getchannel("A").tobytes()

        _clean_cutout_edges(image, mask)

        self.assertEqual(image.getchannel("A").tobytes(), original_alpha)
        self.assertEqual(image.getpixel((766, 10)), (230, 30, 20, 255))
        self.assertEqual(image.getpixel((768, 5)), (139, 95, 40, 127))
        self.assertEqual(image.getpixel((769, 10)), (48, 160, 60, 255))
        for x in (767, 768):
            red, green, blue, _ = image.getpixel((x, 10))
            self.assertGreater(red, 180)
            self.assertLess(green, 65)
            self.assertLess(blue, 32)

    def test_restoration_stitches_irregular_tiles_with_context(self):
        import numpy as np
        from image_exports import _restore_tiles

        rgb = np.random.default_rng(3).integers(0, 256, (59, 101, 3), dtype=np.uint8)
        image = Image.fromarray(rgb)

        def nearest_x4(pixels):
            return np.repeat(np.repeat(pixels, 4, axis=2), 4, axis=3)

        output = _restore_tiles(image, 4, nearest_x4, tile_size=37)
        self.assertTrue(np.array_equal(np.asarray(output), np.repeat(np.repeat(rgb, 4, axis=0), 4, axis=1)))

    def test_natural_restoration_blends_across_tile_boundaries(self):
        import numpy as np
        from image_exports import _restore_tiles

        rgb = np.random.default_rng(3).integers(0, 256, (59, 101, 3), dtype=np.uint8)
        image = Image.fromarray(rgb)

        def black_x4(pixels):
            _, _, height, width = pixels.shape
            return np.zeros((1, 3, height * 4, width * 4), dtype=np.float32)

        output = _restore_tiles(image, 3, black_x4, tile_size=37, strength=0.35)
        baseline = image.resize(output.size, Image.Resampling.LANCZOS)
        expected = Image.blend(baseline, Image.new("RGB", output.size), 0.35)
        self.assertEqual(output.tobytes(), expected.tobytes())

    def test_native_comparison_shows_unscaled_pixels_from_output(self):
        from preview_modal import ImagePreviewDialog

        original = Image.new("RGBA", (75, 50), "white")
        output = Image.new("RGBA", (150, 100), "black")
        ImageDraw.Draw(output).rectangle((60, 40, 72, 58), fill="red")
        preview = SimpleNamespace(orig_pil=original, conv_pil=output, _show_native_pixels=True)
        ImagePreviewDialog._prepare_display_images(preview, max_w=30, max_h=20)
        self.assertEqual(preview.disp_size, (30, 20))
        self.assertEqual(preview.disp_conv.tobytes(), output.crop((60, 40, 90, 60)).tobytes())

    def test_upscale_preflight_reports_conflict_without_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "graphic.png"
            Image.new("RGBA", (21, 13), (30, 80, 190, 95)).save(source)
            existing = root / "graphic-upscaled-42x26.png"
            existing.write_bytes(b"keep")
            options = {"backend": "CPU", "algorithm": "Nearest"}
            plan = run_action("image-upscale", [source], root, options={**options, "plan_only": True})
            self.assertEqual(plan.outputs, [])
            item = plan.details["items"][0]
            self.assertTrue(item["name_conflict"])
            self.assertFalse(Path(item["output"]).exists())

            result = run_action("image-upscale", [source], root, options=options)
            self.assertEqual(result.outputs, [Path(item["output"])])
            with Image.open(result.outputs[0]) as image:
                self.assertEqual(image.size, (42, 26))
                self.assertEqual(image.getpixel((0, 0)), (30, 80, 190, 95))
            self.assertEqual(existing.read_bytes(), b"keep")

    def test_responsive_export_references_actual_widths_and_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "snow & trees.png"
            image = Image.new("RGB", (80, 50), "white")
            ImageDraw.Draw(image).rectangle((10, 10, 50, 40), fill="black")
            image.save(source)
            (root / "snow & trees-72w.webp").touch()
            result = run_action("image-responsive", [source], root, options={"widths": "32, 72, 120", "target_kib": 2})
            markup = result.outputs[-1].read_text(encoding="utf-8")
            srcset = re.search(r'srcset="([^"]+)"', markup).group(1)
            widths = []
            for candidate in srcset.split(", "):
                name, descriptor = candidate.split()
                with Image.open(root / unquote(name)) as exported:
                    self.assertEqual(f"{exported.width}w", descriptor)
                    widths.append(exported.width)
            self.assertEqual(widths, [32, 72])
            self.assertIn("&amp;", markup)
            self.assertTrue(all(row["meets_size_target"] for row in result.details["items"]))
