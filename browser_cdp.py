"""Mado's line to Chromium: the DevTools protocol over one WebSocket, on this computer only.

One connection to the browser carries every tab: with Target.setAutoAttach (flatten) each tab
gets a session id, and commands and events name the session they belong to. A thread reads the
socket; events and answers reach Qt's main thread through a signal, so everything Mado does
with them happens there. No WebSocket library is needed (Debian's PyQt6 has no QtWebSockets):
the few frames the protocol uses are written and read here.
"""

import base64
import json
import os
import socket
import struct
import threading
import urllib.request

from PyQt6.QtCore import QObject, pyqtSignal

from kuhaku_log import report  # faults go to the log instead of vanishing


def frame(data: bytes, opcode=0x1):
    """One client frame (clients always mask)."""
    mask = os.urandom(4)
    n = len(data)
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
    elif n < 1 << 16:
        head = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data)) if n < 4096 else _mask_fast(data, mask)
    return head + mask + masked


def _mask_fast(data, mask):
    # XOR the payload with the mask a machine word at a time.
    n = len(data)
    m = int.from_bytes(mask * ((n + 3) // 4), "little")
    return (int.from_bytes(data, "little") ^ (m & ((1 << (8 * n)) - 1))).to_bytes(n, "little")


class Reader:
    """Whole messages out of a stream of server frames (unmasked, maybe fragmented)."""

    def __init__(self, recv):
        self.recv = recv
        self.buf = b""

    def need(self, n):
        while len(self.buf) < n:
            got = self.recv(1 << 16)
            if not got:
                raise ConnectionError("closed")
            self.buf += got
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def message(self):
        """(opcode, payload) of the next whole message; control frames come back on their own."""
        parts, first = [], None
        while True:
            b1, b2 = self.need(2)
            fin, op, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self.need(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self.need(8))[0]
            mask = self.need(4) if b2 & 0x80 else None
            data = self.need(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op >= 0x8:  # close, ping, pong: never fragmented
                return op, data
            if op:
                first = op
            parts.append(data)
            if fin:
                return first or 0x1, b"".join(parts)


def close_reason(data: bytes) -> str:
    """What a close frame says: its code and reason (RFC 6455, 5.5.1), or that it said nothing."""
    if len(data) < 2:
        return "Chromium closed the line (no code)"
    code = struct.unpack("!H", data[:2])[0]
    text = data[2:].decode(errors="replace")
    return f"Chromium closed the line ({code}{': ' + text if text else ''})"


def browser_socket_url(port, host="127.0.0.1", timeout=2):
    with urllib.request.urlopen(f"http://{host}:{port}/json/version", timeout=timeout) as r:
        return json.loads(r.read())["webSocketDebuggerUrl"]


class Cdp(QObject):
    """The browser's DevTools connection. call() sends; done(result, error) runs on Qt's thread.
    event(method, params, session) is emitted for every event; closed when the browser is gone."""

    event = pyqtSignal(str, dict, str)
    answer = pyqtSignal(int, dict, dict)
    closed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.sock = None
        self.lock = threading.Lock()
        self.n = 0
        self.waiting = {}
        self.why = ""  # how the line ended, once it has: Chromium's close frame, or the socket's end
        self.answer.connect(self._answered)

    def connect_to(self, ws_url):
        """Open the socket (blocking, short): True when the handshake is done."""
        rest = ws_url.split("://", 1)[1]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.rpartition(":")
        sock = socket.create_connection((host, int(port)), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall(
            (
                f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            got = sock.recv(4096)
            if not got:
                raise ConnectionError("no handshake")
            head += got
        line = head.split(b"\r\n", 1)[0]
        if b" 101 " not in line:
            raise ConnectionError(line.decode(errors="replace"))
        rest_bytes = head.split(b"\r\n\r\n", 1)[1]
        sock.settimeout(None)
        self.sock = sock
        reader = Reader(sock.recv)
        reader.buf = rest_bytes
        threading.Thread(target=self._read, args=(reader,), daemon=True).start()
        return True

    def _read(self, reader):
        self.why = ""
        try:
            while True:
                op, data = reader.message()
                if op == 0x8:
                    self.why = close_reason(data)
                    break
                if op == 0x9:  # ping
                    self._send(data, 0xA)
                    continue
                if op != 0x1:
                    continue
                try:
                    msg = json.loads(data)
                except ValueError:
                    continue
                if "id" in msg:
                    self.answer.emit(msg["id"], msg.get("result") or {}, msg.get("error") or {})
                elif "method" in msg:
                    self.event.emit(msg["method"], msg.get("params") or {}, msg.get("sessionId") or "")
        except ConnectionError as e:
            self.why = f"the socket ended without a close frame ({e})"
        except OSError as e:
            self.why = f"the socket broke ({e})"
        except Exception:
            report()
            self.why = "a fault in reading (see the line above)"
        self.sock = None
        self.closed.emit()

    def _send(self, data, opcode=0x1):
        with self.lock:
            if not self.sock:
                return False
            try:
                self.sock.sendall(frame(data, opcode))
                return True
            except OSError:
                return False

    def call(self, method, params=None, session="", done=None):
        """Send a command. done(result, error) runs on Qt's thread when the answer comes."""
        with self.lock:
            self.n += 1
            n = self.n
        msg = {"id": n, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        if done:
            self.waiting[n] = done
        if not self._send(json.dumps(msg).encode()):
            self.waiting.pop(n, None)
            if done:
                done({}, {"message": "not connected"})
        return n

    def _answered(self, n, result, error):
        done = self.waiting.pop(n, None)
        if done:
            try:
                done(result, error)
            except Exception:
                report()

    def close(self):
        with self.lock:
            s, self.sock = self.sock, None
        if s:
            try:
                s.close()
            except OSError:
                pass
