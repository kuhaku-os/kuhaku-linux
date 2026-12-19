#!/usr/bin/env python3
"""Kūhaku's backup of your own files: your home folder, once a day, to a drive or folder you chose.

Each day is a whole, browsable copy (a folder named by its date), yet only what changed takes
new room: unchanged files are hard links to the day before (rsync --link-dest). The last 14 days
and one copy a month for a year are kept. Caches, games, Trash and sign-ins (browser cookies,
login tokens: all got back by signing in again) are left out, so a lost drive holds no sessions.

Where to: "backup_to" in ~/.config/kuhaku/config.json (a folder, often on an external drive).
A drive with a folder named "Kuhaku backup" at its top is found by itself when plugged in.

    kuhaku-backup-files.py          back up if a day has passed and the place is there (kuhaku-session)
    kuhaku-backup-files.py now      back up now
    kuhaku-backup-files.py status   say when the last backup was
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

from kuhaku_config import CONFIG_FILE, STATE_DIR
from kuhaku_log import report

HOME = Path.home()
STATUS = STATE_DIR / "backup.json"
FOLDER = "Kuhaku backup"
DAY = 86400
KEEP_DAYS = 14
KEEP_MONTHS = 12

# Left out: got back by reinstalling or signing in, or not yours to keep (caches, games, Trash).
EXCLUDE = [
    ".cache/",
    ".npm/",
    ".steam/",
    ".local/share/Steam/",
    ".local/share/Trash/",
    ".var/app/*/cache/",
    "node_modules/",
    "__pycache__/",
    ".mypy_cache/",
    ".ruff_cache/",
    ".local/share/kuhaku/",  # the running copy of Kūhaku: installed again from the project
    ".local/state/kuhaku/kuhaku.fifo",
    # Sign-ins: a lost or stolen drive must not hold them.
    ".local/share/keyrings/",
    ".config/chromium/",
    ".config/google-chrome/",
    ".mozilla/",
    ".claude.json*",
    ".claude-accounts/*/.credentials.json",
    ".claude/.credentials.json",
    ".config/gh/hosts.yml",
    ".config/glab-cli/",
    ".config/rclone/",
    ".railway/",
    ".Xauthority",
    "*.sock",
]


def load(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except Exception:
        report()
        return default


def destination():
    """The chosen folder if it is there now, else a plugged-in drive with a "Kuhaku backup" folder."""
    chosen = (load(CONFIG_FILE, {}) or {}).get("backup_to")
    if chosen:
        p = Path(os.path.expanduser(chosen))
        return p if p.is_dir() else None
    for base in (Path("/media") / HOME.name, Path("/run/media") / HOME.name, Path("/mnt")):
        try:
            for drive in base.iterdir():
                if (drive / FOLDER).is_dir():
                    return drive / FOLDER
        except OSError:
            continue
    return None


def status():
    return load(STATUS, {}) or {}


def save_status(**values):
    s = status()
    s.update(values)
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1))
    os.replace(tmp, STATUS)


def keep(names, today):
    """Which dated copies stay: the last KEEP_DAYS, and the first of each of the last KEEP_MONTHS months."""
    days = sorted({n for n in names if len(n) == 10 and n[4] == "-" and n[7] == "-"})
    kept = set(days[-KEEP_DAYS:])
    months: dict[str, str] = {}
    for n in days:
        months.setdefault(n[:7], n)
    kept |= set(sorted(months.values())[-KEEP_MONTHS:])
    kept.add(today)
    return kept


def notify(title, body):
    try:
        subprocess.run(["notify-send", "-a", "Backup", title, body], timeout=10, check=False)
    except Exception:
        report()


def run():
    dest = destination()
    if not dest:
        save_status(place=None)
        return 2
    kind = subprocess.run(["stat", "-f", "-c", "%T", str(dest)], capture_output=True, text=True).stdout.strip()
    if kind in ("msdos", "vfat", "exfat", "fuseblk"):
        # No hard links there: every day would be a whole new copy and the drive would soon be full.
        save_status(error=f"the drive is formatted as {kind}; backups need ext4 (or NTFS)", failed=time.time())
        notify("Backup can't use this drive", f"{dest} is formatted as {kind}. Backups need a drive formatted as ext4.")
        return 1
    root = dest / socket.gethostname()
    root.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    past = sorted(p.name for p in root.iterdir() if p.is_dir() and p.name != today and len(p.name) == 10)
    target = root / today
    cmd = ["rsync", "-aHAX", "--delete", "--delete-excluded", "--partial", "--one-file-system", "--quiet"]
    cmd += [f"--exclude={e}" for e in EXCLUDE]
    try:  # a backup folder inside the home folder is never copied into itself
        cmd.append(f"--exclude=/{dest.resolve().relative_to(HOME.resolve())}/")
    except ValueError:
        pass  # outside the home folder, as usual
    if past:
        cmd.append(f"--link-dest={root / past[-1]}")
    cmd += [f"{HOME}/", f"{target}/"]
    save_status(place=str(dest), running=time.time())
    started = time.time()
    proc = subprocess.run(["nice", "-n", "19", "ionice", "-c", "3", *cmd], capture_output=True, text=True)
    # 24: some files vanished while copying (normal for a home in use).
    if proc.returncode not in (0, 24):
        err = (proc.stderr or "").strip().splitlines()[-1:] or [f"rsync ended with {proc.returncode}"]
        save_status(running=None, error=err[0][:300], failed=time.time())
        notify("Backup failed", f"Your files could not be copied to {dest}: {err[0][:200]}")
        return 1
    for name in set(past) - keep(past + [today], today):
        shutil.rmtree(root / name, ignore_errors=True)
    save_status(running=None, error=None, last=time.time(), took=round(time.time() - started))
    return 0


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "status":
        s = status()
        last = s.get("last")
        print(
            f"Last backup: {datetime.fromtimestamp(last):%Y-%m-%d %H:%M} to {s.get('place')}"
            if last
            else "No backup yet."
        )
        return 0
    if arg != "now" and time.time() - (status().get("last") or 0) < DAY:
        return 0
    try:
        return run()
    except Exception:
        report()
        save_status(running=None, error="the backup stopped with a fault (see the log)", failed=time.time())
        return 1


if __name__ == "__main__":
    sys.exit(main())
