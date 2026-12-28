"""kuhaku-hotspot.py: when it looks for a phone's hotspot, for which, and when it leaves things alone."""

import unittest
from unittest import mock

from tests.util import load_file

hs = load_file("kuhaku-hotspot.py")


def net(name, uuid="u", auto=True):
    return {"path": "/c/" + uuid, "uuid": uuid, "auto": auto, "ssid": name.encode(), "name": name}


class Which(unittest.TestCase):
    def test_phones_by_name_or_learned_never_the_others(self):
        saved = [net("iPhone (2)", "a"), net("Home", "b"), net("Blue", "c"), net("My iPhone", "d", auto=False)]
        self.assertEqual([c["uuid"] for c in hs.hotspots(saved, ["c"])], ["a", "c"])

    def test_a_phone_is_known_by_its_network(self):
        self.assertTrue(hs.is_phone("172.20.10.1", 4))
        self.assertTrue(hs.is_phone("192.168.43.1", 3))
        self.assertFalse(hs.is_phone("192.168.1.1", 4))


class When(unittest.TestCase):
    def test_often_then_rarely_then_never(self):
        at, looks = 0, 0
        while (wait := hs.pause(at)) is not None:
            self.assertGreaterEqual(wait, 4)
            at, looks = at + wait, looks + 1
        self.assertLess(at, 1300)
        self.assertLess(looks, 60)

    def test_lost_or_woken_starts(self):
        s = hs.Search()
        s.state(100, 90, 0)
        self.assertEqual(s.state(30, 100, 53), "start")
        self.assertEqual(hs.Search().state(30, 20, 0), "start")

    def test_a_failed_try_does_not_start_over(self):
        s = hs.Search()
        s.state(30, 20, 0)
        self.assertIsNone(s.state(50, 40, 0))
        self.assertIsNone(s.state(120, 50, 53))
        self.assertIsNone(s.state(30, 120, 0))

    def test_disconnected_by_you_stays_so(self):
        s = hs.Search()
        s.state(100, 90, 0)
        s.state(110, 100, hs.BY_YOU)
        self.assertEqual(s.state(30, 110, 0), "stop")
        s.state(20, 30, 0)
        self.assertEqual(s.state(30, 20, 0), "start")  # after sleep it may again


class Look(unittest.TestCase):
    def wifi(self, sight):
        w = hs.Wifi.__new__(hs.Wifi)
        w.path, w.tries, w.seen = "/dev", 0, False
        w.in_sight = lambda: sight
        w.call = mock.Mock()
        return w

    def methods(self, w):
        return [c.args[2] for c in w.call.call_args_list]

    def test_asks_by_name_for_hotspots_and_openly_for_the_rest(self):
        w = self.wifi(set())
        w.nudge([net("iPhone")])
        self.assertEqual(self.methods(w), ["RequestScan"])
        ssids = [bytes(s) for s in w.call.call_args.args[3].unpack()[0]["ssids"]]
        self.assertEqual(ssids, [b"iPhone", b""])

    def test_a_hotspot_left_alone_is_asked_for_a_few_times_only(self):
        w = self.wifi({b"iPhone"})
        for _ in range(20):
            w.nudge([net("iPhone")])
        self.assertEqual(self.methods(w)[:2], ["RequestScan", "ActivateConnection"])
        self.assertEqual(self.methods(w).count("ActivateConnection"), hs.TRIES)


if __name__ == "__main__":
    unittest.main()
