"""Tsukuru's ties to the world outside the editor: git, the GitHub, GitLab and Railway sign-ins,
the notes Claude reads about them, and what Tsukuru remembers between runs.

Plain functions with no window code."""

import json
import re
import shutil
import subprocess
from pathlib import Path

from kuhaku_log import report  # faults go to the log instead of vanishing

HOME = Path.home()
STATE = HOME / ".local/state/kuhaku/tsukuru.json"
CLAUDE_NOTES = HOME / ".claude" / "CLAUDE.md"

NOTE_START, NOTE_END = "<!-- kuhaku:connections -->", "<!-- /kuhaku:connections -->"


def run(argv, cwd=None, timeout=20, strip=True):
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip() if strip else r.stdout.rstrip("\n"), r.stderr.strip()
    except Exception as e:
        report()
        return 1, "", str(e)


RAILWAY = shutil.which("railway") or str(HOME / ".local/bin/railway")


def install_railway():
    """Railway's CLI, straight from its GitHub releases, into ~/.local/bin (no root needed)."""
    import tarfile
    import tempfile
    import urllib.request

    rel = json.loads(
        urllib.request.urlopen("https://api.github.com/repos/railwayapp/cli/releases/latest", timeout=20).read()
    )
    url = next(
        a["browser_download_url"] for a in rel["assets"] if a["name"].endswith("x86_64-unknown-linux-musl.tar.gz")
    )
    with tempfile.TemporaryDirectory() as d:
        tgz = Path(d) / "railway.tgz"
        urllib.request.urlretrieve(url, tgz)
        with tarfile.open(tgz) as t:
            t.extract("railway", d)
        dest = HOME / ".local/bin/railway"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(Path(d) / "railway", dest)
        dest.chmod(0o755)
    return str(dest)


GLAB = shutil.which("glab") or str(HOME / ".local/bin/glab")


def install_glab():
    """GitLab's CLI, straight from its releases, into ~/.local/bin (no root needed)."""
    import tarfile
    import tempfile
    import urllib.request

    req = urllib.request.Request("https://gitlab.com/gitlab-org/cli/-/releases/permalink/latest", method="HEAD")
    tag = urllib.request.urlopen(req, timeout=20).url.rstrip("/").split("/")[-1]
    v = tag.lstrip("v")
    url = f"https://gitlab.com/gitlab-org/cli/-/releases/{tag}/downloads/glab_{v}_linux_amd64.tar.gz"
    with tempfile.TemporaryDirectory() as d:
        tgz = Path(d) / "glab.tgz"
        urllib.request.urlretrieve(url, tgz)
        with tarfile.open(tgz) as t:
            member = next(m for m in t.getmembers() if m.name.endswith("bin/glab"))
            member.name = "glab"
            t.extract(member, d)
        dest = HOME / ".local/bin/glab"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(Path(d) / "glab", dest)
        dest.chmod(0o755)
    return str(dest)


def gitlab_hosts():
    """GitLab servers glab knows: gitlab.com and any company GitLab the user signed in to."""
    try:
        text = (HOME / ".config/glab-cli/config.yml").read_text()
    except OSError:
        return ["gitlab.com"]
    hosts = re.findall(r"^ {4}([^\s#:][^:\s]*):\s*$", text.split("\nhosts:", 1)[-1], re.M)
    return hosts or ["gitlab.com"]


def git_ready():
    """Make commits and pushes work on a fresh Kūhaku: a name to commit under, and HTTPS when there is no SSH.

    Without ssh, an SSH remote (git@gitlab.com:...) cannot be pushed at all, while gh and glab already
    give git HTTPS sign-ins; so SSH addresses of GitHub and GitLab are read as HTTPS ones.
    """
    if not shutil.which("ssh"):
        for host in ("github.com", "gitlab.com"):
            key = f"url.https://{host}/.insteadOf"
            have = run(["git", "config", "--global", "--get-all", key])[1].splitlines()
            for old in (f"git@{host}:", f"ssh://git@{host}/"):
                if old not in have:
                    run(["git", "config", "--global", "--add", key, old])
    if run(["git", "config", "--global", "user.email"])[1]:
        return
    name = email = ""
    code, out, _ = run(["gh", "api", "user", "--jq", "[.id, .login, .name // \"\"] | @tsv"], timeout=15)
    if code == 0 and out:
        uid, login, full = (out.split("\t") + ["", ""])[:3]
        name, email = full or login, f"{uid}+{login}@users.noreply.github.com"
    else:
        code, out, _ = run([GLAB, "api", "user"], timeout=15)
        try:
            me = json.loads(out) if code == 0 else {}
        except ValueError:
            me = {}
        name, email = me.get("name") or me.get("username") or "", me.get("commit_email") or me.get("email") or ""
    if name and email:
        run(["git", "config", "--global", "user.name", name])
        run(["git", "config", "--global", "user.email", email])


def push(root, info):
    """Push; if a remote has newer commits, put ours on top of them (rebase) and push once more."""
    branch = info.get("branch", "HEAD")
    argv = ["git", "push"] if info.get("upstream") else ["git", "push", "-u", "origin", branch]
    code, out, err = run(argv, cwd=root, timeout=120)
    if code == 0 or not re.search(r"fetch first|non-fast-forward|rejected", err + out):
        return code, out, err
    run(["git", "fetch", "--all", "--quiet"], cwd=root, timeout=120)
    _, refs, _ = run(["git", "for-each-ref", "--format=%(refname:short)", f"refs/remotes/*/{branch}"], cwd=root)
    for ref in refs.split():
        if run(["git", "merge-base", "--is-ancestor", ref, "HEAD"], cwd=root)[0] == 0:
            continue
        # Commits not yet on any remote can be moved on top (rebase); once some are published
        # (one of several push addresses took them), only a merge keeps every remote fast-forward.
        ours = run(["git", "rev-list", "--count", f"{ref}..HEAD"], cwd=root)[1]
        unpublished = run(["git", "rev-list", "--count", "HEAD", "--not", "--remotes"], cwd=root)[1]
        if ours == unpublished:
            c, _, _ = run(["git", "rebase", "--autostash", ref], cwd=root, timeout=120)
            undo = ["git", "rebase", "--abort"]
        else:
            c, _, _ = run(["git", "merge", "--no-edit", ref], cwd=root, timeout=120)
            undo = ["git", "merge", "--abort"]
        if c != 0:
            run(undo, cwd=root)
            return 1, "", f"{ref} has changes that clash with yours; pull and settle them first"
    return run(argv, cwd=root, timeout=120)


def connections():
    """Who is signed in to GitHub (gh), GitLab (glab) and Railway (railway)."""
    out: dict = {}
    code, raw, _ = run([RAILWAY, "whoami", "--json"], timeout=15) if Path(RAILWAY).exists() else (1, "", "")
    try:
        me = json.loads(raw) if code == 0 else {}
        out["railway"] = me.get("email") or me.get("name") or None
    except Exception:
        out["railway"] = None
    code, user, _ = run(["gh", "api", "user", "--jq", ".login"], timeout=15)
    out["github"] = user if code == 0 and user else None
    out["gitlab"], out["gitlab_hosts"] = None, []
    for host in gitlab_hosts() if Path(GLAB).exists() else []:
        code, raw, _ = run([GLAB, "api", "user", "--hostname", host], timeout=15)
        try:
            if code == 0:
                out["gitlab"] = out["gitlab"] or json.loads(raw).get("username")
                out["gitlab_hosts"].append(host)
        except Exception:
            report()
    out["ai"] = ai_accounts()
    return out


# Why an AI that is signed in still cannot work in a project, where we know.
AI_NOTES = {
    "gemini": "Works in projects through Google's Antigravity CLI, on your Google plan.",
    "grok": "Can answer questions; cannot work in a project yet.",
    "copilot": "Can answer questions; cannot work in a project yet.",
}


_agy: dict = {"at": 0.0, "ok": False}


def agy_ready():
    """Is Antigravity (Gemini) installed and signed in? Asked at most every ten minutes."""
    import time

    if time.time() - _agy["at"] > 600:
        exe = shutil.which("agy") or str(Path.home() / ".local/bin/agy")
        code, out, _ = run([exe, "usage"], timeout=30) if Path(exe).exists() else (1, "", "")
        _agy.update(at=time.time(), ok=code == 0 and "Remaining" in out)
    return _agy["ok"]


def ai_accounts():
    """The AI accounts of this computer (Kūhaku's Settings › AI): which can work in a project, which are signed in."""
    import claude_accounts as accounts

    out = []
    try:
        for a in accounts.listing():
            if a["kind"] == "local":
                continue
            out.append(
                {
                    "id": a["id"],
                    "kind": a["kind"],
                    "label": a["label"],
                    "works": a["kind"] in ("claude", "codex") or (a["kind"] == "gemini" and agy_ready()),
                    "signedIn": a["signedIn"] or (a["kind"] == "gemini" and agy_ready()),
                    "note": AI_NOTES.get(a["kind"], ""),
                }
            )
    except Exception:
        report()
    return out


def write_claude_notes(conn):
    """Tell Claude Code what is connected, in its own memory file."""
    lines = [NOTE_START, "## Connected services (kept up to date by Kūhaku's Tsukuru)", ""]
    if conn.get("github"):
        lines.append(
            f"- GitHub: signed in as `{conn['github']}` with the `gh` CLI. Use `gh` for repositories, "
            "issues, pull requests, Actions and releases (for example `gh pr create`, `gh issue list`)."
        )
    else:
        lines.append("- GitHub: not connected. The user can connect it in Tsukuru's Connections (Cmd+Shift+K).")
    if conn.get("gitlab"):
        lines.append(
            f"- GitLab: signed in as `{conn['gitlab']}` with the `glab` CLI. Use `glab` for projects, "
            "issues, merge requests and pipelines (for example `glab mr create`, `glab ci status`)."
        )
    else:
        lines.append("- GitLab: not connected. The user can connect it in Tsukuru's Connections (Cmd+Shift+K).")
    if conn.get("railway"):
        lines.append(
            f"- Railway: signed in as `{conn['railway']}` with the `railway` CLI (~/.local/bin/railway). Use it to "
            "deploy and run things on Railway (for example `railway link`, `railway up --detach`, `railway logs`, "
            "`railway variables`, `railway domain`, `railway status`)."
        )
    else:
        lines.append("- Railway: not connected. The user can connect it in Tsukuru's Connections (Cmd+Shift+K).")
    lines += ["- Projects are usually cloned into ~/Projects.", NOTE_END]
    block = "\n".join(lines)
    try:
        old = CLAUDE_NOTES.read_text() if CLAUDE_NOTES.exists() else ""
    except OSError:
        old = ""
    if NOTE_START in old and NOTE_END in old:
        new = re.sub(re.escape(NOTE_START) + r".*?" + re.escape(NOTE_END), lambda m: block, old, flags=re.S)
    else:
        new = (old.rstrip() + "\n\n" if old.strip() else "") + block + "\n"
    if new != old:
        CLAUDE_NOTES.parent.mkdir(parents=True, exist_ok=True)
        CLAUDE_NOTES.write_text(new)


def git_info(root):
    if not root or run(["git", "rev-parse", "--is-inside-work-tree"], cwd=root)[0] != 0:
        return {"repo": False, "root": str(root or ""), "changes": []}
    _, branch, _ = run(["git", "branch", "--show-current"], cwd=root)
    _, remote, _ = run(["git", "remote", "get-url", "origin"], cwd=root)
    host = "github" if "github.com" in remote else "gitlab" if "gitlab" in remote else ("other" if remote else "")
    _, status, _ = run(["git", "status", "--porcelain=v1", "-uall"], cwd=root, strip=False)
    has_head = run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=root)[0] == 0
    _, numstat, _ = run(["git", "diff", "HEAD" if has_head else "--cached", "--numstat", "-M"], cwd=root)
    counts = {}
    for line in numstat.splitlines():
        a, d, path = (line.split("\t", 2) + ["", ""])[:3]
        path = re.sub(r"\{[^{}]* => ([^{}]*)\}", r"\1", path).split(" => ")[-1].replace("//", "/")
        counts[path] = (int(a) if a.isdigit() else 0, int(d) if d.isdigit() else 0)
    changes = []
    for line in status.splitlines()[:300]:
        code, path = line[:2], line[3:]
        kind = (
            "new"
            if code == "??" or "A" in code
            else "deleted"
            if "D" in code
            else "renamed"
            if "R" in code
            else "changed"
        )
        path = path.split(" -> ")[-1].strip('"')
        add, dele = counts.get(path, (0, 0))
        if code == "??":
            try:
                f = Path(root) / path
                add = f.read_bytes().count(b"\n") if f.stat().st_size < 2_000_000 else 0
            except OSError:
                pass
        changes.append(
            {"path": path, "kind": kind, "mark": {"new": "A", "deleted": "D"}.get(kind, "M"), "add": add, "del": dele}
        )
    ahead = behind = 0
    code, ab, _ = run(["git", "rev-list", "--left-right", "--count", "@{upstream}...HEAD"], cwd=root)
    if code == 0 and ab:
        behind, ahead = (int(x) for x in ab.split()[:2])
    _, last, _ = run(["git", "log", "-1", "--format=%s · %cr"], cwd=root)
    return {
        "repo": True,
        "root": str(root),
        "branch": branch or "(detached)",
        "remote": remote,
        "host": host,
        "changes": changes,
        "ahead": ahead,
        "behind": behind,
        "upstream": code == 0,
        "last": last,
    }


def load_state():
    try:
        return json.loads(STATE.read_text())
    except FileNotFoundError:
        return {"recent": []}  # first run
    except Exception:
        report()
        return {"recent": []}


def save_state(st):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st))
