#!/usr/bin/env python3
"""Kūhaku's health: faults that keep coming back are found, told and fixed for good.

Every program writes its faults to ~/.local/state/kuhaku/logs (kuhaku_log), and services that fail
leave their mark in the journal. Once a day this reads the last seven days. A fault that came back
on three days or more, and was not told before, gets one quiet notice with a Fix button: Fix hands
the list to Claude in Tsukuru, in Kūhaku's project, with the standing instruction to fix each fault
at its cause and to add a lesson (LESSONS.md) and a guard (a test) so that kind of fault cannot
return. A fault already told is told again only if it is still there two weeks later.

    kuhaku-health.py          check if a day has passed since the last check (kuhaku-session runs it)
    kuhaku-health.py now      check now and print the report (nothing is told)
"""

import json
import re
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path.home() / ".local/state/kuhaku"
LOGS = STATE / "logs"
REPORT = STATE / "health.txt"
LAST = STATE / "health-last"
TOLD = STATE / "health-told.json"  # fault -> when it was last told
DAY, WEEK = 86400, 7 * 86400
AGAIN = 14 * DAY  # a fault told before is told again if it is still there after this
DAYS_TO_COUNT = 3  # a fault seen on this many different days is a pattern, not bad luck (and in the last two)

LINE = re.compile(r"^(\d{4}-\d\d-\d\d) [\d:]+ (WARNING|ERROR) (\S+:\d+) (\w+): (\w+)")
FAILED_UNIT = re.compile(r"^(\d{4}-\d\d-\d\d)T\S+ \S+ systemd\[\d+\]: (\S+\.service): Failed with result '([\w-]+)'")

FIX = (
    "Kūhaku's health check found faults that keep coming back; they are listed in "
    "~/.local/state/kuhaku/health.txt (read the logs it names for the details). For each one: find the "
    "cause and fix it there (not by hiding the message); then add what was learned to LESSONS.md and, "
    "where it can be checked, a test (tests/test_lessons.py or the module's own tests) so this kind of "
    "fault cannot come back. Run dev/check, commit, push and dev/install."
)


def log_faults(since: float):
    """(source, what) -> (days seen, first line) from Kūhaku's own logs."""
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
    return {k: (d, first[k]) for k, d in days.items()}


def service_faults(since: float):
    """(unit, what) -> (days seen, line) for the session's services that failed (journal)."""
    try:
        out = subprocess.run(
            ["journalctl", "--user", "-q", "-o", "short-iso", "--no-pager", "--since", f"@{int(since)}",
             "-g", "Failed with result"],
            capture_output=True, text=True, timeout=30,
        ).stdout  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return {}
    days: dict[tuple[str, str], set[str]] = defaultdict(set)
    ends = session_ends(since)
    for line in out.splitlines():
        m = FAILED_UNIT.match(line)
        if not m:
            continue
        when = iso_time(line.split(" ", 1)[0])
        if any(0 <= end - when <= 30 for end in ends):
            continue  # stopped because the session was ending (logging out, shutting down): not a fault
        days[(m.group(2), f"failed ({m.group(3)})")].add(m.group(1))
    return {k: (d, f"{k[0]} {k[1]}") for k, d in days.items()}


def iso_time(stamp: str) -> float:
    try:
        return time.mktime(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0.0


def session_ends(since: float) -> list[float]:
    """When the session ended (systemd --user going to exit.target), as times."""
    try:
        out = subprocess.run(
            ["journalctl", "--user", "-q", "-o", "short-iso", "--no-pager", "--since", f"@{int(since)}",
             "-g", "Activating special unit exit.target"],
            capture_output=True, text=True, timeout=30,
        ).stdout  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [iso_time(line.split(" ", 1)[0]) for line in out.splitlines() if line]


def recurring(since: float) -> list[tuple[str, int, str]]:
    """(source, days seen, what) for faults seen on DAYS_TO_COUNT days or more since then."""
    found = {**log_faults(since), **service_faults(since)}
    # Still happening: seen in the last two days too (a fault fixed yesterday is not news).
    recent = time.strftime("%Y-%m-%d", time.localtime(time.time() - 2 * DAY))
    out = [
        (src, len(d), line) for (src, _what), (d, line) in found.items() if len(d) >= DAYS_TO_COUNT and max(d) >= recent
    ]
    return sorted(out, key=lambda r: -r[1])


def key(row) -> str:
    """A fault's identity: where it happened and what kind, not when or with which values."""
    src, _n, line = row
    m = re.search(r"(\S+:\d+ \w+: \w+)", line)
    return f"{src} {m.group(1) if m else line[:80]}"


def write(found) -> str:
    lines = [
        f"Kūhaku's health, {time.strftime('%Y-%m-%d')}: faults that came back on {DAYS_TO_COUNT} or more of the last 7 days.",
        "",
    ]
    lines += [f"{src} (on {n} days): {what}" for src, n, what in found]
    if not found:
        lines.append("Nothing keeps coming back.")
    text = "\n".join(lines) + "\n"
    REPORT.write_text(text)
    return text


def to_tell(found, told, now):
    return [r for r in found if now - told.get(key(r), 0) >= AGAIN]


def offer_fix(n):
    """One quiet notice; Fix hands the faults to Claude in Tsukuru, in Kūhaku's project."""
    try:
        project = (HERE / ".project").read_text().strip()
    except OSError:
        project = ""
    body = f"{n} fault{'s' if n > 1 else ''} keep{'' if n > 1 else 's'} coming back."
    args = ["notify-send", "-a", "Kūhaku", "-u", "low", "Kūhaku's health"]
    if not project:
        subprocess.run([*args, body + " The list is in health.txt."], check=False, timeout=10)
        return
    try:
        answer = subprocess.run(
            [*args, "-A", "fix=Fix", body], capture_output=True, text=True, timeout=7 * DAY
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return
    if answer == "fix":
        subprocess.Popen(["tsukuru", "--task", project, FIX], start_new_session=True)


def main():
    if sys.argv[1:2] == ["offer"]:
        offer_fix(int(sys.argv[2]))
        return
    now_mode = "now" in sys.argv[1:]
    try:
        last = LAST.stat().st_mtime
    except OSError:
        last = 0
    if not now_mode and time.time() - last < DAY:
        return
    found = recurring(time.time() - WEEK)
    text = write(found)
    if now_mode:
        print(text, end="")
        return
    LAST.touch()
    try:
        told = json.loads(TOLD.read_text())
    except (OSError, ValueError):
        told = {}
    now = time.time()
    tell = to_tell(found, told, now)
    if not tell:
        return
    for r in tell:
        told[key(r)] = now
    TOLD.write_text(json.dumps(told, indent=1))
    # The notice waits for an answer (perhaps days): asked from a process of its own, so the
    # daily check never waits on it.
    subprocess.Popen([sys.executable, __file__, "offer", str(len(tell))], start_new_session=True)


if __name__ == "__main__":
    main()
