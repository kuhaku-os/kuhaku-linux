"""A drawing from the home screen becomes a picture of its own (kuhaku_draw.py)."""

import base64
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import kuhaku_draw


class Drawings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_each_drawing_is_its_own_file(self):
        data = kuhaku_draw.PNG + base64.b64encode(b"picture").decode()
        a, b = kuhaku_draw.keep(data, self.dir / "in"), kuhaku_draw.keep(data, self.dir / "in")
        self.assertNotEqual(a, b)
        self.assertEqual(b.read_bytes(), b"picture")

    def test_nothing_but_a_png_is_kept(self):
        for bad in ("", "data:text/html;base64,AAAA", kuhaku_draw.PNG + "no!"):
            with self.assertRaises(ValueError):
                kuhaku_draw.keep(bad, self.dir)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_the_pen_is_given_back(self):
        front = self.dir / "front"
        with mock.patch.object(kuhaku_draw, "PEN_FRONT", front):
            d = kuhaku_draw.Drawing()
            d.pen_here(True)
            self.assertFalse(front.exists(), "no sheet, no pen")
            d.draw_message({"action": "open"})
            self.assertTrue(front.exists())
            front.write_text("1")  # another app took it
            d.draw_message({"action": "close"})
            self.assertEqual(front.read_text(), "1")


if __name__ == "__main__":
    unittest.main()
