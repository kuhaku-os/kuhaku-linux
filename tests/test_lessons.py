"""Lessons learned, kept as tests so the same fault cannot come back (see LESSONS.md).

Each test here stands for something that once went wrong in Kūhaku. When a new kind of fault is
found and fixed, a lesson is added to LESSONS.md and, where it can be checked, a test here.
"""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAST_TIMERS = ROOT / "dev" / "fast-timers.txt"
# A timer under a second: GLib.timeout_add(N, …), a QTimer's .start(N), a page's setInterval(…, N).
FAST = re.compile(
    r"timeout_add\(\s*([0-9]{1,3})\s*,|\.start\(\s*([0-9]{1,3})\s*\)|setInterval\([^;]*,\s*([0-9]{1,3})\s*\)"
)
SKIP = ("lib/", "ide/vendor/", "tests/", "uitests/", "design/", "os/image/", "dev/")


def tracked():
    out = subprocess.run(["git", "ls-files", "*.py", "*.js", "*.html"], cwd=ROOT, capture_output=True, text=True)
    files = [f for f in out.stdout.splitlines() if not f.startswith(SKIP)]
    for extra in ("kuhaku-watchdog", "kuhaku-session"):
        if (ROOT / extra).exists():
            files.append(extra)
    return files


def fast_timers():
    """Every timer under a second, as "file: line of code" (no line number, so edits elsewhere do not matter)."""
    found = set()
    for f in tracked():
        try:
            text = (ROOT / f).read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            m = FAST.search(line)
            if m and next(g for g in m.groups() if g) != "0":
                found.add(f"{f}: {line.strip().split('  #', 1)[0].rstrip()}")
    return found


def allowed():
    if not FAST_TIMERS.exists():
        return set()
    return {
        line.split("  #", 1)[0].rstrip()
        for line in FAST_TIMERS.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    }


class Lessons(unittest.TestCase):
    def test_no_new_polling(self):
        """Lesson 1 (2026-12): the bar over apps started xprop three times every 0.8 s, the home
        screen wmctrl every 1.5 s, the on-screen level read sysfs every 150 ms, all day. A timer
        under a second must be an animation, a one-shot, or bounded; anything that waits for a
        change hears it (kuhaku_xwatch, Gio file monitors, D-Bus signals)."""
        new = sorted(fast_timers() - allowed())
        self.assertFalse(
            new,
            "A new timer under a second. Make it hear the change instead (see LESSONS.md, lesson 1);"
            " if it is an animation, a one-shot or ends by itself, add the line to dev/fast-timers.txt"
            " with the reason after '  #':\n  " + "\n  ".join(new),
        )

    def test_no_endless_page_animation_on_the_home_screen(self):
        """Lesson 16: an endless animation is drawn by GTK over the page (kuhaku_dots.py)."""
        import re

        css = (ROOT / "home" / "home.css").read_text()
        # Shown only while the microphone listens or records: short and asked for.
        allowed = {".mic.rec", ".mic.voice.listening"}
        for rule in re.findall(r"([^{}]+)\{([^{}]*infinite[^{}]*)\}", css):
            selector = rule[0].strip().splitlines()[-1].strip()
            self.assertIn(selector, allowed, f"endless page animation on {selector}: draw it in kuhaku_dots.py")

    def test_fast_timer_list_has_no_stale_lines(self):
        gone = sorted(allowed() - fast_timers())
        self.assertFalse(gone, "dev/fast-timers.txt lists timers that are no longer there:\n  " + "\n  ".join(gone))


if __name__ == "__main__":
    unittest.main()


class MadoBar(unittest.TestCase):
    def test_a_missing_bar_is_put_back(self):
        """Lesson 13: Mado's page once showed with no bar, and nothing looked again."""
        src = (ROOT / "browser.py").read_text()
        body = src.split("def find_windows", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("not self.bar.isVisible()", body)
        self.assertIn("self.agree_soon()", body)
        agree = src.split("def agree(", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("self.follow(w)", agree)
        self.assertIn("self.bar.hide()", agree)  # lesson 50: nor is a bar ever left without its page


class HelpersOutliveTheTurn(unittest.TestCase):
    def test_claude_code_waits_for_background_helpers(self):
        """Lesson 14: six helpers were stopped 10 minutes after Claude's last words, unseen."""
        for f in ("kuhaku_claude.py", "tsukuru_chat.py"):
            self.assertIn("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS", (ROOT / f).read_text(), f)


class SessionsKnowHowToWait(unittest.TestCase):
    def test_tsukuru_sessions_know_how_to_wait(self):
        """Lesson 18: every Tsukuru session (Claude, ChatGPT, Gemini) is told not to loop on pgrep -f."""
        src = (ROOT / "tsukuru_chat.py").read_text()
        self.assertIn("pgrep -f", src.split("WAIT_NOTE = (", 1)[1].split("\n)", 1)[0])
        self.assertEqual(src.count("WAIT_NOTE, rules)"), 3)


class SecurityChecks(unittest.TestCase):
    def test_security_checks_need_no_missing_tools(self):
        """Lesson 19: Kansei's security page reads facts itself instead of guessing."""
        src = (ROOT / "kansei.py").read_text()
        self.assertNotIn("mokutil", src)
        self.assertNotIn("this Mac", src)
        self.assertIn("apt-get install -y -q ufw", src)  # the firewall button brings its own firewall
        # ...and starts its service, which is what Kansei and the network watch look at
        self.assertIn("ufw --force enable && systemctl enable ufw && systemctl restart ufw", src)
        self.assertIn("can_read_system_log()", src)  # an unreadable journal is not "no failed logins"


class OverviewDrawKeepsItsNames(unittest.TestCase):
    def test_overview_draw_assigns_each_name_once(self):
        """The overview's draw() reused "r" (corner radius) for the Close-all rect; with one or two
        apps open that was None, every frame of the pick animation crashed, and the invisible
        full-screen overview stayed up eating every click."""
        import ast

        tree = ast.parse((ROOT / "gestures_overview.py").read_text())
        draw = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "draw")
        names = [
            t.id for n in ast.walk(draw) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)
        ]
        self.assertEqual(names.count("r"), 1)

    @staticmethod
    def gestures():
        import importlib.util
        import sys

        sys.path.insert(0, str(ROOT))
        spec = importlib.util.spec_from_file_location("kuhaku_gestures", ROOT / "kuhaku-gestures.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_swipe_screens_go_away_when_nobody_uses_them(self):
        """Lesson 21: a lost end of a swipe left a full-screen window up that ate every click."""
        from types import SimpleNamespace

        from gestures_overview import Overview

        def ov(**kw):
            base = dict(visible=True, open=False, picking=None, touched=100.0)
            return SimpleNamespace(**{**base, **kw})

        self.assertTrue(Overview.stuck(ov(), 105))  # half out, no finger for 5 s
        self.assertFalse(Overview.stuck(ov(), 102))  # a finger still on the pad
        self.assertFalse(Overview.stuck(ov(open=True), 160))  # fully out, someone choosing
        self.assertTrue(Overview.stuck(ov(open=True), 230))  # fully out, forgotten
        self.assertTrue(Overview.stuck(ov(open=True, picking=1), 105))  # a pick that never landed
        self.assertFalse(Overview.stuck(ov(visible=False), 1000))

        g = self.gestures()
        freed = []
        deck = SimpleNamespace(
            win=SimpleNamespace(get_visible=lambda: True),
            touched=100.0,
            ov=SimpleNamespace(stuck=lambda now: False),
            unstick=lambda: freed.append(1),
        )
        from unittest import mock

        with mock.patch.object(g.time, "monotonic", return_value=106.0):
            self.assertTrue(g.Deck.guard(deck))
        self.assertEqual(freed, [1])
        src = (ROOT / "kuhaku-gestures.py").read_text()
        self.assertIn("GLib.timeout_add(1000, self.guard)", src)

    def test_a_fault_in_the_overview_animation_hides_it(self):
        from types import SimpleNamespace

        from gestures_overview import Overview

        hidden = []

        def boom():
            raise RuntimeError("a bad frame")

        ov = SimpleNamespace(move=boom, anim=5, picking=2, hide=lambda: hidden.append(1))
        self.assertFalse(Overview.step(ov))
        self.assertEqual(hidden, [1])
        self.assertIsNone(ov.anim)

    def test_ctrl_alt_backspace_frees_the_screen(self):
        src = (ROOT / "kuhaku-watchdog").read_text()
        restart = src.split('if [ "${1:-}" = restart ]; then', 1)[1].split("\nfi\n", 1)[0]
        self.assertIn("kill -USR2", restart)
        self.assertIn("kuhaku-gestures.py", restart)
        self.assertIn("signal.SIGUSR2, deck.unstick", (ROOT / "kuhaku-gestures.py").read_text())


class ClaudeCodeUpdates(unittest.TestCase):
    def test_claude_code_is_kept_up_to_date(self):
        src = (ROOT / "kuhaku.py").read_text()
        self.assertIn('"update"]', src)
        self.assertRegex(src, r"timeout_add_seconds\(\d+, self\.update_claude\)")

    def test_menus_show_the_models_claude_code_offers(self):
        import sys

        sys.path.insert(0, str(ROOT))
        import claude_models

        line = '{"type":"control_response","response":{"subtype":"success","response":{"claude_code_version":"9","models":[{"value":"opus","resolvedModel":"claude-opus-9-9"},{"value":"claude-opus-5-5","resolvedModel":"claude-opus-5-5","overflow":true}]}}}'
        self.assertEqual(claude_models.parse(["noise", line]), {"version": "9", "models": {"opus": "claude-opus-9-9"}})
        self.assertIn("claude_models.resolved()", (ROOT / "kuhaku_claude.py").read_text())


class KeyboardOnly(unittest.TestCase):
    def test_the_home_screen_works_without_a_mouse(self):
        css = (ROOT / "home" / "home.css").read_text()
        self.assertRegex(css, r":focus-visible \{ outline:[^;]*!important")  # no control hides where focus is
        ring = re.search(r"^(:is\(.*):focus-visible \{ outline:[^;]*!important", css, re.M).group(1)
        self.assertIn(":not(input)", ring)  # a field shows its caret and hairline, never a ring
        js = (ROOT / "home" / "core.js").read_text()
        self.assertIn("e.key === 'F6'", js)  # F6 reaches the top bar
        self.assertIn("const BARS = ['.lead', '.status']", js)

    def test_a_pinch_never_zooms_the_home_screen(self):
        self.assertRegex((ROOT / "kuhaku.py").read_text(), r'connect\("event", .*TOUCHPAD_PINCH')
        self.assertIn("e.touches.length > 1", (ROOT / "home" / "core.js").read_text())


class AnInstalledPageIsShown(unittest.TestCase):
    """Lesson 49: a fix of the page is on the screen once installed; Python beside it needs a restart."""

    def test_only_a_change_of_the_page_alone_is_loaded_at_once(self):
        import importlib.machinery
        import importlib.util
        import os
        import tempfile
        from unittest import mock

        loader = importlib.machinery.SourceFileLoader("dev_install", str(ROOT / "dev" / "install"))
        spec = importlib.util.spec_from_loader("dev_install", loader)
        assert spec
        install = importlib.util.module_from_spec(spec)
        with mock.patch("sys.dont_write_bytecode", True):
            loader.exec_module(install)
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HOME": home}):
            os.environ.pop("KUHAKU_HOME", None)
            fifo = Path(home) / ".local/state/kuhaku/kuhaku.fifo"
            fifo.parent.mkdir(parents=True)
            os.mkfifo(fifo)
            fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
            try:
                self.assertFalse(install.show_new_page([]))
                self.assertFalse(install.show_new_page(["home/core.js", "kuhaku.py"]))
                self.assertTrue(install.show_new_page(["home/core.js", "index.html", "LESSONS.md", "tests/test_x.py"]))
                self.assertEqual(os.read(fd, 100), b"page\n")
            finally:
                os.close(fd)
        self.assertIn('parts == ["page"]', (ROOT / "kuhaku.py").read_text())
