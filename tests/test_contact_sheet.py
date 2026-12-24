"""Contact sheets keep every image, in order, on readable pages."""
from pathlib import Path
import tempfile
import unittest

from PIL import Image
from pypdf import PdfReader

from contact_sheet import create_contact_sheet, layout
from studio_actions import run_action


class ContactSheetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def images(self, count):
        paths = []
        for index in range(count):
            path = self.root / f"photo {index + 1}.png"
            Image.new("RGB", (400, 200 + 100 * (index % 5)), (200, index * 5 % 255, 30)).save(path)
            paths.append(path)
        return paths

    def test_pdf_has_page_size_title_and_enough_pages(self):
        result = run_action("image-contact-sheet", self.images(30), self.root / "out",
                            options={"title": "Spring campaign", "page": "Letter portrait", "columns": "3"})
        reader = PdfReader(result.outputs[0])
        self.assertEqual([round(float(v)) for v in reader.pages[0].mediabox[2:]], [612, 792])
        self.assertEqual(len(reader.pages), result.details["pages"])
        across, down = map(int, result.details["layout"].split(" × "))
        self.assertEqual(across, 3)
        self.assertGreaterEqual(across * down * len(reader.pages), 30)
        self.assertEqual(reader.metadata.title, "Spring campaign")

    def test_png_keeps_order_and_shows_whole_images(self):
        outputs, _ = create_contact_sheet(self.images(2), self.root / "out", columns="2", fmt="PNG")
        with Image.open(outputs[0]) as sheet:
            width, height = sheet.size
            row = [sheet.getpixel((x, 90 + sheet.height // 8)) for x in range(width)]
        first, second = row.index((200, 0, 30)), row.index((200, 5, 30))
        self.assertLess(first, width // 2)
        self.assertGreater(second, width // 2)

    def test_unreadable_image_is_reported_without_losing_the_others(self):
        paths = self.images(2)
        broken = self.root / "broken.jpg"
        broken.write_bytes(b"not an image")
        result = run_action("image-contact-sheet", [*paths, broken], self.root / "out")
        self.assertFalse(result.ok)
        self.assertEqual(result.details["images"], 2)
        self.assertEqual(result.details["could_not_open"][0]["file"], "broken.jpg")
        self.assertTrue(result.outputs[0].is_file())

    def test_auto_layout_stays_readable(self):
        for count in (1, 2, 5, 40, 400):
            across, down = layout(count, (2100, 1300))
            self.assertTrue(1 <= across <= 4 and down >= 1, (count, across, down))


if __name__ == "__main__":
    unittest.main()
