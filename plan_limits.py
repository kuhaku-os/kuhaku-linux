"""A Claude plan's session and weekly use, as Claude Code reports it while working (its
rate_limit_event). One small file per account; the home screen and Tsukuru both keep and read them.
Kūhaku never reads or uses the Claude sign-in."""

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from kuhaku_log import report

NAMES = {"five_hour": "session", "seven_day": "week", "seven_day_opus": "opus", "seven_day_sonnet": "sonnet"}


def file_for(shared, acct):
    """Each Claude account has its own plan, so its own numbers, beside the shared file."""
    return Path(shared).with_name(f"plan-limits-{re.sub(r'[^A-Za-z0-9_-]', '-', acct)}.json")


def read(path):
    """The limits kept in path, or None."""
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        report()
        return None


def merge(old, info):
    """old updated with what Claude Code's rate_limit_event says (None when there is nothing)."""
    out = dict(old or {})
    for key, w in ((info or {}).get("unifiedWindows") or {}).items():
        if key in NAMES and isinstance(w, dict) and w.get("utilization") is not None:
            at, u = w.get("resetsAt"), w["utilization"]
            out[NAMES[key]] = {
                "percent": u * 100 if u <= 1 else u,
                "resets": datetime.fromtimestamp(at, UTC).isoformat() if at else None,
            }
    return out or None


def write(path, out):
    """Replace path at once; each process writes its own temporary file, so two never collide."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(out))
        os.replace(tmp, path)
    except OSError:
        report()
