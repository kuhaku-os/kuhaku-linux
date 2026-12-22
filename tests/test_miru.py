"""miru.py helpers: sizes, natural sort, kinds of file, USB drives from lsblk, meshes, and the
file operations of the Miru class (run on a bare instance: no window is ever made)."""

import json
import shutil
import struct
import subprocess
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import miru
import miru_files
from tests.util import TempDirCase, fake_completed


class HumanSize(unittest.TestCase):
    def test_units(self):
        cases = [
            (0, "0 bytes"),
            (999, "999 bytes"),
            (1000, "1.0 KB"),
            (1500, "1.5 KB"),
            (999_999, "1000.0 KB"),
            (1_000_000, "1.0 MB"),
            (2_500_000_000, "2.5 GB"),
            (3e12, "3.0 TB"),
            (5e15, "5000.0 TB"),
        ]
        for n, want in cases:
            with self.subTest(n=n):
                self.assertEqual(miru_files.human_size(n), want)


class Natural(unittest.TestCase):
    def test_numbers_sort_by_value(self):
        names = ["file10.txt", "File2.txt", "file1.txt", "a", "B"]
        self.assertEqual(sorted(names, key=miru_files.natural), ["a", "B", "file1.txt", "File2.txt", "file10.txt"])
        # Names starting with a digit and with a letter compare without a TypeError.
        self.assertEqual(sorted(["b", "10", "2", "a1"], key=miru_files.natural), ["2", "10", "a1", "b"])
        self.assertLess(miru_files.natural("IMG_9.jpg"), miru_files.natural("IMG_10.jpg"))
        self.assertEqual(miru_files.natural("Abc"), miru_files.natural("aBC"))


class KindOf(TempDirCase):
    def test_by_mime(self):
        f = self.tmp / "x"
        f.write_bytes(b"\0\1")
        for mime, kind in [
            ("image/png", "image"),
            ("video/mp4", "video"),
            ("audio/ogg", "audio"),
            ("application/pdf", "pdf"),
            ("text/plain", "text"),
            ("application/json", "text"),
            ("application/x-shellscript", "text"),
            ("application/octet-stream", "other"),
        ]:
            with self.subTest(mime=mime):
                self.assertEqual(miru_files.kind_of(f, mime), kind)

    def test_sniffs_unknown_files(self):
        text = self.tmp / "notes"
        text.write_text("plain words, ünïcode too\n")
        binary = self.tmp / "blob"
        binary.write_bytes(b"abc\0def")
        latin = self.tmp / "latin"
        latin.write_bytes("caf\xe9".encode("latin-1"))
        empty = self.tmp / "empty"
        empty.write_bytes(b"")
        self.assertEqual(miru_files.kind_of(text, "application/octet-stream"), "text")
        self.assertEqual(miru_files.kind_of(binary, "application/octet-stream"), "other")
        self.assertEqual(miru_files.kind_of(latin, "application/octet-stream"), "other")
        self.assertEqual(miru_files.kind_of(empty, "application/octet-stream"), "other")
        self.assertEqual(miru_files.kind_of(self.tmp / "missing", "application/octet-stream"), "other")

    def test_mime_of_real_files(self):
        f = self.tmp / "page.html"
        f.write_text("<html><body>hi</body></html>")
        mime, desc = miru_files.mime_of(f)
        self.assertEqual(mime, "text/html")
        self.assertTrue(desc)


LSBLK = {
    "blockdevices": [
        {
            "name": "/dev/nvme0n1",
            "rm": False,
            "hotplug": False,
            "type": "disk",
            "fstype": None,
            "size": 512e9,
            "tran": "nvme",
            "rota": False,
            "model": "Internal",
            "children": [
                {
                    "name": "/dev/nvme0n1p1",
                    "rm": False,
                    "hotplug": False,
                    "type": "part",
                    "fstype": "vfat",
                    "mountpoint": "/boot/efi",
                    "size": 5e8,
                }
            ],
        },
        {
            "name": "/dev/sda",
            "rm": True,
            "hotplug": True,
            "type": "disk",
            "fstype": None,
            "size": 32e9,
            "tran": "usb",
            "rota": False,
            "model": "Flash",
            "children": [
                {
                    "name": "/dev/sda1",
                    "label": "STICK",
                    "rm": True,
                    "hotplug": True,
                    "type": "part",
                    "fstype": "exfat",
                    "mountpoint": None,
                    "size": 32e9,
                    "tran": None,
                    "rota": None,
                },
                {"name": "/dev/sda2", "rm": True, "type": "part", "fstype": "swap", "size": 1e9},
            ],
        },
        {
            "name": "/dev/sdb",
            "rm": False,
            "hotplug": True,
            "type": "disk",
            "fstype": None,
            "size": 2e12,
            "tran": "usb",
            "rota": True,
            "model": "Backup",
            "children": [
                {"name": "/dev/sdb1", "type": "part", "fstype": "ext4", "mountpoint": "MOUNTED", "size": 2e12}
            ],
        },
        {
            "name": "/dev/sdc",
            "rm": False,
            "hotplug": True,
            "type": "disk",
            "fstype": None,
            "size": 1e12,
            "tran": "usb",
            "rota": False,
            "model": "Portable",
            "children": [{"name": "/dev/sdc1", "type": "part", "fstype": "ntfs", "size": 1e12}],
        },
        {
            "name": "/dev/mmcblk0",
            "rm": True,
            "type": "disk",
            "fstype": None,
            "size": 64e9,
            "tran": None,
            "children": [{"name": "/dev/mmcblk0p1", "type": "part", "fstype": "vfat", "size": 64e9}],
        },
        {
            "name": "/dev/sdd",
            "rm": True,
            "hotplug": True,
            "type": "disk",
            "fstype": "vfat",
            "size": 8e9,
            "tran": "usb",
            "rota": False,
            "label": None,
        },
    ]
}


class UsbDrives(TempDirCase):
    def drives(self, payload):
        out = payload if isinstance(payload, str) else json.dumps(LSBLK).replace("MOUNTED", str(self.tmp))
        with mock.patch.object(miru_files.subprocess, "run", return_value=fake_completed(out)) as run:
            found = miru_files.usb_drives()
        self.assertEqual(run.call_args.args[0][:2], ["lsblk", "-J"])
        return found

    def test_removable_only(self):
        found = {d["dev"]: d for d in self.drives(None)}
        self.assertEqual(sorted(found), ["/dev/mmcblk0p1", "/dev/sda1", "/dev/sdb1", "/dev/sdc1", "/dev/sdd"])

    def test_unmounted_stick(self):
        d = {d["dev"]: d for d in self.drives(None)}["/dev/sda1"]
        self.assertEqual(d["name"], "STICK")
        self.assertEqual(d["drive"], "stick")
        self.assertEqual(d["path"], "mount:/dev/sda1")
        self.assertTrue(d["mount"])
        self.assertEqual(d["what"], "USB stick · 32 GB")

    def test_mounted_hard_drive_reports_use(self):
        d = {d["dev"]: d for d in self.drives(None)}["/dev/sdb1"]
        self.assertEqual(d["drive"], "hdd")
        self.assertEqual(d["name"], "Hard drive 2.0 TB")
        self.assertEqual(d["path"], str(self.tmp))
        self.assertTrue(d["eject"])
        self.assertIn("free of", d["what"])
        self.assertTrue(0 <= d["used"] <= 1)

    def test_kinds(self):
        d = {d["dev"]: d for d in self.drives(None)}
        self.assertEqual(d["/dev/sdc1"]["drive"], "ssd")  # big, USB, not spinning
        self.assertEqual(d["/dev/mmcblk0p1"]["drive"], "sd")
        self.assertEqual(d["/dev/mmcblk0p1"]["name"], "SD card 64 GB")
        self.assertEqual(d["/dev/sdd"]["drive"], "stick")  # a whole-disk filesystem
        self.assertEqual(d["/dev/sdd"]["what"], "USB stick · 8 GB")

    def test_bad_output(self):
        self.assertEqual(self.drives("not json"), [])
        self.assertEqual(self.drives("{}"), [])
        with mock.patch.object(miru_files.subprocess, "run", side_effect=FileNotFoundError("lsblk")):
            self.assertEqual(miru_files.usb_drives(), [])


class PdfPages(unittest.TestCase):
    def test_parse(self):
        out = "Title: x\nPages:          12\nPage size:      612 x 792 pts (letter)\n"
        with mock.patch.object(miru_files.subprocess, "run", return_value=fake_completed(out)):
            pages, ratio = miru_files.pdf_pages("/x.pdf")
        self.assertEqual(pages, 12)
        self.assertAlmostEqual(ratio, 792 / 612)
        with mock.patch.object(miru_files.subprocess, "run", return_value=fake_completed("")):
            self.assertEqual(miru_files.pdf_pages("/x.pdf"), (0, 1.414))
        with mock.patch.object(miru_files.subprocess, "run", side_effect=OSError):
            self.assertEqual(miru_files.pdf_pages("/x.pdf"), (0, 1.414))


class Mesh(TempDirCase):
    TRI = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]

    def test_binary_stl(self):
        f = self.tmp / "a.stl"
        rec = struct.pack("<3f", 0, 0, 1) + b"".join(struct.pack("<3f", *v) for v in self.TRI) + b"\0\0"
        f.write_bytes(b"\0" * 80 + struct.pack("<I", 2) + rec * 2)
        out = miru_files.load_mesh(f)
        self.assertEqual(out.shape, (18,))
        self.assertEqual(list(out[:9]), [0, 0, 0, 1, 0, 0, 0, 1, 0])

    def test_ascii_stl(self):
        f = self.tmp / "a.STL"
        f.write_text(
            "solid x\nfacet normal 0 0 1\nouter loop\n"
            + "".join(f"vertex {x} {y} {z}\n" for x, y, z in self.TRI)
            + "endloop\nendfacet\nendsolid\n"
        )
        self.assertEqual(list(miru_files.load_mesh(f)), [0, 0, 0, 1, 0, 0, 0, 1, 0])

    def test_obj_quads_and_negative_indices(self):
        f = self.tmp / "a.obj"
        f.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1/1 2/2 3/3 4/4\nf -4 -3 -2\n")
        out = miru_files.load_mesh(f)
        self.assertEqual(out.shape, (27,))  # a quad is two triangles, plus one more
        self.assertEqual(list(out[9:18]), [0, 0, 0, 1, 1, 0, 0, 1, 0])

    def test_3mf_with_transform(self):
        f = self.tmp / "a.3mf"
        model = (
            '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
            '<object id="1"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>'
            '<vertex x="0" y="1" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles>'
            '</mesh></object></resources><build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 10 0 5"/>'
            '</build></model>'
        )
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("3D/3dmodel.model", model)
        self.assertEqual(list(miru_files.load_mesh(f)), [10, 0, 5, 11, 0, 5, 10, 1, 5])


class FileOps(TempDirCase):
    """Miru's own file operations on a bare instance (no window, no web view)."""

    def setUp(self):
        super().setUp()
        self.m = object.__new__(miru.Miru)
        self.m.js = mock.Mock()
        self.m.browse = mock.Mock()
        self.m.folder = self.tmp
        p = mock.patch.object(miru.kumo, "nudge")
        self.nudge = p.start()
        self.addCleanup(p.stop)

    def test_unique(self):
        self.assertEqual(self.m.unique(self.tmp, "a.txt"), self.tmp / "a.txt")
        (self.tmp / "a.txt").write_text("x")
        (self.tmp / "a 2.txt").write_text("x")
        self.assertEqual(self.m.unique(self.tmp, "a.txt"), self.tmp / "a 3.txt")
        (self.tmp / "Makefile").write_text("x")
        self.assertEqual(self.m.unique(self.tmp, "Makefile"), self.tmp / "Makefile 2")

    def test_fixed_unique_folder_with_a_dot(self):
        # unique() checks Path(name).is_dir(), i.e. relative to the process's working directory,
        # not folder / name: a folder "v1.0" already there becomes "v1 2.0" instead of "v1.0 2".
        (self.tmp / "v1.0").mkdir()
        self.assertEqual(self.m.unique(self.tmp, "v1.0"), self.tmp / "v1.0 2")

    def test_copy_and_move(self):
        src_dir = self.tmp / "src"
        (src_dir / "tree").mkdir(parents=True)
        (src_dir / "tree/x.txt").write_text("x")
        (src_dir / "f.txt").write_text("f")
        dest = self.tmp / "dest"
        dest.mkdir()
        self.assertEqual(self.m.copy_into(src_dir / "f.txt", dest), dest / "f.txt")
        self.assertEqual(self.m.copy_into(src_dir / "f.txt", dest), dest / "f 2.txt")
        self.assertEqual((dest / "tree").exists(), False)
        self.assertEqual(self.m.copy_into(src_dir / "tree", dest), dest / "tree")
        self.assertEqual((dest / "tree/x.txt").read_text(), "x")
        self.assertTrue((src_dir / "f.txt").exists())
        moved = self.m.copy_into(src_dir / "f.txt", dest, move=True)
        self.assertEqual(moved, dest / "f 3.txt")
        self.assertFalse((src_dir / "f.txt").exists())
        # Moving into its own folder does nothing.
        self.assertEqual(self.m.copy_into(dest / "f.txt", dest, move=True), dest / "f.txt")
        self.assertTrue((dest / "f.txt").exists())

    def test_copier_reports_progress_and_stops_clean(self):
        src = self.tmp / "film.bin"
        src.write_bytes(b"x" * (miru_files.Copier.FLUSH * 2 + 5))
        seen = []
        c = miru_files.Copier(lambda done, total, name: seen.append(done))
        c.total = miru_files.Copier.size(src)
        c._say = lambda name, now=False: c.tick(c.done, c.total, name)
        c.copy(src, self.tmp / "out.bin")
        self.assertEqual((self.tmp / "out.bin").read_bytes(), src.read_bytes())
        self.assertEqual(seen[-1], c.total)
        self.assertTrue(len(seen) >= 3)
        c2 = miru_files.Copier()
        c2.stop()
        with self.assertRaises(InterruptedError):
            c2.copy(src, self.tmp / "half.bin")
        self.assertFalse((self.tmp / "half.bin").exists())

    def test_rename(self):
        f = self.tmp / "old.txt"
        f.write_text("x")
        for bad in ["", "  ", "a/b", "old.txt"]:
            self.m.rename(str(f), bad)
            self.assertTrue(f.exists(), bad)
        (self.tmp / "taken.txt").write_text("y")
        self.m.rename(str(f), "taken.txt")
        self.assertTrue(f.exists())
        self.assertIn("already exists", self.m.js.call_args.args[1])
        self.m.rename(str(f), " new.txt ")
        self.assertFalse(f.exists())
        self.assertEqual((self.tmp / "new.txt").read_text(), "x")
        self.m.browse.assert_called_with(self.tmp, select="new.txt")
        self.nudge.assert_called_with(self.tmp / "new.txt")

    def test_mkdir(self):
        self.m.mkdir("")
        self.m.mkdir("  ")
        self.m.mkdir("Photos")
        self.m.mkdir("Photos")
        names = sorted(p.name for p in self.tmp.iterdir())
        self.assertEqual(names, ["New folder", "New folder 2", "Photos", "Photos 2"])
        self.m.browse.assert_called_with(self.tmp, select="Photos 2")


class Archives(TempDirCase):
    """Zips and tars unpack with Python alone: the computer has no unzip or archive app."""

    def unique(self, folder, name):
        return miru.Miru.unique(None, folder, name)

    def test_names(self):
        self.assertEqual(miru_files.archive_stem("photos.tar.gz"), "photos")
        self.assertEqual(miru_files.archive_stem("Report.ZIP"), "Report")
        self.assertEqual(miru_files.archive_stem("notes.txt.gz"), "notes.txt")

    def test_zip_with_several_things_gets_its_own_folder(self):
        z = self.tmp / "pack.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.txt", "a")
            f.writestr("sub/b.txt", "b")
            f.writestr("__MACOSX/._a.txt", "junk")
        self.assertTrue(miru_files.is_archive(z))
        names, count, size, whole = miru_files.archive_list(z)
        self.assertEqual(count, 3)
        made = miru_files.unpack(z, self.tmp, self.unique)
        self.assertEqual(made, self.tmp / "pack")
        self.assertEqual((made / "sub/b.txt").read_text(), "b")
        self.assertFalse((made / "__MACOSX").exists())
        again = miru_files.unpack(z, self.tmp, self.unique)
        self.assertEqual(again, self.tmp / "pack 2")

    def test_one_folder_inside_stays_itself(self):
        z = self.tmp / "x.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("project/readme.md", "hi")
        self.assertEqual(miru_files.unpack(z, self.tmp, self.unique), self.tmp / "project")

    def test_bad_names_stay_inside(self):
        z = self.tmp / "evil.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("../../escaped.txt", "x")
            f.writestr("/abs.txt", "x")
        out = self.tmp / "out"
        out.mkdir()
        miru_files.unpack(z, out, self.unique)
        self.assertFalse((self.tmp / "escaped.txt").exists())
        self.assertEqual(sorted(p.name for p in out.rglob("*.txt")), ["abs.txt", "escaped.txt"])

    def test_tar_gz_and_single_gz(self):
        import gzip
        import tarfile

        (self.tmp / "d").mkdir()
        (self.tmp / "d/f.txt").write_text("f")
        t = self.tmp / "d.tar.gz"
        with tarfile.open(t, "w:gz") as f:
            f.add(self.tmp / "d", arcname="d")
        (self.tmp / "d/f.txt").unlink()
        (self.tmp / "d").rmdir()
        self.assertEqual(miru_files.unpack(t, self.tmp, self.unique), self.tmp / "d")
        self.assertEqual((self.tmp / "d/f.txt").read_text(), "f")
        g = self.tmp / "log.txt.gz"
        g.write_bytes(gzip.compress(b"hello"))
        self.assertEqual(miru_files.unpack(g, self.tmp, self.unique).read_text(), "hello")

    def test_no_unpack_fills_the_disk_or_leaves_files_open_to_others(self):
        # Lesson: an archive's own sizes and modes are not to be trusted as they are.
        from unittest import mock

        z = self.tmp / "big.zip"
        with zipfile.ZipFile(z, "w") as f:
            info = zipfile.ZipInfo("open.sh")
            info.external_attr = 0o777 << 16
            f.writestr(info, "x")
        made = miru_files.unpack(z, self.tmp, self.unique)
        self.assertEqual(made.stat().st_mode & 0o022, 0)
        made.unlink()
        before = set(self.tmp.iterdir())
        with mock.patch.object(miru_files, "ROOM", 1 << 62), self.assertRaises(OSError):
            miru_files.unpack(z, self.tmp, self.unique)
        self.assertEqual(set(self.tmp.iterdir()), before)

    def test_a_big_tar_is_counted_only_briefly(self):
        import tarfile

        t = self.tmp / "many.tar.gz"
        with tarfile.open(t, "w:gz") as f:
            for i in range(50):
                info = tarfile.TarInfo(f"f{i}")
                f.addfile(info)
        names, count, size, whole = miru_files.archive_list(t, limit=10, budget=-1)
        self.assertFalse(whole)
        self.assertEqual((len(names), count), (1, 1))

    def test_a_broken_archive_leaves_nothing(self):
        z = self.tmp / "broken.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.txt", "a" * 1000)
        data = bytearray(z.read_bytes())
        data[40:60] = b"\0" * 20  # spoil the packed bytes, keep the index
        z.write_bytes(bytes(data))
        before = set(self.tmp.iterdir())
        with self.assertRaises((zipfile.BadZipFile, OSError, EOFError)):
            miru_files.unpack(z, self.tmp, self.unique)
        self.assertEqual(set(self.tmp.iterdir()), before)


@unittest.skipUnless(shutil.which("mksquashfs") and shutil.which("unsquashfs"), "needs squashfs-tools")
class AppImages(TempDirCase):
    """A program in one file is shown by its own name and picture, never run for it, and Open starts it."""

    PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20

    def make(self, icon=None):
        tree = self.tmp / "tree"
        tree.mkdir()
        (tree / "game.desktop").write_text("[Desktop Entry]\nName=A Game\nComment=Played\nIcon=game\n")
        if icon:
            (tree / "game.png").symlink_to(icon)
        else:
            (tree / "game.png").write_bytes(self.PNG)
        fs = self.tmp / "fs"
        subprocess.run(["mksquashfs", tree, fs, "-quiet", "-no-progress"], check=True, capture_output=True)
        head = bytearray(64)
        head[:11] = b"\x7fELF\x02\x01\x01\x00AI\x02"
        head[40:48] = (64).to_bytes(8, "little")
        path = self.tmp / "Game.AppImage"
        path.write_bytes(bytes(head) + fs.read_bytes())
        return path

    def test_its_card(self):
        card = miru_files.appimage_card(self.make())
        self.assertEqual((card["title"], card["about"]), ("A Game", "Played"))
        self.assertTrue(card["icon"].startswith("data:image/png;base64,"))

    def test_a_link_out_of_it_is_not_followed(self):
        secret = self.tmp / "secret.png"
        secret.write_bytes(self.PNG)
        self.assertEqual(miru_files.appimage_card(self.make(icon=secret))["icon"], "")

    def test_open_starts_it_and_asks_first_when_never_allowed(self):
        path = self.make()
        m = object.__new__(miru.Miru)
        m.js, m.show = mock.Mock(), mock.Mock()
        with mock.patch.object(miru.subprocess, "Popen") as popen:
            popen.return_value.wait.return_value = 0
            path.chmod(0o644)
            m.open_in_app(path)
            popen.assert_not_called()
            m.show.assert_called_once_with(path)
            m.shown = path  # the person is looking at it, and presses its button
            m.open_in_app()
            self.assertEqual(popen.call_args[0][0], [str(path)])
            self.assertTrue(path.stat().st_mode & 0o100)

    def test_other_files_are_not_apps(self):
        f = self.tmp / "x.AppImage"
        f.write_bytes(b"\x7fELF")
        self.assertIsNone(miru_files.appimage_offset(f))


class MediaServing(TempDirCase):
    """Video and sound reach WebKit's sandboxed player over 127.0.0.1, with byte ranges for seeking."""

    def test_byte_range(self):
        br = miru_files.byte_range
        self.assertIsNone(br(None, 100))
        self.assertEqual(br("bytes=0-", 100), (0, 99))
        self.assertEqual(br("bytes=10-19", 100), (10, 19))
        self.assertEqual(br("bytes=90-500", 100), (90, 99))
        self.assertEqual(br("bytes=-10", 100), (90, 99))
        self.assertFalse(br("bytes=100-", 100))

    def test_serves_only_the_shown_file(self):
        import urllib.error
        import urllib.request

        a, b = Path(self.tmp) / "a.mp3", Path(self.tmp) / "b.mp3"
        a.write_bytes(bytes(range(100)))
        b.write_bytes(b"x")
        server = miru_files.MediaServer()
        try:
            old = server.url(b)
            url = server.url(a)
            req = urllib.request.Request(url, headers={"Range": "bytes=10-19"})
            with urllib.request.urlopen(req) as r:
                self.assertEqual(r.status, 206)
                self.assertEqual(r.read(), bytes(range(10, 20)))
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(old)
        finally:
            server.httpd.shutdown()
            server.httpd.server_close()


class Page(unittest.TestCase):
    def test_page_loaded(self):
        self.assertIn("<html", miru.PAGE.lower())


class OneMiru(TempDirCase):
    def test_second_start_hands_its_path_to_the_first(self):
        sock = self.tmp / "miru.sock"
        self.assertFalse(miru.hand_over("/x", sock))  # nobody open yet
        server = miru.listen(Path("/first"), sock)
        self.addCleanup(server.close)
        got = []

        def answer():
            conn, _a = server.accept()
            with conn:
                got.append(conn.recv(4096))
                conn.sendall(b"ok")

        t = threading.Thread(target=answer)
        t.start()
        self.assertIsNone(miru.listen(Path("/second"), sock))  # the first one took it
        t.join(5)
        self.assertEqual(got, [b"/second\n"])

    def test_a_stale_socket_is_taken_over(self):
        sock = self.tmp / "miru.sock"
        sock.write_text("")  # left by a Miru that crashed
        server = miru.listen(self.tmp, sock)
        self.addCleanup(server.close)
        self.assertIsNotNone(server)


if __name__ == "__main__":
    unittest.main()
