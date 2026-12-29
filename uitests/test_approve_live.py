"""The real mail question on a hidden screen: a program's Enter never sends, a person's does."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from uitests.mado_run import ROOT, Screen, find_xvfb, wait_for

WHY = "" if find_xvfb() and shutil.which("xfwm4") else "no Xvfb or xfwm4"
MAIL = {
    "title": "Send this message?",
    "lines": [["To", "anna@example.com"], ["Subject", "Thursday"]],
    "body": "Hello Anna,\n\nThursday at ten suits me.",
}
# The same window, taking the test's own (XTest) keys for a person's: the hidden screen has no others.
AS_A_PERSON = (
    "import sys, runpy; from gi.repository import GLib; "
    "m = runpy.run_path('kuhaku-approve.py', run_name='approve'); "
    "m['main'].__globals__['from_a_person'] = lambda e: e is not None; sys.exit(m['main']())"
)


@unittest.skipIf(WHY, WHY)
class MailQuestion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.screen = Screen()
        cls.env = dict(os.environ, DISPLAY=cls.screen.display, GDK_BACKEND="x11")

    @classmethod
    def tearDownClass(cls):
        cls.screen.close()

    def ask(self, *argv):
        p = subprocess.Popen(
            [sys.executable, *argv], cwd=ROOT, env=self.env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        p.stdin.write(json.dumps(MAIL))
        p.stdin.close()
        shown = wait_for(
            lambda: "asks" in subprocess.run(["wmctrl", "-l"], env=self.env, capture_output=True, text=True).stdout, 15
        )
        self.assertTrue(shown, "the question did not come up")
        time.sleep(1.2)  # past the moment in which a yes does not count yet
        return p

    def press(self, *keys):
        code = f"import kuhaku_x11 as x; d = x.open_display(); x.press(d, *{keys!r}); x.X.XSync(d, 0)"
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.env, check=True)

    def test_a_programs_enter_does_not_send_and_escape_says_no(self):
        p = self.ask("kuhaku-approve.py")
        self.press("Return")
        time.sleep(0.7)
        self.assertIsNone(p.poll(), "a key pressed by a program answered the question")
        self.press("Escape")
        self.assertEqual(p.wait(5), 1)
        self.assertEqual(p.stdout.read(), "")

    def windows(self):
        return subprocess.run(["xwininfo", "-root", "-tree"], env=self.env, capture_output=True, text=True).stdout

    def test_asking_about_it_never_answers_it(self):
        talking = AS_A_PERSON.replace(
            "sys.exit",
            "m['main'].__globals__['explain'] = lambda what, talk: open(sys.argv[1], 'w').write(talk[-1][1]) and 'ok'; "
            "sys.exit",
        )
        with tempfile.TemporaryDirectory() as tmp:
            asked = Path(tmp) / "asked"
            p = self.ask("-c", talking, str(asked))
            for key in ("h", "i", "Return", "Return"):  # typing is enough; an empty question does nothing
                self.press(key)
                time.sleep(0.2)
            self.assertTrue(wait_for(lambda: asked.exists() and asked.read_text() == "hi", 5))
            self.assertIsNone(p.poll(), "asking about it answered it")
            self.press("Escape")  # back from the line
            time.sleep(0.4)
            self.assertIsNone(p.poll())
            self.press("Escape")
            self.assertEqual(p.wait(5), 1)

    def test_print_takes_a_picture_and_the_question_stays(self):
        p = self.ask("kuhaku-approve.py")
        before = self.windows().count("kuhaku-shot")
        self.press("Print")
        self.assertTrue(wait_for(lambda: self.windows().count("kuhaku-shot") > before, 10), "no crosshair came up")
        time.sleep(0.6)
        self.press("Escape")  # puts the crosshair away, not the question
        time.sleep(1.2)
        self.assertIsNone(p.poll(), "Escape in the picture answered the question")
        self.press("Escape")
        self.assertEqual(p.wait(5), 1)

    def test_ctrl_shift_4_takes_a_picture_too(self):
        p = self.ask("kuhaku-approve.py")
        before = self.windows().count("kuhaku-shot")
        self.press("Control_L", "Shift_L", "4")
        self.assertTrue(wait_for(lambda: self.windows().count("kuhaku-shot") > before, 10), "no crosshair came up")
        time.sleep(0.6)
        self.press("Escape")
        time.sleep(1.2)
        self.assertIsNone(p.poll(), "Escape in the picture answered the question")

    def test_a_persons_enter_sends(self):
        p = self.ask("-c", AS_A_PERSON)
        self.press("Return")
        self.assertEqual(p.wait(5), 0)
        self.assertEqual(p.stdout.read().strip(), "yes")


if __name__ == "__main__":
    unittest.main()
