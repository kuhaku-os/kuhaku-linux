"""The X property watch that replaced polling in the home screen and the bar over apps, against a
real X server (CI runs it under Xvfb). Only a test property of its own is changed on the root
window, so the live computer is never disturbed."""

import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HAVE_X = bool(os.environ.get("DISPLAY"))
if HAVE_X:
    import ctypes

    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    from kuhaku_x11 import X, open_display
    from kuhaku_xwatch import RootWatch


def spin(seconds, until=lambda: False):
    ctx = GLib.MainContext.default()
    end = time.time() + seconds
    while time.time() < end and not until():
        ctx.iteration(False)
        time.sleep(0.01)


@unittest.skipUnless(HAVE_X, "needs an X display")
class RootWatchTest(unittest.TestCase):
    def setUp(self):
        Gtk.Window().realize()  # GDK's X error handler in place, as in the processes that use the watch
        self.calls = []
        self.watch = RootWatch(("_KUHAKU_TEST_WATCH",), lambda: self.calls.append(1))
        self.assertTrue(self.watch.ok)
        self.other = open_display()

    def tearDown(self):
        root = X.XDefaultRootWindow(self.other)
        X.XDeleteProperty(self.other, root, X.XInternAtom(self.other, b"_KUHAKU_TEST_WATCH", 0))
        X.XFlush(self.other)

    def change(self, value):
        root = X.XDefaultRootWindow(self.other)
        atom = X.XInternAtom(self.other, b"_KUHAKU_TEST_WATCH", 0)
        X.XChangeProperty(self.other, root, atom, 31, 8, 0, value, len(value))
        X.XFlush(self.other)

    def test_a_change_is_heard_once_per_burst(self):
        for v in (b"a", b"b", b"c"):
            self.change(v)
        spin(1.0, lambda: bool(self.calls))
        spin(0.2)
        self.assertEqual(self.calls, [1])
        self.change(b"d")
        spin(1.0, lambda: len(self.calls) > 1)
        self.assertEqual(self.calls, [1, 1])

    def test_a_vanished_window_is_harmless(self):
        # In a process of its own, as the home screen is: other tests here put their own X error
        # handlers in place, and GDK's (which ignores errors on displays it did not open) is the one meant.
        code = (
            "import gi; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk; Gtk.Window().realize()\n"
            "import ctypes; from kuhaku_x11 import X, open_display; from kuhaku_xwatch import RootWatch\n"
            "X.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]\n"
            "o = open_display(); w = X.XCreateSimpleWindow(o, X.XDefaultRootWindow(o), 0, 0, 1, 1, 0, 0, 0)\n"
            "X.XFlush(o); X.XDestroyWindow(o, w); X.XSync(o, 0)\n"
            "r = RootWatch(('_KUHAKU_TEST_WATCH',), print, active_names=('_NET_WM_STATE',))\n"
            "X.XSelectInput(r.dpy, w, 1 << 22)\n"
            "assert r.longs(w, '_NET_WM_STATE') == [] and not r.has_state(w, '_NET_WM_STATE_FULLSCREEN')\n"
            "X.XSync(r.dpy, 0); print('alive')\n"
        )
        run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30, cwd=ROOT)
        self.assertIn("alive", run.stdout, run.stderr)

    @unittest.skipUnless(shutil.which("wmctrl"), "needs wmctrl to compare with")
    def test_windows_read_from_x_match_wmctrl(self):
        out = subprocess.run(["wmctrl", "-lx"], capture_output=True, text=True, timeout=5).stdout
        theirs = [line.split(None, 4) for line in out.splitlines()]
        mine = [line.split(None, 4) for line in self.watch.windows()]
        strip = lambda rows: [(r[0], r[1], r[2], r[4] if len(r) > 4 else "") for r in rows]
        self.assertEqual(strip(mine), strip(theirs))

    def test_reads_the_active_window(self):
        self.assertIsInstance(self.watch.active_window(), int)


if HAVE_X:
    X.XDeleteProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
