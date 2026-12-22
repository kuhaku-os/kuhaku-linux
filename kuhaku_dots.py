"""The breathing dots, drawn by GTK on top of the home screen instead of by the page.

Every frame the page redraws costs the web engine a round of work across its processes: the
dots breathing at 12 frames a second inside the page woke the processor about 500 times a
second while Claude worked. Drawn here, over the page, the same breathing costs about 40.

The page still lays the dots out and takes their clicks: it makes its own dots clear and
tells where they are (x, y, width, height, corner radius, colour) whenever that changes
(home/core.js, "dots"). An empty list stops the breathing here altogether.
"""

import math
import re
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

FRAME_MS = 83  # 12 frames a second, as the page breathed
PERIOD = 1.4  # seconds for one breath


def parse_color(text):
    """'rgb(r, g, b)' or 'rgba(r, g, b, a)' from getComputedStyle -> (r, g, b, a) in 0..1."""
    nums = [float(n) for n in re.findall(r"[\d.]+", text or "")]
    if len(nums) < 3:
        return (0.85, 0.2, 0.2, 1.0)
    a = nums[3] if len(nums) > 3 else 1.0
    return (nums[0] / 255, nums[1] / 255, nums[2] / 255, a)


def breath(t):
    """The page's breathing curve: opacity from 0.15 to 1 and back in PERIOD seconds."""
    return 0.575 + 0.425 * math.cos(t / PERIOD * 2 * math.pi)


def clean(dots):
    """The page's list, checked: [(x, y, w, h, radius, (r, g, b, a)), ...]."""
    out = []
    for d in dots or []:
        try:
            x, y, w, h, r = (float(v) for v in d[:5])
            if w > 0 and h > 0:
                out.append((x, y, w, h, max(0.0, r), parse_color(d[5] if len(d) > 5 else "")))
        except (TypeError, ValueError):
            continue
    return out


class Dots:
    """A clear layer over the web view that only ever paints the dots the page asked for."""

    def __init__(self, view):
        self.overlay = Gtk.Overlay()
        self.overlay.add(view)
        self.area = Gtk.DrawingArea()
        # No window of its own: GTK's pass-through only covers the overlay's window, and a child
        # window inside it still took every left click and gave it to nobody (lesson 22).
        self.area.set_has_window(False)
        self.area.set_app_paintable(True)
        self.overlay.add_overlay(self.area)
        self.overlay.set_overlay_pass_through(self.area, True)  # clicks go to the page beneath
        self.area.connect("draw", self.draw)
        self.dots = []
        self.timer = 0
        self.start = time.monotonic()

    def set(self, dots):
        old, self.dots = self.dots, clean(dots)
        for x, y, w, h, *_ in old + self.dots:
            self.area.queue_draw_area(int(x) - 1, int(y) - 1, int(w) + 3, int(h) + 3)
        if self.dots and not self.timer:
            self.timer = GLib.timeout_add(83, self.tick)  # FRAME_MS
        elif not self.dots and self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def tick(self):
        if not self.dots:
            self.timer = 0
            return False
        for x, y, w, h, *_ in self.dots:
            self.area.queue_draw_area(int(x) - 1, int(y) - 1, int(w) + 3, int(h) + 3)
        return True

    def draw(self, _area, cr):
        o = breath(time.monotonic() - self.start)
        for x, y, w, h, r, (cr_, cg, cb, ca) in self.dots:
            cr.set_source_rgba(cr_, cg, cb, ca * o)
            r = min(r, w / 2, h / 2)
            if r <= 0.5:
                cr.rectangle(x, y, w, h)
            else:
                cr.new_sub_path()
                cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
                cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
                cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
                cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
                cr.close_path()
            cr.fill()
        return False
