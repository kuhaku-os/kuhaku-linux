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
        # As a person would: once the page is there (a tab just made may not take a close yet).
        wait_for(lambda: [t["title"] for t in m.state()["normal"]] == ["only"], 10)
        time.sleep(0.5)
        m.do("closeTab")
        self.assertTrue(wait_for(lambda: m.state()["resting"], 15), "Mado did not close")
        self.assertEqual(m.saved(), [])
        m.run().wait(10)  # opened again: one empty tab
        self.assertTrue(wait_for(lambda: len(m.state()["normal"]) == 1 and not m.state()["resting"], 15))

    def test_closing_mado_from_the_overview_keeps_its_tabs_and_mado_warm(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        engine = m.engine_pid()
        # As a person would: once the pages are there (a window just made may not take a close yet).
        wait_for(lambda: [t["title"] for t in m.state()["normal"]] == ["one", "two", "three"], 10)
        time.sleep(0.5)
        win = wait_for(lambda: m.state()["windows"]["normal"], 10)
        subprocess.run(["wmctrl", "-i", "-c", hex(win)], env=m.env, check=True)
        self.assertTrue(wait_for(lambda: m.state()["resting"], 15), f"Mado did not close: {m.state()}")
        self.assertEqual(m.saved(), m.pages)
        s = m.state()
        self.assertEqual((s["normal"], s["shown"], s["windows"]["normal"]), ([], False, 0))
        self.assertIsNone(m.proc.poll())
        self.assertTrue(os.path.exists(f"/proc/{engine}"), "Chromium did not stay")
        # Opened again: the same tabs, quickly, in the same Chromium.
        t0 = time.monotonic()
        m.run().wait(10)
        self.wait_urls(m, m.pages)
        self.assertTrue(wait_for(lambda: m.state()["windows"]["normal"] and m.state()["shown"], 10))
        self.assertLess(time.monotonic() - t0, 3)
        self.assertEqual(m.engine_pid(), engine)

    def test_a_warm_start_shows_nothing_until_mado_is_opened(self):
        m = self.start(args=("--warm",))
        self.assertTrue(wait_for(lambda: m.state()["ready"] and m.state()["resting"], 30))
        time.sleep(1)
        s = m.state()
        self.assertEqual((s["normal"], s["shown"], s["windows"]["normal"]), ([], False, 0))
        extra = m.home / "extra.html"
        extra.write_text("<title>extra</title>extra")
        m.run(extra.as_uri()).wait(10)
        self.wait_urls(m, [*m.pages, extra.as_uri()])
        m.run("--warm").wait(10)  # a second warm start changes nothing
        time.sleep(0.5)
        self.assertFalse(m.state()["resting"])

    # --- windows Mado did not ask for ----------------------------------------
    def page(self, m, name):
        f = m.home / f"{name}.html"
        f.write_text(f"<title>{name}</title>{name}")
        return f.as_uri()

    def test_a_notification_clicked_while_mado_is_closed_opens_in_mado(self):
        m = self.start(args=("--warm",))
        self.assertTrue(wait_for(lambda: m.state()["ready"] and m.state()["resting"], 30))
        news = self.page(m, "news")
        m.window_from_chromium(news)
        self.wait_urls(m, [*m.pages, news])
        self.assertTrue(wait_for(lambda: m.on_screen() == ["browser.py.browser.py", "mado-bar.Mado-bar"], 5))
        self.assertFalse(m.state()["resting"])

    def test_closed_while_its_tabs_come_back_leaves_no_window(self):
        m = self.start(args=("--warm",))
        self.assertTrue(wait_for(lambda: m.state()["ready"] and m.state()["resting"], 30))
        for wait in (0.3, 0.6, 1.0):
            m.run().wait(10)
            time.sleep(wait)
            m.do("quit")
            time.sleep(1.5)
            wait_for(lambda: not m.on_screen(), 5)
            self.assertEqual((m.on_screen(), m.state()["resting"]), ([], True), f"closed after {wait} s")
            self.assertEqual(m.saved(), m.pages)

    def test_the_bar_is_never_on_screen_without_its_page(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        both = ["browser.py.browser.py", "mado-bar.Mado-bar"]
        self.assertTrue(wait_for(lambda: m.on_screen() == both, 10))
        time.sleep(0.5)
        # The page goes alone, in a way Mado did not ask for; then it comes back.
        win = m.state()["windows"]["normal"]
        m.window("unmap", win)
        self.assertTrue(wait_for(lambda: m.on_screen() == [], 5), m.on_screen())
        m.window("map", win)
        self.assertTrue(wait_for(lambda: m.on_screen() == both, 5), m.on_screen())
        # Behind the home screen and back, as always.
        subprocess.run(["wmctrl", "-k", "on"], env=m.env, check=True)
        self.assertTrue(wait_for(lambda: m.on_screen() == [], 5), m.on_screen())
        time.sleep(4)  # nothing brings the bar back over the home screen
        self.assertEqual(m.on_screen(), [])
        m.run().wait(10)
        self.assertTrue(wait_for(lambda: m.on_screen() == both, 5), m.on_screen())

    # --- Chromium's own face --------------------------------------------------
    def opener(self, m):
        """A page with a link and a button that opens a window, as a sign-in does."""
        two = self.page(m, "two")
        f = m.home / "opener.html"
        f.write_text(
            f"<title>opener</title><body style='margin:0'><a href='{two}' "
            "style='position:absolute;left:0;top:0;width:200px;height:50px'>link</a>"
            f"<button onclick=\"window.open('{two}?popup','x','width=500,height=400')\" "
            "style='position:absolute;left:0;top:100px;width:200px;height:50px'>open</button>"
        )
        m.run(f.as_uri()).wait(10)
        self.assertTrue(wait_for(lambda: m.urls()[-1] == f.as_uri() and m.top_cut(), 10))
        wait_for(lambda: m.state()["normal"][-1]["title"] == "opener", 10)
        time.sleep(0.5)
        return f.as_uri(), two

    def test_a_window_a_page_opens_is_a_tab_under_mados_bar(self):
        m = self.start(names=("one",))
        self.wait_urls(m, m.pages)
        page, two = self.opener(m)
        main = m.state()["front"]
        m.click("opener.html", 50, 120)
        self.wait_urls(m, [m.pages[0], page, two + "?popup"])
        self.assertTrue(wait_for(lambda: m.state()["front"] != main and m.top_cut(), 10), m.state())
        both = ["browser.py.browser.py", "mado-bar.Mado-bar"]
        self.assertTrue(wait_for(lambda: m.on_screen() == both, 5), m.on_screen())
        # It still is the window the page opened: the two can talk, as a sign-in must.
        said = m.cdp(
            "Runtime.evaluate", {"expression": "!!window.opener", "returnByValue": True}, "page", "two.html?popup"
        )
        self.assertIs(said["result"]["value"], True)
        # Closed: back to the page that opened it. It is never saved for next time.
        m.do("closeTab")
        self.wait_urls(m, [m.pages[0], page])
        self.assertTrue(wait_for(lambda: m.state()["front"] == main and m.on_screen() == both and m.top_cut(), 5))

    def test_a_link_opened_in_a_new_window_becomes_a_tab(self):
        m = self.start(names=("one",))
        self.wait_urls(m, m.pages)
        page, two = self.opener(m)
        m.click("opener.html", 50, 20, shift=True)
        self.wait_urls(m, [m.pages[0], page, two])
        self.assertTrue(
            wait_for(lambda: m.on_screen() == ["browser.py.browser.py", "mado-bar.Mado-bar"], 5), m.on_screen()
        )

    def test_a_window_chromium_opens_while_mado_is_open_becomes_a_tab(self):
        m = self.start(names=("one",))
        self.wait_urls(m, m.pages)
        news = self.page(m, "news")
        self.assertTrue(m.window_from_chromium(news))
        self.wait_urls(m, [m.pages[0], news])

    def test_chromiums_toolbar_is_cut_off_and_its_window_stays_in_place(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        self.assertTrue(wait_for(m.top_cut, 10))
        time.sleep(1)
        win = m.state()["front"]
        subprocess.run(["wmctrl", "-i", "-r", hex(win), "-e", "0,0,40,1400,900"], env=m.env, check=True)
        time.sleep(0.3)
        self.assertTrue(wait_for(m.top_cut, 5), "Chromium's toolbar can be seen")
        m.do("private")
        self.assertTrue(wait_for(lambda: m.state()["front"] not in (0, win) and m.top_cut(), 10))

    def test_a_film_on_the_full_screen_is_whole(self):
        m = self.start(names=("one",))
        self.wait_urls(m, m.pages)
        self.assertTrue(wait_for(m.top_cut, 10))
        time.sleep(0.5)
        full = {"expression": "document.documentElement.requestFullscreen(), 0", "userGesture": True}
        m.cdp("Runtime.evaluate", full, "page", "one.html")
        self.assertTrue(wait_for(lambda: m.on_screen() == ["browser.py.browser.py"], 10), m.on_screen())
        time.sleep(0.5)
        self.assertFalse(m.cut(), "the top of the film is cut off")
        m.cdp("Runtime.evaluate", {"expression": "document.exitFullscreen(), 0"}, "page", "one.html")
        self.assertTrue(wait_for(m.top_cut, 10))

    def test_ctrl_shift_w_keeps_the_tab_in_front(self):
        m = self.start()
        self.wait_urls(m, m.pages)
        wait_for(lambda: [t["title"] for t in m.state()["normal"]] == ["one", "two", "three"], 10)
        m.do("tab2")
        time.sleep(0.5)
        m.do("closeOthers")
        self.wait_urls(m, [m.pages[1]])
        m.do("closeOthers")  # alone already: it stays
        time.sleep(0.5)
        self.assertEqual(m.urls(), [m.pages[1]])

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
    def test_chromium_listens_on_no_port_and_others_share_the_line(self):
        m = self.start()
        self.assertTrue(m.ready())
        engine = m.engine_pid()
        listening = subprocess.run(["ss", "-ltnpH"], capture_output=True, text=True).stdout
        self.assertNotIn(f"pid={engine},", listening)
        title = m.cdp(
            "Runtime.evaluate",
            {"expression": "document.title", "returnByValue": True},
            target_type="page",
            url_part="two.html",
        )
        self.assertEqual(title["result"]["value"], "two")
        self.assertEqual(m.urls(), m.pages, "Mado did not notice the visitor")

    def test_pages_are_not_told_a_robot_drives_mado(self):
        m = self.start(("one",))
        self.assertTrue(m.ready())
        said = m.cdp(
            "Runtime.evaluate",
            {"expression": "navigator.webdriver", "returnByValue": True},
            target_type="page",
            url_part="one.html",
        )
        self.assertIs(said["result"]["value"], False)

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
