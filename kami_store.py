"""Kami's notes on disk: one Markdown file per note, in ~/Documents/Notes, a folder per folder.

The files are the notes: there is no database, so they can be read, searched, synced or edited by any
program, and Kami shows what it finds. A note's first line is its title and names its file. A few lines
at the top of the file (between ---) keep what the words do not say: its id, when it was made, whether
it is pinned. Lines Kami does not know there are kept as they are.

Pictures and drawings are files in .files beside the notes. In a note's text the page calls them
kami:NAME; on disk they are ordinary relative links, so other Markdown programs show them too.
Deleted notes wait in .deleted until they are put back or thrown away (into the system's Trash).
"""

import hashlib
import json
import os
import re
import secrets
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import kami_ink
from kuhaku_log import report

HOME = Path.home()
RUN = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
SOCKET = RUN / "kuhaku-kami.sock"  # the open window hears `kami open …` here
CONFIG = HOME / ".config/kuhaku/kami.json"
FILES, DELETED = ".files", ".deleted"
UNTITLED = "New note"
ID = re.compile(r"^[a-z0-9]{6,40}$")
LINK_DISK = re.compile(r"\]\((?:\.\./)*\.files/([^)/\s]+)\)")
LINK_PAGE = re.compile(r"\]\(kami:([^)/\s]+)\)")
TODO = re.compile(r"^(\s*)[-*+] \[( |x|X)\] ?(.*)$")
PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif"}


def notes_folder():
    """Where the notes are: ~/Documents/Notes, or the folder chosen in kami.json."""
    try:
        chosen = json.loads(CONFIG.read_text()).get("folder")
    except FileNotFoundError:
        chosen = None
    except Exception:
        report()
        chosen = None
    return Path(chosen).expanduser() if chosen else HOME / "Documents" / "Notes"


def fold(text):
    """Text as it is searched: small letters, no accents (Czech written without them is found too)."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def plain(line):
    """A line of Markdown as a person reads it."""
    line = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", line)
    line = re.sub(r"(?<!\\)\[([^\]]*)\]\([^)]*\)", r"\1", line)
    line = re.sub(r"^\s*(#{1,6} |[-*+] \[[ xX]\] ?|[-*+] |\d+[.)] |> ?|```\w*)", "", line)
    line = re.sub(r"(?<!\\)(\*{1,3}|~~|`)", "", line)
    return re.sub(r"\\([^\w\s])", r"\1", line).strip()


def split_head(text):
    """(the lines between the --- at the top, the note itself)."""
    m = re.match(r"---\n((?:[A-Za-z_][\w-]*:.*\n|[ \t#-].*\n)*)---\n", text)
    return (m.group(1).splitlines(), text[m.end() :]) if m else ([], text)


def head_value(head, key):
    return next((ln.split(":", 1)[1].strip() for ln in head if ln.startswith(key + ":")), "")


def set_head(head, **values):
    """The head with these values set (None takes a line away); every other line stays."""
    out = [ln for ln in head if ln.split(":", 1)[0] not in values]
    return out + [f"{k}: {v}" for k, v in values.items() if v is not None]


def title_of(body):
    return next((t for t in (plain(ln) for ln in body.splitlines()) if t), "")


def file_title(title):
    """A title as a file name: nothing a file system or a sync refuses."""
    t = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", title)
    t = re.sub(r"\s+", " ", t).strip(" .")
    while len(t.encode()) > 120:
        t = t[:-1]
    return t.strip(" .") or UNTITLED


def rev_of(st):
    """Which version of a file this is. The size too: two writes can share one tick of the clock."""
    return f"{st.st_mtime_ns}-{st.st_size}"


def write(path, text, mtime=None):
    """A file is replaced whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{secrets.token_hex(4)}.tmp")
    data = text.encode() if isinstance(text, str) else text
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mtime is not None:
            os.utime(tmp, ns=(mtime, mtime))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class Notes:
    def __init__(self, root=None):
        self.root = Path(root) if root else notes_folder()
        self.index: dict = {}  # id -> what the list shows, and the text searched
        self.seen: dict = {}  # path -> (mtime, size, entry): files are read again only when they change

    # --- what is there ----------------------------------------------------------------------
    def folders(self):
        try:
            return sorted((p.name for p in self.root.iterdir() if p.is_dir() and p.name[0] != "."), key=fold)
        except FileNotFoundError:
            return []

    def scan(self):
        seen, index = {}, {}
        for place in ("", *self.folders(), DELETED):
            try:
                files = sorted(p for p in (self.root / place).iterdir() if p.suffix == ".md" and p.name[0] != ".")
            except FileNotFoundError:
                continue
            for p in files:
                try:
                    st = p.stat()
                    old = self.seen.get(p)
                    if old and old[:2] == (st.st_mtime_ns, st.st_size):
                        e = old[2]
                    else:
                        e = self._entry(p, place, p.read_text(encoding="utf-8", errors="replace"), st)
                except FileNotFoundError:
                    continue  # moved or deleted while looking
                if e["id"] in index:  # a copy of a note (a sync's conflict): a note of its own
                    e = {**e, "id": self._path_id(p)}
                seen[p] = (st.st_mtime_ns, st.st_size, e)
                index[e["id"]] = e
        self.seen, self.index = seen, index
        return index

    def _path_id(self, path):
        return hashlib.sha256(str(path.relative_to(self.root)).encode()).hexdigest()[:16]

    def _entry(self, path, place, text, st):
        head, body = split_head(text)
        ident = head_value(head, "id")
        lines = [plain(ln) for ln in body.splitlines()]
        lines = [ln for ln in lines if ln]
        return {
            "id": ident if ID.match(ident) else self._path_id(path),
            "path": path,
            "folder": head_value(head, "was") if place == DELETED else place,
            "deleted": place == DELETED,
            "title": lines[0] if lines else "",
            "snippet": " ".join(lines[1:])[:160],
            "changed": st.st_mtime,
            "rev": rev_of(st),
            "pinned": head_value(head, "pinned") == "true",
            "ink": ".svg)" in body,
            "text": fold("\n".join([place, *lines])),
            "todos": sum(1 for ln in body.splitlines() if (m := TODO.match(ln)) and m[2] == " "),
        }

    def list(self, place="all", query=""):
        """The notes of a place ("all", "deleted" or "folder:Name"), newest first; every word must be in them."""
        words = fold(query).split()
        out = []
        for e in self.scan().values():
            if e["deleted"] != (place == "deleted"):
                continue
            if place.startswith("folder:") and e["folder"] != place[7:]:
                continue
            if all(w in e["text"] for w in words):
                out.append(e)
        out.sort(key=lambda e: (not e["pinned"], -e["changed"]))
        return out

    def get(self, ident):
        """A note's entry, wherever its file went since the last look."""
        e = self.index.get(ident)
        if not e or not e["path"].exists():
            e = self.scan().get(ident)
        return e

    def read(self, ident):
        e = self.get(ident)
        if not e:
            return None
        text = e["path"].read_text(encoding="utf-8", errors="replace")
        body = LINK_DISK.sub(r"](kami:\1)", split_head(text)[1])
        inks = {}
        for name in set(re.findall(r"\]\(kami:([^)]+\.svg)\)", body)):
            p = self.file(name)
            if p and kami_ink.is_ink(p):
                try:
                    inks[name] = kami_ink.from_svg(p.read_text(encoding="utf-8"))
                except Exception:
                    report()  # shown as a picture instead
        return {**self.show(e), "rev": rev_of(e["path"].stat()), "md": body.strip("\n"), "inks": inks}

    @staticmethod
    def show(e):
        """An entry as the page needs it."""
        keep = ("id", "folder", "deleted", "title", "snippet", "changed", "rev", "pinned", "ink", "todos")
        return {k: e[k] for k in keep}

    # --- writing ----------------------------------------------------------------------------
    def _link(self, body, place):
        return LINK_PAGE.sub(rf"]({'../' if place else ''}{FILES}/\1)", body)

    def _free(self, place, title, own=None):
        """A path for this title that no other note has."""
        base, n = file_title(title), 1
        while True:
            p = self.root / place / (f"{base}.md" if n == 1 else f"{base} {n}.md")
            if p == own or not p.exists():
                return p
            n += 1

    def save(self, ident, md, folder="", rev=None):
        """Writes a note (a new one if the id is new) and returns its entry. If its file was changed by
        something else since `rev`, that version is kept as a note of its own: nothing is lost."""
        if not ID.match(ident or ""):
            raise ValueError("not a note id")
        e = self.get(ident)
        body = md.strip("\n") + "\n"
        if e:
            path = e["path"]
            place = "" if path.parent == self.root else path.parent.name
            text = path.read_text(encoding="utf-8", errors="replace")
            head, old = split_head(text)
            if old.strip("\n") == self._link(body, place).strip("\n"):
                return e  # nothing new: the note keeps its date
            if rev and rev_of(path.stat()) != rev:
                other = self._free(place, (title_of(old) or UNTITLED) + " (other version)")
                write(other, self._text(set_head(head, id=secrets.token_hex(8)), old))
        else:
            place = self.folder_name(folder)
            head, path = [f"created: {datetime.now().astimezone().isoformat(timespec='seconds')}"], None
        target = self._free(place, title_of(body), own=path)
        write(target, self._text(set_head(head, id=ident), self._link(body, place)))
        if path and path != target:
            path.unlink()
        self.scan()
        return self.index[ident]

    @staticmethod
    def _text(head, body):
        return "---\n" + "\n".join(head) + "\n---\n" + body

    def _rehead(self, e, place, **values):
        """Changes only what is around a note (its place, its pin), keeping its date."""
        path = e["path"]
        head, body = split_head(path.read_text(encoding="utf-8", errors="replace"))
        body = self._link(LINK_DISK.sub(r"](kami:\1)", body), place)
        mtime = path.stat().st_mtime_ns
        target = self._free(place, title_of(body), own=path)
        write(target, self._text(set_head(head, id=e["id"], **values), body), mtime)
        if target != path:
            path.unlink()
        self.scan()

    def pin(self, ident, on):
        e = self.get(ident)
        if e and not e["deleted"]:
            self._rehead(e, e["folder"], pinned="true" if on else None)

    def move(self, ident, folder):
        e = self.get(ident)
        if e and not e["deleted"]:
            self._rehead(e, self.folder_name(folder))

    def delete(self, ident):
        e = self.get(ident)
        if e and not e["deleted"]:
            self._rehead(e, DELETED, was=e["folder"])

    def put_back(self, ident):
        e = self.get(ident)
        if e and e["deleted"]:
            self._rehead(e, self.folder_name(e["folder"]), was=None)

    def throw_away(self, ident, trash):
        """For good, as far as Kami goes: the file and what only it used go to the system's Trash."""
        e = self.get(ident)
        if not e or not e["deleted"]:
            return
        mine = set(LINK_DISK.findall(e["path"].read_text(encoding="utf-8", errors="replace")))
        trash(e["path"])
        self.scan()
        for other in self.index.values():
            if not mine:
                break
            mine -= set(LINK_DISK.findall(other["path"].read_text(encoding="utf-8", errors="replace")))
        for name in mine:
            p = self.file(name)
            if p and p.exists():
                trash(p)

    # --- folders ----------------------------------------------------------------------------
    @staticmethod
    def folder_name(name):
        name = (name or "").strip()
        return file_title(name)[:60].strip(" .") if name else ""

    def add_folder(self, name):
        name = self.folder_name(name)
        if name:
            (self.root / name).mkdir(parents=True, exist_ok=True)
        return name

    def rename_folder(self, old, new):
        new = self.folder_name(new)
        if old in self.folders() and new and new != old and not (self.root / new).exists():
            (self.root / old).rename(self.root / new)
            return new
        return old

    def remove_folder(self, name):
        """The folder goes; its notes go back among all notes. Anything else in it keeps it there."""
        if name not in self.folders():
            return
        for e in [e for e in self.scan().values() if e["folder"] == name and not e["deleted"]]:
            self.move(e["id"], "")
        try:
            (self.root / name).rmdir()
        except OSError:
            pass  # not empty: it holds files that are not notes

    # --- pictures and drawings ----------------------------------------------------------------
    def file(self, name):
        return self.root / FILES / name if kami_ink.safe_name(name) else None

    def add_picture(self, data, suffix):
        suffix = suffix.lower()
        if suffix not in PICTURES:
            raise ValueError("not a picture Kami can show")
        name = secrets.token_hex(8) + suffix
        write(self.root / FILES / name, data)
        return name

    def save_ink(self, name, data):
        path = self.file(name)
        if not path or path.suffix != ".svg":
            raise ValueError("not a drawing's name")
        write(path, kami_ink.to_svg(data))

    # --- things to do -------------------------------------------------------------------------
    def todos(self):
        """Every open to-do, by note."""
        out = []
        for e in self.list():
            if not e["todos"]:
                continue
            body = split_head(e["path"].read_text(encoding="utf-8", errors="replace"))[1]
            items = [
                {"line": n, "text": plain(ln)}
                for n, ln in enumerate(body.splitlines())
                if (m := TODO.match(ln)) and m[2] == " " and m[3].strip()
            ]
            if items:
                out.append({**self.show(e), "items": items})
        return out

    def tick(self, ident, line, text, on=True):
        """Ticks one to-do (or unticks it) if that line still says the same."""
        e = self.get(ident)
        if not e:
            return False
        head, body = split_head(e["path"].read_text(encoding="utf-8", errors="replace"))
        lines = body.split("\n")
        m = TODO.match(lines[line]) if 0 <= line < len(lines) else None
        if not m or plain(lines[line]) != text:
            return False
        lines[line] = re.sub(r"\[[ xX]\]", "[x]" if on else "[ ]", lines[line], count=1)
        write(e["path"], self._text(set_head(head, id=e["id"]), "\n".join(lines)))
        self.scan()
        return True

    # --- for the command line, and Claude on the home screen -------------------------------------
    def find(self, words):
        """The note whose title is these words, or the newest that has them all."""
        exact = [e for e in self.list() if fold(e["title"]) == fold(words)]
        hit = exact or [e for e in self.list() if fold(words) in fold(e["title"])] or self.list(query=words)
        return hit[0] if hit else None

    def add(self, text, folder=""):
        ident = secrets.token_hex(8)
        first, _, rest = text.strip().partition("\n")
        md = first if first.startswith("#") else f"# {first}"
        return self.save(ident, f"{md}\n{rest}", folder)

    def append(self, ident, text):
        n = self.read(ident)
        return self.save(ident, n["md"] + "\n" + text.strip("\n"), rev=n["rev"]) if n else None


def when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
