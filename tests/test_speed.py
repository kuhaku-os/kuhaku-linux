"""kuhaku-speed.py: when it measures, how it counts, and what it says."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.util import load_file

sp = load_file("kuhaku-speed.py")
NET = {"uuid": "u", "name": "Home", "spare": False}


class Speed(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for name in ("RESULTS", "DESKTOP"):
            p = mock.patch.object(sp, name, Path(d.name) / name)
            p.start()
            self.addCleanup(p.stop)

    def measure(self, net, after=NET, **kw):
        with (
            mock.patch.object(sp, "delay", return_value=20.4),
            mock.patch.object(sp, "down", **(kw or {"return_value": 48.26})) as down,
            mock.patch.object(sp, "up", return_value=9.04) as up,
            mock.patch.object(sp, "network", return_value=after),
        ):
            return sp.measure(net), down, up

    def test_off_until_chosen(self):
        self.assertFalse(sp.switched_on())
        sp.DESKTOP.write_text(json.dumps({"privacy": {"speedtest": 1}}))
        self.assertTrue(sp.switched_on())

    def test_the_same_network_only_after_hours(self):
        self.assertTrue(sp.due("u", {}, 0))
        self.assertFalse(sp.due("u", {"u": {"at": 1000}}, 1000 + sp.AGAIN - 1))
        self.assertTrue(sp.due("u", {"u": {"at": 1000}}, 1000 + sp.AGAIN))

    def test_rate_leaves_out_the_start(self):
        # Two slow seconds for the first fifth, then a megabyte (8 Mbit) a second.
        self.assertAlmostEqual(sp.rate([(0, 0), (2, 1e6), (3, 2e6), (6, 5e6)]), 8)
        self.assertAlmostEqual(sp.rate([(0, 0), (1, 1e6)]), 8)
        self.assertIsNone(sp.rate([(0, 0)]))

    def test_a_result_is_kept_and_said(self):
        r, _, _ = self.measure(NET)
        self.assertEqual(sp.load(sp.RESULTS, {})["u"], r)
        self.assertEqual(sp.words(r), "48 Mbit/s down, 9.0 up, 20 ms delay.")

    def test_a_phone_s_data_is_spared(self):
        _, down, up = self.measure({**NET, "spare": True})
        self.assertLessEqual(down.call_args.args[0] + up.call_args.args[0], 5 * sp.MB)

    def test_nothing_kept_when_it_failed_or_the_network_changed(self):
        self.assertIsNone(self.measure(NET, side_effect=TimeoutError())[0])
        self.assertIsNone(self.measure(NET, after={**NET, "uuid": "other"})[0])
        self.assertIsNone(self.measure(NET, after=None)[0])
        self.assertFalse(sp.RESULTS.exists())


if __name__ == "__main__":
    unittest.main()
