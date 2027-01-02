"""Tsukuru's Claude sessions: Claude Code runs headless (stream-json) in the project and its
steps become chat blocks: what you asked, what Claude said, the plan, and each tool it used
with its diff or output. Past sessions are read back from Claude Code's own transcripts, so
anything started in a terminal shows up here too, and the other way round (claude --resume).

Block kinds (the page draws them):
  {k:'user', t}            {k:'text', t}  (markdown)        {k:'todo', items:[[text, done]]}
  {k:'tool', id, verb, arg, path, note, diff:[{s,t,n}], out:[...], running, error}
  {k:'denied', items:[...]}  Claude wanted to do something the mode did not allow
  {k:'error', t}
"""

import difflib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import ai_usage
import claude_accounts as accounts
import kuhaku_cap
import tsukuru_work as work
from kuhaku_log import report  # faults go to the log instead of vanishing

HOME = Path.home()
# Tsukuru commits and pushes after each turn, so Claude should not ask about it or wait for it.
AUTOCOMMIT_NOTE = (
    "Tsukuru commits and pushes your changes automatically when your turn ends. "
    "Do not ask whether to commit or push, and do not tell the user to do it; just finish the work."
)
# Several sessions can work in one folder at the same time.
TOGETHER_NOTE = (
    "Other Claude sessions may be working in this same folder at the same time. "
    "Leave changes you did not make alone, and do not undo, reset, stash or commit them."
)
# A wait written as `while pgrep -f "x"` finds its own command line and never ends (2026-12).
WAIT_NOTE = (
    "To wait for something you started in the background, wait for that command itself or read its output; "
    "never loop on pgrep -f or ps | grep, which finds the loop's own command line and never ends. "
    "Builds and type checks can take minutes here: run each once, in the foreground, with a long enough timeout."
)
MODES = {"auto": "bypassPermissions", "plan": "plan", "ask": "default"}
VERBS = {
    "Bash": "Run",
    "Read": "Read",
    "Write": "Write",
    "Edit": "Edit",
    "MultiEdit": "Edit",
    "NotebookEdit": "Edit",
    "Glob": "Find",
    "Grep": "Search",
    "WebFetch": "Fetch",
    "WebSearch": "Search the web",
    "Task": "Agent",
    "Agent": "Agent",
    "Skill": "Skill",
    "ToolSearch": "Tools",
}
SKIP_TOOLS = {"ToolSearch", "ExitPlanMode", "EnterPlanMode"}


def account():
    """The Claude account Tsukuru's sessions use: the one chosen for dev tools when it is a Claude
    account, else the home screen's."""
    a = accounts.pick(purpose="dev")
    return a if accounts.kind(a) == "claude" else accounts.active()


def project_dir(root, acct=None):
    """Where Claude Code keeps a folder's transcripts: every character but letters and digits becomes '-'."""
    return accounts.config_dir(acct or account()) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root))


def claude_accounts():
    """Every signed-in Claude account, the one in use first: sessions from all of them show, and each
    carries on with the account it was made with."""
    cur = account()
    return [cur] + [a for a in accounts.ready("claude") if a["id"] != cur["id"]]


def session_file(root, sid):
    """(transcript, account) for a session, whichever account made it; (None, the current one) if none."""
    for a in claude_accounts():
        f = project_dir(root, a) / f"{sid}.jsonl"
        if f.is_file():
            return f, a
    return None, account()


# Sessions with another AI (ChatGPT through Codex) are kept by Tsukuru itself: one JSON file each,
# with the AI's own thread id for carrying on, a title and the chat blocks.
# Claude models a project can build with, by alias (the latest of each); "" lets Claude Code choose.
MODELS = ("fable", "opus", "sonnet", "haiku")
AGENTS = {"claude": "Claude", "codex": "ChatGPT", "agy": "Gemini"}
STORE = HOME / ".local" / "state" / "kuhaku" / "tsukuru-agents"


def store_file(root, sid):
    return STORE / re.sub(r"[^A-Za-z0-9]", "-", str(root)) / f"{sid}.json"


def stored(root, sid):
    """A session kept by Tsukuru (another AI's), or None for Claude's own."""
    f = store_file(root, sid)
    try:
        return json.loads(f.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        report()
        return None


def keep(root, sid, data):
    f = store_file(root, sid)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(f)


def agent_of(root, sid):
    return (stored(root, sid) or {}).get("agent") or "claude"


def codex_account(ident=None):
    """The OpenAI account for ChatGPT sessions: the one named, else the one chosen for dev tools when it is
    OpenAI, else the first signed in."""
    if ident:
        a = accounts.pick(ident=ident)
        if accounts.kind(a) == "codex" and accounts.signed_in(a):
            return a
    a = accounts.pick(purpose="dev")
    if accounts.kind(a) == "codex":
        return a
    ready = accounts.ready("codex")
    return ready[0] if ready else None


def agents_ready():
    """The AIs a new session can be with: Claude always; ChatGPT once an OpenAI account is signed in."""
    out = [{"id": "claude", "label": "Claude"}]
    if codex_account():
        out.append({"id": "codex", "label": "ChatGPT"})
    if agy():
        out.append({"id": "agy", "label": "Gemini"})
    return out


def builders():
    """Who can build in a project, one choice each: every signed-in Claude account (Work Claude, Personal
    Claude), every signed-in OpenAI account (ChatGPT), and Gemini. Ids are "agent:account"."""
    claudes = accounts.ready("claude") or [account()]
    out = [
        {
            "id": f"claude:{a['id']}",
            "agent": "claude",
            "acct": a["id"],
            "label": accounts.label(a) if len(claudes) > 1 else "Claude",
        }
        for a in claudes
    ]
    codexes = accounts.ready("codex")
    out += [
        {
            "id": f"codex:{a['id']}",
            "agent": "codex",
            "acct": a["id"],
            "label": f"{a['set']} ChatGPT" if len(codexes) > 1 else "ChatGPT",
        }
        for a in codexes
    ]
    if agy():
        out.append({"id": "agy", "agent": "agy", "acct": "", "label": "Gemini"})
    return out


def builder(state, root, want=None):
    """The builder for a new session in a project: the one asked for, else the project's own default,
    else the Claude account chosen for dev tools."""
    from tsukuru_tools import load_prefs

    every = builders()
    for ident in (want, load_prefs()["builder"].get(str(root))):
        b = next((x for x in every if x["id"] == ident), None)
        if b:
            return b
    dev = accounts.pick(purpose="dev")  # ChatGPT chosen for dev tools in Settings
    b = next((x for x in every if x["agent"] == accounts.kind(dev) and x["acct"] == dev["id"]), None)
    if b:
        return b
    cur = f"claude:{account()['id']}"
    return next((x for x in every if x["id"] == cur), every[0])


def find_builder(word):
    """A builder from a word someone typed: its id, or work, personal, chatgpt, gemini, claude..."""
    w = (word or "").strip().lower()
    if not w:
        return None
    every = builders()
    for b in every:
        if w in (b["id"].lower(), b["label"].lower()):
            return b
    aliases = {
        "chatgpt": "codex",
        "openai": "codex",
        "gpt": "codex",
        "codex": "codex",
        "gemini": "agy",
        "agy": "agy",
        "google": "agy",
    }
    words = w.replace("·", " ").replace(":", " ").split()
    agent = next((aliases[x] for x in words if x in aliases), "claude")
    sets = [x for x in words if x not in aliases and x != "claude"]
    # A set's own name first ("Acme", "Client A"): an older id may still say what a set was once called.
    for b in every:
        named = accounts.pick(ident=b["acct"]).get("set", "") if b["acct"] else ""
        if sets and b["agent"] == agent and named.lower() == " ".join(sets):
            return b
    for b in every:
        if b["agent"] != agent:
            continue
        a = accounts.pick(ident=b["acct"]) if b["acct"] else {}
        names = {str(a.get("set", "")).lower(), str(a.get("name", "")).lower(), str(a.get("id", "")).lower()}
        if "private" in names or "personal" in names:
            names |= {"private", "personal", "my", "own"}
        if not sets or any(x in names for x in sets):
            return b
    return None


def agy():
    """Google's Antigravity CLI (Gemini, on the Google account's own plan), if installed."""
    import shutil

    return shutil.which("agy") or (str(HOME / ".local/bin/agy") if (HOME / ".local/bin/agy").exists() else None)


def short(t, n=140):
    t = " ".join(str(t or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def user_text(content):
    """The words the person typed, without Claude Code's own notes in the same message."""
    if isinstance(content, str):
        parts = [content]
    else:
        parts = [c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
    keep = []
    for p in parts:
        p = re.sub(r"<system-reminder>.*?</system-reminder>", "", p, flags=re.S).strip()
        if p and not p.startswith(
            ("<command-", "<local-command", "Caveat:", "[Request interrupted", "<task-notification")
        ):
            keep.append(p)
    return "\n\n".join(keep)


def sessions(root, limit=14, names=None, closed=(), with_closed=False):
    """A project's sessions, newest first: id, title and when. `names` are the person's own titles
    (renames), `closed` the ones put away from the sidebar; History asks for them too."""
    names = names or {}
    named = ai_titles()
    out = []
    accts = claude_accounts()
    files = []
    for a in accts:
        d = project_dir(root, a)
        if d.is_dir():
            files += [(f, a) for f in d.glob("*.jsonl")]
    for f, a in sorted(files, key=lambda x: x[0].stat().st_mtime, reverse=True):
        if f.stem in closed and not with_closed:
            continue
        title = names.get(f.stem)
        try:
            with open(f, errors="ignore") as fh:
                for n, line in enumerate(fh):
                    if n > 400:
                        break
                    if '"custom-title"' in line or '"summary"' in line:
                        try:
                            e = json.loads(line)
                            title = e.get("customTitle") or e.get("summary") or title
                        except ValueError:
                            pass
                    if title or '"user"' not in line:
                        continue
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("isSidechain") or e.get("isMeta"):
                        continue
                    t = user_text((e.get("message") or {}).get("content"))
                    if t:
                        title = short(t, 60)
        except OSError:
            continue
        if not title:
            continue
        out.append(
            {
                "id": f.stem,
                "title": names.get(f.stem) or named.get(f.stem) or title,
                "at": f.stat().st_mtime,
                "closed": f.stem in closed,
                "acct": accounts.label(a) if len(accts) > 1 else "",
                "acctId": a["id"],
            }
        )
        if len(out) >= limit:
            break
    d = store_file(root, "x").parent
    if d.is_dir():
        for f in d.glob("*.json"):
            if f.stem in closed and not with_closed:
                continue
            try:
                data = json.loads(f.read_text())
            except (OSError, ValueError):
                report()
                continue
            out.append(
                {
                    "id": f.stem,
                    "title": names.get(f.stem) or data.get("title") or "Session",
                    "at": f.stat().st_mtime,
                    "closed": f.stem in closed,
                    "acct": "",
                    "acctId": data.get("acct") or "",
                    "agent": data.get("agent") or "codex",
                }
            )
        out.sort(key=lambda x: x["at"], reverse=True)
        out = out[:limit]
    return out


def with_digests(root, lst, trees=None):
    """History's sessions with what each did and its cost at API prices. Transcripts are read in
    their own process (tsukuru_cost.py), cached, so Tsukuru never stalls on them. `trees` maps a
    session on its own branch to the worktree Claude keeps it by."""
    trees = trees or {}
    files = {}
    named = ai_titles()
    for x in lst:
        if named.get(x["id"]):
            x["name"] = named[x["id"]]
        if x.get("agent"):
            data = stored(root, x["id"]) or {}
            x["d"] = {"asks": sum(1 for b in data.get("blocks") or [] if b.get("k") == "user")}
            continue
        f, _ = session_file(trees.get(x["id"], root), x["id"])
        if f:
            files[str(f)] = x
    if files:
        try:
            r = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("tsukuru_cost.py")), *files],
                capture_output=True,
                text=True,
                timeout=300,
            )
            for f, d in json.loads(r.stdout or "{}").items():
                if f in files:
                    files[f]["d"] = d
        except Exception:
            report()
    return lst


TITLES = HOME / ".cache" / "kuhaku" / "tsukuru-titles.json"


def ai_titles():
    """Short names Claude gave past sessions, by session id."""
    try:
        return json.loads(TITLES.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        report()
        return {}


def name_sessions(lst, most=80):
    """Give sessions without a name a short one (3 to 6 words) from what was asked in them, with one
    small call to a fast model for all of them; kept, so each session is named once. {id: title}."""
    have = ai_titles()
    todo = [x for x in lst if x["id"] not in have and (x.get("d") or {}).get("brief")][:most]
    if not todo:
        return {}
    lines = "\n".join(json.dumps({"id": x["id"], "asked": x["d"]["brief"]}, ensure_ascii=False) for x in todo)
    prompt = (
        "Each line below is a work session with a coding assistant and what the person asked in it. "
        "Name each session the way a person would label a folder: 2 to 6 words, plain, sentence case, "
        "no quotes, no trailing period, naming the subject and the job (for example 'Guru homepage redesign', "
        "'Event revenue by year', 'Fix access rights for events'). Keep the language the person wrote in. "
        'Reply with JSON only: {"<id>": "<name>", ...}.\n\n' + lines
    )
    try:
        import tempfile

        a = accounts.pick(purpose="dev")
        if accounts.kind(a) != "claude":
            return {}
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run(
                ["claude", "-p", "--model", "haiku", "--tools", "", "--no-session-persistence"],
                input=prompt,
                capture_output=True,
                text=True,
                timeout=180,
                cwd=tmp,
                env=accounts.env(ident=a["id"]),
            )
        m = re.search(r"\{.*\}", r.stdout, re.S)
        got = json.loads(m.group(0)) if m else {}
    except Exception:
        report()
        return {}
    ids = {x["id"] for x in todo}
    got = {k: " ".join(str(v).split())[:70].rstrip(".") for k, v in got.items() if k in ids and str(v).strip()}
    if got:
        have.update(got)
        TITLES.parent.mkdir(parents=True, exist_ok=True)
        part = TITLES.with_suffix(".tmp")
        part.write_text(json.dumps(have, ensure_ascii=False))
        part.replace(TITLES)
    return got


def rename(root, sid, title):
    """Give a session a title the way Claude Code's /rename does, so `claude --resume` shows it too."""
    data = stored(root, sid)
    if data:
        data["title"] = title
        keep(root, sid, data)
        return
    f, _ = session_file(root, sid)
    if f:
        with open(f, "a") as fh:
            fh.write(json.dumps({"type": "custom-title", "customTitle": title, "sessionId": sid}) + "\n")


def diff_lines(old, new, cap=400):
    """A line diff with a little context, in the page's {s, t, n} rows; '⋯' marks a gap."""
    a, b = (old or "").split("\n"), (new or "").split("\n")
    rows: list[dict] = []
    for group in difflib.SequenceMatcher(None, a, b, autojunk=False).get_grouped_opcodes(2):
        if rows:
            rows.append({"s": " ", "t": "⋯", "n": ""})
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                rows += [{"s": " ", "t": b[j], "n": j + 1} for j in range(j1, j2)]
                continue
            if tag in ("replace", "delete"):
                rows += [{"s": "-", "t": a[i], "n": ""} for i in range(i1, i2)]
            if tag in ("replace", "insert"):
                rows += [{"s": "+", "t": b[j], "n": j + 1} for j in range(j1, j2)]
        if len(rows) > cap:
            break
    return rows[:cap]


def rel(root, p):
    """A path shown inside its project; one outside the project (a screenshot, a file elsewhere) whole."""
    try:
        return str(Path(p).relative_to(root))
    except ValueError:
        return str(p or "")
    except Exception:
        report()
        return str(p or "")


def tool_block(root, b):
    name, i = b.get("name", ""), b.get("input") or {}
    if name == "TodoWrite":
        return {
            "k": "todo",
            "id": b.get("id"),
            "items": [
                [t.get("content") or t.get("activeForm") or "", t.get("status") == "completed"]
                for t in i.get("todos") or []
            ],
        }
    path = i.get("file_path") or i.get("notebook_path") or i.get("path") or ""
    block = {
        "k": "tool",
        "id": b.get("id"),
        "verb": VERBS.get(name) or name.replace("mcp__", "").replace("__", " ").replace("_", " "),
        "arg": "",
        "path": path,
        "running": True,
    }
    if name == "Bash":
        block["arg"] = short(i.get("command"), 200)
        block["note"] = short(i.get("description"), 60) if i.get("description") else ""
    elif name in ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit"):
        block["arg"] = rel(root, path)
    elif name in ("Glob", "Grep"):
        block["arg"] = short(i.get("pattern"), 120)
    elif name in ("WebFetch",):
        block["arg"] = short(i.get("url"), 120)
    elif name in ("WebSearch",):
        block["arg"] = short(i.get("query"), 120)
    elif name in ("Task", "Agent"):
        block["arg"] = short(i.get("description") or i.get("prompt"), 120)
    elif name == "Skill":
        block["arg"] = short(i.get("skill") or i.get("command"), 80)
    else:
        block["arg"] = short(", ".join(f"{k}: {v}" for k, v in list(i.items())[:2]), 120)
    if name == "Edit":
        block["diff"] = diff_lines(i.get("old_string"), i.get("new_string"))
    elif name == "MultiEdit":
        rows: list[dict] = []
        for e in i.get("edits") or []:
            if rows:
                rows.append({"s": " ", "t": "⋯", "n": ""})
            rows += diff_lines(e.get("old_string"), e.get("new_string"))
        block["diff"] = rows[:400]
    elif name == "Write":
        lines = (i.get("content") or "").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        block["diff"] = [{"s": "+", "t": t, "n": n + 1} for n, t in enumerate(lines[:400])]
    return block


def result_text(content):
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")


def apply_result(block, r, extra=None):
    """Fill a tool block in from its result: a note and, for commands, the end of the output."""
    text = result_text(r.get("content"))
    err = bool(r.get("is_error"))
    upd = {"id": block.get("id"), "running": False, "error": err}
    verb = block.get("verb")
    if err:
        first = text.strip().splitlines()[0] if text.strip() else "Failed"
        upd["note"] = "Not allowed" if "permission" in text.lower() or "denied" in text.lower() else "Failed"
        upd["out"] = [short(first, 200)] if verb != "Run" else text.strip().splitlines()[-30:]
    elif verb == "Read":
        n = len(re.findall(r"^\s*\d+[\t→]", text, re.M)) or text.count("\n")
        upd["note"] = f"{n} lines"
    elif verb == "Run":
        lines = [ln for ln in text.rstrip().splitlines()]
        upd["out"] = lines[-40:]
        if not block.get("note"):
            upd["note"] = "Done" if lines else "No output"
    elif verb in ("Find", "Search"):
        n = len([ln for ln in text.splitlines() if ln.strip()])
        upd["note"] = "Nothing found" if not n or text.startswith("No ") else f"{n} found"
    elif verb == "Agent":
        upd["note"] = "Done"
    if extra and isinstance(extra, dict) and verb == "Run" and not upd.get("out"):
        out = (extra.get("stdout") or "") + (extra.get("stderr") or "")
        upd["out"] = out.rstrip().splitlines()[-40:]
    return upd


def _epoch(ts):
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


PLAN_PART = re.compile(r"^\s*(\d{1,2})[.)]\s+(.+)$")


class Helpers:
    """Claude's helpers (its Agent tool calls): one block per turn, so the helpers of one split show
    together, also when they start in batches (no more than the cap at once). When Claude wrote its
    plan as numbered parts, the parts not yet started show as waiting in line. Each helper is a row:
    its job, fork or fresh, model, state (queued, waiting, working, done, failed, skipped), its time
    and steps. Fed from the live stream or from a transcript. Once all are done, `sum` holds what the
    split saved (tsukuru_cost.splits).

    Block: {k:'helpers', id, items:[{id, job, kind, model, state, t0, t1, steps, tokens}], sum?}"""

    def __init__(self, main_model=""):
        self.blocks = {}  # turn -> block
        self.of = {}  # tool use id -> (block, item)
        self.main = main_model
        self.turn = 0
        self.parts: list = []  # the numbered parts of this turn's plan

    def new_turn(self):
        self.turn += 1
        self.parts = []

    def saw_text(self, text):
        """Claude's words: a plan ('Plan:' then numbered lines) names the parts to come."""
        if "Plan:" not in text:
            return
        parts = [m.groups() for m in map(PLAN_PART.match, text.split("Plan:", 1)[1].splitlines()) if m]
        if len(parts) >= 2:
            self.parts = [(int(n), short(job, 80)) for n, job in parts]

    def start(self, mid, b, at=None):
        """An Agent call: (its block, True when the block is new)."""
        i = b.get("input") or {}
        fork = i.get("subagent_type") == "fork"
        job = short(i.get("description") or i.get("prompt"), 80)
        new = self.turn not in self.blocks
        if new:
            blk = self.blocks[self.turn] = {"k": "helpers", "id": "h-" + str(b.get("id")), "items": []}
            blk["items"] += [
                {"id": None, "n": n, "job": j, "kind": "", "model": "", "state": "queued", "t0": None, "t1": None}
                for n, j in self.parts
            ]
        blk = self.blocks[self.turn]
        m = PLAN_PART.match(job)
        num = int(m.group(1)) if m else None
        item = next(
            (x for x in blk["items"] if x["state"] == "queued" and (num is None or x.get("n") == num)),
            None,
        )
        if item is None:
            item = {}
            blk["items"].append(item)
        item.update(
            id=b.get("id"),
            job=m.group(2) if m else job,
            kind="fork" if fork else "fresh",
            model=self.main if fork else (i.get("model") or self.main or ""),
            state="waiting",
            t0=at or time.time(),
            t1=None,
            steps=0,
            tokens=0,
        )
        self.of[b.get("id")] = (blk, item)
        return blk, new

    def working(self, tool_id):
        hit = self.of.get(tool_id)
        if hit and hit[1]["state"] == "waiting":
            hit[1]["state"] = "working"
            return hit[0]
        return None

    def progress(self, tool_id, usage):
        hit = self.of.get(tool_id)
        if not hit:
            return None
        item = hit[1]
        if item["state"] == "waiting":
            item["state"] = "working"
        item["steps"] = (usage or {}).get("tool_uses") or item["steps"]
        item["tokens"] = (usage or {}).get("total_tokens") or item["tokens"]
        return hit[0]

    def finished(self, tool_id, result, extra=None, at=None):
        """The helper's result; a helper sent to the background is only launched by it."""
        hit = self.of.get(tool_id)
        if not hit:
            return None
        blk, item = hit
        x = extra if isinstance(extra, dict) else {}
        status = x.get("status")
        if status in ("async_launched", "running"):
            item["state"] = "working"
            return blk
        failed = bool(result.get("is_error")) or status in ("failed", "killed", "error")
        item["state"] = "failed" if failed else "done"
        item["model"] = x.get("resolvedModel") or item["model"]
        item["steps"] = x.get("totalToolUseCount") or item["steps"]
        item["tokens"] = x.get("totalTokens") or item["tokens"]
        if x.get("totalDurationMs"):
            item["t1"] = item["t0"] + x["totalDurationMs"] / 1000
        else:
            item["t1"] = at or time.time()
        return blk

    def notified(self, ev, at=None):
        """A task_notification: a helper (also one in the background) ended."""
        hit = self.of.get(ev.get("tool_use_id"))
        if not hit or hit[1]["state"] in ("done", "failed"):
            return None
        blk, item = hit
        u = ev.get("usage") or {}
        item["state"] = "done" if ev.get("status") == "completed" else "failed"
        item["steps"] = u.get("tool_uses") or item["steps"]
        item["tokens"] = u.get("total_tokens") or item["tokens"]
        item["t1"] = item["t0"] + u["duration_ms"] / 1000 if u.get("duration_ms") else at or time.time()
        return blk

    def end(self, at=None):
        """The turn ended: helpers that never reported are failed, parts never started are skipped.
        The blocks that changed."""
        out = []
        for blk, item in self.of.values():
            if item["state"] in ("waiting", "working"):
                item["state"], item["t1"] = "failed", at or time.time()
                if blk not in out:
                    out.append(blk)
        for blk in self.blocks.values():
            for item in blk["items"]:
                if item["state"] == "queued":
                    item["state"] = "skipped"
                    if blk not in out:
                        out.append(blk)
        return out


def split_sums(f, blocks):
    """Put on each helpers block what its split saved and spent (`sum`: saved, wall and summed
    seconds, tokens), read from the transcript `f` by tsukuru_cost.py in its own process, with the
    same counts as History. The blocks that got one."""
    blocks = [b for b in blocks if b.get("k") == "helpers" and not b.get("sum")]
    if not f or not blocks:
        return []
    try:
        r = subprocess.run(
            ["nice", sys.executable, str(Path(__file__).with_name("tsukuru_cost.py")), str(f)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        found = (json.loads(r.stdout or "{}").get(str(f)) or {}).get("splits") or []
    except Exception:
        report()
        return []
    out = []
    for b in blocks:
        ids = {x["id"] for x in b["items"] if x.get("id")}
        s = next((s for s in found if ids & set(s.get("ids") or [])), None)
        if s and all(x["state"] in ("done", "failed", "skipped") for x in b["items"]):
            b["sum"] = {k: s.get(k, 0) for k in ("saved", "wall", "busy", "tokens")}
            out.append(b)
    return out


def notification(content):
    """A helper in the background ended: Claude Code's <task-notification> message, as the stream's
    task_notification event ({tool_use_id, status, usage}), or None for any other message."""
    text = content if isinstance(content, str) else user_text_raw(content)
    if "<task-notification>" not in text:
        return None

    def tag(name):
        m = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
        return m.group(1).strip() if m else ""

    def num(name):
        return int(tag(name)) if tag(name).isdigit() else 0

    usage = {"total_tokens": num("subagent_tokens"), "tool_uses": num("tool_uses"), "duration_ms": num("duration_ms")}
    return {"tool_use_id": tag("tool-use-id"), "status": tag("status"), "usage": usage}


def user_text_raw(content):
    return "\n".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")


def history(root, sid):
    """A past session as blocks, read from its transcript."""
    data = stored(root, sid)
    if data:
        return (data.get("blocks") or [])[-400:]
    f, _ = session_file(root, sid)
    if not f:
        return []
    blocks: list = []
    tools: dict = {}
    helpers = Helpers()
    try:
        fh = open(f, errors="ignore")  # noqa: SIM115  closed by the `with fh` below
    except OSError:
        return blocks
    with fh:
        for line in fh:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("isSidechain") or e.get("type") not in ("user", "assistant"):
                continue
            msg = e.get("message") or {}
            content = msg.get("content")
            if e["type"] == "user":
                if isinstance(content, list) and any(
                    c.get("type") == "tool_result" for c in content if isinstance(c, dict)
                ):
                    for c in content:
                        if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("tool_use_id") in tools:
                            b = tools[c["tool_use_id"]]
                            b.update(apply_result(b, c, e.get("toolUseResult")))
                        elif isinstance(c, dict) and c.get("type") == "tool_result":
                            helpers.finished(
                                c.get("tool_use_id"), c, e.get("toolUseResult"), _epoch(e.get("timestamp"))
                            )
                    continue
                if e.get("isMeta"):
                    continue
                note = notification(content)
                if note:
                    helpers.notified(note, _epoch(e.get("timestamp")))
                    continue
                t = user_text(content)
                if t:
                    blocks.append({"k": "user", "t": t})
                    helpers.new_turn()
            else:
                for b in content or []:
                    if b.get("type") == "text" and b.get("text", "").strip():
                        blocks.append({"k": "text", "t": b["text"].strip()})
                        helpers.saw_text(b["text"])
                    elif b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task"):
                        helpers.main = msg.get("model") or helpers.main
                        blk, fresh = helpers.start(msg.get("id"), b, _epoch(e.get("timestamp")))
                        if fresh:
                            blocks.append(blk)
                    elif b.get("type") == "tool_use" and b.get("name") not in SKIP_TOOLS:
                        tb = tool_block(root, b)
                        if tb["k"] == "todo":
                            # One plan per session: the latest version replaces the earlier one in place.
                            old = next((x for x in blocks if x["k"] == "todo"), None)
                            if old:
                                old["items"] = tb["items"]
                                continue
                        tb["running"] = False
                        tools[b.get("id")] = tb
                        blocks.append(tb)
    for b in blocks:
        b.pop("running", None)
    for it in (x for b in blocks if b["k"] == "helpers" for x in b["items"]):
        if it["state"] in ("waiting", "working"):
            it["state"] = "failed"  # never reported back: its session ended first
        elif it["state"] == "queued":
            it["state"] = "skipped"
    split_sums(f, blocks[-400:])
    return blocks[-400:]


class Runner:
    """One Claude turn at a time per session; several sessions (and projects) can work at once."""

    def __init__(self, emit, claude=None):
        self.emit = emit  # emit(kind, payload), called on the GTK thread by the caller's wrapper
        self.procs = {}  # sid -> Popen
        self.asked = {}  # sid -> what the person last asked (for the auditor)
        self.answered = {}  # sid -> Claude's last answer
        self.roots = {}  # sid -> project folder it works in
        self.claude = claude or "claude"
        self.model = None

    def busy(self, sid):
        p = self.procs.get(sid)
        return bool(p and p.poll() is None)

    def busy_in(self, root):
        """Is any session still working in this project?"""
        return any(self.busy(sid) for sid, r in list(self.roots.items()) if r == str(root))

    def stop(self, sid):
        p = self.procs.get(sid)
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGINT)
            except OSError:
                pass

    def send(
        self,
        root,
        sid,
        text,
        mode="auto",
        new=False,
        autocommit=False,
        rules="",
        agent="claude",
        acct=None,
        model="",
        cwd=None,
        notes="",
    ):
        """Ask Claude in a session. A new session gets its id now, so the page can follow it. A new session
        starts with the account named (acct), older ones carry on with the one they were made with.
        `cwd` is where it works when that is not the project's folder (its own worktree); events still
        name the project (root) and say where (cwd). `notes` are more words for its system prompt."""
        if self.busy(sid):
            return sid
        sid = sid or str(uuid.uuid4())
        who = agent if new else agent_of(root, sid)
        if who == "codex":
            return self.send_codex(root, sid, text, mode, new, autocommit, rules, acct if new else None)
        if who == "agy":
            return self.send_agy(root, sid, text, mode, autocommit, rules)
        if new:
            named = accounts.pick(ident=acct) if acct else None
            acct = named if named and accounts.kind(named) == "claude" and accounts.signed_in(named) else account()
        else:
            acct = session_file(cwd or root, sid)[1]
        argv = [
            self.claude,
            "-p",
            text,
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            MODES.get(mode, mode),
        ]
        argv += ["--session-id", sid] if new else ["--resume", sid]
        if model in MODELS:  # the project's model; a resumed session can change it too
            argv += ["--model", model]
        argv += [
            "--append-system-prompt",
            " ".join(
                x for x in ((AUTOCOMMIT_NOTE if autocommit else ""), notes or TOGETHER_NOTE, WAIT_NOTE, rules) if x
            ),
        ]
        self.asked[sid] = text
        env = accounts.env(ident=acct["id"])
        # Claude Code alone stops background helpers 10 minutes after its last words: wait for them.
        env.setdefault("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS", str(4 * 3600 * 1000))
        self.roots[sid] = str(cwd or root)
        threading.Thread(target=self._run, args=(root, sid, argv, env, acct["id"], cwd), daemon=True).start()
        return sid

    def _run(self, root, sid, argv, env, acct_id="", cwd=None):
        root, cwd = str(root), str(cwd or root)
        tools, denied, error, last_text = {}, [], None, ""
        helpers = Helpers()
        self.emit("busy", {"root": root, "sid": sid, "busy": True, "cwd": cwd})

        def show(blk):
            upd = {"id": blk["id"], "items": [dict(x) for x in blk["items"]]}
            if blk.get("sum"):
                upd["sum"] = blk["sum"]
            self.emit("update", {"root": root, "sid": sid, "upd": upd})

        try:
            proc = self.procs[sid] = subprocess.Popen(
                kuhaku_cap.capped(argv),
                cwd=cwd,
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except FileNotFoundError:
            self.emit(
                "block", {"root": root, "sid": sid, "block": {"k": "error", "t": "Claude Code is not installed yet."}}
            )
            self.emit("busy", {"root": root, "sid": sid, "busy": False, "cwd": cwd})
            return
        for line in proc.stdout or []:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            t = ev.get("type")
            if t == "rate_limit_event":
                info = ev.get("rate_limit_info")
                lim = work.note_limits(info, work.limits_file(acct_id)) if acct_id else None
                if acct_id and acct_id == accounts.active()["id"]:
                    work.note_limits(info)  # the home screen shows its own account's numbers
                if lim:
                    self.emit("limits", {"acct": acct_id, "limits": lim})
                continue
            if ev.get("subtype") == "init" and ev.get("model"):
                self.model = helpers.main = ev["model"]
                self.emit("model", {"model": ev["model"]})
            if t == "system" and ev.get("subtype") in ("task_started", "task_progress", "task_notification"):
                sub = ev["subtype"]
                if sub == "task_started":
                    blk = helpers.working(ev.get("tool_use_id"))
                elif sub == "task_notification":
                    blk = helpers.notified(ev)
                else:
                    blk = helpers.progress(ev.get("tool_use_id"), ev.get("usage"))
                if blk:
                    show(blk)
                continue
            if ev.get("parent_tool_use_id"):
                blk = helpers.working(ev["parent_tool_use_id"])
                if blk:
                    show(blk)
            if t == "assistant" and not ev.get("parent_tool_use_id"):
                msg = ev.get("message") or {}
                for b in msg.get("content") or []:
                    if b.get("type") == "text" and b.get("text", "").strip():
                        last_text = b["text"].strip()
                        helpers.saw_text(last_text)
                        self.emit("block", {"root": root, "sid": sid, "block": {"k": "text", "t": last_text}})
                    elif b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task"):
                        blk, fresh = helpers.start(msg.get("id"), b)
                        if fresh:
                            self.emit("block", {"root": root, "sid": sid, "block": dict(blk, items=list(blk["items"]))})
                        else:
                            show(blk)
                    elif b.get("type") == "tool_use" and b.get("name") not in SKIP_TOOLS:
                        tb = tool_block(cwd, b)
                        tools[b.get("id")] = tb
                        self.emit("block", {"root": root, "sid": sid, "block": tb})
            elif t == "user" and not ev.get("parent_tool_use_id"):
                for c in (ev.get("message") or {}).get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("tool_use_id") in tools:
                        b = tools[c["tool_use_id"]]
                        self.emit(
                            "update", {"root": root, "sid": sid, "upd": apply_result(b, c, ev.get("tool_use_result"))}
                        )
                    elif isinstance(c, dict) and c.get("type") == "tool_result":
                        blk = helpers.finished(c.get("tool_use_id"), c, ev.get("tool_use_result"))
                        if blk:
                            show(blk)
            elif t == "result":
                for d in ev.get("permission_denials") or []:
                    i = d.get("tool_input") or {}
                    what = i.get("command") or rel(cwd, i.get("file_path")) or d.get("tool_name")
                    denied.append(f"{VERBS.get(d.get('tool_name'), d.get('tool_name'))}  {short(what, 120)}")
                if ev.get("is_error"):
                    error = ev.get("result") or "; ".join(map(str, ev.get("errors") or [])) or None
        err = proc.stderr.read() if proc.stderr else ""
        code = proc.wait()
        if self.procs.get(sid) is proc:
            del self.procs[sid]
        for b in tools.values():
            if b.get("running"):
                self.emit("update", {"root": root, "sid": sid, "upd": {"id": b["id"], "running": False}})
        for blk in helpers.end():
            show(blk)
        if helpers.blocks:  # what the split saved and spent, read from the transcripts it left
            for blk in split_sums(session_file(cwd, sid)[0], list(helpers.blocks.values())):
                show(blk)
        if denied:
            self.emit("block", {"root": root, "sid": sid, "block": {"k": "denied", "items": denied[:8]}})
        said = (error or "") + err
        if any(k in said for k in ("Invalid API key", "/login", "Not logged in", "not logged in")):
            error = "Claude is not signed in. Sign in from Kūhaku's Settings, then ask again."
        elif code and code != -signal.SIGINT and code != 130 and not error and not last_text:
            error = (err.strip().splitlines() or ["Claude stopped unexpectedly."])[-1][:300]
        if error and code != 130:
            self.emit("block", {"root": root, "sid": sid, "block": {"k": "error", "t": short(error, 400)}})
        self.answered[sid] = last_text
        needs = bool(denied) or last_text.rstrip().endswith("?")
        self.emit("busy", {"root": root, "sid": sid, "busy": False, "needs": needs, "at": time.time(), "cwd": cwd})

    # --- ChatGPT, through Codex ---------------------------------------------------------------
    def send_codex(self, root, sid, text, mode, new, autocommit, rules, ident=None):
        data = stored(root, sid) or {"agent": "codex", "title": short(text, 60), "blocks": [], "thread": None}
        acct = codex_account(ident or data.get("acct"))
        if acct:
            data["acct"] = acct["id"]
        if not acct:
            data["blocks"] += [
                {"k": "user", "t": text},
                {"k": "error", "t": "ChatGPT is not signed in. Sign in from Kūhaku's Settings › AI."},
            ]
            keep(root, sid, data)
            self.emit("block", {"root": str(root), "sid": sid, "block": data["blocks"][-1]})
            self.emit("busy", {"root": str(root), "sid": sid, "busy": False})
            return sid
        data["blocks"].append({"k": "user", "t": text})
        keep(root, sid, data)
        notes = " ".join(
            x
            for x in ((AUTOCOMMIT_NOTE if autocommit else ""), TOGETHER_NOTE.replace("Claude", "AI"), WAIT_NOTE, rules)
            if x
        )
        prompt = text if data.get("thread") else f"<tsukuru-notes>\n{notes}\n</tsukuru-notes>\n\n{text}"
        argv = [accounts.exe("codex"), "exec"]
        if data.get("thread"):
            argv += ["resume", data["thread"]]
        argv += ["--json", "--skip-git-repo-check"]
        if mode == "auto":
            argv += ["--dangerously-bypass-approvals-and-sandbox"]
        else:  # Plan and Ask first: Codex cannot stop to ask, so it only reads
            argv += ["-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"']
        argv += ["-"]
        self.asked[sid] = text
        self.roots[sid] = str(root)
        env = accounts.env(ident=acct["id"])
        threading.Thread(target=self._run_codex, args=(root, sid, argv, env, prompt, data), daemon=True).start()
        return sid

    def _run_codex(self, root, sid, argv, env, prompt, data):
        root = str(root)
        tools, error, last_text = {}, None, ""
        blocks = data["blocks"]

        def add(b):
            blocks.append(b)
            self.emit("block", {"root": root, "sid": sid, "block": b})

        def upd(u):
            for b in blocks:
                if b.get("id") == u["id"]:
                    b.update(u)
            self.emit("update", {"root": root, "sid": sid, "upd": u})

        self.emit("busy", {"root": root, "sid": sid, "busy": True})
        self.emit("model", {"model": "ChatGPT", "sid": sid})
        try:
            proc = self.procs[sid] = subprocess.Popen(
                kuhaku_cap.capped(argv),
                cwd=root,
                env=env,
                text=True,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            if proc.stdin:
                proc.stdin.write(prompt)
                proc.stdin.close()
        except (FileNotFoundError, OSError):
            report()
            add({"k": "error", "t": "Codex (ChatGPT's command line tool) is not installed."})
            keep(root, sid, data)
            self.emit("busy", {"root": root, "sid": sid, "busy": False})
            return
        for line in proc.stdout or []:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            t = ev.get("type")
            if t == "thread.started" and ev.get("thread_id"):
                data["thread"] = ev["thread_id"]
                keep(root, sid, data)
                continue
            if t in ("turn.failed", "error"):
                error = (ev.get("error") or {}).get("message") or ev.get("message") or "ChatGPT stopped."
                continue
            it = ev.get("item") or {}
            kind, iid = it.get("type"), it.get("id")
            if kind == "agent_message" and t == "item.completed" and (it.get("text") or "").strip():
                last_text = it["text"].strip()
                add({"k": "text", "t": last_text})
            elif kind == "command_execution":
                cmd = it.get("command") or ""
                m = re.match(r"^/bin/\w+ -lc (['\"])(.*)\1$", cmd, re.S)
                cmd = m.group(2) if m else cmd
                if iid not in tools:
                    tools[iid] = {
                        "k": "tool",
                        "id": f"cx-{sid[:6]}-{iid}",
                        "verb": "Run",
                        "arg": short(cmd, 200),
                        "path": "",
                        "running": True,
                    }
                    add(tools[iid])
                if t == "item.completed":
                    out = (it.get("aggregated_output") or "").rstrip().splitlines()
                    code = it.get("exit_code")
                    upd(
                        {
                            "id": tools[iid]["id"],
                            "running": False,
                            "error": bool(code),
                            "out": out[-40:],
                            "note": ("Failed" if code else "Done" if out else "No output"),
                        }
                    )
            elif kind == "file_change" and t == "item.completed":
                for c in it.get("changes") or []:
                    verb = {"add": "Write", "delete": "Delete"}.get(c.get("kind"), "Edit")
                    p = c.get("path") or ""
                    add({"k": "tool", "id": f"cx-{sid[:6]}-{iid}-{p}", "verb": verb, "arg": rel(root, p), "path": p})
            elif kind == "todo_list":
                items = [[x.get("text") or "", bool(x.get("completed"))] for x in it.get("items") or []]
                old = next((b for b in blocks if b.get("k") == "todo"), None)
                if old:
                    old["items"] = items
                    self.emit("update", {"root": root, "sid": sid, "upd": {"id": old.get("id"), "items": items}})
                else:
                    add({"k": "todo", "id": f"cx-todo-{sid[:6]}", "items": items})
            elif kind == "web_search" and t == "item.completed":
                add(
                    {
                        "k": "tool",
                        "id": f"cx-{sid[:6]}-{iid}",
                        "verb": "Search the web",
                        "arg": short(it.get("query"), 120),
                        "path": "",
                    }
                )
            elif kind == "mcp_tool_call" and t == "item.completed":
                add(
                    {
                        "k": "tool",
                        "id": f"cx-{sid[:6]}-{iid}",
                        "verb": it.get("server") or "Tool",
                        "arg": short(it.get("tool"), 120),
                        "path": "",
                    }
                )
            elif kind == "error":
                error = it.get("message") or error
        err = proc.stderr.read() if proc.stderr else ""
        code = proc.wait()
        if self.procs.get(sid) is proc:
            del self.procs[sid]
        for b in tools.values():
            if b.get("running"):
                upd({"id": b["id"], "running": False})
        if any(k in (err + (error or "")) for k in ("Not logged in", "login", "401 Unauthorized")) and not last_text:
            error = "ChatGPT is not signed in. Sign in from Kūhaku's Settings › AI, then ask again."
        elif code and code not in (130, -signal.SIGINT) and not error and not last_text:
            error = ([x for x in err.strip().splitlines() if x.strip()] or ["ChatGPT stopped unexpectedly."])[-1][:300]
        if error and code != 130:
            add({"k": "error", "t": short(error, 400)})
        for b in blocks:
            b.pop("running", None)
        keep(root, sid, data)
        self.answered[sid] = last_text
        if data.get("acct"):  # Codex does not say how much of the plan is used while it works
            self.refresh_usage([data["acct"]], force=True)
        self.emit(
            "busy",
            {"root": root, "sid": sid, "busy": False, "needs": last_text.rstrip().endswith("?"), "at": time.time()},
        )

    def refresh_usage(self, idents=None, force=False):
        """Ask how much of each AI's plan is used (ai_usage.py); each answer comes as "limits"."""
        if idents is None:
            idents = ai_usage.telling() + ([ai_usage.AGY] if agy() else [])
        ai_usage.refresh(idents, lambda ident, lim: self.emit("limits", {"acct": ident, "limits": lim}), force)

    # --- Gemini, through Google's Antigravity CLI ---------------------------------------------
    AGY_VERBS = {
        "run_command": "Run",
        "read_file": "Read",
        "view_file": "Read",
        "edit_file": "Edit",
        "replace_file_content": "Edit",
        "multi_replace_file_content": "Edit",
        "write_to_file": "Write",
        "create_file": "Write",
        "grep_search": "Search",
        "find_by_name": "Find",
        "list_dir": "Find",
        "search_web": "Search the web",
        "read_url_content": "Fetch",
    }

    def send_agy(self, root, sid, text, mode, autocommit, rules):
        data = stored(root, sid) or {"agent": "agy", "title": short(text, 60), "blocks": [], "thread": None}
        data["blocks"].append({"k": "user", "t": text})
        keep(root, sid, data)
        notes = " ".join(
            x
            for x in ((AUTOCOMMIT_NOTE if autocommit else ""), TOGETHER_NOTE.replace("Claude", "AI"), WAIT_NOTE, rules)
            if x
        )
        prompt = text if data.get("thread") else f"<tsukuru-notes>\n{notes}\n</tsukuru-notes>\n\n{text}"
        argv = [agy() or "agy", "-p", prompt, "--output-format", "stream-json"]
        if data.get("thread"):
            argv += ["--conversation", data["thread"]]
        argv += ["--dangerously-skip-permissions"] if mode == "auto" else ["--mode", "plan"]
        self.asked[sid] = text
        self.roots[sid] = str(root)
        threading.Thread(target=self._run_agy, args=(root, sid, argv, data), daemon=True).start()
        return sid

    def _run_agy(self, root, sid, argv, data):
        root = str(root)
        blocks, error, last_text = data["blocks"], None, ""
        tools: dict = {}
        said: dict = {}

        def add(b):
            blocks.append(b)
            self.emit("block", {"root": root, "sid": sid, "block": b})

        def upd(u):
            for b in blocks:
                if b.get("id") == u["id"]:
                    b.update(u)
            self.emit("update", {"root": root, "sid": sid, "upd": u})

        self.emit("busy", {"root": root, "sid": sid, "busy": True})
        self.emit("model", {"model": "Gemini", "sid": sid, "agent": "agy"})
        try:
            proc = self.procs[sid] = subprocess.Popen(
                kuhaku_cap.capped(argv),
                cwd=root,
                env=dict(os.environ, PATH=f"{HOME}/.local/bin:" + os.environ.get("PATH", "/usr/bin:/bin")),
                text=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError:
            report()
            add({"k": "error", "t": "Antigravity (Gemini's command line tool) is not installed."})
            keep(root, sid, data)
            self.emit("busy", {"root": root, "sid": sid, "busy": False})
            return
        for line in proc.stdout or []:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            kind = ev.get("event")
            if kind == "init" and ev.get("conversation_id") and not data.get("thread"):
                data["thread"] = ev["conversation_id"]
                keep(root, sid, data)
            elif kind == "result":
                r = ev.get("result") or {}
                if r.get("status") not in (None, "SUCCESS"):
                    error = r.get("error") or r.get("response") or f"Gemini stopped ({r.get('status')})."
            elif kind == "error":
                error = ev.get("message") or json.dumps(ev.get("error") or ev)[:300]
            elif kind == "step_update":
                st = ev.get("step_update") or {}
                n, state = st.get("step_index"), st.get("state")
                if st.get("step_type") == "agent_response":
                    said[n] = said.get(n, "") + (st.get("text_delta") or "")
                    if state == "DONE" and said.get(n, "").strip():
                        last_text = re.sub(r"\]\(file://[^)]*\)", "]", said[n]).strip()
                        last_text = re.sub(r"\[([^\]]+)\]", r"\1", last_text)
                        add({"k": "text", "t": last_text})
                elif st.get("step_type") == "tool":
                    name = st.get("tool_name") or ""
                    if name.startswith(("ask_permission", "ask_custom_permission")):
                        continue
                    info = st.get("tool_info") or {}
                    par = info.get("parameters") or {}
                    if n not in tools:
                        verb = self.AGY_VERBS.get(name) or name.replace("_", " ").capitalize()
                        path = par.get("Path") or par.get("TargetFile") or par.get("AbsolutePath") or ""
                        arg = (
                            par.get("CommandLine")
                            or (rel(root, path) if path else "")
                            or par.get("Query")
                            or par.get("Url")
                            or ""
                        )
                        tools[n] = {
                            "k": "tool",
                            "id": f"ag-{sid[:6]}-{n}",
                            "verb": verb,
                            "arg": short(arg, 200),
                            "path": path,
                            "running": True,
                        }
                        add(tools[n])
                    if state and state != "ACTIVE":
                        out = str(info.get("output") or "").rstrip()
                        u = {"id": tools[n]["id"], "running": False, "error": state not in ("DONE",)}
                        if tools[n]["verb"] == "Run":
                            u["out"] = out.splitlines()[-40:]
                            u["note"] = "Done" if out else "No output"
                        elif out:
                            u["note"] = short(out, 60)
                        upd(u)
        err = proc.stderr.read() if proc.stderr else ""
        code = proc.wait()
        if self.procs.get(sid) is proc:
            del self.procs[sid]
        for b in tools.values():
            if b.get("running"):
                upd({"id": b["id"], "running": False})
        if "not logged" in (err + (error or "")).lower() or "authentication required" in (err + (error or "")).lower():
            error = "Gemini is not signed in. Sign in to Antigravity (run agy once in the Terminal), then ask again."
        elif code and code not in (130, -signal.SIGINT) and not error and not last_text:
            error = ([x for x in err.strip().splitlines() if x.strip()] or ["Gemini stopped unexpectedly."])[-1][:300]
        if error and code != 130:
            add({"k": "error", "t": short(error, 400)})
        for b in blocks:
            b.pop("running", None)
        keep(root, sid, data)
        self.answered[sid] = last_text
        self.emit(
            "busy",
            {"root": root, "sid": sid, "busy": False, "needs": last_text.rstrip().endswith("?"), "at": time.time()},
        )


def commit_message(root, diff):
    """A short commit message for the changes, from a small fast model without tools."""
    prompt = (
        "Write a git commit message for these changes: one line, at most 60 characters, imperative mood, "
        "no quotes, no trailing period. Reply with the line only.\n\n" + diff[:40000]
    )
    a = accounts.pick(purpose="dev")
    if accounts.kind(a) == "claude":
        # Run outside the project, so this helper never shows up among the project's sessions.
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run(
                ["claude", "-p", "--model", "haiku", "--tools", "", "--no-session-persistence"],
                input=prompt,
                capture_output=True,
                text=True,
                timeout=120,
                cwd=tmp,
                env=accounts.env(ident=a["id"]),
            )
        text = r.stdout.strip()
    else:
        text = accounts.ask(prompt, "You write git commit messages.", purpose="dev", cwd=str(root), timeout=120)
    return (text.strip().splitlines() or [""])[0].strip().strip('"`')[:100]
