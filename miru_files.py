"""What Miru knows about files: their kinds, sizes and names, USB drives, PDF pages and 3D meshes.

Plain functions with no window code, used by miru.py and tested on their own."""

import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any

from gi.repository import Gio, GLib

from kuhaku_log import report  # faults go to the log instead of vanishing
from kuhaku_sun import is_night  # night follows the sun

HOME = Path.home()

WEB_IMAGES = {
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "image/svg+xml",
    "image/bmp",
    "image/x-icon",
    "image/vnd.microsoft.icon",
}
TEXT_TYPES = {
    "application/json",
    "application/xml",
    "application/javascript",
    "application/x-shellscript",
    "application/x-yaml",
    "application/toml",
    "application/x-desktop",
    "application/sql",
    "application/x-python",
    "application/x-perl",
    "application/x-ruby",
    "application/x-php",
}


def usb_drives():
    """Removable drives straight from the kernel (no GVfs here): mounted ones by their folder,
    others as mount:/dev/... so a click opens them through udisks, without a password.
    Each knows what it is (stick, hard drive, SSD, SD card) and, once open, how full it is."""
    try:
        out = subprocess.run(
            [
                "lsblk",
                "-J",
                "-p",
                "-b",
                "-o",
                "NAME,LABEL,MOUNTPOINT,RM,HOTPLUG,TYPE,FSTYPE,SIZE,TRAN,ROTA,MODEL,VENDOR",
            ],
            capture_output=True,
            text=True,
            timeout=3,
        ).stdout
        tree = json.loads(out).get("blockdevices", [])
    except Exception:
        report()
        return []
    found = []

    def gb(n):
        n = float(n or 0)
        return f"{n / 1e12:.1f} TB" if n >= 1e12 else f"{n / 1e9:.0f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"

    def kind_of_disk(d, parent):
        tran = (d.get("tran") or parent.get("tran") or "").lower()
        name = d["name"]
        rota = d.get("rota") if d.get("rota") is not None else parent.get("rota")
        size = int(parent.get("size") or d.get("size") or 0)
        if "mmcblk" in name or tran == "mmc" or "card" in (parent.get("model") or "").lower():
            return "sd"
        if rota in (True, 1, "1"):
            return "hdd"
        if tran == "usb" and size >= 200e9:
            return "ssd"
        if tran in ("nvme", "sata") or "ssd" in (parent.get("model") or "").lower():
            return "ssd"
        return "stick"

    words = {"stick": "USB stick", "hdd": "Hard drive", "ssd": "SSD", "sd": "SD card"}

    def walk(devs, removable, parent):
        for d in devs:
            rem = removable or bool(d.get("rm")) or bool(d.get("hotplug"))
            top = parent or d
            if rem and d.get("fstype") and d.get("type") in ("part", "disk") and d.get("fstype") != "swap":
                kind = kind_of_disk(d, top)
                size = gb(d.get("size"))
                name = d.get("label") or f"{words[kind]} {size}"
                item = {"name": name, "dev": d["name"], "drive": kind, "what": f"{words[kind]} · {size}"}
                mp = d.get("mountpoint")
                if mp:
                    item.update(path=mp, eject=True)
                    try:
                        u = shutil.disk_usage(mp)
                        item["used"] = round(u.used / u.total, 3) if u.total else 0
                        item["what"] = f"{words[kind]} · {gb(u.free)} free of {gb(u.total)}"
                    except OSError:
                        pass
                else:
                    item.update(path="mount:" + d["name"], mount=True)
                found.append(item)
            walk(d.get("children") or [], rem, top)

    walk(tree, False, None)
    return found


def theme():
    """Follow Kūhaku: its saved choice, else the clock."""

    def load(p):
        try:
            return json.loads(p.read_text())
        except Exception:
            report()
            return {}

    cfg = load(HOME / ".config/kuhaku/config.json")
    st = load(HOME / ".local/state/kuhaku/state.json")
    choice = st.get("theme") or cfg.get("theme", "auto")
    if choice in ("day", "night"):
        return choice
    return "night" if is_night(cfg) else "day"


def human_size(n):
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000


def natural(name):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def mime_of(path):
    try:
        info = Gio.File.new_for_path(str(path)).query_info("standard::content-type,standard::description", 0)
        ctype = Gio.content_type_get_mime_type(info.get_content_type()) or ""
        return ctype, Gio.content_type_get_description(info.get_content_type()) or ""
    except GLib.Error:
        guess = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        return guess, guess


def kind_of(path, mime):
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    if mime == "application/pdf":
        return "pdf"
    if mime.startswith("text/") or mime in TEXT_TYPES:
        return "text"
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        if head and b"\0" not in head:
            head.decode("utf-8")
            return "text"
    except Exception:
        report()
    return "other"


def pdf_pages(path):
    try:
        out = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, timeout=10).stdout
        m = re.search(r"^Pages:\s+(\d+)", out, re.M)
        size = re.search(r"^Page size:\s+([\d.]+) x ([\d.]+)", out, re.M)
        ratio = float(size.group(2)) / float(size.group(1)) if size else 1.414
        return (int(m.group(1)) if m else 0), ratio
    except Exception:
        report()
        return 0, 1.414


MESH_TYPES = {".stl", ".3mf", ".obj"}
MESH_LIMIT = 3_000_000  # triangles


def load_mesh(path):
    """Triangles of an STL, 3MF or OBJ file as a flat float32 array (x, y, z per corner, mm)."""
    import xml.etree.ElementTree as ET
    import zipfile

    import numpy as np

    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".stl":
        data = path.read_bytes()
        if len(data) >= 84:
            n = int.from_bytes(data[80:84], "little")
            if 84 + 50 * n == len(data):
                rec = np.frombuffer(data, dtype=np.uint8, offset=84, count=50 * n).reshape(n, 50)
                return np.ascontiguousarray(rec[:, 12:48]).view("<f4").reshape(-1).astype(np.float32)
        nums = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        return np.array(nums, dtype=np.float32).reshape(-1)
    if ext == ".obj":
        verts, tris = [], []
        for line in path.read_text(errors="replace").splitlines():
            if line.startswith("v "):
                verts.append([float(x) for x in line.split()[1:4]])
            elif line.startswith("f "):
                idx = [int(t.split("/")[0]) for t in line.split()[1:]]
                idx = [i - 1 if i > 0 else len(verts) + i for i in idx]
                tris += [(idx[0], idx[k], idx[k + 1]) for k in range(1, len(idx) - 1)]
        v = np.array(verts, dtype=np.float32)
        return v[np.array(tris, dtype=np.int64)].reshape(-1)
    # 3MF: every build item, with its transform and its components'
    with zipfile.ZipFile(path) as z:
        models = {}
        for name in z.namelist():
            if name.lower().endswith(".model"):
                models["/" + name.lstrip("/")] = ET.fromstring(z.read(name))
    ns = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"

    def mat(t):
        if not t:
            return np.eye(4)
        a = [float(x) for x in t.split()]
        m = np.eye(4)
        m[:3, :3] = np.array(a[:9]).reshape(3, 3).T
        m[:3, 3] = a[9:12]
        return m

    objects = {}
    for part, root in models.items():
        for obj in root.iter(ns + "object"):
            objects[(part, obj.get("id"))] = obj
    main = next((k for k in models if k.lower().endswith("3d/3dmodel.model")), next(iter(models)))
    chunks = []

    def emit(part, oid, m, depth=0):
        obj = objects.get((part, oid))
        if obj is None or depth > 8:
            return
        mesh = obj.find(ns + "mesh")
        if mesh is not None:
            v = np.array(
                [
                    [float(e.attrib["x"]), float(e.attrib["y"]), float(e.attrib["z"])]
                    for e in mesh.iterfind(ns + "vertices/*")
                ],
                dtype=np.float64,
            )
            t = np.array(
                [
                    [int(e.attrib["v1"]), int(e.attrib["v2"]), int(e.attrib["v3"])]
                    for e in mesh.iterfind(ns + "triangles/*")
                ],
                dtype=np.int64,
            )
            if len(v) and len(t):
                v = v @ m[:3, :3].T + m[:3, 3]
                chunks.append(v[t].reshape(-1).astype(np.float32))
        comps = obj.find(ns + "components")
        if comps is not None:
            for c in comps:
                p2 = c.get("{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path") or part
                emit(p2, c.get("objectid"), m @ mat(c.get("transform")), depth + 1)

    build = models[main].find(ns + "build")
    for item in build if build is not None else []:
        emit(main, item.get("objectid"), mat(item.get("transform")))
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)


class MediaServer:
    """Plays video and sound to Miru's page from 127.0.0.1.

    WebKit's sandbox hides the user's files from its player (a file:// video says "No such
    file"), and its player will not take a custom scheme. So a small server on this computer
    only hands out the files Miru was asked to show, by a secret token, with byte ranges so
    the player can seek."""

    def __init__(self):
        import secrets
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.files: dict[str, Path] = {}
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_HEAD(self):
                self.serve(body=False)

            def do_GET(self):
                self.serve(body=True)

            def serve(self, body):
                path = server.files.get(self.path.strip("/").split("/")[0])
                if not path:
                    return self.send_error(404)
                try:
                    f = open(path, "rb")  # noqa: SIM115  (closed by the with below)
                except OSError:
                    return self.send_error(404)
                with f:
                    size = os.fstat(f.fileno()).st_size
                    span = byte_range(self.headers.get("Range"), size)
                    if span is False:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.end_headers()
                        return
                    start, end = span or (0, size - 1)
                    self.send_response(206 if span else 200)
                    self.send_header("Content-Type", mime_of(path)[0])
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(max(0, end - start + 1)))
                    if span:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    self.end_headers()
                    if not body:
                        return
                    f.seek(start)
                    left = end - start + 1
                    try:
                        while left > 0:
                            chunk = f.read(min(left, 1 << 20))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        pass  # the player seeked elsewhere or closed: normal

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._token = secrets.token_urlsafe
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path: Path) -> str:
        """An address for this one file; earlier ones are forgotten so only the shown file is served."""
        token = self._token(16)
        self.files = {token: path}
        return f"http://127.0.0.1:{self.port}/{token}/{urllib.parse.quote(path.name)}"


def byte_range(header, size):
    """(start, end) from an HTTP Range header, None for the whole file, False if it cannot be met."""
    m = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", header or "")
    if not m or (not m[1] and not m[2]):
        return None
    if m[1]:
        start = int(m[1])
        end = min(int(m[2]), size - 1) if m[2] else size - 1
    else:
        start, end = max(0, size - int(m[2])), size - 1
    if start >= size or start > end:
        return False
    return start, end


class Copier:
    """Copies files so that "done" means on the drive, not just in memory.

    Linux takes a write into memory at once and puts it on a slow USB stick later, so a
    1 GB film "appears" in a second and is only really there minutes after. Here every few
    MB are pushed to the drive (fdatasync) before more are read, so the progress shown is
    what the drive really holds and the end is the real end. tick(done, total, name) is
    called from the copying thread at most a few times a second; stop() ends it early and
    the half-copied file is removed."""

    CHUNK = 4 << 20
    FLUSH = 16 << 20

    def __init__(self, tick=None):
        self.tick = tick or (lambda done, total, name: None)
        self.done = 0
        self.total = 0
        self.stopped = False
        self._last = 0.0

    def stop(self):
        self.stopped = True

    @staticmethod
    def size(path):
        path = Path(path)
        if path.is_symlink():
            return 0
        if not path.is_dir():
            return path.stat().st_size
        n = 0
        for root, _dirs, files in os.walk(path):
            for f in files:
                p = os.path.join(root, f)
                try:
                    n += 0 if os.path.islink(p) else os.lstat(p).st_size
                except OSError:
                    report()
        return n

    def _say(self, name, now=False):
        t = time.monotonic()
        if now or t - self._last > 0.2:
            self._last = t
            self.tick(self.done, self.total, name)

    def copy(self, src, dst):
        """Copy a file or a folder (symlinks kept as links where the drive allows) to dst."""
        src, dst = Path(src), Path(dst)
        if src.is_symlink():
            try:
                os.symlink(os.readlink(src), dst)
            except OSError:
                report()  # FAT and exFAT sticks have no links: leave it out
        elif src.is_dir():
            dst.mkdir()
            for child in sorted(src.iterdir()):
                if self.stopped:
                    raise InterruptedError
                self.copy(child, dst / child.name)
            self._stat(src, dst)
        else:
            self._file(src, dst)

    def _file(self, src, dst):
        try:
            with open(src, "rb") as i, open(dst, "xb") as o:
                since = 0
                while chunk := i.read(self.CHUNK):
                    if self.stopped:
                        raise InterruptedError
                    o.write(chunk)
                    since += len(chunk)
                    if since >= self.FLUSH:
                        o.flush()
                        os.fdatasync(o.fileno())
                        self.done += since
                        since = 0
                        self._say(src.name)
                o.flush()
                os.fdatasync(o.fileno())
                self.done += since
        except BaseException:
            dst.unlink(missing_ok=True)
            raise
        self._stat(src, dst)
        self._say(src.name)

    @staticmethod
    def _stat(src, dst):
        try:
            shutil.copystat(src, dst)
        except OSError:
            report()  # some drives keep no permissions: the copy is still whole


# --- archives: zip and tar, unpacked by Python itself (no unzip or archive app is needed) ---
ARCHIVES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tgz", ".tbz2", ".txz", ".tar", ".zip")
SINGLES = {".gz": "gzip", ".bz2": "bz2", ".xz": "lzma"}  # one squeezed file, not a folder


def archive_stem(path):
    """The name the unpacked folder gets: "photos.tar.gz" -> "photos"."""
    name = Path(path).name
    low = name.lower()
    for ext in ARCHIVES + tuple(SINGLES):
        if low.endswith(ext) and len(name) > len(ext):
            return name[: -len(ext)]
    return Path(name).stem or name


def appimage_offset(path):
    """Where an AppImage's own files begin: right after the ELF program in front of them. None if it is not one."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if len(head) < 64 or head[:4] != b"\x7fELF" or head[4:6] != b"\x02\x01" or head[8:11] != b"AI\x02":
                return None
            table = int.from_bytes(head[40:48], "little")
            at = table + int.from_bytes(head[58:60], "little") * int.from_bytes(head[60:62], "little")
            f.seek(at)
            return at if f.read(4) == b"hsqs" else None
    except OSError:
        return None


def appimage_card(path):
    """What an AppImage says about itself: {"title", "about", "icon" (a data: address)}, each maybe empty.
    It is only read, never run; what is taken out is small, and a link in it cannot lead anywhere else."""
    card = {"title": "", "about": "", "icon": ""}
    at = appimage_offset(path)
    if at is None or not shutil.which("unsquashfs"):
        return card
    with tempfile.TemporaryDirectory(prefix="miru-app-") as tmp:
        out = Path(tmp) / "x"
        subprocess.run(
            ["prlimit", "--fsize=8000000", "unsquashfs", "-q", "-n", "-no-xattrs", "-o", str(at), "-d", str(out)]
            + [str(path), "*.desktop", ".DirIcon", "*.png", "*.svg"],
            capture_output=True,
            timeout=5,
        )
        inside = out.resolve()

        def own(p):
            real = p.resolve()
            return real if real.is_file() and real.is_relative_to(inside) else None

        wanted = ""
        for f in filter(None, map(own, sorted(out.glob("*.desktop")))):
            entry = dict(
                ln.split("=", 1)
                for ln in f.read_text(encoding="utf-8", errors="replace").split("\n[Desktop Action")[0].splitlines()
                if "=" in ln
            )
            card["title"] = entry.get("Name", "").strip()[:80]
            card["about"] = (entry.get("Comment") or entry.get("GenericName") or "").strip()[:160]
            wanted = Path(entry.get("Icon", "").strip()).name
            break
        names = [f"{wanted}.svg", f"{wanted}.png"] if wanted else []
        for icon in filter(None, map(own, [*(out / n for n in names), out / ".DirIcon"])):
            data = icon.read_bytes()
            kind = "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "svg+xml" if b"<svg" in data[:4000] else ""
            if kind:
                card["icon"] = f"data:image/{kind};base64," + base64.b64encode(data).decode()
                break
    return card


def is_archive(path):
    import tarfile
    import zipfile

    low = Path(path).name.lower()
    if low.endswith(tuple(SINGLES)) and not low.endswith(ARCHIVES):
        return True
    if not low.endswith(ARCHIVES) and not low.endswith((".jar", ".cbz", ".epub")):
        return False
    try:
        return zipfile.is_zipfile(path) or tarfile.is_tarfile(path)
    except OSError:
        return False


def archive_list(path, limit=300, budget=1.0):
    """What is inside: (names (at most limit), how many files, their unpacked size, all counted).
    A compressed tar must be unpacked to be counted, so counting stops after budget seconds: a
    look at a big one stays quick, and says "at least" (all counted is then False)."""
    import tarfile
    import zipfile

    path = Path(path)
    low = path.name.lower()
    if low.endswith(tuple(SINGLES)) and not low.endswith(ARCHIVES):
        return [archive_stem(path)], 1, 0, True
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            return [i.filename for i in infos[:limit]], len(infos), sum(i.file_size for i in infos), True
    names: list[str] = []
    count, size, end = 0, 0, time.monotonic() + budget
    with tarfile.open(path) as t:
        for m in t:
            if not m.isdir():
                count, size = count + 1, size + m.size
                if len(names) < limit:
                    names.append(m.name)
            if time.monotonic() > end:
                return names, count, size, False
    return names, count, size, True


ROOM = 1 << 30  # an unpack always leaves this much of the disk free


def room_for(folder, size):
    """Refuse an unpack that would fill the disk (a small archive can hold a huge file)."""
    free = shutil.disk_usage(folder).free - ROOM
    if size > free:
        raise OSError(f"it needs {size >> 20:,} MB and the disk has {max(free, 0) >> 20:,} MB to spare")


def copy_capped(src, out, folder):
    """Copy a single compressed file out, stopping before the disk is full."""
    left = shutil.disk_usage(folder).free - ROOM
    while chunk := src.read(1 << 20):
        left -= len(chunk)
        if left < 0:
            raise OSError("it would fill the disk")
        out.write(chunk)


def unpack(path, folder, unique):
    """Unpack an archive into folder, beside it. One thing at its top stays itself; several go
    into a folder named after the archive. Nothing is written outside that place (names with
    ".." or "/" are kept inside), and a failure leaves nothing half-done. Returns what was made."""
    import bz2
    import gzip
    import lzma
    import tarfile
    import zipfile

    path, folder = Path(path), Path(folder)
    low = path.name.lower()
    if low.endswith(tuple(SINGLES)) and not low.endswith(ARCHIVES):
        how = SINGLES[Path(low).suffix]
        dst = unique(folder, archive_stem(path))
        try:
            opener: Any = {"gzip": gzip.open, "bz2": bz2.open, "lzma": lzma.open}[how]
            with opener(path, "rb") as src, open(dst, "xb") as out:
                copy_capped(src, out, folder)
        except BaseException:
            dst.unlink(missing_ok=True)
            raise
        return dst
    work = folder / f".{path.name}.unpacking"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                room_for(folder, sum(i.file_size for i in z.infolist()))  # extract() never writes more than this
                for info in z.infolist():
                    if info.flag_bits & 0x1:
                        raise PermissionError("it is locked with a password")
                    if not info.flag_bits & 0x800:
                        # Old zips (Windows) store names in the PC's own code page, not UTF-8.
                        raw = info.filename.encode("cp437")
                        try:
                            info.filename = raw.decode("utf-8")
                        except UnicodeDecodeError:
                            info.filename = raw.decode("cp852", "replace")
                    made = Path(z.extract(info, work))  # extract() keeps ".." and "/" names inside
                    mode = (info.external_attr >> 16) & 0o777
                    if mode and not info.is_dir():
                        made.chmod(mode & 0o755 | 0o600)  # never writable by others
        else:
            with tarfile.open(path) as t:
                room_for(folder, sum(m.size for m in t.getmembers()))
                t.extractall(work, filter="data")  # "data": nothing outside, no devices, no setuid
        top = [p for p in work.iterdir() if p.name != "__MACOSX"]
        if len(top) == 1:
            dst = unique(folder, top[0].name)
            os.rename(top[0], dst)
            shutil.rmtree(work)
        else:
            shutil.rmtree(work / "__MACOSX", ignore_errors=True)
            dst = unique(folder, archive_stem(path))
            os.rename(work, dst)
        return dst
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
