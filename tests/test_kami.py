"""Kami: notes as files, drawings inside SVG, and what the assistant is given."""

import os
import unittest
from unittest import mock

import kami_ai
import kami_ink
from kami_store import DELETED, Notes, file_title, plain
from tests.util import TempDirCase

INK = {"h": 200, "strokes": [{"c": "red", "w": 3, "p": [[10, 10, 0.5], [50.5, 60, 0.8], [90, 20, 0.4]]}]}
A, B = "a" * 16, "b" * 16


class Store(TempDirCase):
    def setUp(self):
        super().setUp()
        self.n = Notes(self.tmp)

    def test_a_note_is_a_markdown_file_named_by_its_title(self):
        e = self.n.save(A, "# Zahrada: plán/2027\nkoupit semínka")
        self.assertEqual(e["path"].name, "Zahrada plán 2027.md")
        self.assertEqual(self.n.read(A)["md"], "# Zahrada: plán/2027\nkoupit semínka")
        self.n.save(A, "# Jinak\nkoupit semínka")
        self.assertEqual([p.name for p in self.tmp.glob("*.md")], ["Jinak.md"])
        self.n.save(B, "# Jinak")
        self.assertEqual(self.n.get(B)["path"].name, "Jinak 2.md")

    def test_a_change_made_elsewhere_is_never_lost(self):
        e = self.n.save(A, "# One\nmine")
        e["path"].write_text(e["path"].read_text().replace("mine", "theirs and longer"))
        self.n.save(A, "# One\nmine, more", rev=e["rev"])
        texts = [p.read_text() for p in self.tmp.glob("*.md")]
        self.assertEqual(len(texts), 2)
        self.assertTrue(any("theirs and longer" in t for t in texts))
        self.assertTrue(any("mine, more" in t for t in texts))
        self.assertEqual(len(self.n.list()), 2)

    def test_files_from_elsewhere_are_notes_and_keep_their_own_lines(self):
        p = self.tmp / "Plain.md"
        p.write_text("---\ntags: x, y\n---\nJust words\n- [ ] a thing\n")
        e = self.n.list()[0]
        self.assertEqual((e["title"], e["todos"]), ("Just words", 1))
        self.n.save(e["id"], "# Just words\nnew", rev=e["rev"])
        self.assertIn("tags: x, y", (self.tmp / "Just words.md").read_text())
        self.assertEqual(self.n.list()[0]["id"], e["id"])

    def test_copied_files_are_two_notes(self):
        e = self.n.save(A, "# One")
        (self.tmp / "One (conflicted copy).md").write_text(e["path"].read_text())
        self.assertEqual(len({x["id"] for x in self.n.list()}), 2)

    def test_moving_pinning_and_deleting_keep_the_date_and_the_pictures(self):
        self.n.save_ink("draw.svg", INK)
        e = self.n.save(A, "# One\n![](kami:draw.svg)")
        os.utime(e["path"], (1000, 1000))
        self.n.move(A, "Home")
        self.assertIn("](../.files/draw.svg)", (self.tmp / "Home/One.md").read_text())
        self.n.pin(A, True)
        self.assertEqual((self.n.get(A)["changed"], self.n.get(A)["pinned"]), (1000, True))
        self.n.delete(A)
        self.assertEqual(self.n.list(), [])
        self.assertTrue((self.tmp / DELETED / "One.md").exists())
        self.n.put_back(A)
        self.assertEqual(self.n.get(A)["folder"], "Home")
        self.assertEqual(self.n.read(A)["inks"]["draw.svg"]["strokes"][0]["c"], "red")

    def test_throwing_away_takes_only_what_nothing_else_shows(self):
        for f in ("one.svg", "both.svg"):
            self.n.save_ink(f, INK)
        self.n.save(A, "# A\n![](kami:one.svg)\n![](kami:both.svg)")
        self.n.save(B, "# B\n![](kami:both.svg)")
        gone = []
        self.n.throw_away(A, lambda p: gone.append(p.name))
        self.assertEqual(gone, [])  # only a deleted note can be thrown away
        self.n.delete(A)

        def trash(p):
            gone.append(p.name)
            p.unlink()

        self.n.throw_away(A, trash)
        self.assertEqual(sorted(gone), ["A.md", "one.svg"])

    def test_removing_a_folder_keeps_its_notes(self):
        self.n.save(A, "# One", "Work")
        self.n.remove_folder("Work")
        self.assertEqual((self.n.folders(), self.n.get(A)["folder"]), ([], ""))

    def test_find_without_accents(self):
        self.n.save(A, "# Příliš žluťoučký\nkůň")
        self.assertEqual(len(self.n.list(query="zlutoucky KUN")), 1)
        self.assertEqual(self.n.list(query="pes"), [])

    def test_names_never_lead_out_of_the_folder(self):
        for bad in ("../x.svg", "/etc/passwd", ".x.svg", "a/b.svg", ""):
            self.assertIsNone(self.n.file(bad))
        self.assertEqual(self.n.save(A, "# x", "../../out")["path"].parent.parent, self.tmp)
        self.assertEqual(file_title("..."), "New note")

    def test_todos_tick_only_the_line_that_was_shown(self):
        self.n.save(A, "# A\n- [ ] **call** Petr\n- [x] done")
        item = self.n.todos()[0]["items"][0]
        self.assertEqual(item["text"], "call Petr")
        self.assertFalse(self.n.tick(A, item["line"], "something else"))
        self.assertTrue(self.n.tick(A, item["line"], item["text"]))
        self.assertIn("- [x] **call** Petr", self.n.read(A)["md"])
        self.assertEqual(self.n.todos(), [])

    def test_words_as_a_person_reads_them(self):
        self.assertEqual(plain(r"- [ ] **a** \*b\* [c](https://d.e)"), "a *b* c")


class Drawings(unittest.TestCase):
    def test_a_drawing_comes_back_as_it_was(self):
        self.assertEqual(kami_ink.from_svg(kami_ink.to_svg(INK)), kami_ink.clean(INK))

    def test_only_drawings_get_in(self):
        d = kami_ink.clean(
            {"h": "x", "strokes": [{"c": '"/><script>', "w": 1e9, "p": [[float("nan"), 5], [1]]}, {"p": []}]}
        )
        self.assertEqual(d, {"w": 1000, "h": 320, "strokes": [{"c": "ink", "w": 80, "p": [[0, 5, 0.5]]}]})

    def test_png(self):
        self.assertTrue(kami_ink.to_png(INK).startswith(b"\x89PNG"))


class Assistant(TempDirCase):
    def test_it_has_no_tools_and_sees_drawings(self):
        n = Notes(self.tmp)
        n.save_ink("draw.svg", INK)
        with (
            mock.patch.object(kami_ai.accounts, "pick", return_value={}),
            mock.patch.object(kami_ai.accounts, "kind", return_value="claude"),
            mock.patch.object(kami_ai.accounts, "env", return_value={}),
            mock.patch.object(kami_ai.subprocess, "run") as run,
        ):
            run.return_value.stdout = (
                'noise\n{"type": "result", "structured_output": {"kind": "add", "text": "hi", "sources": ["nope"]}}\n'
            )
            out = kami_ai.ask(n, "read", "# A\n![](kami:draw.svg)")
        self.assertEqual(out, {"kind": "add", "text": "hi", "sources": []})
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertIn('"media_type": "image/png"', run.call_args.kwargs["input"])

    def test_notes_with_the_words_come_first_and_fit(self):
        def e(i, text, changed):
            return {"id": i, "text": text, "changed": changed}

        got = kami_ai.choose(
            [e("new", "x" * 50, 9), e("hit", "the fence", 1), e("huge", "fence" * 99, 5)], "Fence?", 300
        )
        self.assertEqual([x["id"] for x in got], ["hit", "new"])
