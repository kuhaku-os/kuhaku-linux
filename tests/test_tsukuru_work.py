"""Tsukuru's watch over the work: which checks a project has, which Mado comments are its own."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tsukuru_work as work


class Checks(unittest.TestCase):
    def test_finds_the_projects_own_command(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(work.find_checks(root), "")
            (root / "package.json").write_text(
                json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}})
            )
            self.assertEqual(work.find_checks(root), "")
            (root / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run"}}))
            self.assertEqual(work.find_checks(root), "npm test --silent")
            (root / "dev").mkdir()
            (root / "dev" / "check").write_text("#!/bin/sh\nexit 0\n")
            os.chmod(root / "dev" / "check", 0o755)
            self.assertEqual(work.find_checks(root), "dev/check")

    def test_runs_and_keeps_the_end_of_the_output(self):
        with tempfile.TemporaryDirectory() as d:
            ok = work.run_checks(d, "echo fine")
            self.assertTrue(ok["ok"])
            bad = work.run_checks(d, "for i in $(seq 100); do echo line $i; done; exit 3")
            self.assertFalse(bad["ok"])
            self.assertTrue(bad["out"].endswith("line 100"))
            self.assertEqual(len(bad["out"].splitlines()), 60)


class Comments(unittest.TestCase):
    def test_only_open_comments_on_the_projects_pages(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.json"
            notes = [
                {"id": "a", "status": "open", "url": "file:///w/site/index.html", "text": "Bigger"},
                {"id": "b", "status": "done", "url": "file:///w/site/index.html", "text": "Old"},
                {"id": "c", "status": "open", "url": "file:///w/site-two/index.html", "text": "Not this one"},
                {"id": "d", "status": "open", "url": "http://localhost:5173/about", "text": "On the server"},
                {"id": "e", "status": "open", "url": "https://example.com/", "text": "Elsewhere"},
            ]
            f.write_text(json.dumps({"notes": notes}))
            got = [n["id"] for n in work.comments_for("/w/site", ["http://localhost:5173/"], path=f)]
            self.assertEqual(got, ["a", "d"])
            text = work.comments_prompt(work.comments_for("/w/site", [], path=f), path=f)
            self.assertIn("Bigger", text)
            self.assertIn("ids: a", text)


class Limits(unittest.TestCase):
    def test_keeps_what_claude_reports(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "l.json"
            out = work.note_limits(
                {"unifiedWindows": {"five_hour": {"utilization": 0.25, "resetsAt": 1800000000}}}, path=f
            )
            self.assertEqual(out["session"]["percent"], 25)
            self.assertEqual(work.limits(f)["session"]["percent"], 25)

    def test_each_account_keeps_its_own(self):
        with tempfile.TemporaryDirectory() as d:
            shared = Path(d) / "plan-limits.json"
            old = work.LIMITS
            work.LIMITS = shared
            try:
                work.note_limits({"unifiedWindows": {"five_hour": {"utilization": 0.9}}}, work.limits_file("work"))
                work.note_limits({"unifiedWindows": {"five_hour": {"utilization": 0.1}}}, shared)
                got = work.all_limits(["work", "personal", "other"], home="personal")
            finally:
                work.LIMITS = old
            self.assertEqual(got["work"]["session"]["percent"], 90)
            self.assertEqual(got["personal"]["session"]["percent"], 10)
            self.assertNotIn("other", got)

    def test_sessions_written_elsewhere_just_now(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "s1.jsonl").write_text("{}")
            (Path(d) / "s2.jsonl").write_text("{}")
            old = time.time() - 600
            os.utime(Path(d) / "s2.jsonl", (old, old))
            self.assertEqual(work.elsewhere({"/w": d}, ours=set()), {"s1": "/w"})
            self.assertEqual(work.elsewhere({"/w": d}, ours={"s1"}), {})


class Rules(unittest.TestCase):
    def test_rules_are_on_until_switched_off(self):
        on = work.rules_on({"rulesOff": ["plain"]})
        self.assertFalse(on["plain"])
        self.assertTrue(on["audit"])
        text = work.rules_text(on)
        self.assertNotIn("No praise", text)
        self.assertIn("ran it and saw it work", text)
        self.assertEqual(work.rules_text({}), "")

    def test_reads_the_auditors_verdict(self):
        self.assertEqual(work.verdict("Fine.\nVerdict: pass"), "pass")
        self.assertEqual(work.verdict("x\n**Verdict:** fail - misses the empty case"), "fail")
        self.assertIsNone(work.verdict("No verdict here"))


if __name__ == "__main__":
    unittest.main()
