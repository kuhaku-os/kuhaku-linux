"""Tsukuru's parallel work, with real git: sessions on their own worktree and branch, Land, the queue,
and Claude's helpers read from its stream and its transcripts."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tests  # noqa: F401  (a throwaway HOME)
import tsukuru_chat as chat
import tsukuru_lanes as lanes


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class Repo(unittest.TestCase):
    def setUp(self):
        # Run from a git hook (the pre-commit check), git's own variables point every git call at the
        # project's repository; these tests make repositories of their own.
        for k in [k for k in os.environ if k.startswith("GIT_") and k not in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL")]:
            self.addCleanup(os.environ.__setitem__, k, os.environ.pop(k))
        for k, v in (("NAME", "Test"), ("EMAIL", "test@example.invalid")):
            os.environ[f"GIT_AUTHOR_{k}"] = os.environ[f"GIT_COMMITTER_{k}"] = v
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.remote = base / "remote.git"
        git(base, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.root = base / "project"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        (self.root / "a.txt").write_text("one\n")
        (self.root / ".gitignore").write_text("node_modules/\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "start")
        git(self.root, "remote", "add", "origin", str(self.remote))
        git(self.root, "push", "-q", "-u", "origin", "main")
        self.trees = base / "trees"

    def tearDown(self):
        self.tmp.cleanup()

    def new(self, title="Fix the first line"):
        return lanes.create(self.root, "sid-1", title, trees=self.trees)

    @staticmethod
    def push(root):
        return lanes.run(["git", "push", "-q"], cwd=root)

    def test_a_session_gets_its_own_worktree_and_branch(self):
        rec = self.new()
        self.assertEqual(rec["branch"], "tsukuru/fix-the-first-line")
        self.assertEqual(rec["onto"], "main")
        self.assertTrue((Path(rec["path"]) / "a.txt").is_file())
        self.assertEqual(git(rec["path"], "branch", "--show-current"), "tsukuru/fix-the-first-line")
        # A second one with the same words gets a branch of its own.
        other = lanes.create(self.root, "sid-2", "Fix the first line", trees=self.trees)
        self.assertEqual(other["branch"], "tsukuru/fix-the-first-line-2")

    def test_not_every_folder_can_have_one(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("not a git repository", lanes.ready(d))
            git(d, "init", "-q")
            self.assertIn("no commits", lanes.ready(d))
            with self.assertRaises(lanes.LaneError):
                lanes.create(d, "x", "anything", trees=self.trees)

    def test_ignored_packages_are_shared_and_never_committed(self):
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules" / "lib.js").write_text("x")
        rec = self.new()
        link = Path(rec["path"]) / "node_modules"
        self.assertTrue(link.is_symlink())
        # A link to a folder does not match "node_modules/": the exclude line keeps it out of commits.
        self.assertEqual(git(rec["path"], "status", "--porcelain"), "")

    def test_land_brings_the_branch_home_and_pushes(self):
        rec = self.new()
        (Path(rec["path"]) / "a.txt").write_text("two\n")
        st = lanes.status(rec)
        self.assertEqual((st["ahead"], st["dirty"]), (0, 1))
        # Meanwhile the project's own folder moved on, elsewhere in the tree.
        (self.root / "b.txt").write_text("b\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "b")
        steps = []
        res = lanes.land(rec, lambda p: {"ok": True}, lambda p: "Second line", self.push, steps.append)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["pushed"])
        self.assertEqual((self.root / "a.txt").read_text(), "two\n")
        self.assertEqual(
            git(self.remote, "log", "-1", "--format=%s", "main"), "Merge branch 'main' into tsukuru/fix-the-first-line"
        )
        self.assertFalse(Path(rec["path"]).exists())
        self.assertEqual(git(self.root, "branch", "--list", "tsukuru/*"), "")
        self.assertTrue(rec.get("landed"))
        self.assertIn("checks", steps)
        # Asked again later, the session gets its worktree back at the same place.
        lanes.ensure(rec)
        self.assertTrue((Path(rec["path"]) / ".git").exists())
        self.assertFalse(rec.get("landed"))

    def test_a_conflict_stops_landing_and_leaves_everything_as_it_was(self):
        rec = self.new()
        (Path(rec["path"]) / "a.txt").write_text("branch\n")
        lanes.commit_all(rec["path"], "on the branch")
        (self.root / "a.txt").write_text("main\n")
        git(self.root, "commit", "-q", "-am", "on main")
        res = lanes.land(rec, lambda p: {"ok": True}, lambda p: "x", self.push)
        self.assertFalse(res["ok"])
        self.assertEqual(res["step"], "merge")
        self.assertEqual(res["files"], ["a.txt"])
        self.assertEqual(git(rec["path"], "status", "--porcelain"), "")
        self.assertEqual((self.root / "a.txt").read_text(), "main\n")
        self.assertTrue(Path(rec["path"]).exists())

    def test_failed_checks_keep_the_branch_out(self):
        rec = self.new()
        (Path(rec["path"]) / "a.txt").write_text("two\n")
        res = lanes.land(rec, lambda p: {"ok": False, "out": "1 failed"}, lambda p: "x", self.push)
        self.assertEqual((res["ok"], res["step"], res["out"]), (False, "checks", "1 failed"))
        self.assertEqual((self.root / "a.txt").read_text(), "one\n")
        self.assertEqual(lanes.status(rec)["ahead"], 1)

    def test_a_branch_that_adds_nothing_just_goes(self):
        rec = self.new()
        res = lanes.land(rec, lambda p: {"ok": False}, lambda p: "x", self.push)
        self.assertTrue(res["ok"])
        self.assertIn("Nothing to land", res["said"])
        self.assertFalse(Path(rec["path"]).exists())

    def test_drop_throws_the_work_away(self):
        rec = self.new()
        (Path(rec["path"]) / "a.txt").write_text("two\n")
        lanes.commit_all(rec["path"], "unwanted")
        lanes.remove(rec, force=True)
        self.assertFalse(Path(rec["path"]).exists())
        self.assertEqual(git(self.root, "branch", "--list", "tsukuru/*"), "")
        self.assertEqual((self.root / "a.txt").read_text(), "one\n")


class Queue(unittest.TestCase):
    def test_order_and_moves(self):
        q = [lanes.task("/p", t) for t in ("one", "two", "three")]
        ids = [x["id"] for x in q]
        lanes.move(q, ids[2], "up")
        self.assertEqual([x["text"] for x in q], ["one", "three", "two"])
        lanes.move(q, ids[0], "later")
        self.assertEqual([x["text"] for x in q], ["three", "two", "one"])
        lanes.move(q, ids[2], "hold")
        self.assertEqual([x["text"] for x in lanes.next_tasks(q, 5, set())], ["two", "one"])
        self.assertEqual(lanes.next_tasks(q, 1, set())[0]["text"], "two")
        self.assertEqual(lanes.next_tasks(q, 5, set(), paused=True), [])
        lanes.move(q, ids[1], "drop")
        self.assertEqual([x["text"] for x in q], ["three", "one"])

    def test_a_task_given_to_a_session_waits_for_it(self):
        q = [lanes.task("/p", "more on the login page")]
        q[0]["give"] = "s1"
        self.assertEqual(lanes.next_tasks(q, 3, {"s1"}), [])
        self.assertEqual(len(lanes.next_tasks(q, 3, set())), 1)

    def test_alike_tasks_are_noticed(self):
        working = {"s1": "Fix the login page layout on mobile", "s2": "Write the release notes"}
        self.assertEqual(lanes.like("fix the login page on mobile, the layout breaks", working), "s1")
        self.assertIsNone(lanes.like("Add dark mode to settings", working))

    def test_kept_in_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "lanes.json"
            data = lanes.load(f)
            self.assertEqual((data["trees"], data["queue"], data["paused"]), ({}, [], False))
            data["queue"].append(lanes.task("/p", "x"))
            lanes.save(data, f)
            self.assertEqual(lanes.load(f)["queue"][0]["text"], "x")


# Claude Code's stream when Claude starts two helpers at once (trimmed from a real run).
STREAM = [
    {"type": "system", "subtype": "init", "model": "claude-opus-5-5"},
    {
        "type": "assistant",
        "message": {
            "id": "m1",
            "content": [
                {
                    "type": "tool_use",
                    "id": "t1",
                    "name": "Agent",
                    "input": {"description": "Prices in France", "model": "haiku"},
                }
            ],
        },
    },
    {"type": "system", "subtype": "task_started", "tool_use_id": "t1"},
    {
        "type": "assistant",
        "message": {
            "id": "m1",
            "content": [{"type": "tool_use", "id": "t2", "name": "Agent", "input": {"description": "Prices in Spain"}}],
        },
    },
    {"type": "user", "parent_tool_use_id": "t2", "message": {"content": [{"type": "text", "text": "brief"}]}},
    {
        "type": "system",
        "subtype": "task_notification",
        "tool_use_id": "t2",
        "status": "completed",
        "usage": {"total_tokens": 900, "tool_uses": 3, "duration_ms": 4000},
    },
    {
        "type": "user",
        "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": "ok"}]},
        "tool_use_result": {"status": "completed", "resolvedModel": "claude-sonnet-5-5", "totalDurationMs": 4000},
    },
    {
        "type": "user",
        "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "no", "is_error": True}]},
        "tool_use_result": {"status": "failed", "resolvedModel": "claude-haiku-5-5"},
    },
    {"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": "Both done."}]}},
    {"type": "result", "subtype": "success"},
]


class Helpers(unittest.TestCase):
    def run_stream(self, events):
        """Run the Runner over a recorded stream, as if Claude Code had printed it."""
        out = []
        runner = chat.Runner(lambda kind, d: out.append((kind, json.loads(json.dumps(d)))))
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / "fake"
            data = Path(d) / "stream.jsonl"
            data.write_text("".join(json.dumps(e) + "\n" for e in events))
            script.write_text(f"#!/bin/sh\ncat {data}\n")
            script.chmod(0o755)
            runner._run("/p", "s", [str(script)], dict(os.environ), cwd=d)
        return out

    def test_helpers_from_the_stream(self):
        out = self.run_stream(STREAM)
        blocks = [d["block"] for k, d in out if k == "block" and d["block"]["k"] == "helpers"]
        self.assertEqual(len(blocks), 1, "helpers started together show together")
        last = [d["upd"] for k, d in out if k == "update" and d["upd"]["id"] == blocks[0]["id"]][-1]
        by = {x["job"]: x for x in last["items"]}
        self.assertEqual(by["Prices in France"]["state"], "failed")
        self.assertEqual(by["Prices in France"]["model"], "claude-haiku-5-5")
        spain = by["Prices in Spain"]
        self.assertEqual((spain["state"], spain["model"], spain["steps"]), ("done", "claude-sonnet-5-5", 3))
        self.assertAlmostEqual(spain["t1"] - spain["t0"], 4.0, places=1)
        busy = [d for k, d in out if k == "busy"]
        self.assertEqual(busy[0]["root"], "/p", "events name the project, wherever the session works")
        self.assertNotEqual(busy[0]["cwd"], "/p")

    def test_a_helper_that_never_reports_is_failed_when_the_turn_ends(self):
        out = self.run_stream(STREAM[:3] + [{"type": "result", "subtype": "success"}])
        last = [d["upd"] for k, d in out if k == "update"][-1]
        self.assertEqual(last["items"][0]["state"], "failed")

    def test_helpers_from_a_transcript(self):
        h = chat.Helpers()
        blk, new = h.start("m1", {"id": "t1", "input": {"description": "Gather", "model": "haiku"}}, at=100.0)
        self.assertTrue(new)
        h.finished("t1", {"content": "x"}, {"status": "completed", "totalDurationMs": 2500, "totalToolUseCount": 4})
        item = blk["items"][0]
        self.assertEqual((item["state"], item["t1"], item["steps"]), ("done", 102.5, 4))


class Splitting(unittest.TestCase):
    """Helpers: how many at once, the plan's parts in line, fork or fresh, and what a split saved."""

    def test_the_cap_follows_settings_room_and_plan(self):
        self.assertEqual(lanes.helper_cap(None, {"free": 9}), lanes.HELPERS_AT_ONCE)
        self.assertEqual(lanes.helper_cap(6, {"free": 2}), 3, "the home screen's free room, plus this session")
        self.assertEqual(lanes.helper_cap(6, {"free": 5, "why": "plan"}), 2, "near the plan's limit: two")
        self.assertEqual(lanes.helper_cap("x", {"free": 0}), 1)
        self.assertIn("never more than 3 in one reply", lanes.split_note(3))
        self.assertIn("'fork'", lanes.split_note(3))
        self.assertIn("run_in_background false", lanes.split_note(3), "LESSONS 12: background is the default")
        self.assertEqual(lanes.split_note(1), lanes.NO_ROOM_NOTE)

    def test_a_verdict_only_when_splits_keep_costing_more_than_they_save(self):
        good = {"saved": 300, "busy": 600, "tokens": 9000}
        poor = {"saved": 20, "busy": 300, "tokens": 90000}
        self.assertEqual(lanes.split_verdict([poor, poor]), "", "too few to say")
        self.assertEqual(lanes.split_verdict([good, poor, good, poor]), "")
        self.assertIn("3 of the last 4", lanes.split_verdict([dict(poor, at=i) for i in range(3)] + [good]))

    def test_parts_wait_in_line_and_batches_share_one_block(self):
        h = chat.Helpers("claude-opus-5-5")
        h.saw_text("Plan:\n1. France\n2. Spain\n3. Peru")
        blk, new = h.start("m1", {"id": "a", "input": {"description": "2. Spain", "subagent_type": "fork"}}, at=1.0)
        self.assertTrue(new)
        self.assertEqual([x["state"] for x in blk["items"]], ["queued", "waiting", "queued"])
        spain = blk["items"][1]
        self.assertEqual((spain["job"], spain["kind"], spain["model"]), ("Spain", "fork", "claude-opus-5-5"))
        blk2, new = h.start("m2", {"id": "b", "input": {"description": "1. France", "model": "haiku"}}, at=2.0)
        self.assertIs(blk2, blk, "a later batch of the same turn joins its block")
        self.assertFalse(new)
        self.assertEqual((blk["items"][0]["kind"], blk["items"][0]["model"]), ("fresh", "haiku"))
        h.end()
        self.assertEqual(blk["items"][2]["state"], "skipped", "a part never started")
        h.new_turn()
        _, new = h.start("m3", {"id": "c", "input": {"description": "Again"}})
        self.assertTrue(new, "a new turn, a new block")

    def test_a_helper_in_the_background_ends_by_its_notification(self):
        """LESSONS 12: a background helper ends with a <task-notification> message, not a tool result."""
        note = (
            "<task-notification>\n<task-id>a1</task-id>\n<tool-use-id>t1</tool-use-id>\n<status>completed</status>\n"
            "<result>Lima</result>\n<usage><subagent_tokens>17243</subagent_tokens><tool_uses>2</tool_uses>"
            "<duration_ms>4165</duration_ms></usage>\n</task-notification>"
        )
        lines = [
            {"type": "user", "timestamp": "2026-12-16T10:00:00Z", "message": {"content": "Capitals"}},
            {
                "type": "assistant",
                "timestamp": "2026-12-16T10:00:01Z",
                "message": {"id": "m", "content": [{"type": "tool_use", "id": "t1", "name": "Agent", "input": {}}]},
            },
            {
                "type": "user",
                "timestamp": "2026-12-16T10:00:01Z",
                "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "launched"}]},
                "toolUseResult": {"status": "async_launched", "agentId": "a1"},
            },
            {"type": "user", "timestamp": "2026-12-16T10:00:05Z", "message": {"content": note}},
        ]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(e) + "\n" for e in lines))
            with mock.patch.object(chat, "session_file", return_value=(f, None)), mock.patch.object(chat, "split_sums"):
                blocks = chat.history(d, "s")
        self.assertEqual([b["k"] for b in blocks], ["user", "helpers"], "the notification is not the person's words")
        item = blocks[1]["items"][0]
        self.assertEqual((item["state"], item["steps"], item["tokens"]), ("done", 2, 17243))
        self.assertAlmostEqual(item["t1"] - item["t0"], 4.165, places=2)

    def test_what_a_split_saved_from_the_transcripts(self):
        import tsukuru_cost as cost

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            subs = Path(d) / "s" / "subagents"
            subs.mkdir(parents=True)

            def line(**e):
                return json.dumps(e) + "\n"

            def use(i, kind):
                return {"type": "tool_use", "id": i, "name": "Agent", "input": {"subagent_type": kind}}

            def result(i, agent, ts):
                return line(
                    type="user",
                    timestamp=ts,
                    message={"content": [{"type": "tool_result", "tool_use_id": i}]},
                    toolUseResult={"status": "completed", "agentId": agent},
                )

            f.write_text(
                line(type="user", timestamp="2026-12-16T10:00:00Z", message={"content": "Gather prices"})
                + line(
                    type="assistant",
                    timestamp="2026-12-16T10:00:01Z",
                    message={"id": "m", "content": [use("t1", "fork"), use("t2", "general-purpose")]},
                )
                + result("t1", "x1", "2026-12-16T10:03:01Z")
                + result("t2", "x2", "2026-12-16T10:05:01Z")
            )
            for agent, end in (("x1", "10:03:01"), ("x2", "10:05:01")):
                u = {"input_tokens": 10, "output_tokens": 990, "cache_read_input_tokens": 50000}
                (subs / f"agent-{agent}.jsonl").write_text(
                    line(type="user", timestamp="2026-12-16T10:00:01Z", message={"content": "brief"})
                    + line(
                        type="assistant",
                        timestamp=f"2026-12-16T{end}Z",
                        message={"id": agent, "model": "claude-haiku-5-5", "usage": u},
                    )
                )
            (got,) = cost.splits(f)
            self.assertEqual((got["n"], got["fork"], got["fresh"]), (2, 1, 1))
            self.assertEqual((got["wall"], got["busy"], got["saved"]), (300.0, 480.0, 180.0))
            self.assertEqual(got["tokens"], 2000, "counted as History counts: no cache reads")
            blk = {"k": "helpers", "items": [{"id": "t1", "state": "done"}, {"id": "t2", "state": "done"}]}
            with mock.patch.object(cost, "CACHE", Path(d) / "cache.json"):
                found = {str(f): cost.digest(f)}
            with mock.patch.object(chat.subprocess, "run") as run:
                run.return_value = mock.Mock(stdout=json.dumps(found))
                chat.split_sums(f, [blk])
            self.assertEqual(blk["sum"], {"saved": 180.0, "wall": 300.0, "busy": 480.0, "tokens": 2000})


class Share(unittest.TestCase):
    def test_parallel_work_is_counted_from_the_transcripts(self):
        import tsukuru_cost as cost

        with tempfile.TemporaryDirectory() as d:
            projects = Path(d)

            def reply(f, mid, ts, model="claude-sonnet-5-5"):
                f.parent.mkdir(parents=True, exist_ok=True)
                with open(f, "a") as fh:
                    u = {"input_tokens": 0, "output_tokens": 100000}
                    fh.write(
                        json.dumps(
                            {"type": "assistant", "timestamp": ts, "message": {"id": mid, "model": model, "usage": u}}
                        )
                        + "\n"
                    )

            now, old = "2026-12-16T20:00:00Z", "2026-12-16T10:00:00Z"
            reply(projects / "main-folder" / "a.jsonl", "1", now)
            reply(projects / "main-folder" / "a.jsonl", "2", old)  # before the window: not counted
            reply(projects / "main-folder" / "a" / "subagents" / "agent-x.jsonl", "3", now)
            reply(projects / "a-tree" / "b.jsonl", "4", now)
            reply(projects / "elsewhere" / "c.jsonl", "5", now)
            since = cost._when("2026-12-16T15:00:00Z")
            got = cost.share(since, projects, {"a-tree"}, {"main-folder"})
            self.assertEqual(got, {"all": 4.0, "trees": 1.0, "helpers": 1.0})


class SideBySide(unittest.TestCase):
    """LESSONS 9: what runs side by side is counted and kept by session."""

    def test_room_counts_sessions_still_starting(self):
        try:
            import tsukuru
        except (ImportError, ValueError) as e:  # no GTK, WebKit or VTE here
            self.skipTest(str(e))
        t = tsukuru.Tsukuru.__new__(tsukuru.Tsukuru)
        t.runner = chat.Runner(lambda *a: None)
        t.starting = set()
        free = t.room()["free"]
        t.starting = {"a", "b"}
        r = t.room()
        self.assertEqual(r["running"], 2)
        self.assertLessEqual(r["free"], free)

    def test_the_page_keeps_checks_and_audits_by_session(self):
        page = (Path(__file__).resolve().parent.parent / "ide" / "tsukuru.html").read_text()
        for name in ("checks", "audit"):
            self.assertNotIn(f"S.{name}[S.root]", page)
            self.assertNotIn(f"S.{name}[d.root] =", page)


if __name__ == "__main__":
    unittest.main()
