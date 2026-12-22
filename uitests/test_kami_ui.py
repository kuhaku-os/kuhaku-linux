"""Kami's page: Markdown there and back, and drawing with a finger."""

import json

from uitests.harness import Page, PageCase

NOTE = {
    "id": "a" * 16, "folder": "", "deleted": False, "title": "Garden", "pinned": False, "rev": "1", "changed": 1794472000,
    "snippet": "", "ink": False, "todos": 1, "inks": {"d.svg": {"w": 1000, "h": 200, "strokes": [{"c": "ink", "w": 4, "p": [[100, 40, 0.5], [300, 150, 0.6], [500, 60, 0.5]]}]}},
}  # fmt: skip
MD = [
    "# Garden", "words **bold** and *slanted* and ~~gone~~ and `a*b`", "", "**a *b***", "- one", "  - deeper", "1. first", "2. second",
    "- [ ] call Petr", "- [x] done", "> said", "## Money", "### Small", "---", "```py", "x = 1", "", "  y = 2", "```",
    "see https://kuhaku.space, or [here](https://a.b/c)", r"\# not a heading", r"2\. not a number", r"5 \* 3 \* 2", "![](kami:d.svg)", "a_b_c [x] end",
]  # fmt: skip

FINGER = """
const c = document.querySelector('canvas'), r = c.getBoundingClientRect();
const ev = (type, pts) => { const e = new Event(type, {bubbles: true, cancelable: true});
  e.targetTouches = pts.map(([x, y]) => ({clientX: r.left + x, clientY: r.top + y})); c.dispatchEvent(e); return e.defaultPrevented; };
"""


class KamiPage(PageCase):
    def setUp(self):
        self.page = Page("kami/kami.html", "kami")

    def open(self, md):
        self.page.js(
            f"setList({json.dumps({'place': 'all', 'query': '', 'folders': ['Home'], 'notes': [NOTE], 'todo': 1, 'deleted': 0})});"
            f"showNote({json.dumps({**NOTE, 'md': md})}); return true;"
        )
        self.page.wait(150)

    def test_markdown_there_and_back(self):
        self.open("\n".join(MD))
        self.assertEqual(self.page.js("return markdown();").split("\n"), MD)
        self.assertFalse(self.page.js("return dirty;"), "opening a note changes nothing")
        self.assertLooksLike("kami-note")

    def test_a_note_starts_top_left_however_wide_the_window(self):
        """It once floated in a narrow column in the middle of a wide screen, the drawing with it."""
        for width in (1280, 1900):
            self.page.view.set_size_request(width, 1000)
            self.open("# \n![](kami:d.svg)\nwords")
            self.page.wait(200)
            self.assertEqual(self.page.js("return innerWidth;"), width)
            at = self.page.js(
                "const x = (s) => document.querySelector(s).getBoundingClientRect(), p = x('#paper > [data-k=p]');"
                "return {mark: x('#sideBtn path').left, title: x('[data-k=title]').left, words: p.left, long: p.width,"
                " gap: x('[data-k=title]').top - x('#bar').bottom, fig: x('.fig').right, end: x('#scroll').right,"
                " name: getComputedStyle(document.querySelector('[data-k=title]'), '::before').content,"
                " over: document.querySelector('#scroll').scrollHeight - document.querySelector('#scroll').clientHeight};"
            )
            self.assertAlmostEqual(at["title"], at["mark"], delta=2)
            self.assertAlmostEqual(at["words"], at["mark"], delta=2)
            self.assertLess(at["gap"], 30)
            self.assertLessEqual(at["long"], 760)
            self.assertLess(at["end"] - at["fig"], 60, "a drawing has the whole width")
            self.assertIn("New note", at["name"], "a note without a title says so")
            if at["fig"] < 1200:
                self.assertLessEqual(at["over"], 0, "a short note does not scroll")

    def test_the_bar_is_three_words_and_more_holds_the_rest(self):
        self.open("# Garden\nwords")
        words = (
            "return [...document.querySelectorAll('%s')].filter(b => b.offsetWidth).map(b => b.firstChild.textContent);"
        )
        self.assertEqual(self.page.js(words % "#bar .words button"), ["Draw", "Ask", "More"])
        self.page.click("[data-menu=more]")
        more = self.page.js(words % "#menu button")
        self.assertEqual(more, ["To do", "Picture", "Style", "Take out", "Pin to the top", "Move to Home", "Delete"])
        for name, has in (("Style", "Heading"), ("Take out", "Save as PDF")):
            self.page.js(
                f"[...document.querySelectorAll('#menu button')].find(b => b.firstChild.textContent === '{name}').click();"
            )
            self.assertIn(has, self.page.js(words % "#menu button"))
            self.page.click("[data-menu=more]")  # closed
            self.page.click("[data-menu=more]")
        self.page.click("#menu button")
        self.assertIn("- [ ] ", self.page.js("return markdown();"))

    def test_the_list_is_part_of_the_page_and_one_mark_opens_and_closes_it(self):
        """It was a column always there, then a sheet floating over the words. It is neither."""
        other = {**NOTE, "id": "b" * 16, "title": "Trip"}
        two = {"place": "all", "query": "", "folders": ["Home"], "notes": [NOTE, other], "todo": 1, "deleted": 0}
        self.open("# Garden\nwords")
        self.page.js(f"setList({json.dumps(two)}); return 1;")
        hidden = "return document.querySelector('#side').hidden;"
        left = "return document.querySelector('[data-k=title]').getBoundingClientRect().left;"
        mark = "return document.querySelector('#sideBtn').getBoundingClientRect().left;"
        self.assertTrue(self.page.js(hidden), "at rest there is only paper")
        rest, at = self.page.js(left), self.page.js(mark)
        self.page.click("#sideBtn")
        self.assertFalse(self.page.js(hidden))
        side = self.page.js(
            "const s = document.querySelector('#side'), c = getComputedStyle(s);"
            "return {right: s.getBoundingClientRect().right, shadow: c.boxShadow, ground: c.backgroundColor};"
        )
        self.assertGreaterEqual(self.page.js(left), side["right"], "the words make room, nothing covers them")
        self.assertEqual((side["shadow"], side["ground"]), ("none", "rgba(0, 0, 0, 0)"), "the same paper")
        self.assertEqual(self.page.js(mark), at, "the mark that closes it is where it was")
        self.assertEqual(
            self.page.js("return [...document.querySelectorAll('#list button')].map(b => b.innerText);"),
            ["Garden", "Trip"],
        )
        self.assertLooksLike("kami-list")
        self.page.click("[data-where]")
        self.assertEqual(
            self.page.js("return [...document.querySelectorAll('#menu button')].map(b => b.innerText);"),
            ["Home", "New folder"],
        )
        self.page.key("Escape")
        self.page.click("#paper", kind="pointerdown")
        self.page.click(f"[data-id='{other['id']}']")
        self.assertEqual(self.page.messages[-1], {"type": "open", "id": other["id"]})
        self.page.click("#newBtn")
        self.page.key("Escape")
        self.assertFalse(self.page.js(hidden), "writing and choosing leave it open")
        self.page.click("#sideBtn")
        self.assertTrue(self.page.js(hidden), "the same mark closes it")
        self.assertEqual(self.page.js(left), rest)
        self.page.key("f", ctrlKey=True)
        self.assertEqual(self.page.js("return document.activeElement.id;"), "find")
        self.page.key("Escape")
        self.assertTrue(self.page.js(hidden), "Escape in the list closes it")

    def test_a_click_on_the_bar_leaves_no_ring(self):
        self.open("# Garden\nwords")
        self.assertTrue(
            self.page.js(
                "return [...document.querySelectorAll('#bar button')].every(b =>"
                " !b.dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true})));"
            )
        )

    def test_a_narrow_window_shows_the_list_or_the_note(self):
        self.page.close()
        self.page = Page("kami/kami.html", "kami")
        self.page.win.set_default_size(480, 800)
        self.page.win.resize(480, 800)
        self.page.wait(300)
        self.open("# Garden\nwords")
        if self.page.js("return innerWidth;") > 560:
            self.skipTest("the off-screen window did not get narrow")
        self.page.click("#sideBtn")
        self.assertEqual(
            self.page.js("return getComputedStyle(document.querySelector('#scroll')).visibility;"), "hidden"
        )
        self.page.click("#list [data-id]")
        self.assertTrue(self.page.js("return document.querySelector('#side').hidden;"))

    def test_after_a_note_goes_the_next_one_is_there(self):
        other = {**NOTE, "id": "b" * 16, "title": "Trip"}
        one = {"place": "all", "query": "", "folders": [], "notes": [other], "todo": 0, "deleted": 1}
        self.open("# Garden\nwords")
        self.page.js("remove(note); return 1;")
        self.page.js(f"setList({json.dumps({**one, 'notes': [NOTE, other]})}); return 1;")  # told before it went
        self.assertEqual(self.page.messages[-1], {"type": "open", "id": other["id"]})
        self.page.js(f"showNote({json.dumps({**other, 'md': '# Trip'})}); remove(note); return 1;")
        self.page.js(f"setList({json.dumps({**one, 'notes': []})}); return 1;")
        self.assertTrue(self.page.js("return view === 'note' && note.fresh;"), "none left: an empty page")

    def test_a_finger_draws_two_scroll(self):
        self.open("# Garden\n![](kami:d.svg)")
        self.assertFalse(
            self.page.js(FINGER + "return ev('touchstart', [[50, 50]]);"), "a closed drawing lets a finger scroll"
        )
        self.page.click("canvas")
        self.assertTrue(self.page.js("return !!document.querySelector('.fig.live');"))
        self.assertTrue(self.page.js(FINGER + "return ev('touchstart', [[50, 50]]);"))
        self.page.js(
            FINGER + "ev('touchmove', [[80, 70]]); ev('touchmove', [[120, 60]]); ev('touchend', []); return 1;"
        )
        self.assertEqual(self.page.js("return inks['d.svg'].strokes.length;"), 2)
        self.page.js(
            FINGER
            + "ev('touchstart', [[50, 50]]); ev('touchstart', [[50, 50], [90, 50]]); ev('touchmove', [[50, 30], [90, 30]]); ev('touchend', []); return 1;"
        )
        self.assertEqual(self.page.js("return inks['d.svg'].strokes.length;"), 2, "two fingers never draw")
        self.page.js("undo(); return 1;")
        self.assertEqual(self.page.js("return inks['d.svg'].strokes.length;"), 1)
        self.page.js("redo(); return 1;")
        self.page.js(
            "document.querySelector('[data-rub]').click(); "
            + FINGER
            + "ev('touchstart', [[80, 70]]); ev('touchend', []); document.querySelector('[data-rub]').click(); return 1;"
        )
        self.assertEqual(self.page.js("return inks['d.svg'].strokes.length;"), 1)
        self.page.wait(700)
        saves = [m for m in self.page.messages if m["type"] == "save"]
        self.assertEqual(len(saves[-1]["inks"]["d.svg"]["strokes"]), 1)

    def test_the_card_never_loses_a_drawing(self):
        self.open("# Garden\nsome wrds\n![](kami:d.svg)")
        self.page.js("openAsk(); ask('tidy'); return 1;")
        self.assertEqual(self.page.messages[-1]["request"], "tidy")
        self.page.js("answer({n: 1, kind: 'replace', text: '# Garden\\nsome words', sources: []}); return 1;")
        self.assertLooksLike("kami-card")
        self.page.click("#cardDo button")
        self.assertEqual(self.page.js("return markdown();"), "# Garden\nsome words\n![](kami:d.svg)")
        self.page.js("undo(); return 1;")
        self.assertEqual(self.page.js("return markdown();"), "# Garden\nsome wrds\n![](kami:d.svg)")

    def test_one_save_at_a_time(self):
        self.open("# Garden")
        self.page.js("dirty = true; flush(); dirty = true; flush(); return 1;")
        self.assertEqual(len([m for m in self.page.messages if m["type"] == "save"]), 1)
        self.page.js(f"saved({json.dumps(NOTE)}); return 1;")
        self.page.wait(300)
        self.assertEqual(len([m for m in self.page.messages if m["type"] == "save"]), 2)
