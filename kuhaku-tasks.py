#!/usr/bin/env python3
"""What is running, and a way to stop it: Kūhaku's answer to a computer that will not respond.

    kuhaku-tasks.py          the window (Ctrl+Shift+Esc): every app with its memory and
                             processor, and a word to stop it. Stop asks the app to close
                             (it may save its work); if it is still there after a moment the
                             word becomes Force, which ends it outright.
    kuhaku-tasks.py guard    the memory guard (kuhaku-session runs it).

Why the guard: a computer whose memory fills does not slow down gently. Linux throws away
the programs' own code to make room, reads it back from disk a moment later, throws it away
again, and the whole screen stops, mouse and keys included; its own last resort comes far too
late. Swap (compressed in memory, then a file on disk: the system package sets both up) gives
room to slow down instead, and the guard keeps it that way, in steps, every second:

  getting full   the biggest process is slowed: lowest priority for processor and disk, so the
                 screen, the mouse and the apps you use stay quick;
  full           it is paused (it moves to swap and stops growing), with a notice; the window
                 lets it go on, or stop;
  nothing left   only then, and only when nothing is left to pause, is a process ended.

The biggest process is chosen (a browser's tab, which asks to be sacrificed first, counts
double); Kūhaku's own pieces, the X server and the window manager never are.

The window is plain GTK, without WebKit, so it opens in a moment even on a busy computer.
"""

import ctypes
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kuhaku_log import report  # faults go to the log instead of vanishing

UID = os.getuid()
PAGE = os.sysconf("SC_PAGE_SIZE")
TICKS = os.sysconf("SC_CLK_TCK")

# Never stopped, never shown as apps: the session itself. Matched against the process name
# (comm) or, for Python, the script's file name.
PROTECTED = {
    "systemd",
    "(sd-pam)",
    "dbus-daemon",
    "dbus-broker",
    "Xorg",
    "X",
    "xfwm4",
    "xfconfd",
    "pipewire",
    "pipewire-pulse",
    "wireplumber",
    "pulseaudio",
    "lightdm",
    "gnome-keyring-d",
    "gnome-keyring-daemon",
    "at-spi-bus-laun",
    "at-spi2-registr",
    "ssh-agent",
    "gpg-agent",
    "kuhaku-session",
    "kuhaku-start",
    "kuhaku-watchdog",
    "xdg-desktop-portal",
    "xdg-document-portal",
    "xdg-permission-store",
    "kuhaku.py",
    "kuhaku-keys.py",
    "kuhaku-notify.py",
    "kuhaku-powerd.py",
    "kuhaku-lock.py",
    "kuhaku-tasks.py",
    "kuhaku-tablet.py",
    "kuhaku-gestures.py",
    "kuhaku-polkit.py",
    "kuhaku-keyring.py",
}
# Shells and runners that only hold the real program: an app is named after what they run.
RUNNERS = {"python3", "python", "bash", "sh", "dash", "node", "env", "setsid", "bwrap", "flatpak-spawn"}
# Kūhaku's own apps, by script.
NAMES = {
    "browser.py": "Mado",
    "tegami.py": "Tegami",
    "miru.py": "Miru",
    "tsukuru.py": "Tsukuru",
    "terminal.py": "Terminal",
    "kansei.py": "Kansei",
    "kiroku.py": "Kiroku",
    "eiga.py": "Eiga",
    "kami.py": "Kami",
    "eiga_media.py": "Eiga, rendering",
    "kumo.py": "Kumo",
    "kuhaku-eye.py": "Kūhaku's eye",
    "transcribe.py": "Dictation",
    "speak.py": "Speech",
    "claude": "Claude",
    "chromium": "Mado",  # Mado's engine (its pages, its GPU and network helpers)
    "WebKitWebProcess": "Web page",
    "WebKitNetworkProcess": "Web network",
}


# --- reading /proc ---------------------------------------------------------------------------


def pressure():
    """How much of the last ten seconds every process waited for memory (0-100)."""
    try:
        with open("/proc/pressure/memory") as f:
            for line in f:
                if line.startswith("full"):
                    return float(line.split()[1].split("=")[1])
    except OSError:
        pass
    return 0.0


def _read(pid, what):
    with open(f"/proc/{pid}/{what}", "rb") as f:
        return f.read()


def label(comm, cmdline):
    """The name a person knows: the script for Python and shells, else the program."""
    words = [w.decode(errors="replace") for w in cmdline.split(b"\0") if w]
    if len(words) == 1 and " " in words[0]:
        words = words[0].split()  # Chromium-style programs rewrite their arguments as one string
    name = comm
    if words:
        first = os.path.basename(words[0])
        name = first if first and not first.startswith("-") else comm
        if name in RUNNERS or comm in RUNNERS:
            for w in words[1:]:
                if not w.startswith("-") and ("/" in w or "." in w):
                    name = os.path.basename(w)
                    break
    return name


def processes():
    """Every process of this user: {pid: dict(ppid, name, rss, cpu ticks, oom)}."""
    out = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        pid = int(d)
        try:
            if os.stat(f"/proc/{d}").st_uid != UID:
                continue
            stat = _read(pid, "stat").decode(errors="replace")
            comm = stat[stat.index("(") + 1 : stat.rindex(")")]
            rest = stat[stat.rindex(")") + 2 :].split()
            rss = int(rest[21]) * PAGE
            if rss == 0:
                continue  # kernel threads and zombies
            cmd = _read(pid, "cmdline")
            out[pid] = {
                "state": rest[0],
                "ppid": int(rest[1]),
                "comm": comm,
                "name": label(comm, cmd),
                "rss": rss,
                "cpu": int(rest[11]) + int(rest[12]),
                "adj": int(_read(pid, "oom_score_adj") or b"0"),
            }
        except (OSError, ValueError, IndexError):
            continue  # gone while we looked
    return out


def protected(p):
    return p["name"] in PROTECTED or p["comm"] in PROTECTED


def apps(procs):
    """Processes grouped into apps: each goes up to the last parent that is still not the
    session (init, systemd, Kūhaku's own pieces). {root pid: [pids]}"""
    groups: dict[int, list[int]] = {}
    for pid, p in procs.items():
        if protected(p):
            continue
        root, seen = pid, set()
        while True:
            parent = procs.get(procs[root]["ppid"])
            if parent is None or protected(parent) or root in seen:
                break
            seen.add(root)
            root = procs[root]["ppid"]
        groups.setdefault(root, []).append(pid)
    for root in groups:  # the home screen's own page, a child of kuhaku.py
        parent = procs.get(procs[root]["ppid"])
        if procs[root]["comm"].startswith("WebKitWebProc") and parent and parent["name"] == "kuhaku.py":
            procs[root]["name"] = "WebKitWebProcess+kuhaku.py"
    return groups


def pretty(name):
    if name == "WebKitWebProcess+kuhaku.py":
        return "Home screen page"
    if name in NAMES:
        return NAMES[name]
    stem = name[:-3] if name.endswith(".py") else name
    return stem[:1].upper() + stem[1:] if stem.islower() and "." not in stem else stem


def window_pids():
    """Processes that own a window on screen."""
    try:
        out = subprocess.run(["wmctrl", "-lp"], capture_output=True, text=True, timeout=2).stdout
        return {int(line.split()[2]) for line in out.splitlines() if len(line.split()) > 2}
    except Exception:
        report()
        return set()


def size(b):
    if b >= 1 << 30:
        return f"{b / (1 << 30):.1f} GB"
    return f"{b / (1 << 20):.0f} MB"


def alive(pid):
    try:
        os.kill(pid, 0)
        state = _read(pid, "stat").decode(errors="replace")
        return state[state.rindex(")") + 2] != "Z"
    except (OSError, ValueError):
        return False


def signal_all(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def notify(title, body, urgency="normal"):
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Memory", "-u", urgency, title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        report()


# --- the guard -------------------------------------------------------------------------------

# "Room" is what is left before the computer stops: free memory plus free swap, as a share of
# the memory. Swap lets a full memory slow down instead of freezing; these steps keep it there.
SLOW_ROOM = 0.15  # below this, the biggest process is slowed: lowest priority for processor and disk
PAUSE_ROOM = 0.06  # below this (or when everything already waits for memory), it is paused
PAUSE_PRESSED = (0.10, 25.0)  # less than 10% free memory while processes wait a quarter of the time
END_ROOM = 0.02  # only below this, with nothing left to pause, is a process ended
WARN_FREE = 0.10  # the window says "memory nearly full" below this
CALM_ROOM = 0.25  # the notices may come again once it was back above this


def memory():
    """{total, avail, swap, swap_free} in bytes."""
    vals = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            vals[k] = int(v.split()[0]) * 1024
    return {
        "total": vals["MemTotal"],
        "avail": vals.get("MemAvailable", vals["MemFree"]),
        "swap": vals.get("SwapTotal", 0),
        "swap_free": vals.get("SwapFree", 0),
    }


def room(m):
    return (m["avail"] + m["swap_free"]) / m["total"]


def step(m, psi):
    """What the memory asks for now: None, "slow", "pause" or "end"."""
    r = room(m)
    if r < END_ROOM:
        return "end"
    if r < PAUSE_ROOM or (m["avail"] < m["total"] * PAUSE_PRESSED[0] and psi >= PAUSE_PRESSED[1]):
        return "pause"
    if r < SLOW_ROOM:
        return "slow"
    return None


def weight(p):
    """The biggest process goes first; one that asked to be sacrificed (a browser's tab sets
    oom_score_adj) counts up to twice its size, one that asked to be spared less."""
    return p["rss"] * (1 + max(-999, min(1000, p["adj"])) / 1000)


def victim(procs, skip=()):
    """The biggest process we may touch, leaving out those in skip."""
    may = [pid for pid, p in procs.items() if pid != os.getpid() and not protected(p) and pid not in skip]
    return max(may, key=lambda pid: weight(procs[pid]), default=None)


def app_name_of(pid, procs):
    for root, pids in apps(procs).items():
        if pid in pids:
            return pretty(procs[root]["name"])
    return pretty(procs[pid]["name"])


def described(pid, procs):
    name, who = pretty(procs[pid]["name"]), app_name_of(pid, procs)
    return who if who == name else f"{name} ({who})"


def slow_down(pid):
    """Lowest priority for the processor and the disk: it goes on, but gives way to the rest."""
    try:
        os.setpriority(os.PRIO_PROCESS, pid, 19)
        subprocess.run(["ionice", "-c", "3", "-p", str(pid)], capture_output=True, timeout=2)
    except OSError:
        return  # gone meanwhile
    except Exception:
        report()


def log(text):
    subprocess.run(["logger", "-t", "kuhaku", text], capture_output=True)


def lock_in_memory():
    """Keep the guard's own pages in memory, so it still runs when everything else waits."""
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.mlockall(1)  # MCL_CURRENT; fails quietly above the user's lock limit
    except Exception:
        report()


def guard():
    lock_in_memory()
    slowed: set[int] = set()
    told: set[str] = set()
    while True:
        time.sleep(1)
        try:
            m = memory()
            if room(m) > CALM_ROOM:
                told.clear()
            todo = step(m, pressure())
            if todo is None:
                continue
            procs = processes()
            paused = {pid for pid, p in procs.items() if p["state"] == "T"}
            if todo == "slow" or todo == "pause":
                pid = victim(procs, slowed)
                if pid is not None:
                    slow_down(pid)
                    slowed.add(pid)
                    log(f"memory low: slowed {procs[pid]['name']} ({pid}, {size(procs[pid]['rss'])})")
                    if "slow" not in told:
                        told.add("slow")
                        notify(
                            "Memory is getting full",
                            f"Kūhaku slowed {described(pid, procs)} down so the rest stays quick. "
                            "Ctrl+Shift+Esc shows what is running.",
                        )
            if todo == "pause" or (todo == "end" and not paused):
                pid = victim(procs, paused)
                if pid is not None:
                    signal_all([pid], signal.SIGSTOP)
                    log(f"memory full: paused {procs[pid]['name']} ({pid}, {size(procs[pid]['rss'])})")
                    notify(
                        "Memory is full",
                        f"Kūhaku paused {described(pid, procs)} so the computer would not freeze. "
                        "Ctrl+Shift+Esc to let it go on or stop it.",
                        "critical",
                    )
                    time.sleep(3)  # a paused process moves to swap; give it a moment
                    continue
            if todo == "end":
                pid = victim(procs)
                if pid is not None:
                    signal_all([pid], signal.SIGKILL)
                    signal_all([pid], signal.SIGCONT)
                    log(f"memory full: ended {procs[pid]['name']} ({pid}, {size(procs[pid]['rss'])})")
                    notify(
                        "Memory was full",
                        f"Kūhaku had to close {described(pid, procs)} so the computer would not freeze.",
                        "critical",
                    )
                    time.sleep(2)
        except Exception:
            report()
            time.sleep(5)


# --- the window ------------------------------------------------------------------------------

COLOURS = {
    "night": {
        "paper": "#121212",
        "ink": "#ececec",
        "rest": "#9a9a9a",
        "quiet": "#666666",
        "seal": "#f0705a",
        "line": "rgba(236,236,236,.08)",
    },
    "day": {
        "paper": "#f7f4f1",
        "ink": "#111111",
        "rest": "#666666",
        "quiet": "#9a9a9a",
        "seal": "#e0301e",
        "line": "rgba(17,17,17,.08)",
    },
}

CSS = """
window, .paper {{ background: {paper}; color: {ink}; }}
* {{ font-family: "Inter Variable", Inter, sans-serif; font-weight: 300; }}
.title {{ font-size: 22px; color: {ink}; }}
.summary {{ font-size: 13px; color: {rest}; }}
.heading {{ font-size: 11px; color: {quiet}; letter-spacing: 1px; }}
list, row {{ background: none; }}
row {{ padding: 9px 0; border-bottom: 1px solid {line}; }}
row:selected, row:hover {{ background: {line}; }}
row:focus {{ outline: none; }}
.name {{ font-size: 15px; color: {ink}; }}
.parts {{ font-size: 12px; color: {quiet}; }}
.num {{ font-size: 13px; color: {rest}; font-feature-settings: "tnum"; }}
.heavy {{ color: {seal}; }}
button {{ background: none; border: none; box-shadow: none; padding: 2px 4px; min-height: 0; border-radius: 0; }}
button label {{ font-size: 13px; color: {rest}; padding-bottom: 2px; }}
button:hover label, button:focus label {{ color: {ink}; border-bottom: 1px solid {seal}; }}
button.force label {{ color: {seal}; }}
.hint {{ font-size: 12px; color: {quiet}; }}
scrollbar {{ background: none; border: none; }}
scrollbar slider {{ background: {line}; min-width: 4px; border-radius: 2px; }}
"""


def window():
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    try:
        import kuhaku_sun

        theme = kuhaku_sun.theme()
    except Exception:
        report()
        theme = "night"
    css = Gtk.CssProvider()
    css.load_from_data(CSS.format(**COLOURS.get(theme, COLOURS["night"])).encode())
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    win = Gtk.Window(title="Running")
    win.set_wmclass("kuhaku-tasks", "Kuhaku-tasks")
    win.set_decorated(False)
    win.set_keep_above(True)
    win.set_position(Gtk.WindowPosition.CENTER_ALWAYS)
    win.set_default_size(620, 640)
    win.set_type_hint(Gdk.WindowTypeHint.DIALOG)

    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    outer.set_margin_top(34)
    outer.set_margin_bottom(22)
    outer.set_margin_start(40)
    outer.set_margin_end(40)
    win.add(outer)

    title = Gtk.Label(label="Running", xalign=0)
    title.get_style_context().add_class("title")
    summary = Gtk.Label(xalign=0)
    summary.get_style_context().add_class("summary")
    outer.pack_start(title, False, False, 0)
    outer.pack_start(summary, False, False, 0)

    head = Gtk.Box(spacing=12)
    head.set_margin_top(20)
    for text, expand, width in (
        ("APP", True, -1),
        ("MEMORY", False, 80),
        ("PROCESSOR", False, 80),
        ("", False, 56),
        ("", False, 64),
    ):
        lab = Gtk.Label(label=text, xalign=0 if expand else 1)
        lab.get_style_context().add_class("heading")
        lab.set_size_request(width, -1)
        head.pack_start(lab, expand, expand, 0)
    outer.pack_start(head, False, False, 0)

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    listbox = Gtk.ListBox()
    listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
    scroll.add(listbox)
    outer.pack_start(scroll, True, True, 0)

    hint = Gtk.Label(
        label="Stop asks an app to close; Force ends it at once. Go on lets a paused app continue. "
        "Esc closes this. Ctrl+Alt+Backspace restarts the home screen.",
        xalign=0,
    )
    hint.set_line_wrap(True)
    hint.get_style_context().add_class("hint")
    hint.set_margin_top(14)
    outer.pack_start(hint, False, False, 0)

    state: dict[str, Any] = {"cpu": {}, "at": time.monotonic(), "stopping": {}, "rows": {}}

    def stop(button, root):
        pids = state["rows"].get(root, {}).get("pids", [root])
        if state["stopping"].get(root):  # second press: Force
            signal_all(pids, signal.SIGKILL)
            signal_all(pids, signal.SIGCONT)
            subprocess.run(["logger", "-t", "kuhaku", f"tasks: forced {pids}"])
        else:
            signal_all(pids, signal.SIGTERM)
            signal_all(pids, signal.SIGCONT)  # a paused app hears it only once it runs again
            state["stopping"][root] = time.monotonic()
            button.get_child().set_text("Closing…")
        GLib.timeout_add(400, refresh)

    def resume(_button, root):
        signal_all(state["rows"].get(root, {}).get("pids", [root]), signal.SIGCONT)
        GLib.timeout_add(300, refresh)

    def refresh():
        try:
            procs = processes()
            now = time.monotonic()
            span = max(now - state["at"], 0.1)
            cpu = {
                pid: max(0.0, (p["cpu"] - state["cpu"].get(pid, p["cpu"])) / TICKS / span * 100)
                for pid, p in procs.items()
            }
            first = not state["cpu"]
            state["cpu"] = {pid: p["cpu"] for pid, p in procs.items()}
            state["at"] = now
            mem_now = memory()
            total, avail = mem_now["total"], mem_now["avail"]
            load = sum(cpu.values()) / (os.cpu_count() or 1)
            swapped = mem_now["swap"] - mem_now["swap_free"]
            summary.set_text(
                f"Memory {size(total - avail)} of {size(total)} in use"
                + (f"  ·  {size(swapped)} moved to swap" if swapped > 64 << 20 else "")
                + f"  ·  processor {load:.0f}%"
                + ("  ·  memory nearly full" if avail < total * WARN_FREE else "")
            )
            with_windows = window_pids()
            groups = apps(procs)
            items = []
            for root, pids in groups.items():
                mem = sum(procs[p]["rss"] for p in pids)
                has_window = any(p in with_windows for p in pids)
                if mem < 40 << 20 and not has_window:
                    continue  # small helpers in the background
                items.append((mem, root, pids, sum(cpu.get(p, 0) for p in pids), has_window))
            items.sort(reverse=True)
            sel = listbox.get_selected_row()
            selected = getattr(sel, "root", None)
            for child in listbox.get_children():
                listbox.remove(child)
            state["rows"] = {}
            for mem, root, pids, pcpu, has_window in items:
                p = procs[root]
                row = Gtk.ListBoxRow()
                row.root = root
                box = Gtk.Box(spacing=12)
                names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                name = Gtk.Label(label=pretty(p["name"]), xalign=0)
                name.set_ellipsize(3)
                name.get_style_context().add_class("name")
                names.pack_start(name, False, False, 0)
                is_paused = any(procs[x]["state"] == "T" for x in pids)
                bits = (["paused"] if is_paused else []) + (["in the background"] if not has_window else [])
                bits += [f"{len(pids)} parts"] if len(pids) > 1 else []
                parts = ", ".join(bits)
                if parts:
                    sub = Gtk.Label(label=parts, xalign=0)
                    sub.get_style_context().add_class("parts")
                    if is_paused:
                        sub.get_style_context().add_class("heavy")
                    names.pack_start(sub, False, False, 0)
                box.pack_start(names, True, True, 0)
                m = Gtk.Label(label=size(mem), xalign=1)
                m.set_size_request(80, -1)
                m.get_style_context().add_class("num")
                if mem > total * 0.25:
                    m.get_style_context().add_class("heavy")
                c = Gtk.Label(label="" if first else f"{pcpu:.0f}%", xalign=1)
                c.set_size_request(80, -1)
                c.get_style_context().add_class("num")
                if pcpu > 90 * 2:
                    c.get_style_context().add_class("heavy")
                since = state["stopping"].get(root)
                if since and not any(alive(x) for x in pids):
                    state["stopping"].pop(root, None)
                    since = None
                word = "Stop" if not since else ("Force" if now - since > 2.5 else "Closing…")
                btn = Gtk.Button(label=word)
                if word == "Force":
                    btn.get_style_context().add_class("force")
                btn.set_size_request(64, -1)
                btn.connect("clicked", stop, root)
                btn.set_valign(Gtk.Align.CENTER)
                go = Gtk.Button(label="Go on" if is_paused else "")
                go.set_size_request(56, -1)
                go.set_valign(Gtk.Align.CENTER)
                go.set_sensitive(is_paused)
                go.connect("clicked", resume, root)
                for w in (m, c, go, btn):
                    box.pack_start(w, False, False, 0)
                row.add(box)
                listbox.add(row)
                state["rows"][root] = {"pids": pids, "button": btn}
                if root == selected:
                    listbox.select_row(row)
            listbox.show_all()
        except Exception:
            report()
        return True

    def key(_w, ev):
        name = Gdk.keyval_name(ev.keyval)
        if name == "Escape":
            Gtk.main_quit()
            return True
        if name == "Delete":
            row = listbox.get_selected_row()
            if row is not None and row.root in state["rows"]:
                stop(state["rows"][row.root]["button"], row.root)
            return True
        return False

    win.connect("key-press-event", key)
    win.connect("destroy", Gtk.main_quit)
    refresh()
    GLib.timeout_add(500, lambda: refresh() and False)  # the first processor reading
    GLib.timeout_add(2000, refresh)
    win.show_all()
    win.present()
    Gtk.main()


def main():
    if sys.argv[1:] == ["guard"]:
        guard()
        return
    # One window: a second press brings the open one forward.
    try:
        out = subprocess.run(["wmctrl", "-x", "-a", "kuhaku-tasks.Kuhaku-tasks"], timeout=2)
        if out.returncode == 0:
            return
    except Exception:
        report()
    window()


if __name__ == "__main__":
    main()
