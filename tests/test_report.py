"""kuhaku-report.py: what a fault report is filled in with, and above all what it is not."""

import time
from unittest import mock
from urllib.parse import urlencode

from tests.util import ROOT, TempDirCase, load_file

report = load_file("kuhaku-report.py")
TODAY = time.strftime("%Y-%m-%d")


class Report(TempDirCase):
    def faults(self, text):
        (self.tmp / "kuhaku.log").write_text(text)
        with mock.patch.object(report, "LOGS", self.tmp):
            return report.faults()

    def test_the_place_and_the_kind_but_never_the_words(self):
        found = self.faults(
            f"{TODAY} 10:00:00 WARNING kuhaku.py:12 load: FileNotFoundError: [Errno 2] No such file: '/media/anna/Divorce.pdf'\n"
            f"{TODAY} 10:00:01 WARNING kuhaku.py:12 load: FileNotFoundError: [Errno 2] No such file: '/media/anna/b'\n"
            f"{TODAY} 10:00:02 WARNING tegami_sync.py:9 sync: anna@example.org: OSError: refused\n"
            '  File "/media/anna/.local/share/kuhaku/kuhaku.py", line 3, in secret\n'
            f"{TODAY} 10:00:03 WARNING kuhaku.py:20 odd: password hunter2 was wrong\n"
            f"{TODAY} 10:00:04 INFO opened anna's page\n"
        )
        self.assertEqual(
            found,
            [
                "kuhaku.py:12 load: FileNotFoundError, 2 times",
                "tegami_sync.py:9 sync: OSError, 1 time",
                "kuhaku.py:20 odd: a fault, 1 time",
            ],
        )

    def test_only_kuhakus_own_files_and_the_last_week(self):
        found = self.faults(
            f"{TODAY} 10:00:00 WARNING my-tax-script.py:1 f: KeyError: x\n"
            "2020-01-01 10:00:00 WARNING kuhaku.py:1 f: KeyError: x\n"
        )
        self.assertEqual(found, [])

    def test_the_form_has_these_fields_and_fits_an_address(self):
        form = (ROOT / ".github/ISSUE_TEMPLATE/bug.yml").read_text()
        with mock.patch.object(
            report,
            "faults",
            return_value=["kuhaku_system.py:1000 a_long_function_name: FileNotFoundError, 99 times"] * report.MOST,
        ):
            filled = report.filled()
        for field in set(filled) - {"template"}:
            self.assertIn(f"id: {field}\n", form)
        self.assertLess(len(urlencode(filled)), 7000)
