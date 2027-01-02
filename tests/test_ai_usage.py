"""ai_usage.py: what each AI's own tool says of its plan, read into one shape. No tool is started."""

import unittest
from datetime import UTC, datetime
from unittest import mock

import ai_usage
from tests.util import TempDirCase

CLAUDE = """You are currently using your subscription to power your Claude Code usage

Current session: 37% used · 4h 23m of 5h · resets Jan 2, 1:40am (Europe/Prague)
Current week (all models): 10% used · day 7 of 7 · resets Jan 2, 3pm (Europe/Prague)
Current week (Fable): 6% used · resets Jan 2, 3pm (Europe/Prague)

Last 24h · 212 requests
  76%  Start fresh when you switch tasks"""
NOW = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)


class Reading(unittest.TestCase):
    def test_claude(self):
        got = ai_usage.from_claude(CLAUDE, NOW)
        self.assertEqual(list(got), ["session", "week", "fable"])
        self.assertEqual(got["session"], {"percent": 37.0, "resets": "2027-01-02T00:40:00+00:00"})
        self.assertEqual(got["week"]["resets"], "2027-01-02T14:00:00+00:00")
        self.assertEqual(ai_usage.from_claude("You are using an API key", NOW), {})
        self.assertEqual(ai_usage.from_claude("Current session: 0% used"), {"session": {"percent": 0, "resets": None}})

    def test_a_time_without_a_day_is_the_next_one(self):
        self.assertEqual(ai_usage.reset_time("resets 7pm (UTC)", NOW), "2027-01-01T19:00:00+00:00")
        self.assertEqual(ai_usage.reset_time("resets 11:30pm (UTC)", NOW), "2026-12-31T23:30:00+00:00")
        self.assertIsNone(ai_usage.reset_time("resets Feb 31, 1am (UTC)", NOW))
        self.assertIsNone(ai_usage.reset_time("resets 1am (Nowhere/Land)", NOW))

    def test_codex(self):
        week = {"usedPercent": 16, "windowDurationMins": 10080, "resetsAt": 1799439365}
        five = {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": None}
        got = ai_usage.from_codex({"rateLimits": {"primary": five, "secondary": week}})
        self.assertEqual(got["session"], {"percent": 100.0, "resets": None})
        self.assertEqual(got["week"]["percent"], 16.0)
        # A plan with a weekly window alone gives it first: its length says what it is, not its place.
        self.assertEqual(list(ai_usage.from_codex({"rateLimits": {"primary": week, "secondary": None}})), ["week"])
        self.assertEqual(ai_usage.from_codex(None), {})

    def test_antigravity_says_what_is_left(self):
        got = ai_usage.from_agy("Gemini Models\tWeekly Limit Remaining\t98%\t2027-01-08T20:17:24Z\n")
        self.assertEqual(got, {"week": {"percent": 2.0, "resets": "2027-01-08T20:17:24Z"}})


class Asking(TempDirCase):
    def setUp(self):
        super().setUp()
        for what in (
            mock.patch.object(ai_usage, "SHARED", self.tmp / "plan-limits.json"),
            mock.patch.object(ai_usage.accounts, "pick", side_effect=lambda ident=None, **_: {"id": ident}),
            mock.patch.dict(ai_usage._asked, clear=True),
        ):
            what.start()
            self.addCleanup(what.stop)

    def test_kept_and_what_was_known_stays(self):
        heard = {"session": {"percent": 5.0, "resets": None}}
        with mock.patch.object(ai_usage, "_ask_claude", return_value=heard):
            self.assertEqual(ai_usage.ask("work"), heard)
        with mock.patch.object(ai_usage, "_ask_claude", return_value={}):
            self.assertIsNone(ai_usage.ask("work"))
        self.assertEqual(ai_usage.read("work"), heard)

    def test_asked_once_a_minute(self):
        with mock.patch.object(ai_usage.threading, "Thread") as thread:
            ai_usage.refresh(["a", "b"], print)
            ai_usage.refresh(["a", "b"], print)
            self.assertEqual(thread.call_count, 2)
            ai_usage.refresh(["a"], print, force=True)
            self.assertEqual(thread.call_count, 3)


if __name__ == "__main__":
    unittest.main()
