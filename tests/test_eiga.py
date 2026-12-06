"""Eiga: the cut's arithmetic (snapping to words, the film's timeline, captions) and the sync maths."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import eiga_core as core

WORDS = [
    [1.0, 1.4, "Kūhaku"],
    [1.45, 1.9, "means"],
    [1.95, 2.3, "blank"],
    [2.35, 2.9, "space."],
    [4.0, 4.3, "It"],
    [4.3, 4.6, "is"],
    [4.6, 5.2, "calm."],
]


class Snap(unittest.TestCase):
    def test_in_and_out_land_on_word_edges(self):
        a, b = core.snap(0.9, 2.95, WORDS, 10)
        self.assertAlmostEqual(a, 0.85)  # just before "Kūhaku"
        self.assertAlmostEqual(b, 3.25)  # breath after "space."

    def test_never_cuts_into_the_next_word(self):
        a, b = core.snap(1.5, 4.1, WORDS, 10)
        self.assertGreaterEqual(a, 1.4)  # not into "Kūhaku"
        self.assertLessEqual(b, 4.3)  # "It" is in; out before "is" starts… or right after "It"
        a, b = core.snap(1.0, 2.9, WORDS, 10, tail=2.0)
        self.assertLessEqual(b, 3.95)  # the tail stops before "It"

    def test_stays_inside_the_take(self):
        a, b = core.snap(-3, 99, WORDS, 6.0)
        self.assertGreaterEqual(a, 0.0)
        self.assertLessEqual(b, 6.0)

    def test_without_words_only_clamps(self):
        self.assertEqual(core.snap(2, 5, [], 10), (2.0, 5.0))


class Timeline(unittest.TestCase):
    shots = [
        {"take": "t1", "a": 1.0, "b": 3.0},
        {"take": "t2", "a": 10.0, "b": 10.5},
        {"take": "t1", "a": 4.0, "b": 5.0},
    ]

    def test_starts_and_ends(self):
        self.assertEqual(core.timeline(self.shots), [(0.0, 2.0), (2.0, 2.5), (2.5, 3.5)])

    def test_shot_at(self):
        self.assertEqual(core.shot_at(self.shots, 0.1), 0)
        self.assertEqual(core.shot_at(self.shots, 2.2), 1)
        self.assertEqual(core.shot_at(self.shots, 99), 2)

    def test_captions_follow_the_film(self):
        text = core.srt([{"take": "t1", "a": 0.8, "b": 3.0}, {"take": "t1", "a": 3.9, "b": 5.3}], lambda _t: WORDS)
        self.assertIn("1\n00:00:00,200 --> 00:00:02,100\nKūhaku means blank space.", text)
        self.assertIn("It is calm.", text)
        self.assertIn("00:00:02,300 -->", text)  # 2.2 s of first shot + 0.1 s into the second

    def test_phrases_split_at_pauses(self):
        self.assertEqual(core.phrases(WORDS), [(1.0, 2.9, "Kūhaku means blank space."), (4.0, 5.2, "It is calm.")])


class CleanEdit(unittest.TestCase):
    def test_unknown_takes_and_slivers_go(self):
        words = {"t1": WORDS, "t2": []}
        shots = [
            {"take": "t1", "a": 0.9, "b": 2.95, "why": "opening"},
            {"take": "nope", "a": 0, "b": 4},
            {"take": "t2", "a": 3.0, "b": 3.1},
            {"take": "t1", "a": 3.9, "b": 5.3, "over": {"take": "t2", "at": 50}},
        ]
        out = core.clean_edit(shots, {"t1", "t2"}, words.get, {"t1": 10, "t2": 8})
        self.assertEqual([s["id"] for s in out], ["s1", "s2"])
        self.assertEqual(out[1]["over"]["take"], "t2")
        self.assertLessEqual(out[1]["over"]["at"] + (out[1]["b"] - out[1]["a"]), 8.0)  # B-roll fits in its take


class Music(unittest.TestCase):
    shots = [{"take": "t1", "a": 0, "b": 10}, {"take": "t1", "a": 10, "b": 15}, {"take": "t2", "a": 0, "b": 5}]

    def test_parts_round_trip(self):
        per = ["/m/a.mp3", "/m/a.mp3", None]
        parts = core.music_parts(per)
        self.assertEqual(parts, [{"from": 0, "to": 1, "track": "/m/a.mp3", "why": ""}])
        self.assertEqual(core.music_per_shot(parts, 3), per)

    def test_changing_one_shot_splits_a_part(self):
        per = core.music_per_shot([{"from": 0, "to": 2, "track": "/m/a.mp3"}], 3)
        per[1] = "/m/b.mp3"
        self.assertEqual(
            [(p["from"], p["to"], p["track"]) for p in core.music_parts(per)],
            [(0, 0, "/m/a.mp3"), (1, 1, "/m/b.mp3"), (2, 2, "/m/a.mp3")],
        )

    def test_cues_in_film_time(self):
        cues = core.music_cues([{"from": 1, "to": 2, "track": "/m/a.mp3"}], self.shots, {"/m/a.mp3": 4.0}, -23)
        self.assertEqual(cues, [{"src": "/m/a.mp3", "start": 10.0, "end": 20.0, "skip": 4.0, "db": -23}])

    def test_renderer_drops_missing_and_tiny_cues(self):
        try:
            import eiga_media as media
        except ImportError:
            self.skipTest("eiga_media")
        here = __file__
        cues = media.music_cues(
            [
                {"src": here, "start": 2, "end": 50},
                {"src": here, "start": 5, "end": 5.5},
                {"src": "/nope", "start": 0, "end": 9},
            ],
            30,
        )
        self.assertEqual([(c["start"], c["end"], c["db"]) for c in cues], [(2.0, 30, -23.0)])
        self.assertEqual(len(media.music_cues({"src": here, "db": -20}, 12)), 1)  # an old single-track plan


class Score(unittest.TestCase):
    shots = [{"take": "t1", "a": 0, "b": 10}, {"take": "t1", "a": 10, "b": 25}, {"take": "t2", "a": 0, "b": 5}]

    def test_sections_land_on_the_cut(self):
        plan = core.score_plan(
            {
                "bpm": 120,
                "style": "b",
                "sections": [{"to_shot": 1, "level": 0}, {"to_shot": 3, "level": 9}],
                "hits": [2, 7],
            },
            self.shots,
        )
        self.assertEqual([s["bars"] for s in plan["sections"]], [5, 10])  # 2 s bars: 10 s, then to 30 s
        self.assertEqual(plan["sections"][1]["level"], 4)  # kept inside the builder's range
        self.assertEqual(plan["hits"], [10.0])  # shot 2 starts at 10 s; shot 7 does not exist
        self.assertEqual(plan["style"], "b")

    def test_a_short_plan_carries_to_the_end(self):
        plan = core.score_plan({"bpm": 60, "sections": [{"to_shot": 1, "level": 1}]}, self.shots)
        self.assertEqual(sum(s["bars"] for s in plan["sections"]) * 4, 32)  # 4 s bars, about 30 s

    def test_take_names(self):
        self.assertEqual(core.take_name("/x/2026-12-04 180346 Take/audio.wav"), "2026-12-04 180346 Take")
        self.assertEqual(core.take_name("/film/footage/Take 9.mp4"), "Take 9")


class Sync(unittest.TestCase):
    def test_finds_where_a_recording_sits(self):
        try:
            import numpy as np

            import eiga_media as media
        except ImportError:
            self.skipTest("numpy")
        rng = np.random.default_rng(1)
        long = rng.standard_normal(6000).astype(np.float32)  # 60 s of envelope at 100 Hz
        short = long[2300:3500] + 0.3 * rng.standard_normal(1200).astype(np.float32)
        lag, z = media.align(short, long)
        self.assertAlmostEqual(lag, 23.0, places=2)
        self.assertGreater(z, 8)

    def test_verdicts(self):
        try:
            import eiga_media as media
        except ImportError:
            self.skipTest("eiga_media")
        good = {"peak": -9, "gap": 38, "clips": []}
        self.assertEqual(media.verdict({"duration": 200}, good, {"words": [[0, 1, "x"]] * 300})[0], "Ready")
        self.assertEqual(media.verdict({"duration": 10}, good, {"words": []})[0], "Redo")
        self.assertEqual(
            media.verdict({"duration": 200}, {**good, "clips": [61.0]}, {"words": [[0, 1, "x"]] * 300}),
            ("Redo", "The sound clips at 1:01."),
        )
        self.assertEqual(
            media.verdict({"duration": 200}, {**good, "gap": 15}, {"words": [[0, 1, "x"]] * 300})[0], "Usable"
        )


if __name__ == "__main__":
    unittest.main()
