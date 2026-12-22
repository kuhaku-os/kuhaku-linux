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
        self.assertIn("self.follow(w)", body)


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
