#!/usr/bin/env python3
"""Eiga (映画, "film"): make a film from your takes, with Claude as the editor.

Bring in the takes (camera files and, if you had one, the separate mic's recordings). Eiga makes
light review copies on the graphics chip, lays the mic under the camera it belongs to, measures the
sound, hears every word and says which takes are ready. Claude cuts a first draft from a short
brief; you watch it, leave notes at the moment they are about, and Claude makes the next draft.
When it is right, Eiga renders the final in full quality, with captions.

This is the window: the page (eiga/eiga.html) in WebKit. The film work is eiga_core.py; pictures
and sound are eiga_media.py, in its own process, so the window never waits.

    eiga [FILM FOLDER]
"""

import signal
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from eiga_core import Studio
from kuhaku_log import report
from kuhaku_pick import pick_command
from kuhaku_webapp import GLib, WebApp  # GTK 4 where it is installed, GTK 3 otherwise
from miru_files import MediaServer


class FilmServer(MediaServer):
    """Miru's media server, keeping every file it was given (thumbnails, review copies, drafts)
    under a token of its own, so the page can show many at once."""

    def __init__(self):
        super().__init__()
        self.tokens: dict[str, str] = {}

    def url_for(self, path: Path) -> str:
        key = str(path)
        token = self.tokens.get(key)
        if not token:
            token = self._token(16)
            self.tokens[key] = token
            self.files[token] = path
        stamp = int(path.stat().st_mtime) if path.exists() else 0  # a new render is a new address
        return f"http://127.0.0.1:{self.port}/{token}/{urllib.parse.quote(path.name)}?v={stamp}"

    def url(self, path: Path) -> str:  # never forget the others
        return self.url_for(path)


class Eiga:
    def __init__(self, start=None):
        self.start = start
        self.media = FilmServer()
        self.app = WebApp(
            "space.kuhaku.Eiga",
            "Eiga",
            "eiga",
            on_message=self.studio_message,
            on_ready=self.ready,
            media=True,
            right_click=False,
            fixed_zoom=True,
        )
        self.studio = Studio(self)
        self.app.load((HERE / "eiga" / "eiga.html").as_uri())

    def studio_message(self, msg):
        self.studio.handle(msg)

    def ready(self):
        self.studio.ready()
        if self.start and (Path(self.start) / "film.json").exists():
            self.studio.open_film(Path(self.start).resolve())

    # the host, for the studio --------------------------------------------------------------
    def js(self, fn, payload=None):
        self.app.js(fn, payload)

    def later(self, f, *args):
        self.app.later(f, *args)

    def later_ms(self, ms, f):
        GLib.timeout_add(ms, f)

    def url_for(self, path):
        return self.media.url_for(Path(path))

    def pick(self, done, single=False, accept=("video/*", "audio/*")):
        title = ("Add pictures", "Add") if list(accept) == ["image/*"] else ("Add footage", "Add")
        args = pick_command(title, single=single, accept=list(accept))
        if not args:
            self.js("toast", {"text": "No file picker here."})
            return

        def run():
            import json

            try:
                paths = json.loads(subprocess.run(args, capture_output=True, text=True).stdout or "[]")
            except Exception:
                report()
                paths = []
            if paths:
                self.later(done, paths)

        threading.Thread(target=run, daemon=True).start()

    def show_folder(self, path):
        try:
            subprocess.Popen(["miru", str(path)], start_new_session=True)
        except OSError:
            subprocess.Popen(["xdg-open", str(path)], start_new_session=True)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    eiga = Eiga(sys.argv[1] if len(sys.argv) > 1 else None)
    eiga.app.run()
