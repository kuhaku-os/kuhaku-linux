#!/usr/bin/env python3
"""Kūhaku asks before an AI sends mail in your name: the message, and one key.

The screen dims to who it goes to and what it says. Enter sends it, Escape does not. Only real
keys, clicks and touches count: ones pressed by a program (XTest, XSendEvent) are ignored, so
neither Claude nor another program can say yes for you. No answer in five minutes means no.

    kuhaku-approve.py < {"title": …, "lines": [[label, text], …], "body": …}

It prints "yes" when you said yes; anything else, a crash included, means no. kuhaku-guard.py calls it.
"""

import json
import os
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kuhaku_log import report  # faults go to the log instead of vanishing

WAIT = 300  # seconds without an answer: no
SETTLE = 700  # ms before a yes counts, so Enter meant for another window never sends mail
COLORS = ("#121212", "#ececec", "#9a9a9a", "#f0705a")  # always dark, as the password window


def from_a_person(event):
    """True for a key, click or touch from a real device; False for one made by a program."""
    if event is None:
        return False
    device = event.get_source_device()
    return bool(device) and not event.any.send_event and "xtest" not in (device.get_name() or "").lower()


class Ask:
    def __init__(self, what):
        self.answer = False
        self.ready = False
        bg, fg, muted, accent = COLORS
        css = Gtk.CssProvider()
        css.load_from_data(
            f"""
            window, scrolledwindow, viewport {{ background: {bg}; }}
            * {{ font-family: "Inter", sans-serif; font-weight: 300; }}
            #title {{ color: {fg}; font-size: 26px; font-weight: 200; }}
            #label {{ color: {muted}; font-size: 15px; }}
            #text {{ color: {fg}; font-size: 15px; }}
            #body {{ color: {fg}; font-size: 17px; }}
            button {{ background: transparent; border: none; box-shadow: none; padding: 10px 0; }}
            button label {{ color: {muted}; font-size: 17px; }}
            #yes label {{ color: {accent}; }}
        """.encode()
        )
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        w = self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL, title="Kūhaku asks")
        w.set_decorated(False)
        w.set_keep_above(True)
        w.set_skip_taskbar_hint(True)
        display = Gdk.Display.get_default()
        g = (display.get_primary_monitor() or display.get_monitor(0)).get_geometry()
        w.move(g.x, g.y)
        w.set_default_size(g.width, g.height)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        side = max(24, (g.width - 900) // 2)
        box.set_margin_start(side)
        box.set_margin_end(side)
        box.set_margin_top(g.height // 8)
        box.set_margin_bottom(g.height // 12)
        w.add(box)

        def label(text, name):
            out = Gtk.Label(label=text, name=name, xalign=0, yalign=0)
            out.set_line_wrap(True)
            out.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)  # a long address never widens the window
            return out

        title = label(what["title"], "title")
        title.set_margin_bottom(18)
        box.pack_start(title, False, False, 0)
        # Everything scrolls together, so a long list of people never pushes the answers off the screen.
        inside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for name, text in what["lines"]:
            row = Gtk.Box(spacing=18)
            tag = label(name, "label")
            tag.set_size_request(90, -1)
            row.pack_start(tag, False, False, 0)
            row.pack_start(label(text, "text"), True, True, 0)
            inside.pack_start(row, False, False, 0)
        body = label(what["body"], "body")
        body.set_margin_top(22)
        inside.pack_start(body, False, False, 0)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_overlay_scrolling(False)  # more below is always visible
        self.scroll.add(inside)
        box.pack_start(self.scroll, True, True, 0)

        answers = Gtk.Box(spacing=48)
        yes = what.get("yes") or "send"
        for text, name, value in ((f"Enter to {yes}", "yes", True), (f"Esc to not {yes}", "no", False)):
            b = Gtk.Button(label=text, name=name)
            b.set_can_focus(False)
            b.connect("clicked", self.clicked, value)
            answers.pack_start(b, False, False, 0)
        box.pack_start(answers, False, False, 0)

        w.connect("key-press-event", self.on_key)
        w.connect("delete-event", lambda *_: self.finish(False) or True)
        w.show_all()
        w.present()
        GLib.timeout_add(150, self.grab)
        GLib.timeout_add(SETTLE, self.settle)
        GLib.timeout_add_seconds(WAIT, lambda: self.finish(False))

    def settle(self):
        self.ready = True
        return False

    def grab(self):
        self.win.present()
        seat = Gdk.Display.get_default().get_default_seat()
        seat.grab(self.win.get_window(), Gdk.SeatCapabilities.KEYBOARD, False, None, None, None)
        return False

    def say(self, value, event):
        """No always counts; yes only from a person, once the window has been there a moment."""
        if not value:
            self.finish(False)
        elif self.ready and from_a_person(event):
            self.finish(True)

    def clicked(self, _button, value):
        self.say(value, Gtk.get_current_event())

    def on_key(self, _w, ev):
        if ev.keyval == Gdk.KEY_Escape:
            self.say(False, None)
        elif ev.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.say(True, Gtk.get_current_event())
        elif ev.keyval in (Gdk.KEY_Down, Gdk.KEY_Up, Gdk.KEY_Page_Down, Gdk.KEY_Page_Up, Gdk.KEY_space):
            step = 60 if ev.keyval in (Gdk.KEY_Down, Gdk.KEY_Up) else 400
            up = ev.keyval in (Gdk.KEY_Up, Gdk.KEY_Page_Up)
            at = self.scroll.get_vadjustment()
            at.set_value(at.get_value() + (-step if up else step))
        return True

    def finish(self, value):
        self.answer = value
        Gdk.Display.get_default().get_default_seat().ungrab()
        self.win.destroy()
        Gtk.main_quit()
        return False


def main():
    if not Gtk.init_check(None)[0]:
        return 1  # no screen to ask on: no
    ask = Ask(json.load(sys.stdin))
    Gtk.main()
    if ask.answer:
        print("yes")
    return 0 if ask.answer else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        report()
        sys.exit(1)
