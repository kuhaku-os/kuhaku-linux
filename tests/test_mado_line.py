"""browser_line.py: several programs share Mado's one pipe to Chromium, and no one else gets in."""

import json
import os
import stat
import threading
from unittest import mock

import browser_line
from tests.util import ROOT, TempDirCase


class Chromium(threading.Thread):
    """The other end of the pipe: gives each client a session, answers with what it was sent."""

    def __init__(self, read_fd, write_fd):
        super().__init__(daemon=True)
        self.read_fd, self.write_fd, self.given, self.left = read_fd, write_fd, 0, []

    def say(self, msg):
        os.write(self.write_fd, json.dumps(msg).encode() + b"\0")

    def run(self):
        for data in browser_line.messages(lambda n: os.read(self.read_fd, n)):
            m = json.loads(data)
            if m["method"] == "Target.attachToBrowserTarget":
                self.given += 1
                s = f"S{self.given}"
                self.say({"method": "Target.attachedToTarget", "params": {"sessionId": s}})
                self.say({"id": m["id"], "result": {"sessionId": s}})
            elif m["method"] == "Target.attachToTarget":
                page = f"{m['sessionId']}-page"
                self.say(
                    {"method": "Target.attachedToTarget", "params": {"sessionId": page}, "sessionId": m["sessionId"]}
                )
                self.say({"id": m["id"], "result": {"sessionId": page}, "sessionId": m["sessionId"]})
            elif m["method"] == "Target.detachFromTarget":
                self.left.append(m["params"]["sessionId"])
            elif m["method"] == "Fail":
                self.say({"id": m["id"], "error": {"message": "no"}, "sessionId": m["sessionId"]})
            else:
                self.say({"method": "Seen", "params": {}, "sessionId": m["sessionId"]})
                echo = {"session": m["sessionId"], **m["params"]}
                self.say({"id": m["id"], "result": echo, "sessionId": m["sessionId"]})


class SharedLine(TempDirCase):
    def setUp(self):
        super().setUp()
        self.path = self.tmp / "line"
        (a, b), (c, d) = os.pipe(), os.pipe()
        self.chromium = Chromium(a, d)
        self.chromium.start()
        self.end = lambda: os.close(d)
        self.holder = threading.Thread(target=browser_line.hold, args=(c, b, self.path), daemon=True)
        self.holder.start()
        for _ in range(200):
            if self.path.exists():
                break
            self.holder.join(0.01)

    def line(self):
        line = browser_line.Line(self.path, timeout=5)
        self.addCleanup(line.close)
        return line

    def test_each_has_its_own_session_and_numbers(self):
        one, two = self.line(), self.line()
        self.assertEqual(one.call("Echo", {"x": 1}), {"session": "S1", "x": 1})
        self.assertEqual(two.call("Echo", {"x": 2}), {"session": "S2", "x": 2})
        page = two.attach("t")
        self.assertEqual(two.call("Echo", {"x": 3}, page)["session"], "S2-page")
        self.assertEqual(one.call("Echo", {"x": 4})["x"], 4)
        with self.assertRaisesRegex(RuntimeError, "no"):
            one.call("Fail")

    def test_events_go_to_whose_they_are_and_look_as_on_a_line_of_ones_own(self):
        one, two = self.line(), self.line()
        page = two.attach("t")
        two.sock.sendall(json.dumps({"id": 7, "method": "Echo", "params": {}, "sessionId": page}).encode() + b"\0")
        self.assertEqual(json.loads(next(two.incoming)), {"method": "Seen", "params": {}, "sessionId": page})
        self.assertEqual(json.loads(next(two.incoming))["id"], 7)
        one.sock.sendall(json.dumps({"id": 8, "method": "Echo", "params": {}}).encode() + b"\0")
        self.assertEqual(json.loads(next(one.incoming)), {"method": "Seen", "params": {}}, "its own, without a name")

    def test_a_long_message_arrives_whole(self):
        text = "ž" * 700_000
        self.assertEqual(self.line().call("Echo", {"x": text})["x"], text)

    def test_one_leaving_is_told_and_the_others_stay(self):
        one, two = self.line(), self.line()
        one.call("Echo")
        one.close()
        for _ in range(200):
            if self.chromium.left:
                break
            self.holder.join(0.01)
        self.assertEqual(self.chromium.left, ["S1"])
        self.assertEqual(two.call("Echo", {"x": 5})["x"], 5)

    def test_it_ends_with_chromium(self):
        one = self.line()
        one.call("Echo")
        self.end()
        self.holder.join(5)
        self.assertFalse(self.holder.is_alive())
        self.assertFalse(self.path.exists())

    def test_only_the_same_person_may_connect(self):
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        with mock.patch.object(browser_line.os, "getuid", return_value=os.getuid() + 1):
            with self.assertRaises((ConnectionError, OSError)):
                self.line().call("Echo")


class NoPort(TempDirCase):
    def test_nothing_of_mado_opens_a_port(self):
        for f in (*ROOT.glob("*.py"), ROOT / "signin-bin/xdg-open"):
            if f.name in ("kuhaku-guard.py", "browser_qt.py"):  # one looks for it, one only for a developer
                continue
            self.assertNotIn("9222", f.read_text(), f.name)
        self.assertIn('if os.environ.get("KUHAKU_MADO_DEBUG") == "1":', (ROOT / "browser_qt.py").read_text())
