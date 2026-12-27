"""A newer package reaches the copy of Kūhaku a person already has (kuhaku-update.py)."""

import hashlib
import json
import os
import shutil
import subprocess
import sys

from tests.util import ROOT, TempDirCase


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Update(TempDirCase):
    def setUp(self):
        super().setUp()
        self.share, self.home = self.tmp / "share", self.tmp / "home"
        self.copy = self.home / ".local/share/kuhaku"
        self.copy.mkdir(parents=True)
        self.env = {**os.environ, "HOME": str(self.home), "KUHAKU_SHARE": str(self.share)}
        self.env.pop("KUHAKU_HOME", None)
        self.env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/nonexistent"  # its notices are not for this screen

    def package(self, files, launchers=None, listed=True):
        shutil.rmtree(self.share, ignore_errors=True)
        app = self.share / "app"
        app.mkdir(parents=True)
        for f in ("kuhaku-update.py", "kuhaku-undo.py", ".gitignore"):
            files = {**files, f: (ROOT / f).read_text()}
        for f, text in files.items():
            (app / f).parent.mkdir(parents=True, exist_ok=True)
            (app / f).write_text(text)
        if listed:
            (app / ".installed.json").write_text(json.dumps({f: sha(t) for f, t in files.items()}))
        for f, text in (launchers or {}).items():
            (self.share / "home" / f).parent.mkdir(parents=True, exist_ok=True)
            (self.share / "home" / f).write_text(text)

    def login(self):
        script = self.share / "app/kuhaku-update.py"
        r = subprocess.run([sys.executable, str(script)], env=self.env, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def tool(self, *args):
        env = {**self.env, "KUHAKU_HOME": str(self.copy)}
        subprocess.run([sys.executable, str(self.copy / "kuhaku-undo.py"), *args], env=env, capture_output=True)

    def git(self, *args):
        who = ["-c", "user.name=t", "-c", "user.email=t@localhost"]
        return subprocess.run(
            ["git", "-C", str(self.copy), *who, *args], capture_output=True, text=True, check=True
        ).stdout

    def text(self, f):
        return (self.copy / f).read_text()

    def test_a_copy_from_before_the_lists_is_brought_along(self):
        """What every computer with 0.7.1 or older has: files, a history, and no list."""
        for f, t in {"a.py": "1", "b.py": "1", "c.py": "1"}.items():
            (self.copy / f).write_text(t)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "Kūhaku as installed")
        (self.copy / "b.py").write_text("mine")
        (self.copy / "c.py").write_text("mine")
        (self.copy / "own.txt").write_text("mine")
        self.package({"a.py": "2", "b.py": "1", "c.py": "2", "new/d.py": "2"})
        self.login()
        self.assertEqual(
            [self.text(f) for f in ("a.py", "b.py", "c.py", "new/d.py", "own.txt")],
            list("2") + ["mine", "2", "2", "mine"],
        )
        kept = next((self.copy / ".versions").glob("2*"))
        self.assertEqual((kept / "c.py").read_text(), "mine", "what gave way is kept")

    def test_a_version_gone_back_from_is_not_put_in_again(self):
        for n in ("1", "2"):
            self.package({"a.py": n, f"only{n}.py": n})
            self.login()
        self.assertEqual(self.text("a.py"), "2")
        self.assertFalse((self.copy / "only1.py").exists())
        self.tool("auto")
        self.assertEqual(self.text("a.py"), "1")
        self.login()
        self.assertEqual(self.text("a.py"), "1")
        self.package({"a.py": "3"})
        self.login()
        self.assertEqual(self.text("a.py"), "3")

    def test_a_failed_update_leaves_the_version_before(self):
        self.package({"a.py": "1", "z.py": "1"})
        self.login()
        self.package({"a.py": "2", "z.py": "2"})
        (self.share / "app/z.py").unlink()  # half a package
        r = subprocess.run(
            [sys.executable, str(self.share / "app/kuhaku-update.py")], env=self.env, capture_output=True
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((self.text("a.py"), self.text("z.py")), ("1", "1"))

    def test_a_project_on_this_computer_is_in_charge(self):
        (self.copy / ".project").write_text(str(self.tmp) + "\n")
        (self.copy / "a.py").write_text("dev")
        self.package({"a.py": "2"})
        self.login()
        self.assertEqual(self.text("a.py"), "dev")

    def test_launchers_come_along_and_the_persons_own_stay(self):
        run, a, b = ".local/bin/x", ".local/share/applications/a.desktop", ".local/share/applications/b.desktop"
        self.package({"a.py": "1"}, {run: "$HOME/1", a: "[Desktop Entry]\n1", b: "[Desktop Entry]\n1"})
        self.login()
        self.assertEqual((self.home / run).read_text(), f"{self.home}/1")
        self.assertTrue(os.access(self.home / run, os.X_OK))
        (self.home / a).write_text("mine")
        (self.home / b).unlink()
        self.package({"a.py": "2"}, {run: "$HOME/2", a: "[Desktop Entry]\n2", b: "[Desktop Entry]\n2"})
        self.login()
        self.assertEqual((self.home / run).read_text(), f"{self.home}/2")
        self.assertEqual((self.home / a).read_text(), "mine")
        self.assertFalse((self.home / b).exists(), "taken away stays away")

    def test_a_backup_never_holds_the_browser_profile(self):
        (self.copy / "a.py").write_text("1")
        cookies = self.copy / "mado-chromium/Default/Cookies"
        cookies.parent.mkdir(parents=True)
        cookies.write_text("secret")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "an online backup, before")
        self.package({"a.py": "2"})
        self.login()
        self.git("add", "-A")
        self.assertNotIn("Cookies", self.git("ls-files"))
        self.assertNotIn(".versions", self.git("ls-files"))
        self.assertEqual(cookies.read_text(), "secret", "the profile itself stays")
        build = (ROOT / "os/build-deb.sh").read_text()
        self.assertIn('! -path "$STAGE/usr/share/kuhaku/app/.gitignore" -delete', build)
        self.assertIn("kuhaku-update.py", (ROOT / "os/package/usr/bin/kuhaku-start").read_text())
