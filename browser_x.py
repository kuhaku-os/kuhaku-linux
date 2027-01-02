"""Mado's windows on X: Chromium's window placed under Mado's bar, the two kept together,
and Mado's own keys taken before Chromium sees them.

Chromium stays an ordinary window the window manager looks after (so its menus, pickers and
popups work as anywhere), placed so that its own tab strip and address bar sit above the top
of the screen, under Mado's bar. The bar is a window of its own, transient for Chromium's, so
the window manager stacks and raises the two together.

All the C signatures come from kuhaku_x11 (the one place for them); the few extra ones Mado
needs are declared here, with exact types.
"""

import ctypes
import ctypes.util

from kuhaku_x11 import X, open_display  # noqa: F401  (open_display is part of this module's use)

vp, ul = ctypes.c_void_p, ctypes.c_ulong
X.XMoveResizeWindow.argtypes = [vp, ul, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
X.XSetTransientForHint.argtypes = [vp, ul, ul]
X.XIconifyWindow.argtypes = [vp, ul, ctypes.c_int]
X.XDefaultScreen.argtypes = [vp]
X.XMapWindow.argtypes = [vp, ul]
X.XUnmapWindow.argtypes = [vp, ul]
X.XGrabKey.argtypes = [vp, ctypes.c_int, ctypes.c_uint, ul, ctypes.c_int, ctypes.c_int, ctypes.c_int]
X.XUngrabKey.argtypes = [vp, ctypes.c_int, ctypes.c_uint, ul]
X.XkbKeycodeToKeysym.restype = ul
X.XkbKeycodeToKeysym.argtypes = [vp, ctypes.c_ubyte, ctypes.c_int, ctypes.c_int]
X.XKeysymToString.restype = ctypes.c_char_p
X.XKeysymToString.argtypes = [ul]
X.XQLength.argtypes = [vp]
X.XGetGeometry.argtypes = [
    vp, ul, ctypes.POINTER(ul), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
    ctypes.POINTER(ctypes.c_uint),
]  # fmt: skip
X.XSetErrorHandler.argtypes = [vp]
X.XSetErrorHandler.restype = vp

X.XTranslateCoordinates.argtypes = [
    vp, ul, ul, ctypes.c_int, ctypes.c_int,
    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ul),
]  # fmt: skip


class Rect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short), ("w", ctypes.c_ushort), ("h", ctypes.c_ushort)]


X.XDeleteProperty.argtypes = [vp, ul, ul]

XEXT = ctypes.CDLL(ctypes.util.find_library("Xext") or "libXext.so.6")
XEXT.XShapeCombineRectangles.argtypes = [
    vp, ul, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(Rect), ctypes.c_int, ctypes.c_int, ctypes.c_int,
]  # fmt: skip
XEXT.XShapeCombineMask.argtypes = [vp, ul, ctypes.c_int, ctypes.c_int, ctypes.c_int, ul, ctypes.c_int]
XEXT.XShapeGetRectangles.restype = ctypes.POINTER(Rect)
XEXT.XShapeGetRectangles.argtypes = [vp, ul, ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
XEXT.XShapeSelectInput.argtypes = [vp, ul, ul]
XEXT.XShapeQueryExtension.argtypes = [vp, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]

XA_ATOM, XA_CARDINAL, XA_WINDOW, XA_STRING = 4, 6, 33, 31
PROP_REPLACE = 0
CREATE_NOTIFY = 16
KEY_PRESS, KEY_RELEASE, DESTROY_NOTIFY, UNMAP_NOTIFY, MAP_NOTIFY = 2, 3, 17, 18, 19
CONFIGURE_NOTIFY, PROPERTY_NOTIFY, CLIENT_MESSAGE = 22, 28, 33
KEY_PRESS_MASK = 1 << 0
STRUCTURE_NOTIFY_MASK = 1 << 17
SUBSTRUCTURE_NOTIFY_MASK = 1 << 19
PROPERTY_CHANGE_MASK = 1 << 22
SHIFT, LOCK, CONTROL, MOD1, MOD2, MOD4 = 1, 2, 4, 8, 16, 64  # Mod1 is Alt, Mod2 NumLock, Mod4 Super
GRAB_ASYNC = 1


class AnyEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ul), ("send_event", ctypes.c_int), ("display", vp), ("window", ul)]


class PropertyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ul),
        ("send_event", ctypes.c_int),
        ("display", vp),
        ("window", ul),
        ("atom", ul),
        ("time", ul),
        ("state", ctypes.c_int),
    ]


class KeyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ul),
        ("send_event", ctypes.c_int),
        ("display", vp),
        ("window", ul),
        ("root", ul),
        ("subwindow", ul),
        ("time", ul),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("x_root", ctypes.c_int),
        ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint),
        ("keycode", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


class ClientEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ul),
        ("send_event", ctypes.c_int),
        ("display", vp),
        ("window", ul),
        ("message_type", ul),
        ("format", ctypes.c_int),
        ("data", ctypes.c_long * 5),
    ]


class CreateEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ul),
        ("send_event", ctypes.c_int),
        ("display", vp),
        ("parent", ul),
        ("window", ul),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("border_width", ctypes.c_int),
        ("override_redirect", ctypes.c_int),
    ]


class Event(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_int),
        ("any", AnyEvent),
        ("key", KeyEvent),
        ("prop", PropertyEvent),
        ("client", ClientEvent),
        ("create", CreateEvent),
        ("pad", ctypes.c_long * 24),
    ]


# A window that is gone between asking and doing is no fault: X errors are counted, not fatal.
_errors = [0]


@ctypes.CFUNCTYPE(ctypes.c_int, vp, vp)
def _on_error(_dpy, _ev):
    _errors[0] += 1
    return 0


class Display:
    """Mado's own connection to X (not Qt's), for Chromium's window and the keys on it."""

    def __init__(self):
        self.dpy = X.XOpenDisplay(None)
        if not self.dpy:
            raise OSError("no X display")
        X.XSetErrorHandler(ctypes.cast(_on_error, vp))
        self.root = X.XDefaultRootWindow(self.dpy)
        self.atoms = {}
        self.grabs = []
        base, err = ctypes.c_int(), ctypes.c_int()
        XEXT.XShapeQueryExtension(self.dpy, ctypes.byref(base), ctypes.byref(err))
        self.shape_notify = base.value  # the event type that says a window's shape changed

    def atom(self, name):
        if name not in self.atoms:
            self.atoms[name] = X.XInternAtom(self.dpy, name.encode(), 0)
        return self.atoms[name]

    def fd(self):
        return X.XConnectionNumber(self.dpy)

    def flush(self):
        X.XFlush(self.dpy)

    def queued(self):
        """Events Xlib has already read off the socket (a round trip does): no socket notice comes for them."""
        return X.XQLength(self.dpy)

    # --- reading ----------------------------------------------------------
    def longs(self, win, prop):
        """A format-32 property as a list of numbers (window ids, atoms, cardinals)."""
        typ, fmt, n, after = ul(), ctypes.c_int(), ul(), ul()
        data = ctypes.POINTER(ctypes.c_ubyte)()
        X.XGetWindowProperty(
            self.dpy, win, self.atom(prop), 0, 4096, 0, 0,
            ctypes.byref(typ), ctypes.byref(fmt), ctypes.byref(n), ctypes.byref(after), ctypes.byref(data),
        )  # fmt: skip
        if not data:
            return []
        out = list(ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))[: n.value]) if fmt.value == 32 else []
        X.XFree(data)
        return out

    def text(self, win, prop):
        typ, fmt, n, after = ul(), ctypes.c_int(), ul(), ul()
        data = ctypes.POINTER(ctypes.c_ubyte)()
        X.XGetWindowProperty(
            self.dpy, win, self.atom(prop), 0, 4096, 0, 0,
            ctypes.byref(typ), ctypes.byref(fmt), ctypes.byref(n), ctypes.byref(after), ctypes.byref(data),
        )  # fmt: skip
        if not data:
            return ""
        out = bytes(data[: n.value]).decode(errors="replace") if fmt.value == 8 else ""
        X.XFree(data)
        return out

    def clients(self):
        return self.longs(self.root, "_NET_CLIENT_LIST")

    def windows_of(self, pid):
        """The managed windows of one process, oldest first."""
        return [w for w in self.clients() if (self.longs(w, "_NET_WM_PID") or [0])[0] == pid]

    def active(self):
        got = self.longs(self.root, "_NET_ACTIVE_WINDOW")
        return got[0] if got else 0

    def states(self, win):
        return set(self.longs(win, "_NET_WM_STATE"))

    def fullscreen(self, win):
        return self.atom("_NET_WM_STATE_FULLSCREEN") in self.states(win)

    def shown(self, win):
        """On the screen as the window manager has it: not minimised, not withdrawn, not gone."""
        return self.longs(win, "WM_STATE")[:1] == [1]

    def height(self, win):
        """The window's real height on screen (Chromium's own outerHeight can be off)."""
        root, x, y = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_int()
        w, h, border, depth = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
        ok = X.XGetGeometry(self.dpy, win, ctypes.byref(root), ctypes.byref(x), ctypes.byref(y),
                            ctypes.byref(w), ctypes.byref(h), ctypes.byref(border), ctypes.byref(depth))  # fmt: skip
        return int(h.value) if ok else 0

    def pid(self, win):
        return (self.longs(win, "_NET_WM_PID") or [0])[0]

    def role(self, win):
        """Chromium says what a window is before it shows it: "browser" (tabs) or "pop-up"."""
        return self.text(win, "WM_WINDOW_ROLE")

    def place_of(self, win):
        """Where the window really is on the screen: x, y, width, height (None when it is gone)."""
        root, x, y, child = ul(), ctypes.c_int(), ctypes.c_int(), ul()
        w, h, border, depth = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
        if not X.XGetGeometry(self.dpy, win, ctypes.byref(root), ctypes.byref(x), ctypes.byref(y),
                              ctypes.byref(w), ctypes.byref(h), ctypes.byref(border), ctypes.byref(depth)):  # fmt: skip
            return None
        X.XTranslateCoordinates(self.dpy, win, self.root, 0, 0, ctypes.byref(x), ctypes.byref(y), ctypes.byref(child))
        return x.value, y.value, int(w.value), int(h.value)

    def workarea(self):
        """The screen less Kūhaku's top row: x, y, width, height."""
        got = self.longs(self.root, "_NET_WORKAREA")
        if len(got) >= 4:
            return tuple(int(v) for v in got[:4])
        return None

    # --- doing ------------------------------------------------------------
    def move_resize(self, win, x, y, w, h):
        X.XMoveResizeWindow(self.dpy, win, int(x), int(y), max(1, int(w)), max(1, int(h)))
        self.flush()

    def _shape(self, win):
        n, order = ctypes.c_int(), ctypes.c_int()
        got = XEXT.XShapeGetRectangles(self.dpy, win, 0, ctypes.byref(n), ctypes.byref(order))
        if not got:
            return []
        out = [(r.x, r.y, r.w, r.h) for r in got[: n.value]]
        X.XFree(got)
        return out

    def _set_shape(self, win, x, y, w, h):
        if self._shape(win) != [(x, y, w, h)]:  # only a real change: each one is told back as an event
            XEXT.XShapeCombineRectangles(self.dpy, win, 0, 0, 0, ctypes.byref(Rect(x, y, w, h)), 1, 0, 0)
            self.flush()

    def clip_top(self, win, top):
        """The window without its first rows: Chromium's own tabs and toolbar are not on the
        screen at all, whatever stands (or for a moment does not stand) over them."""
        self._set_shape(win, 0, int(top), 32000, 32000)

    def cover(self, win):
        """The window shows nothing yet: one dot in its corner, the least a shape can be."""
        self._set_shape(win, 0, 0, 1, 1)

    def veil(self, win, on):
        """Clear as glass (the compositor draws nothing of it), or there again."""
        a = self.atom("_NET_WM_WINDOW_OPACITY")
        if on:
            none = ctypes.cast(ctypes.byref(ctypes.c_ulong(0)), ctypes.c_char_p)
            X.XChangeProperty(self.dpy, win, a, XA_CARDINAL, 32, PROP_REPLACE, none, 1)
        else:
            X.XDeleteProperty(self.dpy, win, a)
        self.flush()

    def whole(self, win):
        """All of the window again (a film on the full screen)."""
        XEXT.XShapeCombineMask(self.dpy, win, 0, 0, 0, 0, 0)
        self.flush()

    def no_decorations(self, win):
        hints = (ctypes.c_long * 5)(2, 0, 0, 0, 0)  # flags: decorations; decorations: none
        a = self.atom("_MOTIF_WM_HINTS")
        X.XChangeProperty(self.dpy, win, a, a, 32, PROP_REPLACE, ctypes.cast(hints, ctypes.c_char_p), 5)
        self.flush()

    def set_class(self, win, instance, klass):
        data = f"{instance}\0{klass}\0".encode()
        X.XChangeProperty(self.dpy, win, self.atom("WM_CLASS"), XA_STRING, 8, PROP_REPLACE, data, len(data))
        self.flush()

    def set_transient(self, win, parent):
        X.XSetTransientForHint(self.dpy, win, parent)
        self.flush()

    def set_skip_taskbar(self, win):
        """Before the window is shown: it never appears as an app of its own."""
        atoms = (ctypes.c_ulong * 2)(self.atom("_NET_WM_STATE_SKIP_TASKBAR"), self.atom("_NET_WM_STATE_SKIP_PAGER"))
        X.XChangeProperty(
            self.dpy, win, self.atom("_NET_WM_STATE"), XA_ATOM, 32, PROP_REPLACE, ctypes.cast(atoms, ctypes.c_char_p), 2
        )
        self.flush()

    def client_message(self, win, kind, *data):
        ev = Event()
        ev.client.type = CLIENT_MESSAGE
        ev.client.window = win
        ev.client.message_type = self.atom(kind)
        ev.client.format = 32
        for i, d in enumerate(data[:5]):
            ev.client.data[i] = d
        mask = (1 << 19) | (1 << 20)  # SubstructureRedirect | SubstructureNotify
        X.XSendEvent(self.dpy, self.root, 0, mask, ctypes.byref(ev))
        self.flush()

    def activate(self, win):
        self.client_message(win, "_NET_ACTIVE_WINDOW", 2, 0, 0)  # 2: asked for by a pager/user

    def set_fullscreen(self, win, on):
        self.client_message(win, "_NET_WM_STATE", 1 if on else 0, self.atom("_NET_WM_STATE_FULLSCREEN"), 0, 1)

    def unmaximize(self, win):
        """A maximised window cannot be placed; Chromium starts maximised when it is as big as the screen."""
        if self.states(win) & {self.atom("_NET_WM_STATE_MAXIMIZED_VERT"), self.atom("_NET_WM_STATE_MAXIMIZED_HORZ")}:
            self.client_message(
                win,
                "_NET_WM_STATE",
                0,
                self.atom("_NET_WM_STATE_MAXIMIZED_VERT"),
                self.atom("_NET_WM_STATE_MAXIMIZED_HORZ"),
                1,
            )

    def iconify(self, win):
        X.XIconifyWindow(self.dpy, win, X.XDefaultScreen(self.dpy))
        self.flush()

    def unmap(self, win):
        X.XUnmapWindow(self.dpy, win)
        self.flush()

    def map(self, win):
        X.XMapWindow(self.dpy, win)
        self.flush()

    def watch(self, win):
        """Hear about the window's state (fullscreen), size and end."""
        X.XSelectInput(self.dpy, win, PROPERTY_CHANGE_MASK | STRUCTURE_NOTIFY_MASK)
        XEXT.XShapeSelectInput(self.dpy, win, 1)
        self.flush()

    def watch_new(self):
        """Hear of every new window before it is shown."""
        X.XSelectInput(self.dpy, self.root, PROPERTY_CHANGE_MASK | SUBSTRUCTURE_NOTIFY_MASK)
        self.flush()

    def hear_names(self, win, on=True):
        """Hear a new window say whose it is and what it is (its properties), or no longer."""
        X.XSelectInput(self.dpy, win, PROPERTY_CHANGE_MASK if on else 0)
        self.flush()

    # --- keys -------------------------------------------------------------
    def grab(self, win, keysym_name, mods):
        """Take one key (with these modifiers, whatever NumLock and CapsLock say) on a window."""
        code = X.XKeysymToKeycode(self.dpy, X.XStringToKeysym(keysym_name.encode()))
        if not code:
            return
        for extra in (0, LOCK, MOD2, LOCK | MOD2):
            X.XGrabKey(self.dpy, code, mods | extra, win, 0, GRAB_ASYNC, GRAB_ASYNC)
        self.grabs.append((win, code, mods))

    def ungrab_all(self, win=None):
        for w, code, mods in list(self.grabs):
            if win is None or w == win:
                for extra in (0, LOCK, MOD2, LOCK | MOD2):
                    X.XUngrabKey(self.dpy, code, mods | extra, w)
                self.grabs.remove((w, code, mods))
        self.flush()

    def keysym_name(self, keycode, state):
        sym = X.XkbKeycodeToKeysym(self.dpy, keycode, 0, 0)
        name = X.XKeysymToString(sym)
        return name.decode() if name else ""

    def events(self):
        """Every event waiting now."""
        out = []
        while X.XPending(self.dpy):
            ev = Event()
            X.XNextEvent(self.dpy, ctypes.byref(ev))
            out.append(ev)
        return out


def key_name(name, state):
    """ "Ctrl+Shift+Tab" from a keysym name and the modifier bits."""
    parts = []
    if state & CONTROL:
        parts.append("Ctrl")
    if state & MOD1:
        parts.append("Alt")
    if state & SHIFT:
        parts.append("Shift")
    parts.append(name)
    return "+".join(parts)


def parse_key(text):
    """("Tab", CONTROL|SHIFT) from "Ctrl+Shift+Tab"."""
    *mods, name = text.split("+")
    bits = 0
    for m in mods:
        bits |= {"Ctrl": CONTROL, "Alt": MOD1, "Shift": SHIFT}[m]
    return name, bits
