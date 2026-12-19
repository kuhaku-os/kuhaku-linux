"""What on this computer needs you: shown on the home screen only while something does.

Each need is a short word for the bar, a sentence for its tooltip, and what Claude is asked when
it is clicked. Everything here is a quick look (a file's time, the disk's free room, a flag file),
cheap enough for the home screen's main loop every few minutes.
"""

import json
import os
import time
from pathlib import Path

from kuhaku_config import STATE_DIR
from kuhaku_log import report

DAY = 86400
BACKUP = STATE_DIR / "backup.json"
HEALTH = STATE_DIR / "health.txt"
REBOOT = Path("/var/run/reboot-required")
STALE_BACKUP = 3 * DAY  # a missed day or two is fine (the drive was not plugged in)


def disk(path=Path.home()):
    st = os.statvfs(path)
    free = st.f_bavail * st.f_frsize
    total = st.f_blocks * st.f_frsize
    if total and (free / total < 0.08 or free < 10 * 2**30):
        gb = free / 2**30
        return {
            "key": "disk",
            "word": "Disk full",
            "detail": f"Only {gb:.0f} GB left on the disk.",
            "ask": f"My disk has only {gb:.0f} GB free. Find what takes the most room and suggest what I could "
            "remove (caches first); ask me before deleting anything.",
        }
    return None


def backup(now=None):
    now = now or time.time()
    try:
        s = json.loads(BACKUP.read_text())
    except FileNotFoundError:
        s = {}
    except Exception:
        report()
        return None
    last = s.get("last") or 0
    if s.get("error") and (s.get("failed") or 0) > last:
        return {
            "key": "backup",
            "word": "Backup failed",
            "detail": f"The last backup failed: {s['error']}",
            "ask": f"Kūhaku's backup of my files failed: {s['error']}. Find out why (kuhaku-backup-files.py, "
            "~/.local/state/kuhaku/backup.json) and fix it.",
        }
    if not last:
        return {
            "key": "backup",
            "word": "No backup",
            "detail": "Your files are not backed up anywhere yet.",
            "ask": "My files are not backed up yet. Help me set up Kūhaku's backup (kuhaku-backup-files.py): "
            "ask me which drive or folder to use, set backup_to in ~/.config/kuhaku/config.json, and run the "
            "first backup.",
        }
    if now - last > STALE_BACKUP:
        days = int((now - last) // DAY)
        return {
            "key": "backup",
            "word": "Backup old",
            "detail": f"The last backup was {days} days ago. Plug in the backup drive.",
            "ask": f"My last backup was {days} days ago. Check whether the backup drive or folder is there, "
            "and run kuhaku-backup-files.py now if it is.",
        }
    return None


def restart():
    if REBOOT.exists():
        return {
            "key": "restart",
            "word": "Restart",
            "detail": "Updates were installed that need a restart.",
            "ask": "Updates on my computer need a restart. Tell me which ones, and whether anything open "
            "should be saved first.",
        }
    return None


def faults(now=None):
    """Faults that keep coming back (kuhaku-health.py writes them, at most a day old)."""
    now = now or time.time()
    try:
        if now - HEALTH.stat().st_mtime > 2 * DAY:
            return None
        lines = [ln for ln in HEALTH.read_text().splitlines()[1:] if ln.strip() and not ln.startswith("Nothing ")]
    except FileNotFoundError:
        return None
    if not lines:
        return None
    return {
        "key": "faults",
        "word": "Faults",
        "detail": f"{len(lines)} faults keep coming back." if len(lines) > 1 else "A fault keeps coming back.",
        "ask": "Kūhaku's health check found faults that keep coming back; they are listed in "
        "~/.local/state/kuhaku/health.txt. Work on Kūhaku in ~/Projects/kuhaku-linux: find each cause and "
        "fix it there, then add a lesson and a guard as its CLAUDE.md says.",
    }


def needs():
    out = []
    for check in (backup, disk, restart, faults):
        try:
            n = check()
        except Exception:
            report()
            n = None
        if n:
            out.append(n)
    return out
