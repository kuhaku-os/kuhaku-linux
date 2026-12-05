"""Heavy work slows itself, never the computer.

Each Claude job (the home screen's tabs, Tsukuru, Tegami) runs in its own systemd user scope,
and so does everything it starts: a video render, a build. The scope's MemoryHigh is a soft
cap: below it nothing changes; above it the kernel moves that job's own pages to swap and
makes it wait, so the job slows down while the screen, the mouse and the other apps stay
quick. kuhaku-tasks.py guard is the second line behind it.

systemd-run --scope registers the scope and then becomes the command (the same process, so
signals and process groups behave as before). Where it cannot (no user manager, no memory
controller), the command runs as it is."""

import shutil
import subprocess

from kuhaku_log import report

JOB_MEMORY = "6G"  # one job's share of a 16 GB computer before it is slowed
_works: bool | None = None


def _scope(high):
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", "-p", f"MemoryHigh={high}"]


def available():
    """Whether this user's systemd can make capped scopes (asked once)."""
    global _works
    if _works is None:
        _works = False
        if shutil.which("systemd-run"):
            try:
                _works = subprocess.run([*_scope(JOB_MEMORY), "true"], capture_output=True, timeout=5).returncode == 0
            except Exception:
                report()
    return _works


def capped(argv, high=JOB_MEMORY):
    """argv, run in a scope whose memory is held near `high`."""
    return [*_scope(high), *argv] if available() else list(argv)
