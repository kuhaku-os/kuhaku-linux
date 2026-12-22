"""The breathing dots drawn over the home screen: the page's list is read safely."""

import ctypes
import os
import subprocess
import sys
import unittest
from pathlib import Path

import kuhaku_dots
from uitests.mado_run import find_xvfb

ROOT = Path(__file__).resolve().parent.parent

# Run on the hidden screen: a page under the dots, one real click (XTest) in its middle.
CLICK = """
import ctypes
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk
import kuhaku_dots

win = Gtk.Window(type=Gtk.WindowType.POPUP)
win.move(40, 40)
win.resize(200, 120)
button = Gtk.Button(label="page")
dots = kuhaku_dots.Dots(button)
win.add(dots.overlay)
hits = []
loop = GLib.MainLoop()
button.connect("clicked", lambda *_: (hits.append(1), GLib.timeout_add(200, loop.quit)))
x11, xtest = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
x11.XOpenDisplay.restype = ctypes.c_void_p
dpy = ctypes.c_void_p(x11.XOpenDisplay(None))

def move():
    ox, oy = win.get_window().get_origin()[1:]
    xtest.XTestFakeMotionEvent(dpy, -1, ox + 100, oy + 60, 0)
    x11.XFlush(dpy)
    GLib.timeout_add(150, press)

def press():
    xtest.XTestFakeButtonEvent(dpy, 1, 1, 0)
    xtest.XTestFakeButtonEvent(dpy, 1, 0, 30)
    x11.XFlush(dpy)

win.show_all()
GLib.timeout_add(300, move)
GLib.timeout_add(5000, loop.quit)  # the click never arrived
loop.run()
print(f"window={dots.area.get_has_window()} hits={len(hits)}")
"""


class Dots(unittest.TestCase):
    def test_colors(self):
        self.assertEqual(kuhaku_dots.parse_color("rgb(255, 0, 0)"), (1.0, 0.0, 0.0, 1.0))
        self.assertEqual(kuhaku_dots.parse_color("rgba(0, 0, 255, 0.5)")[3], 0.5)
        self.assertEqual(len(kuhaku_dots.parse_color("nonsense")), 4)

    def test_bad_entries_are_dropped(self):
        dots = kuhaku_dots.clean([[1, 2, 1.5, 30, 0, "rgb(1,2,3)"], [1, 2, 0, 0, 0, ""], ["x"], None, [1, 2]])
        self.assertEqual(len(dots), 1)
        self.assertEqual(dots[0][:4], (1.0, 2.0, 1.5, 30.0))

    def test_breath_stays_in_range(self):
        values = [kuhaku_dots.breath(t / 10) for t in range(30)]
        self.assertAlmostEqual(max(values), 1.0, places=2)
        self.assertGreaterEqual(min(values), 0.15 - 1e-9)

    def test_the_layer_lets_clicks_through(self):
        """Lesson 22: the dots' layer had a window of its own and swallowed every left click on the
        home screen, top bar included. Clicked on a hidden screen: on the real one a moving mouse or
        a window on top took the click now and then, and the test clicked in the user's session."""
        xvfb = find_xvfb()
        if not xvfb:
            self.skipTest("no Xvfb")
        try:
            ctypes.CDLL("libXtst.so.6")
        except OSError:
            self.skipTest("no XTest")
        r, w = os.pipe()
        server = subprocess.Popen(
            [xvfb, "-displayfd", str(w), "-screen", "0", "800x600x24", "-nolisten", "tcp"],
            pass_fds=(w,),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(w)
        try:
            with os.fdopen(r) as f:
                number = f.readline().strip()  # said once the screen is ready
            self.assertTrue(number, "the hidden screen did not start")
            env = dict(os.environ, DISPLAY=":" + number, GDK_BACKEND="x11", NO_AT_BRIDGE="1")
            env.pop("XAUTHORITY", None)
            done = subprocess.run(
                [sys.executable, "-c", CLICK], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30
            )
        finally:
            server.terminate()
            server.wait(10)
        self.assertEqual(done.stdout.strip(), "window=False hits=1", done.stderr)


if __name__ == "__main__":
    unittest.main()
