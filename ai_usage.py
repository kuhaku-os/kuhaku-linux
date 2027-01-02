"""How much of each AI account's plan is used, asked of the AI's own tool: Claude Code's /usage,
Codex's app server, Antigravity's /usage. None of these asks a model anything, so none uses the plan.

Asked only when someone looks (the switcher, Settings › AI, Tsukuru's choice of AI), at most once a
minute per account, on threads that mostly wait. The numbers go in plan_limits.py's file for the
account, so the line of jobs and Tsukuru's meter see them too. Kūhaku never reads the sign-in itself."""

import json
import re
import subprocess
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import claude_accounts as accounts
import plan_limits
from kuhaku_log import report

SHARED = Path.home() / ".local" / "state" / "kuhaku" / "plan-limits.json"
KINDS = ("claude", "codex")  # the kinds of account whose tool says how much is used
AGY = "agy"  # Gemini in Tsukuru: Antigravity has one sign-in for the computer, kept under this name
FRESH = 60  # seconds: asked again only after this
TIMEOUT = 25

_asked: dict[str, float] = {}
_lock = threading.Lock()

LINE = re.compile(r"^Current (session|week)(?: \(([^)]+)\))?: (\d+(?:\.\d+)?)% used(.*)$", re.M)
RESETS = re.compile(
    r"resets (?:([A-Z][a-z]{2}) (\d{1,2}),? (?:at )?)?(\d{1,2})(?::(\d{2}))?\s*([ap]m)(?: \(([^)]+)\))?", re.I
)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def file_for(ident):
    return plan_limits.file_for(SHARED, ident)


def read(ident):
    """What was last heard of an account: {"session": {percent, resets}, "week": …}, or None."""
    return plan_limits.read(file_for(ident))


def reset_time(text, now=None):
    """ "resets Jan 2, 1:40am (Europe/Prague)" as an ISO time, or None. It names no year: the next one."""
    m = RESETS.search(text)
    if not m:
        return None
    month, day, hour, minute, half, zone = m.groups()
    try:
        tz = ZoneInfo(zone) if zone else None
    except (KeyError, ValueError, OSError):
        return None
    now = now.astimezone(tz) if now else datetime.now(UTC).astimezone(tz)
    hour = int(hour) % 12 + (12 if half.lower() == "pm" else 0)
    at = now.replace(hour=hour, minute=int(minute or 0), second=0, microsecond=0)
    try:
        if month:
            at = at.replace(month=MONTHS.index(month.lower()) + 1, day=int(day))
            if at < now - timedelta(days=180):
                at = at.replace(year=at.year + 1)
        elif at < now:
            at += timedelta(days=1)
    except ValueError:
        return None
    return at.astimezone(UTC).isoformat()


def from_claude(text, now=None):
    """Claude Code's /usage in words, as limits. {} when it has no plan to speak of."""
    out = {}
    for window, model, used, rest in LINE.findall(text or ""):
        every = window == "session" or not model or model.lower() == "all models"
        out[window if every else model.lower()] = {"percent": float(used), "resets": reset_time(rest, now)}
    return out


def from_codex(answer):
    """Codex's account/rateLimits/read. Its windows say how long they are: up to a day is the session."""
    limits = (answer or {}).get("rateLimits") or {}
    out = {}
    for w in (limits.get("primary"), limits.get("secondary")):
        if not isinstance(w, dict) or w.get("usedPercent") is None:
            continue
        at = w.get("resetsAt")
        out["session" if (w.get("windowDurationMins") or 0) <= 1440 else "week"] = {
            "percent": float(w["usedPercent"]),
            "resets": datetime.fromtimestamp(at, UTC).isoformat() if at else None,
        }
    return out


def from_agy(text):
    """Antigravity's /usage: "Gemini Models<tab>Weekly Limit Remaining<tab>100%<tab>time"."""
    out = {}
    for line in (text or "").splitlines():
        cells = [c.strip() for c in line.split("\t")]
        if len(cells) < 3 or not cells[0].startswith("Gemini") or "Remaining" not in cells[1]:
            continue
        m = re.fullmatch(r"(\d+(?:\.\d+)?)%", cells[2])
        if m:
            out["week" if "week" in cells[1].lower() else "session"] = {
                "percent": 100 - float(m.group(1)),
                "resets": cells[3] if len(cells) > 3 else None,
            }
    return out


def _words(argv, env=None):
    with tempfile.TemporaryDirectory() as tmp:  # no project's instructions or settings are read
        r = subprocess.run(
            argv, capture_output=True, text=True, timeout=TIMEOUT, cwd=tmp, env=env, stdin=subprocess.DEVNULL
        )
    return r.stdout


def _ask_claude(acct):
    argv = [accounts.exe("claude"), "-p", "/usage", "--output-format", "json"]
    argv += ["--no-session-persistence", "--strict-mcp-config", "--safe-mode"]
    try:
        said = json.loads(_words(argv, accounts.env(ident=acct["id"])) or "{}")
    except ValueError:
        return {}  # words instead of JSON: not signed in, or a version that does not know it
    return from_claude(said.get("result") if said.get("local_command") == "usage" else "")


def _ask_codex(acct):
    p = subprocess.Popen(
        [accounts.exe("codex"), "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=accounts.env(ident=acct["id"]),
    )
    stop = threading.Timer(TIMEOUT, p.kill)
    stop.start()
    assert p.stdin and p.stdout
    to, back = p.stdin, p.stdout
    try:

        def say(what):
            to.write(json.dumps(what) + "\n")
            to.flush()

        say({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "kuhaku", "version": "1"}}})
        for line in back:
            try:
                got = json.loads(line)
            except ValueError:
                continue
            if got.get("id") == 1:
                say({"method": "initialized"})
                say({"id": 2, "method": "account/rateLimits/read"})
            elif got.get("id") == 2:
                return from_codex(got.get("result"))
        return {}
    finally:
        stop.cancel()
        p.kill()
        p.wait()
        for pipe in (to, back):
            try:
                pipe.close()
            except OSError:
                pass  # it was gone before the last word was sent


def ask(ident):
    """One account's use, asked now and kept. What was known stays when the tool does not say."""
    try:
        if ident == AGY:
            got = from_agy(_words([str(Path.home() / ".local/bin/agy"), "-p", "/usage"]))
        else:
            acct = accounts.pick(ident=ident)
            got = {"claude": _ask_claude, "codex": _ask_codex}[accounts.kind(acct)](acct)
    except subprocess.TimeoutExpired:
        return None  # no network, most likely: the last numbers stay
    except (OSError, ValueError):
        report()
        return None
    if got:
        plan_limits.write(file_for(ident), got)
    return got or None


def refresh(idents, then, force=False):
    """Ask about these accounts, each on its own thread; then(ident, limits) as each one answers.
    One asked within the last minute is left alone."""
    for ident in idents:
        with _lock:
            if not force and time.monotonic() - _asked.get(ident, -FRESH) < FRESH:
                continue
            _asked[ident] = time.monotonic()

        def work(ident=ident):
            got = ask(ident)
            if got:
                then(ident, got)

        threading.Thread(target=work, daemon=True).start()


def telling():
    """The ids of the signed-in accounts whose tool says how much is used."""
    return [a["id"] for a in accounts.ready() if accounts.kind(a) in KINDS]
