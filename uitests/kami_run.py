"""Runs the real Kami on a hidden screen with a throwaway home, and uses it with real clicks and keys (XTest).

Needs Xvfb and xfwm4 (as uitests/mado_run.py); the tests skip without them.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from uitests.mado_run import Screen, find_xvfb

ROOT = Path(__file__).resolve().parent.parent


def missing():
    if not find_xvfb():
        return "no Xvfb"
    if not shutil.which("xfwm4"):
        return "no xfwm4"
    try:
        ctypes.CDLL("libXtst.so.6")
    except OSError:
        return "no XTest"
    return ""


class Hand:
    """A mouse and a keyboard on that screen."""

    def __init__(self, display):
        self.x, self.t = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x.XStringToKeysym.restype = ctypes.c_ulong
        self.x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.t.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        for f in (self.t.XTestFakeButtonEvent, self.t.XTestFakeKeyEvent):
            f.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.d = self.x.XOpenDisplay(display.encode())

    def sync(self, wait=0.03):
        self.x.XSync(self.d, 0)
        time.sleep(wait)

    def move(self, x, y):
        self.t.XTestFakeMotionEvent(self.d, -1, int(x), int(y), 0)
        self.sync(0.012)

    def click(self, x, y, button=1):
        self.move(x, y)
        self.t.XTestFakeButtonEvent(self.d, button, 1, 0)
        self.sync()
        self.t.XTestFakeButtonEvent(self.d, button, 0, 0)
        self.sync(0.25)

    def drag(self, points):
        self.move(*points[0])
        self.t.XTestFakeButtonEvent(self.d, 1, 1, 0)
        self.sync()
        for p in points[1:]:
            self.move(*p)
        self.t.XTestFakeButtonEvent(self.d, 1, 0, 0)
        self.sync(0.15)

    def key(self, *names):
        """key("Control_L", "n"): held together."""
        codes = [self.x.XKeysymToKeycode(self.d, self.x.XStringToKeysym(n.encode())) for n in names]
        for c in codes:
            self.t.XTestFakeKeyEvent(self.d, c, 1, 0)
        for c in reversed(codes):
            self.t.XTestFakeKeyEvent(self.d, c, 0, 0)
        self.sync(0.05)

    NAMES = {
        " ": "space",
        "-": "minus",
        "\n": "Return",
        ".": "period",
        ",": "comma",
        "[": "bracketleft",
        "]": "bracketright",
    }
    SHIFTED = {"#": "3", "*": "8", ">": "period", ":": "semicolon", "!": "1", "?": "slash"}

    def type(self, text):
        for c in text:
            if c in self.SHIFTED or c.isupper():
                self.key("Shift_L", self.SHIFTED.get(c, c.lower()))
            else:
                self.key(self.NAMES.get(c, c))

    def close(self):
        self.x.XCloseDisplay(self.d)


class Kami:
    def __init__(self, screen: Screen, gtk=""):
        self.home = Path(tempfile.mkdtemp(prefix="kami-test-"))
        run = self.home / "run"
        run.mkdir(mode=0o700)
        (self.home / ".config/kuhaku").mkdir(parents=True)
        (self.home / ".config/kuhaku/config.json").write_text('{"theme": "day"}')
        self.root = self.home / "Documents/Notes"
        self.env = dict(
            os.environ, DISPLAY=screen.display, HOME=str(self.home), XDG_RUNTIME_DIR=str(run), GDK_BACKEND="x11"
        )
        for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "WAYLAND_DISPLAY"):
            self.env.pop(k, None)
        if gtk:
            self.env["KUHAKU_GTK"] = gtk
        self.run_dir = run
        self.proc = None

    def start(self, *args):
        self.log = (self.home / "out.log").open("ab")
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "kami.py"), *args], env=self.env, stdout=self.log, stderr=self.log
        )
        for _ in range(100):
            if (self.run_dir / "kuhaku-notes-front").exists():
                break
            time.sleep(0.1)
        time.sleep(1.2)

    def page_process(self):
        """The process that runs this window's page (WebKit's own, somewhere below ours)."""
        rows = subprocess.run(["ps", "-eo", "pid=,ppid=,comm="], capture_output=True, text=True).stdout.splitlines()
        ours, found = {self.proc.pid}, []
        for _ in range(5):
            for pid, ppid, comm in (r.split(None, 2) for r in rows):
                if int(ppid) in ours and int(pid) not in ours:
                    ours.add(int(pid))
                    if comm.startswith("WebKitWebProces"):
                        found.append(int(pid))
        return found[0]

    def cli(self, *args, text=""):
        r = subprocess.run(
            [sys.executable, str(ROOT / "kami.py"), *args],
            env=self.env,
            input=text,
            capture_output=True,
            text=True,
            timeout=20,
        )
        return r.stdout

    def files(self):
        return {p.relative_to(self.root).as_posix(): p.read_text() for p in self.root.rglob("*.md")}

    def body(self, name):
        text = self.files().get(name, "")
        return text.split("\n---\n", 1)[-1].strip("\n")

    def picture(self, path):
        """The whole hidden screen, as a PNG."""
        code = (
            "import gi,sys;gi.require_version('Gdk','3.0');from gi.repository import Gdk;"
            "w=Gdk.get_default_root_window();"
            "Gdk.pixbuf_get_from_window(w,0,0,w.get_width(),w.get_height()).savev(sys.argv[1],'png',[],[])"
        )
        subprocess.run([sys.executable, "-c", code, str(path)], env=self.env, check=True, capture_output=True)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(5)
        self.log.close()
        shutil.rmtree(self.home, ignore_errors=True)
