"""The real Kami on a hidden screen: written in, drawn in, closed, with real keys and a real mouse."""

import os
import signal
import unittest

from uitests import kami_run
from uitests.mado_run import Screen, wait_for

WHY = kami_run.missing()


@unittest.skipIf(WHY, WHY)
class Live(unittest.TestCase):
    gtk = ""

    @classmethod
    def setUpClass(cls):
        cls.screen = Screen()

    @classmethod
    def tearDownClass(cls):
        cls.screen.close()

    def setUp(self):
        self.k = kami_run.Kami(self.screen, self.gtk)
        self.addCleanup(self.k.stop)
        self.hand = kami_run.Hand(self.screen.display)
        self.addCleanup(self.hand.close)

    def body(self, name, want):
        wait_for(lambda: self.k.body(name) == want, 25)  # late on a busy computer is fine, lost is not
        self.assertEqual(self.k.body(name), want)

    def test_writing_drawing_and_closing(self):
        h, k = self.hand, self.k
        k.start()
        h.type("Garden plan\nwords\n- seeds\nrope\n\n[] call Petr\n\n")
        h.key("Control_L", "b")
        h.type("bold")
        h.key("Control_L", "b")
        h.type(" and *not*")
        text = "# Garden plan\nwords\n- seeds\n- rope\n- [ ] call Petr\n**bold** and \\*not\\*"
        self.body("Garden plan.md", text)
        # Selecting across lines and typing over it, then taking it back.
        h.key("Shift_L", "Up")
        h.key("Shift_L", "Up")
        h.type("x")
        self.assertTrue(wait_for(lambda: k.body("Garden plan.md") != text, 5))
        h.key("Control_L", "z")
        self.body("Garden plan.md", text)
        # A drawing, by mouse, on the canvas that opens under the last line.
        h.key("Control_L", "End")
        h.key("Control_L", "d")
        kami_run.time.sleep(0.6)
        h.drag([(700 + 6 * i, 540 + (i * 7) % 60) for i in range(30)])
        self.assertTrue(wait_for(lambda: list(k.root.glob(".files/*.svg")), 5), "the drawing is a file")
        svg = next(k.root.glob(".files/*.svg"))
        self.assertTrue(wait_for(lambda: svg.read_text().count("<path") == 1, 5))
        h.key("Escape")
        kami_run.time.sleep(1.2)  # the drawing closes and is saved
        # The command line reaches the open window and its notes.
        self.assertIn("call Petr", k.cli("todos"))
        k.cli("append", "garden", text="- [ ] from outside\n")
        kami_run.time.sleep(1.5)
        h.click(1100, 900)  # under the last line
        h.type("last words")
        h.key("Alt_L", "F4")  # closed at once: what was just written is kept
        self.assertIsNotNone(wait_for(lambda: k.proc.poll() is not None, 5), "the window closed")
        body = k.body("Garden plan.md")
        self.assertIn("from outside", body)
        self.assertIn("last words", body)
        self.assertEqual(len(k.files()), 1, "no other versions")
        self.assertFalse((k.run_dir / "kuhaku-notes-front").exists())

    def test_a_page_slow_to_answer_still_saves_when_closed(self):
        h, k = self.hand, self.k
        k.start()
        h.type("Slow day\nfirst")
        self.body("Slow day.md", "# Slow day\nfirst")
        page = k.page_process()
        h.type(" last words")
        os.kill(page, signal.SIGSTOP)  # a busy computer: the page gets no turn for a while
        try:
            h.key("Alt_L", "F4")
            kami_run.time.sleep(2.5)
        finally:
            os.kill(page, signal.SIGCONT)
        self.assertIsNotNone(wait_for(lambda: k.proc.poll() is not None, 10), "the window closed")
        self.assertEqual(k.body("Slow day.md"), "# Slow day\nfirst last words")


class LiveGtk3(Live):
    gtk = "3"


if __name__ == "__main__":
    unittest.main()
