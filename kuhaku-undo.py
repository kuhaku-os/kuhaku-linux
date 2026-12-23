#!/usr/bin/env python3
"""Goes back to the Kūhaku that was installed before the last change.

dev/install keeps the version it is about to replace (keep, below) in .versions in the running
copy. Going back puts those files in place again and restarts the home screen. Settings, notes,
mail and everything else of yours are not touched.

    kuhaku-undo.py          go back one version (again: one more)
    kuhaku-undo.py redo     return to the version last gone back from
    kuhaku-undo.py list     the versions kept, newest first
    kuhaku-undo.py auto     kuhaku-session, when the home screen cannot start: go back only if the
                            installed version has never run well (exit 0 if it went back)

It must work when the rest of Kūhaku is broken, so it uses nothing but Python itself.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.environ.get("KUHAKU_HOME") or Path.home() / ".local/share/kuhaku")
KEEP = 5
ME = "kuhaku-undo.py"  # never taken away: a version from before it must not remove the way back


def manifest(folder):
    """The files a version is made of ({path: sha256}), or None."""
    try:
        found = json.loads((folder / ".installed.json").read_text())
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and found else None


def versions(home):
    """The versions kept, newest first."""
    try:
        return sorted((p for p in (home / ".versions").iterdir() if p.name[0].isdigit() and manifest(p)), reverse=True)
    except OSError:
        return []


def save(home, name):
    """A whole copy of the installed version as .versions/<name>; it appears there only when complete."""
    files = manifest(home)
    if files is None:
        return None
    shelf = home / ".versions"
    part, whole = shelf / f".part-{os.getpid()}", shelf / name
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)
    try:
        for f in files:
            if (home / f).is_file():
                (part / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(home / f, part / f)
        shutil.copy2(home / ".installed.json", part / ".installed.json")
        shutil.rmtree(whole, ignore_errors=True)
        part.rename(whole)
    finally:
        shutil.rmtree(part, ignore_errors=True)
    return whole


def keep(home):
    """Keep the installed version before it is replaced, and only the newest few."""
    kept = save(home, time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 10**9:09d}")
    for old in versions(home)[KEEP:]:
        shutil.rmtree(old)
    return kept


def put_back(home, version):
    """Make the running copy the kept version. The list of files goes last, so a stop halfway can be repeated."""
    then, now = manifest(version), manifest(home) or {}
    if then is None:
        raise ValueError(f"{version} is not a whole version")
    for f in [*then, ".installed.json"]:
        if not (version / f).is_file():
            continue
        (home / f).parent.mkdir(parents=True, exist_ok=True)
        new = home / (f + ".installing")
        shutil.copy2(version / f, new)
        os.replace(new, home / f)  # a running app never sees a half-written file
    for f in now:
        if f not in then and f != ME:
            (home / f).unlink(missing_ok=True)


def back(home):
    kept = versions(home)
    if not kept:
        return None
    save(home, "undone")
    put_back(home, kept[0])
    shutil.rmtree(kept[0])
    return kept[0].name


def redo(home):
    undone = home / ".versions" / "undone"
    if manifest(undone) is None:
        return None
    keep(home)
    put_back(home, undone)
    shutil.rmtree(undone)
    return "undone"


def ran_well(home):
    """Whether the installed version has once stayed up for a minute (kuhaku-session writes ran-well)."""
    try:
        now = hashlib.sha256((home / ".installed.json").read_bytes()).hexdigest()
        return (home / ".versions" / "ran-well").read_text().strip() == now
    except OSError:
        return False


def when(name):
    return time.strftime("%Y-%m-%d %H:%M", time.strptime(name[:15], "%Y%m%d-%H%M%S"))


def main(args):
    what = args[0] if args else "back"
    if what == "list":
        for v in versions(HOME):
            print(f"replaced {when(v.name)}")
        return 0
    if what == "auto":
        return 0 if not ran_well(HOME) and back(HOME) else 1
    if what not in ("back", "redo"):
        print(__doc__)
        return 2
    done = redo(HOME) if what == "redo" else back(HOME)
    if not done:
        print("There is no version to return to.")
        return 1
    print("The newer version is in place again." if what == "redo" else f"Back to the version replaced {when(done)}.")
    subprocess.run([str(HOME / "kuhaku-watchdog"), "restart"], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
