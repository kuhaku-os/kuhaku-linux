"""The breathing dots drawn over the home screen: the page's list is read safely."""

import unittest

import kuhaku_dots


class Dots(unittest.TestCase):
    def test_colors(self):
        self.assertEqual(kuhaku_dots.parse_color("rgb(255, 0, 0)"), (1.0, 0.0, 0.0, 1.0))
        self.assertEqual(kuhaku_dots.parse_color("rgba(0, 0, 255, 0.5)")[3], 0.5)
        self.assertEqual(len(kuhaku_dots.parse_color("nonsense")), 4)

    def test_bad_entries_are_dropped(self):
        dots = kuhaku_dots.clean([[1, 2, 1.5, 30, 0, "rgb(1,2,3)"], [1, 2, 0, 0, 0, ""], ["x"], None, [1, 2]])
        self.assertEqual(len(dots), 1)
        self.assertEqual(dots[0][:4], (1.0, 2.0, 1.5, 30.0))

    def test_breath_stays_in_range(self):
        values = [kuhaku_dots.breath(t / 10) for t in range(30)]
        self.assertAlmostEqual(max(values), 1.0, places=2)
        self.assertGreaterEqual(min(values), 0.15 - 1e-9)


if __name__ == "__main__":
    unittest.main()
