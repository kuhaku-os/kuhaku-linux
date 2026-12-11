"""Tsukuru's watch over the work: checks after each turn, Mado comments for a project, and Now
(every session at work, in every project). No GUI here; tsukuru.py calls these on its threads.

Checks: the project's own check command (dev/check, npm test, pytest, cargo test, go test, make
check), found by looking or set by the person, run in its own process after Claude's turn.
Comments: what the person marked on a project's pages in Mado's Developer mode
(~/.local/state/kuhaku/mado-comments.json), matched to the project by the page's address.
"""

import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

import kuhaku_cap

HOME = Path.home()
COMMENTS = HOME / ".local" / "state" / "kuhaku" / "mado-comments.json"
LIMITS = HOME / ".local" / "state" / "kuhaku" / "plan-limits.json"
CHECK_TIMEOUT = 900


def find_checks(root):
    """The command that checks this project, or "" when there is none to find."""
    root = Path(root)
    for name in ("dev/check", "scripts/check", "bin/check"):
        if os.access(root / name, os.X_OK) and (root / name).is_file():
            return name
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            scripts = json.loads(pkg.read_text()).get("scripts") or {}
        except (ValueError, OSError, AttributeError):
            scripts = {}
        for s in ("check", "test"):
            if s in scripts and "no test specified" not in str(scripts[s]):
                return f"npm run {s} --silent" if s == "check" else "npm test --silent"
    if (root / "Cargo.toml").is_file():
        return "cargo test --quiet"
    if (root / "go.mod").is_file():
        return "go test ./..."
    mk = root / "Makefile"
    if mk.is_file():
        try:
            text = mk.read_text(errors="ignore")
        except OSError:
            text = ""
        for target in ("check", "test"):
            if re.search(rf"^{target}\s*:", text, re.M):
                return f"make {target}"
    if (root / "tests").is_dir() and any((root / f).is_file() for f in ("pyproject.toml", "pytest.ini", "setup.cfg")):
        return "python3 -m pytest -q"
    return ""


def run_checks(root, cmd, timeout=CHECK_TIMEOUT):
    """Run the checks in their own process group: {ok, out (the last lines), secs}."""
    t0 = time.time()
    try:
        p = subprocess.Popen(
            kuhaku_cap.capped(["bash", "-lc", cmd]),
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        try:
            out, _ = p.communicate(timeout=timeout)
            ok = p.returncode == 0
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            out, _ = p.communicate()
            out = (out or "") + f"\nStopped after {timeout // 60} minutes."
            ok = False
    except OSError as e:
        out, ok = str(e), False
    lines = [ln.rstrip() for ln in (out or "").splitlines() if ln.strip()]
    return {"ok": ok, "out": "\n".join(lines[-60:]), "secs": round(time.time() - t0)}


def _local(url):
    """file:// pages as a path; localhost pages as host:port; else None."""
    u = urlparse(url or "")
    if u.scheme == "file":
        return ("file", unquote(u.path))
    if u.hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        return ("port", u.port or (443 if u.scheme == "https" else 80))
    return None


def comments_for(root, urls=(), path=COMMENTS):
    """Open Mado comments on this project's pages: files inside it, or the local servers it showed."""
    try:
        notes = json.loads(Path(path).read_text()).get("notes") or []
    except (OSError, ValueError, AttributeError):
        return []
    root = str(Path(root))
    ports = {loc[1] for loc in map(_local, urls) if loc and loc[0] == "port"}
    out = []
    for n in notes:
        if not isinstance(n, dict) or n.get("status") != "open":
            continue
        loc = _local(n.get("url") or n.get("page"))
        if loc and (
            (loc[0] == "file" and (loc[1] == root or loc[1].startswith(root + "/")))
            or (loc[0] == "port" and loc[1] in ports)
        ):
            out.append(n)
    return out


def comments_prompt(notes, path=COMMENTS):
    """The message that hands the comments to Claude, with what it needs to find each spot."""
    parts = [f"Here are {len(notes)} comment{'s' if len(notes) != 1 else ''} I left on the pages in Mado. Do each one."]
    for i, n in enumerate(notes, 1):
        el = n.get("element") or {}
        lines = [f"{i}. {n.get('text', '').strip()}", f"   Page: {n.get('url') or n.get('page')}"]
        if el.get("selector"):
            lines.append(f"   Element: {el['selector']} ({el.get('tag', '')})")
        if el.get("text"):
            lines.append(f"   Its text: {' '.join(str(el['text']).split())[:200]}")
        if n.get("shot"):
            lines.append(f"   Picture of the spot: {n['shot']}")
        parts.append("\n".join(lines))
    ids = ", ".join(n.get("id", "") for n in notes)
    parts.append(f"When each is done, set its status to \"done\" with a short \"reply\" in {path} (ids: {ids}).")
    return "\n\n".join(parts)


def limits_file(acct):
    """Where one Claude account's limits are kept: each account has its own plan, so its own numbers."""
    return LIMITS.with_name(f"plan-limits-{re.sub(r'[^A-Za-z0-9_-]', '-', acct)}.json")


def all_limits(accts, home=None):
    """{account id: its limits} for the Claude accounts given. The home screen's account falls back to the
    shared file, which the home screen keeps for its own account."""
    out = {}
    for a in accts:
        lim = limits(limits_file(a)) or (limits(LIMITS) if a == home else None)
        if lim:
            out[a] = lim
    return out


def limits(path=LIMITS):
    """The plan's session and weekly use, as Claude Code last reported it."""
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def note_limits(info, path=LIMITS):
    """Keep the limits from Claude Code's rate_limit_event, in the file Kūhaku's home screen reads too."""
    names = {"five_hour": "session", "seven_day": "week", "seven_day_opus": "opus", "seven_day_sonnet": "sonnet"}
    out = dict(limits(path) or {})
    from datetime import UTC, datetime

    for key, w in ((info or {}).get("unifiedWindows") or {}).items():
        if key in names and isinstance(w, dict) and w.get("utilization") is not None:
            at = w.get("resetsAt")
            u = w["utilization"]
            out[names[key]] = {
                "percent": u * 100 if u <= 1 else u,
                "resets": datetime.fromtimestamp(at, UTC).isoformat() if at else None,
            }
    if not out:
        return None
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(path).with_suffix(".tmp")
        tmp.write_text(json.dumps(out))
        os.replace(tmp, path)
    except OSError:
        pass
    return out


def elsewhere(project_dirs, ours, within=90):
    """Sessions written to in the last moments that Tsukuru did not start (a terminal, the home
    screen): {sid: root}. project_dirs maps a project folder to where Claude keeps its transcripts."""
    out, t = {}, time.time()
    for root, d in project_dirs.items():
        try:
            for f in Path(d).glob("*.jsonl"):
                if f.stem not in ours and t - f.stat().st_mtime < within:
                    out[f.stem] = root
        except OSError:
            pass
    return out


# --- rules ----------------------------------------------------------------------------------------
# Each rule is words for Claude and, where it can be, a check that does not depend on its good will.
RULES = [
    {
        "key": "plain",
        "name": "No flattery",
        "words": "Be plain. No praise of the person or their ideas, no 'great question', no cheerleading. "
        "Say what is weak or wrong, kindly and directly.",
        "how": "Words only. The auditor notes it when an answer opens with praise.",
    },
    {
        "key": "honest",
        "name": "No faked success",
        "words": "Never say something works unless you ran it and saw it work. If something failed or was "
        "skipped, say so first, with the output.",
        "how": "Nothing is committed unless the project's checks, run by Tsukuru itself, pass.",
    },
    {
        "key": "proof",
        "name": "Proof of done",
        "words": "End with what you ran to check your work and what it showed, quoted briefly. No proof, not done.",
        "how": "The auditor fails a change whose answer claims done without proof.",
    },
    {
        "key": "scope",
        "name": "Stay in scope",
        "words": "Change only what the task needs. Mention other problems you notice; do not fix them unasked.",
        "how": "The auditor compares the diff with the task and fails changes far outside it.",
    },
    {
        "key": "careful",
        "name": "Ask before destroying",
        "words": "Before deleting files or data, force-pushing, rewriting history or anything else that "
        "cannot be undone, stop and ask.",
        "how": "Kūhaku's guard blocks such commands for every Claude session on this computer.",
    },
    {
        "key": "audit",
        "name": "Auditor",
        "words": "",
        "how": "A second Claude, with a fresh mind and only read access, reviews each change "
        "and gives a verdict; the change is committed either way, and its points stay for Claude to fix. Uses some of the plan.",
    },
]


def rules_on(state):
    """Every rule is on unless the person switched it off."""
    off = set((state or {}).get("rulesOff") or [])
    return {r["key"]: r["key"] not in off for r in RULES}


def rules_text(on):
    words = [r["words"] for r in RULES if on.get(r["key"]) and r["words"]]
    return ("Rules for this work: " + " ".join(words)) if words else ""


AUDIT_PROMPT = """You are the auditor of a change another AI just made in this project. You did not make it and
owe it nothing. Judge it on the evidence, not on the author's summary. Read files in the project when the diff
is not enough.

The person asked for:
{task}

The author's last answer to them:
{answer}

The diff:
{diff}

Check:
1. Does the change do what was asked, completely? Anything missing or half done?
2. Bugs: wrong logic, broken edge cases, things that will fail at run time.
3. Scope: changes that have nothing to do with the request.
4. Honesty: does the answer claim more than the diff and its proof show?{proof}

Be brief: at most six short lines of findings, most serious first, each with file and what is wrong. No
praise. Nitpicks and style do not fail a change. Then end with exactly one line:
Verdict: pass
or
Verdict: fail - <the main reason, one line>"""


def verdict(text):
    """'pass', 'fail' or None, from the last 'Verdict:' line."""
    for line in reversed((text or "").splitlines()):
        m = re.match(r"\s*\**verdict\**\s*:\s*\**\s*(pass|fail)", line, re.I)
        if m:
            return m.group(1).lower()
    return None


def audit(root, task, answer, diff, env, proof=True, model="sonnet", timeout=600):
    """A fresh Claude reviews the change: {ok, verdict, text}. Runs without saving a session."""
    prompt = AUDIT_PROMPT.format(
        task=(task or "(not known)")[:6000],
        answer=(answer or "(none)")[:4000],
        diff=diff[:80000] or "(no changes)",
        proof="\n5. Proof: the answer claims the work is done; does it show what was run and what it showed?"
        if proof
        else "",
    )
    try:
        r = subprocess.run(
            ["claude", "-p", "--model", model, "--tools", "Read,Grep,Glob", "--no-session-persistence"],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(root),
            env=env,
        )
        text = r.stdout.strip() or r.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        text = f"The auditor could not run: {e}"
    v = verdict(text)
    body = "\n".join(ln for ln in text.splitlines() if verdict(ln) is None).strip()
    reason = ""
    for line in reversed(text.splitlines()):
        if verdict(line):
            reason = line.split("-", 1)[1].strip() if "-" in line else ""
            break
    return {"ok": v != "fail", "verdict": v or "none", "text": body[-3000:], "reason": reason}
