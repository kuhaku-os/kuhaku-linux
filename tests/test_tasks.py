"""kuhaku-tasks.py: names people know, apps grouped, and which process the guard would end."""

import unittest

from tests.util import load_file

kt = load_file("kuhaku-tasks.py")


def proc(ppid, name, rss, adj=0, comm=None):
    return {"ppid": ppid, "comm": comm or name[:15], "name": name, "rss": rss << 20, "cpu": 0, "adj": adj, "state": "S"}


class Tasks(unittest.TestCase):
    def test_label(self):
        self.assertEqual(kt.label("python3", b"python3\0/x/browser.py\0https://a.b"), "browser.py")
        self.assertEqual(kt.label("bash", b"/bin/bash\0./tools/finish.sh"), "finish.sh")
        self.assertEqual(
            kt.label("QtWebEngineProc", b"/usr/lib/QtWebEngineProcess --type=renderer --x"), "QtWebEngineProcess"
        )
        self.assertEqual(kt.label("ffmpeg", b""), "ffmpeg")

    def test_apps_stop_at_the_session(self):
        procs = {
            10: proc(1, "kuhaku.py", 200),
            11: proc(10, "WebKitWebProcess", 400, comm="WebKitWebProces"),
            20: proc(1, "browser.py", 300, comm="python3"),
            21: proc(20, "WebKitWebProcess", 500, comm="WebKitWebProces"),
            30: proc(10, "claude", 300),
            31: proc(30, "ffmpeg", 4000),
        }
        groups = kt.apps(procs)
        self.assertEqual(sorted(groups), [11, 20, 30])
        self.assertEqual(sorted(groups[20]), [20, 21])
        self.assertEqual(kt.pretty(procs[11]["name"]), "Home screen page")
        self.assertEqual(kt.pretty("browser.py"), "Mado")

    def test_the_biggest_goes_first_but_never_the_session(self):
        procs = {
            1: proc(0, "Xorg", 9000),
            2: proc(1, "kuhaku.py", 9000),
            3: proc(1, "QtWebEngineProcess", 650, adj=300),
            4: proc(1, "ffmpeg", 3600),
        }
        self.assertEqual(kt.victim(procs), 4)
        del procs[4]
        self.assertEqual(kt.victim(procs), 3)

    def test_steps(self):
        gb = 1 << 30

        def mem(avail, swap_free=0):
            return {"total": 16 * gb, "avail": int(avail * gb), "swap": 8 * gb, "swap_free": int(swap_free * gb)}

        self.assertIsNone(kt.step(mem(4, 8), 50.0))
        self.assertIsNone(kt.step(mem(1, 8), 0.0))  # swap still has room: nothing yet
        self.assertEqual(kt.step(mem(1, 1), 0.0), "slow")
        self.assertEqual(kt.step(mem(0.5, 0.3), 0.0), "pause")
        self.assertEqual(kt.step(mem(1, 4), 40.0), "pause")  # everything waits for memory
        self.assertEqual(kt.step(mem(0.2, 0.1), 0.0), "end")

    def test_pause_skips_what_is_paused(self):
        procs = {3: proc(1, "a", 500), 4: proc(1, "ffmpeg", 3600)}
        self.assertEqual(kt.victim(procs, {4}), 3)


if __name__ == "__main__":
    unittest.main()
