"""Runs the real Mado (browser.py and Chromium) on a hidden screen, for the tests that use it.

A hidden X screen (Xvfb) with Kūhaku's window manager on it, a throwaway home folder, and Mado
started there with its own profile, line and socket: nothing of the running Mado is touched.
Mado answers {"ask": "state"} on its socket with what its tab row shows; the tests read that.
A small extension, added only here, lets a test put a tab to sleep as Chromium's memory saver
would (chrome.tabs.discard), through Mado's line to Chromium.

Needs Xvfb (on PATH or in ~/.local/bin), xfwm4 and Chromium; the tests skip without them.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REAL_HOME = Path(os.environ.get("REAL_HOME_FOR_TESTS") or Path.home())

SLEEPER = {
    "manifest.json": json.dumps(
        {
            "manifest_version": 3,
            "name": "sleeper",
            "version": "1",
            "permissions": ["tabs"],
            "background": {"service_worker": "sw.js"},
        }
    ),
    "sw.js": "self.sleep = async (url) => { const t = await chrome.tabs.query({}); "
    "const tab = t.find((x) => x.url === url); await chrome.tabs.discard(tab.id); return tab.id; }; "
    "self.pop = async (url) => (await chrome.windows.create({url})).id;",
}


def find_xvfb():
    return shutil.which("Xvfb") or next(
        (str(p) for p in (REAL_HOME / ".local/bin/Xvfb",) if os.access(p, os.X_OK)), None
    )


def find_chromium():
    return next((c for c in ("/usr/bin/chromium", "/usr/lib/chromium/chromium") if os.access(c, os.X_OK)), None)


def missing():
    """Why these tests cannot run here, or '' when they can."""
    if not find_xvfb():
        return "no Xvfb"
    if not shutil.which("xfwm4"):
        return "no xfwm4"
    if not find_chromium():
        return "no Chromium"
    try:
        import PyQt6.QtWebEngineWidgets  # noqa: F401
    except ImportError:
        return "no PyQt6 WebEngine"
    return ""


class Screen:
    """A hidden X screen with a window manager on it."""

    def __init__(self, compositor="off"):
        r, w = os.pipe()
        self.x = subprocess.Popen(
            [find_xvfb(), "-displayfd", str(w), "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
            pass_fds=(w,),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(w)
        with os.fdopen(r) as f:
            self.display = ":" + f.readline().strip()
        env = dict(os.environ, DISPLAY=self.display)
        self.wm = subprocess.Popen(
            ["xfwm4", f"--compositor={compositor}", "--sm-client-disable"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait_for(lambda: subprocess.run(["wmctrl", "-m"], env=env, capture_output=True).returncode == 0, 10)

    def close(self):
        for p in (self.wm, self.x):
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


def wait_for(check, seconds, every=0.1):
    """check() until it is true (returns its value), or None after `seconds`."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            got = check()
        except Exception:
            got = None
        if got:
            return got
        time.sleep(every)
    return None


class Mado:
    """One Mado on the hidden screen. tabs: the everyday tabs saved from 'last time'."""

    def __init__(self, screen, tabs=(), args=(), home=None):
        self.screen = screen
        self.pages: list[str] = list(tabs)
        self.home = Path(home or tempfile.mkdtemp(prefix="mado-test-"))
        self.state_file = self.home / "browser.json"
        if not self.state_file.exists():
            self.state_file.write_text(json.dumps({"tabs": list(tabs)}))
        ext = self.home / "sleeper"
        ext.mkdir(exist_ok=True)
        for name, text in SLEEPER.items():
            (ext / name).write_text(text)
        wrap = self.home / "chromium"
        wrap.write_text(
            "#!/bin/sh\n"
            "# Mado's own extension, and the tests' sleeper beside it.\n"
            'for a; do shift; case "$a" in --load-extension=?*) a="$a,'
            + str(ext)
            + '";; esac; set -- "$@" "$a"; done\n'
            f'exec {find_chromium()} "$@"\n'
        )
        wrap.chmod(0o755)
        self.line = str(self.home / "line")
        self.socket = str(self.home / "mado.sock")
        self.env = dict(
            os.environ,
            DISPLAY=self.screen.display,
            HOME=str(self.home),
            KUHAKU_CHROMIUM=str(wrap),
            KUHAKU_MADO_DATA=str(self.home / "data"),
            KUHAKU_MADO_STATE=str(self.state_file),
            KUHAKU_MADO_LINE=self.line,
            KUHAKU_MADO_SOCKET=self.socket,
        )
        self.log = open(self.home / "mado.log", "w")  # noqa: SIM115 (open for Mado's whole life)
        self.proc = self.run(*args)

    def run(self, *args):
        return subprocess.Popen(
            ["python3", str(ROOT / "browser.py"), *args],
            env=self.env,
            stdout=self.log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    def send(self, msg, answer=False):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(self.socket)
            s.sendall(json.dumps(msg).encode())
            if not answer:
                time.sleep(0.05)
                return None
            data = b""
            while True:
                chunk = s.recv(1 << 16)
                if not chunk:
                    raise ConnectionError("Mado closed the line without an answer")
                data += chunk
                try:
                    return json.loads(data)
                except ValueError:
                    continue

    def state(self):
        return self.send({"ask": "state"}, answer=True)

    def urls(self, key="normal"):
        return [t["url"] for t in self.state()[key]]

    def ready(self, seconds=30):
        return wait_for(lambda: self.state()["ready"] and self.state()["normal"], seconds)

    def do(self, what):
        self.send({"do": what})

    def saved(self):
        return json.loads(self.state_file.read_text()).get("tabs", [])

    def cdp(self, method, params=None, target_type=None, url_part=None):
        """One DevTools call, on the browser or on the first target of a type (and address)."""
        import browser_line

        with browser_line.Line(self.line) as line:
            session = ""
            if target_type:
                t = next(i for i in line.targets() if i["type"] == target_type and (url_part or "") in i["url"])
                session = line.attach(t["targetId"])
            return line.call(method, params, session)

    def sleep_tab(self, url):
        """Puts the tab showing url to sleep, as the memory saver does."""
        expr = f"sleep({json.dumps(url)})"

        def once():  # the sleeper's worker may not be up yet just after the start
            got = self.cdp(
                "Runtime.evaluate",
                {"expression": expr, "awaitPromise": True},
                target_type="service_worker",
                url_part="sw.js",
            )
            return got if "exceptionDetails" not in got else None

        return wait_for(once, 10, every=0.5)

    def window_from_chromium(self, url):
        """Chromium opens a whole window by itself, as a click on a site's notification makes it do."""

        def once():
            got = self.cdp(
                "Runtime.evaluate",
                {"expression": f"pop({json.dumps(url)})", "awaitPromise": True},
                target_type="service_worker",
                url_part="sw.js",
            )
            return got if "exceptionDetails" not in got else None

        return wait_for(once, 10, every=0.5)

    def window(self, what, xid):
        """Another program maps or unmaps a window on the hidden screen."""
        code = f"import browser_x; d = browser_x.Display(); d.{what}({int(xid)}); browser_x.X.XSync(d.dpy, 0)"
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.env, check=True)

    def click(self, page, x, y, shift=False):
        """A click on a page (the one whose address has `page` in it), with Shift or without."""
        for kind in ("mousePressed", "mouseReleased"):
            at = {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1, "modifiers": 8 if shift else 0}
            self.cdp("Input.dispatchMouseEvent", at, "page", page)

    def top_cut(self):
        """Chromium's own top is cut off its window, and the page starts right under Mado's bar."""
        s = self.state()
        code = (
            f"import browser_x; d = browser_x.Display(); w = {s['front']}; bar = [c for c in d.clients() "
            "if 'mado-bar' in d.text(c, 'WM_CLASS')][0]; b = d.place_of(bar); p = d.place_of(w); "
            f"print(d._shape(w)[0][1] == {s['top']} and p[1] + {s['top']} == b[1] + b[3])"
        )
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.env, capture_output=True, text=True)
        return out.stdout.strip() == "True"

    def cut(self):
        """How many rows are cut off the top of the window in front."""
        code = f"import browser_x; print(browser_x.Display()._shape({self.state()['front']})[0][1])"
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.env, capture_output=True, text=True)
        return int(out.stdout)

    def on_screen(self):
        """The names (class) of the windows that can be seen now, as the X server has them."""
        out = subprocess.run(["wmctrl", "-lx"], env=self.env, capture_output=True, text=True).stdout
        seen = []
        for line in out.splitlines():
            xid, _desk, name = line.split(None, 3)[:3]
            info = subprocess.run(["xwininfo", "-id", xid], env=self.env, capture_output=True, text=True).stdout
            if "IsViewable" in info:
                seen.append(name)
        return sorted(seen)

    def engine_pid(self):
        return self.state()["engine"]

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        # Chromium too, whatever happened to Mado.
        subprocess.run(["pkill", "-f", f"--user-data-dir={self.home}"], capture_output=True)
        self.log.close()

    def cleanup(self):
        shutil.rmtree(self.home, ignore_errors=True)
