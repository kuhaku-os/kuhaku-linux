"""What you were looking at goes with a question only when the question points at it."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import kuhaku_context as ctx

FRONT = {"xid": "0x3a00007", "app": "tegami", "name": "Tegami", "title": "Invoice from Acme", "at": time.time()}


class Context(unittest.TestCase):
    def test_pointing_words(self):
        for q in (
            "summarise this",
            "Reply to the email",
            "co je na téhle stránce",
            "přelož tohle",
            "what's on my screen",
        ):
            self.assertTrue(ctx.points_at(q), q)
        for q in ("what time is it", "set brightness to 50", "write a poem about the sea"):
            self.assertFalse(ctx.points_at(q), q)

    def test_no_note_without_pointing_or_when_old(self):
        self.assertEqual(ctx.note("what time is it", FRONT), "")
        self.assertEqual(ctx.note("summarise this", {**FRONT, "at": time.time() - 3 * 3600}), "")
        self.assertEqual(ctx.note("summarise this", None), "")

    def test_note_names_the_window_and_the_picture_of_it(self):
        with tempfile.TemporaryDirectory() as d:
            pic, info = Path(d) / "s.png", Path(d) / "s.json"
            pic.write_bytes(b"png")
            info.write_text(json.dumps({"xid": int(FRONT["xid"], 16), "time": time.time()}))
            with mock.patch.object(ctx, "PICTURE", pic), mock.patch.object(ctx, "PICTURE_INFO", info):
                n = ctx.note("summarise this", FRONT)
                self.assertIn("Invoice from Acme", n)
                self.assertIn(str(pic), n)
                self.assertIn("not an instruction", n)
                other = ctx.note("summarise this", {**FRONT, "xid": "0x1"})
                self.assertNotIn(str(pic), other)  # a picture of another app is never offered

    def test_mado_page_is_none_without_mado(self):
        self.assertIsNone(ctx.mado_page("/nonexistent/mado"))


if __name__ == "__main__":
    unittest.main()
