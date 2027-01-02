"""AI accounts in sets: Personal, Work, any more. Each set can have a Claude, an OpenAI and a
Gemini account. One Claude account is active for the home screen; mail (Tegami) and dev
tools (Tsukuru) can each use any signed-in account.

Each account keeps its own sign-in, history and settings in its own folder (Claude
Code's CLAUDE_CONFIG_DIR, Codex's CODEX_HOME, Gemini CLI's GEMINI_CLI_HOME). The first
account is Claude's usual ~/.claude, so nothing changes until a second one is added.
Switching is instant; no signing out.
"""

import base64
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from kuhaku_log import report  # faults go to the log instead of vanishing

HOME = Path.home()
FILE = HOME / ".config" / "kuhaku" / "claude-accounts.json"
ROOT = HOME / ".claude-accounts"

# The kinds of account: their command and the variable that gives each account its own folder.
KINDS = {
    "claude": {"label": "Claude", "bin": "claude", "var": "CLAUDE_CONFIG_DIR"},
    "codex": {"label": "OpenAI", "bin": "codex", "var": "CODEX_HOME"},
    "gemini": {"label": "Gemini", "bin": "gemini", "var": "GEMINI_CLI_HOME"},
    "grok": {"label": "Grok", "bin": "grok", "var": "GROK_HOME"},
    "copilot": {"label": "Copilot", "bin": "copilot", "var": "COPILOT_HOME"},
    # A model on this computer (Ollama), driven by Codex in its open-source mode. Not part of the
    # sets: there is one per computer, "signed in" whenever Ollama runs with a model.
    "local": {"label": "Local", "bin": "codex", "var": "CODEX_HOME"},
}
CLOUD = ("claude", "codex", "gemini", "grok", "copilot")
LOCAL_ID = "local"
OLLAMA = (os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
if "://" not in OLLAMA:
    OLLAMA = "http://" + OLLAMA


def kind(acct):
    return acct.get("kind") or "claude"


def exe(k):
    import shutil

    b = KINDS[k]["bin"]
    return shutil.which(b) or str(HOME / ".local/bin" / b)


SETS = ["Personal", "Work"]

# The marks a set can wear, drawn in home/tabs.js (MARKS). The first two are the first two sets'.
MARKS = ("home", "work", "case", "door", "code", "pen", "book", "flag", "cup", "steps")


def load():
    data = None
    try:
        data = json.loads(FILE.read_text())
    except FileNotFoundError:
        pass  # first run: the default below
    except Exception:
        report()
    if not data or not data.get("accounts"):
        data = {"accounts": [{"id": "private", "name": "Private", "dir": None}], "active": "private"}
    # Every account belongs to a set; one account per kind in a set (older files had neither rule).
    data.setdefault("sets", list(SETS))
    if not any(kind(a) == "local" for a in data["accounts"]):
        data["accounts"].append(
            {"id": LOCAL_ID, "name": "Local", "set": "", "kind": "local", "dir": str(ROOT / LOCAL_ID)}
        )
    seen: set = set()
    keep = []
    for i, a in enumerate(data["accounts"]):
        if kind(a) == "local":
            if "local" not in seen:
                seen.add("local")
                keep.append(a)
            continue
        if not a.get("set"):
            a["set"] = "Personal" if i == 0 or kind(a) != "claude" else a["name"]
        if (a["set"], kind(a)) in seen:
            continue
        seen.add((a["set"], kind(a)))
        keep.append(a)
        if a["set"] not in data["sets"]:
            data["sets"].append(a["set"])
    data["accounts"] = keep
    return data


def save(data):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(data, indent=2))


def active():
    """The Claude account the home screen uses."""
    data = load()
    return next(
        (a for a in data["accounts"] if a["id"] == data.get("active") and kind(a) == "claude"), data["accounts"][0]
    )


def config_dir(acct=None):
    acct = acct or active()
    return Path(acct["dir"]) if acct.get("dir") else HOME / ".claude"


# What can have its own account: mail (Tegami) and dev tools (Tsukuru). Unset follows home.
# home: the home screen, when not the active Claude; notes: Kami; film: Eiga.
PURPOSES = ("home", "mail", "dev", "notes", "film")


def pick(ident=None, purpose=None):
    """The account to use: the one named, else the one chosen for this purpose, else the active one.
    An account that is not signed in is never picked for a purpose."""
    data = load()
    by_id = {a["id"]: a for a in data["accounts"]}
    if ident and ident in by_id:
        return by_id[ident]
    chosen = by_id.get((data.get("for") or {}).get(purpose)) if purpose else None
    if chosen and signed_in(chosen):
        return chosen
    if purpose and purpose != "home":
        return pick(purpose="home")  # "Same as home"
    return active()


def env(base=None, ident=None, purpose=None):
    """The environment to start Claude in, for the active account (or the one named, or chosen for a purpose)."""
    e = dict(os.environ if base is None else base)
    for k in KINDS.values():
        e.pop(k["var"], None)
    a = pick(ident, purpose)
    if a.get("dir"):
        Path(a["dir"]).mkdir(parents=True, exist_ok=True)  # Codex refuses a CODEX_HOME that is not there
        e[KINDS[kind(a)]["var"]] = a["dir"]
    e["PATH"] = f"{HOME}/.local/bin:" + e.get("PATH", "/usr/bin:/bin")
    return e


def shell_prefix(purpose=None):
    """For commands run through a shell (terminals): 'CLAUDE_CONFIG_DIR=... ' or ''."""
    a = pick(purpose=purpose)
    return f"{KINDS[kind(a)]['var']}={shlex.quote(a['dir'])} " if a.get("dir") else ""


def command(purpose=None):
    """The command line tool of the account used for a purpose: claude, codex, gemini, grok or copilot."""
    return exe(kind(pick(purpose=purpose)))


_ollama: dict = {"at": 0.0, "models": None}


def ollama_models():
    """The models Ollama has on this computer, or None when Ollama is not running. Asked at most every 10 s."""
    if time.time() - _ollama["at"] > 10:
        import urllib.request

        try:
            with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=0.5) as r:
                _ollama["models"] = sorted(m["name"] for m in json.load(r).get("models", []))
        except Exception:
            _ollama["models"] = None
        _ollama["at"] = time.time()
    return _ollama["models"]


def local_model():
    """The local model chosen in Settings, else the first Ollama has."""
    models = ollama_models() or []
    chosen = load().get("local_model")
    return chosen if chosen in models else (models[0] if models else chosen or "")


def set_local_model(name):
    data = load()
    data["local_model"] = str(name or "")
    save(data)


def local_status():
    """For Settings: is Ollama here, running, and with which models."""
    import shutil

    models = ollama_models()
    return {
        "installed": bool(shutil.which("ollama")) or models is not None,
        "running": models is not None,
        "models": models or [],
        "model": local_model(),
    }


def flags(purpose=None, acct=None):
    """Extra command line words for the tool: the local model needs Codex told where to look."""
    a = acct or pick(purpose=purpose)
    if kind(a) != "local":
        return ""
    return " --oss --local-provider ollama" + (f" -m {shlex.quote(local_model())}" if local_model() else "")


def signed_in(acct):
    if kind(acct) == "local":
        return bool(ollama_models())
    d = config_dir(acct)
    if kind(acct) == "grok":
        d = Path(acct["dir"]) if acct.get("dir") else HOME / ".grok"
    if kind(acct) == "copilot":
        return copilot_signed_in(Path(acct["dir"]) if acct.get("dir") else HOME / ".copilot")
    if kind(acct) == "claude":
        ends = login_ends(acct)
        return (d / ".credentials.json").exists() and (ends is None or ends > time.time())
    return {
        "claude": d / ".credentials.json",
        "codex": d / "auth.json",
        "gemini": d / ".gemini" / "oauth_creds.json",
        "grok": d / "auth.json",
    }[kind(acct)].exists()


def login_ends(acct):
    """When a Claude sign-in ends for good (seconds since 1970), or None if it does not say.
    Claude Code renews its access by itself, but every sign-in has a last day; after it only a
    new sign-in helps (Claude Code then says "this login reached its time limit")."""
    if kind(acct) != "claude":
        return None
    try:
        o = json.loads((config_dir(acct) / ".credentials.json").read_text()).get("claudeAiOauth") or {}
    except (OSError, ValueError, AttributeError):
        return None
    if o.get("loginEnded"):
        return 0.0
    t = o.get("refreshTokenExpiresAt")
    return t / 1000 if isinstance(t, (int, float)) and t > 0 else None


def copilot_signed_in(home):
    """Copilot keeps its token in the system's keyring; config.json names who signed in."""
    try:
        text = (home / "config.json").read_text()
    except OSError:
        return False
    try:  # JSON with // comment lines
        c = json.loads("\n".join(x for x in text.splitlines() if not x.lstrip().startswith("//")))
    except ValueError:
        return False
    keys = ("last_logged_in_user", "lastLoggedInUser", "logged_in_users", "loggedInUsers", "copilot_tokens")
    return isinstance(c, dict) and any(c.get(k) for k in keys)


_who: dict = {}  # file -> ((time, size), name): these files are read again only when they change


def who(acct):
    """Who an account is signed in as (its email address, or GitHub name), read from what the tool
    itself keeps on this computer; '' when it does not say. Tokens are never passed on."""
    k = kind(acct)
    if k == "local" or not signed_in(acct):
        return ""
    d = Path(acct["dir"]) if acct.get("dir") else None
    f = {
        "claude": (d or HOME) / ".claude.json",  # the first account's is beside ~/.claude, not in it
        "codex": (d or HOME / ".codex") / "auth.json",
        "gemini": (d or HOME) / ".gemini" / "google_accounts.json",
        "grok": (d or HOME / ".grok") / "auth.json",
        "copilot": (d or HOME / ".copilot") / "config.json",
    }[k]
    try:
        st = f.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        if _who.get(f, (None,))[0] != stamp:
            _who[f] = (stamp, _read_who(k, f.read_text()))
        return _who[f][1]
    except FileNotFoundError:
        return ""
    except (OSError, ValueError, TypeError, AttributeError, IndexError):
        report()
        return ""


def _read_who(k, text):
    if k == "copilot":  # JSON with // comment lines
        text = "\n".join(x for x in text.splitlines() if not x.lstrip().startswith("//"))
    c = json.loads(text)
    if k == "claude":
        name = (c.get("oauthAccount") or {}).get("emailAddress")
    elif k == "codex":
        token = (c.get("tokens") or {}).get("id_token")
        name = _token_email(token) if token else ""
    elif k == "gemini":
        name = c.get("active")
    elif k == "copilot":
        u = c.get("last_logged_in_user") or c.get("lastLoggedInUser") or {}
        name = u.get("login") if isinstance(u, dict) else u
    else:  # Grok: the address is at the top or one level in
        name = next((x["email"] for x in [c, *c.values()] if isinstance(x, dict) and x.get("email")), "")
    return name if isinstance(name, str) else ""


def _token_email(token):
    """The address inside an OpenAI identity token (its middle part is plain JSON)."""
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("email")


def ready(k=None):
    """The accounts that can be used now: signed in (and of one kind, if named)."""
    return [a for a in load()["accounts"] if signed_in(a) and (k is None or kind(a) == k)]


def listing():
    data = load()
    return [
        {
            "id": a["id"],
            "name": a["name"],
            "set": a["set"],
            "kind": kind(a),
            "label": label(a),
            "active": a["id"] == data.get("active"),
            "signedIn": signed_in(a),
        }
        for a in data["accounts"]
    ]


def guard():
    """A new account gets Kūhaku's guard at once, not at the next login (kuhaku-guard.py)."""
    try:
        subprocess.run([sys.executable, str(Path(__file__).with_name("kuhaku-guard.py")), "install"], timeout=10)
    except (OSError, subprocess.SubprocessError):
        report()


def login_command(acct):
    """The shell line that signs an account in, in its own folder."""
    k = kind(acct)
    prefix = f"{KINDS[k]['var']}={shlex.quote(acct['dir'])} " if acct.get("dir") else ""
    if k == "local":
        return ""  # nothing to sign in to: Ollama runs on this computer
    if k == "gemini":
        # Gemini CLI signs in on its first question; choose Google sign-in so it does not ask how.
        settings = Path(acct["dir"]) / ".gemini" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        if not settings.exists():
            settings.write_text(json.dumps({"security": {"auth": {"selectedType": "oauth-personal"}}}, indent=2))
        guard()
        return f"{prefix}{shlex.quote(exe(k))} -p 'Reply only with: signed in'"
    return prefix + shlex.quote(exe(k)) + (" auth login" if k == "claude" else " login")  # grok login, codex login


def ask(prompt, system, purpose=None, cwd=None, timeout=300, schema=None):
    """One answer from an OpenAI, Gemini, Grok or Copilot account, read-only (no edits, no commands that change
    anything). With a schema the answer is parsed JSON. Claude callers keep their own richer call."""
    import tempfile

    a = pick(purpose=purpose)
    k = kind(a)
    text = system + "\n\n" + prompt
    if schema:
        text += "\n\nAnswer with only JSON matching this schema, nothing else:\n" + json.dumps(schema)
    with tempfile.TemporaryDirectory() as tmp:
        if k in ("codex", "local"):
            out = Path(tmp) / "answer.txt"
            argv = [
                exe(k),
                "exec",
                "--sandbox",
                "read-only",
                "--skip-git-repo-check",
                "--ephemeral",
                "-o",
                str(out),
                "-",
            ]
            if k == "local":
                Path(a["dir"]).mkdir(parents=True, exist_ok=True)
                argv[2:2] = ["--oss", "--local-provider", "ollama"] + (["-m", local_model()] if local_model() else [])
            if schema:
                (Path(tmp) / "schema.json").write_text(json.dumps(schema))
                argv[-1:-1] = ["--output-schema", str(Path(tmp) / "schema.json")]
            r = subprocess.run(
                argv,
                input=text,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=cwd or str(HOME),
                env=env(purpose=purpose),
            )
            answer = out.read_text().strip() if out.exists() else ""
        elif k == "gemini":
            r = subprocess.run(
                [exe(k), "--approval-mode", "plan", "-p", text],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=cwd or str(HOME),
                env=env(purpose=purpose),
                stdin=subprocess.DEVNULL,
            )
            answer = r.stdout.strip()
        elif k == "grok":
            r = subprocess.run(
                [
                    exe(k),
                    "-p",
                    text,
                    "--output-format",
                    "json",
                    "--tools",
                    "read_file,grep,list_dir",
                    "--no-auto-update",
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=cwd or str(HOME),
                env=env(purpose=purpose),
                stdin=subprocess.DEVNULL,
            )
            try:
                answer = (json.loads(r.stdout or "{}").get("text") or "").strip()
            except ValueError:
                answer = ""
        elif k == "copilot":
            r = subprocess.run(
                [
                    exe(k),
                    "-p",
                    text,
                    "-s",
                    "--no-auto-update",
                    "--no-ask-user",
                    "--deny-tool",
                    "shell",
                    "--deny-tool",
                    "write",
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=cwd or str(HOME),
                env=env(purpose=purpose),
                stdin=subprocess.DEVNULL,
            )
            answer = r.stdout.strip() if r.returncode == 0 else ""
        else:
            raise RuntimeError("ask() is for OpenAI, Gemini, Grok, Copilot and local accounts")
    if not answer:
        raise RuntimeError((r.stderr or "no answer").strip()[-200:])
    if schema:
        m = re.search(r"\{.*\}", answer, re.S)
        return json.loads(m.group(0) if m else answer)
    return answer


def uses():
    """Which account the home screen, mail and dev tools use ('' = the active Claude, or the same as home)."""
    f = load().get("for") or {}
    return {p: f.get(p) or "" for p in PURPOSES}


def set_for(purpose, ident):
    if purpose not in PURPOSES:
        return
    data = load()
    f = data.setdefault("for", {})
    if ident and any(a["id"] == ident for a in data["accounts"]):
        f[purpose] = ident
    else:
        f.pop(purpose, None)
    save(data)


def find(set_name, k):
    return next((a for a in load()["accounts"] if a["set"] == set_name and kind(a) == k), None)


def ensure(set_name, k):
    """The account of this kind in this set, made if there is none yet. Returns its id."""
    a = find(set_name, k)
    return a["id"] if a else add(set_name, k)


def add_set(name):
    name = re.sub(r"\s+", " ", name or "").strip()[:30]
    data = load()
    if name and name.lower() not in (x.lower() for x in data["sets"]):
        taken = {mark_of(x, data) for x in data["sets"]}
        data["sets"].append(name)
        # A mark of its own, so sets are told apart at a glance; it can be changed.
        free = next((m for m in MARKS if m not in taken), None)
        if free and mark_of(name, data) in taken:
            data.setdefault("marks", {})[name] = free
        save(data)


def mark_of(name, data=None):
    """The mark a set wears: the one chosen, else a desk for work and a house for the rest."""
    chosen = ((data or load()).get("marks") or {}).get(name)
    if chosen in MARKS:
        return chosen
    return "work" if re.search(r"work|team|company|office|job|org", name or "", re.I) else "home"


def set_mark(name, mark):
    data = load()
    if name in data["sets"] and mark in MARKS:
        data.setdefault("marks", {})[name] = mark
        save(data)


def rename_set(old, new):
    """Another name for a set. Its accounts keep their ids and folders, so nobody signs in again."""
    new = re.sub(r"\s+", " ", new or "").strip()[:30]
    data = load()
    if not new or old not in data["sets"] or new.lower() in (x.lower() for x in data["sets"] if x != old):
        return False
    mark = mark_of(old, data)  # a new name never changes the mark by itself
    data["sets"] = [new if x == old else x for x in data["sets"]]
    for a in data["accounts"]:
        if kind(a) != "local" and a["set"] == old:
            a["set"] = a["name"] = new
    marks = data.setdefault("marks", {})
    marks.pop(old, None)
    marks[new] = mark
    save(data)
    return True


def remove_set(name):
    """Forget a set and its accounts in Kūhaku (their folders stay, so nothing is lost)."""
    data = load()
    if name == data["accounts"][0]["set"]:
        return
    gone = {a["id"] for a in data["accounts"] if a["set"] == name}
    data["accounts"] = [a for a in data["accounts"] if a["id"] not in gone]
    data["sets"] = [x for x in data["sets"] if x != name]
    if data.get("active") in gone:
        data["active"] = data["accounts"][0]["id"]
    data["for"] = {p: v for p, v in (data.get("for") or {}).items() if v not in gone}
    (data.get("marks") or {}).pop(name, None)
    save(data)


def sets_listing():
    """For Settings: each set with its three accounts, and what home, mail and dev tools use."""
    data = load()
    out = []
    for name in data["sets"]:
        slots = {}
        for k in CLOUD:
            a = find(name, k)
            slots[k] = {"id": a["id"], "signedIn": signed_in(a), "who": who(a)} if a else None
        out.append(
            {
                "name": name,
                "mark": mark_of(name, data),
                "slots": slots,
                "removable": name != data["accounts"][0]["set"],
            }
        )
    return out


def label(acct):
    if kind(acct) == "local":
        return "Local · " + (local_model() or "Ollama")
    return f"{acct['set']} {KINDS[kind(acct)]['label']}"


def add(name, k="claude"):
    """A new account of one kind; name is the set it belongs to."""
    k = k if k in CLOUD else "claude"
    name = (name or "").strip()[:40] or "Work"
    known = find(name, k)
    if known:
        return known["id"]  # one account per kind in a set: the one already there
    data = load()
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "account"
    if k != "claude":
        base += "-" + k
    ident, n = base, 2
    while any(a["id"] == ident for a in data["accounts"]):
        ident, n = f"{base}-{n}", n + 1
    d = ROOT / ident
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    # The same notes about this computer follow into the new account.
    notes = HOME / ".claude" / "CLAUDE.md"
    target = {
        "claude": d / "CLAUDE.md",
        "codex": d / "AGENTS.md",
        "gemini": d / ".gemini" / "GEMINI.md",
        "grok": d / "rules" / "this-computer.md",  # every .md in $GROK_HOME/rules is a rule everywhere
        "copilot": d / "copilot-instructions.md",  # personal custom instructions
    }[k]
    if notes.exists() and not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(notes.read_text())
    data["accounts"].append({"id": ident, "name": name, "set": name, "kind": k, "dir": str(d), "added": time.time()})
    if name not in data["sets"]:
        data["sets"].append(name)
    save(data)
    guard()
    return ident


def use(ident):
    data = load()
    if any(a["id"] == ident and signed_in(a) and kind(a) == "claude" for a in data["accounts"]):
        data["active"] = ident
        save(data)
        return True
    return False


def cycle():
    """The next signed-in account (the home screen's quick switch)."""
    data = load()
    ids = [a["id"] for a in ready("claude")]
    if not ids:
        return active()
    i = ids.index(data.get("active")) if data.get("active") in ids else -1
    use(ids[(i + 1) % len(ids)])
    return active()


def remove(ident):
    """Forget an account in Kūhaku (its folder stays, so nothing is lost)."""
    data = load()
    if ident == data["accounts"][0]["id"]:
        return False
    data["accounts"] = [a for a in data["accounts"] if a["id"] != ident]
    if data.get("active") == ident:
        data["active"] = data["accounts"][0]["id"]
    for p in list(data.get("for") or {}):
        if data["for"][p] == ident:
            del data["for"][p]
    save(data)
    return True
