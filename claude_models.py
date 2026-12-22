"""Which models Claude Code offers right now, asked of Claude Code itself.

Claude Code answers an "initialize" request with its model list (alias -> the model it means
today) before any question is sent, so asking costs nothing on your plan. Kūhaku keeps the last
answer in a small file and asks again at start and after Claude Code updates itself, so menus
show what is really there (a new Opus appears the day Claude Code knows it).
"""

import json
import os
import subprocess
import tempfile
import threading

from kuhaku_config import HOME, STATE_DIR
from kuhaku_log import report

CACHE = STATE_DIR / "claude-models.json"
ASK = json.dumps({"type": "control_request", "request_id": "models", "request": {"subtype": "initialize"}})


def resolved():
    """{"default": "claude-opus-5-6", "opus": ..., "sonnet": ..., ...} from the last answer ({} if none)."""
    try:
        return json.loads(CACHE.read_text()).get("models") or {}
    except FileNotFoundError:
        return {}
    except Exception:
        report()
        return {}


def parse(lines):
    """The model list from Claude Code's stream-json lines, or None."""
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        r = (ev.get("response") or {}).get("response") or {}
        if ev.get("type") == "control_response" and isinstance(r.get("models"), list):
            out = {
                m["value"]: m["resolvedModel"]
                for m in r["models"]
                if not m.get("overflow") and m.get("value") and m.get("resolvedModel")
            }
            return {"version": r.get("claude_code_version"), "models": out}
    return None


def refresh(exe, env=None, timeout=30):
    """Ask Claude Code (blocks for a few seconds: call it on a thread). True when the list was kept."""
    try:
        p = subprocess.Popen(
            [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"],
            cwd=HOME,
            env=env or os.environ.copy(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            start_new_session=True,
        )
        assert p.stdin and p.stdout
        got = None
        guard = threading.Timer(timeout, p.kill)  # an answer that never comes cannot hold us
        guard.start()
        try:
            p.stdin.write(ASK + "\n")
            p.stdin.flush()
            lines = []
            for line in p.stdout:  # the answer comes first; then we let it go
                lines.append(line)
                got = parse([line])
                if got or len(lines) > 50:
                    break
        finally:
            guard.cancel()
            p.kill()
            p.wait(timeout=timeout)
        if not got or not got["models"]:
            return False
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=STATE_DIR, delete=False, suffix=".tmp") as f:
            json.dump(got, f)
        os.replace(f.name, CACHE)
        return True
    except Exception:
        report()
        return False
