"""Going back to the version before (kuhaku-undo.py), and the session that does it by itself."""

import hashlib
import json
import os
import subprocess
from pathlib import Path

from tests.util import ROOT, TempDirCase, load_file

undo = load_file("kuhaku-undo.py")


def install(home, files):
    """What dev/install does: keep the installed version, write the new one and its list."""
    undo.keep(home)
    for f, text in files.items():
        (home / f).parent.mkdir(parents=True, exist_ok=True)
        (home / f).write_text(text)
    sums = {f: hashlib.sha256(t.encode()).hexdigest() for f, t in files.items()}
    (home / ".installed.json").write_text(json.dumps(sums))


class Undo(TempDirCase):
    def test_back_and_redo(self):
        install(self.tmp, {"a.py": "1", "sub/b.py": "1"})
        (self.tmp / "mine.txt").write_text("not Kūhaku's")
        install(self.tmp, {"a.py": "2", "sub/b.py": "1", "new.py": "2", undo.ME: "2"})
        self.assertTrue(undo.back(self.tmp))
        self.assertEqual((self.tmp / "a.py").read_text(), "1")
        self.assertFalse((self.tmp / "new.py").exists())
        self.assertTrue((self.tmp / undo.ME).exists(), "the way back itself stays")
        self.assertEqual((self.tmp / "mine.txt").read_text(), "not Kūhaku's")
        self.assertEqual(set(undo.manifest(self.tmp)), {"a.py", "sub/b.py"})
        self.assertIsNone(undo.back(self.tmp), "nothing older is kept")
        self.assertTrue(undo.redo(self.tmp))
        self.assertEqual((self.tmp / "a.py").read_text(), "2")
        self.assertTrue((self.tmp / "new.py").exists())

    def test_each_time_one_further_and_only_a_few_kept(self):
        for n in range(9):
            install(self.tmp, {"a.py": str(n)})
        self.assertEqual(len(undo.versions(self.tmp)), undo.KEEP)
        for n in (7, 6):
            undo.back(self.tmp)
            self.assertEqual((self.tmp / "a.py").read_text(), str(n))

    def test_a_half_kept_version_is_never_used(self):
        install(self.tmp, {"a.py": "1"})
        (self.tmp / ".versions/20260101-000000-000000000").mkdir(parents=True)
        self.assertIsNone(undo.back(self.tmp))
        self.assertEqual((self.tmp / "a.py").read_text(), "1")

    def test_install_keeps_the_version_it_replaces(self):
        text = (ROOT / "dev/install").read_text()
        self.assertLess(text.index("        keep_current()"), text.index("shutil.copy2(src, tmp)"))

    def session(self, ran_well=False):
        """Run kuhaku-session's own keep-alive loop on a throwaway Kūhaku whose newest version cannot start."""
        home = self.tmp / "k"
        home.mkdir()
        tool = (ROOT / "kuhaku-undo.py").read_text()
        good = f"open({str(self.tmp / 'started')!r}, 'w')"
        install(home, {"kuhaku.py": good, undo.ME: tool})
        install(home, {"kuhaku.py": "raise SystemExit(1)", undo.ME: tool})
        if ran_well:
            now = hashlib.sha256((home / ".installed.json").read_bytes()).hexdigest()
            (home / ".versions/ran-well").write_text(now + "\n")
        loop = (ROOT / "kuhaku-session").read_text().split("# Keep Kūhaku alive", 1)[1].split("\n", 1)[1]
        loop = loop.replace("  sleep 1\n", "").replace("sleep 60", "exit").replace("sleep 15", "exit")
        term = self.tmp / ".local/bin/kuhaku-terminal"
        term.parent.mkdir(parents=True)
        term.write_text(f"#!/bin/sh\ntouch '{self.tmp}/terminal'\n")
        term.chmod(0o755)
        env = {**os.environ, "HOME": str(self.tmp), "KUHAKU_HOME": str(home)}
        subprocess.run(["bash", "-c", f'DIR="{home}"\n{loop}'], env=env, capture_output=True, timeout=30)
        return Path(self.tmp / "started").exists(), Path(self.tmp / "terminal").exists()

    def test_a_version_that_cannot_start_gives_way_to_the_one_before(self):
        self.assertEqual(self.session(), (True, False))

    def test_a_version_that_ran_well_is_not_blamed(self):
        self.assertEqual(self.session(ran_well=True), (False, True))
