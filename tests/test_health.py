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
            with mock.patch.object(health, "LOGS", logs):
                found = health.recurring(time.time() - health.WEEK)
        self.assertEqual([(p, n) for p, n, _ in found], [("kuhaku", 3)])
        self.assertIn("a.py:1", found[0][2])


if __name__ == "__main__":
    unittest.main()
