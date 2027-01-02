#!/usr/bin/env python3
"""Mado (窓, "window"): the web in Kūhaku's quiet design, on Debian's own Chromium.

One thin line on top (the address, the tabs as dots), the page below. The page is real
Chromium, kept current by Debian's security updates: Mado starts it (browser_engine.py), places
its window so Chromium's own tab strip and address bar sit above the screen, under Mado's bar,
and runs it through the DevTools protocol (browser_cdp.py): tabs, addresses, loading, downloads,
private tabs and comments. Its menus, pickers, find bar, permission questions and developer
tools are Chromium's own. Running `mado` again opens the URL as a tab in the window that is
already there. Without Chromium, the Qt WebEngine Mado (browser_qt.py) is the fallback.

Keys: Ctrl+L address, Ctrl+D favourite, Ctrl+T new tab, Ctrl+W close tab, Ctrl+Tab next tab,
Ctrl+Shift+W close every other tab, Ctrl+F find, Ctrl+R reload, Alt+Left/Right back/forward,
Ctrl+plus/minus zoom, Ctrl+U the page's source.

Three modes, switched on the bar:
  Normal     the everyday tabs, kept between sessions.
  Private    (Ctrl+Shift+N, `mado --private`) its own tabs in an off-the-record Chromium context:
             nothing is kept, and closing the last private tab forgets all of it. The bar
             lists the trackers it stopped.
  Developer  (F12, Ctrl+Shift+I) the everyday tabs with Chromium's developer tools under the
             page, phones and tablets to simulate, and comments: point at anything on a page
             (Ctrl+Alt+C) and leave a note for Claude (browser_notes.py).
"""

import base64
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

# The bar is a small Qt WebEngine page; only Chromium opens the DevTools port (for Mado and Claude).
os.environ.pop("QTWEBENGINE_REMOTE_DEBUGGING", None)

from PyQt6.QtCore import QFile, QIODevice, QSocketNotifier, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QShortcut
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

import browser_engine
import browser_line
import browser_notes
import browser_x
import kuhaku_log
from browser_cdp import Cdp
from browser_web import (
    BLOCKED,
    BRIDGE_SCRIPT,
    DEVICES,
    H264_SCRIPT,
    Bridge,
    download_file,
    host,
    host_to_warm,
    load_json,
    recent_downloads,
    save_json,
    site,
    theme,
    to_url,
)
from kuhaku_log import report  # faults go to the log instead of vanishing

HERE = Path(__file__).resolve().parent
HOME = Path.home()
STATE = Path(os.environ.get("KUHAKU_MADO_STATE") or HOME / ".local/state/kuhaku/browser.json")
FAVOURITES = HOME / ".config" / "kuhaku" / "mado-favourites.json"  # {"sites": [{"url", "title"}]}
NEWTAB = (HERE / "newtab.html").as_uri()
PANE = (HERE / "browser/comments.html").as_uri()
SOCKET = os.environ.get("KUHAKU_MADO_SOCKET") or f"kuhaku-mado-{os.getuid()}"
CHROME_HEIGHT = 52
PANE_WIDTH = 360
POPUP_TOP = 34  # the address strip of a window a page opened (a sign-in), measured the same way
UI_TOP = 87  # Chromium's tab strip and toolbar, measured again once a page is there
WORLD = "mado"  # the page world Mado's scripts live in, apart from the site's own scripts

# In every page, in Mado's own world: tell Mado when the tab is the one Chromium shows.
PAGE_SCRIPT = r"""
(() => {
  if (window.top !== window || window.__madoSeen) return;
  window.__madoSeen = true;
  const q = [];
  const send = (m) => { const s = JSON.stringify(m); typeof madoPost === 'function' ? madoPost(s) : q.push(s); };
  const tell = () => send({ kind: 'visible', on: document.visibilityState === 'visible' });
  document.addEventListener('visibilitychange', tell);
  const wait = setInterval(() => {
    if (typeof madoPost !== 'function') return;
    clearInterval(wait);
    q.splice(0).forEach((s) => madoPost(s));
    tell();
  }, 100);
  setTimeout(() => clearInterval(wait), 30000);
})();
"""
NOTES_SCRIPT = "if (window.top === window) {\n" + browser_notes.NOTES_JS + "\n}"

# Keys Mado takes before Chromium sees them (keysym name, modifiers) -> what they do.
# Chromium keeps the rest: reload, back and forward, zoom, find, print, save, the page's source.
C, S, A = browser_x.CONTROL, browser_x.SHIFT, browser_x.MOD1
GRABS = {
    ("l", C): "address",
    ("d", A): "address",
    ("k", C): "address",
    ("e", C): "address",
    ("F6", 0): "address",
    ("t", C): "newTab",
    ("n", C): "newTab",
    ("w", C): "closeTab",
    ("F4", C): "closeTab",
    ("w", C | S): "closeOthers",
    ("q", C): "quit",
    ("n", C | S): "private",
    ("Tab", C): "next",
    ("Next", C): "next",
    ("Tab", C | S): "previous",
    ("Prior", C): "previous",
    ("d", C): "favourite",
    ("F12", 0): "developer",
    ("i", C | S): "developer",
    ("c", C | A): "comments",
    ("b", C | S): "nothing",  # Chromium's bookmarks bar would appear under the hidden toolbar
    ("a", C | S): "nothing",  # its tab search hangs from the hidden tab strip
    **{(str(i), C): f"tab{i}" for i in range(1, 10)},
}


class XDrained:
    """Mado's X connection, which after each call hands on any events Xlib read meanwhile."""

    def __init__(self, x, drain):
        self._x, self._drain = x, drain

    def __getattr__(self, name):
        attr = getattr(self._x, name)
        if not callable(attr) or name in ("events", "queued", "fd"):
            return attr

        def call(*args, **kwargs):
            try:
                return attr(*args, **kwargs)
            finally:
                if self._x.queued():
                    self._drain()

        return call


class Tab:
    """One of Chromium's tabs, as Mado knows it."""

    def __init__(self, tid, key, opener=""):
        self.id = tid
        self.key = key  # "normal" or "private"
        self.opener = opener
        self.session = ""
        self.url = ""
        self.title = ""
        self.wanted = ""
        self.loading = False
        self.progress = 0.0
        self.back = False
        self.forward = False
        self.world = 0  # Mado's world in the page now (its execution context)
        self.popup = False  # the page opened it as a window (a sign-in): a tab whose X window is its own
        self.xid = 0  # that window
        self.top = POPUP_TOP  # Chromium's own strip on it
        self.tools = False  # developer tools opened for it
        self.requests = {}  # private tabs: request id -> host, to name what was stopped
        self.born = time.monotonic()


class Browser:
    startup: tuple = ([], False)  # the addresses (and private or not) Mado was started with
    warm = False  # started at login with --warm: ready, but nothing shown until opened

    def __init__(self, app):
        self.app = app
        self.night = theme() == "night"
        self.mode = "normal"
        self.sets: dict[str, list[Tab]] = {"normal": [], "private": []}
        self.tabs = self.sets["normal"]
        self.front: dict[str, Tab | None] = {"normal": None, "private": None}
        self.by_id: dict[str, Tab] = {}
        self.by_session: dict[str, Tab] = {}
        self.current: Tab | None = None
        self.placing: dict[str, tuple] = {}  # target id -> (after this tab, show it)
        self.contexts = {"normal": "", "private": ""}  # Chromium's browser context ids
        self.window_ids = {"normal": None, "private": None}  # Chromium's own window ids
        self.windows = {"normal": 0, "private": 0}  # their X windows
        self.known_xids: set[int] = set()
        self.newborn: set[int] = set()  # windows just made, not yet known whose
        self.loose: set[int] = set()  # Chromium's windows that are nobody's yet: covered
        self.shown = 0  # the window in front now
        self.settled = [0.0, 0]  # how often lately the window had to be put back in its place
        self.expect_private = 0.0  # a private window was asked for at this time
        self.bar_parent = 0
        self.fullscreen = False
        self.ui_top = UI_TOP
        self.bar_h = CHROME_HEIGHT
        self.stopped: dict[str, dict] = {"normal": {}, "private": {}}
        self.stopped_seen = 0
        self.downloads: dict[str, str] = {}
        self.download_note = None
        self.going: dict[str, dict] = {}  # downloads under way, by guid
        self.downloaded = 0  # finished this session: the bar's downloads glyph stays in ink
        self.device = "Full window"
        self.tools_open = True
        self.picking = False
        self.pane = None
        self.notes = browser_notes.Store()
        self.jobs: dict[str, dict] = {}
        self.quitting = False
        self.emulated: Tab | None = None
        self.waking: dict[str, Tab] = {}  # a slept tab's new id -> the old Tab whose place it takes
        self.boot_blanks: set[str] = set()  # the blank page Chromium starts with, never a Mado tab
        self.adopted: set[str] = set()  # pages done with: taken over already, or closed with Mado
        # Pages in a window Chromium opened by itself, on their way into Mado (True: as a private tab).
        self.strays: dict[str, bool] = {}
        self.ready = False
        self.restart_warm = False
        self.warmed = ""  # the last host looked up while an address was typed
        self.window_coming = False  # the everyday tabs' window is asked for, not there yet
        self.asked = 0  # tabs asked of Chromium, not answered yet
        self.resting = False  # closed, but kept warm: Chromium runs with no window, Mado waits
        self.made = code_time()  # Mado's own files then: changed files mean a fresh start
        self.pending: list[tuple[str, bool]] = []  # addresses asked for before Chromium was there
        self.save_timer = QTimer()
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.save)

        # X events: heard on the socket; events Xlib read off it during a call of ours are drained
        # right after that call (XDrained), so no timer has to look for them.
        self.x = XDrained(browser_x.Display(), lambda: QTimer.singleShot(0, self.on_x))
        self.x_notice = QSocketNotifier(self.x.fd(), QSocketNotifier.Type.Read)
        self.x_notice.activated.connect(self.on_x)

        self.cdp = Cdp()
        self.cdp.event.connect(self.on_event)
        self.cdp.closed.connect(self.on_engine_gone)
        self.build_bar()
        self.start_engine()

        self.theme_timer = QTimer()
        self.theme_timer.timeout.connect(self.follow_theme)
        self.theme_timer.start(30_000)
        self.notes_timer = QTimer()
        self.notes_timer.timeout.connect(self.watch_notes)
        self.notes_timer.start(1500)
        self.agree_timer = QTimer()  # once the windows have been still for a moment
        self.agree_timer.setSingleShot(True)
        self.agree_timer.timeout.connect(self.agree)
        self.settle_timer = QTimer()
        self.settle_timer.setSingleShot(True)
        self.settle_timer.timeout.connect(self.settle)
        self.x.watch(int(self.bar.winId()))
        self.x.watch_new()
        self.window_timer = QTimer()
        self.window_timer.timeout.connect(self.find_windows)
        self.window_timer.start(200)
        screen = app.primaryScreen()
        screen.availableGeometryChanged.connect(lambda _g: self.place())

    def key(self):
        return "private" if self.mode == "private" else "normal"

    def bg(self):
        return QColor("#121212") if self.night else QColor("#f7f4f1")

    # --- the engine -------------------------------------------------------
    def area(self):
        return self.app.primaryScreen().availableGeometry()

    def start_engine(self):
        browser_engine.write_extension(BLOCKED, H264_SCRIPT)
        a = self.area()
        # Mado's Chromium may still be running from a Mado that crashed: it is taken over as it is.
        self.adopting = browser_engine.running()
        self.proc = self.adopting or browser_engine.start(
            a.width(), a.height() - self.bar_h + self.ui_top, a.x(), a.y()
        )
        self.started = time.monotonic()
        self.connect_timer = QTimer()
        self.connect_timer.timeout.connect(self.try_connect)
        self.connect_timer.start(150)

    def try_connect(self):
        if self.proc.poll() is not None:
            self.connect_timer.stop()
            report(f"Chromium ended at start ({self.proc.returncode})")
            fall_back()
            return
        try:
            self.cdp.connect_to()
        except Exception:
            if time.monotonic() - self.started > 30:
                self.connect_timer.stop()
                report("Chromium's line never answered")
                if self.proc.poll() is None:
                    self.proc.kill()
                fall_back()
            return
        self.connect_timer.stop()
        self.on_connected()

    def on_connected(self):
        c = self.cdp
        c.call("Target.setDiscoverTargets", {"discover": True})
        c.call(
            "Target.setAutoAttach",
            {
                "autoAttach": True,
                "waitForDebuggerOnStart": True,
                "flatten": True,
                "filter": [{"type": "page", "exclude": False}, {"exclude": True}],
            },
        )
        c.call(
            "Browser.setDownloadBehavior",
            {"behavior": "allow", "downloadPath": str(browser_engine.DOWNLOADS), "eventsEnabled": True},
        )
        # The blank page Chromium started with goes once Mado's own tabs are there.
        c.call("Target.getTargets", {}, done=self.first_targets)

    def first_targets(self, result, _error):
        if self.adopting:
            self.take_over(result)
            return
        blanks = [t for t in result.get("targetInfos", []) if t.get("type") == "page"]
        for t in blanks:
            # Never shown in the tab row: two "New tab"s that then vanish is a flicker, not a tab.
            self.boot_blanks.add(t["targetId"])
            if t.get("url", "").startswith(("http://", "https://")):
                self.pending.append((t["url"], False))  # a notification clicked this early: opened as a tab
            tab = self.by_id.get(t["targetId"])
            if tab and tab in self.sets[tab.key]:
                self.sets[tab.key].remove(tab)
                if self.front.get(tab.key) is tab:
                    self.front[tab.key] = None
                self.changed_tabs()
            if not self.contexts["normal"]:
                self.contexts["normal"] = t.get("browserContextId", "")
            self.cdp.call(
                "Browser.getWindowForTarget",
                {"targetId": t["targetId"]},
                done=lambda r, _e: self.window_ids.__setitem__("normal", r.get("windowId")),
            )
        self.ready = True
        if Browser.warm and not self.pending:
            self.rest(save=False)  # started at login: nothing shows until Mado is opened
            return
        urls = self.restore_list() or [NEWTAB]
        for i, u in enumerate(urls):
            self.create(u, "normal", focus=i == len(urls) - 1)
        for u, p in self.pending:
            self.open([u] if u else [], private=p)
        self.pending = []

        def drop_blanks():
            for t in blanks:
                if t["targetId"] in self.by_id and self.sets["normal"]:
                    self.cdp.call("Target.closeTarget", {"targetId": t["targetId"]})

        QTimer.singleShot(1500, drop_blanks)

    def take_over(self, result):
        """Chromium was already running: its pages are the tabs (they arrive as targets, as any
        tab does); only the addresses Mado was started with are added."""
        pages = [t for t in result.get("targetInfos", []) if t.get("type") == "page"]
        if pages:
            self.contexts["normal"] = pages[0].get("browserContextId", "")
        # Chromium's own blank start page, if the crash came before it went, goes now.
        blank = [t for t in pages if t.get("url") == "about:blank"]
        if len(blank) < len(pages):
            for t in blank:
                self.boot_blanks.add(t["targetId"])
                tab = self.by_id.get(t["targetId"])
                if tab and tab in self.sets[tab.key]:
                    self.sets[tab.key].remove(tab)
                self.cdp.call("Target.closeTarget", {"targetId": t["targetId"]})
        urls, private = self.startup
        self.pending += [(u, private) for u in urls]
        if private and not urls:
            self.pending.append(("", True))
        if not pages:
            self.create(NEWTAB, "normal")
        self.ready = True
        for u, p in self.pending:
            self.open([u] if u else [], private=p)
        self.pending = []

    def restore_list(self):
        """The everyday tabs from last time, then the addresses Mado was started with
        (a private start opens those in a private tab once the everyday ones are back)."""
        urls, private = self.startup
        self.startup = ([], False)  # the addresses Mado was started with: once
        saved = []
        try:
            saved = [u for u in json.loads(STATE.read_text()).get("tabs", []) if u][:20]
        except FileNotFoundError:
            pass  # first start: no tabs saved yet
        except Exception:
            report()
        if private:
            # The addresses in a private tab each; a blank private tab only if none was given.
            self.pending[0:0] = [(u, True) for u in urls] or [("", True)]
            return saved
        return saved + urls

    def on_engine_gone(self):
        if self.quitting:
            if self.restart_warm:
                os.execv(sys.executable, [sys.executable, str(HERE / "browser.py"), "--warm"])
            QTimer.singleShot(0, self.app.quit)
            return
        self.save()
        self.quitting = True
        self.bar.hide()
        waited = time.monotonic()

        def settle():
            code = self.proc.poll() if self.proc else 0
            if code is None and time.monotonic() - waited < 3:
                QTimer.singleShot(100, settle)
                return
            if self.restart_warm:
                os.execv(sys.executable, [sys.executable, str(HERE / "browser.py"), "--warm"])
            if code == 0:
                self.app.quit()  # Chromium ended as asked
            elif code is None and self.engine_answers():
                self.retake()  # only the line went: Chromium runs and answers
            else:
                self.heal(code)

        settle()

    def engine_answers(self):
        """Chromium still answers on its line (blocking, at most a second)."""
        try:
            with browser_line.Line(timeout=1) as line:
                line.targets()
            return True
        except OSError:
            return False  # not there, or not answering: a crash for heal()
        except Exception:
            report()
            return False

    def retake(self):
        """The line to Chromium was cut but Chromium still runs and answers (it happens as the
        computer wakes from sleep). Chromium did not crash: Mado takes it over again, tabs and
        all, as after a Mado crash. Twice within a minute is a fault, and heal() decides."""
        last = float(os.environ.get("KUHAKU_MADO_RETAKEN") or 0)
        if time.time() - last < 60:
            self.heal(None)
            return
        why = self.cdp.why or "no reason given"
        kuhaku_log.note(f"The line to Chromium was cut ({why}); Chromium runs: Mado takes it over")
        os.environ["KUHAKU_MADO_RETAKEN"] = str(time.time())
        os.execv(sys.executable, [sys.executable, str(HERE / "browser.py")])

    def heal(self, code):
        """Chromium crashed (or no longer answers): Mado starts again, with its tabs back. Not
        twice within a minute, so a Chromium that cannot run never spins."""
        last = float(os.environ.get("KUHAKU_MADO_HEALED") or 0)
        report(f"Chromium went ({code}; {self.cdp.why or 'no reason given'}): Mado starts again")
        if time.time() - last < 60:
            report("Chromium went again within a minute: Mado stays closed")
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
            self.app.quit()
            return
        os.environ["KUHAKU_MADO_HEALED"] = str(time.time())
        # A Chromium still running but silent is taken over by the new Mado (browser_engine.running).
        os.execv(sys.executable, [sys.executable, str(HERE / "browser.py")])

    # --- tabs -------------------------------------------------------------
    def create(self, url, key, focus=True, after=None):
        """A new tab in Chromium; Mado places it in its row when Chromium says it is there."""
        params = {"url": url or NEWTAB, "background": not focus}
        if key == "private":
            if not self.contexts["private"]:

                def made_context(r, _e):
                    self.contexts["private"] = r.get("browserContextId", "")
                    self.create(url, key, focus, after)

                self.cdp.call("Target.createBrowserContext", {"disposeOnDetach": True}, done=made_context)
                return
            params["browserContextId"] = self.contexts["private"]
            if not self.windows["private"] and not self.in_window("private"):
                params["newWindow"] = True
                self.expect_private = time.monotonic()
                self.look_for_windows()
        elif not self.windows["normal"] and not self.in_window("normal") and not self.window_coming:
            # The first everyday tab: its window, already where Mado puts it. The tabs asked for
            # with it go into that window (Chromium does them in order).
            self.window_coming = True
            a = self.area()
            top = a.y() + self.bar_h - self.ui_top
            params.update(newWindow=True, left=a.x(), top=top, width=a.width(), height=a.height() - top + a.y())

        self.asked += 1

        def made(result, error):
            self.asked -= 1
            tid = result.get("targetId")
            if tid and self.resting:
                # Mado was closed while this tab was on its way: it closes too, never a window left over.
                self.adopted.add(tid)
                self.cdp.call("Target.closeTarget", {"targetId": tid})
                return
            if not tid:
                report(f"Mado could not open a tab: {error}")
                return
            self.placing[tid] = (after, focus, url or NEWTAB)
            if tid in self.by_id:
                self.place_tab(self.by_id[tid])

        self.cdp.call("Target.createTarget", params, done=made)

    def in_window(self, key):
        """The tabs in Mado's own window of this kind (not the pages with a window of their own)."""
        return [t for t in self.sets[key] if not t.popup]

    def place_tab(self, tab):
        after, focus, wanted = self.placing.pop(tab.id, (None, False, ""))
        tab.wanted = wanted
        tabs = self.sets[tab.key]
        if tab in tabs:
            tabs.remove(tab)
        anchor = after if after in tabs else (self.front.get(tab.key) if self.front.get(tab.key) in tabs else None)
        tabs.insert(tabs.index(anchor) + 1 if anchor else len(tabs), tab)
        if focus and tab.key == self.key():
            self.switch(tab)
        self.changed_tabs()

    def new_tab(self, url=NEWTAB, focus=True, key=None):
        key = key or self.key()
        self.create(url, key, focus=focus, after=self.front.get(key))

    def on_target_created(self, info):
        if info.get("type") != "page":
            return
        url = info.get("url", "")
        if url.startswith(("devtools://", "chrome-extension://")):
            return
        ctx = info.get("browserContextId", "")
        if ctx and not self.contexts["normal"] and ctx != self.contexts["private"]:
            self.contexts["normal"] = ctx  # Chromium starts with no page: the first one is Mado's own
        key = "private" if ctx and ctx == self.contexts["private"] else "normal"
        tid = info["targetId"]
        if tid in self.by_id:
            return
        if tid in self.adopted:
            return
        if ctx and self.contexts["normal"] and ctx not in self.contexts.values():
            # Chromium's own incognito window (its menu's "Open link in incognito window"):
            # the page opens as one of Mado's private tabs instead.
            self.strays[tid] = True
            self.adopt_stray(tid, url)
            return
        if self.resting:
            # Chromium opened a page by itself while Mado was closed (a click on a site's
            # notification): it opens in Mado, never in a bare Chromium window.
            if not self.asked:
                self.strays[tid] = False
                self.adopt_stray(tid, url)
            return
        tab = Tab(tid, key, info.get("openerId", ""))
        tab.url, tab.title = url, info.get("title", "")
        self.by_id[tid] = tab
        # Which window? Mado's own, one a page opened (a sign-in), or one Chromium made by itself.
        self.cdp.call("Browser.getWindowForTarget", {"targetId": tid}, done=lambda r, _e: self.window_of(tab, r))
        if tid in self.placing:
            self.place_tab(tab)

    def adopt_stray(self, tid, url):
        if tid not in self.strays:
            return
        if not url or url == "about:blank":
            QTimer.singleShot(5000, lambda: self.drop_stray(tid))  # its address is on the way
            return
        private = self.strays.pop(tid)
        self.adopted.add(tid)
        self.cdp.call("Target.closeTarget", {"targetId": tid})
        self.open([NEWTAB if url.startswith("chrome://") else url], private=private)

    def drop_stray(self, tid):
        """A window that never got an address holds nothing to keep."""
        if self.strays.pop(tid, None) is not None:
            self.adopted.add(tid)
            self.cdp.call("Target.closeTarget", {"targetId": tid})

    def window_of(self, tab, result):
        wid = result.get("windowId")
        if wid is None or tab.id not in self.by_id:
            return
        known = self.window_ids.get(tab.key)
        if known is None:
            self.window_ids[tab.key] = wid
            known = wid
        if wid == known:
            if tab.id in self.boot_blanks:
                return
            if tab.id in self.waking:
                self.wake(tab, self.waking.pop(tab.id))
                return
            if tab not in self.sets[tab.key] and tab.id not in self.placing:
                # Opened by the page (a link to a new tab) or by Chromium: beside its opener.
                opener = self.by_id.get(tab.opener)
                self.placing[tab.id] = (opener, False, "")
                self.place_tab(tab)
            return
        if tab.opener:
            # window.open with a size (a sign-in): the page that opened it talks to it, so it stays
            # the same page in its own window, and Mado shows that window as one of its tabs.
            tab.popup = True
            self.placing[tab.id] = (self.by_id.get(tab.opener), True, "")
            self.place_tab(tab)
            self.match_popups()
            return
        # A whole new Chromium window ("open link in new window"): its page becomes a tab here,
        # once it says which page it is.
        self.strays[tab.id] = tab.key == "private"
        self.adopt_stray(tab.id, tab.url)

    def on_target_gone(self, tid):
        tab = self.by_id.pop(tid, None)
        if not tab or self.resting:
            return
        self.by_session.pop(tab.session, None)
        tabs = self.sets[tab.key]
        if tab not in tabs:
            return
        i = tabs.index(tab)
        if self.slept(tab):
            return
        tabs.remove(tab)
        if not self.in_window(tab.key):
            self.window_ids[tab.key] = None  # its window goes too: the next one is a new one
        opener = self.by_id.get(tab.opener) if tab.popup else None
        nxt = opener if opener in tabs else tabs[min(i, len(tabs) - 1)] if tabs else None
        if self.front.get(tab.key) is tab:
            self.front[tab.key] = nxt
        if not tabs and tab.key == "private":
            self.forget_private()
            return
        if not tabs and tab.key == "normal" and not self.quitting:
            # Not closed in Mado (that is close_tab): its window was closed from the overview, or
            # the page closed itself. Mado rests, and its tabs come back next time.
            self.rest()
            return
        if tab is self.current:
            self.current = None
            if tab.key == self.key() and nxt:
                self.switch(nxt)
        self.changed_tabs()

    def slept(self, tab):
        """Memory saver put the tab to sleep: Chromium made a new tab for the same page just
        before the old one went. The new one takes the old one's place, as if nothing happened."""
        now = time.monotonic()
        twin = next(
            (
                t
                for t in self.by_id.values()
                if t.key == tab.key
                and not t.opener
                and not t.popup
                and t.url == tab.url
                and now - t.born < 2
                and t.id not in self.placing
                and t.id not in self.waking
            ),
            None,
        )
        if not twin:
            return False
        if twin in self.sets[tab.key]:
            self.wake(twin, tab)
        else:
            self.waking[twin.id] = tab  # its window is not known yet: the old tab keeps the place
            QTimer.singleShot(3000, lambda: self.give_up_waking(twin.id))
        return True

    def give_up_waking(self, tid):
        tab = self.waking.pop(tid, None)
        if tab and tab in self.sets[tab.key]:
            tabs = self.sets[tab.key]
            i = tabs.index(tab)
            tabs.remove(tab)
            if self.front.get(tab.key) is tab:
                self.front[tab.key] = tabs[min(i, len(tabs) - 1)] if tabs else None
            self.changed_tabs()

    def wake(self, twin: Tab, tab: Tab):
        tabs = self.sets[tab.key]
        if tab not in tabs:
            return
        if twin in tabs:
            tabs.remove(twin)
        tabs[tabs.index(tab)] = twin
        twin.wanted, twin.title, twin.tools = tab.wanted, twin.title or tab.title, tab.tools
        if self.front.get(tab.key) is tab:
            self.front[tab.key] = twin
        if self.current is tab:
            self.current = twin
        self.changed_tabs()

    def forget_private(self):
        """The last private tab closed: its context (cookies, cache, everything) goes with it."""
        ctx = self.contexts["private"]
        self.contexts["private"] = ""
        self.window_ids["private"] = None
        self.windows["private"] = 0
        self.stopped["private"].clear()
        self.front["private"] = None
        if ctx:
            self.cdp.call("Target.disposeBrowserContext", {"browserContextId": ctx})
        if self.mode == "private":
            self.current = None
            self.set_mode("normal")

    def switch(self, tab):
        if tab not in self.sets[tab.key]:
            return
        self.current = tab
        self.front[tab.key] = tab
        if self.front_window() != self.shown:
            self.show_window()
        self.cdp.call("Target.activateTarget", {"targetId": tab.id})
        self.sync_notes(tab)
        if self.mode == "developer":
            self.emulate()
            if self.tools_open and not tab.tools:
                QTimer.singleShot(300, lambda: self.toggle_tools_of(tab))
        self.push()

    def step(self, n):
        if len(self.tabs) > 1 and self.current in self.tabs:
            self.switch(self.tabs[(self.tabs.index(self.current) + n) % len(self.tabs)])

    def close_tab(self, tab: Tab | None = None):
        tab = tab or self.current
        if tab is None or tab not in self.tabs:
            return
        if len(self.tabs) == 1 and tab.key == "normal":
            self.rest(closed=True)
            return
        if tab is self.current and len(self.tabs) > 1:
            i = self.tabs.index(tab)
            nxt = self.tabs[i + 1] if i + 1 < len(self.tabs) else self.tabs[i - 1]
            self.switch(nxt)
        self.cdp.call("Target.closeTarget", {"targetId": tab.id})

    def close_others(self):
        """Ctrl+Shift+W: every tab in this mode closes but the one in front."""
        if self.current not in self.tabs:
            return
        for t in list(self.tabs):
            if t is not self.current:
                self.cdp.call("Target.closeTarget", {"targetId": t.id})

    def changed_tabs(self):
        self.save_timer.start(2000)
        self.push()

    def blank(self, tab):
        if tab is None:
            return False
        u = tab.url or tab.wanted
        return u.split("#")[0] in ("", NEWTAB, "about:blank")

    # --- one tab's session ------------------------------------------------
    def on_attached(self, params):
        s = params.get("sessionId", "")
        info = params.get("targetInfo") or {}
        if info.get("type") != "page" or info.get("url", "").startswith("devtools://"):
            self.cdp.call("Runtime.runIfWaitingForDebugger", {}, session=s)
            return
        tid = info["targetId"]
        if tid not in self.by_id:
            self.on_target_created(info)
        tab = self.by_id.get(tid)
        if not tab:
            self.cdp.call("Runtime.runIfWaitingForDebugger", {}, session=s)
            return
        tab.session = s
        self.by_session[s] = tab
        call = lambda m, p=None, **k: self.cdp.call(m, p or {}, session=s, **k)
        call("Page.enable")
        # Never Runtime.enable: pages can tell when it is on, and human checks treat that as a robot.
        call(
            "Page.addScriptToEvaluateOnNewDocument", {"source": PAGE_SCRIPT, "worldName": WORLD, "runImmediately": True}
        )
        if tab.key == "normal":
            call(
                "Page.addScriptToEvaluateOnNewDocument",
                {"source": NOTES_SCRIPT, "worldName": WORLD, "runImmediately": True},
            )
        else:
            call("Network.enable")  # to name the trackers stopped in private tabs
        if tab.key == "normal":
            call("Security.enable")  # to remember a device whose own certificate the user went on to
        # Uploads choose their files in Kūhaku's own picker, not the system's file dialog.
        call("Page.setInterceptFileChooserDialog", {"enabled": True})
        self.color_scheme(tab)
        call("Runtime.runIfWaitingForDebugger")
        QTimer.singleShot(200, lambda: self.reach_world(tab))

    def reach_world(self, tab):
        """Mado's world in the page now, and the function its scripts post with."""
        if not tab.session or tab.id not in self.by_id:
            return

        def got(result, _error):
            cid = result.get("executionContextId")
            if not cid:
                return
            tab.world = cid
            self.cdp.call("Runtime.addBinding", {"name": "madoPost", "executionContextId": cid}, session=tab.session)
            if self.mode == "developer" and tab is self.current:
                self.sync_notes(tab)

        self.cdp.call(
            "Page.createIsolatedWorld",
            {"frameId": tab.id, "worldName": WORLD},
            session=tab.session,
            done=got,
        )

    def in_page(self, tab, code, world=False, done=None):
        params = {"expression": code, "returnByValue": True}
        if world:
            if not tab.world:
                return
            params["contextId"] = tab.world
        self.cdp.call(
            "Runtime.evaluate",
            params,
            session=tab.session,
            done=(lambda r, _e: done((r.get("result") or {}).get("value"))) if done else None,
        )

    def history(self, tab):
        def got(result, _error):
            entries, i = result.get("entries") or [], result.get("currentIndex", 0)
            tab.back, tab.forward = i > 0, i < len(entries) - 1
            if tab is self.current:
                self.push()

        self.cdp.call("Page.getNavigationHistory", {}, session=tab.session, done=got)

    def go_history(self, tab, step):
        def got(result, _error):
            entries, i = result.get("entries") or [], result.get("currentIndex", 0)
            if 0 <= i + step < len(entries):
                self.cdp.call("Page.navigateToHistoryEntry", {"entryId": entries[i + step]["id"]}, session=tab.session)

        self.cdp.call("Page.getNavigationHistory", {}, session=tab.session, done=got)

    def navigate(self, tab, url):
        tab.wanted = url
        self.cdp.call("Page.navigate", {"url": url}, session=tab.session)
        self.focus_page()

    def color_scheme(self, tab):
        if tab.session:
            self.cdp.call(
                "Emulation.setEmulatedMedia",
                {"features": [{"name": "prefers-color-scheme", "value": "dark" if self.night else "light"}]},
                session=tab.session,
            )

    # --- events -----------------------------------------------------------
    def on_event(self, method, p, session):
        try:
            self.dispatch(method, p, session)
        except Exception:
            report()

    def dispatch(self, method, p, session):
        if method == "Target.targetCreated":
            self.on_target_created(p.get("targetInfo") or {})
        elif method == "Target.attachedToTarget":
            self.on_attached(p)
        elif method == "Target.targetInfoChanged":
            info = p.get("targetInfo") or {}
            if info.get("targetId") in self.strays:
                self.adopt_stray(info["targetId"], info.get("url", ""))
                return
            tab = self.by_id.get(info.get("targetId", ""))
            if tab:
                was = tab.url
                tab.url, tab.title = info.get("url", tab.url), info.get("title", tab.title)
                if tab.url != was:
                    self.unfavourite_from(tab)
                self.changed_tabs() if tab.url != was else self.push()
        elif method in ("Target.targetDestroyed", "Target.detachedFromTarget"):
            tid = p.get("targetId") or ""
            if not tid and session == "" and p.get("sessionId") in self.by_session:
                tid = self.by_session[p["sessionId"]].id
            if tid:
                self.on_target_gone(tid)
        elif method.startswith("Browser.download"):
            self.on_download(method, p)
        else:
            tab = self.by_session.get(session)
            if tab:
                self.on_page_event(tab, method, p)

    def on_page_event(self, tab, method, p):
        if method == "Page.frameStartedLoading" and p.get("frameId") == tab.id:
            tab.loading, tab.progress = True, 0.1
            self.changed(tab)
        elif method == "Page.frameNavigated" and not (p.get("frame") or {}).get("parentId"):
            f = p["frame"]
            tab.url = f.get("url", "") + f.get("urlFragment", "")
            tab.world = 0
            tab.requests.clear()
            self.reach_world(tab)
            self.history(tab)
            self.changed(tab)
        elif method == "Page.navigatedWithinDocument" and p.get("frameId") == tab.id:
            tab.url = p.get("url", tab.url)
            self.unfavourite_from(tab)
            self.history(tab)
            self.changed(tab)
        elif method == "Page.domContentEventFired":
            tab.progress = max(tab.progress, 0.6)
            if tab is self.current and self.mode != "developer":
                self.measure()  # a slow page may take long to finish
            if not tab.world:
                self.reach_world(tab)
            self.changed(tab)
        elif method == "Page.frameStoppedLoading" and p.get("frameId") == tab.id:
            tab.loading, tab.progress = False, 1.0
            self.show_favourites(tab)
            self.history(tab)
            if not tab.world:
                self.reach_world(tab)
            self.changed(tab)
            if tab is self.current and self.mode != "developer":
                self.measure()
        elif method == "Security.visibleSecurityStateChanged":
            self.remember_device(tab, p.get("visibleSecurityState") or {})
        elif method == "Page.fileChooserOpened":
            self.choose_files(tab, p)
        elif method == "Runtime.bindingCalled" and p.get("name") == "madoPost":
            self.on_page_message(tab, p.get("payload", ""))
        elif method == "Network.requestWillBeSent":
            tab.requests[p.get("requestId")] = host((p.get("request") or {}).get("url", ""))
        elif method == "Network.loadingFailed" and "BLOCKED_BY_CLIENT" in p.get("errorText", ""):
            h = tab.requests.get(p.get("requestId"), "")
            if h:
                self.stopped[tab.key].setdefault(host(tab.url), {})[site(h)] = "tracker blocked"
                if tab is self.current:
                    self.push()

    def remember_device(self, tab, state):
        """The user went past Chromium's warning about a site's own certificate (a router, a camera):
        its key is kept, and from the next start Chromium trusts it without asking again."""
        cert = state.get("certificateSecurityState") or {}
        if not cert.get("certificateNetworkError") or tab.key != "normal":
            return
        from urllib.parse import urlsplit

        u = urlsplit(tab.url)
        h = u.hostname or ""
        if u.scheme != "https" or not h or h in load_json(browser_engine.TRUSTED):
            return

        def got(result, _error):
            names = result.get("tableNames") or []
            if not names:
                return
            pem = "-----BEGIN CERTIFICATE-----\n" + "\n".join(names[0][i : i + 64] for i in range(0, len(names[0]), 64))
            trusted = load_json(browser_engine.TRUSTED)
            trusted[h] = pem + "\n-----END CERTIFICATE-----\n"
            save_json(browser_engine.TRUSTED, trusted)

        self.cdp.call("Network.getCertificate", {"origin": f"https://{u.netloc}"}, session=tab.session, done=got)

    def choose_files(self, tab, p):
        """An upload on a web page: Kūhaku's picker (kuhaku-pick.py) chooses, the page gets the files."""
        from PyQt6.QtCore import QProcess
        from PyQt6.QtWidgets import QFileDialog

        from kuhaku_pick import pick_command

        node, single = p.get("backendNodeId"), p.get("mode") == "selectSingle"
        if node is None:
            return

        def give(files):
            self.cdp.call("DOM.setFileInputFiles", {"files": files, "backendNodeId": node}, session=tab.session)

        def described(result, _error):
            attrs = (result.get("node") or {}).get("attributes") or []
            pairs = dict(zip(attrs[::2], attrs[1::2], strict=False))
            accept = [a.strip() for a in pairs.get("accept", "").split(",") if a.strip()]
            args = pick_command(("Upload", "Upload"), single=single, accept=accept)
            if not args:
                pick = QFileDialog.getOpenFileName if single else QFileDialog.getOpenFileNames
                got = pick(None, "Upload", str(HOME))[0]
                give([got] if isinstance(got, str) and got else list(got or []))
                return
            proc = QProcess()
            self.picker = proc  # kept alive until it answers

            def done(*_):
                try:
                    files = json.loads(bytes(proc.readAllStandardOutput().data()).decode() or "[]")
                except ValueError:
                    report()
                    files = []
                give([str(f) for f in files if isinstance(f, str)])
                self.picker = None

            proc.finished.connect(done)
            proc.start(args[0], args[1:])

        self.cdp.call("DOM.describeNode", {"backendNodeId": node}, session=tab.session, done=described)

    def on_page_message(self, tab, payload):
        try:
            msg = json.loads(payload)
        except ValueError:
            return
        if msg.get("kind") == "visible":
            if msg.get("on") and tab.key == self.key() and tab in self.tabs and tab is not self.current:
                # Chromium put this tab in front itself (a link that opens a new tab, say).
                self.current = tab
                self.front[tab.key] = tab
                self.sync_notes(tab)
                self.push()
        elif msg.get("kind") == "note" and tab.key == "normal":
            try:
                self.on_note(tab, json.loads(msg.get("text", "{}")))
            except ValueError:
                pass

    def changed(self, tab):
        if tab is self.current:
            self.push()

    # --- windows ----------------------------------------------------------
    def find_windows(self):
        """Chromium's windows as they appear: the first holds the everyday tabs, the one asked
        for next the private ones, and one a page opened is that page's tab. Others (undocked
        tools) are left alone."""
        if not self.proc or self.proc.poll() is not None or self.resting:
            return  # (resting: what Chromium opens by itself stays covered, adopt_stray takes its page in)
        try:
            wins = self.x.windows_of(self.proc.pid)
        except Exception:
            report()
            return
        ours = self.our_windows()
        self.known_xids &= ours | set(wins)  # X gives the number of a closed window out again
        self.loose &= set(wins)
        lost = not self.windows["normal"] and not self.window_coming and not self.expect_private
        if lost and self.in_window("normal"):
            # The tabs' window went but tabs are left: the window they are in is Mado's now.
            self.known_xids &= ours
        for w in wins:
            if w in self.known_xids:
                continue
            self.known_xids.add(w)
            tabbed = self.x.role(w) != "pop-up"
            if tabbed and not self.windows["normal"]:
                self.take_window(w, "normal")
            # A busy computer (just after logging in) can take a while to show the window.
            elif (
                tabbed
                and self.expect_private
                and not self.windows["private"]
                and time.monotonic() - self.expect_private < 30
            ):
                self.expect_private = 0.0
                self.take_window(w, "private")
            else:
                self.loose.add(w)
                # Nobody's after a while (developer tools in a window of their own): shown as it is.
                QTimer.singleShot(5000 if tabbed else 700, lambda w=w: self.let_be(w))
        self.match_popups()
        # Looked for often only while a window is awaited; once found, now and then (LESSONS.md, 1).
        waiting = not self.windows["normal"] or (self.expect_private and time.monotonic() - self.expect_private < 30)
        self.look_for_windows(fast=bool(waiting))
        # The bar can fail to come up (a restart, the window manager missing a beat): then the
        # page shows with Chromium's toolbar half under Kūhaku's row and no address bar at all.
        # Whatever the cause, a shown window without its bar gets the bar back here.
        w = self.front_window()
        if w and not self.fullscreen and not self.resting and not self.quitting and not self.bar.isVisible():
            self.agree_soon()

    def our_windows(self):
        """Mado's windows: of the everyday and the private tabs, and of pages with their own."""
        popups = {t.xid for t in self.by_id.values() if t.xid}
        return {w for w in self.windows.values() if w} | popups

    def front_window(self):
        """The X window of the tab in front."""
        t = self.current
        return t.xid if t and t.xid else self.windows.get(self.key()) or 0

    def front_top(self):
        t = self.current
        return t.top if t and t.xid else self.ui_top

    def meet(self, w):
        """A new window, not on the screen yet: if it is Chromium's, it shows nothing until Mado
        has put it in its place."""
        if w not in self.newborn:
            return
        pid = self.x.pid(w)
        if pid and self.proc and pid != self.proc.pid:
            self.newborn.discard(w)
            self.x.hear_names(w, False)
        elif pid and self.x.role(w) in ("browser", "pop-up"):
            self.newborn.discard(w)
            self.x.hear_names(w, False)
            self.x.cover(w)  # Chromium undoes this as it sizes the window; the veil stays
            self.x.veil(w, True)

    def let_be(self, w):
        if w in self.loose:
            self.loose.discard(w)
            self.x.whole(w)
            self.x.veil(w, False)

    def match_popups(self):
        """A window a page opened and its page are told of separately: put together here."""
        for tab in [t for t in self.by_id.values() if t.popup and not t.xid]:
            w = next((w for w in sorted(self.loose) if self.x.role(w) == "pop-up"), 0)
            if not w:
                return
            self.loose.discard(w)
            tab.xid = w
            self.dress(w)
            if tab is self.current:
                self.show_window()
            else:
                self.x.unmap(w)

    def agree_soon(self):
        self.agree_timer.start(300)

    def agree(self):
        """The bar and its page are on the screen together or not at all. Two windows can part
        (the page closed, sent behind the home screen, or gone in a way Mado did not foresee),
        and a bar left alone lies over everything and cannot be closed."""
        if self.quitting or self.fullscreen:
            return
        w = self.front_window()
        coming = self.window_coming or (self.expect_private and time.monotonic() - self.expect_private < 10)
        if coming and not w and not self.resting:
            self.agree_timer.start(1000)  # its window is on the way
            return
        page = bool(w) and not self.resting and self.x.shown(w)
        bar = self.bar.isVisible() and self.x.shown(int(self.bar.winId()))
        if bar and not page:
            kuhaku_log.note("Mado's bar was left without its page: hidden")
            self.bar_parent = 0
            self.bar.hide()
            if self.pane:
                self.pane.hide()
        elif page and not bar:
            kuhaku_log.note("Mado's bar was missing: shown again")
            self.bar_parent = 0
            self.follow(w)
            self.place()
            if self.pane and self.picking:
                self.pane.show()

    def look_for_windows(self, fast=True):
        want = 200 if fast else 3000
        if self.window_timer.interval() != want:
            self.window_timer.setInterval(want)

    def take_window(self, w, key):
        if key == "normal":
            self.window_coming = False
        self.dress(w)
        self.windows[key] = w
        if w == self.front_window():
            self.show_window()
        else:
            self.x.unmap(w)

    def dress(self, w):
        """Chromium's window becomes Mado's: its name, its keys, no frame."""
        x = self.x
        x.no_decorations(w)
        x.set_class(w, "browser.py", "browser.py")
        x.watch(w)
        for (name, mods), _what in GRABS.items():
            x.grab(w, name, mods)

    def show_window(self):
        """The window of the tab in front, and none of Mado's others."""
        w = self.front_window()
        if not w:
            return
        self.shown = w
        self.x.map(w)
        self.place()
        QTimer.singleShot(150, self.place)  # once the window manager has it again
        QTimer.singleShot(120, lambda: self.unveil(w))  # by then it is in its place
        self.follow(w)
        self.measure()
        # Closed in that moment: it stays closed (raise_ would open it again).
        QTimer.singleShot(200, lambda: None if self.resting else self.raise_())

    def unveil(self, w):
        """The window is in its place: it is seen now, and the one before it goes only then."""
        self.x.veil(w, False)
        if w == self.front_window():
            for other in self.our_windows() - {w}:
                QTimer.singleShot(50, lambda o=other: None if o == self.front_window() else self.x.unmap(o))

    def follow(self, w):
        """The bar rides on Chromium's window: transient for it, so they stack as one."""
        if self.fullscreen:
            return
        bar = int(self.bar.winId())
        if self.bar_parent != w or not self.bar.isVisible():
            # Qt clears the transient hint when it shows the window, and the window manager
            # reads it only when a window appears: so the bar is shown, then shown again by X.
            self.bar_parent = w
            self.bar.show()

            def ride():
                if self.bar_parent != w or not self.bar.isVisible():
                    return
                self.x.unmap(bar)
                self.x.set_transient(bar, w)
                # Its own class, so lists of open apps never count Mado twice (Chromium's window is Mado).
                self.x.set_class(bar, "mado-bar", "Mado-bar")
                self.x.map(bar)
                self.x.client_message(
                    bar,
                    "_NET_WM_STATE",
                    1,
                    self.x.atom("_NET_WM_STATE_SKIP_TASKBAR"),
                    self.x.atom("_NET_WM_STATE_SKIP_PAGER"),
                    1,
                )
                self.place_bar()

            QTimer.singleShot(80, ride)
        self.place_bar()

    def spot(self):
        """Where the window in front belongs: Chromium's own top above the page's, under the bar."""
        a, top = self.area(), self.front_top()
        pane = PANE_WIDTH if self.picking and self.mode == "developer" else 0
        return a.x(), a.y() + self.bar_h - top, a.width() - pane, a.height() - self.bar_h + top

    def settle(self):
        """Chromium or the window manager moved the window: back to its place (a few times at
        most, so two programs never push it to and fro)."""
        w = self.front_window()
        if not w or self.fullscreen or self.resting or self.x.fullscreen(w) or not self.x.shown(w):
            return
        if self.x.place_of(w) in (None, self.spot()):
            return
        now = time.monotonic()
        if now - self.settled[0] > 10:
            self.settled = [now, 0]
        self.settled[1] += 1
        if self.settled[1] <= 5:
            self.place()

    def clip(self, w):
        """Chromium's own tabs and toolbar cut off the window itself (Chromium undoes it when its
        size changes, so it is done again on every change)."""
        if not w or w not in self.our_windows() or self.fullscreen or self.x.fullscreen(w):
            return
        popup = next((t for t in self.by_id.values() if t.xid == w), None)
        self.x.clip_top(w, popup.top if popup else self.ui_top)

    def place(self):
        w = self.front_window()
        a = self.area()
        if w and not self.fullscreen:
            self.x.unmaximize(w)
            self.x.move_resize(w, *self.spot())
            self.clip(w)
        self.place_bar()
        if self.pane and self.pane.isVisible():
            self.pane.setGeometry(
                a.x() + a.width() - PANE_WIDTH, a.y() + self.bar_h, PANE_WIDTH, a.height() - self.bar_h
            )

    def place_bar(self):
        a = self.area()
        self.bar.setGeometry(a.x(), a.y(), a.width(), self.bar_h)

    def measure(self):
        """How tall Chromium's own top is (tab strip and toolbar), so exactly the page shows."""
        tab = self.current
        if not tab or not tab.session:
            return

        w = self.front_window()
        if not w or self.fullscreen:
            return

        def got(inner):
            # The X window's real height, not Chromium's outerHeight: that one can be off by the
            # height of Kūhaku's top row, and then Chromium's toolbar shows under Mado's bar.
            outer = self.x.height(w)
            if not isinstance(inner, (int, float)) or not outer or w != self.front_window() or self.fullscreen:
                return
            v = outer - int(inner)
            if tab.xid:
                if 0 <= v <= 200 and v != tab.top:
                    tab.top = v
                    self.place()
            elif 40 <= v <= 200 and v != self.ui_top:
                self.ui_top = v
                self.place()

        self.in_page(tab, "innerHeight", done=got)

    def focus_page(self):
        w = self.front_window()
        if w:
            self.x.activate(w)

    def on_x(self, *_):
        try:
            events = self.x.events()
        except Exception:
            report()
            return
        for ev in events:
            t = ev.type
            if t == browser_x.KEY_PRESS:
                name = self.x.keysym_name(ev.key.keycode, ev.key.state)
                mods = ev.key.state & (C | S | A)
                what = GRABS.get((name, mods)) or GRABS.get((name.lower(), mods))
                if what:
                    QTimer.singleShot(0, lambda w=what: self.do(w))
            elif t == browser_x.PROPERTY_NOTIFY and ev.prop.atom == self.x.atom("_NET_WM_STATE"):
                if ev.prop.window == self.front_window():
                    QTimer.singleShot(0, self.check_fullscreen)
            elif t == browser_x.PROPERTY_NOTIFY and ev.prop.window == self.x.root:
                if ev.prop.atom == self.x.atom("_NET_CLIENT_LIST"):
                    for w in self.newborn:
                        self.x.hear_names(w, False)  # shown, and never said it was Chromium's
                    self.newborn.clear()
                    self.find_windows()
            elif t == browser_x.PROPERTY_NOTIFY and ev.prop.window in self.newborn:
                self.meet(ev.prop.window)
            elif t == browser_x.CREATE_NOTIFY:
                if not ev.create.override_redirect:
                    self.newborn.add(ev.create.window)
                    self.x.hear_names(ev.create.window)
                    self.meet(ev.create.window)
            elif ev.any.window == self.x.root:
                continue  # some other program's window moved, came or went
            elif t in (browser_x.CONFIGURE_NOTIFY, self.x.shape_notify):
                self.clip(ev.any.window)
                if t == browser_x.CONFIGURE_NOTIFY and ev.any.window == self.front_window():
                    self.settle_timer.start(60)
            elif t in (browser_x.MAP_NOTIFY, browser_x.UNMAP_NOTIFY):
                self.agree_soon()
            elif t == browser_x.DESTROY_NOTIFY:
                self.agree_soon()
                for k in ("normal", "private"):
                    if self.windows[k] == ev.any.window:
                        self.windows[k] = 0
                        self.known_xids.discard(ev.any.window)
                        self.look_for_windows()

    def check_fullscreen(self):
        w = self.front_window()
        fs = bool(w) and self.x.fullscreen(w)
        if fs == self.fullscreen:
            return
        self.fullscreen = fs
        if fs:
            self.x.whole(w)
            self.bar.hide()
            if self.pane:
                self.pane.hide()
        else:
            self.bar_parent = 0
            self.follow(w)
            if self.pane and self.picking:
                self.pane.show()
            QTimer.singleShot(100, self.place)

    def do(self, what):
        """One of Mado's keys, pressed on the page or on the bar."""
        actions: dict[str, Callable] = {
            "address": self.edit_address,
            "newTab": self.new_tab,
            "closeTab": self.close_tab,
            "closeOthers": self.close_others,
            "quit": self.rest,
            "private": lambda: self.set_mode("normal" if self.mode == "private" else "private"),
            "next": lambda: self.step(1),
            "previous": lambda: self.step(-1),
            "favourite": self.toggle_favourite,
            "developer": self.toggle_developer,
            "comments": lambda: self.set_picking(not self.picking),
            "nothing": lambda: None,
        }
        if what.startswith("tab") and what[3:].isdigit():
            i = int(what[3:])
            if self.tabs:
                self.switch(self.tabs[-1 if i == 9 else min(i, len(self.tabs)) - 1])
            return
        fn = actions.get(what)
        if fn:
            fn()

    # --- the bar ----------------------------------------------------------
    def build_bar(self):
        b = self.bar = QWebEngineView()
        b.setWindowTitle("Mado")
        b.setWindowIcon(QIcon.fromTheme("mado"))
        b.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        page = QWebEnginePage(QWebEngineProfile(self.app), b)  # the bar keeps nothing
        page.setBackgroundColor(self.bg())
        b.setPage(page)
        b.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.bridge = Bridge(self)
        self.channel = QWebChannel(page)
        self.channel.registerObject("chrome", self.bridge)
        page.setWebChannel(self.channel)
        f = QFile(":/qtwebchannel/qwebchannel.js")
        f.open(QIODevice.OpenModeFlag.ReadOnly)
        s = QWebEngineScript()
        s.setSourceCode(bytes(f.readAll()).decode() + BRIDGE_SCRIPT)
        s.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        s.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        page.scripts().insert(s)
        page.loadFinished.connect(lambda _ok: self.push())
        self.load_bar()
        b.winId()  # its X window now, so it can be made to ride on Chromium's before it shows
        keys: dict[str, Callable] = {
            "Ctrl+L": self.edit_address,
            "Ctrl+D": self.toggle_favourite,
            "Ctrl+T": self.new_tab,
            "Ctrl+W": self.close_tab,
            "Ctrl+Shift+W": self.close_others,
            "Ctrl+Q": self.rest,
            "Ctrl+Tab": lambda: self.step(1),
            "Ctrl+PgDown": lambda: self.step(1),
            "Ctrl+Shift+Tab": lambda: self.step(-1),
            "Ctrl+PgUp": lambda: self.step(-1),
            "Ctrl+R": lambda: self.current and self.cdp.call("Page.reload", {}, session=self.current.session),
            "F5": lambda: self.current and self.cdp.call("Page.reload", {}, session=self.current.session),
            "Alt+Left": lambda: self.current and self.go_history(self.current, -1),
            "Alt+Right": lambda: self.current and self.go_history(self.current, 1),
            "Ctrl+Shift+N": lambda: self.set_mode("normal" if self.mode == "private" else "private"),
            "F12": self.toggle_developer,
            "Ctrl+Shift+I": self.toggle_developer,
            "Ctrl+Alt+C": lambda: self.set_picking(not self.picking),
        }
        self.shortcuts = []
        for k, fn in keys.items():
            sc = QShortcut(QKeySequence(k), b)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(fn)
            self.shortcuts.append(sc)

    def load_bar(self):
        self.bar.load(QUrl((HERE / "browser.html").as_uri() + f"?theme={'night' if self.night else 'day'}"))

    def js(self, code):
        self.bar.page().runJavaScript(code)

    def edit_address(self):
        bar = int(self.bar.winId())
        if not self.bar.isVisible():
            return
        self.x.activate(bar)
        self.bar.activateWindow()
        self.bar.setFocus()
        self.js("window.editAddress && editAddress()")

    def ask_address(self):
        """A new tab waits with the caret in the address line at the top, not in the middle."""
        if self.blank(self.current):
            self.edit_address()

    def push(self):
        v = self.current
        if not v:
            return
        uri = v.url or v.wanted
        if self.blank(v):
            uri = NEWTAB

        def title(t):
            u = (t.url or t.wanted).split("#")[0]
            if u in ("", NEWTAB, "about:blank"):
                return "New tab"
            return t.title if t.title and t.title != u else host(u) or "New tab"

        state = {
            "url": "" if uri == NEWTAB else uri,
            "title": v.title or "",
            "loading": v.loading,
            "progress": v.progress,
            "back": v.back,
            "forward": v.forward,
            "favourite": any(f["url"] == uri for f in self.favourites()),
            "tabs": [{"title": title(t), "active": t is v, "loading": t.loading} for t in self.tabs],
            "download": self.download_note,
            "downloaded": self.downloaded,
            "going": list(self.going.values()),
            "ask": None,
            "mode": self.mode,
            "privateTabs": len(self.sets["private"]),
        }
        if self.mode == "private":
            seen = self.stopped["private"].get(host(uri), {})
            self.stopped_seen = len(seen)
            state["stopped"] = [{"host": h, "how": how} for h, how in sorted(seen.items())]
        if self.mode == "developer":
            state["devices"] = [
                {
                    "name": n,
                    "kind": "full" if not d else "laptop" if not d[3] else "tablet" if "iPad" in n else "phone",
                    "size": f"{d[0]} × {d[1]}" if d else "",
                }
                for n, d in DEVICES.items()
            ]
            state["device"] = self.device
            state["tools"] = self.tools_open
            state["picking"] = self.picking
            state["notes"] = len(self.notes.open_on_site(uri))
            d = DEVICES.get(self.device)
            state["size"] = f"{d[0]} × {d[1]}" if d else ""
        self.js(f"window.update && update({json.dumps(state)})")
        self.push_pane()

    def warm_up(self, text):
        """An address being typed: its name is looked up now, so Enter goes straight to the site
        (the computer's resolver keeps the answer for Chromium, as its own address bar does)."""
        host = host_to_warm(text)
        if self.mode == "private" or not host or host == self.warmed:
            return
        self.warmed = host

        def look():
            try:
                socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            except OSError:
                pass  # no such name (yet): typing goes on

        threading.Thread(target=look, daemon=True).start()

    def on_chrome(self, text):
        try:
            msg = json.loads(text)
        except Exception:
            report()
            return
        kind, v = msg.get("type"), self.current
        if kind == "go":
            url = to_url(msg.get("text", ""))
            if url and v:
                self.navigate(v, url)
        elif kind == "typing":
            self.warm_up(msg.get("text", ""))
        elif kind == "back" and v:
            self.go_history(v, -1)
        elif kind == "forward" and v:
            self.go_history(v, 1)
        elif kind == "favourite":
            self.toggle_favourite()
        elif kind == "reload" and v:
            self.cdp.call("Page.stopLoading" if v.loading else "Page.reload", {}, session=v.session)
        elif kind == "tab":
            i = msg.get("index", 0)
            if 0 <= i < len(self.tabs):
                self.switch(self.tabs[i])
                self.focus_page()
        elif kind == "closeTab":
            i = msg.get("index")
            self.close_tab(self.tabs[i] if i is not None and 0 <= i < len(self.tabs) else None)
        elif kind == "newTab":
            self.new_tab()
        elif kind == "closeOthers":
            self.close_others()
        elif kind == "mode":
            self.set_mode(msg.get("mode", "normal"))
        elif kind == "device":
            self.set_device(msg.get("name", ""))
        elif kind == "tools":
            self.set_tools(not self.tools_open)
        elif kind == "pick":
            self.set_picking(not self.picking)
        elif kind == "find" and v:
            self.find(v, msg.get("text", ""), bool(msg.get("backwards")))
        elif kind == "doneEditing":
            if v and not self.blank(v):
                self.focus_page()
        elif kind == "height":
            h = int(msg.get("value", CHROME_HEIGHT))
            if h != self.bar_h:
                self.bar_h = h
                self.place()
        elif kind == "minimize":
            w = self.front_window()
            if w:
                self.x.iconify(w)
        elif kind == "quit":
            self.rest()
        elif kind == "openDownloads" or kind == "showDownload":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(browser_engine.DOWNLOADS)))
        elif kind == "openDownload":
            f = download_file(browser_engine.DOWNLOADS, msg.get("name", ""))
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(f if f else browser_engine.DOWNLOADS)))
        elif kind == "downloads":
            self.js(f"window.showDownloads && showDownloads({json.dumps(recent_downloads(browser_engine.DOWNLOADS))})")

    def find(self, tab, text, backwards):
        """The bar's find (Ctrl+F on the bar); on the page, Chromium's own find bar does it."""
        if not text:
            self.in_page(tab, "getSelection().removeAllRanges(), 0")
            return
        t = json.dumps(text)
        code = (
            f"(() => {{ const t = {t}; window.find(t, false, {json.dumps(backwards)}, true);"
            " const all = (document.body && document.body.innerText || '').toLowerCase();"
            " let n = 0, i = 0; const s = t.toLowerCase();"
            " while ((i = all.indexOf(s, i)) !== -1) { n++; i += s.length; } return n; })()"
        )
        self.in_page(tab, code, done=lambda n: self.js(f"window.found && found({int(n or 0)})"))

    # --- favourites and the new tab page ----------------------------------
    def favourites(self):
        sites = load_json(FAVOURITES).get("sites", [])
        return [f for f in sites if isinstance(f, dict) and f.get("url")]

    def set_favourites(self, sites):
        save_json(FAVOURITES, {"sites": sites})
        for t in self.sets["normal"] + self.sets["private"]:
            self.show_favourites(t)
        self.push()

    def toggle_favourite(self):
        v = self.current
        if not v or self.blank(v):
            return
        url, sites = v.url, self.favourites()
        if any(f["url"] == url for f in sites):
            sites = [f for f in sites if f["url"] != url]
        else:
            title = v.title if v.title and v.title != url else host(url) or url
            sites.append({"url": url, "title": title})
        self.set_favourites(sites)

    def show_favourites(self, tab):
        if self.blank(tab) and tab.session:
            self.in_page(tab, f"window.favourites && favourites({json.dumps(self.favourites())}), 0")
            if tab is self.current:
                QTimer.singleShot(100, self.ask_address)

    def unfavourite_from(self, tab):
        """The new tab page asks to forget a favourite by setting its fragment: #forget=<url>."""
        url = tab.url
        if not url.startswith(NEWTAB + "#forget="):
            return
        from urllib.parse import unquote

        gone = unquote(url.split("#forget=", 1)[1])
        self.set_favourites([f for f in self.favourites() if f["url"] != gone])

    # --- modes ------------------------------------------------------------
    def set_mode(self, mode, first=None):
        if mode not in ("normal", "private", "developer") or mode == self.mode:
            return
        old = self.key()
        if self.mode == "developer":
            self.developer(False)
        self.mode = mode
        new = self.key()
        if new != old:
            self.tabs = self.sets[new]
            if self.tabs:
                f = self.front.get(new)
                self.switch(f if f in self.tabs else self.tabs[-1])
            else:
                self.current = None  # (the old window stays until the new one is there)
                self.create(first or NEWTAB, new, focus=True)
        if mode == "developer":
            self.developer(True)
        self.sync_notes()
        self.push()

    def toggle_developer(self):
        self.set_mode("normal" if self.mode == "developer" else "developer")

    def developer(self, on):
        if on:
            if self.tools_open and self.current and not self.current.tools:
                self.toggle_tools_of(self.current)
            self.emulate()
        else:
            self.set_picking(False, push=False)
            self.end_emulation()
            # Chromium's tools close with developer mode.
            self.cdp.call("Target.getTargets", {}, done=self.close_tools)
            for t in self.sets["normal"]:
                t.tools = False

    def close_tools(self, result, _error):
        for t in result.get("targetInfos", []):
            if t.get("url", "").startswith("devtools://"):
                self.cdp.call("Target.closeTarget", {"targetId": t["targetId"]})

    def set_tools(self, on):
        """Developer tools shown or folded away, for the tab in front."""
        self.tools_open = bool(on)
        tab = self.current
        if self.mode == "developer" and tab and tab.tools != self.tools_open:
            self.toggle_tools_of(tab)
        self.push()

    def toggle_tools_of(self, tab: Tab | None):
        """Chromium's developer tools open from its own key (F12) only: Mado lets that key
        through once, on the tab in front."""
        if tab is None or tab is not self.current:
            return
        w = self.front_window()
        if not w:
            return
        tab.tools = not tab.tools
        x = self.x
        code = browser_x.X.XKeysymToKeycode(x.dpy, browser_x.X.XStringToKeysym(b"F12"))
        for extra in (0, browser_x.LOCK, browser_x.MOD2, browser_x.LOCK | browser_x.MOD2):
            browser_x.X.XUngrabKey(x.dpy, code, extra, w)
        x.activate(w)

        def press():
            try:
                import kuhaku_x11

                kuhaku_x11.press(x.dpy, "F12")
            except Exception:
                report()
            QTimer.singleShot(300, lambda: x.grab(w, "F12", 0))

        QTimer.singleShot(150, press)

    # --- devices ----------------------------------------------------------
    def set_device(self, name):
        if name in DEVICES:
            self.device = name
            if self.mode == "developer":
                self.emulate(reload=True)
            self.push()

    def emulate(self, reload=False):
        """Render the tab in front as the chosen device: its size, pixel ratio, touch and user agent."""
        tab = self.current
        self.end_emulation()
        d = DEVICES.get(self.device)
        if not d or not tab or self.mode != "developer":
            return
        call = lambda m, **p: self.cdp.call(m, p, session=tab.session)
        call(
            "Emulation.setDeviceMetricsOverride",
            width=d[0],
            height=d[1],
            deviceScaleFactor=d[2],
            mobile=d[3],
            screenWidth=d[0],
            screenHeight=d[1],
        )
        if d[4]:
            call(
                "Emulation.setUserAgentOverride",
                userAgent=d[4],
                platform="iPhone" if "iPhone" in d[4] else "iPad" if "iPad" in d[4] else "Linux armv8l",
            )
        call("Emulation.setTouchEmulationEnabled", enabled=d[3], maxTouchPoints=5)
        call("Emulation.setEmitTouchEventsForMouse", enabled=d[3], configuration="mobile")
        self.emulated = tab
        if reload:
            QTimer.singleShot(300, lambda: self.cdp.call("Page.reload", {}, session=tab.session))

    def end_emulation(self):
        tab, self.emulated = self.emulated, None
        if not tab or not tab.session:
            return
        call = lambda m, **p: self.cdp.call(m, p, session=tab.session)
        call("Emulation.clearDeviceMetricsOverride")
        call("Emulation.setUserAgentOverride", userAgent="")
        call("Emulation.setTouchEmulationEnabled", enabled=False)
        call("Emulation.setEmitTouchEventsForMouse", enabled=False)

    # --- comments ---------------------------------------------------------
    def set_picking(self, on, push=True):
        """The comments pane opens beside the page (and clicks on the page comment), or closes."""
        on = bool(on) and self.mode == "developer"
        self.picking = on
        if on and not self.pane:
            self.build_pane()
        if self.pane:
            if on:
                w = self.front_window()
                if w:
                    self.x.set_transient(int(self.pane.winId()), w)
                self.pane.show()
            else:
                self.pane.hide()
        self.place()
        self.sync_notes()
        if push:
            self.push()

    def build_pane(self):
        p = self.pane = QWebEngineView()
        p.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        page = QWebEnginePage(QWebEngineProfile(self.app), p)
        page.setBackgroundColor(self.bg())
        p.setPage(page)
        p.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.pane_bridge = Bridge(self, self.on_pane)
        ch = QWebChannel(page)
        ch.registerObject("chrome", self.pane_bridge)
        page.setWebChannel(ch)
        self.pane_channel = ch
        f = QFile(":/qtwebchannel/qwebchannel.js")
        f.open(QIODevice.OpenModeFlag.ReadOnly)
        s = QWebEngineScript()
        s.setSourceCode(bytes(f.readAll()).decode() + BRIDGE_SCRIPT)
        s.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        s.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        page.scripts().insert(s)
        page.loadFinished.connect(lambda _ok: self.push_pane())
        self.load_pane()
        p.winId()

    def load_pane(self):
        if self.pane:
            self.pane.load(QUrl(PANE + f"?theme={'night' if self.night else 'day'}"))

    def push_pane(self):
        v = self.current
        if not self.pane or not self.picking or not v:
            return
        here = browser_notes.page_key(v.url)
        where = browser_notes.site_of(v.url)
        notes = [
            {
                "id": n["id"],
                "num": i,
                "text": n.get("text", ""),
                "element": (n.get("element") or {}).get("tag", ""),
                "here": n.get("page") == here,
                "path": n.get("page", ""),
                "sent": bool(n.get("job")),
            }
            for i, n in enumerate(self.notes.open_on_site(v.url), 1)
        ]
        state = {"site": where, "notes": notes, "job": self.jobs.get(where)}
        self.pane.page().runJavaScript(f"window.update && update({json.dumps(state)})")

    def on_pane(self, text):
        try:
            msg = json.loads(text)
        except Exception:
            report()
            return
        kind, v = msg.get("type"), self.current
        if kind == "close":
            self.set_picking(False)
        elif kind == "add" and v and msg.get("text"):
            self.notes.add({"text": msg["text"], "url": v.url, "title": v.title}, self.device)
        elif kind == "delete":
            self.notes.delete(msg.get("id"))
        elif kind == "reveal" and v:
            n = next((n for n in self.notes.notes if n["id"] == msg.get("id")), None)
            if n and n.get("page") != browser_notes.page_key(v.url):
                self.navigate(v, n.get("url") or n.get("page"))
            elif n:
                self.in_page(v, f"window.madoNotes && madoNotes.reveal({json.dumps(n['id'])})", world=True)
                self.focus_page()
        elif kind == "go":
            self.hand_off(str(msg.get("how", ""))[:2000])
        elif kind == "more":
            j = self.jobs.get(browser_notes.site_of(v.url)) if v else None
            if j:
                browser_notes.continue_home(j.get("session", ""))
        elif kind == "clearJob" and v:
            self.jobs.pop(browser_notes.site_of(v.url), None)
        self.sync_notes()
        self.push()

    def sync_notes(self, tab=None):
        """Tell a page (the one in front) its open notes, and whether it is being commented on."""
        v = tab or self.current
        if not v or v.key != "normal" or not v.world:
            return
        dev = self.mode == "developer" and v is self.current
        here = browser_notes.page_key(v.url)
        notes = [
            {"id": n["id"], "num": i, "text": n.get("text", ""), "element": n.get("element", {})}
            for i, n in enumerate(self.notes.open_on_site(v.url), 1)
            if n.get("page") == here
        ]
        state = {
            "on": dev,
            "picking": dev and self.picking,
            "night": self.night,
            "notes": notes if dev and self.picking else [],
        }
        self.in_page(v, f"window.madoNotes && madoNotes.set({json.dumps(state)})", world=True)

    def on_note(self, tab, msg):
        kind = msg.get("type")
        if kind == "ready":
            if tab is self.current and self.mode == "developer":
                self.sync_notes(tab)
            return
        if kind == "pick":
            self.set_picking(bool(msg.get("on")))
            return
        if kind == "save" and msg.get("text"):
            n = self.notes.add(msg, self.device)
            QTimer.singleShot(90, lambda: self.shoot(tab, n, msg.get("rect"), msg.get("scroll")))
            return
        if kind == "edit":
            self.notes.change(msg.get("id"), text=str(msg.get("text", ""))[:4000])
        elif kind == "done":
            self.notes.change(msg.get("id"), status="done", reply="Done by hand.")
        elif kind == "delete":
            self.notes.delete(msg.get("id"))
        self.sync_notes(tab)
        self.push()

    def shoot(self, tab, note, rect, scroll):
        """A picture of the spot, outline and all, for Claude to look at."""

        def got(result, _error):
            try:
                data = result.get("data")
                if data:
                    browser_notes.SHOTS.mkdir(parents=True, exist_ok=True)
                    path = browser_notes.SHOTS / f"{note['id']}.png"
                    path.write_bytes(base64.b64decode(data))
                    self.notes.change(note["id"], shot=str(path))
            except Exception:
                report()
            self.in_page(tab, "window.madoNotes && madoNotes.saved()", world=True)
            self.sync_notes(tab)
            self.push()

        params: dict = {"format": "png"}
        if rect and len(rect) == 4 and rect[2] > 8 and rect[3] > 8:
            sx, sy = (scroll or [0, 0])[:2]
            pad = 40
            params["clip"] = {
                "x": max(0, rect[0] - pad + sx),
                "y": max(0, rect[1] - pad + sy),
                "width": rect[2] + 2 * pad,
                "height": rect[3] + 2 * pad,
                "scale": 1,
            }
        self.cdp.call("Page.captureScreenshot", params, session=tab.session, done=got)

    def hand_off(self, how=""):
        """The site's open comments go to Claude at once, as a quiet job on the home screen."""
        v = self.current
        if not v:
            return
        where = browser_notes.site_of(v.url)
        notes = [n for n in self.notes.open_on_site(v.url) if not n.get("job")]
        if not notes:
            return
        origin = "mado:" + os.urandom(5).hex()
        if browser_notes.send_home(browser_notes.hand_off_text(notes, v.url, how), origin):
            for n in notes:
                n["job"] = origin
            self.notes.save()
            self.jobs[where] = {"origin": origin, "status": "sending"}
        else:
            self.jobs[where] = {"origin": "", "status": "failed", "answer": "Kūhaku is not listening."}

    def watch_notes(self):
        changed = self.notes.fresh()
        for j in self.jobs.values():
            if j.get("status") not in ("sending", "queued", "running"):
                continue
            got = browser_notes.job(j["origin"])
            if not got or got["status"] == j.get("status"):
                continue
            j.update(got)
            changed = True
            if got["status"] == "idle":
                for n in self.notes.notes:
                    if n.get("job") == j["origin"] and n.get("status") == "open":
                        n.pop("job")
                self.notes.save()
        if changed and self.mode == "developer":
            self.sync_notes()
            self.push()

    # --- downloads --------------------------------------------------------
    def on_download(self, method, p):
        if method == "Browser.downloadWillBegin":
            guid = p.get("guid", "")
            self.downloads[guid] = p.get("suggestedFilename") or "download"
            self.download_note = {"name": self.downloads[guid], "progress": 0}
            self.going[guid] = {"name": self.downloads[guid], "progress": 0}
        elif method == "Browser.downloadProgress":
            guid = p.get("guid", "")
            name = self.downloads.get(guid, "download")
            state = p.get("state")
            if state == "completed":
                # Chromium names the file itself when one of that name is there ("x (1).pdf").
                if p.get("filePath"):
                    name = Path(p["filePath"]).name
                self.going.pop(guid, None)
                self.downloaded += 1
                self.download_note = {"name": name, "done": True}
                QTimer.singleShot(12000, lambda n=self.download_note: self.clear_download(n))
            elif state == "canceled":
                self.going.pop(guid, None)
                self.download_note = None
            else:
                total = p.get("totalBytes") or 0
                frac = (p.get("receivedBytes", 0) / total) if total > 0 else 0
                self.download_note = {"name": name, "progress": frac}
                self.going[guid] = {"name": name, "progress": frac}
        self.push()

    def clear_download(self, note=None):
        if note is not None and self.download_note is not note:
            return  # a newer download's note stays
        self.download_note = None
        self.push()

    # --- theme ------------------------------------------------------------
    def follow_theme(self):
        """Day and night follow Kūhaku while Mado is open, pages included."""
        night = theme() == "night"
        if night == self.night:
            return
        self.night = night
        self.bar.page().setBackgroundColor(self.bg())
        self.load_bar()
        self.load_pane()
        for t in self.sets["normal"] + self.sets["private"]:
            self.color_scheme(t)

    # --- opening, saving, quitting ----------------------------------------
    def open(self, urls, private=False):
        # Links from other apps open with the everyday tabs, never in private ones.
        if self.resting:
            self.come_back([u for u in urls if u] if not private else [])
            if not private:
                return
        if not self.ready:
            self.pending += [(u, private) for u in urls] or [("", private)]
            return
        key = "private" if private else "normal"
        urls = [u for u in urls if u]
        if private and self.mode != "private":
            # The first address becomes the first private tab (no empty tab before it).
            fresh = not self.sets["private"]
            self.set_mode("private", first=urls[0] if fresh and urls else None)
            if fresh:
                urls = urls[1:]
        elif not private and self.mode == "private":
            self.set_mode("normal")
        for u in urls:
            if u:
                self.create(u, key, focus=True, after=self.front.get(key))
        self.raise_()

    def raise_(self):
        """Mado in front: also over the home screen (where links from Kūhaku are often clicked);
        a private window still on its way is brought forward when it comes (take_window)."""
        if self.resting:
            self.come_back([])
            return
        w = self.front_window()
        if w:
            self.x.map(w)
            self.x.activate(w)
            # The window manager's own way too: it also leaves "show the home screen".
            QTimer.singleShot(250, lambda: subprocess.Popen(["wmctrl", "-i", "-a", hex(w)], stderr=subprocess.DEVNULL))

    # --- resting: closed, kept warm ---------------------------------------
    def rest(self, closed=False, save=True):
        """Mado closes as the user sees it: its tabs are saved and closed, its windows go, but
        Chromium and Mado keep running (with nothing open, and nothing ticking) so it comes back
        at once. If Mado's own files changed since it started (an update), it ends instead, and a
        fresh one starts warm."""
        if self.resting or self.quitting:
            return
        if save and (closed or not self.asked):  # tabs still on their way: the saved list is the whole one
            self.save(closed)
        if code_time() != self.made:
            self.restart_warm = True
            self.quit(closed, save=False)
            return
        self.resting = True
        if self.mode == "developer":
            self.developer(False)
        self.mode = "normal"
        self.adopted.update(self.by_id)  # word of them may still come: they are no new pages
        for t in list(self.by_id.values()):
            self.cdp.call("Target.closeTarget", {"targetId": t.id})
        ctx = self.contexts["private"]
        if ctx:
            self.cdp.call("Target.disposeBrowserContext", {"browserContextId": ctx})
        for k in ("normal", "private"):
            self.sets[k].clear()
            self.front[k] = None
            self.windows[k] = 0
            self.window_ids[k] = None
            self.stopped[k].clear()
        self.contexts["private"] = ""
        self.tabs = self.sets["normal"]
        self.by_id.clear()
        self.by_session.clear()
        self.placing.clear()
        self.waking.clear()
        self.current = None
        self.loose.clear()
        self.shown = 0
        self.bar_parent = 0
        self.window_coming = False
        self.fullscreen = False
        self.bar.hide()
        if self.pane:
            self.pane.hide()
        self.save_timer.stop()
        for t in self.ticking():
            t.stop()

    def come_back(self, urls):
        """Opened again: last time's tabs (and any addresses given) in a new window."""
        self.resting = False
        for t in self.ticking():
            t.start()
        self.look_for_windows()  # its window comes at once
        self.follow_theme()
        urls = self.restore_list() + list(urls)
        if not urls:
            urls = [NEWTAB]
        waited = time.monotonic()
        # A window still closing (or Chromium's own, its page on the way here) is not the new one.
        self.known_xids.update(self.x.windows_of(self.proc.pid))

        def when_gone(result, _error):
            if self.resting:
                return  # closed again already
            # The window closed a moment ago may still be going: new tabs would land in it.
            pages = [t for t in result.get("targetInfos", []) if t.get("type") == "page"]
            if pages and time.monotonic() - waited < 2:
                QTimer.singleShot(50, lambda: self.cdp.call("Target.getTargets", {}, done=when_gone))
                return
            for i, u in enumerate(urls):
                self.create(u, "normal", focus=i == len(urls) - 1)

        self.cdp.call("Target.getTargets", {}, done=when_gone)

    def ticking(self):
        return (self.window_timer, self.notes_timer, self.theme_timer)

    def state(self):
        """What Mado shows, for the tests (asked over its socket)."""

        def row(key):
            return [{"id": t.id, "url": t.url or t.wanted, "title": t.title} for t in self.sets[key]]

        return {
            "ready": self.ready,
            "mode": self.mode,
            "normal": row("normal"),
            "private": row("private"),
            "current": self.current.id if self.current else "",
            "engine": self.proc.pid if self.proc else 0,
            "windows": self.windows,
            "front": self.front_window(),
            "top": self.front_top(),
            "shown": self.bar.isVisible(),
            "resting": self.resting,
        }

    def save(self, closed=False):
        """closed: the user closed the last everyday tab, so nothing comes back next time
        (the list before stays in browser.json.previous)."""
        urls = [] if closed else [t.url for t in self.sets["normal"] if not t.popup and not self.blank(t) and t.url]
        if not closed and not urls and not self.sets["normal"]:
            return  # Chromium went before Mado knew its tabs: keep what was saved
        STATE.parent.mkdir(parents=True, exist_ok=True)
        keep_previous(STATE, urls)
        STATE.write_text(json.dumps({"tabs": urls}))

    def quit(self, closed=False, save=True):
        if self.quitting:
            return
        if save:
            self.save(closed)
        self.quitting = True
        self.bar.hide()
        if self.pane:
            self.pane.hide()
        self.cdp.call("Browser.close")

        def end():
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
            if self.restart_warm:
                os.execv(sys.executable, [sys.executable, str(HERE / "browser.py"), "--warm"])
            self.app.quit()

        QTimer.singleShot(4000, end)


def code_time():
    """When Mado's own files last changed (an update installs new ones)."""
    try:
        return max(p.stat().st_mtime for p in HERE.glob("browser*.py"))
    except ValueError:
        return 0.0


def keep_previous(path, urls):
    """When a save would drop many tabs at once, the list before it is kept beside it
    (browser.json.previous), so a wrong moment never loses a whole set of tabs."""
    try:
        old = json.loads(path.read_text()).get("tabs", [])
    except FileNotFoundError:
        return
    except Exception:
        report()
        return
    if len(old) >= 4 and len(urls) <= len(old) // 2:
        path.with_name(path.name + ".previous").write_text(json.dumps({"tabs": old}))


def fall_back():
    """Chromium would not start: the Qt WebEngine Mado takes over, with the same addresses."""
    os.execv(sys.executable, [sys.executable, str(HERE / "browser_qt.py"), *sys.argv[1:]])


def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    if not browser_engine.chromium():
        # No Chromium here: the Qt WebEngine Mado, as before.
        import runpy

        sys.argv[0] = str(HERE / "browser_qt.py")
        runpy.run_path(str(HERE / "browser_qt.py"), run_name="__main__")
        return 0
    private = "--private" in sys.argv[1:]
    urls = [to_url(a) or a for a in sys.argv[1:] if not a.startswith("-")]
    urls = [Path(u).resolve().as_uri() if Path(u).exists() and "://" not in u else u for u in urls]
    # Mado already open: hand it the addresses and step back.
    sock = QLocalSocket()
    sock.connectToServer(SOCKET)
    if sock.waitForConnected(300):
        if "--warm" in sys.argv[1:]:
            return 0  # already running: a warm start shows nothing
        sock.write(json.dumps({"urls": urls, "private": True} if private else urls).encode())
        sock.waitForBytesWritten(1000)
        sock.disconnectFromServer()
        return 0
    sys.argv[0] = "browser.py"  # the bar's window class stays "browser.py" for Kūhaku
    app = QApplication(sys.argv)
    app.setApplicationName("browser.py")
    app.setApplicationDisplayName("Mado")
    app.setDesktopFileName("mado")
    app.setQuitOnLastWindowClosed(False)
    server = QLocalServer()
    QLocalServer.removeServer(SOCKET)
    server.listen(SOCKET)
    Browser.startup = (urls, private)
    Browser.warm = "--warm" in sys.argv[1:] and not urls
    b = Browser(app)

    lines = set()  # the open connections, held here until Mado is done with each

    def handle(got):
        if isinstance(got, dict) and got.get("ask") == "state":
            return json.dumps(b.state()).encode()  # for the tests: what Mado shows now
        if isinstance(got, dict) and got.get("do"):
            b.do(str(got["do"]))
        elif isinstance(got, dict):
            b.open(got.get("urls") or [], private=bool(got.get("private")))
        elif got:
            b.open(got)
        else:
            b.raise_()
        return None

    def incoming():
        while server.hasPendingConnections():
            take(server.nextPendingConnection())

    def take(c):
        """One message per connection: the addresses from a second Mado (which hangs up at once)
        or a test's question (answered on the same line). Read as it comes, so a line that is gone
        is never read, and a message in pieces is read whole."""
        buf = bytearray()
        state = {"done": False}
        lines.add(c)

        def finish(gone):
            if state["done"]:
                return
            buf.extend(bytes(c.readAll()))
            try:
                got = json.loads(bytes(buf).decode() or "[]")
            except ValueError:
                if not gone:
                    return  # more is coming
                got = []
            state["done"] = True
            answer = handle(got)
            if answer and not gone:
                c.write(answer)
                c.flush()

        def gone():
            finish(True)
            lines.discard(c)
            c.deleteLater()

        c.readyRead.connect(lambda: finish(False))
        c.disconnected.connect(gone)
        if c.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            gone()  # hung up before Mado got to it: what it sent is still there
        elif c.bytesAvailable():
            finish(False)

    server.newConnection.connect(incoming)
    signal.signal(signal.SIGTERM, lambda *_: QTimer.singleShot(0, b.quit))
    code = app.exec()
    if b.proc and b.proc.poll() is None:
        b.proc.terminate()
    return code


if __name__ == "__main__":
    sys.exit(main())
