"""The real Mado on a hidden screen: its tabs from start to end, as a person would meet them.

Slow (Chromium starts several times), so each test shares one hidden screen. Skips where Xvfb,
xfwm4 or Chromium are missing (see uitests/mado_run.py).
"""

import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from uitests import mado_run
from uitests.mado_run import Mado, Screen, wait_for

WHY = mado_run.missing()


@unittest.skipIf(WHY, WHY)
class Live(unittest.TestCase):
    screen: Screen

    @classmethod
    def setUpClass(cls):
        cls.screen = Screen()

    @classmethod
    def tearDownClass(cls):
        cls.screen.close()

    def setUp(self):
        self.mados = []

    def tearDown(self):
        for m in self.mados:
            m.close()
            if not os.environ.get("KUHAKU_KEEP"):  # KUHAKU_KEEP=1: keep each Mado's home and log
                m.cleanup()

    def start(self, names=("one", "two", "three"), args=()):
        """Mado with these pages as last time's tabs (m.pages: their addresses)."""
        home = Path(tempfile.mkdtemp(prefix="mado-test-"))
        pages = []
        for n in names:
            f = home / f"{n}.html"
            f.write_text(f"<!doctype html><title>{n}</title><p>{n}</p>")
            pages.append(f.as_uri())
        m = Mado(self.screen, tabs=pages, args=args, home=home)
        self.mados.append(m)
        return m

    def wait_urls(self, m, urls, seconds=15, key="normal"):
        got = wait_for(lambda: m.urls(key) == urls and m.urls(key), seconds)
        self.assertEqual(m.urls(key), urls)
        return got

    # --- start --------------------------------------------------------------
    def test_start_brings_back_the_tabs_in_order_and_nothing_else(self):
        m = self.start()
        seen = []
        end = time.monotonic() + 6
        while time.monotonic() < end:
            try:
                urls = m.urls()
            except OSError:
                urls = []  # Mado still starting
            seen.append(urls)
            time.sleep(0.1)
        self.assertEqual(seen[-1], m.pages)
        for urls in seen:
            # Never a stray tab (Chromium's own blank page) in the row, not even for a moment.
            self.assertTrue(set(urls) <= set(m.pages), urls)
        self.assertEqual(m.state()["current"], m.state()["normal"][-1]["id"])

    def test_first_start_opens_one_empty_tab(self):
        m = self.start(names=())
        m.ready()
        self.assertEqual(len(m.state()["normal"]), 1)

    # --- opening and closing ------------------------------------------------
    def test_a_link_from_another_app_opens_beside_the_tab_in_front(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        m.do("tab1")
        extra = m.home / "extra.html"
        extra.write_text("<title>extra</title>extra")
        m.run(extra.as_uri()).wait(10)  # a second Mado hands the address over and steps back
        self.wait_urls(m, [m.pages[0], extra.as_uri(), *m.pages[1:]])

    def test_ctrl_w_on_the_last_tab_leaves_nothing_for_next_time(self):
        m = self.start(names=("only",))
        self.wait_urls(m, m.pages)
        m.do("closeTab")
        self.assertIsNotNone(wait_for(lambda: m.proc.poll() is not None, 15), "Mado did not end")
        self.assertEqual(m.saved(), [])

    def test_closing_mado_from_the_overview_keeps_its_tabs(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        win = m.state()["windows"]["normal"]
        subprocess.run(["wmctrl", "-i", "-c", hex(win)], env=m.env, check=True)
        self.assertIsNotNone(wait_for(lambda: m.proc.poll() is not None, 15), "Mado did not end")
        self.assertEqual(m.saved(), m.pages)

    # --- memory saver -------------------------------------------------------
    def test_a_tab_that_slept_keeps_its_place(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        before = m.state()["normal"][0]["id"]
        m.sleep_tab(m.pages[0])
        self.assertTrue(wait_for(lambda: m.state()["normal"][0]["id"] != before, 10), "the tab never slept")
        time.sleep(1)
        self.assertEqual(m.urls(), m.pages)

    # --- healing -------------------------------------------------------------
    def test_a_crashed_chromium_comes_back_with_its_tabs(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        old = m.engine_pid()
        os.kill(old, signal.SIGKILL)
        self.assertTrue(wait_for(lambda: m.engine_pid() != old and m.urls() == m.pages, 30), "Mado did not heal")
        self.assertIsNone(m.proc.poll())

    def test_a_crashed_mado_leaves_chromium_and_the_next_takes_it_over(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        engine = m.engine_pid()
        m.proc.kill()  # Mado alone, as a crash would end it: Chromium stays
        m.proc.wait(5)
        self.assertTrue(os.path.exists(f"/proc/{engine}"))
        m.proc = m.run()
        self.assertTrue(wait_for(lambda: sorted(m.urls()) == sorted(m.pages), 30), "the tabs were not taken over")
        self.assertEqual(m.engine_pid(), engine)

    # --- private tabs -------------------------------------------------------
    def test_private_tabs_come_and_go_without_touching_the_others(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        secret = m.home / "secret.html"
        secret.write_text("<title>secret</title>secret")
        m.run("--private", secret.as_uri()).wait(10)
        self.wait_urls(m, [secret.as_uri()], key="private")
        self.assertEqual(m.state()["mode"], "private")
        self.assertEqual(m.urls(), m.pages)
        m.do("closeTab")
        self.assertTrue(wait_for(lambda: m.state()["mode"] == "normal", 10))
        self.assertEqual(m.urls("private"), [])
        self.assertEqual(m.urls(), m.pages)


if __name__ == "__main__":
    unittest.main()
