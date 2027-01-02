#!/usr/bin/env python3
"""Tsukuru (作る, "to make"): Kūhaku's place to make things with Claude.

The v3 design from Claude Design: your projects and their Claude sessions on the
left, the conversation with Claude in the middle (Claude Code running headless in
the project, its edits shown as diffs and its commands with their output), Files
and Preview as other views of the same project, Changes on the right to review,
commit and push, and a real terminal underneath when you want one. Sessions are
Claude Code's own, so `claude --resume` in a terminal carries on the same ones.

Connections (GitHub with gh, GitLab with glab, Railway) are written into Claude's
own notes (~/.claude/CLAUDE.md), so Claude knows it can use them for you.

Keys (Cmd is Ctrl here): Cmd+N new session, Cmd+O open or clone a project,
Cmd+E files, Cmd+P find a file, Cmd+S save, Cmd+F find in the file, Cmd+B hide
the sidebar, Cmd+` terminal, Cmd+Shift+G changes, Cmd+Shift+K connections.

    tsukuru [FOLDER]
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Vte", "2.91")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango, Vte, WebKit2

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_accounts as accounts
import jobs
import tsukuru_chat as chat
import tsukuru_code as code
import tsukuru_lanes as lanes
import tsukuru_work as work

HOME = Path.home()
SKIP = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    "dist",
    "build",
    ".next",
    ".cache",
    "target",
    ".idea",
    ".vscode",
    ".tox",
    "browser-data",
    ".gradle",
}
MAX_FILE = 4_000_000

sys.path.insert(0, str(HERE))
import kuhaku_paste  # pasting from an empty clipboard crashed WebKitGTK 3
from kuhaku_log import report  # faults go to the log instead of vanishing
from terminal import THEMES, rgba, theme
from tsukuru_tools import (
    EXTRA,
    GLAB,
    RAILWAY,
    connections,
    git_info,
    git_ready,
    install_glab,
    install_railway,
    load_prefs,
    load_state,
    push,
    run,
    save_state,
    set_pref,
    write_claude_notes,
)

ZOOM = 1.12  # app type a little larger than the page's own, for reading


class Tsukuru:
    def __init__(self, folder=None):
        self.t = THEMES[theme()]
        self.night = theme() == "night"
        self.state = load_state()
        self.root: Path | None = None
        self.monitors = {}
        self.lanes = lanes.load()  # sessions on their own branch, and the queue
        self.starting: set[str] = set()  # sessions asked to start that have not begun yet
        self.share_at = 0.0

        self.win = Gtk.Window(title="Tsukuru")
        self.win.set_decorated(False)
        self.win.set_icon_name("tsukuru")
        self.win.maximize()
        self.win.connect("delete-event", self.on_delete)
        self.win.connect("destroy", Gtk.main_quit)
        self.win.connect("key-press-event", self.on_key)

        ucm = WebKit2.UserContentManager()
        ucm.register_script_message_handler("ide")
        ucm.connect("script-message-received::ide", self.on_message)
        self.view = kuhaku_paste.guard(WebKit2.WebView.new_with_user_content_manager(ucm))
        self.view.set_zoom_level(ZOOM)
        s = self.view.get_settings()
        s.set_allow_file_access_from_file_urls(True)
        s.set_enable_write_console_messages_to_stdout(bool(os.environ.get("TSUKURU_DEBUG")))
        s.set_javascript_can_access_clipboard(True)
        bg = (0.071, 0.071, 0.071) if self.night else (0.969, 0.957, 0.945)
        self.view.set_background_color(Gdk.RGBA(*bg, 1))
        self.view.connect("context-menu", lambda *a: True)
        self.view.connect("decide-policy", self.on_policy)

        # The terminal underneath, in Kūhaku Terminal's colours.
        self.term = Vte.Terminal()
        self.term.set_font(Pango.FontDescription.from_string("JetBrains Mono 10.5"))
        self.term.set_colors(rgba(self.t["fg"]), rgba(self.t["bg"]), [rgba(c) for c in self.t["palette"]])
        self.term.set_color_cursor(rgba(self.t["accent"]))
        self.term.set_color_cursor_foreground(rgba(self.t["bg"]))
        self.term.set_color_highlight(rgba(self.t["select"]))
        self.term.set_color_highlight_foreground(rgba(self.t["fg"]))
        self.term.set_cursor_shape(Vte.CursorShape.IBEAM)
        self.term.set_scrollback_lines(20000)
        self.term.set_cell_height_scale(1.15)
        self.term.connect("child-exited", self.on_shell_exit)
        self.term.connect("key-press-event", self.on_term_key)
        self.term_started = False

        css = Gtk.CssProvider()
        css.load_from_data(
            f"""
            .termwrap {{ background: {self.t['bg']}; }}
            .claudewrap {{ background: {self.t['bg']}; border-left: 1px solid alpha({self.t['fg']}, 0.08); }}
        """.encode()
        )
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.termbox = Gtk.Box()
        self.termbox.get_style_context().add_class("termwrap")
        inner = Gtk.Box()
        inner.set_margin_start(28)
        inner.set_margin_end(20)
        inner.set_margin_top(12)
        inner.set_margin_bottom(8)
        inner.pack_start(self.term, True, True, 0)
        self.termbox.pack_start(inner, True, True, 0)

        # The terminal is one of the page's views: it lies over the page exactly where that view is.
        self.overlay = Gtk.Overlay()
        self.overlay.add(self.view)
        self.overlay.add_overlay(self.termbox)
        self.win.add(self.overlay)
        # Claude Code runs headless per session; its steps arrive as chat blocks in the page.
        self.review = code.Review()  # what the AI changed since its turn began, to keep or undo
        self.runner = chat.Runner(
            lambda kind, d: GLib.idle_add(self.on_chat, kind, d),
            claude=shutil_which("claude") or str(HOME / ".local/bin/claude"),
        )

        page = (HERE / "ide" / "tsukuru.html").as_uri() + f"?theme={'night' if self.night else 'day'}"
        self.pending = folder
        self.view.load_uri(page)
        self.win.show_all()
        self.termbox.hide()
        self.conn = {}
        self.refresh_connections()
        self.win.connect("focus-in-event", lambda *a: self.refresh_git() or False)
        GLib.timeout_add_seconds(8, lambda: self.refresh_git() or True)

    # --- page ----------------------------------------------------------------
    def js(self, fn, payload=None):
        self.view.evaluate_javascript(f"{fn}({json.dumps(payload)})", -1, None, None, None, None, None)

    def on_ready(self):
        acct = chat.account()
        import getpass

        self.js(
            "init",
            {
                "home": str(HOME),
                "user": getpass.getuser(),
                "account": accounts.label(acct) if len(accounts.ready("claude") or []) > 1 else "Claude",
                "accounts": [{"id": a["id"], "label": accounts.label(a)} for a in accounts.ready("claude")],
                "acctId": acct["id"],
                "model": self.state.get("model") or "",
                "autoCommit": self.state.get("autoCommit", True),
                "helpersAtOnce": self.state.get("helpersAtOnce") or lanes.HELPERS_AT_ONCE,
                "agents": chat.agents_ready(),
                "builders": chat.builders(),
            },
        )
        self.js("connections", self.conn)
        self.send_limits()
        self.send_rules()
        self.watch_state()
        self.send_projects()
        folder = self.pending or (self.state.get("recent") or [None])[0]
        if folder and Path(folder).is_dir():
            self.open_project(folder)
        self.watch_inbox()
        GLib.timeout_add_seconds(3, self.commit_left_over)
        GLib.timeout_add_seconds(4, lambda: self.pump() or False)
        if os.environ.get("TSUKURU_OPEN"):  # for testing: open a file
            GLib.timeout_add(900, lambda: self.read(os.environ["TSUKURU_OPEN"]) or False)

    def send_projects(self):
        """The sidebar: projects opened here, newest first. The picker also gets other places to find one."""
        recent = [p for p in self.state.get("recent", []) if Path(p).is_dir()][:10]
        self.js("projects", [{"root": p, "name": Path(p).name} for p in recent])

        def work():
            more, seen = [], set(recent)
            for c in claude_projects(recent):
                if c["path"] not in seen and not c["path"].startswith(
                    ("/tmp/", str(HOME / ".config"), str(HOME / ".cache"))
                ):
                    seen.add(c["path"])
                    more.append({"root": c["path"], "name": Path(c["path"]).name})
            for base in (HOME / "Projects", HOME / "projects", HOME / "code", HOME / "src", HOME / "Documents", HOME):
                try:
                    for p in sorted(base.iterdir()):
                        if p.is_dir() and not p.name.startswith(".") and (p / ".git").exists() and str(p) not in seen:
                            seen.add(str(p))
                            more.append({"root": str(p), "name": p.name})
                except OSError:
                    pass
            return more[:40]

        self.in_thread(work, lambda more: self.js("morePlaces", more))

    def open_project(self, folder):
        root = Path(folder).expanduser().resolve()
        if not root.is_dir():
            self.js("toast", f"{folder} is not a folder")
            return
        self.root = root
        recent = [str(root)] + [p for p in self.state.get("recent", []) if p != str(root)]
        self.state["recent"] = recent[:12]
        save_state(self.state)
        self.win.set_title(f"{root.name} — Tsukuru")
        self.send_projects()
        self.js(
            "project",
            {
                "root": str(root),
                "name": root.name,
                "sessions": self.sessions(root),
                "checks": self.checks_cmd(root),
                "builder": chat.builder(self.state, root)["id"],
                "model": load_prefs()["model"].get(str(root), ""),
                "apart": self.state.get("apart", {}).get(str(root), False),
            },
        )
        self.refresh_git()
        self.in_thread(lambda: lanes.ready(root), lambda why: self.js("apartReady", {"root": str(root), "why": why}))
        self.send_lanes(root)
        if self.term_started:
            self.term.feed_child(f"cd {GLib.shell_quote(str(root))}\r".encode())

    def on_chat(self, kind, d):
        if kind == "limits":
            if self.lanes["queue"]:
                GLib.idle_add(lambda: self.pump() or False)  # room may have opened for the queue
            return self.js("limitsOf", d)
        if kind == "model" and d.get("sid"):
            return self.js("sessionModel", d)  # another AI's session: its name, not Claude's model
        if kind == "model":
            self.state["model"] = d["model"]
            save_state(self.state)
            return self.js("model", d["model"])
        self.js("chat", dict(d, kind=kind))
        if kind == "busy":
            self.starting.discard(d.get("sid"))
        apart = kind == "busy" and d.get("cwd") and d["cwd"] != d["root"]
        if apart and d["busy"]:
            self.owe_commit(d["cwd"], d.get("sid") or "")
            return self.send_lanes(Path(d["root"]))
        if apart:
            # Its own folder: checks and commit there at once, on its branch, never pushed.
            self.after_turn(Path(d["cwd"]), d["sid"], home=Path(d["root"]))
            self.pump()
            return self.send_lanes(Path(d["root"]))
        if kind == "busy" and d["busy"]:
            self.review.begin(d["root"])
            self.owe_commit(d["root"], d.get("sid") or "")
        if kind == "busy" and not d["busy"]:
            self.pump()
            self.send_review(d["root"])
            # Several threads can work in one project; commit once the last of them has finished.
            if not self.runner.busy_in(d["root"]):
                self.after_turn(Path(d["root"]), d["sid"])
            elif self.root and d["root"] == str(self.root):
                self.refresh_git()
            if self.root and d["root"] == str(self.root) and self.runner.busy_in(d["root"]):
                self.refresh_git()

    def send_review(self, root):
        root = str(root)
        self.in_thread(
            lambda: self.review.files(root), lambda files: self.js("reviewFiles", {"root": root, "files": files})
        )

    def send_hunks(self, path):
        root = self.root
        if not root:
            return

        def work_():
            rel = self.rel(path)
            try:
                now = Path(path).read_text("utf-8")
            except FileNotFoundError:
                now = ""
            except (OSError, UnicodeDecodeError):
                return []
            return self.review.hunks(root, rel, now)

        self.in_thread(work_, lambda h: self.js("hunks", {"path": path, "hunks": h}))

    def on_code(self, msg):
        """The editor's help: problems, definitions, and keeping or undoing the AI's changes."""
        kind, root = msg.get("type"), self.root
        if not root:
            return False
        if kind == "problems":
            path = msg["path"]
            self.in_thread(
                lambda: code.problems(root, path), lambda lst: self.js("problems", {"path": path, "list": lst})
            )
        elif kind == "definition":
            name, here = msg["name"], msg.get("path")
            self.in_thread(
                lambda: code.definitions(root, name, here),
                lambda lst: self.js("definitions", {"name": name, "list": lst}),
            )
        elif kind == "hunks":
            self.send_hunks(msg["path"])
        elif kind == "keep":
            path = msg["path"]
            try:
                now = Path(path).read_text("utf-8")
            except OSError:
                now = ""
            self.review.keep(root, self.rel(path), msg.get("hunk"), now)
            self.send_hunks(path)
            self.send_review(root)
        elif kind == "undoFile":
            path = Path(msg["path"])
            was = self.review.was(root, self.rel(path))
            if was is None:
                return True
            if was == "" and self.rel(path) not in (self.review_tracked(root)):
                try:
                    Gio.File.new_for_path(str(path)).trash(None)
                except GLib.Error as e:
                    self.js("toast", f"Could not undo: {e.message}")
            else:
                self.write(str(path), was, quiet=True)
            self.send_hunks(str(path))
            self.send_review(root)
        elif kind == "keepAll":
            for rel in self.review.files(root):
                self.review.keep(root, rel)
            self.send_review(root)
            if msg.get("path"):
                self.send_hunks(msg["path"])
        else:
            return False
        return True

    def review_tracked(self, root):
        base = self.review.base.get(str(root))
        if not base:
            return set()
        _, out, _ = code.git(root, "ls-tree", "-r", "--name-only", "-z", base)
        return set(filter(None, out.split("\0")))

    def checks_cmd(self, root):
        """The person's own check command for the project, else the one found in it ("" is off)."""
        have = (self.state.get("checks") or {}).get(str(root))
        return work.find_checks(root) if have is None else have

    def owe_commit(self, root, sid=None):
        """Projects whose last answer is not committed yet (and its session), kept across restarts: a
        restart or crash in the middle of an answer would otherwise leave its changes to commit by hand.
        A sid ("" when unknown) marks the project; None clears it."""
        owed = dict(self.state.get("toCommit") or {})
        if sid is None:
            if owed.pop(str(root), 0) == 0:
                return
        elif owed.get(str(root)) == sid:
            return
        else:
            owed[str(root)] = sid
        self.state["toCommit"] = owed
        save_state(self.state)

    def commit_left_over(self):
        """After a restart: finish what the last run began, checks, auditor and commit, as usual."""
        for root, sid in dict(self.state.get("toCommit") or {}).items():
            rec = self.lanes["trees"].get(sid or "")
            home = Path(rec["root"]) if rec and rec["path"] == root else None
            if not Path(root).is_dir() or not self.state.get("autoCommit", True):
                self.owe_commit(root)
            elif not self.runner.busy_in(root):
                self.after_turn(Path(root), sid or None, home=home)
        return False

    def after_turn(self, root, sid, force=False, home=None):
        """Once the last turn in a project ends: its checks, then the auditor, then the commit. Each
        step waits for the one before to pass; a failure stops there and says so in place. With `home`,
        `root` is a session's own worktree: what is said is said in the project (home), and the commit
        stays on its branch until it lands."""
        say_root = str(home or root)
        cmd = self.checks_cmd(home or root)
        auto = self.state.get("autoCommit", True)
        rules = work.rules_on(self.state)
        st = run(["git", "status", "--porcelain"], cwd=root)
        changed = st[0] != 0 or bool(st[1].strip())
        if not changed and not force:
            return self.owe_commit(root)

        def commit():
            self.owe_commit(root)
            if home and auto:
                self.commit_on_branch(root, home)
            elif home:
                self.send_lanes(home)
            elif auto:
                self.auto_commit(root)
            elif self.root and root == self.root:
                self.refresh_git()

        def audit():
            if not (rules.get("audit") and changed and st[0] == 0):
                return commit()
            self.js("audit", {"root": say_root, "sid": sid, "state": "running", "apart": bool(home)})

            def go():
                _, d, _ = run(["git", "diff", "HEAD", "--no-color"], cwd=root, timeout=30)
                _, new, _ = run(["git", "ls-files", "--others", "--exclude-standard"], cwd=root)
                for f in new.splitlines()[:20]:
                    _, nd, _ = run(["git", "diff", "--no-index", "--no-color", "/dev/null", f], cwd=root, timeout=10)
                    d += "\n" + nd[:8000]
                acct = chat.session_file(root, sid)[1] if sid else chat.account()
                return work.audit(
                    root,
                    self.runner.asked.get(sid, ""),
                    self.runner.answered.get(sid, ""),
                    d,
                    accounts.env(ident=acct["id"]),
                    proof=rules.get("proof", True),
                )

            def done(res):
                self.js(
                    "audit", dict(res, root=say_root, sid=sid, state="pass" if res["ok"] else "fail", apart=bool(home))
                )
                # The auditor advises; it does not hold the work back. Its points stay on screen,
                # with "Ask Claude to fix", and the fix comes as the next commit.
                commit()

            self.in_thread(go, done)

        if not cmd:
            return audit()
        self.js("checks", {"root": say_root, "sid": sid, "state": "running", "cmd": cmd, "apart": bool(home)})

        def done(res):
            self.js(
                "checks",
                dict(res, root=say_root, sid=sid, state="pass" if res["ok"] else "fail", cmd=cmd, apart=bool(home)),
            )
            if res["ok"]:
                audit()
            else:
                self.owe_commit(root)
                if auto:
                    self.js("toast", "Not committed: the checks failed")
            if self.root and root == self.root:
                self.refresh_git()

        self.in_thread(lambda: work.run_checks(root, cmd), done)

    def rules_prompt(self):
        return work.rules_text(work.rules_on(self.state))

    def send_limits(self):
        """Each AI's plan limits, as last heard: the meter shows the account of the session in view."""
        ids = [a["id"] for a in accounts.ready("claude") or [chat.account()]]
        ids += [a["id"] for a in accounts.ready("codex")] + [chat.ai_usage.AGY]
        self.js("limits", work.all_limits(ids, accounts.active()["id"]))

    def send_rules(self):
        on = work.rules_on(self.state)
        self.js("rules", [dict(r, on=on[r["key"]]) for r in work.RULES])

    def watch_state(self):
        """The plan's limits and Mado's comments change outside Tsukuru; the page follows them."""
        for path, fn in (
            (work.LIMITS, self.send_limits),
            (work.COMMENTS, lambda: self.js("commentsChanged")),
        ):
            try:
                mon = Gio.File.new_for_path(str(path)).monitor_file(Gio.FileMonitorFlags.NONE, None)
            except GLib.Error:
                report()
                continue
            mon.set_rate_limit(500)
            mon.connect(
                "changed", lambda _m, _f, _o, ev, fn=fn: fn() if ev == Gio.FileMonitorEvent.CHANGES_DONE_HINT else None
            )
            self.monitors[str(path)] = mon

    def now_list(self):
        """Sessions working right now that Tsukuru did not start: a terminal, the home screen."""
        recent = [p for p in self.state.get("recent", []) if Path(p).is_dir()]
        live = {}
        for a in chat.claude_accounts():
            live.update(work.elsewhere({r: chat.project_dir(r, a) for r in recent}, set(self.runner.procs)))
        out = []
        for root in sorted(set(live.values())):
            titles = {x["id"]: x for x in chat.sessions(root, limit=6, names=self.state.get("names"))}
            for sid, r in live.items():
                if r == root:
                    x = titles.get(sid) or {}
                    out.append(
                        {
                            "sid": sid,
                            "root": root,
                            "name": Path(root).name,
                            "title": x.get("title") or "Session",
                            "at": x.get("at"),
                        }
                    )
        return out

    def auto_commit(self, root):
        """After Claude's turn, commit what it changed and push it, as Cursor does (Changes: Auto-commit)."""

        def work():
            code, top, _ = run(["git", "rev-parse", "--show-toplevel"], cwd=root)
            # Only real projects: never the home folder, never a repository with no commits yet.
            if code != 0 or Path(top) == HOME or run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=root)[0]:
                return None
            if not run(["git", "status", "--porcelain"], cwd=root)[1].strip():
                return None
            if any((root / ".git" / f).exists() for f in ("MERGE_HEAD", "rebase-merge", "rebase-apply")):
                return "Not committed: a merge or rebase is under way"
            git_ready()
            c, o, e = run(["git", "add", "-A"], cwd=root)
            if c != 0:
                return (e or o or "Could not commit").splitlines()[-1][:160]
            _, d, _ = run(["git", "diff", "--cached", "--stat", "-p", "--no-color"], cwd=root, timeout=30)
            try:
                text = chat.commit_message(root, d[:60000])
            except Exception:
                report()
                text = ""
            text = text or "Changes from Tsukuru"
            c, o, e = run(["git", "commit", "-m", text], cwd=root)
            if c != 0:
                return (e or o or "Could not commit").splitlines()[-1][:160]
            info = git_info(root)
            if not info.get("remote"):
                return f"Committed: {text}"
            c, o, e = push(root, info)
            if c != 0:
                return "Committed, but not pushed: " + (e or o or "push failed").splitlines()[-1][:120]
            return f"Committed and pushed: {text}"

        def done(said):
            if said:
                self.js("toast", said)
            if self.root and root == self.root:
                self.refresh_git()

        self.in_thread(work, done)

    def pages(self):
        root = self.root
        if not root:
            return

        def work():
            found = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP and not d.startswith("."))
                for f in sorted(filenames):
                    if f.lower().endswith((".html", ".htm")):
                        found.append(os.path.relpath(os.path.join(dirpath, f), root))
                if len(found) > 60:
                    break
            # index pages first, shallow before deep
            found.sort(key=lambda r: (r.count("/"), not os.path.basename(r).startswith("index"), r))
            return found[:40]

        self.in_thread(work, lambda found: self.js("pages", {"root": str(root), "list": found}))

    def diff(self, rel):
        root = self.root

        def work():
            has_head = run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=root)[0] == 0
            _, out, _ = run(
                ["git", "diff", "HEAD" if has_head else "--cached", "--no-color", "-U2", "--", rel], cwd=root
            )
            rows: list[dict] = []
            n, inside = 0, False
            if not out:
                # not tracked yet: the whole file is new
                try:
                    text = (root / rel).read_text("utf-8")
                except (OSError, UnicodeDecodeError):
                    return []
                lines = text.split("\n")
                if lines and lines[-1] == "":
                    lines.pop()
                return [{"s": "+", "t": t, "n": i + 1} for i, t in enumerate(lines[:1500])]
            for line in out.splitlines():
                if line.startswith("@@"):
                    m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", line)
                    n = int(m.group(1)) if m else 1
                    if rows:
                        rows.append({"s": " ", "t": "⋯", "n": ""})
                    inside = True
                elif not inside:
                    continue
                elif line.startswith("+"):
                    rows.append({"s": "+", "t": line[1:], "n": n})
                    n += 1
                elif line.startswith("-"):
                    rows.append({"s": "-", "t": line[1:], "n": ""})
                elif line.startswith(" "):
                    rows.append({"s": " ", "t": line[1:], "n": n})
                    n += 1
                if len(rows) > 3000:
                    break
            return rows

        self.in_thread(work, lambda rows: self.js("diff", {"path": rel, "rows": rows}))

    def list_dir(self, folder):
        out: list = []
        try:
            items = sorted(Path(folder).iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return out
        for p in items:
            if p.name in SKIP or p.name in (".DS_Store",):
                continue
            if p.name.startswith(".") and p.name not in (".gitignore", ".env.example", ".github", ".claude"):
                continue
            out.append({"name": p.name, "path": str(p), "dir": p.is_dir()})
        return out

    def all_files(self, limit=20000):
        files: list[str] = []
        root = self.root
        if not root:
            return files
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP and not d.startswith(".")]
            for f in filenames:
                if not f.startswith("."):
                    files.append(os.path.relpath(os.path.join(dirpath, f), root))
                    if len(files) >= limit:
                        return files
        return sorted(files)

    def read(self, path):
        p = Path(path)
        try:
            if p.stat().st_size > MAX_FILE:
                return self.js("toast", f"{p.name} is too large to edit here")
            data = p.read_bytes()
            if b"\0" in data[:8000]:
                subprocess.Popen([str(HOME / ".local/bin/miru"), str(p)], start_new_session=True)
                return
            text = data.decode("utf-8", "replace")
        except OSError as e:
            return self.js("toast", f"Cannot open {p.name}: {e.strerror}")
        self.watch(p)
        self.js("opened", {"path": str(p), "name": p.name, "text": text, "rel": self.rel(p)})

    def rel(self, p):
        if not self.root:
            return str(p)
        try:
            return str(Path(p).relative_to(self.root))
        except Exception:
            report()
            return str(p)

    def watch(self, p):
        if str(p) in self.monitors:
            return
        try:
            mon = Gio.File.new_for_path(str(p)).monitor_file(Gio.FileMonitorFlags.NONE, None)
        except GLib.Error:
            return
        mon.set_rate_limit(300)

        def changed(_m, _f, _o, event):
            if event in (Gio.FileMonitorEvent.CHANGES_DONE_HINT, Gio.FileMonitorEvent.CREATED):
                try:
                    text = p.read_text("utf-8", "replace")
                except OSError:
                    return
                self.js("changedOnDisk", {"path": str(p), "text": text})
            elif event == Gio.FileMonitorEvent.DELETED:
                self.js("deletedOnDisk", {"path": str(p)})

        mon.connect("changed", changed)
        self.monitors[str(p)] = mon

    def write(self, path, text, quiet=False):
        p = Path(path)
        try:
            before = p.read_text("utf-8") if p.exists() else ""
        except (OSError, UnicodeDecodeError):
            before = None
        try:
            tmp = p.with_name(f".{p.name}.tsukuru-tmp")
            tmp.write_text(text, "utf-8")
            if p.exists():
                os.chmod(tmp, p.stat().st_mode)
            os.replace(tmp, p)
        except OSError as e:
            return self.js("toast", f"Could not save {p.name}: {e.strerror}")
        if self.root and before is not None and not quiet:
            self.review.saved_by_you(self.root, self.rel(p), text, before)
        self.js("saved", {"path": str(p), "quiet": quiet})
        if self.root:
            self.send_hunks(str(p))

    # --- GitHub, GitLab and git ----------------------------------------------------
    def in_thread(self, work, then):
        def go():
            result = work()
            GLib.idle_add(lambda: then(result) or False)

        threading.Thread(target=go, daemon=True).start()

    def refresh_connections(self):
        def done(conn):
            self.conn = conn
            write_claude_notes(conn)
            self.js("connections", conn)

        self.in_thread(connections, done)

    def refresh_git(self):
        if self.root:
            root = self.root
            self.in_thread(lambda: git_info(root), lambda info: self.js("gitInfo", info))

    def git(self, argv, ok_text, after=None):
        """Run git (or gh/glab) for the project and report quietly."""
        root = self.root

        def done(res):
            code, out, err = res
            msg = ok_text if code == 0 else (err or out or "It did not work").splitlines()[-1][:160]
            self.js("toast", msg)
            self.refresh_git()
            if after and code == 0:
                after(out)

        self.in_thread(lambda: run(argv, cwd=root, timeout=120), done)

    def list_repos(self):
        def work():
            repos = []
            if self.conn.get("github"):
                code, out, _ = run(
                    ["gh", "repo", "list", "--limit", "60", "--json", "nameWithOwner,description,updatedAt"], timeout=30
                )
                if code == 0:
                    for r in json.loads(out or "[]"):
                        repos.append(
                            {
                                "host": "github",
                                "name": r["nameWithOwner"],
                                "about": r.get("description") or "",
                                "url": f"https://github.com/{r['nameWithOwner']}.git",
                            }
                        )
            for host in self.conn.get("gitlab_hosts") or []:
                code, out, _ = run(
                    [GLAB, "api", "--hostname", host, "projects?membership=true&per_page=60&order_by=last_activity_at"],
                    timeout=30,
                )
                if code == 0:
                    for r in json.loads(out or "[]"):
                        repos.append(
                            {
                                "host": "gitlab",
                                "name": r["path_with_namespace"],
                                "about": r.get("description") or "",
                                "url": r["http_url_to_repo"],
                            }
                        )
            return repos

        self.in_thread(work, lambda repos: self.js("repos", repos))

    def clone(self, url):
        name = re.sub(r"\.git$", "", url.rstrip("/").split("/")[-1].split(":")[-1]) or "project"
        target = HOME / "Projects" / name
        n = 2
        while target.exists():
            target = HOME / "Projects" / f"{name}-{n}"
            n += 1
        target.parent.mkdir(parents=True, exist_ok=True)
        self.js("toast", f"Cloning {name}…")
        gl = ["gitlab"] + (self.conn.get("gitlab_hosts") or [])
        host = "github" if "github.com" in url else "gitlab" if any(h in url for h in gl) else ""
        argv = (
            ["gh", "repo", "clone", url, str(target)]
            if host == "github" and self.conn.get("github")
            else [GLAB, "repo", "clone", url, str(target)]
            if host == "gitlab" and self.conn.get("gitlab")
            else ["git", "clone", url, str(target)]
        )

        def done(res):
            code, out, err = res
            if code == 0 and target.exists():
                self.open_project(str(target))
                self.js("toast", f"Cloned {name}")
            else:
                self.js("toast", (err or out or "Could not clone").splitlines()[-1][:160])

        self.in_thread(lambda: run(argv, timeout=600), done)

    def new_project(self, name):
        """An empty project: a folder in ~/Projects with git, opened with Claude ready."""
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-.") or "project"
        target = HOME / "Projects" / slug
        if target.exists():
            return self.js("toast", f"There is already a project called {slug}")
        target.mkdir(parents=True)
        run(["git", "init", "-q"], cwd=target)
        self.open_project(str(target))
        self.js("toast", f"Started {slug}")

    def on_git_message(self, msg):
        kind = msg.get("type")
        if kind == "connect" and msg["service"] == "railway" and not Path(RAILWAY).exists():
            self.js("toast", "Getting Railway's tool…")

            def done(res):
                if isinstance(res, Exception):
                    return self.js("toast", f"Could not get Railway's tool: {res}"[:140])
                self.on_git_message(msg)

            self.in_thread(lambda: self._try(install_railway), done)
        elif kind == "connect" and msg["service"] == "gitlab" and not Path(GLAB).exists():
            self.js("toast", "Getting GitLab's tool…")

            def done(res):
                if isinstance(res, Exception):
                    return self.js("toast", f"Could not get GitLab's tool: {res}"[:140])
                self.on_git_message(msg)

            self.in_thread(lambda: self._try(install_glab), done)
        elif kind in ("connect", "disconnect") and msg["service"].startswith("extra:"):
            sid = msg["service"][6:]
            x = EXTRA.get(sid)
            if not x:
                return
            if kind == "connect":
                have = load_prefs()["extra"]
                if sid not in have:
                    set_pref("extra", None, have + [sid])
                shim = GLib.shell_quote(str(HERE / "signin-bin"))
                web = f"export PATH={shim}:\"$HOME/.local/bin:$HOME/.fly/bin:$PATH\" BROWSER={shim}/xdg-open; "
                get = f"command -v {x['bin']} >/dev/null || {{ {x['get']}; }}; " if x["get"] else ""
                self.show_terminal(run=web + get + x["login"])
            else:
                self.show_terminal(run=x["logout"])
            self.watch_login()
        elif kind == "removeExtra":
            set_pref("extra", None, [k for k in load_prefs()["extra"] if k != msg.get("service")])
            self.refresh_connections()
        elif kind == "connect" and msg["service"].startswith("ai:"):
            acct = next((a for a in accounts.load()["accounts"] if a["id"] == msg["service"][3:]), None)
            cmd = accounts.login_command(acct) if acct else ""
            if cmd:
                self.show_terminal(run=cmd)
                self.watch_login()
        elif kind == "connect":
            rw = GLib.shell_quote(RAILWAY)
            # Sign-in pages open in Kūhaku's own sign-in window (signin-bin), which closes itself afterwards.
            shim = GLib.shell_quote(str(HERE / "signin-bin"))
            web = f"export PATH={shim}:\"$PATH\" BROWSER={shim}/xdg-open; "
            cmd = {
                "github": web + "gh auth login --web --git-protocol https && gh auth setup-git",
                # HTTPS, so cloning works without SSH keys; glab asks which GitLab (work servers too).
                "gitlab": web + f"{GLib.shell_quote(GLAB)} auth login --git-protocol https",
                # Sign in, then give Claude Code Railway's own skills and MCP server.
                "railway": f"{rw} login && {rw} setup agent -y",
            }[msg["service"]]
            self.show_terminal(run=cmd)
            self.watch_login()
        elif kind == "disconnect":
            cmd = {
                "github": "gh auth logout",
                "gitlab": "glab auth logout",
                "railway": f"{GLib.shell_quote(RAILWAY)} logout",
            }[msg["service"]]
            self.show_terminal(run=cmd)
            self.watch_login()
        elif kind == "gitRefresh":
            self.refresh_git()
            self.refresh_connections()
        elif kind == "helpersAtOnce":
            self.state["helpersAtOnce"] = max(2, min(8, int(msg.get("n") or lanes.HELPERS_AT_ONCE)))
            save_state(self.state)
        elif kind == "autoCommit":
            self.state["autoCommit"] = bool(msg.get("on"))
            save_state(self.state)
            self.js("autoCommit", self.state["autoCommit"])
            self.js(
                "toast",
                "Claude's changes are committed and pushed after each answer"
                if msg.get("on")
                else "You commit and push yourself",
            )
        elif kind == "gitInit":
            self.git(["git", "init"], "This folder is now a git repository")
        elif kind == "commit":
            text = msg.get("message", "").strip()
            if not text:
                return self.js("toast", "Write a few words about the change first")
            root = self.root

            def work():
                git_ready()
                c, o, e = run(["git", "add", "-A"], cwd=root)
                return run(["git", "commit", "-m", text], cwd=root) if c == 0 else (c, o, e)

            def done(res):
                ok = res[0] == 0
                self.js(
                    "toast", "Committed" if ok else ((res[2] or res[1]).splitlines() or ["Could not commit"])[-1][:160]
                )
                if ok:
                    self.js("committed", True)
                    if msg.get("push"):
                        return self.on_git_message({"type": "push"})
                self.refresh_git()

            self.in_thread(work, done)
        elif kind == "push":
            root = self.root

            def work():
                git_ready()
                info = git_info(root)
                return push(root, info), re.sub(r"^(https?://|git@)", "", info.get("remote") or "").replace(
                    ":", "/"
                ).removesuffix(".git")

            def done(res):
                (code, out, err), where = res
                ok = f"Pushed to {where}" if where else "Pushed"
                self.js("toast", ok if code == 0 else (err or out or "It did not work").splitlines()[-1][:160])
                self.refresh_git()

            self.in_thread(work, done)
        elif kind == "pull":
            self.git(["git", "pull", "--ff-only"], "Up to date")
        elif kind == "request":
            info = git_info(self.root)
            cmd = "gh pr create --fill" if info.get("host") == "github" else "glab mr create --fill --yes"
            self.show_terminal(run=cmd)
        elif kind == "railwayStatus":
            root = self.root

            def work():
                code, out, err = run([RAILWAY, "status", "--json"], cwd=root, timeout=20)
                try:
                    d = json.loads(out) if code == 0 else {}
                except Exception:
                    d = {}
                env = (d.get("environments") or {}).get("edges") or []
                services = [e["node"]["name"] for e in (d.get("services") or {}).get("edges", []) if e.get("node")]
                return {
                    "linked": bool(d),
                    "project": d.get("name"),
                    "services": services,
                    "environment": env[0]["node"]["name"] if env else None,
                }

            self.in_thread(work, lambda r: self.js("railway", r))
        elif kind in ("rwLink", "rwUp", "rwLogs", "rwOpen", "rwVars", "rwInit", "rwDomain"):
            rw = GLib.shell_quote(RAILWAY)
            self.show_terminal(
                run={
                    "rwLink": f"{rw} link",
                    "rwUp": f"{rw} up --detach",
                    "rwLogs": f"{rw} logs",
                    "rwOpen": f"{rw} open",
                    "rwVars": f"{rw} variables",
                    "rwInit": f"{rw} init",
                    "rwDomain": f"{rw} domain",
                }[kind]
            )
        elif kind == "repos":
            self.list_repos()
        elif kind == "clone":
            self.clone(msg["url"])
        elif kind == "newProject":
            self.new_project(msg.get("name", ""))
        elif kind == "webRepo":
            self.show_terminal(
                run="gh repo view --web" if git_info(self.root).get("host") == "github" else "glab repo view --web"
            )
        else:
            return False
        return True

    @staticmethod
    def _try(fn):
        try:
            return fn()
        except Exception as e:
            report()
            return e

    def watch_login(self):
        """While a sign-in runs in the terminal, check every few seconds for a minute."""
        left = [20]

        def tick():
            self.refresh_connections()
            left[0] -= 1
            return left[0] > 0

        GLib.timeout_add_seconds(4, tick)

    # --- terminal and Claude ---------------------------------------------------
    def place_terminal(self, rect):
        """Lay the terminal over the page's terminal view: rect is that view's box in CSS pixels."""
        if not rect:
            return
        w, h = self.overlay.get_allocated_width(), self.overlay.get_allocated_height()
        x, y = round(rect["x"] * ZOOM), round(rect["y"] * ZOOM)
        self.termbox.set_margin_start(x)
        self.termbox.set_margin_top(y)
        self.termbox.set_margin_end(max(0, w - x - round(rect["w"] * ZOOM)))
        self.termbox.set_margin_bottom(max(0, h - y - round(rect["h"] * ZOOM)))

    def show_terminal(self, run=None, rect=None):
        self.place_terminal(rect)
        if not self.termbox.get_visible():
            self.termbox.show()
        if not self.term_started:
            shell = os.environ.get("SHELL", "/bin/bash")
            env = [f"{k}={v}" for k, v in os.environ.items() if k not in ("COLUMNS", "LINES")]
            env += ["TERM=xterm-256color", "COLORTERM=truecolor"]
            argv = [shell, "-l"] if not run else [shell, "-lc", f"{run}; exec {shell} -l"]
            self.term.spawn_async(
                Vte.PtyFlags.DEFAULT,
                str(self.root or HOME),
                argv,
                env,
                GLib.SpawnFlags.SEARCH_PATH,
                None,
                None,
                -1,
                None,
                None,
            )
            self.term_started = True
        elif run:
            self.term.feed_child(f"{run}\r".encode())
        self.term.grab_focus()
        self.js("terminalShown", True)

    def hide_terminal(self, tell=True):
        self.termbox.hide()
        self.view.grab_focus()
        if tell:
            self.js("terminalShown", False)

    def on_shell_exit(self, *_):
        self.term_started = False
        self.hide_terminal()

    def on_term_key(self, _w, ev):
        cmd = ev.state & Gdk.ModifierType.CONTROL_MASK  # the Mac Cmd key here
        ctrl = ev.state & Gdk.ModifierType.SUPER_MASK  # the physical Ctrl key here
        k = Gdk.keyval_name(Gdk.keyval_to_lower(ev.keyval)) or ""
        if cmd and not ctrl:
            if k == "c" and self.term.get_has_selection():
                self.term.copy_clipboard_format(Vte.Format.TEXT)
                return True
            if k == "v":
                self.term.paste_clipboard()
                return True
            if k == "c":
                return False
        if ctrl and len(k) == 1 and k.isalpha():
            self.term.feed_child(bytes([ord(k.upper()) & 0x1F]))
            return True
        return False

    # --- messages ----------------------------------------------------------------
    def add_files(self, folder):
        """Copy files from anywhere into a folder of the project, chosen in Kūhaku's own file picker."""
        from kuhaku_pick import pick_command

        args = pick_command(("Add files to the project", "Add"))

        def work():
            if args:
                out = subprocess.run(args, capture_output=True, text=True).stdout
                return json.loads(out or "[]")
            return None  # outside Kūhaku: the desktop's own dialog, on the main loop

        def done(paths):
            if paths is None:
                d = Gtk.FileChooserNative.new(
                    "Add files to the project", self.win, Gtk.FileChooserAction.OPEN, "Add", None
                )
                d.set_select_multiple(True)
                paths = d.get_filenames() if d.run() == Gtk.ResponseType.ACCEPT else []
            self.copy_in(paths or [], Path(folder))

        self.in_thread(work, done)

    def copy_in(self, paths, folder):
        added = []
        for src in map(Path, paths):
            if not src.exists() or src.parent == folder:
                continue
            dest, n = folder / src.name, 2
            while dest.exists():  # never overwrite: "name 2.ext"
                dest, n = folder / f"{src.stem} {n}{src.suffix}", n + 1
            try:
                (shutil.copytree if src.is_dir() else shutil.copy2)(src, dest)
                added.append(dest)
            except OSError as e:
                self.js("toast", f"Could not add {src.name}: {e.strerror}")
        if not added:
            return
        self.js("listed", {"path": str(folder), "items": self.list_dir(folder)})
        self.js("toast", f"Added {added[0].name}" if len(added) == 1 else f"Added {len(added)} files")
        self.refresh_git()

    # --- parallel work: sessions on their own branch, Land, the queue -----------------------------
    def cwd_of(self, root, sid):
        """Where a session works: its own worktree, or the project's folder."""
        rec = self.lanes["trees"].get(sid or "")
        return Path(rec["path"]) if rec and rec["root"] == str(root) else Path(root)

    def save_lanes(self):
        try:
            lanes.save(self.lanes)
        except OSError:
            report()

    def start(self, root, sid, text, mode="auto", new=False, agent="claude", acct=None, apart=False, split=False):
        """Ask in a session: in its own worktree when it has one (or asks for one), else in the project.
        Making a worktree runs git, so it happens on a thread; the session starts when it is there."""
        root = Path(root)
        if self.runner.busy(sid) or sid in self.starting:
            return
        rec = self.lanes["trees"].get(sid)
        self.starting.add(sid)  # counted as at work from now, so the queue never starts more than there is room for
        # Helpers at once: the person's number, within the home screen's free room and the plan's limits.
        notes = [lanes.split_note(lanes.helper_cap(self.state.get("helpersAtOnce"), self.room()))] if split else []
        go = dict(
            mode=mode,
            new=new,
            autocommit=self.state.get("autoCommit", True),
            rules=self.rules_prompt(),
            agent=agent,
            acct=acct,
            model=load_prefs()["model"].get(str(root), ""),
        )
        here = " ".join([chat.TOGETHER_NOTE, *notes]) if notes else ""  # in the project's folder, with others
        if not (apart or rec):
            self.runner.send(root, sid, text, notes=here, **go)
            return

        def make():
            if rec:
                return lanes.ensure(rec)
            return lanes.create(root, sid, " ".join(text.split()[:8]))

        def made(r):
            if isinstance(r, Exception):
                self.js("toast", str(r) + " It works in the project's folder instead.")
                self.runner.send(root, sid, text, notes=here, **go)
                return
            self.lanes["trees"][sid] = r
            self.save_lanes()
            words = lanes.APART_NOTE.format(branch=r["branch"], root=root)
            self.runner.send(root, sid, text, cwd=r["path"], notes=" ".join([words, *notes]), **go)
            self.send_lanes(root)

        self.in_thread(lambda: attempt(make), made)

    def commit_on_branch(self, path, home):
        """After a turn on its own branch: commit there, with a message Claude writes. Not pushed."""

        def work_():
            run(["git", "add", "-A"], cwd=path)
            _, d, _ = run(["git", "diff", "--cached", "--stat", "-p", "--no-color"], cwd=path, timeout=30)
            if not d.strip():
                return ""
            try:
                text = chat.commit_message(path, d[:60000])
            except Exception:
                report()
                text = ""
            return lanes.commit_all(path, text or "Changes from Tsukuru")

        def done(why):
            if why:
                self.js("toast", "Not committed on its branch: " + why)
            self.send_lanes(home)

        self.in_thread(work_, done)

    def send_lanes(self, root=None):
        """The project page: its branches and where each stands, the queue, and the room for more."""
        root = Path(root or self.root or "")
        if not str(root) or str(root) == ".":
            return
        recs = [dict(r) for r in self.lanes["trees"].values() if r["root"] == str(root) and not r.get("landed")]

        def work_():
            for r in recs:
                r.update(lanes.status(r))
            return recs

        def done(recs):
            self.js(
                "lanes",
                {
                    "root": str(root),
                    "trees": recs,
                    "queue": self.lanes["queue"],
                    "paused": self.lanes["paused"],
                    "room": self.room(),
                },
            )

        self.in_thread(work_, done)

    def room(self):
        """How many more sessions may start now, by the same measure as the home screen's jobs: memory,
        the plan's limits and the person's "jobs at once" (Settings)."""
        running = len({sid for sid in list(self.runner.procs) if self.runner.busy(sid)} | self.starting)
        try:
            setting = json.loads((HOME / ".config/kuhaku/config.json").read_text()).get("max_jobs")
        except (OSError, ValueError):
            setting = None
        acct = chat.account()["id"]
        lim = work.limits(work.limits_file(acct)) or work.limits()
        free, why, resets = jobs.slots(running, jobs.max_jobs(setting), lim)
        return {"free": free, "why": why, "resets": resets, "running": running, "most": jobs.max_jobs(setting)}

    def enqueue(self, root, text, mode=None, builder=None, split=False):
        """A task for later: it starts on its own branch when there is room. One like a session at work
        is marked, so it can go to that session instead."""
        q = lanes.task(root, text, mode or "auto", builder or "", split)
        working = {sid: t for sid, t in self.runner.asked.items() if self.runner.busy(sid)}
        q["like"] = lanes.like(text, working)
        if q["like"]:
            q["likeTitle"] = chat.short(self.runner.asked.get(q["like"], ""), 60)
        self.lanes["queue"].append(q)
        self.save_lanes()
        self.js("toast", f"Queued in {Path(root).name}")
        self.pump()

    def pump(self):
        """Start what the queue holds while there is room. Called when the queue changes, when a session
        ends and when the plan's limits change; never on a timer of its own."""
        if not self.lanes["queue"]:
            return False
        room = self.room()
        busy = {sid for sid in list(self.runner.procs) if self.runner.busy(sid)} | self.starting
        for q in lanes.next_tasks(self.lanes["queue"], room["free"], busy, self.lanes["paused"]):
            if not Path(q["root"]).is_dir():
                lanes.move(self.lanes["queue"], q["id"], "drop")
                continue
            self.lanes["queue"].remove(q)
            give = q.get("give")
            if give:
                where = Path(next((r["root"] for r in self.lanes["trees"].values() if r["sid"] == give), q["root"]))
                self.js("queuedStart", {"root": str(where), "sid": give, "text": q["text"], "title": ""})
                self.start(where, give, q["text"], q["mode"], split=q.get("split"))
                continue
            sid = str(__import__("uuid").uuid4())
            b = chat.builder(self.state, q["root"], q.get("builder") or None)
            title = chat.short(" ".join(q["text"].split()), 60)
            self.js("queuedStart", {"root": q["root"], "sid": sid, "text": q["text"], "title": title})
            self.start(
                q["root"],
                sid,
                q["text"],
                q["mode"],
                new=True,
                agent=b["agent"],
                acct=b.get("acct") or None,
                apart=b["agent"] == "claude",
                split=q.get("split"),
            )
        self.save_lanes()
        if self.root:
            self.send_lanes(self.root)
        return False

    def land(self, sid):
        """Land a branch: commit what is left, merge the project's branch in, check, fast-forward, push,
        and remove the worktree. Each step is said in place; a failure stops there."""
        rec = self.lanes["trees"][sid]
        home = Path(rec["root"])
        if self.runner.busy(sid):
            return self.js("toast", "It is still working. Land it when it is done.")
        cmd = self.checks_cmd(home)

        def say(step):
            GLib.idle_add(lambda: self.js("land", {"root": str(home), "sid": sid, "state": "running", "step": step}))

        def message(path):
            _, d, _ = run(["git", "diff", "HEAD", "--stat", "-p", "--no-color"], cwd=path, timeout=30)
            try:
                return chat.commit_message(path, d[:60000])
            except Exception:
                report()
                return ""

        def go():
            git_ready()
            return lanes.land(
                rec,
                (lambda path: work.run_checks(path, cmd)) if cmd else (lambda path: None),
                message,
                lambda root: push(root, git_info(root)),
                say,
            )

        def done(res):
            if isinstance(res, Exception):
                res = {"ok": False, "step": "home", "said": str(res)}
            self.js("land", dict(res, root=str(home), sid=sid, state="done" if res["ok"] else "fail"))
            self.save_lanes()
            self.send_lanes(home)
            if self.root and home == self.root:
                self.refresh_git()
                self.on_message(None, None, {"type": "sessions"})

        self.js("land", {"root": str(home), "sid": sid, "state": "running", "step": "commit"})
        self.in_thread(lambda: attempt(go), done)

    def drop_tree(self, sid):
        """Throw a branch's work away (the page has asked): the worktree and the branch go."""
        rec = self.lanes["trees"][sid]
        if self.runner.busy(sid):
            self.runner.stop(sid)

        def done(r):
            if isinstance(r, Exception):
                self.js("toast", str(r))
            else:
                self.js("toast", f"Dropped {rec['branch']}")
            self.save_lanes()
            self.send_lanes(Path(rec["root"]))

        self.in_thread(lambda: attempt(lambda: lanes.remove(rec, force=True)), done)

    def send_share(self):
        """How much of the plan's session limit the parallel work used: branches and helpers, read
        from the transcripts by tsukuru_cost.py in its own process (the same counts as History)."""
        if time.time() - self.share_at < 20:
            return
        self.share_at = time.time()
        acct = chat.account()
        lim = work.limits(work.limits_file(acct["id"])) or work.limits() or {}
        ses = lim.get("session") or {}
        if not ses.get("resets"):
            return
        from datetime import datetime

        since = datetime.fromisoformat(ses["resets"]).timestamp() - 5 * 3600
        projects = accounts.config_dir(acct) / "projects"
        trees = [chat.project_dir(r["path"], acct).name for r in self.lanes["trees"].values()]
        mine = {chat.project_dir(p, acct).name for p in self.state.get("recent", [])}

        def work_():
            r = subprocess.run(
                [
                    "nice",
                    sys.executable,
                    str(HERE / "tsukuru_cost.py"),
                    "--share",
                    str(since),
                    str(projects),
                    json.dumps({"trees": trees, "mine": sorted(mine)}),
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            return json.loads(r.stdout or "{}")

        def done(d):
            if isinstance(d, Exception) or not d:
                return
            self.js("share", dict(d, acct=acct["id"], percent=ses.get("percent") or 0))

        self.in_thread(lambda: attempt(work_), done)

    def send_splits(self, root):
        """What splitting into helpers did in a project: each split's time saved and tokens, read from
        the transcripts by tsukuru_cost.py in its own process (the same counts as History), and a
        word when splits keep costing more than they save."""
        root = Path(root)
        trees = {r["sid"]: r["path"] for r in self.lanes["trees"].values() if r["root"] == str(root)}

        def work_():
            lst = chat.with_digests(root, self.sessions(root, limit=400, with_closed=True), trees)
            return [dict(s, sid=x["id"]) for x in lst for s in (x.get("d") or {}).get("splits") or []]

        def done(found):
            if isinstance(found, Exception):
                return
            found.sort(key=lambda s: s["at"])
            self.js("splits", {"root": str(root), "splits": found[-12:], "verdict": lanes.split_verdict(found)})

        self.in_thread(lambda: attempt(work_), done)

    # --- tasks handed over from the home screen (tsukuru --task) ---------------------------------
    def watch_inbox(self):
        INBOX.mkdir(parents=True, exist_ok=True)
        PIDFILE.write_text(str(os.getpid()))
        self.inbox_monitor = Gio.File.new_for_path(str(INBOX)).monitor_directory(Gio.FileMonitorFlags.NONE, None)
        self.inbox_monitor.connect("changed", lambda *_: GLib.timeout_add(150, lambda: self.take_tasks() or False))
        self.take_tasks()

    def take_tasks(self):
        for f in sorted(INBOX.glob("*.json")):
            try:
                task = json.loads(f.read_text())
                f.unlink()
            except Exception:
                report()
                continue
            folder = Path(task.get("dir") or "").expanduser()
            if not folder.is_dir() or not (task.get("text") or "").strip():
                continue
            if task.get("queue"):
                self.enqueue(folder.resolve(), task["text"], task.get("mode"), task.get("ai"), task.get("split"))
                continue
            if not self.root or folder.resolve() != self.root:
                self.open_project(str(folder))
            b = chat.builder(self.state, self.root, task.get("ai"))
            self.win.present()
            self.js(
                "task",
                {"root": str(self.root), "text": task["text"], "builder": b["id"], "mode": task.get("mode") or ""},
            )

    def sessions(self, root, limit=14, with_closed=False):
        """A project's sessions, those on their own branch too (Claude keeps those by their worktree)."""
        names, closed = self.state.get("names"), set(self.state.get("closed", []))
        out = chat.sessions(root, limit, names, closed, with_closed=with_closed)
        for rec in [r for r in self.lanes["trees"].values() if r["root"] == str(root)]:
            for x in chat.sessions(rec["path"], 3, names, closed, with_closed=with_closed):
                if x["id"] == rec["sid"]:
                    x["branch"] = "" if rec.get("landed") else rec["branch"]
                    x["landed"] = bool(rec.get("landed"))
                    out.append(x)
        out.sort(key=lambda x: x["at"], reverse=True)
        return out[:limit]

    def on_message(self, _m, result, msg=None):
        try:
            msg = msg or json.loads(result.get_js_value().to_string())
        except Exception:
            report()
            return
        kind = msg.get("type")
        if os.environ.get("TSUKURU_DEBUG"):
            print("tsukuru: message", kind, flush=True)
        if self.on_git_message(msg) or self.on_code(msg):
            return
        if kind == "ready":
            self.on_ready()
        elif kind == "openProject":
            self.open_project(msg["path"])
        elif kind == "ask" and self.root:
            sid, new = msg.get("sid"), bool(msg.get("isNew"))
            if new:
                old, sid = sid, str(__import__("uuid").uuid4())
                self.js("started", {"old": old, "sid": sid})
            apart = new and msg.get("apart") and (msg.get("agent") or "claude") == "claude"
            self.start(
                self.root,
                sid,
                msg["text"],
                msg.get("mode") or "auto",
                new=new,
                agent=msg.get("agent") or "claude",
                acct=msg.get("acct") or None,
                apart=bool(apart),
                split=bool(msg.get("split")),
            )
        elif kind == "setApart" and msg.get("root"):
            self.state.setdefault("apart", {})[msg["root"]] = bool(msg.get("on"))
            save_state(self.state)
        elif kind == "lanes" and self.root:
            self.send_lanes(self.root)
            self.send_share()
            self.send_splits(self.root)
        elif kind == "land" and msg.get("sid") in self.lanes["trees"]:
            self.land(msg["sid"])
        elif kind == "dropTree" and msg.get("sid") in self.lanes["trees"]:
            self.drop_tree(msg["sid"])
        elif kind == "queue" and self.root and (msg.get("text") or "").strip():
            self.enqueue(self.root, msg["text"], msg.get("mode"), msg.get("builder"), msg.get("split"))
        elif kind == "queueMove":
            if msg.get("how") == "pause":
                self.lanes["paused"] = not self.lanes["paused"]
            elif msg.get("how") == "give":
                q = next((x for x in self.lanes["queue"] if x["id"] == msg.get("id")), None)
                if q and q.get("like"):
                    q["give"] = q["like"]
            else:
                lanes.move(self.lanes["queue"], msg.get("id"), msg.get("how"))
            self.save_lanes()
            self.pump()
            if self.root:
                self.send_lanes(self.root)
        elif kind == "stop":
            self.runner.stop(msg.get("sid"))
        elif kind == "history" and self.root:
            root, sid = self.root, msg["sid"]
            where = self.cwd_of(root, sid)
            self.in_thread(
                lambda: chat.history(where, sid),
                lambda b: self.js("history_", {"root": str(root), "sid": sid, "blocks": b}),
            )
        elif kind == "sessions" and self.root:
            root = self.root
            self.in_thread(
                lambda: self.sessions(root), lambda lst: self.js("sessions", {"root": str(root), "list": lst})
            )
        elif kind == "usage":  # the list of AIs is open: how much of each plan is used, now
            self.in_thread(self.runner.refresh_usage, lambda _: None)
        elif kind == "setBuilder" and msg.get("root"):
            # The project's own default: new sessions in it, and tasks the home screen hands it, use this AI.
            b = chat.builder(self.state, msg["root"], msg.get("id"))
            set_pref("builder", msg["root"], b["id"])
            self.js("builderSet", {"root": msg["root"], "id": b["id"], "quiet": bool(msg.get("quiet"))})
        elif kind == "setModel" and msg.get("root"):
            # The Claude model a project builds with, from the next message on, in every Claude session there.
            m = msg.get("model") if msg.get("model") in chat.MODELS else ""
            set_pref("model", msg["root"], m)
            self.js("modelSet", {"root": msg["root"], "model": m})
        elif kind == "browse":
            from kuhaku_pick import pick_command

            args = pick_command(("Show the AI a file", "Choose"))

            def chosen():
                if not args:
                    return []
                return json.loads(subprocess.run(args, capture_output=True, text=True).stdout or "[]")

            self.in_thread(chosen, lambda paths: self.js("browsed", paths))
        elif kind == "addFiles" and self.root:
            self.add_files(msg.get("dir") or str(self.root))
        elif kind == "useAccount":
            # The same choice as Settings › AI › dev tools: new sessions start with it, older ones keep theirs.
            accounts.set_for("dev", msg["id"])
            acct = chat.account()
            self.js("account", {"id": acct["id"], "label": accounts.label(acct)})
        elif kind == "setRule":
            off = set(self.state.get("rulesOff") or [])
            (off.discard if msg.get("on") else off.add)(msg["key"])
            self.state["rulesOff"] = sorted(off)
            save_state(self.state)
            self.send_rules()
        elif kind == "commitAnyway" and self.root:
            self.auto_commit(self.root)
        elif kind == "now":
            self.in_thread(self.now_list, lambda lst: self.js("nowElsewhere", lst))
        elif kind == "comments" and self.root:
            root, urls = self.root, msg.get("urls") or []

            def found():
                notes = work.comments_for(root, urls)
                return {"root": str(root), "list": notes, "prompt": work.comments_prompt(notes) if notes else ""}

            self.in_thread(found, lambda d: self.js("comments", d))
        elif kind == "setChecks" and self.root:
            self.state.setdefault("checks", {})[str(self.root)] = (msg.get("cmd") or "").strip()
            save_state(self.state)
            self.js("checksCmd", {"root": str(self.root), "cmd": self.checks_cmd(self.root)})
        elif kind == "runChecks" and self.root:
            where = self.cwd_of(self.root, msg.get("sid"))
            self.after_turn(where, msg.get("sid"), force=True, home=self.root if where != self.root else None)
        elif kind == "allSessions" and self.root:
            root = self.root
            trees = {r["sid"]: r["path"] for r in self.lanes["trees"].values() if r["root"] == str(root)}

            def shown(lst):
                self.js("allSessions", {"root": str(root), "list": lst})
                # Then the unnamed ones get a short name, and History redraws with it.
                self.in_thread(
                    lambda: chat.name_sessions(lst),
                    lambda got: got and self.js("histNames", {"root": str(root), "names": got}),
                )

            self.in_thread(
                lambda: chat.with_digests(root, self.sessions(root, limit=400, with_closed=True), trees), shown
            )
        elif kind == "renameSession" and self.root and (msg.get("title") or "").strip():
            title = " ".join(msg["title"].split())[:120]
            self.state.setdefault("names", {})[msg["sid"]] = title
            save_state(self.state)
            try:
                chat.rename(self.cwd_of(self.root, msg["sid"]), msg["sid"], title)
            except OSError:
                report()
            self.on_message(None, None, {"type": "sessions"})
        elif kind in ("closeSession", "reopenSession") and self.root:
            closed = set(self.state.get("closed", []))
            (closed.add if kind == "closeSession" else closed.discard)(msg["sid"])
            self.state["closed"] = sorted(closed)[-2000:]
            save_state(self.state)
            self.on_message(None, None, {"type": "sessions"})
        elif kind == "pages" and self.root:
            self.pages()
        elif kind == "diff" and self.root:
            self.diff(msg["path"])
        elif kind == "commitMsg" and self.root:
            root = self.root

            def write_msg():
                has_head = run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=root)[0] == 0
                run(["git", "add", "-A", "-N"], cwd=root)  # untracked files show in the diff too
                _, d, _ = run(
                    ["git", "diff", "HEAD" if has_head else "--cached", "--stat", "-p", "--no-color"],
                    cwd=root,
                    timeout=30,
                )
                try:
                    return chat.commit_message(root, d)
                except Exception:
                    report()
                    return ""

            def done(text):
                self.js("commitMsg", text)
                if not text:
                    self.js("toast", "Claude could not write it this time")

            self.in_thread(write_msg, done)
        elif kind == "openUrl":
            subprocess.Popen(
                [str(HOME / ".local/bin/mado"), msg["url"]],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif kind == "list":
            self.js("listed", {"path": msg["path"], "items": self.list_dir(msg["path"])})
        elif kind == "read":
            p = msg["path"]
            self.read(p if os.path.isabs(p) else str(self.root / p))
        elif kind == "write":
            self.write(msg["path"], msg["text"])
        elif kind == "openTabs" and self.root:
            self.state.setdefault("open", {})[str(self.root)] = msg.get("paths", [])[:20]
            save_state(self.state)
        elif kind == "newFile" or kind == "newFolder":
            folder = msg.get("dir") or self.root
            if not folder:
                return
            base = Path(folder)
            target = base / msg["name"].strip()
            try:
                if kind == "newFolder":
                    target.mkdir(parents=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.touch(exist_ok=False)
            except OSError as e:
                return self.js("toast", f"Could not create {target.name}: {e.strerror}")
            self.js("listed", {"path": str(base), "items": self.list_dir(base)})
            if kind == "newFile":
                self.read(str(target))
        elif kind == "trash":
            try:
                Gio.File.new_for_path(msg["path"]).trash(None)
                self.js("toast", f"Moved {Path(msg['path']).name} to the Trash")
                parent = str(Path(msg["path"]).parent)
                self.js("listed", {"path": parent, "items": self.list_dir(parent)})
            except GLib.Error as e:
                self.js("toast", f"Could not move it to the Trash: {e.message}")
        elif kind == "terminal":
            if msg.get("show"):
                self.show_terminal(rect=msg.get("rect"))
            elif msg.get("rect"):
                self.place_terminal(msg["rect"])
            else:
                self.hide_terminal(tell=False)
        elif kind == "files" and self.root:
            self.js("allFiles_", self.all_files())
        elif kind == "reveal":
            subprocess.Popen([str(HOME / ".local/bin/miru"), msg["path"]], start_new_session=True)
        elif kind == "minimize":
            self.win.iconify()
        elif kind == "quit":
            self.win.close()
        elif kind == "quitNow":
            self.win.destroy()

    def on_policy(self, _v, decision, kind):
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            uri = decision.get_navigation_action().get_request().get_uri()
            if uri.startswith(("http://", "https://")) and not re.match(
                r"https?://(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])[:/]", uri
            ):
                subprocess.Popen([str(HOME / ".local/bin/mado"), uri], start_new_session=True)
                decision.ignore()
                return True
        return False

    def on_delete(self, *_):
        # Ask the page: it says whether something is unsaved.
        self.js("wantsToQuit")
        return True

    def on_key(self, _w, ev):
        cmd = ev.state & Gdk.ModifierType.CONTROL_MASK
        shift = ev.state & Gdk.ModifierType.SHIFT_MASK
        k = Gdk.keyval_name(Gdk.keyval_to_lower(ev.keyval)) or ""
        if cmd and k == "grave":
            self.js("toggleTerminal")
            return True
        if cmd and shift and k == "l":
            self.view.grab_focus()
            self.js("focusPrompt")
            return True
        if cmd and k == "q":
            self.js("wantsToQuit")
            return True
        if self.term.has_focus() and cmd and k in ("1", "e", "j", "n", "o"):
            self.view.grab_focus()
            if k in ("e", "j"):  # leave the terminal for that view
                self.js("setView", {"e": "files", "j": "now"}[k])
                return True
            return k not in ("n", "o")
        return False


def attempt(fn):
    """fn(), or the exception it raised: a LaneError is the person's to act on, anything else a fault."""
    try:
        return fn()
    except lanes.LaneError as e:
        return e
    except Exception as e:
        report()
        return e


def claude_projects(skip=()):
    """Every folder Claude Code has worked in (any Claude account), newest first: Tsukuru takes them over
    as they are, with their conversations, the way Cursor imports projects."""
    seen: dict = {}
    roots = [HOME / ".claude" / "projects"] + list((HOME / ".claude-accounts").glob("*/projects"))
    for base in roots:
        for d in base.glob("*") if base.is_dir() else []:
            logs = sorted(d.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)
            if not logs:
                continue
            cwd = None
            try:
                with open(logs[0], errors="ignore") as fh:
                    for line in fh:
                        m = re.search(r'"cwd":"([^"]+)"', line)
                        if m:
                            cwd = m.group(1)
                            break
            except OSError:
                continue
            if cwd and Path(cwd).is_dir() and cwd != str(HOME) and cwd not in skip:
                seen[cwd] = max(seen.get(cwd, 0), logs[0].stat().st_mtime)
    return [{"path": p, "when": t} for p, t in sorted(seen.items(), key=lambda x: -x[1])][:16]


def shutil_which(name):

    return shutil.which(name)


INBOX = HOME / ".local/state/kuhaku/tsukuru-inbox"
PIDFILE = HOME / ".local/state/kuhaku/tsukuru.pid"


def running():
    try:
        pid = int(PIDFILE.read_text())
        return "tsukuru" in Path(f"/proc/{pid}/cmdline").read_text()
    except (OSError, ValueError):
        return False


def command_line(argv):
    """tsukuru --task FOLDER "what to do" [--ai work|personal|chatgpt|gemini] [--mode plan]: hand a task to
    Tsukuru. It opens the project and starts a new session with the project's default AI, or the one named.
    tsukuru --which FOLDER: the AI that project builds with. tsukuru --ais: every AI that can build.
    Returns None when the window should open as usual."""
    import argparse

    ap = argparse.ArgumentParser(prog="tsukuru", add_help=True)
    ap.add_argument("folder", nargs="?")
    ap.add_argument("text", nargs="?")
    ap.add_argument("--task", action="store_true", help="start a new session in FOLDER with TEXT")
    ap.add_argument("--queue", action="store_true", help="add TEXT to FOLDER's queue: it starts on its own branch")
    ap.add_argument("--split", action="store_true", help="allow Claude to split the task into helpers")
    ap.add_argument("--ai", help="who builds: work, personal, chatgpt, gemini, or an id from --ais")
    ap.add_argument("--mode", choices=("auto", "plan", "ask"), help="auto (default), plan, or ask first")
    ap.add_argument("--which", action="store_true", help="print the AI FOLDER builds with")
    ap.add_argument("--ais", action="store_true", help="print every AI that can build")
    ap.add_argument("--set-default", metavar="AI", help="make AI the default for FOLDER")
    a = ap.parse_args(argv)
    if a.ais:
        for b in chat.builders():
            print(f"{b['id']}\t{b['label']}")
        return 0
    a.task = a.task or a.queue
    if not (a.task or a.which or a.set_default):
        return None
    if not a.folder or not Path(a.folder).expanduser().is_dir():
        print("tsukuru: give a project folder", file=sys.stderr)
        return 2
    root = str(Path(a.folder).expanduser().resolve())
    st = load_state()
    if a.set_default:
        b = chat.find_builder(a.set_default)
        if not b:
            print(f"tsukuru: no AI called {a.set_default!r}; see tsukuru --ais", file=sys.stderr)
            return 2
        set_pref("builder", root, b["id"])
        print(f"{Path(root).name} now builds with {b['label']}")
        return 0
    if a.which:
        print(chat.builder(st, root)["label"])
        return 0
    if not (a.text or "").strip():
        print("tsukuru: say what to do", file=sys.stderr)
        return 2
    b = chat.find_builder(a.ai) if a.ai else None
    if a.ai and not b:
        print(f"tsukuru: no AI called {a.ai!r}; see tsukuru --ais", file=sys.stderr)
        return 2
    b = b or chat.builder(st, root)
    INBOX.mkdir(parents=True, exist_ok=True)
    tmp = INBOX / f".{os.getpid()}.tmp"
    tmp.write_text(
        json.dumps(
            {"dir": root, "text": a.text, "ai": b["id"], "mode": a.mode or "", "queue": a.queue, "split": a.split}
        )
    )
    tmp.rename(INBOX / f"{time.time():.6f}.json")
    print(f"{'Queued in' if a.queue else 'Handed to'} Tsukuru: {Path(root).name}, with {b['label']}")
    if not running():
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), root],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    if len(sys.argv) > 1 and sys.argv[1].startswith("-") or {"--task", "--queue", "--which"} & set(sys.argv):
        said = command_line(sys.argv[1:])
        if said is not None:
            sys.exit(said)
    arg = sys.argv[1] if len(sys.argv) > 1 else None
    if arg and arg.startswith("file://"):
        from urllib.parse import unquote, urlparse

        arg = unquote(urlparse(arg).path)
    if arg and Path(arg).is_file():
        arg = str(Path(arg).parent)
    Tsukuru(arg)
    Gtk.main()
