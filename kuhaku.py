#!/usr/bin/env python3
"""Kūhaku (空白, "blank space"): a full screen home for Claude.

A WebKit window that replaces the desktop. Questions go to Claude Code
(`claude -p`) in the background; only the pulsing dot and the final answer
are shown. Everything Claude did is logged and can be opened in a real
terminal with Ctrl+` (or Ctrl+Alt+Return).
"""

import json
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_usage
import claude_accounts as accounts
import claude_models
import jobs
import kuhaku_dots  # the breathing dots, drawn over the page
import kuhaku_gtk
import kuhaku_needs  # what on the computer needs you, for the bar
import kuhaku_paste  # pasting from an empty clipboard crashed WebKitGTK 3
import kuhaku_pick
import kuhaku_system
import kuhaku_warm
from kuhaku_claude import ClaudeJobs
from kuhaku_config import (
    CONFIG_DIR,
    CONFIG_FILE,
    DEFAULT_CONFIG,
    FIFO,
    HERE,
    HOME,
    MENU,
    STATE_DIR,
    STATE_FILE,
)
from kuhaku_draw import Drawing
from kuhaku_log import report  # faults go to the log instead of vanishing
from kuhaku_panels import Panels
from kuhaku_settings import AI_TOOLS, Settings, bar_ai, welcome_due
from kuhaku_sun import is_night  # night follows the sun
from kuhaku_system import (
    OPENERS,
    bluetooth_icon_state,
    can_launch,
    follow_power,
    load_json,
    on_mains,
    open_windows,
    plan_limits,
    read_battery,
    read_vpn,
    read_wifi,
    spawn,
    wifi_signal,
)
from kuhaku_voice import Voice
from kuhaku_xwatch import RootWatch

TABLET_MODE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "kuhaku-tablet-mode"  # written by kuhaku-tablet
BEAT = Path.home() / ".local/state/kuhaku/alive"  # touched every 2 s; see kuhaku-watchdog


def has_gst(element):
    """Whether this computer has a GStreamer element (some come only with formats the person adds)."""
    try:
        return subprocess.run(["gst-inspect-1.0", "--exists", element], timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):  # no gst-inspect at all: nothing to record with
        return False


def has_microphone():
    """Whether there is a microphone to record with (the default source, not a speaker's monitor)."""
    try:
        r = subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True, timeout=5)
        name = r.stdout.strip()
        return r.returncode == 0 and bool(name) and not name.endswith(".monitor")
    except (OSError, subprocess.SubprocessError):
        return False


def boot_time() -> int:
    """When the computer started (seconds since 1970), 0 if unknown."""
    try:
        found = re.search(r"btime (\d+)", Path("/proc/stat").read_text())
        return int(found.group(1)) if found else 0
    except Exception:
        report()
        return 0


class Kuhaku(Panels, Voice, Settings, ClaudeJobs, Drawing):
    def __init__(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if not CONFIG_FILE.exists():
            CONFIG_FILE.write_text(json.dumps(DEFAULT_CONFIG, indent=2) + "\n")
        self.config = load_json(CONFIG_FILE, DEFAULT_CONFIG)
        self.state = load_json(STATE_FILE, {"session_id": None, "theme": None})
        # Every conversation is a tab; jobs wait in one line (jobs.py). state["session_id"] is the open tab's.
        self.tabs = jobs.Tabs(STATE_DIR / "tabs.json", self.state.get("session_id"))
        # The first start after the computer starts is empty: a blank tab, nothing left on screen.
        boot = boot_time()
        if boot and self.state.get("boot") != boot:
            if "boot" in self.state:  # (the first Kūhaku with this only notes the time)
                self.tabs.empty_start()
            self.state["boot"] = boot
            self.state["session_id"] = self.tabs.get(self.tabs.current)["session_id"]
            self.save_state()
        self.state["session_id"] = self.tabs.get(self.tabs.current)["session_id"]
        self.procs, self.live = {}, {}
        self.front_app = None  # the last app in front (kuhaku_context)
        self.spares = kuhaku_warm.Spares()  # Claude kept ready, so answers start at once
        self.recorder = None
        self.convo = 0  # a conversation's number while one is on (0: off); a new one outdates the old
        self.speaker = None  # the Piper worker, loaded once
        self.speaker_lock = threading.Lock()
        self.voice_proc = None  # what is listening or playing right now
        self.whisper = None
        self.whisper_lock = threading.Lock()
        self.claude = shutil.which("claude") or str(HOME / ".local/bin/claude")

        self.window = Gtk.Window(title="Kūhaku")
        self.window.set_type_hint(Gdk.WindowTypeHint.DESKTOP)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_decorated(False)
        self.fit_to_screen()
        Gdk.Screen.get_default().connect("monitors-changed", lambda *_: self.fit_to_screen())

        manager = WebKit2.UserContentManager()
        manager.register_script_message_handler("kuhaku")
        manager.connect("script-message-received::kuhaku", self.on_message)
        self.view = kuhaku_paste.guard(WebKit2.WebView.new_with_user_content_manager(manager))
        settings = self.view.get_settings()
        settings.set_enable_developer_extras(bool(os.environ.get("KUHAKU_DEBUG")))
        settings.set_enable_page_cache(False)
        self.view.connect("context-menu", lambda *a: True)
        # No pinch zoom: it slides the top bar off the screen, and a reload keeps the zoom.
        self.view.connect("event", lambda _v, ev: ev.type == Gdk.EventType.TOUCHPAD_PINCH)
        self.view.connect("decide-policy", self.on_policy)
        self.view.set_background_color(Gdk.RGBA(0.969, 0.957, 0.945, 1))
        self.view.load_uri((HERE / "index.html").as_uri())
        self.view.connect("load-changed", self.on_load)

        # The breathing dots are drawn by GTK over the page (far cheaper than the page redrawing).
        self.dots = kuhaku_dots.Dots(self.view)
        self.window.add(self.dots.overlay)
        self.window.connect("destroy", self.quit)
        self.window.connect("key-press-event", self.on_key)
        self.window.connect("focus-in-event", lambda *a: (self.js("focusInput()"), self.pen_here(True))[0])
        self.window.connect("focus-out-event", lambda *a: self.pen_here(False))
        self.window.show_all()
        self.window.present()

        GLib.timeout_add_seconds(30, self.push_status)
        self.heartbeat()
        GLib.timeout_add_seconds(2, self.heartbeat)  # kuhaku-watchdog restarts us if this stops
        # Tablet mode: heard when kuhaku-tablet writes it; a slow look besides, in case a write is missed.
        GLib.timeout_add(1000, lambda: self.push_tablet() and False)
        try:
            self.tablet_monitor = Gio.File.new_for_path(str(TABLET_MODE)).monitor_file(Gio.FileMonitorFlags.NONE, None)
            self.tablet_monitor.connect("changed", lambda *_: self.push_tablet())
        except GLib.Error:
            report()
        GLib.timeout_add_seconds(10, self.push_tablet)
        GLib.timeout_add_seconds(15, self.schedule)
        GLib.timeout_add_seconds(20, lambda: (self.check_sign_ins(), False)[1])
        GLib.timeout_add_seconds(3600, self.check_sign_ins)  # a sign-in's last day is never a surprise
        GLib.timeout_add_seconds(600, lambda: (self.update_claude(), False)[1])
        threading.Thread(target=claude_models.refresh, args=(self.claude, accounts.env()), daemon=True).start()
        GLib.timeout_add_seconds(3600, self.update_claude)  # new Claude models come with new Claude Code
        GLib.timeout_add(1500, lambda: (self.schedule(), False)[1])
        GLib.timeout_add_seconds(45, self.warm_up)  # after the start's own rush
        GLib.timeout_add_seconds(300, self.spares.tidy)
        self.last_windows = None
        # Open windows: redrawn the moment the window manager's list or the active window changes;
        # a look every 4 seconds besides keeps the names (titles) current.
        self.window_watch = RootWatch(("_NET_CLIENT_LIST", "_NET_ACTIVE_WINDOW"), self.push_windows)
        GLib.timeout_add(1500, lambda: self.push_windows() and False)
        GLib.timeout_add_seconds(4 if self.window_watch.ok else 1, self.push_windows)
        GLib.timeout_add_seconds(60, self.push_theme)
        self.recording = None
        self.rec_mic = None  # while recording: True (microphone heard), False (muted), None (no microphone)
        self.plugged = None
        GLib.timeout_add_seconds(3, self.watch_power)
        threading.Thread(target=self.listen_fifo, daemon=True).start()
        try:
            from osd import Osd

            self.osd = Osd(self.current_theme)
        except Exception as e:
            print("Kūhaku: no on-screen volume feedback:", e)
        try:
            from corner import Corner

            self.corner = Corner(
                self.current_theme,
                lambda: self.window.get_window().get_xid() if self.window.get_window() else 0,
                read_battery,
                read_wifi,
                self.open_panel,
                vpn_fn=read_vpn,
                rec_fn=lambda: self.recording and {"mic": self.rec_mic},
                stop_fn=self.stop_recording,
                mic_fn=self.toggle_rec_mic,
            )
        except Exception as e:
            print("Kūhaku: no bar over apps:", e)

    def update_claude(self):
        """Claude Code updates itself only when run by hand; Kūhaku runs it for you, so once a day it
        asks for the latest itself (new models such as a newer Opus arrive this way)."""
        if time.time() - self.state.get("claude_updated", 0) < 86400:
            return True
        self.state["claude_updated"] = time.time()
        self.save_state()

        def work():
            try:
                r = subprocess.run(
                    [self.claude, "update"], capture_output=True, text=True, timeout=600, env=accounts.env()
                )
                if "Successfully updated" in r.stdout:
                    self.spares.stop()  # copies kept ready are the old version: let them go
            except Exception:
                report()
            claude_models.refresh(self.claude, accounts.env())  # menus show what it offers now

        threading.Thread(target=work, daemon=True).start()
        return True

    def heartbeat(self):
        try:
            BEAT.parent.mkdir(parents=True, exist_ok=True)
            BEAT.touch()
        except Exception:
            report()
        return True

    # --- window -----------------------------------------------------------
    def fit_to_screen(self):
        display = Gdk.Display.get_default()
        mon = display.get_primary_monitor() or display.get_monitor(0)
        geo = mon.get_geometry()
        self.window.move(geo.x, geo.y)
        self.window.set_default_size(geo.width, geo.height)
        self.window.resize(geo.width, geo.height)

    def on_key(self, _w, ev):
        ctrl = ev.state & Gdk.ModifierType.CONTROL_MASK
        alt = ev.state & Gdk.ModifierType.MOD1_MASK
        name = Gdk.keyval_name(ev.keyval)
        if ctrl and (name == "grave" or (alt and name == "Return")):
            self.open_terminal()
            return True
        if ctrl and alt and name == "r":
            self.view.reload()
            return True
        return False

    def on_policy(self, _view, decision, kind):
        # Links in answers open in the browser, never inside Kūhaku.
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            uri = decision.get_navigation_action().get_request().get_uri()
            if uri.startswith("kuhaku://open?"):
                # What Claude put on screen, one click away under its answer: in the same app, or as the system opens it.
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(uri).query)
                url, app = (q.get("u") or [""])[0], (q.get("app") or [""])[0]
                if url.startswith(("~/", "/")):  # a picture or file named in a question
                    url = "file://" + urllib.parse.quote(str(Path(url).expanduser()))
                url = url if url.startswith(("https://", "http://", "file://")) else ""
                if app and (app in OPENERS or can_launch(app)) and app != "xdg-open":
                    spawn(
                        [str(HOME / ".local/bin" / app) if (HOME / ".local/bin" / app).exists() else app]
                        + ([url] if url else [])
                    )
                elif url.startswith("file://"):
                    spawn(["xdg-open", url])
                elif url:
                    spawn([str(HOME / ".local/bin/mado"), url])
                decision.ignore()
                return True
            if uri.startswith("kuhaku://details"):
                self.open_terminal()  # what happened, in real Claude Code
                decision.ignore()
                return True
            if not uri.startswith("file://"):
                spawn([str(HOME / ".local/bin/mado"), uri])
                decision.ignore()
                return True
        return False

    def on_load(self, _view, event):
        if event == WebKit2.LoadEvent.FINISHED:
            self.last_windows = None
            self.tablet_on = None  # a reloaded page is told again
            self.push_theme()
            self.push_status()
            self.js("nativeDots = true")
            # Answers survive restarts: the list comes back, and the last one
            # stays on screen unless it was closed.
            answers = self.load_answers()[-300:]
            booted = boot_time()
            fresh = bool(answers) and (answers[-1].get("time") or 0) > booted
            self.send("setAnswers", {"answers": answers, "show": fresh and not self.state.get("dismissed")})
            cur = self.tabs.get(self.tabs.current)
            if "draft" not in cur:  # drafts used to be one for the whole screen
                cur.update(draft=self.state.get("draft", ""), next=self.state.get("next_draft", ""))
            self.push_tabs()
            self.restore_tab()
            self.window.present()
            self.view.grab_focus()
            self.js("focusInput()")
            if welcome_due(self.state):
                self.js("openPage('welcome')")  # the first start, for those who skipped the installer
            self.home_ai_from_installer()

    def home_ai_from_installer(self):
        """The AI chosen in the installer for the home screen (other than Claude): once, at the first start,
        it becomes the home screen's choice (used from the moment it is signed in) and, once online,
        its command line is fetched and its sign-in opens."""
        try:
            kind = Path("/etc/kuhaku/home-ai").read_text().strip()
        except OSError:
            return
        if kind not in AI_TOOLS or self.state.get("home_ai_set"):
            return
        self.state["home_ai_set"] = True
        self.save_state()
        accounts.set_for("home", accounts.ensure(accounts.active()["set"], kind))

        def online():
            for _ in range(720):  # up to an hour, waiting for Wi‑Fi
                if "full" in kuhaku_system.run(["nmcli", "-t", "networking", "connectivity"])[1]:
                    GLib.idle_add(lambda: self.get_ai(kind) and False)
                    return
                time.sleep(5)

        threading.Thread(target=online, daemon=True).start()

    def js(self, code):
        self.view.evaluate_javascript(code, -1, None, None, None, None, None)

    def send(self, fn, payload):
        self.js(f"{fn}({json.dumps(payload)})")

    # --- status / theme ---------------------------------------------------
    def push_status(self):
        self.send("setAccount", self.account_status())
        self.send("setMicMode", self.config.get("mic_button") or "talk")
        self.send("setBarApps", bar_ai(self.config))
        self.send("setNeeds", kuhaku_needs.needs())
        self.send(
            "setStatus",
            {
                "battery": read_battery(),
                "wifi": read_wifi(),
                "bt": bluetooth_icon_state(),
                "signal": wifi_signal(),
                "vpn": read_vpn(),
            },
        )
        return True

    def push_tablet(self):
        """Folded into a tablet: the home screen is told (kuhaku-tablet.py writes the mode)."""
        try:
            on = TABLET_MODE.read_text().strip() == "1"
        except OSError:
            on = False
        if on != getattr(self, "tablet_on", None):
            self.tablet_on = on
            self.send("setTablet", {"on": on})
        return True

    def push_windows(self):
        watch = getattr(self, "window_watch", None)
        wins = open_windows(watch.windows if watch and watch.ok else None)
        if wins != self.last_windows:
            self.last_windows = wins
            self.send("setWindows", wins)
        # The app in front, remembered for questions about "this" (kuhaku_context).
        try:
            active = watch.active_window() if watch and watch.ok else 0
            front = next((w for w in wins if int(w["xid"], 16) == active), None) if active else None
            if front:
                self.front_app = {**front, "at": time.time()}
            elif self.front_app and self.front_app.get("in_front"):
                self.front_app["at"] = time.time()  # it was in front until just now (Kūhaku came over it)
            if self.front_app:
                self.front_app["in_front"] = bool(front)
        except Exception:
            report()
        return True

    def current_theme(self):
        choice = self.state.get("theme") or self.config["theme"]
        if choice in ("day", "night"):
            return choice
        return "night" if is_night(self.config) else "day"

    def push_theme(self):
        theme = self.current_theme()
        bg = (0.071, 0.071, 0.071) if theme == "night" else (0.969, 0.957, 0.945)
        self.view.set_background_color(Gdk.RGBA(*bg, 1))
        try:
            kuhaku_gtk.apply(theme)  # apps' Save, Open and message boxes follow day and night too
        except Exception:
            report()
        self.send(
            "setTheme",
            {
                "theme": theme,
                "choice": self.state.get("theme") or "auto",
                "from": self.config["night_from"],
                "until": self.config["night_until"],
            },
        )
        return True

    def save_state(self):
        STATE_FILE.write_text(json.dumps(self.state, indent=2))

    # --- messages from the page ------------------------------------------
    def on_message(self, _manager, result):
        try:
            msg = json.loads(result.get_js_value().to_string())
        except Exception:
            report()
            return
        handler = MESSAGES.get(msg.get("type"))
        if handler:
            handler(self, msg)

    def save_draft(self, msg):
        """What is typed (and the prepared next message) belongs to its tab and survives restarts."""
        tab = self.tabs.get(msg.get("tab")) or self.tabs.get(self.tabs.current)
        tab["draft"] = msg.get("text", "")[:20000]
        tab["next"] = msg.get("next", "")[:20000]
        self.tabs.save()

    def dismiss(self, _msg=None):
        self.state["dismissed"] = True
        self.save_state()

    def stop_recording(self, _msg=None):
        if self.recording:
            self.capture("record")

    def toggle_rec_mic(self, _msg=None):
        """Mutes or unmutes the microphone in this recording only (its own stream), not the computer's."""
        if not self.recording or self.rec_mic is None:
            return
        want = not self.rec_mic
        pid = self.recording[0].pid

        def run():
            try:
                out = subprocess.run(
                    ["pactl", "-f", "json", "list", "source-outputs"], capture_output=True, text=True, timeout=5
                ).stdout
                ids = [
                    o["index"]
                    for o in json.loads(out or "[]")
                    if str(o.get("properties", {}).get("application.process.id")) == str(pid)
                ]
                for i in ids:
                    subprocess.run(["pactl", "set-source-output-mute", str(i), "0" if want else "1"], timeout=5)
            except Exception:
                report()
                return
            if ids:
                GLib.idle_add(self.rec_mic_set, want)

        threading.Thread(target=run, daemon=True).start()

    def rec_mic_set(self, on):
        if not self.recording:
            return False
        self.rec_mic = on
        self.note("Microphone on" if on else "Microphone off", "In this recording")
        self.rec_changed()
        return False

    def rec_changed(self):
        """The home screen and the bar over apps show the same: recording, the microphone, and how to stop."""
        self.send("setRecording", {"on": bool(self.recording), "mic": self.rec_mic})
        if getattr(self, "corner", None):
            self.corner.recording_changed()
        return False

    def overview(self, _msg=None):
        from rundot import overview

        if not overview():
            self.js("openRuns()")

    def watch_power(self):
        """Unplugged: power saver; plugged in: the mode from before (kuhaku_system.follow_power)."""
        plugged = on_mains()
        if plugged != self.plugged:
            self.plugged = plugged
            threading.Thread(target=follow_power, args=(plugged,), daemon=True).start()
        return True

    # --- commands from keyboard shortcuts (kuhaku-capture writes to the FIFO) -
    def listen_fifo(self):
        """Reads the commands the keys send. Kept open for reading and writing, so it never waits
        for a writer and never sees an end; if the FIFO is deleted or replaced (another copy
        starting, a cleanup), it is made again, so the capture keys never go quiet."""
        fd, ino, buf = -1, None, b""
        while True:
            try:
                try:
                    st = os.stat(FIFO)
                    if not stat.S_ISFIFO(st.st_mode):
                        raise FileNotFoundError(FIFO)
                except FileNotFoundError:
                    if FIFO.exists():
                        FIFO.unlink()
                    os.mkfifo(FIFO)
                    st = os.stat(FIFO)
                if st.st_ino != ino:
                    if fd >= 0:
                        os.close(fd)
                    fd, ino, buf = os.open(FIFO, os.O_RDWR | os.O_NONBLOCK), st.st_ino, b""
                if not select.select([fd], [], [], 5)[0]:
                    continue
                buf += os.read(fd, 4096)
                *done, buf = buf.split(b"\n")
                for raw in done:
                    try:
                        self.fifo_line(raw.decode("utf-8", "replace"))
                    except Exception:
                        report()
            except Exception:
                report()
                time.sleep(2)

    def fifo_line(self, line):
        parts = line.split()
        if len(parts) == 2 and parts[0] == "capture":
            GLib.idle_add(self.capture, parts[1])
        elif parts == ["menu"]:
            GLib.idle_add(self.show_menu)
        elif len(parts) >= 2 and parts[0] == "note":  # e.g. airplane mode (F8)
            try:
                n = json.loads(line.split(None, 1)[1])
                GLib.idle_add(lambda n=n: self.note(n.get("title", ""), n.get("detail", "")) and False)
            except Exception:
                report()
        elif parts == ["page"]:  # dev/install changed only the page: show the new one, the work goes on
            GLib.idle_add(lambda: self.view.reload() and False)
        elif parts == ["notices"]:  # F9
            GLib.idle_add(self.open_panel, "notices")
        elif parts == ["safety"]:  # the network watch's card: Show
            GLib.idle_add(self.key_js, "openSafety()")
        elif parts == ["display"]:  # F7
            GLib.idle_add(self.key_js, "openPage('settings', 'display')")
        elif parts == ["apps"]:  # Super+Space: find an app, like Spotlight; again to close
            GLib.idle_add(self.key_js, "if (page === 'apps') closePage(); else openPage('apps')")
        elif parts == ["overview"]:  # a mouse button given to it: the open apps as cards
            GLib.idle_add(lambda: self.overview() and False)
        elif parts == ["talk"]:  # F10
            GLib.idle_add(self.key_js, "if (page) closePage(); if (panel) closePanel(); talk()")
        elif len(parts) >= 2 and parts[0] == "continue":  # from Kiroku: a past job in a new tab
            GLib.idle_add(self.continue_thread, parts[1], " ".join(parts[2:]))
        elif len(parts) >= 2 and parts[0] == "ask":  # from another app: a new job
            try:
                m = json.loads(line.split(None, 1)[1])
                if m.get("quiet"):  # the app shows the progress itself; Kūhaku stays where it is
                    GLib.idle_add(self.ask_quietly, m.get("text", ""), m.get("origin", ""))
                else:
                    GLib.idle_add(self.ask_new_tab, m.get("text", ""))
            except Exception:
                report()

    def show_menu(self):
        """The power key: Kūhaku comes forward with its menu open (lock, log out, restart, shut down)."""
        subprocess.run(["wmctrl", "-k", "on"], capture_output=True)
        self.window.present()
        self.js("if (page) closePage(); if (panel) closePanel(); openMenu()")
        return False

    def key_js(self, code):
        """A key on the keyboard (F7, F10): Kūhaku comes forward and does it."""
        subprocess.run(["wmctrl", "-k", "on"], capture_output=True)
        self.window.present()
        self.js(code)
        return False

    def open_panel(self, name):
        """A click on the bar over apps: Kūhaku comes forward with that panel open, as on the home screen."""
        subprocess.run(["wmctrl", "-k", "on"], capture_output=True)
        self.window.present()
        self.js(f"if (page) closePage(); if (panel !== {json.dumps(name)}) openPanel({json.dumps(name)})")
        return False

    def note(self, title, detail):
        if getattr(self, "osd", None):
            self.osd.message(title, detail)

    def capture(self, how):
        stamp = time.strftime("%Y-%m-%d at %H.%M.%S")
        if how == "record":
            self.toggle_recording(stamp)
            return False
        if how == "record-area":
            if self.recording:  # the same keys stop it
                self.toggle_recording(stamp)
            else:
                threading.Thread(target=self.pick_and_record, args=(stamp,), daemon=True).start()
            return False
        # Mac-style: crosshair for an area, a picture in the corner to mark up (kuhaku-shot.py).
        if getattr(self, "osd", None):
            self.osd.win.hide()
        subprocess.Popen(
            [sys.executable, str(HERE / "kuhaku-shot.py"), how],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return False

    def pick_and_record(self, stamp):
        """The crosshair in its own process (this one must keep running), then records that part."""
        if getattr(self, "osd", None):
            GLib.idle_add(lambda: self.osd.win.hide() and False)
        try:
            r = subprocess.run(
                [sys.executable, str(HERE / "kuhaku-shot.py"), "pick"], capture_output=True, text=True, timeout=300
            )
            x, y, w, h = (int(v) for v in r.stdout.split())
        except ValueError:  # Esc: nothing chosen
            return
        except Exception:
            report()
            return
        w, h = w - w % 2, h - h % 2  # video wants even sizes
        if w >= 16 and h >= 16:
            GLib.idle_add(lambda: self.toggle_recording(stamp, (x, y, w, h)) and False)

    def toggle_recording(self, stamp, area=None):
        if self.recording:
            proc, path = self.recording
            self.recording = None
            proc.send_signal(signal.SIGINT)  # -e: finish the file properly

            def wait():
                try:
                    proc.wait(timeout=20)
                except Exception:
                    proc.kill()
                GLib.idle_add(self.note, "Recording", "Saved to Videos")

            self.rec_mic = None
            self.rec_changed()

            threading.Thread(target=wait, daemon=True).start()
            return
        folder = HOME / "Videos" / "Screen Recordings"
        folder.mkdir(parents=True, exist_ok=True)
        part = ""
        if area:  # just a part of the screen (Ctrl+Shift+6); the ends are inclusive
            x, y, w, h = area
            part = f"startx={x} starty={y} endx={x + w - 1} endy={y + h - 1} "
        video = (
            f"ximagesrc use-damage=false show-pointer=true {part}! video/x-raw,framerate=24/1 ! queue ! "
            "videoconvert ! video/x-raw,format=I420 ! "
        )
        sound = "pulsesrc ! audioconvert ! audioresample ! "
        mic = has_microphone()
        # MP4 (H.264) only when the person added those formats themselves (patents cover them in some
        # countries, so Kūhaku does not ship them); otherwise WebM (VP8), which is free everywhere.
        if has_gst("x264enc") and has_gst("h264parse"):
            path = folder / f"Screen Recording {stamp}.mp4"
            video += (
                "x264enc speed-preset=ultrafast tune=zerolatency bitrate=8000 key-int-max=48 ! h264parse ! queue ! mux."
            )
            sound += "avenc_aac bitrate=160000 ! queue ! mux." if has_gst("avenc_aac") else ""
            mux = "mp4mux name=mux ! filesink"
        else:
            path = folder / f"Screen Recording {stamp}.webm"
            video += (
                "vp8enc deadline=1 cpu-used=16 threads=4 target-bitrate=6000000 keyframe-max-dist=48 ! queue ! mux."
            )
            sound += "opusenc ! queue ! mux." if has_gst("opusenc") else ""
            mux = "webmmux name=mux ! filesink"
        branches = video + (" " + sound if mic and sound.endswith("mux.") else "")
        try:
            proc = subprocess.Popen(
                ["gst-launch-1.0", "-e", "-q", *branches.split(), *mux.split(), f"location=\"{path}\""],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            self.note("Recording", "Not available")
            return
        self.recording = (proc, path)
        self.rec_mic = True if " pulsesrc " in f" {branches} " else None
        self.note(
            "Recording", "Microphone on · same keys to stop" if self.rec_mic else "No microphone · same keys to stop"
        )
        self.rec_changed()

    # --- files for Claude: pictures copied into ~/Pictures/ForClaude, other files named where they are
    # The page shows its own calm picker (home/pictures.js): recent files from a few folders,
    # Space for a closer look; "Other" walks the home folder in the same picker.
    def pictures(self, m):
        action = m.get("action")
        if action == "list":
            folder = m.get("folder") or "Recent"
            args = (folder, m.get("path") or "")
            threading.Thread(target=self.list_pictures, args=args, daemon=True).start()
        elif action == "peek":
            threading.Thread(target=self.peek_file, args=(m.get("path") or "",), daemon=True).start()
        elif action == "add":
            paths = [p for p in m.get("paths") or [] if Path(p).is_file()]
            pictures = all(Path(p).suffix.lower() in kuhaku_pick.PICTURE_TYPES for p in paths)
            self.send("picturesAdded", {"files": self.copy_for_claude(paths), "pictures": pictures})

    def list_pictures(self, name, path=""):
        payload = kuhaku_pick.listing(name, path)
        GLib.idle_add(lambda: (self.send("setPictures", payload), False)[1])

    def peek_file(self, path):
        try:
            payload = kuhaku_pick.peek(path)
        except Exception:
            report()
            return
        GLib.idle_add(lambda: (self.send("setPicturePeek", payload), False)[1])

    def copy_for_claude(self, paths):
        inbox = Path.home() / "Pictures" / "ForClaude"
        inbox.mkdir(parents=True, exist_ok=True)
        files = []
        for name in paths:
            src = Path(name)
            if not src.is_file():
                continue
            if src.suffix.lower() not in kuhaku_pick.PICTURE_TYPES or src.parent == inbox:
                files.append(str(src).replace(str(Path.home()), "~", 1))
                continue
            dest, n = inbox / src.name, 2
            while dest.exists():
                dest, n = inbox / f"{src.stem} {n}{src.suffix}", n + 1
            try:
                shutil.copy2(src, dest)
                files.append(str(dest).replace(str(Path.home()), "~", 1))
            except OSError:
                report()
        return files

    def menu(self, item):
        if item == "terminal":
            self.open_terminal()
        elif item == "kansei":
            spawn(["python3", str(HERE / "kansei.py")])
        elif item == "kiroku":
            spawn(["python3", str(HERE / "kiroku.py")])
        elif item == "new":
            self.cancel(self.tabs.current)
            self.state["session_id"] = None
            tab = self.tabs.get(self.tabs.current)
            tab.update(session_id=None, title="", named=False, status="idle", question="")
            self.tabs.save()
            self.save_state()
            self.push_tabs()
            self.js("resetConversation()")
        elif item == "theme":
            self.state["theme"] = "night" if self.current_theme() == "day" else "day"
            self.save_state()
            self.push_theme()
        elif item in ("theme-day", "theme-night"):
            self.state["theme"] = item.split("-")[1]
            self.save_state()
            self.push_theme()
        elif item == "theme-auto":
            self.state["theme"] = None
            self.save_state()
            self.push_theme()
        elif item == "restart":
            spawn(["systemctl", "reboot"])
        elif item == "shutdown":
            spawn(["systemctl", "poweroff"])
        elif item == "logout":
            spawn(["loginctl", "terminate-session", os.environ.get("XDG_SESSION_ID", "")])
        elif item == "lock":
            spawn(["python3", os.path.join(HERE, "kuhaku-lock.py"), "lock"])
        elif item == "record":  # a moment for the menu to fade before the first frame
            GLib.timeout_add(600, self.capture, "record")
        elif item == "screenshot":
            GLib.timeout_add(400, self.capture, "area")
        elif item in MENU:
            argv = MENU[item]
            spawn(argv)

    def account_status(self):
        """The top bar's switcher: who answers the open tab, and every AI and account to choose
        from. One not signed in is listed too (it offers Sign in), so the switcher never vanishes."""
        tab = self.tabs.get(self.tabs.current) or {}
        agent = tab.get("agent") or ""
        here = agent[5:] if agent.startswith("acct:") else accounts.pick(purpose="home")["id"]
        data = accounts.load()
        uses = data.get("for") or {}
        rows = [
            {
                "id": a["id"],
                "kind": accounts.kind(a),
                "name": a["name"],
                "label": accounts.label(a),
                "signedIn": accounts.signed_in(a),
                "signing": a["id"] in getattr(self, "signing", set()),
                "on": a["id"] == here,
                "mark": accounts.mark_of(a["set"], data),
                "who": accounts.who(a),
                "usage": ai_usage.read(a["id"]) if accounts.kind(a) in ai_usage.KINDS else None,
                "tells": accounts.kind(a) in ai_usage.KINDS,
                "for": [p for p in accounts.PURPOSES if p != "home" and uses.get(p) == a["id"]],
            }
            for a in data["accounts"]
            if accounts.kind(a) != "local" or accounts.signed_in(a)
        ]
        on = next((r for r in rows if r["on"]), rows[0] if rows else {"name": "", "kind": "claude", "label": ""})
        return {
            "name": on["name"],
            "kind": on["kind"],
            "label": on["label"],
            "mark": on.get("mark"),
            "many": len(rows) > 1,
            "list": rows,
        }

    def refresh_usage(self, idents=None, force=False):
        """Ask how much of each plan is used (ai_usage.py); the switcher and Settings show it as it comes."""

        def heard(ident, limits):
            GLib.idle_add(lambda: self.send("setAccount", self.account_status()) and False)
            if ident == accounts.pick(purpose="home")["id"]:
                GLib.idle_add(lambda: self.send("setLimits", limits) and False)

        ai_usage.refresh(ai_usage.telling() if idents is None else idents, heard, force)

    def use_account(self, ident):
        """Chosen in the top bar's switcher. A Claude account becomes the one the home screen uses
        (the open tab follows it); another AI answers the open tab. Not signed in: sign in first,
        and it is chosen once that is done."""
        acct = next((a for a in accounts.load()["accounts"] if a["id"] == ident), None)
        tab = self.tabs.get(self.tabs.current)
        if not acct or not tab:
            return False
        if not accounts.signed_in(acct):
            self.sign_in(ident, then_use=True)
            return False
        if accounts.kind(acct) == "claude":
            if (tab.get("agent") or "").startswith("acct:"):
                tab.update(agent="", session_id=None)
            accounts.set_for("home", "")  # another AI chosen for the home screen gives way to this Claude
            self.switch_account(ident)
        else:
            if tab["status"] in ("running", "queued"):
                self.note("Busy", "Choose when this tab's job is done")
                return False
            if tab.get("agent") != "acct:" + ident:
                tab.update(agent="acct:" + ident, session_id=None)
            self.tabs.save()
            self.push_tabs()
            self.push_status()
        return False

    def switch_account(self, ident=None):
        """Another Claude account: its own conversation picks up where it was left."""
        target = next((a for a in accounts.load()["accounts"] if a["id"] == ident), None) if ident else None
        if target and accounts.kind(target) != "claude":
            if not accounts.signed_in(target):
                self.sign_in(target["id"])
            return
        if target and not accounts.signed_in(target):
            # Not signed in yet: nothing to switch to. Sign in first; it becomes the one in use once done.
            self.sign_in(target["id"], then_use=True)
            return
        old = accounts.active()["id"]
        sessions = self.state.setdefault("sessions", {})
        sessions[old] = self.state.get("session_id")
        (accounts.use(ident) if ident else accounts.cycle())
        new = accounts.active()
        self.state["session_id"] = sessions.get(new["id"])
        self.tabs.get(self.tabs.current)["session_id"] = self.state["session_id"]
        self.tabs.save()
        self.save_state()
        self.push_status()
        self.send("setLimits", plan_limits())  # the plan shown is the new account's own
        self.schedule()  # its own plan may let waiting jobs start now

    def sign_in(self, ident, then_use=False):
        """Sign in to an account: the tool's own sign-in, quietly, for that account's folder.
        Its page opens in Kūhaku's clean sign-in window (signin-bin/xdg-open); Claude's in a private
        Mado tab, so the account already signed in to Mado stays in."""
        acct = next((a for a in accounts.load()["accounts"] if a["id"] == ident), None)
        if not acct:
            return
        procs = self.__dict__.setdefault("signin_procs", {})
        old = procs.pop(ident, None)
        if old and old.poll() is None:
            old.terminate()  # a sign-in left waiting: start afresh
        env = accounts.env(ident=ident)
        shim = str(HERE / "signin-bin")
        env.update(
            PATH=shim + ":" + env["PATH"],
            BROWSER=shim + "/xdg-open",
            KUHAKU_SIGNIN_TITLE="Sign in · " + accounts.label(acct),
        )
        if accounts.kind(acct) == "claude":
            env["KUHAKU_SIGNIN_BROWSER"] = "mado"  # its human check stops WebKitGTK: a private Mado tab
        log = open(STATE_DIR / "signin.log", "a")  # noqa: SIM115  handed to the sign-in process as its output
        # stdin stays open: Claude reads a pasted code from it if ever needed; Gemini asks yes/no first.
        p = subprocess.Popen(
            ["bash", "-c", "exec env " + accounts.login_command(acct)],
            env=env,
            cwd=str(HOME),
            stdin=subprocess.PIPE,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        log.close()
        if accounts.kind(acct) == "gemini" and p.stdin:
            p.stdin.write(b"y\n")
            p.stdin.flush()
        procs[ident] = p
        started = time.time()
        self.signing = getattr(self, "signing", set()) | {ident}
        self.send("panelData", {"action": "prefs", "data": self.read_prefs()})

        def watch():
            done = accounts.signed_in(acct)
            if done or p.poll() is not None or time.time() - started > 900:
                if p.poll() is None:
                    p.terminate()
                # Reap it: a dead tool left as a zombie still looks alive to the sign-in window,
                # which then never closes itself.
                threading.Thread(target=p.wait, daemon=True).start()
                self.signing.discard(ident)
                if done:
                    self.note("Signed in", accounts.label(acct))
                    self.signed_in_again(ident)
                if done and then_use:
                    self.use_account(ident)
                self.push_status()
                self.send("panelData", {"action": "prefs", "data": self.read_prefs()})
                return False
            return True

        GLib.timeout_add_seconds(2, watch)

    def open_terminal(self):
        """The escape hatch: real Claude Code, same conversation, full history."""
        sid = self.state.get("session_id")
        cmd = accounts.shell_prefix() + (f"{self.claude} --resume {sid}" if sid else self.claude)
        term = self.config.get("terminal") or "kuhaku-terminal"
        kuhaku_term = HOME / ".local/bin/kuhaku-terminal"
        # A terminal must always open: an unknown or missing choice falls back to Kūhaku's own.
        if term != "kuhaku-terminal" and not shutil.which(term):
            term = "kuhaku-terminal"
        if term == "kuhaku-terminal" and kuhaku_term.exists():
            spawn([str(kuhaku_term), "-e", cmd])
        elif term != "kuhaku-terminal":
            spawn([term, "-e", "bash", "-lc", f"{cmd}; exec bash"])
        else:
            spawn(["x-terminal-emulator", "-e", "bash", "-lc", f"{cmd}; exec bash"])

    def quit(self, *_):
        self.spares.stop()
        # Running jobs stay "running" in tabs.json, so after a restart they continue from the line.
        for proc in list(self.procs.values()):
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                report()
        self.convo = 0
        for p in (self.recorder, self.whisper, self.speaker, self.voice_proc):
            if p and p.poll() is None:
                p.terminate()
        Gtk.main_quit()


# What the page may say (window.webkit.messageHandlers.kuhaku), and who listens.
MESSAGES = {
    "dots": lambda k, m: k.dots.set(m.get("dots")),
    "ask": lambda k, m: k.ask(m.get("text", ""), voice=bool(m.get("voice"))),
    "voice": lambda k, m: k.voice(m.get("on")),
    "cancel": lambda k, m: k.cancel(m.get("tab")),
    "tab": lambda k, m: k.tab_action(m),
    "menu": lambda k, m: k.menu(m.get("id")),
    "dictate": lambda k, m: k.dictate(m.get("on")),
    "picture": lambda k, m: k.pictures(m),
    "drawing": lambda k, m: k.draw_message(m),
    "stopRecording": lambda k, m: k.stop_recording(),
    "recMic": lambda k, m: k.toggle_rec_mic(),
    "dismiss": lambda k, m: k.dismiss(),
    "draft": lambda k, m: k.save_draft(m),
    "panel": lambda k, m: threading.Thread(target=k.panel, args=(m,), daemon=True).start(),
    "overview": lambda k, m: k.overview(),
}


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    Kuhaku()
    Gtk.main()
