#!/usr/bin/env python3
"""Kūhaku's eye: the phone's camera, for Claude.

A small page served on this computer, on 127.0.0.1 only. Tailscale makes it reachable over
HTTPS from the user's own devices and no one else's (`tailscale serve`), on any network.
Opened in the phone's browser with the camera allowed, the page shows what the camera sees
and waits. When Claude asks to look, the page takes one picture and sends it here. Nothing is
streamed or recorded; only the last picture is kept.

Eiga (the film app) can also use the phone as a camera, on a second page (/film) that says so:
there the phone shows Eiga a small live picture, and records only between Record and Stop pressed
in Eiga, then sends that clip here (~/.local/state/kuhaku/eye/clips). The first page never records.

    kuhaku-eye.py serve     the page (kuhaku-session keeps it running)
    kuhaku-eye.py look      ask the phone for a picture; prints its path, or why there is none
    kuhaku-eye.py setup     share the page on Tailscale; prints the address to open on the phone
"""

import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from kuhaku_log import report

PORT = 8770
HERE = Path(__file__).resolve().parent
PAGE = HERE / "eye" / "index.html"
FILM_PAGE = HERE / "eye" / "film.html"
# The filming pages exist only where Eiga is installed: no Eiga, nothing to receive clips.
FILMING = (HERE / "eiga.py").exists()
ROOM = 1 << 30  # a clip is refused when it would leave less than this free on the disk
STATE = Path.home() / ".local/state/kuhaku/eye"
PICTURE = STATE / "latest.jpg"
PASS = STATE / "ask.pass"  # lets only this computer's user ask for a picture
WAIT = 20  # seconds the phone's request is held open, waiting for a question
ANSWER = 10  # seconds Claude waits for the picture
PHONE_GONE = WAIT + 10  # no word from the phone for this long: the page is not open
MAX_PICTURE = 20 * 1024 * 1024
MAX_CLIP = 16 * 1024**3
CLIPS = STATE / "clips"
FRAME = STATE / "film-frame.jpg"
DESKTOP = Path.home() / ".config/kuhaku/desktop.json"


class Eye:
    """What the page and the askers share: how many pictures were asked for, and the last one sent."""

    def __init__(self) -> None:
        self.changed = threading.Condition()
        self.asked = 0
        self.answered = 0
        self.phone_seen = 0.0
        # filming for Eiga: commands numbered in order, what the phone said last
        self.film_seq = 0
        self.film_do = ""
        self.film_seen = 0.0
        self.film_state = "idle"  # idle, recording, sending
        self.last_clip = ""

    def film_open(self) -> bool:
        return time.time() - self.film_seen < PHONE_GONE

    def phone_open(self) -> bool:
        return time.time() - self.phone_seen < PHONE_GONE


EYE = Eye()


class Handler(BaseHTTPRequestHandler):
    server_version = "kuhaku-eye"

    def log_message(self, format, *args):
        return

    def reply(self, code: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def json(self, code: int, data: dict) -> None:
        self.reply(code, json.dumps(data).encode())

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/film") and not FILMING:
            path = "/not-here"
        if path in ("/", "/index.html"):
            self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/wait":
            self.wait()
        elif path == "/film":
            self.reply(200, FILM_PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/film/wait":
            self.film_wait()
        elif path == "/film/status":
            self.film_status()
        elif path == "/film/frame.jpg":
            if self.local() and FRAME.exists():
                self.reply(200, FRAME.read_bytes(), "image/jpeg")
            else:
                self.json(404, {"error": "no picture"})
        else:
            self.json(404, {"error": "not here"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if path.startswith("/film") and not FILMING:
            path = "/not-here"
        if path == "/picture":
            self.picture()
        elif path == "/ask":
            self.ask()
        elif path == "/film/frame":
            self.film_frame()
        elif path == "/film/clip":
            self.film_clip()
        elif path == "/film/said":
            self.film_said()
        elif path == "/film/do":
            self.film_command()
        else:
            self.json(404, {"error": "not here"})

    def wait(self) -> None:
        """The phone, holding a request open until a picture is wanted."""
        have = int(self.path.partition("have=")[2] or 0)
        end = time.time() + WAIT
        with EYE.changed:
            EYE.phone_seen = time.time()
            while EYE.asked <= have and time.time() < end:
                EYE.changed.wait(end - time.time())
            EYE.phone_seen = time.time()
            asked = EYE.asked
        self.json(200, {"asked": asked})

    def picture(self) -> None:
        """The phone, sending the picture it was asked for."""
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 < size <= MAX_PICTURE or self.headers.get("Content-Type") != "image/jpeg":
            self.json(400, {"error": "a JPEG picture, please"})
            return
        number = int(self.path.partition("for=")[2] or 0)
        data = self.rfile.read(size)
        part = PICTURE.with_suffix(".part")
        part.write_bytes(data)
        part.replace(PICTURE)
        with EYE.changed:
            EYE.phone_seen = time.time()
            EYE.answered = max(EYE.answered, number)
            EYE.changed.notify_all()
        self.json(200, {"ok": True})

    def ask(self) -> None:
        """Claude (through `look`), asking for a picture."""
        if not secrets.compare_digest(self.headers.get("X-Eye-Pass", ""), PASS.read_text().strip()):
            self.json(403, {"error": "not allowed"})
            return
        if not allowed():
            self.json(200, {"error": "Looking through the phone is off in Settings, under Privacy."})
            return
        with EYE.changed:
            if not EYE.phone_open():
                self.json(200, {"error": "The camera page is not open on the phone."})
                return
            EYE.asked += 1
            number = EYE.asked
            EYE.changed.notify_all()
            end = time.time() + ANSWER
            while EYE.answered < number and time.time() < end:
                EYE.changed.wait(end - time.time())
            ok = EYE.answered >= number
        if ok:
            self.json(200, {"path": str(PICTURE)})
        else:
            self.json(200, {"error": "The phone did not send a picture (its screen may be off)."})

    # --- filming for Eiga ------------------------------------------------------------------------
    def local(self) -> bool:
        """Asked by this computer's user (Eiga), not through Tailscale: the pass proves it."""
        given = self.headers.get("X-Eye-Pass", "") or self.path.partition("pass=")[2].split("&")[0]
        try:
            return secrets.compare_digest(given, PASS.read_text().strip())
        except OSError:
            return False

    def film_wait(self) -> None:
        """The filming page, holding a request open until Eiga says record or stop."""
        have = int(self.path.partition("have=")[2].split("&")[0] or 0)
        end = time.time() + WAIT
        with EYE.changed:
            EYE.film_seen = time.time()
            while EYE.film_seq <= have and time.time() < end:
                EYE.changed.wait(end - time.time())
            EYE.film_seen = time.time()
            seq, do = EYE.film_seq, EYE.film_do
        self.json(200, {"seq": seq, "do": do if seq > have else ""})

    def film_command(self) -> None:
        if not self.local():
            self.json(403, {"error": "not allowed"})
            return
        if not allowed():
            self.json(200, {"error": "The phone camera is off in Settings, under Privacy."})
            return
        size = int(self.headers.get("Content-Length") or 0)
        try:
            do = json.loads(self.rfile.read(size) or b"{}").get("do", "")
        except ValueError:
            do = ""
        if do not in ("record", "stop"):
            self.json(400, {"error": "record or stop"})
            return
        with EYE.changed:
            EYE.film_seq += 1
            EYE.film_do = do
            EYE.changed.notify_all()
        self.json(200, {"seq": EYE.film_seq, "phone": EYE.film_open()})

    def film_frame(self) -> None:
        """A small live picture from the filming page, for Eiga's screen (only the last one is kept)."""
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 < size <= MAX_PICTURE:
            self.json(400, {"error": "too big"})
            return
        data = self.rfile.read(size)
        part = FRAME.with_suffix(".part")
        part.write_bytes(data)
        part.replace(FRAME)
        EYE.film_seen = time.time()
        self.json(200, {"ok": True})

    def film_said(self) -> None:
        size = int(self.headers.get("Content-Length") or 0)
        try:
            EYE.film_state = str(json.loads(self.rfile.read(size) or b"{}").get("state", "idle"))[:20]
        except ValueError:
            pass
        EYE.film_seen = time.time()
        self.json(200, {"ok": True})

    def film_clip(self) -> None:
        """A clip the phone recorded between Record and Stop, streamed to disk."""
        size = int(self.headers.get("Content-Length") or 0)
        kind = self.headers.get("Content-Type", "")
        if not 0 < size <= MAX_CLIP or not kind.startswith("video/"):
            self.json(400, {"error": "a video, please"})
            return
        CLIPS.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(CLIPS).free - size < ROOM:
            self.json(507, {"error": "the computer's disk is too full for this clip"})
            return
        ext = ".mp4" if "mp4" in kind else ".mov" if "quicktime" in kind else ".webm"
        name = time.strftime("iPhone %Y-%m-%d %H%M%S") + ext
        part = CLIPS / (name + ".part")
        left = size
        with open(part, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            part.unlink(missing_ok=True)
            self.json(400, {"error": "the clip did not arrive whole"})
            return
        part.replace(CLIPS / name)
        EYE.last_clip = str(CLIPS / name)
        EYE.film_state = "idle"
        self.json(200, {"ok": True})

    def film_status(self) -> None:
        if not self.local():
            self.json(403, {"error": "not allowed"})
            return
        self.json(
            200, {"phone": EYE.film_open(), "state": EYE.film_state, "last_clip": EYE.last_clip, "address": ADDRESS[0]}
        )


ADDRESS = [""]  # the Tailscale address, found once at the start


def allowed() -> bool:
    """Settings, Privacy: the person may turn the eye off ("privacy": {"eye": 0} in desktop.json)."""
    try:
        return bool((json.loads(DESKTOP.read_text()).get("privacy") or {}).get("eye", 1))
    except FileNotFoundError:
        return True
    except Exception:
        report()
        return True


def serve() -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    os.chmod(STATE, 0o700)
    if not PASS.exists():
        PASS.write_text(secrets.token_urlsafe(24))
        os.chmod(PASS, 0o600)
    threading.Thread(target=lambda: ADDRESS.__setitem__(0, address()), daemon=True).start()
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


def look() -> int:
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{PORT}/ask", data=b"", method="POST", headers={"X-Eye-Pass": PASS.read_text().strip()}
        )
        with urllib.request.urlopen(request, timeout=ANSWER + 5) as answer:
            result = json.load(answer)
    except OSError:
        report()
        print("Kūhaku's eye is not running.")
        return 1
    if "path" in result:
        print(result["path"])
        return 0
    print(result.get("error", "No picture."), "Address:", address() or "(Tailscale is not set up)")
    return 1


def address() -> str:
    """The page's address on Tailscale, if it is shared there."""
    try:
        status = json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True).stdout)
        name = (status.get("Self") or {}).get("DNSName", "").rstrip(".")
    except (OSError, ValueError):
        report()
        return ""
    return f"https://{name}/" if name else ""


def setup() -> int:
    done = subprocess.run(["tailscale", "serve", "--bg", "--https=443", f"http://127.0.0.1:{PORT}"])
    if done.returncode:
        return done.returncode
    print(address())
    return 0


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if command == "serve":
        serve()
    elif command == "look":
        sys.exit(look())
    elif command == "setup":
        sys.exit(setup())
    else:
        print(__doc__)
        sys.exit(2)
