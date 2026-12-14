"""Hears X properties change (the window manager's list of windows, the active window, whether
that window is fullscreen), so the home screen and the bar over apps redraw when something
happens instead of asking every moment.

Its own X connection, read from GLib's main loop. Only for processes that run GTK: GDK's X error
handler ignores errors on displays it did not open, so a watched window that vanishes is
harmless (tests/test_xwatch.py checks this).
"""

import ctypes

from gi.repository import GLib

from kuhaku_log import report  # faults go to the log instead of vanishing
from kuhaku_x11 import X, open_display

PROPERTY_NOTIFY = 28
PROPERTY_CHANGE_MASK = 1 << 22
NO_EVENT_MASK = 0


class PropertyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("atom", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("state", ctypes.c_int),
    ]


class Event(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("prop", PropertyEvent), ("pad", ctypes.c_long * 24)]


class RootWatch:
    """Calls on_change (once per burst, from the main loop) when one of the named root properties
    changes, or one of active_names on the window now in front. ok is False when there is no X
    display: the caller keeps polling as before."""

    def __init__(self, names, on_change, active_names=()):
        self.on_change = on_change
        self.pending = False
        self.active = 0
        self.interned: dict[str, int] = {}
        self.dpy = open_display()
        self.ok = bool(self.dpy)
        if not self.ok:
            return
        self.root = X.XDefaultRootWindow(self.dpy)
        self.atoms = {self.atom(n) for n in names}
        self.active_atoms = {self.atom(n) for n in active_names}
        self.net_active = self.atom("_NET_ACTIVE_WINDOW")
        X.XSelectInput(self.dpy, self.root, PROPERTY_CHANGE_MASK)
        if self.active_atoms:
            self.follow_active()
        X.XFlush(self.dpy)
        self.event = Event()
        GLib.io_add_watch(
            X.XConnectionNumber(self.dpy), GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.read
        )

    def atom(self, name):
        if name not in self.interned:
            self.interned[name] = X.XInternAtom(self.dpy, name.encode(), 0)
        return self.interned[name]

    def longs(self, win, name):
        """A 32-bit property (windows, atoms, numbers) as a list of ints; [] if unset."""
        typ, fmt, n, after = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.POINTER(ctypes.c_ubyte)()
        X.XGetWindowProperty(
            self.dpy, win, self.atom(name), 0, 1024, 0, 0,
            ctypes.byref(typ), ctypes.byref(fmt), ctypes.byref(n), ctypes.byref(after), ctypes.byref(data),
        )  # fmt: skip
        if not data:
            return []
        out = list(ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))[: n.value]) if fmt.value == 32 else []
        X.XFree(data)
        return out

    def text(self, win, name):
        """A text property (UTF-8 or Latin-1 string), as str; "" if unset."""
        typ, fmt, n, after = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.POINTER(ctypes.c_ubyte)()
        X.XGetWindowProperty(
            self.dpy, win, self.atom(name), 0, 4096, 0, 0,
            ctypes.byref(typ), ctypes.byref(fmt), ctypes.byref(n), ctypes.byref(after), ctypes.byref(data),
        )  # fmt: skip
        if not data:
            return ""
        raw = bytes(data[: n.value]) if fmt.value == 8 else b""
        X.XFree(data)
        utf8 = typ.value == self.atom("UTF8_STRING")
        return raw.decode("utf-8" if utf8 else "latin-1", errors="replace")

    def windows(self):
        """The window manager's windows in the order they were opened, as wmctrl -lx prints them:
        "0x… desktop instance.class host title" (the host is left out as "-")."""
        lines = []
        for w in self.longs(self.root, "_NET_CLIENT_LIST"):
            desk = self.longs(w, "_NET_WM_DESKTOP")
            d = -1 if desk and desk[0] & 0xFFFFFFFF == 0xFFFFFFFF else (desk[0] if desk else 0)
            inst, _, cls = self.text(w, "WM_CLASS").rstrip("\0").partition("\0")
            wmclass = f"{inst}.{cls}" if inst or cls else "N/A"
            title = self.text(w, "_NET_WM_NAME") or self.text(w, "WM_NAME") or "N/A"
            lines.append(f"0x{w:08x} {d:2d} {wmclass} - {title}")
        return lines

    def active_window(self):
        got = self.longs(self.root, "_NET_ACTIVE_WINDOW")
        return got[0] if got else 0

    def has_state(self, win, state):
        """True when the window's _NET_WM_STATE holds this state (e.g. _NET_WM_STATE_FULLSCREEN)."""
        return bool(win) and self.atom(state) in self.longs(win, "_NET_WM_STATE")

    def follow_active(self):
        """Listen to the window in front (and stop listening to the one before)."""
        now = self.active_window()
        if now == self.active:
            return
        if self.active:
            X.XSelectInput(self.dpy, self.active, NO_EVENT_MASK)
        if now:
            X.XSelectInput(self.dpy, now, PROPERTY_CHANGE_MASK)
        self.active = now

    def read(self, _fd, cond):
        if cond & (GLib.IO_HUP | GLib.IO_ERR):
            return False  # the display is gone: the session is ending
        try:
            while X.XPending(self.dpy):
                X.XNextEvent(self.dpy, ctypes.byref(self.event))
                if self.event.type != PROPERTY_NOTIFY:
                    continue
                win, atom = self.event.prop.window, self.event.prop.atom
                if win == self.root and atom == self.net_active and self.active_atoms:
                    self.follow_active()
                hit = (win == self.root and atom in self.atoms) or (win == self.active and atom in self.active_atoms)
                if hit and not self.pending:
                    self.pending = True
                    GLib.timeout_add(40, self.fire)  # a burst of changes (a window opening) is one redraw
            X.XFlush(self.dpy)
        except Exception:
            report()
        return True

    def fire(self):
        self.pending = False
        try:
            self.on_change()
        except Exception:
            report()
        return False
