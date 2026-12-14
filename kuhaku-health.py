#!/usr/bin/env python3
"""Kūhaku's health: faults that keep coming back are told, so they get fixed before they are felt.

Every program writes its faults to ~/.local/state/kuhaku/logs (kuhaku_log). Once a week this reads
the last seven days and, if a fault came back on three days or more, leaves one quiet notice
("Kūhaku's health: 2 faults keep coming back") and the full list in
~/.local/state/kuhaku/health.txt, ready to hand to Claude ("fix what health.txt lists").

    kuhaku-health.py          report if a week has passed since the last one (kuhaku-session runs it)
    kuhaku-health.py now      report now, whatever the date, and print it
"""

import re
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

STATE = Path.home() / ".local/state/kuhaku"
LOGS = STATE / "logs"
REPORT = STATE / "health.txt"
LAST = STATE / "health-last"
WEEK = 7 * 86400
DAYS_TO_COUNT = 3  # a fault seen on this many different days is a pattern, not bad luck

LINE = re.compile(r"^(\d{4}-\d\d-\d\d) [\d:]+ (WARNING|ERROR) (\S+:\d+) (\w+): (\w+)")


def recurring(since: float) -> list[tuple[str, int, str]]:
    """(program, days seen, what) for faults seen on DAYS_TO_COUNT days or more since then."""
    days: dict[tuple[str, str], set[str]] = defaultdict(set)
    first: dict[tuple[str, str], str] = {}
    cutoff = time.strftime("%Y-%m-%d", time.localtime(since))
    for log in sorted(LOGS.glob("*.log")):
        try:
            text = log.read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            m = LINE.match(line)
            if not m or m.group(1) < cutoff:
                continue
            key = (log.stem, f"{m.group(3)} {m.group(4)}: {m.group(5)}")
            days[key].add(m.group(1))
            first.setdefault(key, line[20:220])
    out = [(prog, len(d), first[(prog, what)]) for (prog, what), d in days.items() if len(d) >= DAYS_TO_COUNT]
    return sorted(out, key=lambda r: -r[1])


def write(found) -> str:
    lines = [
        f"Kūhaku's health, {time.strftime('%Y-%m-%d')}: faults that came back on {DAYS_TO_COUNT} or more of the last 7 days.",
        "",
    ]
    for prog, n, what in found:
        lines.append(f"{prog} (on {n} days): {what}")
    if not found:
        lines.append("Nothing keeps coming back.")
    text = "\n".join(lines) + "\n"
    REPORT.write_text(text)
    return text


def main():
    now = "now" in sys.argv[1:]
    try:
        last = LAST.stat().st_mtime
    except OSError:
        last = 0
    if not now and time.time() - last < WEEK:
        return
    found = recurring(time.time() - WEEK)
    text = write(found)
    LAST.touch()
    if now:
        print(text, end="")
        return
    if found:
        n = len(found)
        subprocess.run(
            [
                "notify-send", "-a", "Kūhaku", "-u", "low", "Kūhaku's health",
                f"{n} fault{'s' if n > 1 else ''} keep{'' if n > 1 else 's'} coming back. "
                "Ask Claude to fix what health.txt lists.",
            ],
            check=False, timeout=10,
        )  # fmt: skip


if __name__ == "__main__":
    main()
