"""Mado on Chromium: the DevTools frames, the profile and extension it prepares, its keys."""

import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401  (a throwaway HOME)

try:
    import browser_cdp
    import browser_engine
except ImportError:  # no PyQt6 here
    browser_cdp = browser_engine = None  # type: ignore[assignment]


def unmask(frame):
    """What a server reads from one client frame: (opcode, payload)."""
    b1, b2 = frame[0], frame[1]
    n, at = b2 & 0x7F, 2
    if n == 126:
        n, at = struct.unpack("!H", frame[2:4])[0], 4
    elif n == 127:
        n, at = struct.unpack("!Q", frame[2:10])[0], 10
    mask, data = frame[at : at + 4], frame[at + 4 : at + 4 + n]
    return b1 & 0x0F, bytes(c ^ mask[i % 4] for i, c in enumerate(data))


@unittest.skipIf(browser_cdp is None, "PyQt6 missing")
class Frames(unittest.TestCase):
    def test_client_frames_are_masked_and_whole(self):
        for size in (5, 125, 126, 5000, 70000):
            data = os.urandom(size)
            f = browser_cdp.frame(data)
            self.assertTrue(f[1] & 0x80, "clients must mask")
            self.assertEqual(unmask(f), (0x1, data))

    def test_reader_joins_fragments_and_passes_pings(self):
        # Server frames are not masked: a ping, then one message in two fragments.
        stream = bytes([0x89, 2]) + b"hi" + bytes([0x01, 3]) + b"abc" + bytes([0x80, 3]) + b"def"
        chunks = [stream[i : i + 3] for i in range(0, len(stream), 3)]
        r = browser_cdp.Reader(lambda _n: chunks.pop(0) if chunks else b"")
        self.assertEqual(r.message(), (0x9, b"hi"))
        self.assertEqual(r.message(), (0x1, b"abcdef"))
        with self.assertRaises(ConnectionError):
            r.message()


@unittest.skipIf(browser_cdp is None, "PyQt6 missing")
class LineEnds(unittest.TestCase):
    """LESSONS.md 17: how the line to Chromium ended is kept, and a cut line is not a crash."""

    def ended(self, stream):
        cdp = browser_cdp.Cdp()
        chunks = [stream] if stream else []
        cdp._read(browser_cdp.Reader(lambda _n: chunks.pop(0) if chunks else b""))
        return cdp.why

    def test_the_reason_the_line_ended_is_kept(self):
        self.assertEqual(
            self.ended(bytes([0x88, 6]) + struct.pack("!H", 1001) + b"away"), "Chromium closed the line (1001: away)"
        )
        self.assertEqual(self.ended(bytes([0x88, 0])), "Chromium closed the line (no code)")
        self.assertIn("without a close frame", self.ended(b""))

    def test_a_cut_line_with_chromium_running_is_taken_over_not_healed(self):
        import browser

        for answers, want in ((True, "retake"), (False, "heal")):
            me = mock.Mock(quitting=False, restart_warm=False)
            me.proc.poll.return_value = None  # Chromium still runs
            me.engine_answers.return_value = answers
            with mock.patch.object(browser.time, "monotonic", side_effect=[0.0, 10.0]):
                browser.Browser.on_engine_gone(me)
            self.assertTrue(getattr(me, want).called, want)
            self.assertFalse(getattr(me, {"retake": "heal", "heal": "retake"}[want]).called)


@unittest.skipIf(browser_engine is None, "PyQt6 missing")
class Profile(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        data = self.tmp / "mado-chromium"
        self.patches = [
            mock.patch.object(browser_engine, "DATA", data),
            mock.patch.object(browser_engine, "PROFILE", data / "chromium"),
            mock.patch.object(browser_engine, "EXTENSION", data / "extension"),
        ]
        for p in self.patches:
            p.start()
        self.data = data

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_sign_ins_carried_once_without_caches(self):
        d = self.data
        d.mkdir(parents=True)
        (d / "Cookies").write_text("cookies")
        (d / "Service Worker" / "CacheStorage").mkdir(parents=True)
        (d / "Service Worker" / "CacheStorage" / "big").write_text("x")
        (d / "Service Worker" / "Database").mkdir()
        browser_engine.prepare_profile()
        default = d / "chromium" / "Default"
        self.assertEqual((default / "Cookies").read_text(), "cookies")
        self.assertTrue((default / "Service Worker" / "Database").is_dir())
        self.assertFalse((default / "Service Worker" / "CacheStorage").exists())
        # Copied once only: a later start never brings old cookies back over new ones.
        (default / "Cookies").write_text("new")
        browser_engine.prepare_profile()
        self.assertEqual((default / "Cookies").read_text(), "new")
        # The original stays for the Qt WebEngine Mado (the fallback).
        self.assertEqual((d / "Cookies").read_text(), "cookies")

    def test_prefs_keep_chromium_quiet_and_survive_its_own(self):
        prefs = self.data / "chromium" / "Default" / "Preferences"
        prefs.parent.mkdir(parents=True)
        prefs.write_text(json.dumps({"bookmark_bar": {"show_on_all_tabs": True}, "zoom": {"level": 1}}))
        browser_engine.prepare_profile()
        p = json.loads(prefs.read_text())
        self.assertFalse(p["bookmark_bar"]["show_on_all_tabs"])
        self.assertEqual(p["zoom"], {"level": 1})  # Chromium's own settings stay
        self.assertFalse(p["browser"]["custom_chrome_frame"])
        ext = browser_engine.extension_id(browser_engine.EXTENSION)
        self.assertTrue(p["extensions"]["settings"][ext]["incognito"])

    def test_trusted_device_keys_are_named_as_chromium_names_them(self):
        # A router's own certificate; the hash is what openssl gives for its public key.
        pem = """-----BEGIN CERTIFICATE-----
MIIBgjCCASegAwIBAgIUMUnaf+///UMF4t68cSCtCfFUqnMwCgYIKoZIzj0EAwIw
FjEUMBIGA1UEAwwLcm91dGVyLnRlc3QwHhcNMjYxMjA2MTkzMTU5WhcNMzYxMjAz
MTkzMTU5WjAWMRQwEgYDVQQDDAtyb3V0ZXIudGVzdDBZMBMGByqGSM49AgEGCCqG
SM49AwEHA0IABFZv8NpycZzmdndJnDIElkdtiCOZmiYa7lwoFOGNWwNYAsyVTWjj
3juX1T24w+oF2mUBCOA9VqbexEyQga7c3TqjUzBRMB0GA1UdDgQWBBQTUNPwZpgn
dS2dnqA87skA7WHyXjAfBgNVHSMEGDAWgBQTUNPwZpgndS2dnqA87skA7WHyXjAP
BgNVHRMBAf8EBTADAQH/MAoGCCqGSM49BAMCA0kAMEYCIQCk4xmd0euvz2vAc2Ur
x2OqrOd6PTQv7D5XW++5+45ttgIhAM/KfvoW384vAVILOr2ZqsKOLNl0fkzxFoFr
AVfhf7f/
-----END CERTIFICATE-----"""
        self.assertEqual(browser_engine.spki_hash(pem), "ADBZzREfJdr/f/A7lBEejmfDpMLIFt0rGGhw1RxxCU8=")

    def test_extension_id_is_chromiums(self):
        # Chromium named the extension in /tmp/cftest/mado-data/extension so in a real run.
        self.assertEqual(
            browser_engine.extension_id("/tmp/cftest/mado-data/extension"), "dnnfeijlanjhcckhhkkggnmlpjjkllkb"
        )

    def test_extension_blocks_third_party_trackers(self):
        browser_engine.write_extension(["doubleclick.net", "hotjar.com"], "// h264")
        e = self.data / "extension"
        manifest = json.loads((e / "manifest.json").read_text())
        self.assertEqual(manifest["manifest_version"], 3)
        rule = json.loads((e / "rules.json").read_text())[0]
        self.assertEqual(rule["action"]["type"], "block")
        self.assertEqual(rule["condition"]["requestDomains"], ["doubleclick.net", "hotjar.com"])
        self.assertEqual(rule["condition"]["domainType"], "thirdParty")
        self.assertEqual((e / "h264.js").read_text(), "// h264")

    def test_flags_open_the_port_to_this_computer_only(self):
        f = browser_engine.flags(1000, 800, 0, -35)
        self.assertIn("--remote-debugging-address=127.0.0.1", f)
        self.assertIn(f"--remote-debugging-port={browser_engine.PORT}", f)
        self.assertIn("--class=browser.py", f)
        self.assertIn(f"--load-extension={browser_engine.EXTENSION}", f)
        self.assertFalse(any(x.startswith("--enable-automation") for x in f))


class Keys(unittest.TestCase):
    def test_key_names_round_trip(self):
        import browser_x

        for text in ("Ctrl+Shift+Tab", "Ctrl+l", "F12", "Ctrl+Alt+c"):
            name, bits = browser_x.parse_key(text)
            self.assertEqual(browser_x.key_name(name, bits), text)

    @unittest.skipIf(browser_engine is None, "PyQt6 missing")
    def test_mado_keeps_its_keys_and_leaves_chromium_its_own(self):
        import browser

        C, S = browser.C, browser.S
        self.assertEqual(browser.GRABS[("l", C)], "address")
        self.assertEqual(browser.GRABS[("Tab", C | S)], "previous")
        self.assertEqual(browser.GRABS[("9", C)], "tab9")
        for chromiums_own in (("r", C), ("f", C), ("p", C), ("F5", 0), ("plus", C)):
            self.assertNotIn(chromiums_own, browser.GRABS)

    @unittest.skipIf(browser_engine is None, "PyQt6 missing")
    def test_a_save_that_drops_many_tabs_keeps_the_old_list(self):
        import browser

        p = Path(tempfile.mkdtemp()) / "browser.json"
        p.write_text(json.dumps({"tabs": list("abcdefgh")}))
        browser.keep_previous(p, ["a", "b", "c", "d", "e"])  # one closed: nothing kept
        self.assertFalse(p.with_name("browser.json.previous").exists())
        browser.keep_previous(p, ["a"])
        self.assertEqual(json.loads(p.with_name("browser.json.previous").read_text())["tabs"], list("abcdefgh"))

    @unittest.skipIf(browser_engine is None, "PyQt6 missing")
    def test_pages_never_get_runtime_enable(self):
        # Human checks (Cloudflare's) can tell when Runtime is enabled on a page.
        src = (Path(__file__).resolve().parent.parent / "browser.py").read_text(encoding="utf-8")
        self.assertNotIn('"Runtime.enable"', src)


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(browser_engine is None, "no PyQt6")
class Typing(unittest.TestCase):
    def test_only_whole_web_names_are_looked_up_while_typing(self):
        from browser_web import host_to_warm

        self.assertEqual(host_to_warm("example.com"), "example.com")
        self.assertEqual(host_to_warm("https://News.Example.org/a?b"), "news.example.org")
        for text in ("example", "example.c", "two words.com", "what is dns", "/tmp/x.html", "localhost:8000", ""):
            self.assertIsNone(host_to_warm(text), text)
