"""Claude kept ready: a question is answered in under a second instead of three and a half.

Starting Claude Code takes about three seconds before it can even send a question. So one copy is
started ahead of time and waits, asking nothing and costing nothing but memory (about 170 MB),
until a question comes: then it is written to it (stream-json on stdin) and the copy works and
ends exactly as a fresh `claude -p "question"` would. Two are kept at most: one for a new
conversation, and one for the next question in the conversation just answered. Each is only used
for exactly the command it was started for (same account, model, prompt, permissions, session);
anything else starts Claude as before. A copy waits a limited time, so the date it saw at its start
and its sign-in stay fresh.
"""

import json
import os
import signal
import subprocess
import threading
import time

import kuhaku_cap
from kuhaku_config import HOME, LOG_FILE
from kuhaku_log import report

NEW_TTL = 3 * 3600  # a copy for a new conversation
NEXT_TTL = 20 * 60  # a copy for the next question in the conversation just answered
MOST = 2


def question_at(argv):
    """Where the question is in a `claude -p QUESTION …` command, or None for any other shape."""
    if len(argv) > 2 and argv[1] == "-p":
        return 2
    return None


def waiting_argv(argv):
    """The same command, waiting for its question on stdin instead of taking it as an argument."""
    i = question_at(argv)
    return argv[:i] + ["--input-format", "stream-json"] + argv[i + 1 :]


def key(argv, acct):
    i = question_at(argv)
    return (acct or "", tuple(argv[:i] + argv[i + 1 :]))


class Spares:
    def __init__(self):
        self.lock = threading.Lock()
        self.ready = {}  # key -> (proc, born, ttl)

    def take(self, argv, acct):
        """A waiting copy started for exactly this command, now given the question; or None."""
        if question_at(argv) is None:
            return None
        with self.lock:
            got = self.ready.pop(key(argv, acct), None)
        if not got:
            return None
        proc, born, ttl = got
        if proc.poll() is not None or time.time() - born > ttl:
            self.end(proc)
            return None
        message = {"type": "user", "message": {"role": "user", "content": argv[question_at(argv)]}}
        try:
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.close()  # one question: the copy answers it and ends, like claude -p
        except (OSError, ValueError):
            self.end(proc)
            return None
        return proc

    def start(self, argv, acct, env, ttl):
        """Start a waiting copy for this command (the question in it is ignored), unless one waits."""
        if question_at(argv) is None:
            return
        k = key(argv, acct)
        with self.lock:
            old = self.ready.get(k)
            if old and old[0].poll() is None and time.time() - old[1] < old[2]:
                return
        try:
            with open(LOG_FILE, "a") as log:
                proc = subprocess.Popen(
                    kuhaku_cap.capped(waiting_argv(argv)),
                    cwd=HOME,
                    env=env,
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=log,
                    stdin=subprocess.PIPE,
                    start_new_session=True,
                )
        except OSError:
            report()
            return
        stale = []
        with self.lock:
            if k in self.ready:
                stale.append(self.ready.pop(k)[0])
            self.ready[k] = (proc, time.time(), ttl)
            while len(self.ready) > MOST:
                oldest = min(self.ready, key=lambda x: self.ready[x][1])
                stale.append(self.ready.pop(oldest)[0])
        for p in stale:
            self.end(p)

    def tidy(self):
        """Copies that waited too long, or ended, are let go (called every few minutes)."""
        now, stale = time.time(), []
        with self.lock:
            for k, (proc, born, ttl) in list(self.ready.items()):
                if proc.poll() is not None or now - born > ttl:
                    stale.append(self.ready.pop(k)[0])
        for p in stale:
            self.end(p)
        return True

    def stop(self):
        with self.lock:
            procs = [p for p, _b, _t in self.ready.values()]
            self.ready.clear()
        for p in procs:
            self.end(p)

    @staticmethod
    def end(proc):
        """Let a copy go without waiting for it (this may run on the home screen's main loop)."""
        try:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
            threading.Thread(target=proc.wait, daemon=True).start()  # reaped, never a zombie
        except ProcessLookupError:
            pass  # already gone
        except Exception:
            report()
