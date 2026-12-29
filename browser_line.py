#!/usr/bin/env python3
"""Mado's private line to Chromium: a pipe, shared through a socket only this person can open.

Chromium's DevTools can do anything in every signed-in page. An open port on this computer (what
Mado had before) answers every program and every user here, and apps in a sandbox too. A pipe has
two ends and no address. This small program holds Mado's end, so that:

- Mado, Eiga and Claude can share it: each connection to the socket gets a DevTools session of its
  own, and sees only its own answers and events;
- Chromium and its tabs outlive a Mado that crashed: the next Mado connects again.

The socket is in the person's own runtime folder (nobody else may enter it, sandboxed apps do not
see it), and whoever connects must be the same user. When Chromium ends, this ends; when this
ends, Chromium does.

    browser_line.py tabs                              the open pages (id, address, title)
    browser_line.py call PAGE METHOD ['{"json"}']     one DevTools command; PAGE is an id, a part of
                                                      an address, or "browser"
    browser_line.py up                                exit 0 when Mado's Chromium answers
    browser_line.py hold READ_FD WRITE_FD             (browser_engine.start runs this)

Messages are JSON, each ended by a zero byte, on the pipe and on the socket alike.
"""

import json
import os
import queue
import socket
import struct
import sys
import threading
from pathlib import Path

from kuhaku_log import report

LINE = Path(
    os.environ.get("KUHAKU_MADO_LINE")
    or Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "kuhaku-mado-line"
)
CHUNK = 1 << 16


def messages(read):
    """Whole messages from read(size) -> bytes, until it gives nothing."""
    parts: list[bytes] = []
    while True:
        got = read(CHUNK)
        if not got:
            return
        *whole, rest = got.split(b"\0")
        for m in whole:
            parts.append(m)
            yield b"".join(parts)
            parts = []
        if rest:
            parts.append(rest)


# --- the one who uses the line --------------------------------------------------------------


def connect(path=None, timeout=5.0):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    try:
        s.connect(str(path or LINE))
    except OSError:
        s.close()
        raise
    return s


class Line:
    """The line, used one command at a time (Mado itself uses browser_cdp.Cdp)."""

    def __init__(self, path=None, timeout=10.0):
        self.sock = connect(path, timeout)
        self.incoming = messages(self.sock.recv)
        self.n = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def call(self, method, params=None, session=""):
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.sock.sendall(json.dumps(msg).encode() + b"\0")
        for data in self.incoming:
            got = json.loads(data)
            if got.get("id") == self.n:
                if "error" in got:
                    raise RuntimeError(got["error"].get("message") or "DevTools error")
                return got.get("result") or {}
        raise ConnectionError("Mado's Chromium has ended")

    def targets(self):
        return self.call("Target.getTargets")["targetInfos"]

    def attach(self, target):
        return self.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]

    def close(self):
        self.sock.close()


# --- the one who holds it -------------------------------------------------------------------


class Client:
    def __init__(self, sock):
        self.sock = sock
        self.session = ""  # its own session with the browser
        self.ready = threading.Event()  # once it has one
        self.out: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()

    def write(self):
        """On a thread of its own: a slow reader never holds up the others."""
        try:
            while (data := self.out.get()) is not None:
                self.sock.sendall(data + b"\0")
        except OSError:
            pass  # it went away; its reader says so
        finally:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class Holder:
    """Between Chromium's pipe and everyone connected."""

    def __init__(self, read_fd, write_fd):
        self.read_fd, self.write_fd = read_fd, write_fd
        self.lock = threading.Lock()  # the tables below
        self.pipe = threading.Lock()  # one whole message at a time
        self.n = 0
        self.asked: dict[int, tuple[Client | None, object]] = {}  # our number -> who asked, and their number
        self.sessions: dict[str, Client] = {}  # DevTools session -> whose it is

    def send(self, client, theirs, msg):
        with self.lock:
            self.n += 1
            msg["id"] = self.n
            self.asked[self.n] = (client, theirs)
        data = json.dumps(msg).encode() + b"\0"
        with self.pipe:
            view = memoryview(data)
            while view:
                view = view[os.write(self.write_fd, view) :]

    def from_chromium(self):
        for data in messages(lambda n: os.read(self.read_fd, n)):
            try:
                self.deliver(json.loads(data))
            except Exception:
                report()

    def deliver(self, msg):
        params = msg.get("params") or {}
        with self.lock:
            session = msg.get("sessionId") or ""
            if "id" in msg:
                client, theirs = self.asked.pop(msg["id"], (None, None))
            else:
                client, theirs = self.sessions.get(session), None
            if client is None:
                return
            if msg.get("method") == "Target.attachedToTarget":
                self.sessions[params["sessionId"]] = client
            elif msg.get("method") == "Target.detachedFromTarget":
                self.sessions.pop(params.get("sessionId") or "", None)
            elif theirs is client:  # the answer that gives a new client its session
                client.session = (msg.get("result") or {}).get("sessionId") or ""
                if client.session:
                    self.sessions[client.session] = client
                client.ready.set()
                return
        if theirs is not None:
            msg["id"] = theirs
        if session and session == client.session:
            msg.pop("sessionId")  # its own session is, to the client, simply the browser
        client.out.put(json.dumps(msg).encode())

    def serve(self, sock):
        uid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        if uid != os.getuid():
            sock.close()
            return
        client = Client(sock)
        try:
            self.send(client, client, {"method": "Target.attachToBrowserTarget", "params": {}})
            if not client.ready.wait(10) or not client.session:
                return
            threading.Thread(target=client.write, daemon=True).start()
            for data in messages(sock.recv):
                msg = json.loads(data)
                msg.setdefault("sessionId", client.session)
                self.send(client, msg.get("id"), msg)
        except (OSError, ValueError):
            pass  # it left, or does not speak this
        except Exception:
            report()
        finally:
            self.gone(client)

    def gone(self, client):
        client.out.put(None)
        with self.lock:
            for k in [k for k, c in self.sessions.items() if c is client]:
                del self.sessions[k]
            for n in [n for n, (c, _) in self.asked.items() if c is client]:
                self.asked[n] = (None, None)
        if client.session:
            try:
                self.send(None, None, {"method": "Target.detachFromTarget", "params": {"sessionId": client.session}})
            except OSError:
                pass  # Chromium went too
        client.sock.close()


def hold(read_fd, write_fd, path=None):
    path = Path(path or LINE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX)
    old = os.umask(0o177)
    try:
        server.bind(str(path))
    finally:
        os.umask(old)
    mine = path.stat().st_ino
    server.listen(16)
    holder = Holder(read_fd, write_fd)

    def door():
        while True:
            sock, _ = server.accept()
            threading.Thread(target=holder.serve, args=(sock,), daemon=True).start()

    threading.Thread(target=door, daemon=True).start()
    try:
        holder.from_chromium()  # until Chromium ends
    finally:
        try:
            if path.stat().st_ino == mine:  # not the next Chromium's
                path.unlink()
        except FileNotFoundError:
            pass


# --- by hand --------------------------------------------------------------------------------


def main(args):
    if args[:1] == ["hold"] and len(args) == 3:
        hold(int(args[1]), int(args[2]))
        return 0
    if args[:1] not in (["tabs"], ["call"], ["up"]) or (args[0] == "call" and len(args) not in (3, 4)):
        print(__doc__)
        return 2
    try:
        with Line(timeout=30) as line:
            pages = [t for t in line.targets() if t["type"] == "page"]
            if args[0] == "tabs":
                for t in pages:
                    print(t["targetId"], t["url"], t["title"], sep="\t")
            if args[0] == "call":
                session = ""
                if args[1] != "browser":
                    page = next((t for t in pages if args[1] == t["targetId"] or args[1] in t["url"]), None)
                    if not page:
                        print("No such page.", file=sys.stderr)
                        return 1
                    session = line.attach(page["targetId"])
                print(json.dumps(line.call(args[2], json.loads(args[3]) if args[3:] else {}, session), indent=1))
    except (OSError, RuntimeError) as e:
        if args[0] != "up":
            print(f"Mado: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
