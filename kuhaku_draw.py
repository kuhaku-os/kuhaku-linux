"""Drawing for Claude: the sheet over the home screen (home/draw.js) kept as a picture, and the pen given to it.

A part of the Kuhaku window class (kuhaku.py), kept here by subject."""

import base64
import binascii
import os
import time
from pathlib import Path

from kuhaku_base import Home
from kuhaku_log import report

INBOX = Path.home() / "Pictures" / "ForClaude"
# While this names a running program, the pen draws in it instead of writing type (tablet_ink.py; Kami uses it too).
PEN_FRONT = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "kuhaku-notes-front"
PNG = "data:image/png;base64,"


def keep(data, inbox=None):
    """The page's picture as a file of its own; returns where it is."""
    if not data.startswith(PNG):
        raise ValueError("not a PNG")
    raw = base64.b64decode(data[len(PNG) :], validate=True)
    inbox = inbox or INBOX
    inbox.mkdir(parents=True, exist_ok=True)
    name, n = time.strftime("Drawing %Y-%m-%d %H.%M"), 2
    dest = inbox / f"{name}.png"
    while dest.exists():
        dest, n = inbox / f"{name} {n}.png", n + 1
    dest.write_bytes(raw)
    return dest


class Drawing(Home):
    drawing = False  # the sheet is open

    def draw_message(self, m):
        action = m.get("action")
        if action in ("open", "close"):
            self.drawing = action == "open"
            self.pen_here(self.drawing)
        elif action == "add":
            try:
                file = str(keep(m.get("png") or "")).replace(str(Path.home()), "~", 1)
                self.send("drawingAdded", {"file": file})
            except (OSError, ValueError, binascii.Error):
                report()
                self.send("drawingAdded", {"error": "The drawing could not be kept."})

    def pen_here(self, on):
        """The pen belongs to the sheet while it is open and nothing is in front of it."""
        try:
            if on and self.drawing:
                PEN_FRONT.write_text(str(os.getpid()))
            elif PEN_FRONT.exists() and PEN_FRONT.read_text() == str(os.getpid()):
                PEN_FRONT.unlink()
        except OSError:
            report()
