"""kuhaku-health.py: a fault seen on three days of the week is told; one bad day is not."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.util import load_file

health = load_file("kuhaku-health.py")


class Recurring(unittest.TestCase):
    def test_counts_days_not_lines(self):
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d)
            day = lambda n: time.strftime("%Y-%m-%d", time.localtime(time.time() - n * 86400))
            (logs / "kuhaku.log").write_text(
                "".join(f"{day(n)} 10:00:00 WARNING a.py:1 f: OSError: gone\n" for n in (0, 1, 2))
                + "".join(f"{day(0)} 11:00:0{i} WARNING b.py:2 g: KeyError: x\n" for i in range(9))
                + f"{day(20)} 10:00:00 WARNING c.py:3 h: ValueError: old\n" * 5
            )
            with mock.patch.object(health, "LOGS", logs), mock.patch.object(health, "service_faults", return_value={}):
                found = health.recurring(time.time() - health.WEEK)
        self.assertEqual([(p, n) for p, n, _ in found], [("kuhaku", 3)])
        self.assertIn("a.py:1", found[0][2])


class Telling(unittest.TestCase):
    def test_a_fault_is_told_once_then_after_two_weeks(self):
        row = ("kuhaku", 3, "WARNING a.py:1 f: OSError: gone (details)")
        now = time.time()
        self.assertEqual(health.to_tell([row], {}, now), [row])
        told = {health.key(row): now}
        self.assertEqual(health.to_tell([row], told, now + 86400), [])
        self.assertEqual(health.to_tell([row], told, now + 15 * 86400), [row])

    def test_a_fault_fixed_days_ago_is_not_news(self):
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d)
            day = lambda n: time.strftime("%Y-%m-%d", time.localtime(time.time() - n * 86400))
            (logs / "kuhaku.log").write_text(
                "".join(f"{day(n)} 10:00:00 WARNING a.py:1 f: OSError: gone\n" for n in (6, 5, 4))
            )
            with mock.patch.object(health, "LOGS", logs), mock.patch.object(health, "service_faults", return_value={}):
                self.assertEqual(health.recurring(time.time() - health.WEEK), [])


if __name__ == "__main__":
    unittest.main()
