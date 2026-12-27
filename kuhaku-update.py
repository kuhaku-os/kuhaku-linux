#!/usr/bin/env python3
"""Brings a person's own copy of Kūhaku up to date with the package, at login (kuhaku-start).

The package puts Kūhaku in /usr/share/kuhaku/app; each person runs a copy in ~/.local/share/kuhaku
that Claude may change. When the package is newer, its files go into that copy:

- the version being replaced is kept first (kuhaku-undo.py), and comes back if anything fails;
- a file the person changed stays theirs while the package's own did not change; if both did, the
  package's goes in, theirs stays in the kept version, and one notice says so;
- a version gone back from is not put in again; the next newer one is;
- a copy made by dev/install, from a project on this computer, is left alone.

Launchers, app entries and icons come along by the same rule. Settings are never touched.
"""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SHARE = Path(os.environ.get("KUHAKU_SHARE") or "/usr/share/kuhaku")
HOME = Path.home()
COPY = Path(os.environ.get("KUHAKU_HOME") or HOME / ".local/share/kuhaku")
LIST = ".installed.json"
FROM = ".from-package"  # the package's list this copy last took, and what it put in the home folder
PIECES = (".local/bin", ".local/share/applications", ".local/share/icons", ".local/share/themes")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    try:
        return sha(path.read_bytes())
    except OSError:
        return None


def read(path):
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def write(path, data, mode):
    """Whole or not at all: a running app never sees a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".installing")
    new.write_bytes(data)
    new.chmod(mode)
    os.replace(new, path)


def git(copy, *args):
    r = subprocess.run(["git", "-C", str(copy), *args], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def first_list(copy, new):
    """A copy from before these lists: its own history began with the files as they were installed."""
    root = git(copy, "rev-list", "--max-parents=0", "HEAD").split()
    before = [f for f in git(copy, "ls-tree", "-r", "-z", "--name-only", root[0]).split("\0") if f] if root else []
    changed = set(git(copy, "diff", "--name-only", "-z", root[0]).split("\0")) if root else set()
    known = {}
    for f in before or new:
        live = file_sha(copy / f)
        if live and f != LIST:
            known[f] = live
            if f in changed:
                was = subprocess.run(["git", "-C", str(copy), "show", f"{root[0]}:{f}"], capture_output=True)
                known[f] = sha(was.stdout)
    return known


def undo_tool():
    spec = importlib.util.spec_from_file_location("kuhaku_undo", Path(__file__).resolve().parent / "kuhaku-undo.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def update_copy(app, copy, new):
    """The package's files into the copy. Returns the changed files that had to give way."""
    undo = undo_tool()
    old = read(copy / LIST)
    sure = bool(old)  # the list says what Kūhaku put there; a history may hold other things too
    if not old:
        old = first_list(copy, new)
        write(copy / LIST, json.dumps(old, indent=0, sort_keys=True).encode(), 0o644)
    kept = undo.keep(copy)
    gave_way = []
    try:
        for f, want in new.items():
            live = file_sha(copy / f)
            if live == want:
                continue
            theirs = live is not None and f in old and live != old[f]
            if theirs and old[f] == want:
                continue  # only the person changed it
            if theirs:
                gave_way.append(f)
            write(copy / f, (app / f).read_bytes(), (app / f).stat().st_mode & 0o777)
        for f, was in old.items():
            if sure and f not in new and file_sha(copy / f) == was:
                (copy / f).unlink()
        write(copy / LIST, json.dumps(new, indent=0, sort_keys=True).encode(), 0o644)
    except Exception:
        if kept:
            undo.put_back(copy, kept)
            shutil.rmtree(kept, ignore_errors=True)
        raise
    return gave_way


def update_pieces(source, home, was):
    """Launchers, app entries and icons. One the person changed or took away stays so."""
    now = {}
    hidden = set()
    try:
        hidden = set(Path("/etc/kuhaku/hidden-apps").read_text().split())
    except OSError:
        pass
    for top in PIECES:
        for src in sorted((source / top).rglob("*")):
            if not src.is_file():
                continue
            f = src.relative_to(source).as_posix()
            data, mode = src.read_bytes(), src.stat().st_mode & 0o777
            if top in PIECES[:2]:
                data = data.replace(b"$HOME", str(home).encode())
            if top == ".local/bin":
                mode |= 0o111
            if f.endswith(".desktop") and src.stem in hidden and b"\nNoDisplay=true" not in data:
                data = data.replace(b"[Desktop Entry]\n", b"[Desktop Entry]\nNoDisplay=true\n", 1)
            live, want = file_sha(home / f), sha(data)
            if f in was:
                mine = live != was[f]
            else:  # not told what was there before: the launchers are Kūhaku's, the rest only if missing
                mine = live is not None and top != ".local/bin"
            if live != want and not mine:
                write(home / f, data, mode)
            now[f] = want if live == want or not mine else was.get(f, want)
    return now


def keep_private(copy):
    """Things .gitignore names (Mado's profile, models) leave the copy's history if an older
    version, installed without that file, had put them there. The files themselves stay."""
    if (copy / ".gitignore").is_file() and git(copy, "ls-files", "-ci", "--exclude-standard"):
        listed = git(copy, "ls-files", "-ciz", "--exclude-standard")
        subprocess.run(
            ["git", "-C", str(copy), "rm", "-q", "--cached", "--pathspec-from-file=-", "--pathspec-file-nul"],
            input=listed,
            text=True,
            capture_output=True,
        )


def tell(gave_way):
    names = ", ".join(gave_way[:3]) + (" and more" if len(gave_way) > 3 else "")
    text = f"Kūhaku was updated. Your own changes to {names} are kept in the version before; ask to bring them back."
    subprocess.Popen(
        ["sh", "-c", 'sleep 25; notify-send "Kūhaku" "$1"', "sh", text],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def main():
    app = SHARE / "app"
    new, package = read(app / LIST), file_sha(app / LIST)
    if not new or not COPY.is_dir():
        return 0
    try:
        project = (COPY / ".project").read_text().strip()
        if project and Path(project).is_dir():
            return 0
    except OSError:
        pass
    done = read(COPY / FROM)
    if done.get("package") == package:
        return 0
    gave_way = [] if read(COPY / LIST) == new else update_copy(app, COPY, new)
    pieces = update_pieces(SHARE / "home", HOME, done.get("pieces", {}))
    write(COPY / FROM, json.dumps({"package": package, "pieces": pieces}, indent=0).encode(), 0o644)
    keep_private(COPY)
    if gave_way:
        tell(gave_way)
    return 0


if __name__ == "__main__":
    sys.exit(main())
