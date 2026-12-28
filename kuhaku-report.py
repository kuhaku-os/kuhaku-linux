#!/usr/bin/env python3
"""Tells Kūhaku's makers that something does not work: opens the report form in Mado, partly filled in.

Nothing is submitted from here. The person reads the form, writes what happened and presses the
button there, or closes it. What is filled in is chosen from a short list, never cleaned up
afterwards: the versions, the computer's model, and for each fault of the last week the place in
Kūhaku's own code and the kind of error. What an error said is left out: it can hold names and folders.

    kuhaku-report.py          open the form
    kuhaku-report.py show     print what would be filled in
"""

import platform
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
LOGS = Path.home() / ".local/state/kuhaku/logs"
FORM = "https://github.com/kuhaku-os/kuhaku-linux/issues/new"
MOST = 40  # faults listed; the form travels in a web address, which cannot be long
# 2026-12-28 10:00:00 WARNING kuhaku.py:12 name: KeyError: what it said (never taken)
PLACE = re.compile(r"^(\d{4}-\d\d-\d\d) [\d:]{8} (?:WARNING|ERROR) ([\w-]+\.py):(\d+) (\w+|<\w+>): (.*)")
KIND = re.compile(r"(?:^|: )([A-Za-z]+(?:Error|Exception|Expired|Exit|Interrupt|NotFound))(?=:|$)")


def first_line(path, default=""):
    try:
        return path.read_text(errors="replace").strip().splitlines()[0]
    except (OSError, IndexError):
        return default


def version():
    try:
        package = subprocess.run(
            ["dpkg-query", "-W", "-f=${Version}", "kuhaku"], capture_output=True, text=True, timeout=10
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        package = ""
    return f"{first_line(HERE / 'VERSION', '?')} (package {package.strip() or 'none'})"


def computer():
    dmi = Path("/sys/class/dmi/id")
    model = " ".join(filter(None, (first_line(dmi / "sys_vendor"), first_line(dmi / "product_name"))))
    return f"{model or 'unknown'}, Debian {first_line(Path('/etc/debian_version'), '?')}, Linux {platform.release()}"


def faults(now=None):
    """'kuhaku.py:12 name: KeyError, 3 times', the most frequent first, from the last seven days."""
    ours = {p.name for p in HERE.glob("*.py")}
    since = time.strftime("%Y-%m-%d", time.localtime((now or time.time()) - 7 * 86400))
    seen: Counter[str] = Counter()
    for log in LOGS.glob("*.log"):
        try:
            text = log.read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            m = PLACE.match(line)
            if m and m.group(1) >= since and m.group(2) in ours:
                kind = KIND.search(m.group(5))
                seen[f"{m.group(2)}:{m.group(3)} {m.group(4)}: {kind.group(1) if kind else 'a fault'}"] += 1
    return [f"{what}, {n} time{'s' if n > 1 else ''}" for what, n in seen.most_common(MOST)]


def filled():
    return {
        "template": "bug.yml",
        "version": version(),
        "computer": computer(),
        "log": "\n".join(faults()) or "No faults written down in the last week.",
    }


def main():
    form = filled()
    if sys.argv[1:] == ["show"]:
        print(f"Version: {form['version']}\nComputer: {form['computer']}\n\n{form['log']}")
        return
    mado = Path.home() / ".local/bin/mado"
    opener = str(mado) if mado.exists() else "xdg-open"
    subprocess.Popen([opener, f"{FORM}?{urlencode(form)}"], start_new_session=True)


if __name__ == "__main__":
    main()
