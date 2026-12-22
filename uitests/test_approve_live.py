"""The real mail question on a hidden screen: a program's Enter never sends, a person's does."""

import json
import os
import shutil
import subprocess
import sys
import time
import unittest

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

    def press(self, key):
        code = f"import kuhaku_x11 as x; d = x.open_display(); x.press(d, {key!r}); x.X.XSync(d, 0)"
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.env, check=True)

    def test_a_programs_enter_does_not_send_and_escape_says_no(self):
        p = self.ask("kuhaku-approve.py")
        self.press("Return")
        time.sleep(0.7)
        self.assertIsNone(p.poll(), "a key pressed by a program answered the question")
        self.press("Escape")
        self.assertEqual(p.wait(5), 1)
        self.assertEqual(p.stdout.read(), "")

    def test_a_persons_enter_sends(self):
        p = self.ask("-c", AS_A_PERSON)
        self.press("Return")
        self.assertEqual(p.wait(5), 0)
        self.assertEqual(p.stdout.read().strip(), "yes")


if __name__ == "__main__":
    unittest.main()
