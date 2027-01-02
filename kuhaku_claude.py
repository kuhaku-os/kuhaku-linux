"""Questions as jobs: each tab runs Claude Code in the background (claude -p, stream-json), names itself, finishes with an answer, and can be continued.

A part of the Kuhaku window class (kuhaku.py), kept here by subject."""

import json
import os
import re
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import GLib

import claude_accounts as accounts
import claude_models
import home_ai
import jobs
import keepawake
import kuhaku_cap
import kuhaku_context
import kuhaku_warm
from kuhaku_base import Home
from kuhaku_config import ANSWERS_FILE, HOME, LOG_FILE, STATE_DIR, SYSTEM_PROMPT, VOICE_PROMPT
from kuhaku_log import report
from kuhaku_system import describe, helper_times, note_limits, opened, plan_limits, track_helpers

SIGNED_OUT = (
    "Failed to authenticate",
    "auth login",
    "reached its time limit",
    "OAuth token has expired",
    "Invalid API key",
    "Not logged in",
    "not logged in",
    "Please run /login",
)
# How long Claude's helpers took before (seconds, the last 40): the guess of time left comes from it.
HELPER_TIMES = STATE_DIR / "helper-times.json"
# Claude Code alone stops helpers still working 10 minutes after Claude's last words; a tab waits
# for them (up to four hours) and shows them meanwhile, so "when they finish, I'll…" comes true.
BG_WAIT_MS = str(4 * 3600 * 1000)


def past_helper_times():
    try:
        return [float(x) for x in json.loads(HELPER_TIMES.read_text())][-40:]
    except (OSError, ValueError, TypeError):
        return []


def note_helper_time(seconds):
    try:
        HELPER_TIMES.write_text(json.dumps((past_helper_times() + [round(seconds)])[-40:]))
    except OSError:
        report()


def signed_out(text):
    """Claude Code's words when it is not signed in, or its sign-in has ended."""
    return any(k in text for k in SIGNED_OUT)


class ClaudeJobs(Home):
    def ask_new_tab(self, text):
        """A job from another app: a new tab of its own, started at once, with Kūhaku in front."""
        cur = self.tabs.get(self.tabs.current)
        cur["session_id"] = self.state.get("session_id")
        self.tabs.new()
        self.state["session_id"] = None
        self.tabs.save()
        self.save_state()
        subprocess.run(["wmctrl", "-k", "on"], capture_output=True)
        self.window.present()
        self.js("if (page) closePage(); if (panel) closePanel()")
        self.restore_tab()
        self.push_tabs()
        self.ask(text)
        self.push_tabs()
        self.restore_tab()
        return False

    def ask_quietly(self, text, origin=""):
        """A job from another app that shows its own progress (Mado's comments): a new tab that
        starts at once and stays in the tab row until it is finished and closed, while the
        tab in front and the window stay as they are."""
        text = text.strip()
        if not text:
            return False
        t = self.tabs.blank()
        t["origin"] = str(origin)[:80]
        self.tabs.tabs.append(t)
        self.ask(text, tab=t)
        self.push_tabs()
        return False

    def continue_thread(self, session_id, agent=""):
        """A finished conversation comes back as a tab (the one it lives in, if still open), ready for the next question."""
        cur = self.tabs.get(self.tabs.current)
        cur["session_id"] = self.state.get("session_id")
        tab = next((t for t in self.tabs.tabs if t.get("session_id") == session_id), None)
        if tab:
            self.tabs.current = tab["id"]
        else:
            tab = self.tabs.new()
            tab.update(session_id=session_id, agent=agent if agent.startswith(("acct:", "model:", "agent:")) else "")
            past = next((r for r in reversed(self.load_runs()) if r.get("session_id") == session_id), None)
            if past:
                tab["title"] = past.get("title") or jobs.title_of(past.get("question") or "")
                tab["answer"] = {
                    "question": past.get("question", ""),
                    "answer": past.get("answer", ""),
                    "error": past.get("outcome") == "error",
                    "time": int(past.get("end") or 0),
                    "tab": tab["id"],
                }
        self.state["session_id"] = session_id
        self.tabs.save()
        self.save_state()
        subprocess.run(["wmctrl", "-k", "on"], capture_output=True)
        self.window.present()
        self.js("if (page) closePage(); if (panel) closePanel()")
        self.restore_tab()
        self.push_tabs()
        return False

    def load_runs(self):
        try:
            return [json.loads(l) for l in jobs.RUNS_FILE.read_text().splitlines() if l.strip()]
        except Exception:
            report()
            return []

    # --- Claude -----------------------------------------------------------
    def ask(self, text, voice=False, tab=None):
        """A question goes into the open tab's place in the line; schedule() starts it when there is room."""
        text = text.strip()
        tab = tab or self.tabs.get(self.tabs.current)
        if not text or tab["status"] in ("running", "queued"):
            return
        at, text = jobs.parse_when(text)
        tab.update(question=text, status="queued", queued=time.time(), at=at, note=None, unseen=False, voice=voice)
        if not tab["title"]:
            tab["title"] = jobs.title_of(text)
        if not tab.get("named"):
            # Every new job in a tab names it afresh (a tab that lives all day is not still its first job);
            # a name you gave the tab yourself stays.
            threading.Thread(target=self.name_tab, args=(tab["id"], text), daemon=True).start()
        self.tabs.save()
        self.schedule()

    def name_tab(self, tab_id, text):
        """Claude (the quick one, without tools) gives a new job a short name while it starts."""
        try:
            r = subprocess.run(
                [
                    self.claude,
                    "-p",
                    "--model",
                    "haiku",
                    "--tools",
                    "",
                    "--no-session-persistence",
                    "--system-prompt",
                    "Name the task you are given. Reply with only a title of one to "
                    "four words in the task's language: no quotes, no full stop, nothing else.",
                ],
                input=text[:3000],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=str(HOME),
                env=accounts.env(),
            )
            name = (r.stdout.strip().splitlines() or [""])[0].strip(" \"'.*") if r.returncode == 0 else ""
        except Exception:
            name = ""
        if name and len(name) <= 40:
            GLib.idle_add(self.set_title, tab_id, name)

    def set_title(self, tab_id, name):
        tab = self.tabs.get(tab_id)
        if tab and not tab.get("named"):
            tab["title"] = name
            self.tabs.save()
            self.push_tabs()
        return False

    def agent_choices(self):
        """Who can do a tab's job: Claude, its quicker models, your own Claude agents, other accounts."""
        # Which version each choice really is: what Claude Code said it started, else today's latest.
        # Which version each choice is: what Claude Code says it offers today, else what it last
        # started, else the latest we knew of.
        now = claude_models.resolved()
        seen = {
            **(self.state.get("models") or {}),
            **{
                k: now[a]
                for k, a in (
                    ("", "default"),
                    ("model:opus", "opus"),
                    ("model:fable", "fable"),
                    ("model:sonnet", "sonnet"),
                    ("model:haiku", "haiku"),
                )
                if now.get(a)
            },
        }
        default = self.config.get("model") or seen.get("") or "claude-opus-5-6"
        out = [
            {
                "id": "",
                "name": jobs.model_label(default),
                "about": "the default; most capable, for building and hard problems",
            },
            {
                "id": "model:fable",
                "name": jobs.model_label(seen.get("model:fable") or "claude-fable-5-2"),
                "about": "another Claude model, for a different take on a job",
            },
            {
                "id": "model:sonnet",
                "name": jobs.model_label(seen.get("model:sonnet") or "claude-sonnet-5-5"),
                "about": "quick and capable, for everyday jobs; lighter on your plan",
            },
            {
                "id": "model:haiku",
                "name": jobs.model_label(seen.get("model:haiku") or "claude-haiku-5-5"),
                "about": "the fastest, for short simple jobs; lightest on your plan",
            },
        ]
        if not out[0]["name"].startswith("Opus"):  # another default (Settings → AI): Opus is still a choice
            opus = jobs.model_label(seen.get("model:opus") or "claude-opus-5-6")
            out.insert(1, {"id": "model:opus", "name": opus, "about": "most capable, for building and hard problems"})
            out[0]["about"] = "the default, chosen in Settings"
        for f in sorted((accounts.config_dir() / "agents").glob("*.md")):
            head = f.read_text(errors="ignore")[:2000]
            m = re.search(r"^name:\s*(.+)$", head, re.M)
            d = re.search(r"^description:\s*(.+)$", head, re.M)
            name = m.group(1).strip().strip("\"'") if m else f.stem
            out.append(
                {
                    "id": "agent:" + name,
                    "name": name.replace("-", " ").capitalize(),
                    "about": "your agent" + (": " + d.group(1).strip().strip("\"'")[:90] if d else ""),
                }
            )
        accts = accounts.ready()  # an account that is not signed in cannot do a job
        if len(accts) > 1:
            out += [
                {
                    "id": "acct:" + a["id"],
                    "name": accounts.KINDS[accounts.kind(a)]["label"] + " · " + a["name"],
                    "about": (
                        jobs.model_label(default) + " in your " + a["name"] + " account"
                        if accounts.kind(a) == "claude"
                        else "this tab asks " + accounts.label(a)
                    ),
                }
                for a in accts
            ]
        return out

    def argv_for(self, tab, acct=None):
        a = accounts.pick(ident=acct, purpose="home")
        k = accounts.kind(a)
        if (tab.get("session_kind") or "claude") != k:
            tab["session_id"] = None  # a conversation lives with one AI; another starts afresh
        tab["session_kind"] = k
        if k != "claude":
            local = []
            if k == "local":
                local = ["--oss", "--local-provider", "ollama"]
                local += ["-m", accounts.local_model()] if accounts.local_model() else []
            return home_ai.argv(
                k,
                accounts.exe(k),
                tab["question"],
                SYSTEM_PROMPT + (VOICE_PROMPT if tab.get("voice") else ""),
                tab.get("session_id"),
                self.config.get("permission_mode") != "bypassPermissions",
                local,
            )
        argv = [
            self.claude,
            "-p",
            tab["question"],
            "--output-format",
            "stream-json",
            "--verbose",
            "--append-system-prompt",
            SYSTEM_PROMPT + (VOICE_PROMPT if tab.get("voice") else ""),
        ]
        if self.config.get("permission_mode"):
            argv += ["--permission-mode", self.config["permission_mode"]]
        tools = list(self.config.get("allowed_tools") or [])
        if self.config.get("permission_mode") != "bypassPermissions":
            # Kūhaku cannot show a permission prompt, so anything short of "Anything,
            # without asking" is careful: no commands at all, rather than commands unasked.
            tools = [t for t in tools if t != "Bash" and not t.startswith("Bash(")]
            argv += ["--disallowedTools", "Bash"]
        if tools:
            argv += ["--allowedTools", " ".join(tools)]
        kind, _, name = (tab.get("agent") or "").partition(":")
        if kind == "model":
            argv += ["--model", name]
        elif self.config.get("model"):
            argv += ["--model", self.config["model"]]
        if kind == "agent":
            argv += ["--agent", name]
        if tab.get("session_id"):
            argv += ["--resume", tab["session_id"]]
        return argv

    def tab_account(self, tab):
        """The account that does a tab's job: the one chosen for it, else the home screen's."""
        acct = (tab.get("agent") or "")[5:] if (tab.get("agent") or "").startswith("acct:") else None
        if acct and acct not in {a["id"] for a in accounts.ready()}:
            acct = None  # chosen before it was signed in (or signed out since): the home's AI does it
        return acct or accounts.pick(purpose="home")["id"]

    def schedule(self):
        """Start what the line allows: memory, and the plan of the account that does each job."""
        waiting = self.tabs.waiting()
        running = self.tabs.running()
        room, why, _ = jobs.slots(len(running), jobs.max_jobs(self.config.get("max_jobs")), None)

        def plan_of(tab):
            # Only a Claude account has a plan to wait for, and only its own: a used-up personal
            # plan never holds back a job on the work account, Codex or Gemini.
            acct = self.tab_account(tab)
            return acct, plan_limits(acct) if accounts.kind(accounts.pick(ident=acct)) == "claude" else None

        starting, held = jobs.pick_starts(waiting, room, {t.get("account") for t in running}, plan_of)
        for tab, acct in starting:
            tab.update(status="running", note=None, account=acct)
            self.live[tab["id"]] = {"activity": [], "tokens": None}
            threading.Thread(
                target=self.run_claude, args=(self.argv_for(tab, acct), tab["question"], tab["id"], acct), daemon=True
            ).start()
        several = len([a for a in accounts.ready() if accounts.kind(a) == "claude"]) > 1
        for tab in waiting:
            if tab["id"] not in held:
                continue
            reason, resets = held[tab["id"]]
            if reason is None:
                tab["note"] = "Waiting for memory" if why == "memory" else "In line"
                continue
            back = ""
            if resets:
                try:
                    back = " until " + datetime.fromisoformat(resets.replace("Z", "+00:00")).astimezone().strftime(
                        "%H:%M"
                    )
                except ValueError:
                    pass
            whose = accounts.pick(ident=self.tab_account(tab))["name"] + " " if several else ""
            tab["note"] = f"Waiting for your {whose}Claude plan{back}" + (
                " · put it first to start" if reason == "first" else ""
            )
        self.tabs.save()
        self.push_tabs()
        return True

    def push_tabs(self):
        self.send("setTabs", dict(self.tabs.public(), agents=self.agent_choices()))
        self.send("setAccount", self.account_status())  # the switcher shows who answers the open tab

    def restore_tab(self):
        """The open tab as it is: working (with what Claude has done so far), waiting, or at rest."""
        tab = self.tabs.get(self.tabs.current)
        live = self.live.get(tab["id"]) or {}
        self.send(
            "restoreTab",
            {
                "id": tab["id"],
                "status": tab["status"],
                "question": tab.get("question", ""),
                "activity": live.get("activity", []),
                "tokens": live.get("tokens"),
                "helpers": self.helpers_view(tab["id"]) if live.get("helpers") else None,
                "answer": tab.get("answer"),
                "draft": tab.get("draft", ""),
                "next": tab.get("next", ""),
            },
        )

    def tab_action(self, msg):
        action, ident = msg.get("action"), msg.get("id")
        cur = self.tabs.get(self.tabs.current)
        cur["session_id"] = self.state.get("session_id")
        if "draft" in msg:  # what was typed in the tab being left stays with it
            cur.update(draft=str(msg.get("draft") or "")[:20000], next=str(msg.get("next") or "")[:20000])
        t = self.tabs.get(ident)
        if action == "new":
            self.tabs.new()
        elif action == "open" and self.tabs.get(ident):
            self.tabs.current = ident
        elif action == "close" and self.tabs.get(ident):
            self.cancel(ident)
            if t.get("anon"):
                acct = next((a for a in accounts.load()["accounts"] if "acct:" + a["id"] == t.get("agent")), None)
                jobs.erase_session(accounts.config_dir(acct), t.get("session_id"))
            self.tabs.close(ident)
        elif action == "anon" and t and t["status"] not in ("running", "queued"):
            # Into or out of anonymous: a fresh conversation, and an anonymous one is erased.
            if t.get("anon"):
                acct = next((a for a in accounts.load()["accounts"] if "acct:" + a["id"] == t.get("agent")), None)
                jobs.erase_session(accounts.config_dir(acct), t.get("session_id"))
            t.update(anon=not t.get("anon"), session_id=None, answer=None)
        elif action == "first" and self.tabs.get(ident):
            t = self.tabs.get(ident)
            t["priority"] = jobs.NORMAL if t.get("priority") == jobs.FIRST else jobs.FIRST
        elif action == "now" and t:
            t["at"] = None
        elif action == "rename" and t:
            title = re.sub(r"\s+", " ", str(msg.get("title") or "")).strip()[:60]
            t.update(title=title or jobs.title_of(t.get("question") or ""), named=bool(title))
        elif action == "agent" and t and t["status"] not in ("running", "queued"):
            agent = str(msg.get("agent") or "")
            if agent.startswith("acct:") != (t.get("agent") or "").startswith("acct:") or (
                agent.startswith("acct:") and agent != t.get("agent")
            ):
                t["session_id"] = None  # a conversation lives in one account; another starts afresh
            t["agent"] = agent
        tab = self.tabs.get(self.tabs.current)
        tab["unseen"] = False
        self.state["session_id"] = tab.get("session_id")
        self.tabs.save()
        self.save_state()
        if action in ("new", "open", "close"):
            self.restore_tab()
        self.schedule()

    def run_claude(self, argv, question, tab_id, acct=None):
        # A question about "this" carries a note of what was in front (kuhaku_context).
        extra = kuhaku_context.note(question, getattr(self, "front_app", None))
        if extra:
            argv = [a + extra if a == question else a for a in argv]
        who = accounts.pick(ident=acct)
        kind = accounts.kind(who)
        name = accounts.KINDS[kind]["label"]
        translate = home_ai.Translate(kind)  # every AI's events in Claude Code's shape
        env = self.job_env(acct, kind)
        result, error, session_id, lost = None, None, None, False
        keepawake.hold()  # no idle sleep while Claude works; released when the answer is in
        tokens: dict[str, Any] = {"context": 0, "out": {}, "steps": 0}
        live = self.live.setdefault(tab_id, {"activity": [], "tokens": None})
        live["past"] = past_helper_times()
        threading.Thread(target=lambda: GLib.idle_add(self.send, "setLimits", plan_limits(acct)), daemon=True).start()
        tab = self.tabs.get(tab_id) or {}
        run = {
            "tab": tab_id,
            "title": tab.get("title"),
            "question": question,
            "agent": tab.get("agent") or "",
            "account": acct,
            "client": "Kūhaku",
            "start": time.time(),
            "outcome": "stopped",
        }
        cpu, watts_at, peak = None, 0.0, 0.0
        watts: list[float] = []
        anon = bool(tab.get("anon"))  # anonymous: no log, no line in Kiroku, no saved answer
        with open(os.devnull if anon else LOG_FILE, "a") as log:
            log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')}  [tab {tab_id}]  {question}\n")
            log.flush()
            try:
                # A copy of Claude already started and waiting answers at once (kuhaku_warm).
                proc = self.spares.take(argv, acct) if kind == "claude" and not anon else None
                if proc:
                    run["warm"] = True
                    self.procs[tab_id] = proc
                else:
                    proc = self.procs[tab_id] = subprocess.Popen(
                        kuhaku_cap.capped(argv),  # a heavy job slows itself, not the computer
                        cwd=HOME,
                        env=env,
                        text=True,
                        stdout=subprocess.PIPE,
                        stderr=log if kind == "claude" else subprocess.PIPE,
                        stdin=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                if proc.stderr:  # the others say why they stopped there (Copilot: "Error: …")

                    def errors(stream=proc.stderr):
                        for text in stream:
                            log.write(text)
                            translate.plain(text)

                    drain = threading.Thread(target=errors, daemon=True)
                    drain.start()
                for line in proc.stdout or []:
                    log.write(line)
                    cpu = jobs.cpu_seconds(proc.pid) or cpu
                    if time.time() - watts_at > 5:
                        watts_at = time.time()
                        w = jobs.battery_watts()
                        if w:
                            watts.append(w)
                        peak = max(peak, jobs.memory_mb(proc.pid) or 0)
                    try:
                        raw = json.loads(line)
                    except ValueError:
                        translate.plain(line)
                        continue
                    if not isinstance(raw, dict):
                        continue
                    for ev in translate(raw):
                        session_id, result, error, lost = self.take_event(
                            ev, run, tab_id, live, tokens, argv, session_id, result, error, lost
                        )
                if proc.stderr:
                    drain.join(timeout=5)  # its last words, before the answer is put together
                for ev in translate.finish():
                    session_id, result, error, lost = self.take_event(
                        ev, run, tab_id, live, tokens, argv, session_id, result, error, lost
                    )
                code = proc.wait()
                # Not signed in, or the sign-in has ended (each lasts some weeks): never a dead end.
                # The sign-in window opens by itself, and once you are in the question is asked again.
                said = (result or "") + " " + (error or "")
                if kind == "claude" and (run.pop("signed_out", False) or (not result and signed_out(said))):
                    ended = accounts.login_ends(who) is not None
                    what = (
                        f"The sign-in to {accounts.label(who)} has ended (each lasts some weeks)."
                        if ended
                        else (f"{accounts.label(who)} is not signed in.")
                    )
                    result, error = (
                        None,
                        what + " Its sign-in page just opened in Mado: sign in there, and I ask again by myself.",
                    )
                    GLib.idle_add(self.sign_in_again, who["id"], tab_id)
                elif kind in ("codex", "gemini", "grok", "copilot") and not result and not accounts.signed_in(who):
                    result, error = None, f"Sign in to {name} on the page that just opened, then ask again."
                    GLib.idle_add(lambda: self.sign_in(who["id"]) and False)
                if self.procs.get(tab_id) is not proc:
                    return  # cancelled
                run["outcome"] = "done" if result else "error"
                if result is None and error is None:
                    error = f"{name} stopped unexpectedly." if code else "Done."
            except FileNotFoundError:
                run["outcome"] = "error"
                if kind == "claude":
                    error = "Claude is getting ready. Connect to Wi‑Fi; it installs itself in a minute, then ask again."
                    GLib.idle_add(self.install_claude_code)
                else:
                    error = f"{name} is not on this computer yet. Get it in Settings, under AI, then ask again."
            finally:
                if self.procs.get(tab_id) is not None and self.procs[tab_id].poll() is not None:
                    self.procs.pop(tab_id, None)
                keepawake.release()
                # One line per job for Kiroku: who did it, with which model, how long, what it cost.
                run.update(
                    end=time.time(),
                    session_id=session_id,
                    cpu=cpu,
                    answer=(result or error or "")[:4000],
                    memory_mb=round(peak) or None,
                )
                run["seconds"] = round(run["end"] - run["start"], 1)
                run["wh"], run["wh_from"] = jobs.energy_wh(run["seconds"], cpu, watts)
                if not anon:
                    jobs.log_run(run)
                if kind == "codex":  # Claude Code says it while it works; Codex is asked after
                    self.refresh_usage([who["id"]], force=True)
                if kind == "claude" and not anon:
                    self.ready_next(argv, acct, env, session_id if result else None)
        if lost and not result:
            i = argv.index("--resume")
            if self.tabs.get(tab_id):
                self.tabs.get(tab_id)["session_id"] = None
            return self.run_claude(argv[:i] + argv[i + 2 :], question, tab_id, acct)
        GLib.idle_add(self.finish, question, result, error, session_id, tab_id)

    def job_env(self, acct, kind):
        """The environment a job runs in (the same for a copy made ready ahead of time)."""
        env = accounts.env(ident=acct)
        env.update(home_ai.ENV.get(kind, {}))
        env["PATH"] = f"{HOME}/.local/bin:" + env.get("PATH", "/usr/bin:/bin")
        env.setdefault("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS", BG_WAIT_MS)
        return env

    def ready_next(self, argv, acct, env, session_id):
        """After a job: Claude made ready for a new conversation, and for the next question in this one."""
        if "--resume" in argv:
            i = argv.index("--resume")
            argv = argv[:i] + argv[i + 2 :]
        self.spares.start(argv, acct, env, kuhaku_warm.NEW_TTL)
        if session_id:
            self.spares.start(argv + ["--resume", session_id], acct, env, kuhaku_warm.NEXT_TTL)

    def warm_up(self):
        """At start: one copy of Claude made ready for the first question (on a thread: it reads accounts)."""

        def work():
            try:
                tab = {"question": "", "agent": ""}
                acct = self.tab_account(tab)
                argv = self.argv_for(tab, acct)
                if tab.get("session_kind") == "claude" and kuhaku_warm.question_at(argv) is not None:
                    self.spares.start(argv, acct, self.job_env(acct, "claude"), kuhaku_warm.NEW_TTL)
            except Exception:
                report()

        threading.Thread(target=work, daemon=True).start()
        return False

    def take_event(self, ev, run, tab_id, live, tokens, argv, session_id, result, error, lost):
        """One event of a job, in Claude Code's stream-json shape: steps, tokens, limits, the answer."""
        session_id = ev.get("session_id") or session_id
        if ev.get("type") == "rate_limit_event":
            lim = note_limits(ev.get("rate_limit_info"), run.get("account"))
            if lim:
                GLib.idle_add(self.send, "setLimits", lim)
        if ev.get("subtype") == "init":
            run.update(model=ev.get("model"), cwd=ev.get("cwd"))
        if ev.get("type") == "assistant" and "first" not in run:
            run["first"] = round(time.time() - run["start"], 2)  # seconds to the first words (dev/speed)
            if ev.get("model") and not run["agent"].startswith(("agent:", "acct:")):
                self.state.setdefault("models", {})[run["agent"]] = ev["model"]
        for thing in opened(ev, run.setdefault("shell", {"PWD": run.get("cwd") or str(HOME)})):
            if thing not in live.setdefault("opened", []):
                live["opened"] = (live["opened"] + [thing])[-4:]
        helpers = live.setdefault("helpers", {})
        if track_helpers(ev, helpers):
            if ev.get("subtype") == "task_notification":
                h = helpers[ev["task_id"]]
                if h["state"] == "done" and h["background"]:
                    note_helper_time(h["t1"] - h["t0"])
            GLib.idle_add(self.send, "setHelpers", self.helpers_view(tab_id))
        for step in describe(ev):
            live["activity"] = (live["activity"] + [step])[-200:]
            GLib.idle_add(self.send, "addActivity", dict(step, tab=tab_id))
        if ev.get("type") == "assistant":
            msg = ev.get("message") or {}
            u = msg.get("usage") or {}
            if u:
                # The latest call's input is the whole conversation so far.
                tokens["context"] = (
                    u.get("input_tokens", 0)
                    + u.get("cache_read_input_tokens", 0)
                    + u.get("cache_creation_input_tokens", 0)
                )
                tokens["out"][msg.get("id")] = u.get("output_tokens", 0)
                tokens["steps"] = len(tokens["out"])
                live["tokens"] = {
                    "context": tokens["context"],
                    "written": sum(tokens["out"].values()),
                    "steps": tokens["steps"],
                    "tab": tab_id,
                }
                GLib.idle_add(self.send, "setTokens", live["tokens"])
        if ev.get("type") == "result":
            if ev.get("is_error") and not ev.get("result"):
                why = "; ".join(str(e) for e in (ev.get("errors") or []))[:300]
                if "No conversation found" in why and "--resume" in argv:
                    # The conversation lives in another account: start this tab afresh there.
                    lost = True
                error = "Something went wrong" + (": " + why if why else ".")
            # One job can end several turns: the answer, then a turn for each background task that
            # finishes. Those come with an empty result, which must not wipe the answer; words they do
            # have are added under it.
            said = ev.get("result")
            if ev.get("is_error") and signed_out(str(said or "")):
                run["signed_out"] = True  # Claude's own words for it; kuhaku shows its own
                said = None
            if said and said != result:
                result = said if not result else result + "\n\n" + said
            if said and any(h["state"] == "working" for h in helpers.values()):
                live["said"] = result  # Claude's words so far, shown while its helpers work on
                GLib.idle_add(self.send, "setHelpers", self.helpers_view(tab_id))
            u = ev.get("usage") or {}
            run.update(
                cost=ev.get("total_cost_usd"),
                turns=ev.get("num_turns"),
                api_ms=ev.get("duration_api_ms"),
                models=ev.get("modelUsage"),
                tokens={
                    "in": u.get("input_tokens", 0),
                    "out": u.get("output_tokens", 0),
                    "cache_read": u.get("cache_read_input_tokens", 0),
                    "cache_write": u.get("cache_creation_input_tokens", 0),
                },
            )
        return session_id, result, error, lost

    def helpers_view(self, tab_id):
        """What a tab's helpers are doing, for the home screen: each, and the minutes left."""
        live = self.live.get(tab_id) or {}
        view = helper_times(live.get("helpers") or {}, live.get("past") or [])
        return dict(view, tab=tab_id, said=live.get("said") or "")

    def sign_in_again(self, ident, tab_id=None, force=False):
        """Claude said it is not signed in: its sign-in window, once (not one per waiting tab);
        when it is done, the tab's question goes into the line again."""
        waiting = self.__dict__.setdefault("ask_after_sign_in", {})
        if tab_id:
            waiting.setdefault(ident, set()).add(tab_id)
        # Already waiting for it: the page opens afresh when asked again (a Sign in button) or
        # after a minute (the page may have been closed); not once per tab that stopped at once.
        started = self.__dict__.setdefault("sign_in_started", {})
        if force or ident not in getattr(self, "signing", set()) or time.time() - started.get(ident, 0) > 60:
            started[ident] = time.time()
            self.sign_in(ident)
        return False

    def signed_in_again(self, ident):
        """A sign-in is done: the questions that stopped for it are asked again."""
        for tab_id in self.__dict__.get("ask_after_sign_in", {}).pop(ident, set()):
            tab = self.tabs.get(tab_id)
            if tab and tab.get("status") == "idle" and tab.get("question"):
                self.ask(tab["question"], tab=tab)

    def first_sign_in(self):
        """Right after Claude Code is installed: the sign-in window, as for any sign-in."""
        return self.sign_in_again(accounts.active()["id"])

    def check_sign_ins(self):
        """Every sign-in to Claude has a last day. A few days before it, and once it has passed, a
        card says so with a Sign in button, so a question never meets a dead end."""
        warned = self.state.setdefault("sign_in_warned", {})
        now = time.time()
        for a in accounts.load()["accounts"]:
            ends = accounts.login_ends(a)
            if ends is None or a["id"] in getattr(self, "signing", set()):
                continue
            left = ends - now
            if left > 3 * 86400 or now - warned.get(a["id"], 0) < (6 if left <= 0 else 24) * 3600:
                continue
            warned[a["id"]] = now
            self.save_state()
            name = accounts.label(a)
            if left <= 0:
                title, body = f"Sign in to {name} again", "Its sign-in has ended. It takes a minute."
            else:
                days = max(1, round(left / 86400))
                title = f"{name} sign-in ends in {days} day{'s' if days > 1 else ''}"
                body = "Sign in again now and nothing stops."
            self.card(title, body, "Sign in", lambda ident=a["id"]: self.sign_in_again(ident, force=True))
        return True

    def card(self, title, body, button, then):
        """A notification card with one button (Kūhaku's cards, kuhaku-notify.py)."""
        from gi.repository import Gio

        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            got = bus.call_sync(
                "org.freedesktop.Notifications",
                "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications",
                "Notify",
                GLib.Variant(
                    "(susssasa{sv}i)",
                    (
                        "Kūhaku",
                        0,
                        "",
                        title,
                        body,
                        ["default", button, "go", button],
                        {"urgency": GLib.Variant("y", 2)},
                        0,
                    ),
                ),
                GLib.VariantType("(u)"),
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
        except Exception:
            report()
            return
        nid = got.unpack()[0]
        waiting = self.__dict__.setdefault("cards", {})
        waiting[nid] = then
        if not getattr(self, "cards_heard", False):
            self.cards_heard = True

            def heard(_c, _s, _p, _i, _n, params):
                fn = waiting.pop(params.unpack()[0], None)
                if fn:
                    fn()

            bus.signal_subscribe(
                "org.freedesktop.Notifications",
                "org.freedesktop.Notifications",
                "ActionInvoked",
                "/org/freedesktop/Notifications",
                None,
                Gio.DBusSignalFlags.NONE,
                heard,
            )

    def install_claude_code(self):
        """Anthropic's own installer, into ~/.local/bin; then the sign-in opens."""
        if getattr(self, "installing", False):
            return False
        self.installing = True

        def work():
            r = subprocess.run(["sh", "-c", "curl -fsSL https://claude.ai/install.sh | bash"], capture_output=True)
            self.installing = False
            if r.returncode == 0 and Path(self.claude).exists():
                GLib.idle_add(self.note, "Claude", "Ready. Sign in once.")
                GLib.idle_add(self.first_sign_in)

        threading.Thread(target=work, daemon=True).start()
        return False

    def finish(self, question, result, error, session_id, tab_id):
        tab = self.tabs.get(tab_id)
        entry = {
            "question": question,
            "answer": result or error,
            "error": bool(error and not result),
            "time": int(time.time()),
            "tab": tab_id,
        }
        if (self.live.get(tab_id) or {}).get("opened"):
            entry["opened"] = self.live[tab_id]["opened"]
        if tab:
            if session_id:
                tab["session_id"] = session_id
            tab.update(status="idle", answer=entry, unseen=tab_id != self.tabs.current)
            self.tabs.save()
        self.live.pop(tab_id, None)
        if tab_id == self.tabs.current and session_id:
            self.state["session_id"] = session_id
            self.save_state()
        if result and not (tab or {}).get("anon"):
            answers = self.load_answers()
            answers.append(entry)
            ANSWERS_FILE.write_text(json.dumps(answers[-300:]))
            if tab_id == self.tabs.current:
                self.state["dismissed"] = False
                self.save_state()
        self.send("showAnswer", entry)
        if self.convo and tab_id == self.tabs.current:
            threading.Thread(
                target=self.speak_then_listen, args=(entry["answer"] or "", self.convo), daemon=True
            ).start()
        self.schedule()  # a place is free: the next in line starts
        return False

    def load_answers(self):
        try:
            return json.loads(ANSWERS_FILE.read_text())
        except Exception:
            report()
            return []

    def cancel(self, tab_id=None):
        """Stop a tab's job (the open tab's if none is named); a waiting one just leaves the line."""
        tab_id = tab_id or self.tabs.current
        tab = self.tabs.get(tab_id)
        if tab and tab["status"] in ("running", "queued"):
            tab.update(status="idle", note=None, at=None)
            self.tabs.save()
            GLib.idle_add(self.push_tabs)
        self.live.pop(tab_id, None)
        proc = self.procs.pop(tab_id, None)
        if proc:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                report()
