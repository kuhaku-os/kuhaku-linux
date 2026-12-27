"""Kami's window: the page (kami/kami.html) in WebKit, and what it asks for. The notes are kami_store.py."""

import base64
import json
import os
import re
import socket
import subprocess
import threading
from pathlib import Path

import kami_ai
import kami_ink
from kami_store import FILES, PICTURES, RUN, SOCKET, Notes, file_title
from kuhaku_log import report
from kuhaku_pick import pick_command
from kuhaku_webapp import GTK, Gdk, Gio, GLib, WebApp, WebKit, open_url

HERE = Path(__file__).resolve().parent
NOTES_FRONT = RUN / "kuhaku-notes-front"  # while Kami is in front its paper takes the pen (tablet_ink.py)
MAX_PICTURE = 40_000_000


class Kami:
    def __init__(self, start=None):
        self.start = start  # {"open": id} or {"new": title}, once the page is up
        self.up = False
        self.notes = Notes()
        self.known = {}  # note id -> the version of its file the page has
        self.view = {"place": "all", "query": ""}
        self.monitors, self.told = [], 0
        self.asking = 0
        self.closing = False
        self.gone = False  # no longer the Kami that others reach
        self.app = WebApp(
            "space.kuhaku.Kami",
            "Kami",
            "kami",
            on_message=self.handle,
            zoom=1.12,
            spelling=["cs_CZ", "en_US"],
            menus=True,
            on_ready=self.ready,
            fixed_zoom=True,
        )
        self.app.load((HERE / "kami" / "kami.html").as_uri())
        threading.Thread(target=self.listen, daemon=True).start()

    # --- the page ---------------------------------------------------------------------------
    def handle(self, m):
        f = self.MESSAGES.get(m.get("type"))
        if not f:
            return
        try:
            f(self, m)
        except Exception as e:
            report()
            self.app.js("trouble", {"text": f"That did not work: {str(e)[:160]}", "type": m.get("type")})

    def ready(self):
        first, self.up = not self.up, True
        self.app.js("setBase", (self.notes.root / FILES).as_uri() + "/")
        self.push()
        if first:
            win = self.app.win
            win.connect("notify::is-active", lambda *_: self.front())
            win.connect("close-request" if GTK == 4 else "delete-event", self.close)
            self.front()
            self.watch()
        self.app.js("begin", self.start or {})
        self.start = None

    def push(self, *_):
        """The list as it is now."""
        entries = self.notes.list(self.view["place"], self.view["query"])
        self.app.js(
            "setList",
            {
                "place": self.view["place"],
                "query": self.view["query"],
                "folders": self.notes.folders(),
                "notes": [self.notes.show(e) for e in entries],
                "todo": sum(e["todos"] for e in self.notes.index.values() if not e["deleted"]),
                "deleted": sum(e["deleted"] for e in self.notes.index.values()),
            },
        )

    def on_list(self, m):
        self.view = {"place": m.get("place") or "all", "query": m.get("query") or ""}
        self.push()

    def on_open(self, m):
        self.app.js("showNote", self.notes.read(m["id"]))

    def on_have(self, m):
        """The page took that version. Only then may a save go over it: someone may have typed meanwhile."""
        self.known[m["id"]] = m["rev"]

    def on_save(self, m):
        for name, data in (m.get("inks") or {}).items():
            self.notes.save_ink(name, data)
        e = self.notes.save(m["id"], m["md"], m.get("folder") or "", self.known.get(m["id"]))
        self.known[e["id"]] = e["rev"]
        self.app.js("saved", {**self.notes.show(e), "n": m.get("n")})
        self.push()

    def changed(self, ident):
        """After Kami itself changed a file: the page has this version."""
        e = self.notes.get(ident)
        if e:
            self.known[ident] = e["rev"]
        self.push()

    def on_pin(self, m):
        self.notes.pin(m["id"], m.get("on"))
        self.changed(m["id"])

    def on_move(self, m):
        self.notes.move(m["id"], m.get("folder") or "")
        self.changed(m["id"])

    def on_delete(self, m):
        self.notes.delete(m["id"])
        self.changed(m["id"])

    def on_put_back(self, m):
        self.notes.put_back(m["id"])
        self.changed(m["id"])

    def on_throw_away(self, m):
        self.notes.throw_away(m["id"], lambda p: Gio.File.new_for_path(str(p)).trash(None))
        self.push()

    def on_folder_add(self, m):
        name = self.notes.add_folder(m.get("name"))
        if name:
            self.view = {"place": "folder:" + name, "query": ""}
        self.watch()
        self.push()

    def on_folder_rename(self, m):
        name = self.notes.rename_folder(m["old"], m.get("name"))
        self.view = {"place": "folder:" + name, "query": ""}
        self.watch()
        self.push()

    def on_folder_remove(self, m):
        self.notes.remove_folder(m["name"])
        self.view = {"place": "all", "query": ""}
        self.watch()
        self.push()

    def on_todos(self, _m):
        self.app.js("showTodos", self.notes.todos())

    def on_tick(self, m):
        if self.notes.tick(m["id"], int(m["line"]), m["text"], bool(m.get("on"))):
            self.changed(m["id"])
        else:  # the note changed meanwhile: show it as it is
            self.on_todos(m)

    # --- pictures -----------------------------------------------------------------------------
    def on_picture(self, _m):
        """Kūhaku's picker, for pictures."""
        args = pick_command(("Add a picture", "Add"), accept=["image/*"])
        if not args:
            self.app.js("trouble", {"text": "No file picker here. Drop the picture on the note instead."})
            return

        def run():
            try:
                paths = json.loads(subprocess.run(args, capture_output=True, text=True).stdout or "[]")
            except Exception:
                report()
                paths = []
            if paths:
                self.app.later(self.add_pictures, paths)

        threading.Thread(target=run, daemon=True).start()

    def add_pictures(self, paths):
        names = []
        for p in map(Path, paths):
            if p.suffix.lower() in PICTURES and p.is_file() and p.stat().st_size <= MAX_PICTURE:
                names.append(self.notes.add_picture(p.read_bytes(), p.suffix))
        if len(names) < len(paths):
            self.app.js("trouble", {"text": "Some of these are not pictures Kami can show."})
        if names:
            self.app.js("addPictures", names)

    def on_paste_picture(self, m):
        """A picture pasted or dropped: a data: address."""
        head, _, data = (m.get("data") or "").partition(",")
        suffix = "." + head.partition("/")[2].partition(";")[0].replace("jpeg", "jpg").replace("svg+xml", "svg")
        self.app.js("addPictures", [self.notes.add_picture(base64.b64decode(data), suffix)])

    # --- taking things out --------------------------------------------------------------------
    def on_copy(self, m):
        self.app.copy_text(m.get("text") or "")

    def on_copy_picture(self, m):
        path = self.notes.file(m["name"])
        if not path:
            return
        data = kami_ink.to_png(m["ink"], 2) if m.get("ink") else path.read_bytes()
        texture_from = GLib.Bytes.new(data)
        if GTK == 4:
            self.app.win.get_clipboard().set_texture(Gdk.Texture.new_from_bytes(texture_from))
        else:
            from gi.repository import GdkPixbuf, Gtk

            loader = GdkPixbuf.PixbufLoader()
            loader.write_bytes(texture_from)
            loader.close()
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_image(loader.get_pixbuf())
        self.app.js("trouble", {"text": "Copied as a picture"})

    @staticmethod
    def downloads(name, suffix):
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or str(Path.home() / "Downloads")
        Path(folder).mkdir(parents=True, exist_ok=True)
        p, n = Path(folder) / f"{name}{suffix}", 2
        while p.exists():
            p, n = p.with_name(f"{name} {n}{suffix}"), n + 1
        return p

    def on_export(self, m):
        e = self.notes.get(m["id"])
        if not e:
            return
        name = file_title(e["title"])
        if m.get("as") == "pdf":
            self.pdf(self.downloads(name, ".pdf"))
            return
        n = self.notes.read(m["id"])
        out = self.downloads(name, ".md")
        md = n["md"]
        used = [p for p in map(self.notes.file, set(re.findall(r"\]\(kami:([^)\s]+)\)", md))) if p and p.exists()]
        if used:  # its pictures go along, in a folder beside it
            side = out.with_name(out.stem + " pictures")
            side.mkdir(exist_ok=True)
            for p in used:
                (side / p.name).write_bytes(p.read_bytes())
                md = md.replace(f"](kami:{p.name})", f"](<{side.name}/{p.name}>)")
        out.write_text(md + "\n", encoding="utf-8")
        self.app.js("exported", {"path": str(out), "name": out.name})

    def pdf(self, out):
        from gi.repository import Gtk

        settings = Gtk.PrintSettings()
        settings.set_printer("Print to File")
        settings.set(Gtk.PRINT_SETTINGS_OUTPUT_FILE_FORMAT, "pdf")
        settings.set(Gtk.PRINT_SETTINGS_OUTPUT_URI, out.as_uri())
        op = WebKit.PrintOperation.new(self.app.view)
        op.set_print_settings(settings)
        failed = []
        op.connect("failed", lambda _o, err: failed.append(err.message))

        def done(_op):
            self.printing = None
            if failed or not out.exists():
                self.app.js("trouble", {"text": "The PDF could not be made. " + " ".join(failed)[:120]})
            else:
                self.app.js("exported", {"path": str(out), "name": out.name})

        op.connect("finished", done)
        self.printing = op  # kept until it is done
        op.print_()

    def on_show_file(self, m):
        path = m.get("path") or str(self.notes.root)
        miru = Path.home() / ".local/bin/miru"
        subprocess.Popen([str(miru) if miru.exists() else "xdg-open", path], start_new_session=True)

    def on_link(self, m):
        if str(m.get("url", "")).startswith(("http://", "https://", "mailto:")):
            open_url(m["url"])

    # --- the assistant --------------------------------------------------------------------------
    def on_ask(self, m):
        for name, data in (m.get("inks") or {}).items():  # drawings as they are on the page now
            self.notes.save_ink(name, data)
        self.asking += 1
        n = self.asking

        def run():
            try:
                # notes of its own: the window's index is not shared between threads
                out = kami_ai.ask(Notes(self.notes.root), m["request"], m.get("md") or "", bool(m.get("everything")))
            except Exception as e:
                report()
                out = {"error": str(e)[:200] or "no answer"}
            self.app.later(lambda: n == self.asking and self.app.js("answer", {**out, "n": m.get("n")}))

        threading.Thread(target=run, daemon=True).start()

    def on_ask_stop(self, _m):
        self.asking += 1  # what comes back is no longer wanted

    # --- the window ---------------------------------------------------------------------------------
    def front(self):
        try:
            if self.app.win.is_active():
                NOTES_FRONT.write_text(str(os.getpid()))
            elif NOTES_FRONT.exists() and NOTES_FRONT.read_text() == str(os.getpid()):
                NOTES_FRONT.unlink()
        except OSError:
            report()

    def close(self, *_):
        """The page saves what was just written, says bye, and only then the window goes."""
        if self.closing:
            return False
        self.closing = True
        self.app.eval("bye()")
        GLib.timeout_add(1500, self.out_of_sight)  # a page that does not answer cannot keep the window
        GLib.timeout_add_seconds(20, self.leave)  # nor stay forever; until then it may still save
        return True

    def on_still(self, _m):
        """Closing: the page waits for the keys still on their way to it (kami.js, bye)."""
        self.app.js("still")

    def out_of_sight(self):
        """Closed for the eye; a slow page still gets its time to save. Kami opened now is a new one."""
        self.let_go()
        self.app.win.set_visible(False)
        return False

    def let_go(self):
        if not self.gone:
            self.gone = True
            NOTES_FRONT.unlink(missing_ok=True)
            SOCKET.unlink(missing_ok=True)

    def leave(self, *_):
        self.let_go()
        self.app.quit()
        return False

    def watch(self):
        """Hears notes changed by anything else: a sync, an editor, Claude."""
        for mon in self.monitors:
            mon.cancel()
        self.monitors = []
        self.notes.root.mkdir(parents=True, exist_ok=True)
        for d in (self.notes.root, *(self.notes.root / f for f in self.notes.folders())):
            mon = Gio.File.new_for_path(str(d)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            mon.connect("changed", self.heard)
            self.monitors.append(mon)

    def heard(self, _mon, f, other, *_):
        """A file swapped into place is told as a move: from a hidden name (f) to the note's (other)."""
        names = [x.get_basename() or "." for x in (f, other) if x]
        if not self.told and not all(n.startswith(".") for n in names):
            self.told = GLib.timeout_add(400, self.look_again)

    def look_again(self):
        self.told = 0
        folders = self.notes.folders()
        if len(folders) + 1 != len(self.monitors):
            self.watch()
        self.push()
        moved = [i for i, e in self.notes.index.items() if i in self.known and self.known[i] != e["rev"]]
        if moved:
            self.app.js("outside", moved)
        return False

    def listen(self):
        """`kami open …` while Kami is open: it goes to this window."""
        try:
            SOCKET.unlink(missing_ok=True)
            s = socket.socket(socket.AF_UNIX)
            s.bind(str(SOCKET))
            os.chmod(SOCKET, 0o600)
            s.listen(2)
            while True:
                c, _ = s.accept()
                with c:
                    c.settimeout(2)
                    try:
                        m = json.loads(c.recv(65536) or b"{}")
                    except (OSError, ValueError):
                        continue  # not ours
                self.app.later(self.asked, m)
        except Exception:
            report()

    def asked(self, m):
        self.app.present()
        if self.up:
            self.app.js("begin", m)
        else:
            self.start = m

    MESSAGES = {
        "list": on_list,
        "open": on_open,
        "have": on_have,
        "save": on_save,
        "pin": on_pin,
        "move": on_move,
        "delete": on_delete,
        "putBack": on_put_back,
        "throwAway": on_throw_away,
        "folderAdd": on_folder_add,
        "folderRename": on_folder_rename,
        "folderRemove": on_folder_remove,
        "todos": on_todos,
        "tick": on_tick,
        "picture": on_picture,
        "pastePicture": on_paste_picture,
        "copy": on_copy,
        "copyPicture": on_copy_picture,
        "export": on_export,
        "showFile": on_show_file,
        "link": on_link,
        "ask": on_ask,
        "askStop": on_ask_stop,
        "still": on_still,
        "bye": leave,
    }
