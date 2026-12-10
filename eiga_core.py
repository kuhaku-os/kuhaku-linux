"""Eiga's core: films, takes, cuts, review rounds and the final render, with no window in it.

The window (eiga.py) hands every message from the page to Studio.handle() and gives Studio a host
with js(), later(), url_for(), pick() and show_folder(). Pictures and sound are never touched here:
eiga_media.py does that in its own process, and Studio reads the status files it leaves.

A film is a folder, so it can live on any drive and be copied whole:

    <Film>/film.json        name, purpose, takes, drafts, comments (the one file Studio writes)
    <Film>/edit/            takes/<id>/ (review copy, words, levels), draft-N.json (each cut), sync.json
    <Film>/renders/         draft-N.mp4 and the final film
    <Film>/music/           music to lay under the voice

The footage itself stays where it was: a take points at its file.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import claude_accounts as accounts
from eiga_assist import Assist
from kuhaku_log import report

HERE = Path(__file__).resolve().parent
HOME = Path.home()
CONFIG = HOME / ".config" / "kuhaku" / "eiga.json"
VENV_PY = HOME / ".local" / "share" / "kuhaku" / "venv" / "bin" / "python"
FILMS = HOME / "Videos" / "Films"
MODEL = "opus"  # cutting is judgement: the most capable model
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".mts", ".webm", ".mxf"}
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff"}
SETUP_DIR = HOME / ".cache" / "kuhaku" / "eiga-setup"  # the filming worker's place while setting up
EYE = "http://127.0.0.1:8770"  # Kūhaku's eye: the phone's camera page
EYE_PASS = HOME / ".local/state/kuhaku/eye/ask.pass"
MUSIC_DIR = HOME / "Music" / "Eiga"
MUSIC_CACHE = HOME / ".cache" / "kuhaku" / "eiga-music.json"
MUSIC_DB = -23.0  # music under the voice: well below it, still felt
# What is known to work on YouTube, if such a file is on this computer (kept outside the project).
KNOWLEDGE = [HOME / ".local/share/kuhaku-local/eiga-publishing.md", HOME / ".config/kuhaku/eiga-publishing.md"]
FIRST_MUSIC_RULES = [
    "Music stays under the voice, never over it.",
    "Silence is allowed: no music is better than the wrong music.",
]
SCRIPT_SYSTEM = (
    "You help one person write what they will say to the camera in a short film: the script, read from a "
    "prompter while filming. Write words for speaking, not for reading: short sentences, plain words, one "
    "thought per line, a blank line between parts. It must sound like the person talking, never like a text "
    "read aloud. About 140 spoken words make a minute; keep inside the film's length. Answer in the language "
    "the person writes in. When you change the script, return the whole new script in `script`; when you only "
    "answer or ask, leave `script` empty. Keep `reply` short: what you did, or your question."
)
SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {"reply": {"type": "string"}, "script": {"type": "string"}},
    "required": ["reply", "script"],
}
FIRST_RULES = [
    "Cut after a word ends, never inside a word; keep the breath before a line.",
    "Let shots breathe: about half a second after the last word before the next shot.",
    "Never cut face to face between two different takes; cover the change with another picture.",
]


# --- plain functions (tested in tests/test_eiga.py) -------------------------------------------
def clock(t):
    t = max(0.0, float(t))
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


def phrases(words, gap=0.6):
    """Words grouped into phrases at pauses longer than `gap`: [(start, end, text)]."""
    out: list[list] = []
    for a, b, w in words:
        if out and a - out[-1][1] <= gap and len(out[-1][2]) < 220:
            out[-1][1] = b
            out[-1][2] += " " + w
        else:
            out.append([a, b, w])
    return [(round(a, 2), round(b, 2), t) for a, b, t in out]


def snap(a, b, words, duration, lead=0.15, tail=0.35):
    """A shot's in and out moved to word edges: in just before the first word it holds, out just
    after the last, never into a neighbouring word. Without words, only kept inside the take."""
    a, b = max(0.0, float(a)), min(float(duration or b), float(b))
    inside = [w for w in words if w[1] > a + 0.05 and w[0] < b - 0.05]
    if inside:
        first, last = inside[0], inside[-1]
        before = [w for w in words if w[1] <= first[0]]
        after = [w for w in words if w[0] >= last[1]]
        a = max(first[0] - lead, before[-1][1] + 0.02 if before else 0.0, 0.0)
        b = min(last[1] + tail, after[0][0] - 0.05 if after else last[1] + tail, float(duration or 1e9))
    return round(a, 3), round(max(b, a + 0.2), 3)


def timeline(shots):
    """Each shot's start and end in the film: [(start, end)]."""
    t, out = 0.0, []
    for s in shots:
        d = float(s["b"]) - float(s["a"])
        out.append((round(t, 3), round(t + d, 3)))
        t += d
    return out


def shot_at(shots, t):
    """Index of the shot playing at film time t (the last one past the end)."""
    for i, (a, b) in enumerate(timeline(shots)):
        if a <= t < b:
            return i
    return max(0, len(shots) - 1)


def srt(shots, words_of):
    """Captions for the film: the words each shot keeps, at film time, lines of up to 42
    characters and 6 seconds. words_of(take id) -> [[start, end, word]]."""
    cues: list[list] = []
    for s, (t0, _t1) in zip(shots, timeline(shots), strict=True):
        a, b = float(s["a"]), float(s["b"])
        fresh = True  # a new shot starts a new caption
        for w0, w1, w in words_of(s["take"]):
            if w0 < a - 0.02 or w1 > b + 0.05:
                continue
            st, en = t0 + w0 - a, t0 + w1 - a
            ends = bool(cues) and cues[-1][2][-1:] in ".!?"
            if (
                cues
                and not fresh
                and not ends
                and len(cues[-1][2]) + len(w) < 42
                and en - cues[-1][0] < 6
                and st - cues[-1][1] < 0.8
            ):
                cues[-1][1] = en
                cues[-1][2] += " " + w
            else:
                cues.append([st, en, w])
            fresh = False

    def stamp(t):
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    return "".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{t}\n\n" for i, (a, b, t) in enumerate(cues, 1))


def clean_edit(shots, takes, words_of, durations):
    """Claude's shots made safe: known takes only, inside the take, snapped to words."""
    out: list[dict] = []
    asked_b = None  # where the previous shot was asked to end
    for s in shots or []:
        tid = s.get("take")
        if tid not in takes:
            continue
        try:
            a, b = snap(s["a"], s["b"], words_of(tid), durations.get(tid) or 0)
            if out and out[-1]["take"] == tid and asked_b is not None and abs(float(s["a"]) - asked_b) < 0.3:
                a = out[-1]["b"]  # it carries straight on from the shot before: no cut, no gap
            asked_b = float(s["b"])
        except (KeyError, TypeError, ValueError):
            continue
        if b - a < 0.3:
            continue
        shot = {"take": tid, "a": a, "b": b, "why": str(s.get("why") or "")[:200]}
        over = s.get("over") or None
        if over and over.get("take") in takes and over.get("take") != tid:
            at = max(0.0, float(over.get("at") or 0))
            room = (durations.get(over["take"]) or 0) - (b - a)
            shot["over"] = {"take": over["take"], "at": round(min(at, max(0.0, room)), 3)}
        out.append(shot)
    for i, s in enumerate(out, 1):
        s["id"] = f"s{i}"
    return out


def music_per_shot(parts, n):
    """Music parts [{from, to, track}] (shot indexes, inclusive) as one track (or None) per shot."""
    out: list = [None] * n
    for p in parts or []:
        for i in range(max(0, int(p.get("from", 0))), min(n - 1, int(p.get("to", n - 1))) + 1):
            out[i] = p.get("track") or None
    return out


def music_parts(per_shot, why=None):
    """One track (or None) per shot back into parts: runs of the same track."""
    parts: list[dict] = []
    for i, tr in enumerate(per_shot):
        if parts and parts[-1]["track"] == tr:
            parts[-1]["to"] = i
        else:
            parts.append({"from": i, "to": i, "track": tr, "why": (why or {}).get(i, "")})
    return [p for p in parts if p["track"]]


def music_cues(parts, shots, skips=None, db=MUSIC_DB):
    """Parts as cues in film time for the renderer: [{src, start, end, skip, db}]."""
    tl = timeline(shots)
    cues = []
    for p in parts or []:
        a, b = int(p["from"]), int(p["to"])
        if not p.get("track") or a > b or b >= len(tl):
            continue
        cues.append(
            {"src": p["track"], "start": tl[a][0], "end": tl[b][1], "skip": (skips or {}).get(p["track"], 0), "db": db}
        )
    return cues


def score_plan(answer, shots):
    """Claude's score (sections ending at shots) as the builder's plan, in whole bars that land on
    the cut: each section ends on the bar nearest its last shot's end."""
    bpm = min(140.0, max(60.0, float(answer.get("bpm") or 96)))
    bar = 4 * 60 / bpm
    tl = timeline(shots)
    total = tl[-1][1] if tl else 0
    sections, done = [], 0
    for sec in answer.get("sections") or []:
        to = min(len(tl), max(1, int(sec.get("to_shot", len(tl)))))
        upto = max(done + 1, round(tl[to - 1][1] / bar))
        sections.append(
            {
                "bars": upto - done,
                "level": max(-1, min(4, int(sec.get("level", 0)))),
                "melody": bool(sec.get("melody", True)),
                "riser": bool(sec.get("riser", False)),
            }
        )
        done = upto
    if done * bar < total - bar / 2:  # the film goes on: the last mood carries to the end
        sections.append(
            {
                **(sections[-1] if sections else {"level": 0, "melody": True, "riser": False}),
                "bars": round(total / bar) - done or 1,
            }
        )
    hits = [tl[int(h) - 1][0] for h in answer.get("hits") or [] if 1 <= int(h) <= len(tl)]
    return {"bpm": bpm, "style": "b" if answer.get("style") == "b" else "a", "sections": sections, "hits": hits}


def take_name(path):
    """What a take is called: the file's name, or its folder's when the file is only "audio" or "take"
    (recorders name every file alike and the folder says which one it is)."""
    p = Path(path)
    if re.fullmatch(r"(audio|sound|take|recording|track|rec|clip|video)", p.stem, re.I) and p.parent.name:
        return p.parent.name
    return p.stem


def light_advice(frame):
    """How bright the picture is, measured by ffmpeg, in one plain sentence."""
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(frame), "-vf", "signalstats,metadata=print", "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=20,
    ).stderr
    val = {k: float(v) for k, v in re.findall(r"lavfi\.signalstats\.(YAVG|YLOW|YHIGH)=([\d.]+)", out)}
    return brightness_line(val.get("YAVG"), val.get("YLOW"), val.get("YHIGH"))


def brightness_line(avg, low, high):
    if avg is None:
        return "Could not measure the picture."
    if avg < 60:
        return "The picture is dark. Add light in front of you: face a window or put a lamp beside the camera."
    if avg > 190:
        return "The picture is very bright. Move away from direct sun or turn a light down."
    if high is not None and low is not None and high - low > 200:
        return (
            "Brightness is fine on average, but there are very bright and very dark parts: maybe a window behind you."
        )
    return "The brightness is good."


def trash(path):
    """To the desktop's trash, so a mistake can be undone; deleted only where there is no trash."""
    r = subprocess.run(["gio", "trash", str(path)], capture_output=True, text=True)
    if r.returncode:
        raise OSError(r.stderr.strip() or "could not move it to the trash")


def safe_name(name):
    return re.sub(r"[/\\:\0]", "-", name).strip(" .") or "Film"


def on_drive(p):
    """True when the film lives on a removable drive, so missing means unplugged."""
    return str(p).startswith(("/media/", "/run/media/", "/mnt/"))


# --- the studio -------------------------------------------------------------------------------


class Studio(Assist):
    def __init__(self, host):
        self.host = host
        self.cfg = self.load_cfg()
        self.film: Path | None = None
        self.meta: dict = {}
        self.jobs: dict[str, dict] = {}  # what runs: key -> {"status": path, …}
        self.busy = ""  # Claude at work: one line for the page
        self.ticking = False
        self.capture: subprocess.Popen | None = None  # the filming worker, while the Film screen is open
        self.cap: dict = {}  # what it was told: camera, mic, seq, do, take
        self.live_seen = 0  # finished recordings already taken in
        self.phone: dict = {}  # the phone camera page, as the eye last said
        self.setup: subprocess.Popen | None = None  # the filming worker, while the setup assistant is open
        self.setup_cap: dict = {}
        self.setup_dir = SETUP_DIR
        self.devices: dict = {}  # cameras and microphones, as last listed
        self.assist_busy = False

    # config -----------------------------------------------------------------------------------
    def load_cfg(self):
        try:
            cfg = json.loads(CONFIG.read_text())
        except (OSError, ValueError):
            cfg = {}
        cfg.setdefault("rules", list(FIRST_RULES))
        cfg.setdefault("music_rules", list(FIRST_MUSIC_RULES))
        cfg.setdefault("music_log", [])  # what the owner changed by hand: Claude learns from it
        cfg.setdefault("music_folders", [str(MUSIC_DIR)])
        old = [r for r in cfg["rules"] if r.lower().startswith("music stays under")]
        if old:  # music rules have their own list now
            cfg["rules"] = [r for r in cfg["rules"] if r not in old]
        cfg.setdefault("recent", [])
        cfg.setdefault("root", str(FILMS))
        return cfg

    def save_cfg(self):
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cfg, indent=1, ensure_ascii=False))
        os.replace(tmp, CONFIG)

    # messages ---------------------------------------------------------------------------------
    def ready(self):
        self.films()
        self.push_kit()
        self.push_assist()

    def handle(self, msg):
        kind = msg.get("do")
        fn = getattr(self, "on_" + str(kind), None)
        if not fn:
            return
        try:
            fn(msg)
        except Exception as e:
            report()
            self.host.js("toast", {"text": f"That did not work: {e}"})

    def on_films(self, _m):
        self.close_film()
        self.films()

    def on_open(self, m):
        path = Path(m["path"])
        if not (path / "film.json").exists():
            self.films()  # unplugged or gone: stay on the list
            return
        self.open_film(path)

    def on_new(self, m):
        root = Path(self.cfg["root"]).expanduser()
        name = (m.get("name") or "").strip() or "Untitled film"
        path, n = root / safe_name(name), 2
        while path.exists():
            path, n = root / f"{safe_name(name)} {n}", n + 1
        for sub in ("edit", "renders", "music"):
            (path / sub).mkdir(parents=True, exist_ok=True)
        meta = {
            "name": name,
            "purpose": (m.get("purpose") or "").strip(),
            "length": m.get("length") or {"mode": "any"},
            "formats": m.get("formats") or ["long"],
            "created": time.strftime("%Y-%m-%d %H:%M"),
            "takes": [],
            "drafts": [],
            "comments": [],
        }
        if m.get("place"):
            meta["place"] = m["place"]
            self.on_place_use({"name": m["place"]})
        (path / "film.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
        self.open_film(path)
        if m.get("footage"):
            self.on_add({})

    def on_add(self, _m):
        def chosen(paths):
            self.add_takes([Path(p) for p in paths])

        self.host.pick(chosen)

    def on_add_paths(self, m):  # files dropped or typed (tests, drag and drop)
        self.add_takes([Path(p) for p in m.get("paths") or []])

    def on_take_remove(self, m):
        self.meta["takes"] = [t for t in self.meta["takes"] if t["id"] != m["id"]]
        self.save()
        self.push()

    def on_take_delete(self, m):
        """Delete a recording: out of the film, and its file to the trash when the film holds it."""
        assert self.film is not None
        t = next((t for t in self.meta["takes"] if t["id"] == m.get("id")), None)
        if not t:
            return
        src = Path(t["src"])
        if src.is_relative_to(self.film) and src.exists():
            trash(src)
        else:
            self.host.js("toast", {"text": "Removed from the film; the file outside it stays where it is."})
        self.meta["takes"] = [x for x in self.meta["takes"] if x["id"] != t["id"]]
        self.save()
        self.push()

    def on_film_trash(self, m):
        path = Path(m.get("path") or "")
        if not (path / "film.json").exists():
            return
        if self.film == path:
            self.close_film()
        trash(path)
        self.cfg["recent"] = [p for p in self.cfg["recent"] if p != str(path)]
        self.save_cfg()
        self.films()
        self.host.js("toast", {"text": f"{path.name} is in the trash."})

    # the setup assistant --------------------------------------------------------------------------
    def on_setup_open(self, _m):
        """Camera, light, microphone, phone and prompter, checked once before the first film."""
        self.close_film()

        def listed():
            try:
                out = subprocess.run(
                    ["python3", str(HERE / "eiga_capture.py"), "devices"], capture_output=True, text=True, timeout=20
                ).stdout
                dev = json.loads(out or "{}")
            except Exception:
                report()
                dev = {}
            self.host.later(self.setup_devices, dev)

        threading.Thread(target=listed, daemon=True).start()

    def setup_devices(self, dev):
        self.devices = dev
        cams, mics = dev.get("cameras") or [], dev.get("mics") or []
        cam = self.cfg.get("camera")
        if cam is None or (cam and not any(c["dev"] == cam for c in cams)):
            cam = cams[0]["dev"] if cams else ""
        mic = self.cfg.get("mic")
        if not any(m["name"] == mic for m in mics):
            mic = mics[0]["name"] if mics else ""
        self.setup_cap = {"camera": cam, "mic": mic, "seq": 0}
        self.cfg["camera"], self.cfg["mic"] = cam, mic
        self.save_cfg()
        self.setup_worker()
        self.push_kit()
        self.host.js(
            "showSetup",
            {
                "cameras": cams,
                "mics": mics,
                "camera": cam,
                "mic": mic,
                "root": str(Path(self.cfg["root"]).expanduser()).replace(str(HOME), "~", 1),
                "prompter": self.cfg.get("prompter") or {},
            },
        )

    def setup_worker(self):
        (SETUP_DIR / "edit").mkdir(parents=True, exist_ok=True)
        (SETUP_DIR / "edit" / "capture.json").write_text(json.dumps(self.setup_cap))
        if not self.setup or self.setup.poll() is not None:
            (SETUP_DIR / "edit" / "live.json").unlink(missing_ok=True)
            self.setup = subprocess.Popen(
                ["python3", str(HERE / "eiga_capture.py"), str(SETUP_DIR), str(os.getpid())],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.host.later_ms(300, self.setup_tick)

    def setup_tick(self):
        if not self.setup:
            return False
        live = self.read(SETUP_DIR / "edit" / "live.json") or {}
        now = time.time()
        if now - self.phone.get("_at", 0) > 1.5:
            self.phone = {**self.eye("/film/status"), "_at": now}
        self.host.js("setupLive", {**live, "phone": {k: v for k, v in self.phone.items() if k != "_at"}})
        return True  # again in 300 ms, while the assistant is open

    def on_setup_device(self, m):
        for k in ("camera", "mic"):
            if k in m:
                self.switch(k, m[k])
        self.push_kit()

    def on_setup_light(self, _m):
        """Measure the picture (ffmpeg), then let Claude look at it for light and framing."""
        live = self.read(SETUP_DIR / "edit" / "live.json") or {}
        if not live.get("port") or not (live.get("camera") or {}).get("dev"):
            self.host.js("setupLight", {"text": "Choose a camera first."})
            return
        port = live["port"]

        def work():
            import urllib.request

            frame = SETUP_DIR / "frame.jpg"
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/frame.jpg", timeout=5) as r:
                    frame.write_bytes(r.read())
                text = light_advice(frame)
            except Exception as e:
                report()
                text = f"Could not take a picture from the camera: {e}"
                self.host.later(self.host.js, "setupLight", {"text": text})
                return
            self.host.later(self.host.js, "setupLight", {"text": text, "busy": True})
            try:
                more = self.look(frame)
            except Exception:
                report()
                more = ""
            self.host.later(self.host.js, "setupLight", {"text": text, "claude": more})

        threading.Thread(target=work, daemon=True).start()

    def look(self, frame):
        """Claude looks at one picture from the camera: light, background, framing. "" if it cannot."""
        if accounts.kind(accounts.pick(purpose="home")) != "claude":
            return ""
        exe = shutil.which("claude") or str(HOME / ".local/bin/claude")
        r = subprocess.run(
            [
                exe,
                "-p",
                "--tools",
                "Read",
                "--allowedTools",
                "Read",
                "--add-dir",
                str(frame.parent),
                "--model",
                "sonnet",
                "--no-session-persistence",
            ],
            input=(
                f"What they own: {json.dumps(self.cfg.get('kit', []), ensure_ascii=False)}. "
                f"Where they film: {json.dumps(self.current_place() or {}, ensure_ascii=False)}. "
                f"Read the picture {frame}. It is what the camera sees just before one person films themselves "
                "talking to it. In at most four short plain sentences, say what to change: light on the face "
                "(window or lamp behind the person, harsh shadows, too dark), the background (clutter, a bright "
                "window), and framing (eyes about a third from the top, a little room above the head). Say what "
                "is good too. Use the lights they own when you suggest light. No lists, no headings."
            ),
            capture_output=True,
            text=True,
            timeout=180,
            cwd=str(HOME),
            env=accounts.env(purpose="home"),
        )
        return (r.stdout or "").strip()[:800]

    def on_setup_done(self, m):
        p = self.current_place()
        if p:
            self.remember_place(p)
        if m.get("prompter"):
            self.cfg["prompter"] = m["prompter"]
        self.cfg["setup_done"] = time.strftime("%Y-%m-%d")
        self.save_cfg()
        self.stop_setup()
        self.films()

    def on_setup_close(self, _m):
        self.stop_setup()
        self.films()

    def stop_setup(self):
        if self.setup:
            (SETUP_DIR / "edit" / "capture.json").write_text(json.dumps({"do": "quit"}))
            self.setup = None

    def on_prompter_keep(self, m):
        p = {k: int(m[k]) for k in ("speed", "size") if isinstance(m.get(k), (int, float))}
        if p and p != self.cfg.get("prompter"):
            self.cfg["prompter"] = p
            self.save_cfg()

    # script -----------------------------------------------------------------------------------
    def on_script_save(self, m):
        if self.film:
            self.meta["script"] = m.get("text") or ""
            self.save()

    def on_script_ask(self, m):
        text = (m.get("text") or "").strip()
        if not self.film or not text or self.busy:
            return
        if "script" in m:
            self.meta["script"] = m["script"] or ""
        self.meta.setdefault("script_chat", []).append({"who": "you", "text": text})
        self.save()
        self.ask_claude("Claude is writing", self.script_answer)

    def on_script_undo(self, _m):
        if self.film and "script_before" in self.meta:
            self.meta["script"], self.meta["script_before"] = self.meta["script_before"], self.meta.get("script", "")
            self.meta["script_v"] = self.meta.get("script_v", 0) + 1
            self.save()
            self.push()

    def on_script_forget(self, _m):
        if self.film:
            self.meta["script_chat"] = []
            self.save()
            self.push()

    def script_answer(self):
        film, meta = self.film, self.meta
        L = meta.get("length") or {}
        length = {
            "between": f"between {L.get('min', 0) // 60}:{L.get('min', 0) % 60:02d} and {L.get('max', 0) // 60}:{L.get('max', 0) % 60:02d}",
            "about": f"about {L.get('min', 0) // 60}:{L.get('min', 0) % 60:02d}",
        }.get(str(L.get("mode")), "not fixed")
        talk = "\n\n".join(
            f"{'Me' if c['who'] == 'you' else 'You'}: {c['text']}" for c in (meta.get("script_chat") or [])[-30:]
        )
        prompt = (
            f"The film: {meta.get('name')}\nWhat it is for: {meta.get('purpose') or 'not said'}\n"
            f"Length: {length}\n\nThe script as it stands:\n<<<\n{meta.get('script') or '(empty)'}\n>>>\n\n"
            f"What we said so far; the last line is what I ask now:\n\n{talk}"
        )
        out = self.claude(prompt, SCRIPT_SYSTEM, SCRIPT_SCHEMA, timeout=600)

        def back():
            if self.film != film:
                return
            new = (out.get("script") or "").strip()
            if new and new != (self.meta.get("script") or "").strip():
                self.meta["script_before"] = self.meta.get("script", "")
                self.meta["script"] = new
                self.meta["script_v"] = self.meta.get("script_v", 0) + 1
            self.meta.setdefault("script_chat", []).append({"who": "claude", "text": out.get("reply") or "Done."})
            self.save()

        self.host.later(back)

    def on_cut(self, m):
        self.meta["brief"] = m.get("brief") or {}
        self.save()
        self.ask_claude("Cutting the first draft", self.first_cut)

    def on_comment(self, m):
        d = self.last_draft()
        if not d:
            return
        t = float(m.get("t") or 0)
        shots = d["shots"]
        whole = bool(m.get("whole"))
        i = shot_at(shots, t)
        c = {
            "id": f"c{int(time.time() * 1000)}",
            "t": round(t, 2),
            "shot": None if whole else i + 1,
            "text": (m.get("text") or "").strip(),
            "draft": d["n"],
            "state": "open",
            "made": time.strftime("%H:%M"),
        }
        if c["text"]:
            self.meta["comments"].append(c)
            self.save()
            self.push()

    def on_comment_remove(self, m):
        self.meta["comments"] = [c for c in self.meta["comments"] if c["id"] != m["id"] or c["state"] != "open"]
        self.save()
        self.push()

    def on_send(self, _m):
        if any(c["state"] == "open" for c in self.meta["comments"]):
            self.ask_claude("Making the next draft from your notes", self.revise)

    def on_redraft(self, _m):  # render the last cut again (after a failed render)
        d = self.last_draft()
        if d:
            self.render_draft(d["n"])

    def on_music_add(self, _m):
        """New music for the library: copied into the music folder, then listened to."""

        def chosen(paths):
            MUSIC_DIR.mkdir(parents=True, exist_ok=True)
            for p in paths:
                src = Path(p)
                if src.parent != MUSIC_DIR:
                    shutil.copy2(src, MUSIC_DIR / src.name)
            self.scan_music()

        self.host.pick(chosen, accept=["audio/*"])

    def on_music_folder(self, _m):
        MUSIC_DIR.mkdir(parents=True, exist_ok=True)
        self.host.show_folder(MUSIC_DIR)

    def on_music_set(self, m):
        """The owner changes the music under one shot (or a run of shots): a new draft, at once,
        and a line in the music log that Claude learns from."""
        d = self.last_draft()
        if not d:
            return
        n = len(d["shots"])
        per = music_per_shot(d.get("music"), n)
        i = int(m.get("shot", 0))
        j = int(m.get("to", i))
        track = m.get("track") or None
        lib = {t["path"]: t["title"] for t in self.library()}
        before = per[i]
        for k in range(max(0, i), min(n - 1, j) + 1):
            per[k] = track
        why = (d["shots"][i].get("why") or "").strip()
        self.cfg["music_log"] = (
            self.cfg["music_log"]
            + [
                f"{time.strftime('%Y-%m-%d')}, {self.meta.get('name')}: under shot {i + 1}"
                + (f" ({why})" if why else "")
                + f", changed {lib.get(before, 'no music') if before else 'no music'} to {lib.get(track, 'no music') if track else 'no music'}"
            ]
        )[-40:]
        self.save_cfg()
        nd = {k: v for k, v in d.items() if k not in ("n", "state", "error", "made", "summary")}
        nd["music"] = music_parts(per)
        self.add_draft(nd, f"You changed the music under shot {i + 1}.")

    def on_music_card(self, m):
        """The owner fills in where a track comes from and on what terms (kept beside the file)."""
        path = Path(m.get("path", ""))
        if not path.exists() or path.suffix.lower() not in AUDIO_EXT:
            return
        card_path = Path(str(path) + ".json")
        card = self.read(card_path) or {}
        for k in ("title", "artist", "mood", "source", "licence", "licence_url", "attribution", "credit"):
            if k in m:
                card[k] = str(m[k]).strip()
        if "content_id" in m:
            card["content_id"] = bool(m["content_id"])
        if card.get("source") and not card.get("credit"):
            card["credit"] = (
                f'"{card.get("title") or path.stem}" by {card.get("artist") or "unknown"} ({card["source"]})'
            )
        card_path.write_text(json.dumps(card, indent=1, ensure_ascii=False))
        self.push_learned()
        if self.film:
            self.push()

    # filming ------------------------------------------------------------------------------------
    def on_film_open(self, _m):
        """The Film screen: devices listed, the worker started with the last choices."""
        if not self.film:
            return

        def listed():
            try:
                out = subprocess.run(
                    ["python3", str(HERE / "eiga_capture.py"), "devices"], capture_output=True, text=True, timeout=20
                ).stdout
                dev = json.loads(out or "{}")
            except Exception:
                report()
                dev = {}
            self.host.later(self.devices_found, dev)

        threading.Thread(target=listed, daemon=True).start()

    def devices_found(self, dev):
        self.devices = dev
        if not self.film:
            return
        cams, mics = dev.get("cameras") or [], dev.get("mics") or []
        cam = (
            self.cfg.get("camera")
            if any(c["dev"] == self.cfg.get("camera") for c in cams)
            else (cams[0]["dev"] if cams else "")
        )
        if self.cfg.get("camera") == "":
            cam = ""  # the owner chose no camera here (the camera records itself)
        mic = (
            self.cfg.get("mic")
            if any(m["name"] == self.cfg.get("mic") for m in mics)
            else (mics[0]["name"] if mics else "")
        )
        self.cap = {"camera": cam, "mic": mic, "seq": self.cap.get("seq", 0)}
        self.start_capture()
        try:
            pw = EYE_PASS.read_text().strip()
        except OSError:
            pw = ""
        self.host.js(
            "showDevices",
            {
                "cameras": cams,
                "mics": mics,
                "camera": cam,
                "mic": mic,
                "phone_frame": f"{EYE}/film/frame.jpg?pass={pw}" if pw else "",
            },
        )

    def start_capture(self):
        assert self.film is not None
        (self.film / "edit").mkdir(exist_ok=True)
        (self.film / "edit" / "capture.json").write_text(json.dumps(self.cap))
        if not self.capture or self.capture.poll() is not None:
            (self.film / "edit" / "live.json").unlink(missing_ok=True)
            log = open(self.film / "edit" / "worker.log", "ab")  # noqa: SIM115 (the worker keeps it)
            self.capture = subprocess.Popen(
                ["python3", str(HERE / "eiga_capture.py"), str(self.film), str(os.getpid())],
                stdout=log,
                stderr=log,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.live_seen = 0
        self.jobs["live"] = {"status": self.film / "edit" / "live.json", "live": True}
        self.tick_soon()

    def on_film_device(self, m):
        if not self.film or self.cap.get("do") == "record":
            return
        for k in ("camera", "mic"):
            if k in m:
                self.switch(k, m[k])
        self.push_kit()

    def on_film_close(self, _m):
        self.stop_capture()

    def stop_capture(self):
        if self.capture and self.film:
            if self.cap.get("do") == "record":
                self.on_film_stop({})
            (self.film / "edit" / "capture.json").write_text(json.dumps({"do": "quit"}))
        self.capture = None
        self.jobs.pop("live", None)

    def eye(self, path, body=None):
        """Ask Kūhaku's eye (the phone page's server) something; {} when it is not there."""
        import urllib.request

        try:
            req = urllib.request.Request(
                EYE + path,
                data=json.dumps(body).encode() if body is not None else None,
                headers={"X-Eye-Pass": EYE_PASS.read_text().strip()},
            )
            with urllib.request.urlopen(req, timeout=2) as r:
                return json.loads(r.read() or b"{}")
        except (OSError, ValueError):  # the eye is not running, or not on this Kūhaku yet
            return {}

    def on_film_record(self, _m):
        if not self.film or self.cap.get("do") == "record":
            return
        n = 1 + sum(1 for t in self.meta["takes"] if t.get("filmed"))
        take = f"Take {n}"
        while (self.film / "footage" / f"{take}.mp4").exists():
            n += 1
            take = f"Take {n}"
        phone = self.eye("/film/status")
        self.cap.update(seq=self.cap.get("seq", 0) + 1, do="record", take=take)
        self.start_capture()
        self.meta["recording"] = {
            "take": take,
            "since": time.time(),
            "markers": [],
            "phone": bool(phone.get("phone")),
            "phone_last": phone.get("last_clip", ""),
        }
        if phone.get("phone"):
            self.eye("/film/do", {"do": "record"})
        self.push()

    def on_film_stop(self, _m):
        if not self.film or self.cap.get("do") != "record":
            return
        self.cap.update(seq=self.cap["seq"] + 1, do="stop")
        self.start_capture()
        rec = self.meta.get("recording") or {}
        if rec.get("phone"):
            self.eye("/film/do", {"do": "stop"})
            rec["waiting_phone"] = time.time()
        self.save()

    def on_film_marker(self, _m):
        rec = self.meta.get("recording")
        if rec and self.cap.get("do") == "record":
            rec["markers"].append(round(time.time() - rec["since"], 1))
            self.host.js("toast", {"text": f"Marked {clock(rec['markers'][-1])}"})

    def live_tick(self, live):
        """What the filming worker and the phone say; finished recordings become takes."""
        rec = self.meta.get("recording") or {}
        done = live.get("done") or []
        for d in done:
            if d["seq"] <= self.live_seen:
                continue
            self.live_seen = d["seq"]
            if d.get("file") and Path(d["file"]).exists():
                self.add_takes([Path(d["file"])], filmed=True, markers=rec.get("markers") or [])
            if not rec.get("phone"):
                self.meta.pop("recording", None)
                self.save()
        if rec.get("waiting_phone"):
            st = self.eye("/film/status")
            clip = st.get("last_clip", "")
            if clip and clip != rec.get("phone_last") and Path(clip).exists():
                main = next(
                    (t for t in reversed(self.meta["takes"]) if t.get("filmed") and t.get("name") == rec["take"]), None
                )
                self.add_takes(
                    [Path(clip)], filmed=True, angle_of=main["id"] if main else "", name=f"{rec['take']}, iPhone"
                )
                self.meta.pop("recording", None)
                self.save()
            elif time.time() - rec["waiting_phone"] > 900:
                self.meta.pop("recording", None)
                self.save()
                self.host.js("toast", {"text": "The phone's clip did not arrive."})
        now = time.time()
        if now - self.phone.get("_at", 0) > 1.5:
            self.phone = {**self.eye("/film/status"), "_at": now}
        self.host.js(
            "live",
            {
                **live,
                "phone": {k: v for k, v in self.phone.items() if k != "_at"},
                "take": rec.get("take", ""),
                "markers": len(rec.get("markers") or []),
            },
        )

    def on_rule_remove(self, m):
        key = "music_rules" if m.get("kind") == "music" else "rules"
        i = int(m.get("i", -1))
        if 0 <= i < len(self.cfg[key]):
            del self.cfg[key][i]
            self.save_cfg()
        self.push_learned()

    def on_rule_add(self, m):
        key = "music_rules" if m.get("kind") == "music" else "rules"
        text = (m.get("text") or "").strip()
        if text and text not in self.cfg[key]:
            self.cfg[key].append(text)
            self.save_cfg()
        self.push_learned()

    def on_learned(self, _m):
        self.scan_music()
        self.push_learned()

    def on_publish_plan(self, _m):
        if (self.meta.get("final") or {}).get("state") == "done":
            self.ask_claude("Preparing the upload", self.plan_publish)

    def on_stills(self, _m):
        d = self.final_draft()
        if d and self.film:
            (self.film / "edit" / "stills.status.json").unlink(missing_ok=True)
            self.run(
                "stills",
                ["stills", str(self.film), str(d["n"])],
                self.film / "edit" / "stills.status.json",
                stills=True,
            )

    def on_upload(self, m):
        if not self.film or (self.meta.get("final") or {}).get("state") != "done":
            return
        f = self.meta["final"]
        thumb = m.get("thumbnail") or ""
        if thumb:  # a full-quality thumbnail from the final film, at the moment of the chosen still
            at = float(Path(thumb).stem)
            out = self.film / "renders" / "thumbnail.jpg"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-y",
                    "-ss",
                    f"{at:.2f}",
                    "-i",
                    str(self.film / "renders" / f["name"]),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=1280:-2",
                    "-q:v",
                    "2",
                    str(out),
                ],
                capture_output=True,
                timeout=60,
            )
            thumb = str(out) if out.exists() else ""
        job = {
            "video": str(self.film / "renders" / f["name"]),
            "title": (m.get("title") or self.meta.get("name") or "")[:100],
            "description": m.get("description") or "",
            "tags": [t.strip() for t in (m.get("tags") or "").split(",") if t.strip()],
            "thumbnail": thumb,
            "visibility": m.get("visibility") or "PRIVATE",
        }
        (self.film / "edit" / "youtube.json").write_text(json.dumps(job, indent=1, ensure_ascii=False))
        pub = self.meta.setdefault("publish", {})
        pub.update(
            title=job["title"],
            description=job["description"],
            tags=", ".join(job["tags"]),
            visibility=job["visibility"],
        )
        self.meta["youtube"] = {"state": "working", "visibility": job["visibility"]}
        self.save()
        (self.film / "edit" / "youtube.status.json").unlink(missing_ok=True)
        self.run("youtube", [], self.film / "edit" / "youtube.status.json", youtube=True, script="eiga_youtube.py")
        self.push(screen="publish")

    def on_final(self, m):
        d = self.last_draft()
        if not d or not self.film:
            return
        quality = m.get("quality") if m.get("quality") in ("4k", "1080p") else "4k"
        name = f"{safe_name(self.meta['name'])}.mp4"
        edit = self.edit_of(d)
        job = {
            "name": name,
            "quality": quality,
            "edit": edit,
            "srt": srt(edit["shots"], self.words) if m.get("captions", True) else None,
        }
        (self.film / "edit" / "final.json").write_text(json.dumps(job, indent=1))
        record = self.music_record(d)
        (self.film / "renders" / f"{Path(name).stem} - music and rights.txt").write_text(self.record_text(record, name))
        self.meta["final"] = {
            "draft": d["n"],
            "quality": quality,
            "name": name,
            "state": "working",
            "music": record,
            "record": f"{Path(name).stem} - music and rights.txt",
        }
        self.save()
        (self.film / "edit" / "final.status.json").unlink(missing_ok=True)
        self.push(screen="finish")
        self.run("final", ["final", str(self.film)], self.film / "edit" / "final.status.json", final=True)

    def on_folder(self, m):
        if self.film:
            sub = {"renders": "renders", "film": ""}.get(m.get("which"), "")
            self.host.show_folder(self.film / sub)

    def on_forget(self, m):
        self.cfg["recent"] = [p for p in self.cfg["recent"] if p != m.get("path")]
        self.save_cfg()
        self.films()

    # films ------------------------------------------------------------------------------------
    def films(self):
        root = Path(self.cfg["root"]).expanduser()
        seen, rows = set(), []
        paths = [Path(p) for p in self.cfg["recent"]]
        if root.is_dir():
            paths += sorted((p for p in root.iterdir() if (p / "film.json").exists()), key=lambda p: -p.stat().st_mtime)
        for p in paths:
            if str(p) in seen:
                continue
            seen.add(str(p))
            try:
                meta = json.loads((p / "film.json").read_text())
            except (OSError, ValueError):
                if not on_drive(p):  # gone for good, not just unplugged: forget it
                    self.cfg["recent"] = [r for r in self.cfg["recent"] if r != str(p)]
                    self.save_cfg()
                    continue
                rows.append({"path": str(p), "name": p.name, "state": "Connect the drive to open", "away": True})
                continue
            rows.append(
                {
                    "path": str(p),
                    "name": meta.get("name") or p.name,
                    "state": self.state_line(meta),
                    "when": (p / "film.json").stat().st_mtime,
                }
            )
        self.host.js(
            "showFilms",
            {
                "films": rows,
                "root": str(root).replace(str(HOME), "~", 1),
                "setup_done": bool(self.cfg.get("setup_done")),
                "prompter": self.cfg.get("prompter") or {},
            },
        )

    @staticmethod
    def state_line(meta):
        if (meta.get("final") or {}).get("state") == "done":
            return "Finished"
        if meta.get("drafts"):
            return f"Review, draft {meta['drafts'][-1]['n']}"
        n = len(meta.get("takes") or [])
        return f"{n} take{'s' if n != 1 else ''}" if n else "New"

    def open_film(self, path):
        self.close_film()
        self.film = path
        self.meta = json.loads((path / "film.json").read_text())
        for k in ("takes", "drafts", "comments"):
            self.meta.setdefault(k, [])
        self.cfg["recent"] = [str(path)] + [p for p in self.cfg["recent"] if p != str(path)][:20]
        self.save_cfg()
        # pick up work that was running when the window closed
        for t in self.meta["takes"]:
            if t.get("state") == "working":
                self.watch_take(t)
        for d in self.meta["drafts"]:
            if d.get("state") == "composing":
                out = path / "music" / f"Score for draft {d['n']}.wav"
                self.jobs[f"score-{d['n']}"] = {"status": out.with_suffix(".status.json"), "score": d["n"]}
            if d.get("state") == "working":
                self.jobs[f"draft-{d['n']}"] = {
                    "status": path / "edit" / f"draft-{d['n']}.status.json",
                    "draft": d["n"],
                }
        if (self.meta.get("final") or {}).get("state") == "working":
            self.jobs["final"] = {"status": path / "edit" / "final.status.json", "final": True}
        if (self.meta.get("youtube") or {}).get("state") == "working":
            self.jobs["youtube"] = {"status": path / "edit" / "youtube.status.json", "youtube": True}
        self.tick_soon()
        self.push(screen=self.first_screen())

    def first_screen(self):
        if self.meta.get("youtube") or self.meta.get("publish"):
            return "publish"
        if (self.meta.get("final") or {}).get("state") in ("working", "done"):
            return "finish"
        if self.meta["drafts"]:
            return "review"
        return "takes" if self.meta["takes"] else "script"

    def close_film(self):
        self.stop_capture()
        self.stop_setup()
        self.film, self.meta, self.jobs, self.busy = None, {}, {}, ""

    def save(self):
        if not self.film:
            return
        path = self.film / "film.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.meta, indent=1, ensure_ascii=False))
        os.replace(tmp, path)

    # takes ------------------------------------------------------------------------------------
    def add_takes(self, paths, filmed=False, markers=None, angle_of="", name=""):
        if not self.film or not paths:
            return
        files: list[Path] = []
        for p in paths:
            if p.is_dir():
                files += sorted(q for q in p.rglob("*") if q.suffix.lower() in VIDEO_EXT | AUDIO_EXT)
            elif p.suffix.lower() in VIDEO_EXT | AUDIO_EXT:
                files.append(p)
        have = {t["src"] for t in self.meta["takes"]}
        new = []
        n = max((int(t["id"][1:]) for t in self.meta["takes"]), default=0)
        for f in files:
            if str(f) in have:
                continue
            n += 1
            t = {
                "id": f"t{n}",
                "src": str(f),
                "name": name or take_name(f),
                "added": time.strftime("%Y-%m-%d %H:%M"),
                "state": "working",
                "sound_only": f.suffix.lower() in AUDIO_EXT,
            }
            if filmed:
                t["filmed"] = True
                if markers:
                    t["markers"] = markers
                if angle_of:
                    t["angle_of"] = angle_of
            self.meta["takes"].append(t)
            new.append(t)
        if not new:
            self.host.js("toast", {"text": "No new video or sound files there."})
            return
        self.save()
        ids = [t["id"] for t in new]
        self.run(f"takes-{ids[0]}", ["takes", str(self.film), *ids], None, takes=ids)
        for t in new:
            self.watch_take(t)
        self.push(screen=None if filmed else "takes")

    def watch_take(self, t):
        assert self.film is not None
        self.jobs[f"take-{t['id']}"] = {
            "status": self.film / "edit" / "takes" / t["id"] / "status.json",
            "take": t["id"],
        }

    def take_view(self, t, sync, used_by):
        assert self.film is not None
        d = self.film / "edit" / "takes" / t["id"]
        info = self.read(d / "probe.json") or {}
        lv = self.read(d / "levels.json") or {}
        vd = self.read(d / "verdict.json") or {}
        said = self.read(d / "words.json") or {}
        st = self.read(d / "status.json") or {}
        v = info.get("video") or {}
        m = sync.get(t["id"])
        row = {
            "id": t["id"],
            "name": t.get("name") or take_name(t["src"]),
            "file": t["src"].replace(str(HOME), "~", 1),
            "state": "failed" if st.get("error") else t.get("state", "done"),
            "step": st.get("step", ""),
            "p": st.get("p", 0),
            "error": st.get("error", ""),
            "duration": info.get("duration", 0),
            "made": (info.get("made") or t.get("added", ""))[:16].replace("T", " "),
            "camera": " ".join(
                x
                for x in (
                    info.get("device") or "",
                    f"{v.get('width')}×{v.get('height')}" if v else "",
                    f"{v.get('fps')} fps" if v else "",
                )
                if x
            ),
            "sound_only": bool(t.get("sound_only")),
            "used_by": used_by.get(t["id"], ""),
            "sync": f"with {m['audio']}, {'sure' if m['z'] > 8 else 'likely'}" if m else "",
            "mic": m["audio"] if m else "",
            "peak": lv.get("peak"),
            "gap": lv.get("gap"),
            "sound_from": lv.get("from", ""),
            "verdict": vd.get("verdict", ""),
            "why": vd.get("why", ""),
            "words": len(said.get("words") or []),
            "text": " ".join(w[2] for w in (said.get("words") or [])[:60]),
            "thumb": self.host.url_for(d / "thumb.jpg") if (d / "thumb.jpg").exists() else "",
            "proxy": self.host.url_for(d / "proxy.mp4") if (d / "proxy.mp4").exists() else "",
            "wave": self.read(d / "wave.json") or [],
        }
        return row

    def words(self, tid):
        """The words said in a take, on the take's own timeline."""
        if not self.film:
            return []
        said = self.read(self.film / "edit" / "takes" / tid / "words.json") or {}
        return said.get("words") or []

    def durations(self):
        assert self.film is not None
        out = {}
        for t in self.meta["takes"]:
            info = self.read(self.film / "edit" / "takes" / t["id"] / "probe.json") or {}
            out[t["id"]] = info.get("duration") or 0
        return out

    # jobs -------------------------------------------------------------------------------------
    def run(self, key, args, status, script="eiga_media.py", **more):
        """Start a worker (eiga_media.py with the venv's numpy and Whisper; eiga_youtube.py with the
        system Python, which drives Mado) in its own capped process."""
        if script in ("eiga_media.py", "eiga_score.py"):
            py = str(VENV_PY) if VENV_PY.exists() else sys.executable
            argv = [py, str(HERE / script), *args]
        else:
            argv = ["python3", str(HERE / script), str(self.film)]
        try:
            from kuhaku_cap import capped

            argv = capped(argv)
        except Exception:
            report()
        log = (self.film / "edit" / "worker.log") if self.film else MUSIC_CACHE.with_suffix(".log")
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "ab") as out:
            subprocess.Popen(argv, stdout=out, stderr=out, stdin=subprocess.DEVNULL, start_new_session=True)
        if status:
            self.jobs[key] = {"status": status, **more}
        self.tick_soon()

    def tick_soon(self):
        if not self.ticking and self.jobs:
            self.ticking = True
            self.host.later_ms(400, self.tick)

    def tick(self):
        """Read every running job's status; push what moved. Runs only while something runs."""
        self.ticking = False
        changed, progress = False, []
        if "music" in self.jobs:  # the library is not a film's: it may run with no film open
            st = self.read(self.jobs["music"]["status"]) or {}
            if st.get("done"):
                del self.jobs["music"]
                self.push_learned()
                if self.film:
                    changed = True
        if not self.film:
            if self.jobs:
                self.ticking = True
                self.host.later_ms(800, self.tick)
            return False
        for key, job in list(self.jobs.items()):
            st = self.read(job["status"]) or {}
            if "take" in job:
                t = next((t for t in self.meta["takes"] if t["id"] == job["take"]), None)
                if not t:
                    del self.jobs[key]
                    continue
                progress.append({"take": t["id"], "step": st.get("step", "Waiting"), "p": st.get("p", 0)})
                if st.get("done"):
                    t["state"] = "failed" if st.get("error") else "done"
                    del self.jobs[key]
                    changed = True
            elif "draft" in job:
                d = next((d for d in self.meta["drafts"] if d["n"] == job["draft"]), None)
                progress.append({"draft": job["draft"], "step": st.get("step", "Waiting"), "p": st.get("p", 0)})
                if st.get("done") and d:
                    d["state"] = "failed" if st.get("error") else "done"
                    d["error"] = st.get("error", "")
                    del self.jobs[key]
                    changed = True
            elif "final" in job:
                progress.append({"final": True, "step": st.get("step", "Waiting"), "p": st.get("p", 0)})
                if st.get("done"):
                    f = self.meta.setdefault("final", {})
                    f["state"] = "failed" if st.get("error") else "done"
                    f["error"] = st.get("error", "")
                    del self.jobs[key]
                    changed = True
                    if f["state"] == "done":
                        self.learn_later()
            elif "youtube" in job:
                y = self.meta.setdefault("youtube", {})
                progress.append({"youtube": True, "step": st.get("step", "Waiting"), "p": st.get("p", 0)})
                if st.get("url"):
                    y["url"] = st["url"]
                if st.get("done"):
                    y["state"] = "failed" if st.get("error") else "done"
                    y["error"] = st.get("error", "")
                    del self.jobs[key]
                    changed = True
            elif "live" in job:
                if self.capture and self.capture.poll() is None:
                    self.live_tick(st)
                else:
                    del self.jobs[key]
            elif "score" in job:
                progress.append({"draft": job["score"], "step": st.get("step", "Composing"), "p": st.get("p", 0)})
                if st.get("done"):
                    del self.jobs[key]
                    d = next((d for d in self.meta["drafts"] if d["n"] == job["score"]), None)
                    if d and st.get("error"):
                        d.update(state="failed", error="The music could not be composed: " + st["error"])
                        changed = True
                    elif d:
                        self.render_draft(d["n"])
                        changed = True
            elif "stills" in job and st.get("done"):
                del self.jobs[key]
                changed = True
        if changed:
            self.save()
            self.push()
        elif progress:
            self.host.js("progress", progress)
        if self.jobs:
            self.ticking = True
            self.host.later_ms(500, self.tick)
        return False

    # Claude -----------------------------------------------------------------------------------
    def ask_claude(self, line, work):
        if self.busy:
            return
        self.busy = line
        self.push()
        film = self.film

        def run():
            err = ""
            try:
                work()
            except Exception as e:
                report()
                err = str(e)

            def back():
                if self.film != film:
                    return
                if self.busy == line:  # a job it started (composing) may have taken the line over
                    self.busy = ""
                self.push()
                if err:
                    self.host.js("toast", {"text": f"Claude could not do it: {err[:160]}"})

            self.host.later(back)

        threading.Thread(target=run, daemon=True).start()

    def claude(self, prompt, system, schema, timeout=900):
        if accounts.kind(accounts.pick(purpose="home")) != "claude":
            return accounts.ask(prompt, system, purpose="home", timeout=timeout, schema=schema)
        exe = shutil.which("claude") or str(HOME / ".local/bin/claude")
        r = subprocess.run(
            [
                exe,
                "-p",
                "--system-prompt",
                system,
                "--tools",
                "",
                "--model",
                MODEL,
                "--no-session-persistence",
                "--output-format",
                "json",
                "--json-schema",
                json.dumps(schema),
            ],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(HOME),
            env=accounts.env(purpose="home"),
        )
        out = json.loads(r.stdout or "{}")
        if out.get("is_error") or not out.get("structured_output"):
            raise RuntimeError((out.get("result") or r.stderr or "no answer")[:200])
        return out["structured_output"]

    def material(self):
        """The takes as Claude reads them: what each is, and its words in timed phrases."""
        assert self.film is not None
        sync = self.read(self.film / "edit" / "sync.json") or {}
        mics = {m["audio"] for m in sync.values()}
        parts = []
        for t in self.meta["takes"]:
            if t["id"] in mics or t.get("state", "done") != "done":
                continue  # a mic recording is heard through its camera take
            d = self.film / "edit" / "takes" / t["id"]
            info = self.read(d / "probe.json") or {}
            vd = self.read(d / "verdict.json") or {}
            kind = "sound only" if not info.get("video") else "picture and voice"
            said = self.words(t["id"])
            head = f"## Take {t['id']} ({t.get('name')}), {info.get('duration', 0):.1f} s, {kind}; verdict: {vd.get('verdict', '?')} ({vd.get('why', '')})"
            if t.get("angle_of"):
                head += f"; a second angle (the phone) of take {t['angle_of']}, started together with it"
            if t.get("markers"):
                head += "; the owner marked moments at " + ", ".join(clock(x) for x in t["markers"])
            if not said:
                parts.append(head + "\n(no words: use it as a picture over voice)")
                continue
            parts.append(head + "\n" + "\n".join(f"[{a:.2f}-{b:.2f}] {t}" for a, b, t in phrases(said)))
        return "\n\n".join(parts)

    def brief_text(self):
        b = self.meta.get("brief") or {}
        ln = self.meta.get("length") or {}
        length = {
            "about": f"about {ln.get('min', 0)} s",
            "between": f"between {ln.get('min', 0)} and {ln.get('max', 0)} s",
        }.get(str(ln.get("mode")), "whatever the material needs")
        if b.get("length") == "shorter":
            length += ", rather shorter"
        elif b.get("length") == "longer":
            length += ", rather longer"
        lines = [
            f"Film: {self.meta.get('name')}",
            f"What it is for: {self.meta.get('purpose') or 'not said'}",
            f"Length: {length}",
            f"Pace: {b.get('pace') or 'calm'}",
        ]
        music = b.get("music") or "auto"
        if music == "none":
            lines.append("Music: none")
        elif music == "compose":
            lines.append("Music: an original score is composed for this cut (you only cut; the score is planned after)")
        elif music == "track" and b.get("track"):
            lines.append(f"Music: only {Path(b['track']).stem}, under the whole film (silence where it fits better)")
        else:
            lines.append("Music: choose it from the library, per part of the film")
        for k, label in (("keep", "Must keep"), ("leave", "Leave out"), ("else", "Also")):
            if b.get(k):
                lines.append(f"{label}: {b[k]}")
        if (self.meta.get("script") or "").strip():
            lines.append(
                "The script the takes were filmed from (the order and the intent; what was really said wins):\n"
                + self.meta["script"].strip()
            )
        return "\n".join(lines)

    SHOTS = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "take": {"type": "string"},
                "a": {"type": "number", "description": "in, seconds on the take's timeline"},
                "b": {"type": "number", "description": "out, seconds on the take's timeline"},
                "over": {
                    "type": "object",
                    "description": "optional: another take's picture shown over this voice (B-roll)",
                    "properties": {"take": {"type": "string"}, "at": {"type": "number"}},
                    "required": ["take", "at"],
                },
                "why": {"type": "string"},
            },
            "required": ["take", "a", "b", "why"],
        },
    }

    MUSIC = {
        "type": "array",
        "description": "music under the film, as parts over runs of shots (1-based, inclusive); leave out what has no music",
        "items": {
            "type": "object",
            "properties": {
                "from_shot": {"type": "integer"},
                "to_shot": {"type": "integer"},
                "track": {"type": "string", "description": "a track id from the library"},
                "why": {"type": "string"},
            },
            "required": ["from_shot", "to_shot", "track", "why"],
        },
    }

    def music_text(self):
        """The library and the owner's music taste, as Claude reads them."""
        b = self.meta.get("brief") or {}
        if (b.get("music") or "auto") in ("none", "compose"):
            return ""
        lib = self.library()
        if b.get("music") == "track" and b.get("track"):
            lib = [t for t in lib if t["path"] == b["track"]] or lib
        if not lib:
            return ""
        lines = []
        for t in lib:
            shape = "".join(str(e) for e in t.get("energy") or [])
            lines.append(
                f"{t['id']}: {t['title']}"
                + (f" by {t['artist']}" if t.get("artist") else "")
                + (f" ({t['mood']})" if t.get("mood") else "")
                + f"; {clock(t.get('duration', 0))}, {t.get('bpm') or '?'} bpm, {t.get('beat', '')}, energy across the track {shape} (0-9)"
                + ("; may draw a Content ID claim" if t.get("content_id") else "")
            )
        out = "# Music library\n\n" + "\n".join(lines)
        out += "\n\n# The owner's music taste, learned\n\n" + "\n".join(f"- {r}" for r in self.cfg["music_rules"])
        if self.cfg["music_log"]:
            out += "\n\n# Music the owner changed by hand (learn from it)\n\n" + "\n".join(
                f"- {x}" for x in self.cfg["music_log"][-15:]
            )
        return out

    def system(self):
        rules = "\n".join(f"- {r}" for r in self.cfg["rules"])
        return (
            "You are the editor of a short film made by one person talking to a camera. You get the takes as "
            "timed phrases (seconds on each take's own timeline) and you return the cut as a list of shots in "
            "order. A shot plays take `take` from `a` to `b`. Pick the best delivery of each line (later takes "
            "are often better; avoid stumbles, repeats and false starts), keep the story clear and the film "
            "inside the asked length. Cut on phrase edges; the app snaps to exact word edges. To show another "
            "take's picture over a voice (B-roll, or to hide a jump between takes), give `over`. Write `why` "
            "as a few plain words. When there is a music library, also choose the music: parts over runs of "
            "shots, each with one track that fits that part's mood and pace, or no music where silence serves "
            "better; follow the owner's music taste.\n\nThe owner's cutting rules, learned from earlier notes; "
            "follow them:\n" + rules
        )

    def first_cut(self):
        mat = self.material()
        if not mat:
            raise RuntimeError("no finished takes yet")
        prompt = f"{self.brief_text()}\n\n# Takes\n\n{mat}\n\n{self.music_text()}\n\nCut the first draft."
        schema = {
            "type": "object",
            "properties": {"shots": self.SHOTS, "music": self.MUSIC, "summary": {"type": "string"}},
            "required": ["shots", "summary"],
        }
        ans = self.claude(prompt, self.system(), schema)
        self.host.later(self.new_draft, ans.get("shots"), ans.get("summary", ""), [], [], ans.get("music"))

    def revise(self):
        d = self.last_draft()
        if not d:
            return
        notes = [c for c in self.meta["comments"] if c["state"] == "open"]
        tl = timeline(d["shots"])
        cut_lines = []
        for i, (s, (t0, t1)) in enumerate(zip(d["shots"], tl, strict=True), 1):
            said = " ".join(w[2] for w in self.words(s["take"]) if w[0] >= s["a"] - 0.02 and w[1] <= s["b"] + 0.05)
            over = f" over picture {s['over']['take']}@{s['over']['at']}" if s.get("over") else ""
            cut_lines.append(
                f"Shot {i} [{clock(t0)}-{clock(t1)} in the film] take {s['take']} {s['a']:.2f}-{s['b']:.2f}{over}: {said}"
            )
        ids = {t["path"]: t["id"] for t in self.library()}
        for p in d.get("music") or []:
            cut_lines.append(
                f"Music: shots {p['from'] + 1}-{p['to'] + 1}: {ids.get(p['track'], Path(p['track']).stem)}"
            )
        note_lines = [
            f"{c['id']}: "
            + (f"at {clock(c['t'])}, shot {c['shot']}: " if c.get("shot") else "whole film: ")
            + c["text"]
            for c in notes
        ]
        prompt = (
            f"{self.brief_text()}\n\n# Takes\n\n{self.material()}\n\n# Draft {d['n']}\n\n"
            + "\n".join(cut_lines)
            + "\n\n# The owner's notes on this draft\n\n"
            + "\n".join(note_lines)
            + f"\n\n{self.music_text()}"
            + "\n\nMake the next draft: act on every note. Reply to each note in one short plain sentence saying what you changed "
            "(or why not). If a note states a lasting preference that should hold for every film, add it to `rules` "
            "(cutting) or `music_rules` (music) in a few words; otherwise leave them empty."
        )
        schema = {
            "type": "object",
            "properties": {
                "shots": self.SHOTS,
                "replies": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}, "reply": {"type": "string"}},
                        "required": ["id", "reply"],
                    },
                },
                "rules": {"type": "array", "items": {"type": "string"}},
                "music_rules": {"type": "array", "items": {"type": "string"}},
                "music": self.MUSIC,
                "summary": {"type": "string"},
            },
            "required": ["shots", "replies", "summary"],
        }
        ans = self.claude(prompt, self.system(), schema)
        rules = [("rules", r) for r in ans.get("rules") or []] + [
            ("music_rules", r) for r in ans.get("music_rules") or []
        ]
        self.host.later(
            self.new_draft, ans.get("shots"), ans.get("summary", ""), ans.get("replies") or [], rules, ans.get("music")
        )

    def new_draft(self, shots, summary, replies, rules=None, music=None):
        if not self.film:
            return
        takes = {t["id"] for t in self.meta["takes"]}
        clean = clean_edit(shots, takes, self.words, self.durations())
        if not clean:
            self.host.js("toast", {"text": "Claude's cut came back empty; try again."})
            return
        n = (self.meta["drafts"][-1]["n"] + 1) if self.meta["drafts"] else 1
        by_id = {r["id"]: r["reply"] for r in replies}
        for c in self.meta["comments"]:
            if c["state"] == "open" and c["id"] in by_id:
                c.update(state="done", reply=by_id[c["id"]], done_in=n)
        for key, r in rules or []:
            r = r.strip()
            if r and r not in self.cfg[key]:
                self.cfg[key].append(r)
        if rules:
            self.save_cfg()
        ids = {t["id"]: t["path"] for t in self.library()}
        b = self.meta.get("brief") or {}
        per: list = [None] * len(clean)
        why = {}
        if b.get("music") != "none":
            for p in music or []:
                track = ids.get(str(p.get("track")))
                if not track:
                    continue
                for i in range(max(1, int(p.get("from_shot", 1))) - 1, min(len(clean), int(p.get("to_shot", 0)))):
                    per[i] = track
                    why[i] = p.get("why", "")
            if b.get("music") == "track" and b.get("track") and not any(per):
                per = [b["track"]] * len(clean)
        if b.get("music") == "compose":
            self.compose(clean, summary)
            return
        self.add_draft({"shots": clean, "music": music_parts(per, why)}, summary)

    def on_compose(self, _m):
        """Compose a score for the last draft's cut (from Review)."""
        d = self.last_draft()
        if d:
            self.meta.setdefault("brief", {})["music"] = "compose"
            self.save()
            self.compose(d["shots"], "An original score, composed for this cut.")

    def compose(self, shots, summary):
        """Claude plans a score for this cut; the builder renders it; then the draft renders."""
        film = self.film

        def work():
            plan = score_plan(self.plan_score(shots), shots)
            self.host.later(self.composed, film, shots, plan, summary)

        if self.busy:  # called from inside a Claude job (the cut): plan right there
            self.busy = "Composing the music"
            threading.Thread(target=self._compose_now, args=(film, shots, summary), daemon=True).start()
        else:
            self.ask_claude("Composing the music", work)

    def _compose_now(self, film, shots, summary):
        try:
            plan = score_plan(self.plan_score(shots), shots)
        except Exception as e:
            report()
            why = str(e)[:120]
            self.host.later(lambda: self.host.js("toast", {"text": f"Could not plan the music: {why}"}))
            self.host.later(self.add_draft, {"shots": shots, "music": []}, summary)
            self.host.later(lambda: setattr(self, "busy", ""))
            return
        self.host.later(self.composed, film, shots, plan, summary)

    def plan_score(self, shots):
        rows = []
        for i, (sh, (t0, t1)) in enumerate(zip(shots, timeline(shots), strict=True), 1):
            said = " ".join(w[2] for w in self.words(sh["take"]) if w[0] >= sh["a"] - 0.02 and w[1] <= sh["b"] + 0.05)
            rows.append(
                f"Shot {i} {clock(t0)}-{clock(t1)} ({t1 - t0:.1f} s): {said[:160] or '(no words: picture only)'}"
            )
        prompt = (
            f"Film: {self.meta.get('name')} ({self.meta.get('purpose') or 'no purpose given'})\n\n# The cut\n"
            + "\n".join(rows)
            + "\n\n# The owner's music taste\n"
            + "\n".join(f"- {r}" for r in self.cfg["music_rules"])
            + "\n\nPlan an original score for this cut, in sections that each end at a shot (`to_shot`, 1-based, "
            "increasing, the last one the last shot). Levels: -1 silence, 0 piano alone, 1 piano and warm pad, "
            "2 pulsing arpeggio and soft kick, 3 steady groove, 4 upbeat lift. Under talk stay at 0-2; 3-4 only where "
            "nobody speaks (a montage, the end). `riser` builds into the next section; `hits` are shots (1-based) "
            "that start with an impact. Style a: B minor, straight and easy to follow; b: D major, brighter, marimba. "
            "Tempo 70-130 bpm."
        )
        schema = {
            "type": "object",
            "properties": {
                "bpm": {"type": "number"},
                "style": {"type": "string", "enum": ["a", "b"]},
                "sections": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "to_shot": {"type": "integer"},
                            "level": {"type": "integer"},
                            "melody": {"type": "boolean"},
                            "riser": {"type": "boolean"},
                        },
                        "required": ["to_shot", "level"],
                    },
                },
                "hits": {"type": "array", "items": {"type": "integer"}},
                "why": {"type": "string"},
            },
            "required": ["bpm", "style", "sections"],
        }
        return self.claude(prompt, "You are a film composer working with a small synthesiser.", schema, timeout=300)

    def composed(self, film, shots, plan, summary):
        if self.busy == "Composing the music":
            self.busy = ""
        if self.film != film or not self.film:
            return
        n = (self.meta["drafts"][-1]["n"] + 1) if self.meta["drafts"] else 1
        music_dir = self.film / "music"
        music_dir.mkdir(exist_ok=True)
        out = music_dir / f"Score for draft {n}.wav"
        (self.film / "edit" / f"score-{n}.json").write_text(json.dumps(plan, indent=1))
        card = {
            "title": f"{self.meta.get('name')}, score (draft {n})",
            "artist": "Eiga, composed for this film",
            "mood": f"original score, {plan['bpm']:.0f} bpm, style {plan['style']}",
            "licence": "Yours: composed on this computer from scratch, no samples",
            "attribution": "none needed",
            "credit": "",
            "content_id": False,
        }
        Path(str(out) + ".json").write_text(json.dumps(card, indent=1, ensure_ascii=False))
        self.meta["drafts"].append(
            {
                "n": n,
                "shots": shots,
                "music": music_parts([str(out)] * len(shots)),
                "summary": summary,
                "made": time.strftime("%Y-%m-%d %H:%M"),
                "state": "composing",
            }
        )
        self.save()
        st = out.with_suffix(".status.json")
        st.unlink(missing_ok=True)
        self.run(
            f"score-{n}", [str(self.film / "edit" / f"score-{n}.json"), str(out)], st, script="eiga_score.py", score=n
        )
        self.push(screen="review")

    def add_draft(self, d, summary):
        assert self.film is not None
        n = (self.meta["drafts"][-1]["n"] + 1) if self.meta["drafts"] else 1
        self.meta["drafts"].append(
            {**d, "n": n, "summary": summary, "made": time.strftime("%Y-%m-%d %H:%M"), "state": "working"}
        )
        self.save()
        self.render_draft(n)
        self.push(screen="review")

    def edit_of(self, d):
        skips = {t["path"]: t.get("skip", 0) for t in self.library()}
        return {
            "shots": d["shots"],
            "music": music_cues(d.get("music"), d["shots"], skips, self.cfg.get("music_db", MUSIC_DB)),
        }

    def render_draft(self, n):
        assert self.film is not None
        d = next(d for d in self.meta["drafts"] if d["n"] == n)
        d["state"] = "working"
        (self.film / "edit" / f"draft-{n}.json").write_text(json.dumps(self.edit_of(d), indent=1))
        (self.film / "edit" / f"draft-{n}.status.json").unlink(missing_ok=True)
        self.save()
        self.run(
            f"draft-{n}", ["draft", str(self.film), str(n)], self.film / "edit" / f"draft-{n}.status.json", draft=n
        )

    def last_draft(self):
        return self.meta["drafts"][-1] if self.meta.get("drafts") else None

    def final_draft(self):
        f = self.meta.get("final") or {}
        return next((d for d in self.meta["drafts"] if d["n"] == f.get("draft")), None) or self.last_draft()

    # music ------------------------------------------------------------------------------------
    def library(self):
        """Every track in the music folders, with what Eiga heard in it and what its card says
        (a `<file>.json` beside it: title, artist, mood, credit, content_id, skip)."""
        heard = self.read(MUSIC_CACHE) or {}
        files = []
        for f in self.cfg["music_folders"] + ([str(self.film / "music")] if self.film else []):
            p = Path(f).expanduser()
            if p.is_dir():
                files += sorted(q for q in p.rglob("*") if q.suffix.lower() in AUDIO_EXT and not q.name.startswith("."))
        out = []
        for i, f in enumerate(files, 1):
            card = self.read(Path(str(f) + ".json")) or {}
            h = heard.get(str(f)) or {}
            out.append(
                {
                    "id": f"m{i}",
                    "path": str(f),
                    "title": card.get("title") or h.get("title") or f.stem,
                    "artist": card.get("artist") or h.get("artist") or "",
                    "mood": card.get("mood", ""),
                    "credit": card.get("credit", ""),
                    "source": card.get("source", ""),
                    "licence": card.get("licence", ""),
                    "licence_url": card.get("licence_url", ""),
                    "attribution": card.get("attribution", ""),
                    "original_title": card.get("original_title", ""),
                    "content_id": bool(card.get("content_id")),
                    "skip": float(card.get("skip") or 0),
                    "duration": h.get("duration", 0),
                    "bpm": h.get("bpm", 0),
                    "beat": h.get("beat", ""),
                    "energy": h.get("energy") or [],
                    "heard": bool(h),
                }
            )
        return out

    def scan_music(self):
        """Listen to new tracks in the library (tempo, energy), in the worker."""
        if "music" in self.jobs:
            return
        MUSIC_CACHE.parent.mkdir(parents=True, exist_ok=True)
        st = MUSIC_CACHE.with_suffix(".status.json")
        st.unlink(missing_ok=True)
        self.run("music", ["music", str(MUSIC_CACHE), *self.cfg["music_folders"]], st)

    def push_learned(self):
        lib = self.library()
        self.host.js(
            "showLearned",
            {
                "rules": self.cfg["rules"],
                "music_rules": self.cfg["music_rules"],
                "music_log": self.cfg["music_log"][-10:],
                "library": lib,
                "folder": str(MUSIC_DIR).replace(str(HOME), "~", 1),
                "listening": "music" in self.jobs,
            },
        )

    # learning ---------------------------------------------------------------------------------
    def learn_later(self):
        """After a film is finished: what did this film teach about the owner's taste? Runs on its own."""
        film = self.film

        def run():
            try:
                learned = self.learn()
            except Exception:
                report()
                return
            if learned and self.film == film:
                self.host.later(lambda: self.host.js("toast", {"text": "Eiga learned: " + "; ".join(learned)[:220]}))

        threading.Thread(target=run, daemon=True).start()

    def learn(self):
        d0, df = (self.meta["drafts"][0], self.final_draft()) if self.meta.get("drafts") else (None, None)
        if not d0 or not df:
            return []
        lib = {t["path"]: t["title"] for t in self.library()}

        def outline(d):
            rows = []
            for i, (sh, (t0, t1)) in enumerate(zip(d["shots"], timeline(d["shots"]), strict=True), 1):
                rows.append(f"{i}. {clock(t0)}-{clock(t1)} take {sh['take']} ({sh.get('why', '')})")
            for p in d.get("music") or []:
                rows.append(f"music shots {p['from'] + 1}-{p['to'] + 1}: {lib.get(p['track'], Path(p['track']).stem)}")
            return "\n".join(rows)

        notes = "\n".join(
            f"- draft {c['draft']}: {c['text']}" + (f" -> {c['reply']}" if c.get("reply") else "")
            for c in self.meta["comments"]
        )
        prompt = (
            f"Film: {self.meta.get('name')} ({self.meta.get('purpose') or 'no purpose given'})\n\n"
            f"# First draft\n{outline(d0)}\n\n# Final ({len(self.meta['drafts'])} drafts later)\n{outline(df)}\n\n"
            f"# The owner's notes, in order\n{notes or '(none)'}\n\n"
            "# Music changed by hand\n" + "\n".join(self.cfg["music_log"][-15:]) + "\n\n"
            "# Cutting rules so far\n" + "\n".join(f"- {r}" for r in self.cfg["rules"]) + "\n\n"
            "# Music rules so far\n" + "\n".join(f"- {r}" for r in self.cfg["music_rules"]) + "\n\n"
            "Rewrite both lists so they hold what this owner wants in every film: keep the rules that still hold, "
            "merge repeats, add what this film's notes and changes show as a lasting taste (not one-off fixes for "
            "this film), at most 14 rules each, each a short plain sentence. In `learned`, say in a few words each "
            "what is new (empty if nothing)."
        )
        schema = {
            "type": "object",
            "properties": {
                "rules": {"type": "array", "items": {"type": "string"}},
                "music_rules": {"type": "array", "items": {"type": "string"}},
                "learned": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["rules", "music_rules", "learned"],
        }
        ans = self.claude(prompt, "You keep a film editor's notebook about one owner's taste.", schema, timeout=300)
        if ans.get("rules"):
            self.cfg["rules"] = [r.strip() for r in ans["rules"] if r.strip()][:14]
        if ans.get("music_rules"):
            self.cfg["music_rules"] = [r.strip() for r in ans["music_rules"] if r.strip()][:14]
        self.save_cfg()
        return [x for x in ans.get("learned") or [] if x.strip()]

    # publishing -------------------------------------------------------------------------------
    @staticmethod
    def knowledge():
        for p in KNOWLEDGE:
            try:
                return p.read_text()[:30000]
            except OSError:
                continue
        return ""

    def music_record(self, d):
        """Which music plays where in the film, from where, on what terms: kept with the film."""
        lib = {t["path"]: t for t in self.library()}
        tl = timeline(d["shots"])
        out = []
        keys = ("title", "original_title", "artist", "source", "licence", "licence_url", "attribution", "credit")
        for p in d.get("music") or []:
            t = lib.get(p["track"]) or {"title": Path(p["track"]).stem}
            out.append(
                {
                    "start": tl[p["from"]][0],
                    "end": tl[p["to"]][1],
                    "file": p["track"],
                    **{k: t.get(k, "") for k in keys},
                    "content_id": bool(t.get("content_id")),
                }
            )
        return out

    @staticmethod
    def record_text(record, name):
        lines = [f"Music in {name}", ""]
        for r in record:
            by = f" by {r['artist']}" if r.get("artist") else ""
            lic = r.get("licence") or "not recorded"
            if r.get("licence_url"):
                lic += f" ({r['licence_url']})"
            lines += [
                f"{clock(r['start'])}-{clock(r['end'])}  {r.get('original_title') or r['title']}{by}",
                f"  Source:  {r.get('source') or 'not recorded'}",
                f"  Licence: {lic}",
                f"  Credit:  {r.get('credit') or '-'}",
                f"  Content ID: {'yes, it may be claimed' if r.get('content_id') else 'not known to be registered'}",
                f"  File:    {r['file']}",
                "",
            ]
        if not record:
            lines.append("No music.")
        return "\n".join(lines) + "\n"

    def used_music(self, d):
        lib = {t["path"]: t for t in self.library()}
        seen, out = set(), []
        for p in d.get("music") or []:
            if p["track"] not in seen:
                seen.add(p["track"])
                out.append(lib.get(p["track"]) or {"title": Path(p["track"]).stem, "credit": "", "content_id": False})
        return out

    def plan_publish(self):
        d = self.final_draft()
        if not d:
            return
        rows = []
        for i, (sh, (t0, _t1)) in enumerate(zip(d["shots"], timeline(d["shots"]), strict=True), 1):
            said = " ".join(w[2] for w in self.words(sh["take"]) if w[0] >= sh["a"] - 0.02 and w[1] <= sh["b"] + 0.05)
            rows.append(f"[{clock(t0)}] shot {i}: {said or '(no words)'}")
        length = timeline(d["shots"])[-1][1]
        music = self.used_music(d)
        known = self.knowledge()
        system = (
            "You prepare a film for YouTube for its owner: title, description, tags, and plain advice. Write in the "
            "film's own language. Advice is short, concrete and about this film; say what to do, not theory."
            + (
                "\n\nWhat is known about what works on YouTube today (use it; present it simply as how YouTube "
                "works, in your own words; never mention where it comes from, any study, dataset, company, brand or "
                "channel named in it):\n\n" + known
                if known
                else ""
            )
        )
        prompt = (
            f"Film: {self.meta.get('name')}\nWhat it is for: {self.meta.get('purpose') or 'not said'}\n"
            f"Length: {clock(length)} ({length:.0f} s)\nNow: {time.strftime('%A %Y-%m-%d %H:%M')} local time\n"
            f"Music: {', '.join(m['title'] + (' (may draw a Content ID claim)' if m.get('content_id') else '') for m in music) or 'none'}\n\n"
            "# What is said, shot by shot\n" + "\n".join(rows) + "\n\n"
            "Give three title options (best first, under 70 characters), a description (first two lines carry the "
            "point; then chapters as `00:00 Name` lines when the film is long enough for three or more chapters of "
            "10 s or more; no music credits, the app adds them), 15 to 25 tags, when to publish, recommendations "
            "(each one line, `do` or `warn`), and up to three Shorts cut from the film (start and end in seconds, "
            "a title each)."
        )
        schema = {
            "type": "object",
            "properties": {
                "titles": {"type": "array", "items": {"type": "string"}},
                "description": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "when": {"type": "string"},
                "advice": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"kind": {"type": "string", "enum": ["do", "warn"]}, "text": {"type": "string"}},
                        "required": ["kind", "text"],
                    },
                },
                "shorts": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "start": {"type": "number"},
                            "end": {"type": "number"},
                            "title": {"type": "string"},
                        },
                        "required": ["start", "end", "title"],
                    },
                },
            },
            "required": ["titles", "description", "tags", "when", "advice"],
        }
        ans = self.claude(prompt, system, schema, timeout=600)
        credits = [m["credit"] for m in music if m.get("credit")]
        desc = ans.get("description", "").strip()
        if credits:
            desc += "\n\nMusic\n" + "\n".join(credits)
        plan = {
            "titles": ans.get("titles") or [],
            "title": (ans.get("titles") or [self.meta.get("name")])[0],
            "description": desc,
            "tags": ", ".join(ans.get("tags") or []),
            "when": ans.get("when", ""),
            "advice": ans.get("advice") or [],
            "shorts": ans.get("shorts") or [],
            "visibility": "PRIVATE",
        }

        def keep():
            self.meta["publish"] = plan
            self.save()
            self.push(screen="publish")

        self.host.later(keep)

    # the page ---------------------------------------------------------------------------------
    @staticmethod
    def read(path):
        try:
            return json.loads(Path(path).read_text())
        except (OSError, ValueError):
            return None

    def push(self, screen=None):
        """The whole film as the page draws it."""
        if not self.film:
            return
        sync = self.read(self.film / "edit" / "sync.json") or {}
        used_by = {m["audio"]: vid for vid, m in sync.items()}
        takes = [self.take_view(t, sync, used_by) for t in self.meta["takes"]]
        names = {t["id"]: t["name"] for t in takes}
        lib = self.library()
        titles = {t["path"]: t["title"] for t in lib}
        drafts = []
        for d in self.meta["drafts"]:
            video = self.film / "renders" / f"draft-{d['n']}.mp4"
            shots = []
            for s, (t0, t1) in zip(d["shots"], timeline(d["shots"]), strict=True):
                said = [w for w in self.words(s["take"]) if w[0] >= s["a"] - 0.02 and w[1] <= s["b"] + 0.05]
                shots.append(
                    {
                        **s,
                        "start": t0,
                        "end": t1,
                        "name": names.get(s["take"], s["take"]),
                        "over_name": names.get((s.get("over") or {}).get("take", ""), ""),
                        "words": said,
                    }
                )
            drafts.append(
                {
                    "n": d["n"],
                    "made": d.get("made", ""),
                    "summary": d.get("summary", ""),
                    "state": d.get("state", "done"),
                    "error": d.get("error", ""),
                    "shots": shots,
                    "length": timeline(d["shots"])[-1][1] if d["shots"] else 0,
                    "video": self.host.url_for(video) if video.exists() and d.get("state") == "done" else "",
                    "wave": (self.read(video.with_suffix(".wave.json")) or []) if d.get("state") == "done" else [],
                    "music": [
                        {**p, "title": titles.get(p["track"], Path(p["track"]).stem)} for p in d.get("music") or []
                    ],
                }
            )
        stills_dir = self.film / "renders" / "stills"
        stills = (
            [{"path": str(f), "url": self.host.url_for(f)} for f in sorted(stills_dir.glob("*.jpg"))]
            if stills_dir.is_dir()
            else []
        )
        fd = self.final_draft()
        used = self.used_music(fd) if fd else []
        final = dict(self.meta.get("final") or {})
        if final.get("state") == "done":
            out = self.film / "renders" / final.get("name", "")
            final["video"] = self.host.url_for(out) if out.exists() else ""
            final["path"] = str(out).replace(str(HOME), "~", 1)
        b = self.meta.get("brief") or {}
        brief = {**b, "music_name": Path(b["music_file"]).name if b.get("music_file") else ""}
        self.host.js(
            "showFilm",
            {
                "screen": screen,
                "path": str(self.film),
                "folder": str(self.film).replace(str(HOME), "~", 1),
                "name": self.meta.get("name"),
                "purpose": self.meta.get("purpose", ""),
                "length": self.meta.get("length") or {},
                "takes": takes,
                "drafts": drafts,
                "comments": self.meta["comments"],
                "brief": brief,
                "final": final,
                "busy": self.busy,
                "rules": self.cfg["rules"],
                "music_rules": self.cfg["music_rules"],
                "library": [
                    {k: t[k] for k in ("path", "title", "artist", "mood", "content_id", "source", "licence")}
                    for t in lib
                ],
                "publish": self.meta.get("publish") or {},
                "youtube": self.meta.get("youtube") or {},
                "stills": stills,
                "stills_busy": "stills" in self.jobs,
                "used_music": [
                    {
                        k: m.get(k, "")
                        for k in (
                            "title",
                            "original_title",
                            "artist",
                            "credit",
                            "content_id",
                            "source",
                            "licence",
                            "licence_url",
                        )
                    }
                    for m in used
                ],
                "knowledge": bool(self.knowledge()),
                "recording": self.meta.get("recording") or {},
                "script": self.meta.get("script", ""),
                "prompter": self.cfg.get("prompter") or {},
                "script_v": self.meta.get("script_v", 0),
                "script_undo": "script_before" in self.meta,
                "script_chat": self.meta.get("script_chat") or [],
            },
        )
