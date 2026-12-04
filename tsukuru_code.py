"""Tsukuru's editor help, without a language server: problems in a file from the project's own
checkers, where a name is defined, and a review of what the AI changed, place by place.

problems(root, path)     [{line, col, endLine, endCol, sev: 'error'|'warning', msg, src}] (0-based)
definitions(root, name)  [{path, line, text}]: the lines that define `name`, best first
Review                   the project as it was when the AI began; hunks(path) are its changes since,
                         each to keep or undo.
"""

import difflib
import json
import re
import shutil
import subprocess
from pathlib import Path

from kuhaku_log import report  # faults go to the log instead of vanishing

HOME = Path.home()
VENV = HOME / ".local" / "share" / "kuhaku" / "venv" / "bin"


def tool(name, root=None):
    """A checker from the project (node_modules, .venv), PATH, or Kūhaku's own venv."""
    if root:
        for p in (Path(root) / "node_modules" / ".bin" / name, Path(root) / ".venv" / "bin" / name):
            if p.exists():
                return str(p)
    return shutil.which(name) or (str(VENV / name) if (VENV / name).exists() else None)


def run(argv, cwd, timeout=20, stdin=None):
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, input=stdin)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired):
        report()
        return -1, "", ""


def _python(root, path):
    ruff = tool("ruff", root)
    if ruff:
        _, out, _ = run([ruff, "check", "--output-format", "json", "--no-cache", "--exit-zero", path], root)
        try:
            items = json.loads(out or "[]")
        except ValueError:
            items = []
        res = []
        for i in items:
            a, b = i.get("location") or {}, i.get("end_location") or {}
            code = i.get("code") or ""
            res.append(
                {
                    "line": a.get("row", 1) - 1,
                    "col": a.get("column", 1) - 1,
                    "endLine": b.get("row", a.get("row", 1)) - 1,
                    "endCol": b.get("column", a.get("column", 1)) - 1,
                    # Syntax errors and names that do not exist break the program; the rest is advice.
                    "sev": "error" if (not code or code.startswith(("E9", "F82", "F63", "F7"))) else "warning",
                    "msg": i.get("message", ""),
                    "src": f"ruff {code}".strip(),
                }
            )
        return res
    try:  # no ruff: at least the syntax
        compile(Path(path).read_text("utf-8", "replace"), path, "exec")
    except SyntaxError as e:
        n = (e.lineno or 1) - 1
        return [
            {
                "line": n,
                "col": max(0, (e.offset or 1) - 1),
                "endLine": n,
                "endCol": 999,
                "sev": "error",
                "msg": e.msg,
                "src": "python",
            }
        ]
    return []


def _shell(root, path):
    sc = tool("shellcheck")
    if not sc:
        return []
    _, out, _ = run([sc, "-f", "json", path], root)
    try:
        items = json.loads(out or "[]")
    except ValueError:
        return []
    return [
        {
            "line": i["line"] - 1,
            "col": i["column"] - 1,
            "endLine": i.get("endLine", i["line"]) - 1,
            "endCol": i.get("endColumn", i["column"]) - 1,
            "sev": "error" if i.get("level") == "error" else "warning",
            "msg": i.get("message", ""),
            "src": f"shellcheck SC{i.get('code')}",
        }
        for i in items
    ]


def _script(root, path):
    eslint = tool("eslint", root) if (Path(root) / "node_modules" / ".bin" / "eslint").exists() else None
    if eslint:
        _, out, _ = run([eslint, "-f", "json", path], root, timeout=40)
        try:
            files = json.loads(out or "[]")
        except ValueError:
            files = []
        res = []
        for f in files:
            for m in f.get("messages") or []:
                ln = m.get("line", 1) - 1
                res.append(
                    {
                        "line": ln,
                        "col": m.get("column", 1) - 1,
                        "endLine": m.get("endLine", ln + 1) - 1,
                        "endCol": m.get("endColumn", m.get("column", 1)) - 1,
                        "sev": "error" if m.get("severity") == 2 else "warning",
                        "msg": m.get("message", ""),
                        "src": f"eslint {m.get('ruleId') or ''}".strip(),
                    }
                )
        return res
    node = shutil.which("node")
    if not node or not path.endswith((".js", ".mjs", ".cjs")):
        return []
    code, _, err = run([node, "--check", path], root)
    if code == 0:
        return []
    m = re.search(r":(\d+)\n", err)
    msg = next((x for x in err.splitlines() if "Error" in x), "Syntax error")
    n = int(m.group(1)) - 1 if m else 0
    return [{"line": n, "col": 0, "endLine": n, "endCol": 999, "sev": "error", "msg": msg, "src": "node"}]


def _json(_root, path):
    try:
        json.loads(Path(path).read_text("utf-8"))
    except ValueError as e:
        n = getattr(e, "lineno", 1) - 1
        return [
            {
                "line": n,
                "col": getattr(e, "colno", 1) - 1,
                "endLine": n,
                "endCol": 999,
                "sev": "error",
                "msg": str(e).split(":")[0],
                "src": "json",
            }
        ]
    except OSError:
        return []
    return []


CHECKERS = {
    ".py": _python,
    ".sh": _shell,
    ".bash": _shell,
    ".js": _script,
    ".mjs": _script,
    ".cjs": _script,
    ".jsx": _script,
    ".ts": _script,
    ".tsx": _script,
    ".json": _json,
}


def problems(root, path):
    """What the project's own checkers say about one file. Empty when there is nothing to check it with."""
    p = Path(path)
    fn = CHECKERS.get(p.suffix.lower())
    if not fn and p.suffix == "" and p.is_file():
        try:
            if (
                p.read_text("utf-8", "replace").startswith("#!")
                and "sh" in p.read_text("utf-8", "replace").split("\n")[0]
            ):
                fn = _shell
        except OSError:
            return []
    if not fn:
        return []
    try:
        return fn(str(root), str(p))[:400]
    except Exception:
        report()
        return []


# --- where a name is defined ------------------------------------------------------------------------
def def_pattern(name):
    n = re.escape(name)
    return (
        rf"(\b(def|class|function|func|fn|struct|enum|trait|interface|type|module|macro|impl)\s+\*?{n}\b)"
        rf"|(\b(const|let|var|static)\s+{n}\s*[=:])"
        rf"|(^\s*(export\s+)?(async\s+)?{n}\s*[:=]\s*(async\s+)?(function|\(|\w+\s*=>))"
        rf"|(^{n}\s*=)"
        rf"|(^\s*(async\s+|static\s+|get\s+|set\s+)*{n}\s*\([^)]*\)\s*\{{)"
        rf"|(<[a-z]+[^>]*\bid=[\"']{n}[\"'])"
    )


def definitions(root, name, here=None, limit=30):
    """The lines that define a name in the project: the current file first, then nearest folders."""
    if not re.fullmatch(r"[A-Za-z_$][\w$]*", name or ""):
        return []
    pat = def_pattern(name)
    rg = shutil.which("rg")
    if rg:
        argv = [rg, "-n", "--no-heading", "-e", pat, "--max-columns", "300", "--max-count", "20", "."]
    else:
        argv = ["git", "grep", "-n", "-E", "-I", pat.replace(r"\b", r"\b")]
    _, out, _ = run(argv, root, timeout=15)
    hits = []
    for line in out.splitlines():
        m = re.match(r"^(?:\./)?(.+?):(\d+):(.*)$", line)
        if not m:
            continue
        p = str(Path(root) / m.group(1))
        hits.append({"path": p, "line": int(m.group(2)) - 1, "text": m.group(3).strip()[:200]})
    here_dir = str(Path(here).parent) if here else ""

    def rank(h):
        same = h["path"] == here
        near = here_dir and h["path"].startswith(here_dir + "/")
        vendor = any(x in h["path"] for x in ("/node_modules/", "/vendor/", "/dist/", "/build/", ".min."))
        return (not same, vendor, not near, h["path"].count("/"), h["path"], h["line"])

    return sorted(hits, key=rank)[:limit]


# --- what the AI changed, to keep or undo ---------------------------------------------------------
def git(root, *args, stdin=None):
    return run(["git", *args], str(root), timeout=30, stdin=stdin)


class Review:
    """The project as it was when the AI began a turn, per project. Each file's 'before' can move on:
    Keep moves it to the current text, so that change is no longer shown."""

    def __init__(self):
        self.base = {}  # root -> commit-ish (a stash-like snapshot of the working tree)
        self.before = {}  # (root, rel) -> text the file is compared with, once kept or loaded

    def begin(self, root):
        """At the start of a turn: remember the project as it is, unless an earlier review is still open."""
        root = str(root)
        if root in self.base and self.files(root):
            return
        if git(root, "rev-parse", "--git-dir")[0] != 0:
            return
        code, snap, _ = git(root, "stash", "create")
        if code != 0 or not snap.strip():
            code, snap, _ = git(root, "rev-parse", "HEAD")
            if code != 0:
                return
        # Untracked files are not in a stash; remember them as they were, so only the AI's new ones show.
        _, untracked, _ = git(root, "ls-files", "--others", "--exclude-standard", "-z")
        self.base[root] = snap.strip()
        for k in [k for k in self.before if k[0] == root]:
            del self.before[k]
        for rel in filter(None, untracked.split("\0")):
            try:
                self.before[(root, rel)] = (Path(root) / rel).read_text("utf-8")
            except (OSError, UnicodeDecodeError):
                continue

    def was(self, root, rel):
        """The file's text before the AI's turn ('' if it did not exist), or None outside a review."""
        root = str(root)
        if (root, rel) in self.before:
            return self.before[(root, rel)]
        base = self.base.get(root)
        if not base:
            return None
        code, text, _ = git(root, "show", f"{base}:{rel}")
        text = text if code == 0 else ""
        self.before[(root, rel)] = text
        return text

    def files(self, root):
        """Files with changes not yet kept or undone."""
        root = str(root)
        base = self.base.get(root)
        if not base:
            return []
        _, changed, _ = git(root, "diff", "--name-only", "-z", base)
        _, untracked, _ = git(root, "ls-files", "--others", "--exclude-standard", "-z")
        out = []
        for rel in dict.fromkeys(filter(None, changed.split("\0") + untracked.split("\0"))):
            try:
                now = (Path(root) / rel).read_text("utf-8")
            except FileNotFoundError:
                now = ""
            except (OSError, UnicodeDecodeError):
                continue
            if self.was(root, rel) != now:
                out.append(rel)
        return out[:200]

    def hunks(self, root, rel, now):
        """The changed places in a file: old lines, and where the new ones are in the current text."""
        old = self.was(root, rel)
        if old is None or old == now:
            return []
        a, b = old.split("\n"), now.split("\n")
        res = []
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if tag != "equal":
                res.append({"oldStart": i1, "old": a[i1:i2], "newStart": j1, "newCount": j2 - j1})
        return res[:300]

    def keep(self, root, rel, hunk=None, now=None):
        """Keep one change (or every change in the file): it becomes part of the 'before'."""
        root = str(root)
        old = self.was(root, rel)
        if old is None:
            return
        if hunk is None or now is None:
            self.before[(root, rel)] = now if now is not None else (Path(root) / rel).read_text("utf-8", "replace")
            return
        a, b = old.split("\n"), now.split("\n")
        s, n = hunk["oldStart"], len(hunk["old"])
        if a[s : s + n] != hunk["old"]:
            return
        a[s : s + n] = b[hunk["newStart"] : hunk["newStart"] + hunk["newCount"]]
        self.before[(root, rel)] = "\n".join(a)

    def saved_by_you(self, root, rel, text, before_save):
        """You saved a file yourself: your edit is not the AI's, so it is kept at once."""
        root = str(root)
        if root not in self.base:
            return
        old = self.was(root, rel)
        if old is None:
            return
        if old == before_save:
            self.before[(root, rel)] = text
