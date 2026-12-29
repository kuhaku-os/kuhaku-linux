"""Mado's use of its line to Chromium (browser_line.py): the DevTools protocol, for Qt.

One connection to the browser carries every tab: with Target.setAutoAttach (flatten) each tab
gets a session id, and commands and events name the session they belong to. A thread reads the
line; events and answers reach Qt's main thread through a signal, so everything Mado does
with them happens there.
"""

import json
import threading

from PyQt6.QtCore import QObject, pyqtSignal

import browser_line
from kuhaku_log import report  # faults go to the log instead of vanishing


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
        self.why = ""  # how the line ended, once it has
        self.answer.connect(self._answered)

    def connect_to(self, path=None):
        """Take the line (short; raises OSError when nobody holds it)."""
        sock = browser_line.connect(path)
        sock.settimeout(None)
        self.sock = sock
        threading.Thread(target=self._read, args=(sock.recv,), daemon=True).start()

    def _read(self, recv):
        self.why = "the line ended"
        try:
            for data in browser_line.messages(recv):
                msg = json.loads(data)
                if "id" in msg:
                    self.answer.emit(msg["id"], msg.get("result") or {}, msg.get("error") or {})
                elif "method" in msg:
                    self.event.emit(msg["method"], msg.get("params") or {}, msg.get("sessionId") or "")
        except OSError as e:
            self.why = f"the line broke ({e})"
        except Exception:
            report()
            self.why = "a fault in reading (see the line above)"
        self.sock = None
        self.closed.emit()

    def _send(self, data):
        with self.lock:
            if not self.sock:
                return False
            try:
                self.sock.sendall(data + b"\0")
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
