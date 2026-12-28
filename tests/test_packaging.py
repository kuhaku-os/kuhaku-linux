"""The package's own update source: it points at Kūhaku's key, and its updates install by themselves."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.util import ROOT

PKG = ROOT / "os" / "package"


class UpdateSource(unittest.TestCase):
    def test_the_source_is_signed_by_the_shipped_key(self):
        src = (PKG / "etc/apt/sources.list.d/kuhaku.sources").read_text()
        self.assertIn("URIs: https://www.kuhaku.space/apt", src)
        key = next(line.split(":", 1)[1].strip() for line in src.splitlines() if line.startswith("Signed-By:"))
        shipped = PKG / key.lstrip("/")
        self.assertTrue(shipped.is_file(), f"{key} is not in the package")
        out = subprocess.run(
            ["gpg", "--batch", "--show-keys", "--with-colons", str(shipped)], capture_output=True, text=True
        ).stdout
        self.assertIn("<packages@kuhaku.space>", out)

    def test_kuhaku_updates_install_by_themselves(self):
        conf = (PKG / "etc/apt/apt.conf.d/52kuhaku-unattended").read_text()
        self.assertIn('"origin=Kuhaku,label=Kuhaku";', conf)
        self.assertIn('"site=downloads.claude.ai,label=Anthropic";', conf)
        repo = (ROOT / "os/apt-repo.sh").read_text()
        self.assertIn("Release::Origin=Kuhaku", repo)
        self.assertIn("Release::Label=Kuhaku", repo)

    def test_early_versions_reach_only_those_who_asked(self):
        repo = (ROOT / "os/apt-repo.sh").read_text()
        self.assertIn("index stable pool\n", repo)
        self.assertIn("index early pool pool-early", repo)
        self.assertIn('*~early*) cp "$deb" "$REPO/pool-early/main/"', repo)
        self.assertIn("Suites: stable\n", (PKG / "etc/apt/sources.list.d/kuhaku.sources").read_text())
        self.assertFalse((PKG / "etc/apt/sources.list.d/kuhaku-early.sources").exists())

    def test_a_release_waits_for_the_rehearsal(self):
        self.assertIn("os/rehearse.sh", (ROOT / ".github/workflows/check.yml").read_text())
        release = (ROOT / "os/release.sh").read_text()
        self.assertLess(release.index("--workflow check --commit"), release.index("git tag -a"))

    def test_updates_catch_up_when_plugged_in(self):
        rule = (PKG / "usr/lib/udev/rules.d/73-kuhaku-updates.rules").read_text()
        self.assertIn('ATTR{online}=="1"', rule)
        self.assertIn("--no-block start apt-daily.service apt-daily-upgrade.service", rule)

    def test_antigravity_is_found_by_either_name(self):
        script = (PKG / "usr/sbin/kuhaku-fetch-ai-apps").read_text()
        pick = next(line.strip() for line in script.splitlines() if line.strip().startswith("app=$(find"))
        for name in ("antigravity", "antigravity-app"):
            with tempfile.TemporaryDirectory() as d:
                top = Path(d) / "ag" / "Antigravity-x64"
                top.mkdir(parents=True)
                for n, size in ((name, 100), ("antigravity-helper", 10), ("chrome-sandbox", 200)):
                    (top / n).write_bytes(b"x" * size)
                    (top / n).chmod(0o755)
                out = subprocess.run(
                    ["bash", "-euo", "pipefail", "-c", f'D="{d}"; {pick}; echo "$app"'], capture_output=True, text=True
                )
                self.assertEqual(out.stdout.strip(), str(top / name))

    def test_github_checks_with_our_versions(self):
        lines = [x for x in (ROOT / "dev/tools.txt").read_text().splitlines() if x and not x.startswith("#")]
        self.assertEqual({x.split("==")[0] for x in lines if "==" in x}, {"ruff", "mypy", "shellcheck-py"})
        self.assertIn("-r dev/tools.txt", (ROOT / ".github/workflows/check.yml").read_text())

    def test_apparmor_comes_with_kuhaku(self):
        control = (PKG / "DEBIAN/control.in").read_text()
        self.assertIn(" apparmor,", control)

    def test_flathub_apps_update_by_themselves(self):
        unit = (PKG / "usr/lib/systemd/user/kuhaku-flatpak-update.service").read_text()
        self.assertIn("flatpak update --user -y --noninteractive", unit)
        self.assertIn("WantedBy=timers.target", (PKG / "usr/lib/systemd/user/kuhaku-flatpak-update.timer").read_text())
        self.assertIn("systemctl --global enable kuhaku-flatpak-update.timer", (PKG / "DEBIAN/postinst").read_text())


if __name__ == "__main__":
    unittest.main()
