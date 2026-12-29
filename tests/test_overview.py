"""Moving the cards of the overview by holding them (gestures_overview.py)."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gestures_common
import gestures_overview
from gestures_overview import Overview


class MovingCards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "order"
        for p in (
            mock.patch.object(gestures_common, "ORDER_FILE", str(self.file)),
            mock.patch.object(gestures_common, "ORDER", None),
            mock.patch.object(gestures_overview.GLib, "timeout_add", return_value=7),
            mock.patch.object(gestures_overview.GLib, "source_remove"),
        ):
            p.start()
            self.addCleanup(p.stop)
        ov = self.ov = Overview.__new__(Overview)
        ov.__dict__.update(
            w=1000, h=600, s=1.0, tw=100, th=60, gap=20, top=400, sel=0, open=True, visible=True, picking=None,
            held=None, lifted=False, hold_timer=None, before=[], anim=5, close_hot=False, all_hot=False,
            win=mock.Mock(), ungrab=lambda: None,
        )  # fmt: skip
        ov.cards = [{"key": k, "up": 0.0} for k in ("kuhaku", "0xa", "0xb", "0xc")]
        for c, x in zip(ov.cards, ov.places(), strict=True):
            c["x"] = x

    def ev(self, x, **kw):
        return SimpleNamespace(
            **{"x": x, "y": 430, "button": 1, "state": gestures_overview.Gdk.ModifierType.BUTTON1_MASK, **kw}
        )

    def keys(self):
        return [c["key"] for c in self.ov.cards]

    def middle(self, i):
        return self.ov.places()[i] + 50

    def test_a_click_still_goes_there(self):
        self.ov.on_click(None, self.ev(self.middle(2)))
        self.assertIsNone(self.ov.picking)
        self.ov.on_release(None, self.ev(self.middle(2)))
        self.assertEqual(self.ov.picking, 2)

    def test_a_held_card_moves_and_the_order_is_kept(self):
        self.ov.on_click(None, self.ev(self.middle(3)))
        self.ov.lift()
        self.ov.on_motion(None, self.ev(self.middle(1)))
        self.ov.on_release(None, self.ev(self.middle(1)))
        self.assertIsNone(self.ov.picking)
        self.assertEqual(self.keys(), ["kuhaku", "0xc", "0xa", "0xb"])
        gestures_common.ORDER = None  # the gestures started again
        self.assertEqual(gestures_common.arrange(["0xa", "0xb", "0xc", "0xd"]), ["0xc", "0xa", "0xb", "0xd"])

    def test_the_home_screen_stays_first(self):
        self.ov.on_click(None, self.ev(self.middle(0)))
        self.ov.lift()
        self.ov.on_motion(None, self.ev(self.middle(2)))
        self.assertFalse(self.ov.lifted)
        self.ov.drop()
        self.ov.on_click(None, self.ev(self.middle(2)))
        self.ov.lift()
        self.ov.on_motion(None, self.ev(0))
        self.assertEqual(self.keys(), ["kuhaku", "0xb", "0xa", "0xc"])

    def test_escape_puts_it_back_and_a_lost_release_lets_go(self):
        self.ov.on_click(None, self.ev(self.middle(1)))
        self.ov.lift()
        self.ov.on_motion(None, self.ev(self.middle(3)))
        self.ov.drop(back=True)
        self.assertEqual(self.keys(), ["kuhaku", "0xa", "0xb", "0xc"])
        self.assertFalse(self.file.exists())
        self.ov.on_click(None, self.ev(self.middle(1)))
        self.ov.lift()
        self.ov.on_motion(None, self.ev(self.middle(1), state=0))
        self.assertIsNone(self.ov.held)

    def test_a_closed_window_is_forgotten(self):
        gestures_common.keep_order(["0xb", "0xa"])
        self.assertEqual(gestures_common.arrange(["0xa"]), ["0xa"])
        self.assertEqual(gestures_common.arrange(["0xa", "0xb"]), ["0xa", "0xb"])


if __name__ == "__main__":
    unittest.main()
