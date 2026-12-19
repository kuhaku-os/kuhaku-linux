"""What needs you, the backup of your files, and Fix on trouble notices."""

import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import kuhaku_needs

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Needs(unittest.TestCase):
    def backup_with(self, status):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "backup.json"
            if status is not None:
                p.write_text(json.dumps(status))
            with mock.patch.object(kuhaku_needs, "BACKUP", p):
                return kuhaku_needs.backup()

    def test_backup_states(self):
        self.assertIsNone(self.backup_with(None))  # not set up is a choice, not a need
        self.assertIsNone(self.backup_with({"last": time.time() - 3600}))
        self.assertEqual(self.backup_with({"last": time.time() - 5 * 86400})["word"], "Backup old")
        failed = {"last": time.time() - 86400, "error": "disk gone", "failed": time.time()}
        self.assertEqual(self.backup_with(failed)["word"], "Backup failed")

    def test_no_faults_is_no_need(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "health.txt"
            p.write_text("Kūhaku's health: ...\n\nNothing keeps coming back.\n")
            with mock.patch.object(kuhaku_needs, "HEALTH", p):
                self.assertIsNone(kuhaku_needs.faults())
            p.write_text("Kūhaku's health: ...\n\nbrowser (on 4 days): WARNING x\n")
            with mock.patch.object(kuhaku_needs, "HEALTH", p):
                self.assertEqual(kuhaku_needs.faults()["word"], "Faults")

    def test_a_sync_failing_for_a_day_is_said(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cloud.json"
            with mock.patch.object(kuhaku_needs, "CLOUD", p):
                p.write_text(
                    json.dumps({"dropbox": {"state": "error", "error": "too many deletes", "last": time.time() - 3600}})
                )
                self.assertIsNone(kuhaku_needs.sync())  # a short outage first mends itself
                p.write_text(
                    json.dumps(
                        {"dropbox": {"state": "error", "error": "too many deletes", "last": time.time() - 9 * 86400}}
                    )
                )
                self.assertEqual(kuhaku_needs.sync()["word"], "Dropbox not syncing")
                p.write_text(json.dumps({"dropbox": {"state": "ok", "last": time.time() - 9 * 86400}}))
                self.assertIsNone(kuhaku_needs.sync())

    def test_needs_never_raise(self):
        self.assertIsInstance(kuhaku_needs.needs(), list)


class Backup(unittest.TestCase):
    def test_keeps_two_weeks_and_monthly(self):
        b = load("kuhaku-backup-files.py")
        names = [f"2026-{m:02d}-{d:02d}" for m in range(1, 13) for d in (1, 15)]
        names += [f"2026-12-{d:02d}" for d in range(2, 20)]
        kept = b.keep(names, "2026-12-19")
        self.assertIn("2026-12-19", kept)
        self.assertIn("2026-12-06", kept)
        self.assertNotIn("2026-12-02", kept)
        self.assertIn("2026-03-01", kept)
        self.assertNotIn("2026-03-15", kept)

    def test_sign_ins_are_left_out(self):
        b = load("kuhaku-backup-files.py")
        for e in (".cache/", ".local/share/keyrings/", ".config/gh/hosts.yml", ".local/share/kuhaku/"):
            self.assertIn(e, b.EXCLUDE)


class FixOnNotices(unittest.TestCase):
    def test_only_trouble_from_the_computer(self):
        n = load("kuhaku-notify.py")
        self.assertTrue(n.offers_fix("Backup", "Backup failed", "could not copy", [], False))
        self.assertTrue(n.offers_fix("Power", "Sleep failed", "", [("default", "")], True))
        self.assertFalse(n.offers_fix("Slack", "Error in prod", "the build failed", [], False))
        self.assertFalse(n.offers_fix("Kūhaku", "Kūhaku's health", "faults failed", [("fix", "Fix")], False))
        self.assertFalse(n.offers_fix("Power", "Battery at 20%", "", [], False))


if __name__ == "__main__":
    unittest.main()
