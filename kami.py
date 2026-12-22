#!/usr/bin/env python3
"""Kami (紙, "paper"): Kūhaku's notes. Write, tick, draw with a finger or a pen, ask.

Every note is a Markdown file in ~/Documents/Notes (kami_store.py); drawings are SVG files beside them
(kami_ink.py). The assistant (kami_ai.py) only proposes. This is the window, and the command line that
Claude on the home screen uses:

    kami                       open Kami
    kami new ["TITLE"]         open it on a new note
    kami open WORDS            open it on that note
    kami list [WORDS]          the notes (that have these words), newest first
    kami read WORDS            one note, as Markdown
    kami add [--folder NAME]   a new note from standard input; its first line is the title
    kami append WORDS          standard input added to the end of that note
    kami todos                 everything still to do, by note
"""

import json
import re
import signal
import socket
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from kami_store import SOCKET, Notes, when


def tell(m):
    """Hands a request to the Kami already open. False when there is none."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2)
            s.connect(str(SOCKET))
            s.sendall(json.dumps(m).encode())
        return True
    except OSError:
        return False


def command(args):
    """The command line. Returns an exit code, or what the window should start with."""
    what, words = args[0], " ".join(args[1:]).strip()
    notes = Notes()
    if what == "list":
        for e in notes.list(query=words):
            print(f"{when(e['changed'])}  {e['title'] or 'New note'}" + (f"  [{e['folder']}]" if e["folder"] else ""))
        return 0
    if what == "todos":
        for n in notes.todos():
            print(n["title"] + "".join(f"\n  - {i['text']}" for i in n["items"]))
        return 0
    if what == "add":
        folder = ""
        if args[1:2] == ["--folder"] and len(args) > 2:
            folder, words = args[2], " ".join(args[3:]).strip()
        text = words or sys.stdin.read()
        if not text.strip():
            print("Nothing to write.", file=sys.stderr)
            return 1
        print("Added:", notes.add(text, folder)["path"])
        return 0
    if what == "new":
        return {"new": words}
    if what in ("read", "open", "append"):
        e = notes.find(words) if words else None
        if not e:
            print(f"No note found for: {words}", file=sys.stderr)
            return 1
        if what == "open":
            return {"open": e["id"]}
        if what == "append":
            print("Added to:", notes.append(e["id"], sys.stdin.read())["path"])
            return 0
        print(notes.read(e["id"])["md"])
        for name in re.findall(r"\]\(kami:([^)\s]+)\)", notes.read(e["id"])["md"]):
            print(f"(kami:{name} is the file {notes.file(name)})")
        return 0
    print(__doc__)
    return 0 if what in ("-h", "--help", "help") else 2


def main():
    start = command(sys.argv[1:]) if len(sys.argv) > 1 else {}
    if isinstance(start, int):
        return start
    if tell(start):
        return 0
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    from kami_window import Kami  # the window only when it is wanted: the command line stays quick

    Kami(start).app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
