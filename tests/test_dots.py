"""The breathing dots drawn over the home screen: the page's list is read safely."""

import unittest

import kuhaku_dots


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
        home screen, top bar included."""
        import os

        if not os.environ.get("DISPLAY"):
            self.skipTest("no screen")
        import ctypes

        from gi.repository import GLib, Gtk

        win = Gtk.Window(type=Gtk.WindowType.POPUP)
        win.move(40, 40)
        win.resize(200, 120)
        button = Gtk.Button(label="page")
        dots = kuhaku_dots.Dots(button)
        self.assertFalse(dots.area.get_has_window())
        win.add(dots.overlay)
        win.show_all()
        hits = []
        button.connect("clicked", lambda *_: hits.append(1))
        x11 = ctypes.CDLL("libX11.so.6")
        try:
            xtest = ctypes.CDLL("libXtst.so.6")
        except OSError:
            self.skipTest("no XTest")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        dpy = ctypes.c_void_p(x11.XOpenDisplay(None))
        loop = GLib.MainLoop()

        def click():
            ox, oy = win.get_window().get_origin()[1:]
            xtest.XTestFakeMotionEvent(dpy, -1, ox + 100, oy + 60, 0)
            x11.XFlush(dpy)
            GLib.timeout_add(150, press)
            return False

        def press():
            xtest.XTestFakeButtonEvent(dpy, 1, 1, 0)
            xtest.XTestFakeButtonEvent(dpy, 1, 0, 30)
            x11.XFlush(dpy)
            GLib.timeout_add(500, loop.quit)
            return False

        GLib.timeout_add(500, click)
        loop.run()
        win.destroy()
        x11.XCloseDisplay(dpy)
        self.assertEqual(hits, [1])


if __name__ == "__main__":
    unittest.main()
