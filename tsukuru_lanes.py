"""Tsukuru's parallel work: sessions on their own git worktree and branch, Land, and the queue.

A session started "on its own branch" works in a git worktree of its own (under
~/.local/share/kuhaku/worktrees), on a branch `tsukuru/<words>` made from the project's current
branch. Its turns are checked and committed there, never pushed; Land brings it home: what is left
is committed, the project's branch is merged in, the checks run, the project's branch fast-forwards
to it and is pushed, and the worktree and branch go. Claude Code keys its transcripts by folder, so
the session lives on in History; asking it again after landing makes the worktree anew.

The queue: tasks fired at a project at any time. When there is room (jobs.slots: memory, the plan,
the person's "jobs at once"), the next one starts as a new session on its own branch. A task like
one already at work is marked so, and can be handed to that session instead.

No GUI here; tsukuru.py calls these on its threads. Kept in ~/.local/state/kuhaku/tsukuru-lanes.json.
"""

import json
import os
import re
import time
import uuid
from pathlib import Path

from kuhaku_log import report  # faults go to the log instead of vanishing
from tsukuru_tools import run

HOME = Path.home()
FILE = HOME / ".local" / "state" / "kuhaku" / "tsukuru-lanes.json"
TREES = HOME / ".local" / "share" / "kuhaku" / "worktrees"
PREFIX = "tsukuru/"
# Left out of git, but a worktree cannot work without them: shared with the main folder by a link.
SHARED = ("node_modules", ".venv", "venv", ".env", ".env.local")

# Words for Claude in a session on its own branch, instead of "others work in this folder".
APART_NOTE = (
    "You work in your own git worktree, on branch {branch}, apart from the project's main folder "
    "({root}); other sessions may work beside you on branches of their own. Stay in this worktree: "
    "do not change files in the main folder or switch branches. Tsukuru commits your work on this "
    "branch after each turn; the person lands it (merge, checks, push) when it is ready."
)
# A task with helpers allowed: Claude judges first, and splits only what is truly independent.
SPLIT_NOTE = (
    "Helpers are allowed for this task. First judge it. If it has parts that are truly independent "
    "(each can be done without the others' results, and they change different files or none, such "
    "as gathering the same facts for many countries), write the plan first in a short paragraph "
    "that starts with 'Plan:' and names each helper's job, then start all the helpers at once: "
    "several Agent tool calls in one message, in the foreground. Give each helper a complete brief "
    "that stands on its own. Choose each helper's model by what its job needs: model 'haiku' for "
    "simple gathering or lookups, 'sonnet' for parts that need some judgement. Keep the judgement, "
    "the merging and the final answer for yourself. If the parts share files, depend on each other "
    "or must agree on decisions, do not split: do it as one, and say in one line why. At most 8 helpers."
)


class LaneError(Exception):
    """Something the person can act on, in their words."""


# --- the file ---------------------------------------------------------------------------------------
def load(path=FILE):
    try:
        d = json.loads(Path(path).read_text())
    except FileNotFoundError:
        d = {}
    except Exception:
        report()
        d = {}
    d.setdefault("trees", {})
    d.setdefault("queue", [])
    d.setdefault("paused", False)
    return d


def save(d, path=FILE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    os.replace(tmp, path)


# --- worktrees --------------------------------------------------------------------------------------
def slug(text, most=36):
    """A branch's words from the task: 'Fix the login page' -> 'fix-the-login-page'."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    out = ""
    for w in words:
        if len(out) + len(w) + 1 > most:
            break
        out = f"{out}-{w}" if out else w
    return out or "task"


def ready(root):
    """'' when the project can have worktrees, else why not, in plain words."""
    if run(["git", "rev-parse", "--is-inside-work-tree"], cwd=root)[0] != 0:
        return "It is not a git repository."
    if run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=root)[0] != 0:
        return "It has no commits yet."
    if run(["git", "symbolic-ref", "-q", "--short", "HEAD"], cwd=root)[0] != 0:
        return "Its folder is not on a branch."
    return ""


def _free_branch(root, base):
    name, n = PREFIX + base, 2
    while run(["git", "rev-parse", "--verify", "-q", f"refs/heads/{name}"], cwd=root)[0] == 0:
        name, n = f"{PREFIX}{base}-{n}", n + 1
    return name


def create(root, sid, title, trees=TREES):
    """A new worktree and branch for a session: its record."""
    root = Path(root)
    why = ready(root)
    if why:
        raise LaneError(f"No own branch here: {why}")
    onto = run(["git", "symbolic-ref", "--short", "HEAD"], cwd=root)[1]
    base = run(["git", "rev-parse", "HEAD"], cwd=root)[1]
    branch = _free_branch(root, slug(title))
    path = Path(trees) / re.sub(r"[^A-Za-z0-9._-]", "-", root.name) / branch[len(PREFIX) :]
    path.parent.mkdir(parents=True, exist_ok=True)
    c, o, e = run(["git", "worktree", "add", "-b", branch, str(path), base], cwd=root, timeout=120)
    if c != 0:
        raise LaneError("Could not make its worktree: " + (e or o).splitlines()[-1][:200])
    share_ignored(root, path)
    return {
        "sid": sid,
        "root": str(root),
        "path": str(path),
        "branch": branch,
        "onto": onto,
        "base": base,
        "title": title,
        "at": time.time(),
    }


def share_ignored(root, path):
    """Link what git leaves out but the work needs (installed packages, local settings) from the
    main folder, and keep the links out of git: a link to a folder is not matched by `node_modules/`."""
    root, path = Path(root), Path(path)
    linked = []
    for name in SHARED:
        src, dst = root / name, path / name
        if src.exists() and not dst.exists() and run(["git", "check-ignore", "-q", name], cwd=root)[0] == 0:
            try:
                dst.symlink_to(src)
                linked.append(name)
            except OSError:
                report()
    if not linked:
        return
    _, common, _ = run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=root)
    exclude = Path(common) / "info" / "exclude"
    try:
        have = exclude.read_text().splitlines() if exclude.exists() else []
        add = [f"/{n}" for n in linked if f"/{n}" not in have]
        if add:
            exclude.parent.mkdir(parents=True, exist_ok=True)
            with open(exclude, "a") as fh:
                fh.write("".join(f"{a}\n" for a in add))
    except OSError:
        report()


def ensure(rec):
    """The worktree of a record, made again if it was landed or removed: Claude Code finds its
    session by the folder, so the same path brings the same conversation back."""
    path, root = Path(rec["path"]), rec["root"]
    if (path / ".git").exists():
        return rec
    run(["git", "worktree", "prune"], cwd=root)
    path.parent.mkdir(parents=True, exist_ok=True)
    has = run(["git", "rev-parse", "--verify", "-q", f"refs/heads/{rec['branch']}"], cwd=root)[0] == 0
    argv = ["git", "worktree", "add", str(path), rec["branch"]]
    if not has:
        onto = run(["git", "symbolic-ref", "--short", "HEAD"], cwd=root)[1] or rec.get("onto")
        rec["onto"] = onto
        rec["base"] = run(["git", "rev-parse", "HEAD"], cwd=root)[1]
        argv = ["git", "worktree", "add", "-b", rec["branch"], str(path), rec["base"]]
    c, o, e = run(argv, cwd=root, timeout=120)
    if c != 0:
        raise LaneError("Could not make its worktree again: " + (e or o).splitlines()[-1][:200])
    share_ignored(root, path)
    rec.pop("landed", None)
    return rec


def status(rec):
    """Where a branch stands: commits ahead of the branch it lands on, files not yet committed,
    and the lines it changes."""
    path = rec["path"]
    if rec.get("landed") or not (Path(path) / ".git").exists():
        return {"exists": False, "ahead": 0, "dirty": 0, "files": 0, "add": 0, "del": 0}
    onto = rec.get("onto") or "HEAD"
    _, ahead, _ = run(["git", "rev-list", "--count", f"{onto}..HEAD"], cwd=path)
    _, behind, _ = run(["git", "rev-list", "--count", f"HEAD..{onto}"], cwd=path)
    _, dirty, _ = run(["git", "status", "--porcelain"], cwd=path)
    _, stat, _ = run(["git", "diff", "--numstat", f"{onto}...HEAD"], cwd=path)
    add = dele = files = 0
    for line in stat.splitlines():
        a, d, *_ = (line.split("\t") + ["", ""])[:3]
        files += 1
        add += int(a) if a.isdigit() else 0
        dele += int(d) if d.isdigit() else 0
    return {
        "exists": True,
        "ahead": int(ahead) if ahead.isdigit() else 0,
        "behind": int(behind) if behind.isdigit() else 0,
        "dirty": len([x for x in dirty.splitlines() if x.strip()]),
        "files": files,
        "add": add,
        "del": dele,
    }


def commit_all(path, message):
    """Commit everything in a worktree on its branch: '' when done or nothing to do, else why not."""
    if not run(["git", "status", "--porcelain"], cwd=path)[1].strip():
        return ""
    c, o, e = run(["git", "add", "-A"], cwd=path)
    if c == 0:
        c, o, e = run(["git", "commit", "-q", "-m", message or "Changes from Tsukuru"], cwd=path)
    return "" if c == 0 else (e or o or "Could not commit").splitlines()[-1][:200]


def land(rec, checks, message, push, say=lambda step: None):
    """Bring a branch home. `checks(path)` -> {ok, out, secs} runs the project's checks, `message(path)`
    writes a commit message for what is left, `push(root)` -> (code, out, err). `say(step)` tells how far
    it is. Returns {ok, step, said, out?}: a failure stops where it happened and leaves everything as it was."""
    root, path, branch, onto = rec["root"], rec["path"], rec["branch"], rec["onto"]
    ensure(rec)
    say("commit")
    if run(["git", "status", "--porcelain"], cwd=path)[1].strip():
        why = commit_all(path, message(path))
        if why:
            return {"ok": False, "step": "commit", "said": why}
    here = run(["git", "symbolic-ref", "-q", "--short", "HEAD"], cwd=root)[1]
    if here != onto:
        return {"ok": False, "step": "home", "said": f"The project's folder is on {here or 'no branch'}, not {onto}."}
    say("merge")
    c, o, e = run(["git", "merge", "--no-edit", "-q", onto], cwd=path, timeout=120)
    if c != 0:
        _, files, _ = run(["git", "diff", "--name-only", "--diff-filter=U"], cwd=path)
        run(["git", "merge", "--abort"], cwd=path)
        return {
            "ok": False,
            "step": "merge",
            "said": f"It conflicts with what changed on {onto} since.",
            "files": files.splitlines()[:20],
        }
    _, ahead, _ = run(["git", "rev-list", "--count", f"{onto}..{branch}"], cwd=root)
    if ahead == "0":
        remove(rec, force=True)
        return {"ok": True, "step": "done", "said": "Nothing to land: the branch adds nothing.", "pushed": False}
    say("checks")
    res = checks(path)
    if res and not res.get("ok"):
        return {"ok": False, "step": "checks", "said": "The checks failed on the branch.", "out": res.get("out", "")}
    say("merge")
    c, o, e = run(["git", "merge", "--ff-only", "-q", branch], cwd=root, timeout=120)
    if c != 0:
        said = (e or o or "").strip().splitlines()
        return {
            "ok": False,
            "step": "home",
            "said": "Could not bring it into the project's folder: " + (said[-1][:200] if said else "unknown"),
        }
    pushed = None
    if run(["git", "remote"], cwd=root)[1].strip():
        say("push")
        c, o, e = push(root)
        pushed = c == 0
        if not pushed:
            remove(rec, force=True)
            return {
                "ok": True,
                "step": "done",
                "said": "Landed, but not pushed: " + ((e or o or "push failed").splitlines() or [""])[-1][:160],
                "pushed": False,
            }
    remove(rec, force=True)
    return {"ok": True, "step": "done", "said": "Landed and pushed." if pushed else "Landed.", "pushed": bool(pushed)}


def remove(rec, force=False):
    """The worktree and its branch go. `force` drops a branch that was not merged: only after asking."""
    root, path = rec["root"], rec["path"]
    if (Path(path) / ".git").exists():
        c, o, e = run(["git", "worktree", "remove", "--force", path], cwd=root, timeout=120)
        if c != 0:
            raise LaneError("Could not remove its worktree: " + (e or o).splitlines()[-1][:200])
    run(["git", "worktree", "prune"], cwd=root)
    c, o, e = run(["git", "branch", "-D" if force else "-d", rec["branch"]], cwd=root)
    if c != 0 and "not found" not in (e or o):
        raise LaneError("Its branch stays: " + (e or o).splitlines()[-1][:200])
    rec["landed"] = time.time()
    return rec


# --- the queue --------------------------------------------------------------------------------------
def task(root, text, mode="auto", builder="", split=False):
    return {
        "id": uuid.uuid4().hex[:12],
        "root": str(root),
        "text": text.strip(),
        "mode": mode or "auto",
        "builder": builder or "",
        "split": bool(split),
        "at": time.time(),
        "held": False,
    }


def words(text):
    return {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower())} - STOP


STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "then",
        "them",
        "they",
        "you",
        "your",
        "are",
        "was",
        "were",
        "have",
        "has",
        "not",
        "but",
        "all",
        "any",
        "can",
    }
)


def similar(a, b):
    """How alike two tasks are, 0 to 1, by their words."""
    x, y = words(a), words(b)
    if not x or not y:
        return 0.0
    return len(x & y) / len(x | y)


def like(text, working, at_least=0.5):
    """The working session (sid -> what it was asked) most like a task, if any is alike enough."""
    best, score = None, at_least
    for sid, asked in working.items():
        s = similar(text, asked)
        if s >= score:
            best, score = sid, s
    return best


def move(queue, ident, how):
    """Up, later (to the end), hold / go on, drop: the queue changed in place; True if found."""
    i = next((n for n, q in enumerate(queue) if q["id"] == ident), None)
    if i is None:
        return False
    q = queue[i]
    if how == "up" and i > 0:
        queue[i - 1], queue[i] = queue[i], queue[i - 1]
    elif how == "later":
        queue.append(queue.pop(i))
    elif how == "hold":
        q["held"] = not q.get("held")
    elif how == "drop":
        queue.pop(i)
    return True


def next_tasks(queue, room, busy_sids, paused=False):
    """Which tasks start now, in order: those handed to a session wait for it to be free."""
    if paused or room <= 0:
        return []
    out = []
    for q in queue:
        if q.get("held") or q.get("starting"):
            continue
        if q.get("give") and q["give"] in busy_sids:
            continue
        out.append(q)
        if len(out) >= room:
            break
    return out
