"""Mado tells sites the Chrome version it really is (Cloudflare's check refuses a newer claim),
and only the sites that refuse an older Chrome are told today's version."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import browser_web
except ImportError:  # no Qt WebEngine on this machine
    browser_web = None


@unittest.skipIf(browser_web is None, "Qt WebEngine missing")
class Identity(unittest.TestCase):
    def test_only_listed_sites_get_newer_chrome(self):
        for h in ("slack.com", "app.slack.com"):
            self.assertTrue(browser_web.newer_chrome_site(h))
        for h in ("www.alza.cz", "claude.ai", "challenges.cloudflare.com", "notslack.com"):
            self.assertFalse(browser_web.newer_chrome_site(h))

    def test_script_matches_only_listed_sites(self):
        s = browser_web.newer_chrome_script("156.0.0.0")
        self.assertIn("// @match https://*.slack.com/*", s)
        self.assertIn("'156.0.0.0'", s)
        self.assertNotIn("@match https://*/*", s)


if __name__ == "__main__":
    unittest.main()
