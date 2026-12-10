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
import subprocess
import threading
import time

from kuhaku_log import report

KINDS = ("camera", "microphone", "light", "stand", "other")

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
        return {
            "kit": cfg["kit"],
            "places": cfg["places"],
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
    def on_assist(self, m):
        text = (m.get("text") or "").strip()
        if not text or self.assist_busy:
            return
        chat = self.cfg.setdefault("assist_chat", [])
        chat.append({"who": "you", "text": text})
        self.cfg["assist_chat"] = chat[-40:]
        self.save_cfg()
        self.assist_busy = True
        self.push_assist()
        where = {"screen": m.get("screen") or "", "film": self.film}

        def run():
            try:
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
        self.host.js("showAssist", {"chat": self.cfg.get("assist_chat", []), "busy": self.assist_busy})

    def assist_prompt(self, where):
        cfg = self.cfg
        devices = getattr(self, "devices", {}) or {}
        live = self.live_now()
        lines = [
            f"Now: {time.strftime('%Y-%m-%d %H:%M')}. Screen: {where['screen'] or 'films'}.",
            "Kit: " + (json.dumps(cfg.get("kit", []), ensure_ascii=False) if cfg.get("kit") else "nothing listed yet"),
            "Places: " + (json.dumps(cfg.get("places", []), ensure_ascii=False) if cfg.get("places") else "none yet"),
            f"Current place: {cfg.get('place') or 'none'}",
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
