"""Unit tests for the Clinic Face Blur Tool core (no GUI required)."""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from PIL import Image

from face_blur.core.blur import BlurSettings, blur_boxes, expand_box
from face_blur.core.export import export_record, run_export, unique_destination, validate_output_folder
from face_blur.core.image_io import list_images, load_oriented, make_preview, output_extension_for, save_image
from face_blur.core.project import (
    LABEL_ADULT,
    LABEL_CHILD,
    LABEL_UNREVIEWED,
    SOURCE_MANUAL,
    STATUS_APPROVED,
    STATUS_NEEDS_REVIEW,
    STATUS_NO_FACES,
    STATUS_PENDING,
    FaceBox,
    ImageRecord,
    Project,
)


def _gradient(w: int, h: int) -> np.ndarray:
    y, x = np.mgrid[0:h, 0:w]
    r = (x * 255 // max(1, w - 1)).astype(np.uint8)
    g = (y * 255 // max(1, h - 1)).astype(np.uint8)
    b = ((x + y) % 256).astype(np.uint8)
    return np.dstack([r, g, b])


class BlurTests(unittest.TestCase):
    def test_expand_box_grows_and_clips(self):
        self.assertEqual(expand_box(10, 10, 20, 20, 0.5, 100, 100), (0, 0, 40, 40))
        self.assertEqual(expand_box(90, 90, 20, 20, 0.5, 100, 100), (80, 80, 100, 100))

    def test_gaussian_destroys_detail_only_inside_box(self):
        img = _gradient(200, 200)
        # Put a high-frequency checkerboard where the "face" is.
        img[60:140, 60:140] = np.where(((np.indices((80, 80)).sum(axis=0)) % 2)[..., None] == 0, 255, 0)
        out = blur_boxes(img, [(60, 60, 80, 80)], BlurSettings("gaussian", 80, 0.0, "rect"))
        self.assertEqual(out.shape, img.shape)
        inside_var_before = img[60:140, 60:140].astype(float).var()
        inside_var_after = out[60:140, 60:140].astype(float).var()
        self.assertLess(inside_var_after, inside_var_before * 0.05)
        np.testing.assert_array_equal(out[:50, :50], img[:50, :50])  # untouched outside

    def test_pixelate_creates_flat_blocks(self):
        img = _gradient(120, 120)
        out = blur_boxes(img, [(0, 0, 120, 120)], BlurSettings("pixelate", 100, 0.0, "rect"))
        self.assertLess(len(np.unique(out.reshape(-1, 3), axis=0)), 40)

    def test_oval_blurs_centre_and_leaves_corners(self):
        img = _gradient(200, 200)
        img[60:140, 60:140] = np.where(((np.indices((80, 80)).sum(axis=0)) % 2)[..., None] == 0, 255, 0)
        out = blur_boxes(img, [(60, 60, 80, 80)], BlurSettings("gaussian", 70, 0.0, "oval"))
        centre_before = img[90:110, 90:110].astype(float).var()
        centre_after = out[90:110, 90:110].astype(float).var()
        self.assertLess(centre_after, centre_before * 0.05)
        np.testing.assert_array_equal(out[60:63, 60:63], img[60:63, 60:63])  # box corner outside the oval

    def test_alpha_preserved(self):
        rgba = np.dstack([_gradient(50, 50), np.full((50, 50), 7, np.uint8)])
        out = blur_boxes(rgba, [(10, 10, 20, 20)], BlurSettings())
        np.testing.assert_array_equal(out[:, :, 3], rgba[:, :, 3])

    def test_settings_clamp(self):
        s = BlurSettings("bogus", 999, -1, "triangle").clamp()
        self.assertEqual((s.mode, s.intensity, s.expand_ratio, s.shape), ("gaussian", 100, 0.0, "oval"))
        self.assertEqual(BlurSettings.from_dict({"mode": "pixelate"}).shape, "oval")  # old project files


class ProjectTests(unittest.TestCase):
    def test_status_transitions(self):
        rec = ImageRecord(path="a.jpg")
        self.assertEqual(rec.status, STATUS_PENDING)
        rec.detected = True
        self.assertEqual(rec.status, STATUS_NO_FACES)
        self.assertIn("no faces", rec.blocking_reason())
        rec.faces.append(FaceBox(0, 0, 10, 10))
        self.assertEqual(rec.status, STATUS_NEEDS_REVIEW)
        rec.reviewed = True
        self.assertEqual(rec.status, STATUS_NEEDS_REVIEW)  # unreviewed face still blocks
        rec.faces[0].label = LABEL_CHILD
        self.assertEqual(rec.status, STATUS_APPROVED)
        self.assertIsNone(rec.blocking_reason())

    def test_round_trip_json(self):
        proj = Project(source_folder="C:/photos", output_folder="C:/out")
        rec = ImageRecord(path="C:/photos/x.jpg", width=10, height=20, detected=True, reviewed=True)
        rec.faces.append(FaceBox(1, 2, 3, 4, LABEL_ADULT, 0.9))
        rec.faces.append(FaceBox(5, 6, 7, 8, LABEL_CHILD, None, SOURCE_MANUAL))
        proj.images.append(rec)
        proj.blur = BlurSettings("pixelate", 55, 0.5)
        with tempfile.TemporaryDirectory() as td:
            path = proj.save(Path(td) / "p.json")
            loaded = Project.load(path)
        self.assertEqual(loaded.blur.to_dict(), proj.blur.to_dict())
        self.assertEqual(loaded.images[0].to_dict(), rec.to_dict())
        self.assertTrue(loaded.images[0].approved)

    def test_unknown_label_becomes_unreviewed(self):
        f = FaceBox.from_dict({"x": 0, "y": 0, "w": 1, "h": 1, "label": "teen"})
        self.assertEqual(f.label, LABEL_UNREVIEWED)

    def test_sync_with_folder(self):
        proj = Project(source_folder="s")
        a, b = Path("s") / "a.jpg", Path("s") / "b.jpg"
        proj.images = [ImageRecord(path=str(b), detected=True), ImageRecord(path=str(Path("s") / "gone.jpg"))]
        added, removed = proj.sync_with_folder([a, b])
        self.assertEqual((added, removed), (1, 1))
        self.assertEqual([r.path for r in proj.images], [str(a), str(b)])
        self.assertTrue(proj.images[1].detected)  # existing state kept


class IoAndExportTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.src = Path(self.td.name) / "src"
        self.out = Path(self.td.name) / "out"
        self.src.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def _write_rotated_jpeg(self, name: str, w: int = 120, h: int = 80) -> Path:
        """Store a landscape image tagged Orientation=6 (rotate 90° CW to view)."""
        img = Image.fromarray(_gradient(w, h))
        exif = Image.Exif()
        exif[0x0112] = 6
        p = self.src / name
        img.save(p, "JPEG", quality=95, exif=exif.tobytes())
        return p

    def test_exif_orientation_applied_and_reset(self):
        p = self._write_rotated_jpeg("rot.jpg")
        loaded = load_oriented(p)
        self.assertEqual((loaded.width, loaded.height), (80, 120))  # rotated to portrait
        rec = ImageRecord(path=str(p), width=80, height=120, detected=True, reviewed=True)
        rec.faces.append(FaceBox(10, 10, 30, 30, LABEL_CHILD))
        self.out.mkdir()
        dest = export_record(rec, BlurSettings(), self.out)
        with Image.open(dest) as im:
            self.assertEqual(im.size, (80, 120))
            self.assertEqual(im.getexif().get(0x0112, 1), 1)
        self.assertTrue(p.exists())
        with Image.open(p) as orig:  # original untouched
            self.assertEqual(orig.getexif().get(0x0112), 6)

    def test_png_alpha_round_trip(self):
        rgba = np.dstack([_gradient(40, 30), np.full((30, 40), 128, np.uint8)])
        p = self.src / "a.png"
        Image.fromarray(rgba, "RGBA").save(p)
        loaded = load_oriented(p)
        self.assertEqual(loaded.image.mode, "RGBA")
        self.out.mkdir()
        save_image(np.asarray(loaded.image), self.out / "a.png", source=loaded)
        with Image.open(self.out / "a.png") as im:
            self.assertEqual(im.mode, "RGBA")
            self.assertEqual(np.asarray(im)[0, 0, 3], 128)

    def test_run_export_only_approved_and_never_overwrites(self):
        a = self._write_rotated_jpeg("a.jpg")
        b = self._write_rotated_jpeg("b.jpg")
        proj = Project(source_folder=str(self.src), output_folder=str(self.out))
        proj.sync_with_folder(list_images(self.src))
        for rec in proj.images:
            rec.width, rec.height, rec.detected = 80, 120, True
        proj.images[0].faces.append(FaceBox(5, 5, 20, 20, LABEL_CHILD))
        proj.images[0].reviewed = True
        proj.images[1].faces.append(FaceBox(5, 5, 20, 20))  # unreviewed -> blocked
        self.assertEqual(len(proj.blocked_images()), 1)
        results = run_export(proj)
        self.assertEqual([r.ok for r in results], [True])
        first = results[0].output
        self.assertEqual(first.name, "a_blurred.jpg")
        results2 = run_export(proj)
        self.assertEqual(results2[0].output.name, "a_blurred_2.jpg")
        self.assertTrue(first.exists())
        self.assertEqual(sorted(p.name for p in self.src.iterdir()), ["a.jpg", "b.jpg"])

    def test_output_folder_validation(self):
        self.assertIsNotNone(validate_output_folder(str(self.src), str(self.src)))
        self.assertIsNone(validate_output_folder(str(self.src), str(self.out)))
        self.assertIsNotNone(validate_output_folder(str(self.src), ""))

    def test_cancel_stops_export(self):
        for i in range(3):
            self._write_rotated_jpeg(f"{i}.jpg")
        proj = Project(source_folder=str(self.src), output_folder=str(self.out))
        proj.sync_with_folder(list_images(self.src))
        for rec in proj.images:
            rec.width, rec.height, rec.detected, rec.reviewed = 80, 120, True, True
        cancel = threading.Event()
        seen = []

        def progress(done, total, res):
            seen.append(done)
            cancel.set()

        results = run_export(proj, progress=progress, cancel=cancel)
        self.assertEqual(len(results), 1)

    def test_helpers(self):
        self.assertEqual(output_extension_for("HEIF", ".heic"), ".jpg")
        self.assertEqual(output_extension_for("PNG", ".png"), ".png")
        small, scale = make_preview(_gradient(400, 200), 100)
        self.assertEqual(small.shape[:2], (50, 100))
        self.assertAlmostEqual(scale, 0.25)
        self.out.mkdir()
        (self.out / "x_blurred.jpg").write_bytes(b"")
        self.assertEqual(unique_destination(self.out, "x", ".jpg").name, "x_blurred_2.jpg")


class DetectorTests(unittest.TestCase):
    def test_model_loads_and_runs_on_blank_image(self):
        from face_blur.core.detector import FaceDetector

        det = FaceDetector()
        faces = det.detect(np.zeros((300, 400, 3), np.uint8))
        self.assertEqual(faces, [])
        # Large input is downscaled internally and still returns a list.
        self.assertEqual(det.detect(np.zeros((2400, 3200, 3), np.uint8)), [])


if __name__ == "__main__":
    unittest.main()
