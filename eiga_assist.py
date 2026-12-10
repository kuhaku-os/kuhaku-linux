# mypy: disable-error-code="attr-defined"
"""Eiga's kit, places and helper: what you film with, where, and Claude beside you on every screen.

The kit is what you own (cameras, microphones, lights, stands), the places are where you film (each
remembers its camera, microphone and level). Both live in Eiga's config, so they stay between films.
You can list them by hand or just say what you have; the helper turns words into kit and places,
switches the camera or microphone, sets the level, changes the script and answers questions, from
whatever screen you are on.

This is a mixin for eiga_core.Studio: it uses its host, cfg, film, meta and claude().
"""

import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from kuhaku_log import report

KINDS = ("camera", "microphone", "light", "stand", "other")
PHOTOS = Path.home() / ".local" / "share" / "kuhaku" / "eiga-places"  # pictures of the places (not the app)
KIT_PICS = "Your kit"  # the kit's own pictures are kept like a place's, under this name
PICTURE_EXT = {".jpg", ".jpeg", ".png", ".webp"}

CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "two or three plain sentences: the room as a place to film"},
        "photos": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "seen": {"type": "string"}},
                "required": ["n", "seen"],
            },
        },
        "kit": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "the kit item as listed, or what you see"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "status": {"type": "string", "enum": ["confirmed", "looks_different", "not_seen", "not_listed"]},
                    "suggest": {"type": "string", "description": "a better name (make and model) when you can tell"},
                    "note": {"type": "string"},
                },
                "required": ["name", "kind", "status"],
            },
        },
        "advice": {"type": "string", "description": "what to change in the room before filming, briefly"},
    },
    "required": ["summary", "photos", "kit", "advice"],
}

ASSIST_SYSTEM = (
    "You are the helper inside Eiga, a calm film app for one person who films themselves talking to a "
    "camera, then lets Claude cut it. You are on every screen. Answer briefly and plainly, in the language "
    "the person writes in. You can also act, with `actions`:\n"
    "- kit_add {kind, name, note}: something they own (kind: camera, microphone, light, stand, other)\n"
    "- kit_remove {name}\n"
    "- place {name, note}: where they film, described (light, windows, noise, background); it becomes "
    "the current place and remembers the camera and microphone in use\n"
    "- camera {value}: switch to a camera from the devices list (its dev, or '' for none)\n"
    "- mic {value}: switch to a microphone from the devices list (its name)\n"
    "- gain {value}: the microphone's input level in percent (10–150)\n"
    "- go {value}: open a screen (script, film, takes, cut, review, finish, publish, setup, films)\n"
    "- script {value}: replace the open film's whole script\n"
    "Only act when asked or when it clearly follows; never invent kit they did not say they own. "
    "Advice on light, sound and framing should use their kit and place. Good sound: the mic a hand "
    "away, the voice peaks about −12 dBFS, the voice 35 dB above the room. Good light: the main light "
    "in front and to one side, nothing bright behind."
)
ASSIST_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "do": {
                        "type": "string",
                        "enum": ["kit_add", "kit_remove", "place", "camera", "mic", "gain", "go", "script"],
                    },
                    "kind": {"type": "string"},
                    "name": {"type": "string"},
                    "note": {"type": "string"},
                    "value": {"type": "string"},
                },
                "required": ["do"],
            },
        },
    },
    "required": ["reply", "actions"],
}


def get_gain(mic):
    """The microphone's input level in percent, or None."""
    if not mic:
        return None
    try:
        out = subprocess.run(["pactl", "get-source-volume", mic], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"(\d+)%", out)
    return int(m.group(1)) if m else None


def set_gain(mic, pct):
    pct = max(5, min(150, int(pct)))
    subprocess.run(["pactl", "set-source-volume", mic, f"{pct}%"], capture_output=True, timeout=3)
    return pct


def auto_gain(now_pct, peak, target=-12.0):
    """The level that brings the voice's peaks to the target, from what was just heard."""
    if now_pct is None or peak is None or peak < -60:
        return None
    return max(5, min(150, round(now_pct * 10 ** ((target - peak) / 20))))


class Assist:
    assist_busy: bool = False

    # kit and places ---------------------------------------------------------------------------
    def kit_state(self):
        cfg = self.cfg
        cfg.setdefault("kit", [])
        cfg.setdefault("places", [])
        mic = cfg.get("mic", "")
        places = []
        for p in cfg["places"]:
            photos = [
                {**ph, "url": self.host.url_for(Path(ph["file"]))}
                for ph in p.get("photos", [])
                if Path(ph["file"]).exists()
            ]
            places.append({**p, "photos": photos, "checking": p["name"] in self.checking})
        kp = self.place_named(KIT_PICS)
        kit_pictures = {
            **kp,
            "photos": [
                {**ph, "url": self.host.url_for(Path(ph["file"]))}
                for ph in kp.get("photos", [])
                if Path(ph["file"]).exists()
            ],
            "checking": KIT_PICS in self.checking,
        }
        return {
            "kit": cfg["kit"],
            "kit_pictures": kit_pictures,
            "places": places,
            "place": cfg.get("place", ""),
            "gain": get_gain(mic),
            "mic": mic,
            "camera": cfg.get("camera", ""),
            "devices": getattr(self, "devices", {}) or {},
        }

    def push_kit(self):
        self.host.js("showKit", self.kit_state())

    def on_kit(self, _m):
        self.push_kit()

    def on_kit_add(self, m):
        name = (m.get("name") or "").strip()
        if not name:
            return
        kind = m.get("kind") if m.get("kind") in KINDS else "other"
        kit = self.cfg.setdefault("kit", [])
        old = next((k for k in kit if k["name"].lower() == name.lower()), None)
        if old:
            old.update(kind=kind, note=(m.get("note") or old.get("note", "")).strip())
        else:
            kit.append({"kind": kind, "name": name, "note": (m.get("note") or "").strip()})
        self.save_cfg()
        self.push_kit()

    def on_kit_remove(self, m):
        name = (m.get("name") or "").lower()
        self.cfg["kit"] = [k for k in self.cfg.get("kit", []) if k["name"].lower() != name]
        self.save_cfg()
        self.push_kit()

    def on_place_save(self, m):
        name = (m.get("name") or "").strip()
        if not name:
            return
        places = self.cfg.setdefault("places", [])
        p = next((p for p in places if p["name"].lower() == name.lower()), None)
        if not p:
            p = {"name": name}
            places.append(p)
        if m.get("note") is not None:
            p["note"] = m["note"].strip()
        self.remember_place(p)
        self.cfg["place"] = p["name"]
        self.save_cfg()
        self.push_kit()

    def remember_place(self, p):
        """The place keeps what is in use now: camera, microphone, level."""
        p["camera"] = self.cfg.get("camera", "")
        p["mic"] = self.cfg.get("mic", "")
        g = get_gain(p["mic"])
        if g is not None:
            p["gain"] = g

    def on_place_use(self, m):
        """Film here: its camera, microphone and level come back."""
        p = next((p for p in self.cfg.get("places", []) if p["name"] == m.get("name")), None)
        if not p:
            return
        self.cfg["place"] = p["name"]
        for k in ("camera", "mic"):
            if k in p:
                self.switch(k, p[k], keep_place=False)
        if p.get("gain") and p.get("mic"):
            set_gain(p["mic"], p["gain"])
        self.save_cfg()
        self.push_kit()

    def on_place_remove(self, m):
        self.cfg["places"] = [p for p in self.cfg.get("places", []) if p["name"] != m.get("name")]
        if self.cfg.get("place") == m.get("name"):
            self.cfg["place"] = ""
        self.save_cfg()
        self.push_kit()

    # pictures of a place, and Claude checking the kit in them -----------------------------------------
    checking: set = set()

    def place_named(self, name):
        if name == KIT_PICS:
            return self.cfg.setdefault("kit_pictures", {"name": KIT_PICS})
        return next((p for p in self.cfg.get("places", []) if p["name"] == name), None)

    def photo_target(self, name):
        """Where a new picture goes: the kit, a place, or (no place yet) a new place, now in use."""
        p = self.place_named(name) if name else None
        if p is None and name != KIT_PICS:
            name = name or self.cfg.get("place") or "Where I film"
            p = self.place_named(name)
            if p is None:
                self.on_place_save({"name": name, "note": ""})
                p = self.place_named(name)
        return p

    def keep_photo(self, place, src):
        """A copy of the picture beside the place's others, as a JPEG no larger than Claude needs."""
        p = self.photo_target(place)
        if not p:
            return
        place = p["name"]
        d = PHOTOS / re.sub(r"[/\\:\0]", "-", place).strip(" .")
        d.mkdir(parents=True, exist_ok=True)
        out = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{len(p.get('photos', [])) + 1}.jpg"
        r = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-i",
                str(src),
                "-vf",
                "scale='min(1600,iw)':-2",
                "-frames:v",
                "1",
                "-q:v",
                "3",
                str(out),
            ],
            capture_output=True,
            timeout=60,
        )
        if r.returncode or not out.exists():
            if Path(src).suffix.lower() in PICTURE_EXT:
                shutil.copy(src, out)
            else:
                self.host.js("toast", {"text": f"Could not read {Path(src).name}."})
                return
        p.setdefault("photos", []).append({"file": str(out), "note": ""})
        p.pop("check", None)  # the room changed: check it again
        self.save_cfg()

    def on_place_photo_add(self, m):
        place = m.get("place") or ""

        def chosen(paths):
            for f in paths:
                self.keep_photo(place, Path(f))
            self.push_kit()

        self.host.pick(chosen, accept=("image/*",))

    def on_place_photo_camera(self, m):
        """What the camera sees now, from the filming worker that is running."""
        import urllib.request

        live = self.live_now()
        if not live.get("port") or not (live.get("camera") or {}).get("dev"):
            self.host.js("toast", {"text": "No camera picture now: choose a camera in the Camera step first."})
            return
        tmp = Path(self.setup_dir) / "place.jpg"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{live['port']}/frame.jpg", timeout=5) as r:
                tmp.write_bytes(r.read())
        except OSError as e:
            self.host.js("toast", {"text": f"No picture from the camera: {e}"})
            return
        self.keep_photo(m.get("place") or "", tmp)
        self.push_kit()

    def on_place_photo_phone(self, m):
        """A picture from the iPhone's camera page (Kūhaku's eye)."""
        place = m.get("place") or ""
        eye = Path(__file__).resolve().parent / "kuhaku-eye.py"

        def run():
            try:
                out = subprocess.run(
                    ["python3", str(eye), "look"], capture_output=True, text=True, timeout=40
                ).stdout.strip()
            except (OSError, subprocess.TimeoutExpired):
                out = ""
            path = out.splitlines()[-1].strip() if out else ""

            def back():
                if path and Path(path).exists():
                    self.keep_photo(place, Path(path))
                    self.push_kit()
                else:
                    self.host.js("toast", {"text": out or "The iPhone's camera page is not open."})

            self.host.later(back)

        threading.Thread(target=run, daemon=True).start()

    def on_place_photo_note(self, m):
        p = self.place_named(m.get("place"))
        for ph in (p or {}).get("photos", []):
            if ph["file"] == m.get("file"):
                ph["note"] = (m.get("note") or "").strip()
                self.save_cfg()

    def on_place_photo_remove(self, m):
        p = self.place_named(m.get("place"))
        if not p:
            return
        p["photos"] = [ph for ph in p.get("photos", []) if ph["file"] != m.get("file")]
        Path(m.get("file") or "").unlink(missing_ok=True)
        self.save_cfg()
        self.push_kit()

    def on_place_check(self, m):
        """Claude looks at the place's pictures and checks the kit list against them."""
        p = self.place_named(m.get("place"))
        if not p or not p.get("photos") or p["name"] in self.checking:
            return
        self.checking = self.checking | {p["name"]}
        self.push_kit()
        name = p["name"]
        photos = [ph for ph in p["photos"] if Path(ph["file"]).exists()]

        def run():
            try:
                out = self.claude_sees(self.check_prompt(p, photos), [Path(ph["file"]) for ph in photos], CHECK_SCHEMA)
            except Exception as e:
                report()
                out = {"error": str(e)[:200]}

            def back():
                self.checking = self.checking - {name}
                q = self.place_named(name)
                if q is not None:
                    q["check"] = {**out, "at": time.strftime("%Y-%m-%d %H:%M")}
                    self.save_cfg()
                self.push_kit()

            self.host.later(back)

        threading.Thread(target=run, daemon=True).start()

    def check_prompt(self, p, photos):
        pics = "\n".join(
            f"{i + 1}. {ph['file']}" + (f" — the owner says: {ph['note']}" if ph.get("note") else "")
            for i, ph in enumerate(photos)
        )
        if p["name"] == KIT_PICS:
            return (
                f"These are pictures of the film kit of one person who films themselves talking to a camera.\n"
                f"Read every picture:\n{pics}\n\n"
                f"The kit they listed: {json.dumps(self.cfg.get('kit', []), ensure_ascii=False)}\n\n"
                "Check the list against the pictures and their notes. For every listed item say whether you can "
                "see it and it matches (confirmed), it looks like something else (looks_different, with what "
                "you think it is in `suggest`: make and model), or it is not in the pictures (not_seen). Add "
                "film kit you can see that is not listed (not_listed). Name make and model only when you can "
                "really tell, and say in `note` when you are unsure and what would tell it apart (a label, the "
                "plug). In `summary`, what they have and what it is good for; in `advice`, what is missing or "
                "how to use it better (light placement, mic distance, what the camera needs). `photos`: briefly "
                "what each picture shows."
            )
        return (
            f"These are pictures of a place where one person films themselves talking to a camera.\n"
            f"The place: {p['name']}. {p.get('note') or ''}\n\nRead every picture:\n{pics}\n\n"
            f"The kit they listed: {json.dumps(self.cfg.get('kit', []), ensure_ascii=False)}\n\n"
            "Check the list against what you see and against their notes on each picture. For every listed "
            "item say whether you can see it and it matches (confirmed), it looks like something else "
            "(looks_different, with what you think it is in `suggest`), or it is not in the pictures "
            "(not_seen; that is fine, it may be put away). Add film kit you can see that is not listed "
            "(not_listed): cameras, microphones, lights, stands, reflectors. Name make and model only when "
            "you can really tell, and say in `note` when you are unsure. In `photos`, say briefly what each "
            "picture shows that matters for filming. In `advice`, what to change before filming: where the "
            "light falls, windows, the background, noise (hard surfaces echo)."
        )

    def claude_sees(self, prompt, files, schema, system=""):
        """Claude, allowed to read these pictures, answering in the schema."""
        import claude_accounts as accounts

        if accounts.kind(accounts.pick(purpose="home")) != "claude":
            raise RuntimeError("Looking at pictures needs Claude as the home AI.")
        exe = shutil.which("claude") or str(Path.home() / ".local/bin/claude")
        dirs = sorted({str(f.parent) for f in files})
        r = subprocess.run(
            [
                exe,
                "-p",
                *(["--system-prompt", system] if system else []),
                "--tools",
                "Read",
                "--allowedTools",
                "Read",
                *[a for d in dirs for a in ("--add-dir", d)],
                "--model",
                "opus",
                "--no-session-persistence",
                "--output-format",
                "json",
                "--json-schema",
                json.dumps(schema),
            ],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=600,
            cwd=str(Path.home()),
            env=accounts.env(purpose="home"),
        )
        out = json.loads(r.stdout or "{}")
        if out.get("is_error") or not out.get("structured_output"):
            raise RuntimeError((out.get("result") or r.stderr or "no answer")[:200])
        return out["structured_output"]

    def on_kit_fix(self, m):
        """Take Claude's word for one item: add what it saw, or rename to what it recognised."""
        if m.get("old"):
            self.cfg["kit"] = [k for k in self.cfg.get("kit", []) if k["name"].lower() != m["old"].lower()]
        self.on_kit_add({"kind": m.get("kind"), "name": m.get("name"), "note": m.get("note") or ""})

    def current_place(self):
        return next((p for p in self.cfg.get("places", []) if p["name"] == self.cfg.get("place")), None)

    # switching, from any screen ---------------------------------------------------------------------
    def switch(self, key, value, keep_place=True):
        """Camera or microphone, wherever it is in use now (the Film screen or the setup)."""
        self.cfg[key] = value
        if getattr(self, "setup", None):
            self.setup_cap[key] = value
            self.setup_worker()
        if self.film and self.capture and self.cap.get("do") != "record":
            self.cap[key] = value
            self.start_capture()
        p = self.current_place()
        if keep_place and p:
            self.remember_place(p)
        self.save_cfg()

    def on_switch(self, m):
        if "camera" in m:
            self.switch("camera", m["camera"])
        if "mic" in m:
            self.switch("mic", m["mic"])
        self.push_kit()

    def on_gain(self, m):
        mic = self.cfg.get("mic", "")
        if not mic:
            return
        set_gain(mic, m.get("value", 100))
        p = self.current_place()
        if p:
            p["gain"] = get_gain(mic)
            self.save_cfg()
        self.push_kit()

    def on_gain_auto(self, _m):
        live = self.live_now()
        s = live.get("sound") or {}
        mic = self.cfg.get("mic", "")
        if s.get("gap") is None:
            self.host.js("toast", {"text": "Talk for a few seconds first, as you will in the take."})
            return
        new = auto_gain(get_gain(mic), s.get("peak"))
        if new is None:
            return
        set_gain(mic, new)
        p = self.current_place()
        if p:
            p["gain"] = new
            self.save_cfg()
        self.host.js("toast", {"text": f"Level set to {new} %. Talk again to check."})
        self.push_kit()

    def live_now(self):
        from pathlib import Path

        where = self.film if (self.film and self.capture) else Path(self.setup_dir) if self.setup else None
        return (self.read(where / "edit" / "live.json") or {}) if where else {}

    # the helper ---------------------------------------------------------------------------------------
    assist_pics: list = []  # pictures waiting to go with the next question

    def on_assist_pictures(self, _m):
        def chosen(paths):
            d = PHOTOS / "asked"
            d.mkdir(parents=True, exist_ok=True)
            for f in paths:
                out = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{len(self.assist_pics) + 1}.jpg"
                r = subprocess.run(
                    [
                        "ffmpeg",
                        "-hide_banner",
                        "-v",
                        "error",
                        "-y",
                        "-i",
                        str(f),
                        "-vf",
                        "scale='min(1600,iw)':-2",
                        "-frames:v",
                        "1",
                        "-q:v",
                        "3",
                        str(out),
                    ],
                    capture_output=True,
                    timeout=60,
                )
                if r.returncode and Path(f).suffix.lower() in PICTURE_EXT:
                    shutil.copy(f, out)
                if out.exists():
                    self.assist_pics = [*self.assist_pics, str(out)]
            self.push_assist()

        self.host.pick(chosen, accept=("image/*",))

    def on_assist_picture_drop(self, m):
        self.assist_pics = [f for f in self.assist_pics if f != m.get("file")]
        self.push_assist()

    def on_assist(self, m):
        text = (m.get("text") or "").strip()
        pics = list(self.assist_pics)
        if (not text and not pics) or self.assist_busy:
            return
        text = text or "What do you see? Check it against my kit and place."
        self.assist_pics = []
        chat = self.cfg.setdefault("assist_chat", [])
        chat.append({"who": "you", "text": text, "pictures": pics})
        self.cfg["assist_chat"] = chat[-40:]
        self.save_cfg()
        self.assist_busy = True
        self.push_assist()
        where = {"screen": m.get("screen") or "", "film": self.film}

        def run():
            try:
                if pics:
                    listed = "\n".join(f"{i + 1}. {f}" for i, f in enumerate(pics))
                    out = self.claude_sees(
                        self.assist_prompt(where)
                        + f"\n\nWith this question I attached pictures; read each one:\n{listed}",
                        [Path(f) for f in pics],
                        ASSIST_SCHEMA,
                        system=ASSIST_SYSTEM,
                    )
                else:
                    out = self.claude(self.assist_prompt(where), ASSIST_SYSTEM, ASSIST_SCHEMA, timeout=300)
            except Exception as e:
                report()
                out = {"reply": f"I could not answer: {str(e)[:160]}", "actions": []}
            self.host.later(self.assisted, out, where)

        threading.Thread(target=run, daemon=True).start()

    def on_assist_forget(self, _m):
        self.cfg["assist_chat"] = []
        self.save_cfg()
        self.push_assist()

    def push_assist(self):
        def view(c):
            pics = [self.host.url_for(Path(f)) for f in c.get("pictures", []) if Path(f).exists()]
            return {**c, "pictures": pics}

        self.host.js(
            "showAssist",
            {
                "chat": [view(c) for c in self.cfg.get("assist_chat", [])],
                "busy": self.assist_busy,
                "pending": [{"file": f, "url": self.host.url_for(Path(f))} for f in self.assist_pics],
            },
        )

    def assist_prompt(self, where):
        cfg = self.cfg
        devices = getattr(self, "devices", {}) or {}
        live = self.live_now()
        lines = [
            f"Now: {time.strftime('%Y-%m-%d %H:%M')}. Screen: {where['screen'] or 'films'}.",
            "Kit: " + (json.dumps(cfg.get("kit", []), ensure_ascii=False) if cfg.get("kit") else "nothing listed yet"),
            "Places: " + (json.dumps(cfg.get("places", []), ensure_ascii=False) if cfg.get("places") else "none yet"),
            f"Current place: {cfg.get('place') or 'none'}",
            "Claude's last check of the kit pictures: "
            + json.dumps((cfg.get("kit_pictures") or {}).get("check") or "none", ensure_ascii=False),
            "Devices on this computer: " + json.dumps(devices, ensure_ascii=False),
            f"In use: camera {cfg.get('camera') or 'none'}, microphone {cfg.get('mic') or 'none'}, "
            f"level {get_gain(cfg.get('mic', ''))} %",
        ]
        if live.get("sound"):
            lines.append("Sound right now: " + json.dumps(live["sound"], ensure_ascii=False))
        if self.film:
            meta = self.meta
            takes = [
                f"{t.get('name')}: {(self.read(self.film / 'edit' / 'takes' / t['id'] / 'verdict.json') or {}).get('verdict', t.get('state', ''))}"
                for t in meta.get("takes", [])
            ]
            lines += [
                f"Open film: {meta.get('name')} — {meta.get('purpose') or 'no purpose given'}",
                f"Takes: {', '.join(takes) or 'none'}; drafts: {len(meta.get('drafts', []))}",
                "Script:\n<<<\n" + (meta.get("script") or "(empty)")[:6000] + "\n>>>",
            ]
        talk = "\n\n".join(
            f"{'Me' if c['who'] == 'you' else 'You'}: {c['text']}" for c in cfg.get("assist_chat", [])[-20:]
        )
        return "\n".join(lines) + "\n\nOur talk; the last line is what I ask now:\n\n" + talk

    def assisted(self, out, where):
        self.assist_busy = False
        done = []
        go = ""
        for a in out.get("actions") or []:
            try:
                kind, val = a.get("do"), a.get("value") or ""
                if kind == "kit_add":
                    self.on_kit_add(a)
                    done.append(f"added {a.get('name')}")
                elif kind == "kit_remove":
                    self.on_kit_remove(a)
                elif kind == "place":
                    self.on_place_save(a)
                    done.append(f"place {a.get('name')}")
                elif kind in ("camera", "mic"):
                    self.switch(kind, val)
                elif kind == "gain" and self.cfg.get("mic"):
                    set_gain(self.cfg["mic"], float(re.sub(r"[^\d.]", "", val) or 100))
                    p = self.current_place()
                    if p:
                        p["gain"] = get_gain(self.cfg["mic"])
                        self.save_cfg()
                elif kind == "script" and self.film and self.film == where["film"] and val.strip():
                    self.meta["script_before"] = self.meta.get("script", "")
                    self.meta["script"] = val.strip()
                    self.meta["script_v"] = self.meta.get("script_v", 0) + 1
                    self.save()
                elif kind == "go":
                    go = val
            except Exception:
                report()
        self.cfg.setdefault("assist_chat", []).append({"who": "claude", "text": out.get("reply") or "Done."})
        self.save_cfg()
        self.push_assist()
        self.push_kit()
        if self.film:
            self.push()
        if go == "setup":
            self.on_setup_open({})
        elif go == "films":
            self.on_films({})
        elif go:
            self.host.js("goTo", {"screen": go})
