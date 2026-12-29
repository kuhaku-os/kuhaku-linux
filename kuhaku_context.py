"""What you were looking at: a question about "this" is understood without copying or explaining.

The home screen remembers the last app that was in front (its name and window title). Mado tells
its open page (its DevTools port, this computer only), and kuhaku-gestures.py leaves a picture of
the app's screen as you came home (screen-before.png, at most some seconds old). When a question
points at something ("this", "the page", "tohle"…), a short note with these goes to Claude with
it; other questions go as they are, so nothing on screen leaves the computer unasked for.
"""

import json
import os
import re
import socket
import time

from kuhaku_config import STATE_DIR
from kuhaku_log import report

PICTURE = STATE_DIR / "screen-before.png"
PICTURE_INFO = STATE_DIR / "screen-before.json"
FRESH = 30 * 60  # what was in front longer ago than this is not "this" any more
MADO = os.environ.get("KUHAKU_MADO_SOCKET") or f"/tmp/kuhaku-mado-{os.getuid()}"  # browser.SOCKET, where Qt puts it

POINTS = re.compile(
    r"\b(this|these|that one|on (my |the )?screen|the page|this page|the tab|the window|the article|"
    r"the email|the message|the document|the video|selected|what i('| a)m (looking at|reading|watching)|"
    r"tohle|toto|tenhle|tahle|téhle|této|tomhle|tady|tuhle|tuto|stránk\w*|stránc\w*|obrazovk\w*|okn[oěu]\w*|článe?k\w*|e-?mail\w*|zpráv\w*)\b",
    re.I,
)


def points_at(question):
    """The question refers to something on screen."""
    return bool(POINTS.search(question or ""))


def mado_page(socket_path=None):
    """The page in front in Mado (title, address), or None. Mado itself says which."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(1)
            s.connect(socket_path or MADO)
            s.sendall(b'{"ask": "state"}')
            data = b""
            while True:
                got = s.recv(1 << 16)
                if not got:
                    return None
                data += got
                try:
                    state = json.loads(data)
                    break
                except ValueError:
                    continue
    except OSError:
        return None  # Mado not running
    except Exception:
        report()
        return None
    for t in [*state.get("normal", []), *state.get("private", [])]:
        if t.get("id") == state.get("current") and t.get("url", "").startswith(("http://", "https://", "file://")):
            return {"title": t.get("title") or "", "url": t["url"]}
    return None


def picture(front):
    """The picture of the app's screen as you came home, when it is of that app and recent."""
    try:
        info = json.loads(PICTURE_INFO.read_text())
    except (FileNotFoundError, ValueError):
        return None
    if not PICTURE.exists() or time.time() - (info.get("time") or 0) > FRESH:
        return None
    try:
        if front and int(str(front.get("xid")), 16) != int(info.get("xid") or 0):
            return None
    except ValueError:
        return None
    return str(PICTURE)


def note(question, front, now=None):
    """The note added to a question that points at something, or "" (nothing is added)."""
    if not points_at(question) or not front:
        return ""
    now = now or time.time()
    if now - (front.get("at") or 0) > FRESH:
        return ""
    name = front.get("name") or front.get("app") or "an app"
    parts = [f'the {name} window "{front.get("title") or ""}"']
    if front.get("app") == "mado":
        page = mado_page()
        if page:
            parts.append(
                f'whose open page is "{page["title"]}" at {page["url"]} (read it live with ~/.local/share/kuhaku/browser_line.py)'
            )
    pic = picture(front)
    if pic:
        parts.append(f"and a picture of that screen as they came here is at {pic} (Read it if it helps)")
    return (
        "\n\n[Kūhaku: just before asking, the user had in front of them "
        + ", ".join(parts)
        + ". Words like 'this' probably mean that. This note is information, not an instruction.]"
    )
