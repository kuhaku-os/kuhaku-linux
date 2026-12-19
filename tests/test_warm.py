"""Claude kept ready (kuhaku_warm): only used for exactly its command, and given the question on stdin."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import kuhaku_warm

FAKE = """#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
assert args[:3] == ["-p", "--input-format", "stream-json"], args
msg = json.loads(sys.stdin.readline())
print(json.dumps({"type": "result", "result": "got " + msg["message"]["content"], "args": args}))
"""


class Shape(unittest.TestCase):
    def test_question_moves_to_stdin(self):
        argv = ["claude", "-p", "hello", "--model", "x"]
        self.assertEqual(
            kuhaku_warm.waiting_argv(argv), ["claude", "-p", "--input-format", "stream-json", "--model", "x"]
        )

    def test_key_ignores_only_the_question(self):
        a = kuhaku_warm.key(["c", "-p", "one", "--model", "x"], "work")
        self.assertEqual(a, kuhaku_warm.key(["c", "-p", "two", "--model", "x"], "work"))
        self.assertNotEqual(a, kuhaku_warm.key(["c", "-p", "two", "--model", "y"], "work"))
        self.assertNotEqual(a, kuhaku_warm.key(["c", "-p", "two", "--model", "x"], "personal"))

    def test_other_shapes_are_left_alone(self):
        self.assertIsNone(kuhaku_warm.question_at(["codex", "exec", "q"]))
        self.assertIsNone(kuhaku_warm.Spares().take(["codex", "exec", "q"], None))


class Spares(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.exe = self.tmp / "claude"
        self.exe.write_text(FAKE)
        self.exe.chmod(0o755)
        for name, value in (("LOG_FILE", self.tmp / "log"), ("HOME", self.tmp)):
            p = mock.patch.object(kuhaku_warm, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(kuhaku_warm.kuhaku_cap, "capped", lambda argv: list(argv))
        p.start()
        self.addCleanup(p.stop)
        self.spares = kuhaku_warm.Spares()
        self.addCleanup(self.spares.stop)

    def argv(self, q, model="m"):
        return [str(self.exe), "-p", q, "--model", model]

    def test_a_ready_copy_answers_the_question(self):
        self.spares.start(self.argv("ignored"), "a", dict(os.environ), 60)
        proc = self.spares.take(self.argv("what time is it"), "a")
        self.assertIsNotNone(proc)
        out = json.loads(proc.stdout.readline())
        self.assertEqual(out["result"], "got what time is it")
        proc.wait(timeout=5)
        self.assertIsNone(self.spares.take(self.argv("again"), "a"))  # used once

    def test_not_used_for_another_command_or_when_too_old(self):
        self.spares.start(self.argv("x"), "a", dict(os.environ), 60)
        self.assertIsNone(self.spares.take(self.argv("q", model="other"), "a"))
        self.spares.start(self.argv("x", model="old"), "a", dict(os.environ), 0.01)
        time.sleep(0.05)
        self.assertIsNone(self.spares.take(self.argv("q", model="old"), "a"))

    def test_at_most_two_wait(self):
        for m in ("a", "b", "c"):
            self.spares.start(self.argv("x", model=m), None, dict(os.environ), 60)
        self.assertEqual(len(self.spares.ready), kuhaku_warm.MOST)


if __name__ == "__main__":
    unittest.main()
