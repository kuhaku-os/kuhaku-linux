"""The home screen's page, used like a person would: ask, see the answer, tabs, day and night."""

import json
from datetime import datetime

from uitests.harness import ROOT, Gdk, Page, PageCase

T = datetime(2026, 11, 12, 9, 41).timestamp()  # the moment the harness freezes the clock at


def home(theme="day"):
    page = Page("index.html", "kuhaku", query=f"?theme={theme}")
    page.js(
        "setTabs("
        + json.dumps(
            {
                "tabs": [{"id": "1", "title": "", "status": "idle", "place": None}],
                "current": "1",
            }
        )
        + "); return true;"
    )
    page.wait(150)
    return page


def ask_key(page, key, **opts):
    page.js(
        f"document.getElementById('ask').dispatchEvent(new KeyboardEvent('keydown', {{key: {json.dumps(key)},"
        f" bubbles: true, cancelable: true, ...{json.dumps(opts)}}})); return true;"
    )
    page.wait(150)


class DotsStayWithTheirTabs(PageCase):
    def setUp(self):
        self.page = home()
        tabs = [
            {"id": str(i), "title": f"Conversation number {i}", "status": "running" if i in (0, 5, 11) else "idle"}
            for i in range(12)
        ]
        self.page.js(f"nativeDots = true; setTabs({json.dumps({'tabs': tabs, 'current': '5', 'agents': []})});")
        self.page.wait(700)

    def drawn(self):
        """The dots GTK is told to draw on tabs, and where the tabs' own dots are in full sight."""
        return self.page.js(
            "const b = $('jobScroll').getBoundingClientRect();"
            "const mine = [...document.querySelectorAll('.jobtab i.run')].map(d => d.getBoundingClientRect())"
            ".filter(r => r.left >= b.left + 48 && r.right <= b.right - 48).map(r => +r.x.toFixed(1));"
            "return [JSON.parse(sentDots || '[]').filter(r => r[2] === 5).map(r => r[0]), mine];"
        )

    def test_a_tab_scrolled_away_takes_its_dot_along(self):
        for left, count in ((300, 1), (99999, 1)):
            self.page.js(f"$('jobScroll').scrollLeft = {left};")
            self.page.wait(700)
            sent, seen = self.drawn()
            self.assertEqual(sent, seen)
            self.assertEqual(len(sent), count)

    def test_no_tab_dot_over_a_page(self):
        self.assertTrue(self.drawn()[0])
        self.page.js("openPage('settings');")
        self.page.wait(900)
        self.assertEqual(self.drawn()[0], [])


class SwipingTheTabs(PageCase):
    """The row of tabs scrolls sideways, also with an answer open under it (the answer took the swipe)."""

    def setUp(self):
        self.page = home()
        self.page.js(
            "showAnswer("
            + json.dumps({"question": "Long?", "answer": "A long line of an answer.\n\n" * 80})
            + "); return true;"
        )
        tabs = [{"id": str(i), "title": f"Conversation number {i}", "status": "idle"} for i in range(12)]
        self.page.js(f"setTabs({json.dumps({'tabs': tabs, 'current': '0', 'agents': []})}); return true;")
        self.page.wait(400)

    def swipe(self, dx, dy):
        """A real touchpad scroll over the tabs, through GTK, so WebKit does its own scrolling too."""
        x, y = self.page.js("const r = $('jobScroll').getBoundingClientRect(); return [r.x + 100, r.y + r.height / 2];")
        window = self.page.view.get_window()
        for _ in range(6):
            ev = Gdk.Event.new(Gdk.EventType.SCROLL)
            ev.window, ev.send_event, ev.time = window, True, Gdk.CURRENT_TIME
            ev.x, ev.y, ev.direction = x, y, Gdk.ScrollDirection.SMOOTH
            ev.delta_x, ev.delta_y = dx, dy
            ev.set_device(Gdk.Display.get_default().get_default_seat().get_pointer())
            self.page.view.event(ev)
            self.page.wait(40)
        self.page.wait(500)
        return self.page.js(
            "return [$('jobScroll').scrollLeft, ['answerChat', 'answerList', 'answerText']"
            ".map((i) => $(i).scrollTop).reduce((a, b) => a + b)];"
        )

    def test_a_sideways_swipe_shows_the_hidden_tabs(self):
        self.assertFalse(self.page.js("return $('answer').hidden;"))
        tabs, answer = self.swipe(1, 0.1)
        self.assertGreater(tabs, 50)
        self.assertEqual(answer, 0)
        self.assertLess(self.swipe(-1, 0.1)[0], tabs)

    def test_the_wheel_over_the_tabs_leaves_the_answer(self):
        tabs, answer = self.swipe(0, 1)
        self.assertGreater(tabs, 50)
        self.assertEqual(answer, 0)


class Asking(PageCase):
    def setUp(self):
        self.page = home()

    def test_the_empty_home(self):
        self.assertEqual(self.page.js("return document.getElementById('ask').placeholder.startsWith('Ask');"), True)
        self.assertLooksLike("home-day", tolerance=0.004)

    def test_kami_is_on_the_bar(self):
        self.page.click('#quick [data-launch="kami.desktop"]')
        self.assertIn({"type": "panel", "action": "launch", "id": "kami.desktop"}, self.page.messages)
        self.page.js("setWindows([{xid: '0x1', app: 'kami.desktop', name: 'Kami'}]); return 1;")
        lit = self.page.js("return [...document.querySelectorAll('#quick .on')].map((b) => b.title);")
        self.assertEqual(lit, ["Kami"], "open: its own button lights, no second one")

    def test_enter_asks_claude(self):
        self.page.type_into("#ask", "What is the weather tomorrow?")
        ask_key(self.page, "Enter")
        self.assertIn({"type": "ask", "text": "What is the weather tomorrow?"}, self.page.messages)
        self.assertEqual(self.page.js("return document.getElementById('ask').value;"), "")

    def test_shift_enter_is_a_new_line_not_a_question(self):
        self.page.type_into("#ask", "first line")
        ask_key(self.page, "Enter", shiftKey=True)
        self.assertNotIn("ask", [m.get("type") for m in self.page.messages if isinstance(m, dict)])

    def test_an_empty_line_asks_nothing(self):
        self.page.type_into("#ask", "   ")
        ask_key(self.page, "Enter")
        self.assertNotIn("ask", [m.get("type") for m in self.page.messages if isinstance(m, dict)])

    def test_up_brings_back_the_last_question(self):
        self.page.type_into("#ask", "Open Mado")
        ask_key(self.page, "Enter")
        ask_key(self.page, "ArrowUp")
        self.assertEqual(self.page.js("return document.getElementById('ask').value;"), "Open Mado")

    def test_up_never_replaces_what_is_being_written(self):
        self.page.type_into("#ask", "Open Mado")
        ask_key(self.page, "Enter")
        self.page.type_into("#ask", "A long letter,\nthis took me an hour")
        self.page.js("document.getElementById('ask').setSelectionRange(0, 0); return true;")
        ask_key(self.page, "ArrowUp")
        self.assertEqual(
            self.page.js("return document.getElementById('ask').value;"), "A long letter,\nthis took me an hour"
        )

    def test_up_brings_back_what_escape_cleared(self):
        self.page.type_into("#ask", "A long letter")
        ask_key(self.page, "Escape")
        self.assertEqual(self.page.js("return document.getElementById('ask').value;"), "")
        ask_key(self.page, "ArrowUp")
        self.assertEqual(self.page.js("return document.getElementById('ask').value;"), "A long letter")

    def test_the_line_is_there_after_an_answer_that_came_while_it_was_away(self):
        for draft, least in (("", 36), ("One line\nand another\nand a third", 100)):
            self.page.js("show('working', 'A question'); return true;")
            self.page.js(f"setAsk({json.dumps(draft)}); return true;")
            self.page.js(
                "showAnswer("
                + json.dumps(
                    {"question": "A question", "answer": "Done.", "error": False, "time": 1794500000, "tab": "1"}
                )
                + "); return true;"
            )
            self.page.wait(300)
            self.assertGreaterEqual(self.page.js("return document.getElementById('ask').offsetHeight;"), least)

    def test_a_long_message_leaves_the_answer_room_to_read(self):
        answer = " ".join(["A long answer that needs room to be read on the screen."] * 40)
        self.page.js(
            "showAnswer("
            + json.dumps({"question": "Tell me more", "answer": answer, "error": False, "time": 1794500000, "tab": "1"})
            + "); return true;"
        )
        self.page.wait(600)
        self.page.type_into("#ask", "\n".join(["And one more line of my reply."] * 30))
        self.page.wait(200)
        room = self.page.js("return document.getElementById('answerText').clientHeight;")
        self.assertGreater(room, self.page.js("return innerHeight;") * 0.25)
        before = self.page.js("return document.getElementById('answerText').scrollTop;")
        self.page.js(
            "document.querySelector('.jobtabs').parentElement.dispatchEvent("
            "new WheelEvent('wheel', {deltaY: 120, bubbles: true, cancelable: true})); return true;"
        )
        self.assertGreater(self.page.js("return document.getElementById('answerText').scrollTop;"), before)

    def test_the_answer_is_shown_plain(self):
        self.page.js(
            "showAnswer("
            + json.dumps(
                {
                    "question": "Is the backup done?",
                    "answer": "**Yes.** It finished at 7:02 and took four minutes.",
                    "error": False,
                    "time": 1794500000,
                    "tab": "1",
                }
            )
            + "); return true;"
        )
        self.page.wait(600)
        text = self.page.js("return document.body.innerText;")
        self.assertIn("Yes. It finished at 7:02", text)  # markdown that slips through is stripped
        self.assertNotIn("**", text)

    def test_the_history_button_shows_the_tab_as_a_chat(self):
        old = [
            {"question": "Is the backup done?", "answer": "Yes.", "error": False, "time": 1794500000, "tab": "1"},
            {"question": "Other tab", "answer": "Not here.", "error": False, "time": 1794500100, "tab": "2"},
            {"question": "And the photos?", "answer": "Those too.", "error": False, "time": 1794500200, "tab": "1"},
        ]
        self.page.js("setAnswers(" + json.dumps({"answers": old, "show": False}) + "); return true;")
        self.page.wait(150)
        self.assertEqual(self.page.js("return document.getElementById('histBtn').hidden;"), False)
        self.page.click("#histBtn")
        self.page.wait(300)
        chat = self.page.js("return document.getElementById('answerChat').innerText;")
        self.assertIn("Is the backup done?", chat)
        self.assertIn("Those too.", chat)
        self.assertNotIn("Not here.", chat)  # only this tab's conversation
        self.assertLess(chat.index("backup"), chat.index("photos"))  # oldest first, like a chat
        ask_key(self.page, "Escape")
        self.assertEqual(self.page.js("return document.getElementById('answerChat').hidden;"), True)
        self.assertEqual(self.page.js("return document.getElementById('answerText').hidden;"), False)

    def test_the_chat_while_claude_works_and_escape_keeps_the_work(self):
        old = [{"question": "Is the backup done?", "answer": "Yes.", "error": False, "time": 1794500000, "tab": "1"}]
        self.page.js(
            "setAnswers(" + json.dumps({"answers": old, "show": False}) + "); show('working', 'Next'); return true;"
        )
        self.page.wait(150)
        self.page.click("#peekBtn")
        self.page.wait(300)
        self.assertIn("Is the backup done?", self.page.js("return document.getElementById('answerChat').innerText;"))
        self.page.key("Escape")
        self.assertEqual(self.page.js("return [phase, document.getElementById('answer').hidden];"), ["working", True])
        self.assertNotIn("cancel", [m.get("type") for m in self.page.messages if isinstance(m, dict)])

    def test_all_answers_from_a_new_tab_while_claude_works(self):
        old = [
            {"question": "Is the backup done?", "answer": "Yes.", "error": False, "time": 1794500000, "tab": "8"},
            {"question": "And the photos?", "answer": "Those too.", "error": False, "time": 1794500100, "tab": "9"},
        ]
        self.page.js(
            "setAnswers(" + json.dumps({"answers": old, "show": False}) + "); show('working', 'Next'); return true;"
        )
        self.page.wait(150)
        self.page.click("#peekBtn")
        self.page.wait(200)
        self.assertIn("backup", self.page.js("return $('answerList').innerText;"))
        self.assertFalse(self.page.js("return $('answerList').hidden || $('answer').hidden;"))
        self.page.click("#answerList button:last-child")
        self.page.wait(200)
        seen = "return [phase, $('working').hidden, $('answer').hidden, $('answerText').innerText];"
        self.assertEqual(self.page.js(seen), ["working", False, False, "Yes."])
        self.page.click("#nextAnswer")
        self.page.wait(200)
        self.assertEqual(self.page.js(seen), ["working", False, False, "Those too."])
        self.page.key("Escape")
        self.assertEqual(self.page.js("return [phase, $('answer').hidden];"), ["working", True])
        self.assertNotIn("cancel", [m.get("type") for m in self.page.messages if isinstance(m, dict)])
        new = {"question": "Next", "answer": "Done.", "error": False, "time": 1794500200, "tab": "1"}
        self.page.js("showAnswer(" + json.dumps(new) + "); return true;")
        self.page.wait(200)
        self.assertEqual(self.page.js("return [phase, $('answerText').innerText];"), ["answer", "Done."])
        self.assertGreaterEqual(self.page.js("return $('ask').offsetHeight;"), 36)


AGENTS = [
    {"id": "", "name": "Opus 5.6", "about": "the default"},
    {"id": "model:sonnet", "name": "Sonnet 5.6", "about": "quick and capable"},
    {"id": "acct:work", "name": "Claude · Work", "about": "in your Work account"},
]


class ChoosingTheModel(PageCase):
    """The row under the line, and the red line itself, choose who answers."""

    def setUp(self):
        self.page = home()
        tab = {"id": "1", "title": "", "status": "idle", "place": None}
        old = [{"question": "Old one", "answer": "Yes.", "error": False, "time": 1794500000, "tab": "1"}]
        self.page.js(
            f"setTabs({json.dumps({'tabs': [tab], 'current': '1', 'agents': AGENTS})});"
            f"setAnswers({json.dumps({'answers': old, 'show': False})}); return true;"
        )
        self.page.wait(150)

    def closed(self):
        return self.page.js("return document.getElementById('agentMenu').hidden;")

    def test_the_red_line_opens_the_models_not_the_last_answer(self):
        self.page.click("#inputRow .line")
        self.assertEqual(self.page.js("return phase;"), "home")
        self.assertFalse(self.closed())
        self.assertLooksLike("home-models", tolerance=0.01)
        self.page.click('[data-agent="model:sonnet"]')
        self.assertIn({"type": "tab", "action": "agent", "id": "1", "agent": "model:sonnet"}, self.page.messages)
        self.assertEqual(self.page.js("return document.getElementById('agentBtn').textContent;"), "Sonnet 5.6")
        self.assertTrue(self.closed())

    def test_escape_closes_only_the_choice(self):
        self.page.type_into("#ask", "Half a thought")
        self.page.click("#agentBtn")
        self.assertFalse(self.closed())
        ask_key(self.page, "Escape")
        self.assertTrue(self.closed())
        self.assertEqual(self.page.js("return document.getElementById('ask').value;"), "Half a thought")

    def test_the_row_is_under_the_line_and_away_while_claude_works(self):
        under = "return document.getElementById('tools').getBoundingClientRect().top >= document.getElementById('ask').getBoundingClientRect().bottom;"
        self.assertTrue(self.page.js(under))
        self.page.js("show('working', 'Next'); return true;")
        self.assertTrue(
            self.page.js(
                "return document.getElementById('tools').hidden && getComputedStyle(document.getElementById('tools')).display === 'none';"
            )
        )


class Night(PageCase):
    def setUp(self):
        self.page = home("night")

    def test_night_colours(self):
        bg = self.page.js("return getComputedStyle(document.body).backgroundColor;")
        self.assertLess(max(int(x) for x in bg[4:-1].split(",")), 40, f"night is dark, not {bg}")
        self.assertLooksLike("home-night", tolerance=0.004)


WELCOME = {
    "ai": {"claude": "ready", "codex": "get", "gemini": "ready", "grok": "get", "copilot": "signin"},
    "home": "",
    "ready": [
        {"id": "private", "label": "Personal Claude", "kind": "claude"},
        {"id": "personal-gemini", "label": "Personal Gemini", "kind": "gemini"},
    ],
    "local": {"installed": False, "running": False, "models": []},
    "permission_mode": "bypassPermissions",
    "codecs": {"added": False, "running": False},
}


class FirstStart(PageCase):
    """The welcome page, for people who added Kūhaku without its installer."""

    def setUp(self):
        self.page = home()
        self.page.js("openPage('welcome'); setWelcome(" + json.dumps(WELCOME) + "); return true;")
        self.page.wait(1500)  # the page has faded in

    def text(self):
        return self.page.js("return document.getElementById('page').innerText;")

    def sent(self, key):
        return [m for m in self.page.messages if isinstance(m, dict) and m.get("key") == key]

    def test_the_choices_are_there(self):
        t = self.text()
        for words in (
            "Welcome to Kūhaku",
            "YOUR AI",
            "OpenAI",
            "Gemini",
            "Get and sign in",
            "Grok",
            "Copilot",
            "Home uses",
            "Signed in",
            "Anything, without asking",
            "patents",
            "Add them",
            "Just ask",
        ):
            self.assertIn(words, t)
        self.assertLooksLike("welcome-day", tolerance=0.004)

    def test_getting_another_ai(self):
        self.page.click("[data-wel='ai'][data-v='codex']")
        self.assertEqual(self.sent("welcome-ai")[-1]["value"], "codex")

    def test_done_closes_and_remembers(self):
        self.page.click("[data-wel='done']")
        self.assertTrue(self.sent("welcome-done"))
        self.assertEqual(self.page.js("return document.getElementById('page').hidden;"), True)


class Pictures(PageCase):
    """The file button opens Kūhaku's own picker: choose, look closer with Space, add with Enter."""

    def setUp(self):
        self.page = home()
        shots = ROOT / "uitests" / "shots"
        self.items = [
            {
                "path": f"/tmp/p{i}.png",
                "uri": (shots / "home-day.png").as_uri(),
                "name": f"Screenshot {i}.png",
                "t": T - i * 5000,
            }
            for i in range(7)
        ]
        self.page.js("document.getElementById('pic').click(); return true;")
        self.page.js(
            "setPictures("
            + json.dumps(
                {
                    "folder": "Recent",
                    "folders": ["Recent", "Downloads", "Documents", "Pictures", "Other"],
                    "items": self.items,
                }
            )
            + "); return true;"
        )
        self.page.wait(300)

    def key(self, key):
        self.page.js(
            f"window.dispatchEvent(new KeyboardEvent('keydown', {{key: {json.dumps(key)}, bubbles: true, cancelable: true}})); return true;"
        )
        self.page.wait(150)

    def test_opening_asks_for_recent_files(self):
        self.assertIn({"type": "picture", "action": "list", "folder": "Recent", "path": ""}, self.page.messages)
        self.assertEqual(self.page.js("return document.querySelectorAll('#picks .pk').length;"), 7)

    def test_choose_two_and_add(self):
        self.key("x")
        self.key("ArrowRight")
        self.key("x")
        self.assertLooksLike("pictures-day", tolerance=0.01)
        self.key("Enter")
        self.assertIn({"type": "picture", "action": "add", "paths": ["/tmp/p0.png", "/tmp/p1.png"]}, self.page.messages)
        self.assertEqual(self.page.js("return document.getElementById('picks').hidden;"), True)

    def test_space_looks_closer_and_escape_steps_back(self):
        self.key(" ")
        self.assertEqual(self.page.js("return document.getElementById('peek').hidden;"), False)
        self.key("Escape")
        self.assertEqual(self.page.js("return document.getElementById('peek').hidden;"), True)
        self.assertEqual(self.page.js("return document.getElementById('picks').hidden;"), False)
        self.key("Escape")
        self.assertEqual(self.page.js("return document.getElementById('picks').hidden;"), True)

    def test_enter_without_choosing_adds_the_one_in_view(self):
        self.key("ArrowRight")
        self.key("Enter")
        self.assertIn({"type": "picture", "action": "add", "paths": ["/tmp/p1.png"]}, self.page.messages)

    def test_other_walks_folders_in_the_same_picker(self):
        self.page.click('#picks [data-folder="Other"]')
        self.assertIn({"type": "picture", "action": "list", "folder": "Other", "path": ""}, self.page.messages)
        home_dir = {
            "folder": "Other",
            "path": "/home/someone",
            "crumbs": [{"name": "Home", "path": "/home/someone"}],
            "folders": ["Recent", "Other"],
            "items": [{"path": "/home/someone/Documents", "name": "Documents", "dir": True}, *self.items[:2]],
        }
        self.page.js("setPictures(" + json.dumps(home_dir) + "); return true;")
        self.page.wait(200)
        self.assertLooksLike("pictures-other-day", tolerance=0.01)
        self.key("Enter")
        self.assertIn(
            {"type": "picture", "action": "list", "folder": "Other", "path": "/home/someone/Documents"},
            self.page.messages,
        )
        self.assertEqual(self.page.js("return document.getElementById('picks').hidden;"), False)

    def test_space_after_clicking_a_tab_still_looks_closer(self):
        self.page.click('#picks [data-folder="Pictures"]')
        self.page.js(
            "setPictures("
            + json.dumps({"folder": "Pictures", "folders": ["Pictures"], "items": self.items})
            + "); return true;"
        )
        self.page.wait(200)
        self.key(" ")
        self.assertEqual(self.page.js("return document.getElementById('peek').hidden;"), False)
        self.key("Enter")
        self.assertIn({"type": "picture", "action": "add", "paths": ["/tmp/p0.png"]}, self.page.messages)


class NetworkCard(PageCase):
    """The Wi‑Fi mark's card: Wi‑Fi, VPN and Bluetooth as tabs, one at a time."""

    def setUp(self):
        self.page = home()
        self.page.js("openPanel('wifi'); return true;")
        for action, data in [
            (
                "wifi",
                {
                    "enabled": True,
                    "networks": [
                        {"ssid": "Office", "active": True, "signal": 80, "band": "5 GHz", "secure": True, "known": True}
                    ],
                },
            ),
            ("vpn", {"vpns": [{"id": "nm:x", "name": "Work", "on": True, "kind": "nm", "note": ""}]}),
            (
                "bt",
                {
                    "present": True,
                    "on": True,
                    "devices": [{"mac": "AA", "name": "Headphones", "paired": True, "connected": False}],
                },
            ),
        ]:
            self.page.js(f"panelData({json.dumps({'action': action, 'data': data})}); return true;")
        self.page.wait(150)

    def shown(self):
        return self.page.js("return document.getElementById('panel').innerText;")

    def test_one_tab_at_a_time(self):
        self.assertEqual(
            self.page.js("return [...document.querySelectorAll('.ntab')].map(t => t.textContent);"),
            ["Wi‑Fi", "VPN", "Bluetooth", "Safety"],
        )
        self.assertIn("Office", self.shown())
        self.assertNotIn("Headphones", self.shown())
        self.page.click('.ntab[data-v="bt"]')
        self.assertIn("Headphones", self.shown())
        self.assertNotIn("Office", self.shown())
        self.page.click('.ntab[data-v="vpn"]')
        self.assertIn("Work", self.shown())

    def test_safety_shows_what_to_know_and_the_ai(self):
        rep = {"at": 9e9, "level": "warn", "headline": "Worth a look", "network": "Office", "watch": False, "ai_on": True,
               "ai": {"verdict": "Mostly fine.", "advice": ["Hide Bluetooth."]},
               "findings": [{"id": "bt-visible", "level": "warn", "title": "Visible to everyone nearby", "detail": "x"},
                            {"id": "tls-ok", "level": "ok", "title": "Secure websites check out", "detail": ""}]}  # fmt: skip
        self.page.js(f"panelData({{action: 'safety', data: {json.dumps(rep)}}}); return true;")
        self.page.click('.ntab[data-v="safety"]')
        shown = self.shown()
        for words in ("Worth a look", "Mostly fine.", "Hide Bluetooth.", "Visible to everyone nearby", "Turn it on"):
            self.assertIn(words, shown)
        self.assertTrue(self.page.js("return !!document.querySelector('.ntab[data-v=\"safety\"] .cdot');"))

    def test_the_speed_is_shown_and_measured_when_asked(self):
        self.page.click('[data-act="speed-test"]')
        self.assertIn("Measuring", self.shown())
        self.assertIn({"type": "panel", "action": "speed", "how": "test"}, self.page.messages)
        got = {"networks": [{"name": "Office", "down": 72.9, "up": 9.04, "ms": 28}], "failed": False, "tested": True}
        self.page.js(f"panelData({{action: 'speed', data: {json.dumps(got)}}}); return true;")
        self.assertIn("73 Mbit/s down · 9.0 up · 28 ms", self.shown())
        got = {"networks": [], "failed": True, "tested": True}
        self.page.js(f"panelData({{action: 'speed', data: {json.dumps(got)}}}); return true;")
        self.assertIn("could not be measured", self.shown())

    def test_the_vpn_is_named_on_the_connections_mark(self):
        self.page.js("closePanel(); setStatus({wifi: 'on', signal: 80, vpn: {name: 'Work', app: ''}}); return true;")
        self.assertIn("VPN Work", self.page.js("return document.getElementById('wifiBtn').title;"))


class AccountMark(PageCase):
    def test_the_mark_follows_who_answers(self):
        self.page = home()
        rows = [
            {"id": "private", "kind": "claude", "name": "Private", "label": "Claude · Private", "signedIn": True},
            {"id": "work", "kind": "claude", "name": "Work", "label": "Claude · Work", "signedIn": False},
            {"id": "gem", "kind": "gemini", "name": "Personal", "label": "Gemini · Personal", "signedIn": True},
        ]

        def status(i):
            r = [dict(x, on=j == i) for j, x in enumerate(rows)]
            return json.dumps(dict(r[i], many=True, list=r))

        mark = "return document.getElementById('acctMark').innerHTML;"
        self.page.js(f"setAccount({status(0)}); return true;")
        self.assertIn("M4 12l8-8 8 8", self.page.js(mark))  # the house
        self.page.js(f"setAccount({status(1)}); return true;")
        self.assertIn("M4 8h16", self.page.js(mark))  # the desk
        self.page.js(f"setAccount({status(2)}); return true;")
        self.assertIn('class="logo"', self.page.js(mark))  # Gemini's own mark
        # A click lists them all; one not signed in says so, and choosing it signs in.
        self.page.click("#acctBtn")
        listed = self.page.js("return [...document.querySelectorAll('[data-acct]')].map((r) => r.textContent);")
        self.assertEqual(len(listed), 3)
        self.assertIn("Sign in", listed[1])
        self.page.click('[data-acct="work"]')
        self.assertIn({"type": "panel", "action": "account-pick", "id": "work"}, self.page.messages)

    def test_resting_on_it_shows_how_much_is_used(self):
        self.page = home()
        use = {"session": {"percent": 37, "resets": "2026-11-12T10:41:00Z"}, "week": {"percent": 88, "resets": None}}
        old = {"session": {"percent": 100, "resets": "2026-11-12T01:00:00Z"}}
        rows = [
            {"id": "a", "kind": "codex", "name": "Acme", "label": "Acme OpenAI", "mark": "flag", "usage": use},
            {"id": "b", "kind": "codex", "name": "Work", "label": "Work OpenAI", "mark": "work", "usage": old},
        ]
        rows = [dict(r, signedIn=True, tells=True, on=r["id"] == "a") for r in rows]
        self.page.js(f"setAccount({json.dumps(dict(rows[0], many=True, list=rows))}); return true;")
        # Two accounts of one company: the set's own mark stands beside the company's.
        self.assertIn("M6 4v16", self.page.js("return document.getElementById('acctMark').innerHTML;"))
        self.page.js("document.getElementById('acctBtn').dispatchEvent(new MouseEvent('mouseenter')); return true;")
        self.page.wait(400)
        peek = self.page.js("const p = document.getElementById('acctPeek'); return p.hidden ? '' : p.textContent;")
        self.assertIn("Session", peek)
        self.assertIn("88%", peek)
        self.assertIn({"type": "panel", "action": "usage"}, self.page.messages)
        # Every window of the plan stays on one line, the longest name with the longest time too.
        long = {"week": {"percent": 100, "resets": None}, "sonnet": {"percent": 100, "resets": "2026-11-14T12:59:00Z"}}
        rows[0]["usage"] = long
        self.page.js(f"setAccount({json.dumps(dict(rows[0], many=True, list=rows))}); return true;")
        fits = "const w = [...document.querySelectorAll('#acctPeek .usew')]; return w.length === 2 && w.every((x) => "
        self.assertTrue(self.page.js(fits + "x.scrollWidth <= x.clientWidth && x.offsetHeight === 18);"))
        rows[0]["usage"] = use
        self.page.js(f"setAccount({json.dumps(dict(rows[0], many=True, list=rows))}); return true;")
        self.page.click("#acctBtn")
        self.assertTrue(self.page.js("return document.getElementById('acctPeek').hidden;"))
        listed = self.page.js("return [...document.querySelectorAll('[data-acct]')].map((r) => r.textContent);")
        self.assertIn("Session 37% · Week 88%", listed[0])
        self.assertIn("Session 0%", listed[1])  # its reset time has passed: empty again


FINGER = """
const c = document.querySelector('#drawing canvas'), r = c.getBoundingClientRect();
const ev = (kind, pts) => { const e = new Event(kind, {bubbles: true, cancelable: true});
  e.targetTouches = pts.map(([x, y]) => ({clientX: r.x + x, clientY: r.y + y})); c.dispatchEvent(e); };
const line = (pts) => { ev('touchstart', [pts[0]]); pts.slice(1).forEach((p) => ev('touchmove', [p])); ev('touchend', []); };
"""


class DrawingForClaude(PageCase):
    """The pen beside the line: draw, add, ask."""

    def setUp(self):
        self.page = home()
        self.page.click("#draw")

    def draw(self, theme="day"):
        self.page.js(
            FINGER
            + "line([[300, 200], [600, 200], [600, 420], [300, 420], [300, 200]]);"
            + "document.querySelector('[data-pen=red]').click();"
            + "line([[700, 310], [800, 310], [900, 310]]); return 1;"
        )

    def key(self, key, **opts):
        self.page.key(key, **opts)

    def added(self):
        return [m for m in self.page.messages if isinstance(m, dict) and m.get("action") == "add"]

    def value(self):
        return self.page.js("return document.getElementById('ask').value;")

    def test_draw_add_and_ask(self):
        self.assertIn({"type": "drawing", "action": "open"}, self.page.messages)
        self.assertTrue(self.page.js("return document.querySelector('#drawing [data-done]').disabled;"))
        self.draw()
        self.assertEqual(self.page.js("return sketch.ink.data.strokes.map((s) => s.c);"), ["ink", "red"])
        self.assertLooksLike("draw-day", tolerance=0.01)
        self.page.click("#drawing [data-done]")
        self.assertTrue(self.added()[0]["png"].startswith("data:image/png;base64,"))
        self.page.js("drawingAdded({file: '~/Pictures/ForClaude/Drawing 1.png'}); return 1;")
        self.assertEqual(self.value(), "Picture: ~/Pictures/ForClaude/Drawing 1.png\n")
        self.assertTrue(self.page.js("return document.getElementById('drawing').hidden;"))
        self.assertEqual(self.page.js("return document.activeElement.id;"), "ask")
        # Opened again before it is sent, the same drawing goes on, and takes its own place in the line.
        self.page.click("#draw")
        self.assertEqual(self.page.js("return sketch.ink.data.strokes.length;"), 2)
        self.key("Enter")
        self.page.js("drawingAdded({file: '~/Pictures/ForClaude/Drawing 2.png'}); return 1;")
        self.assertEqual(self.value(), "Picture: ~/Pictures/ForClaude/Drawing 2.png\n")
        # Once it is sent, the next one starts on an empty sheet.
        self.page.js("setAsk(''); return 1;")
        self.page.click("#draw")
        self.assertEqual(self.page.js("return sketch.ink.data.strokes.length;"), 0)

    def test_keys_belong_to_the_sheet(self):
        self.draw()
        self.key("z", ctrlKey=True)
        self.assertEqual(self.page.js("return sketch.ink.data.strokes.length;"), 1)
        self.key("z", ctrlKey=True, shiftKey=True)
        self.assertEqual(self.page.js("return sketch.ink.data.strokes.length;"), 2)
        self.page.click("#drawing [data-clear]")
        self.assertEqual(self.page.js("return sketch.ink.data.strokes.length;"), 0)
        self.page.click("#drawing [data-undo]")
        self.key("t", ctrlKey=True)
        self.assertNotIn("tab", [m.get("type") for m in self.page.messages if isinstance(m, dict)])
        self.key("Escape")
        self.assertIn({"type": "drawing", "action": "close"}, self.page.messages)
        self.assertTrue(self.page.js("return document.getElementById('drawing').hidden;"))
        self.key("d", ctrlKey=True)
        self.assertEqual(self.page.js("return sketch.ink.data.strokes.length;"), 2, "closing loses nothing")

    def test_at_night_the_picture_is_still_ink_on_white(self):
        self.page = home("night")
        self.page.click("#draw")
        self.draw()
        self.assertLooksLike("draw-night", tolerance=0.01)
        ink = self.page.js(
            "const cx = HTMLCanvasElement.prototype.getContext, seen = []; HTMLCanvasElement.prototype.toDataURL = function () {"
            " const d = cx.call(this, '2d').getImageData(0, 0, this.width, this.height).data; let dark = 0;"
            " for (let i = 0; i < d.length; i += 4) if (d[i] < 60) dark++; seen.push(d[0], dark, this.width / this.height); return ''; };"
            " sheetPicture(); return seen;"
        )
        self.assertEqual(ink[0], 255)
        self.assertGreater(ink[1], 1000)
        self.assertGreater(ink[2], 1.5, "cut to what was drawn")


class About(PageCase):
    def test_a_fault_is_reported_from_about(self):
        self.page = home()
        self.page.js(
            "openPage('settings', 'about'); panelData({ action: 'prefs', data: { about: { system: 'Debian' } } }); return true;"
        )
        self.page.wait(100)
        self.page.click("[data-pref-btn=report]")
        self.assertIn({"type": "panel", "action": "pref", "key": "report", "value": 1}, self.page.messages)
        self.assertEqual(self.page.js("return document.querySelector('[data-pref-btn=report]').textContent;"), "Report")

    def test_early_versions_are_a_switch_where_the_system_has_them(self):
        self.page = home()
        show = "openPage('settings', 'updates'); panelData({ action: 'prefs', data: { updates: { early: %s } } }); return true;"
        self.page.js(show % "null")
        self.page.wait(100)
        self.assertFalse(self.page.js("return !!document.querySelector('[data-switch=early]');"))
        self.page.js(show % "false")
        self.page.wait(100)
        self.page.click("[data-switch=early]")
        self.assertIn({"type": "panel", "action": "pref", "key": "early", "value": "1"}, self.page.messages)
