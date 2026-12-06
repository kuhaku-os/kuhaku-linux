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
from kuhaku_log import report

HERE = Path(__file__).resolve().parent
HOME = Path.home()
CONFIG = HOME / ".config" / "kuhaku" / "eiga.json"
VENV_PY = HOME / ".local" / "share" / "kuhaku" / "venv" / "bin" / "python"
FILMS = HOME / "Videos" / "Films"
MODEL = "opus"  # cutting is judgement: the most capable model
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".mts", ".webm", ".mxf"}
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff"}
FIRST_RULES = [
    "Cut after a word ends, never inside a word; keep the breath before a line.",
    "Let shots breathe: about half a second after the last word before the next shot.",
    "Never cut face to face between two different takes; cover the change with another picture.",
    "Music stays under the voice.",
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


def take_name(path):
    """What a take is called: the file's name, or its folder's when the file is only "audio" or "take"
    (recorders name every file alike and the folder says which one it is)."""
    p = Path(path)
    if re.fullmatch(r"(audio|sound|take|recording|track|rec|clip|video)[ _-]?\d*", p.stem, re.I) and p.parent.name:
        return p.parent.name
    return p.stem


def safe_name(name):
    return re.sub(r"[/\\:\0]", "-", name).strip(" .") or "Film"


# --- the studio -------------------------------------------------------------------------------
class Studio:
    def __init__(self, host):
        self.host = host
        self.cfg = self.load_cfg()
        self.film: Path | None = None
        self.meta: dict = {}
        self.jobs: dict[str, dict] = {}  # what runs: key -> {"status": path, …}
        self.busy = ""  # Claude at work: one line for the page
        self.ticking = False

    # config -----------------------------------------------------------------------------------
    def load_cfg(self):
        try:
            cfg = json.loads(CONFIG.read_text())
        except (OSError, ValueError):
            cfg = {}
        cfg.setdefault("rules", list(FIRST_RULES))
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
        self.open_film(Path(m["path"]))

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

    def on_music(self, m):
        def chosen(paths):
            if paths:
                src = Path(paths[0])
                assert self.film is not None
                dest = self.film / "music" / src.name
                if src != dest:
                    shutil.copy2(src, dest)
                self.meta.setdefault("brief", {})["music_file"] = str(dest)
                self.save()
                self.push()

        if m.get("clear"):
            self.meta.setdefault("brief", {}).pop("music_file", None)
            self.save()
            self.push()
        else:
            self.host.pick(chosen, single=True, accept=["audio/*"])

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
        self.meta["final"] = {"draft": d["n"], "quality": quality, "name": name, "state": "working"}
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
        self.host.js("showFilms", {"films": rows, "root": str(root).replace(str(HOME), "~", 1)})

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
            if d.get("state") == "working":
                self.jobs[f"draft-{d['n']}"] = {
                    "status": path / "edit" / f"draft-{d['n']}.status.json",
                    "draft": d["n"],
                }
        if (self.meta.get("final") or {}).get("state") == "working":
            self.jobs["final"] = {"status": path / "edit" / "final.status.json", "final": True}
        self.tick_soon()
        self.push(screen=self.first_screen())

    def first_screen(self):
        if (self.meta.get("final") or {}).get("state") in ("working", "done"):
            return "finish"
        if self.meta["drafts"]:
            return "review"
        return "takes"

    def close_film(self):
        self.film, self.meta, self.jobs, self.busy = None, {}, {}, ""

    def save(self):
        if not self.film:
            return
        path = self.film / "film.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.meta, indent=1, ensure_ascii=False))
        os.replace(tmp, path)

    # takes ------------------------------------------------------------------------------------
    def add_takes(self, paths):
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
                "name": take_name(f),
                "added": time.strftime("%Y-%m-%d %H:%M"),
                "state": "working",
                "sound_only": f.suffix.lower() in AUDIO_EXT,
            }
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
        self.push(screen="takes")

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
    def run(self, key, args, status, **more):
        """Start eiga_media.py with these args in its own capped process."""
        py = str(VENV_PY) if VENV_PY.exists() else sys.executable
        argv = [py, str(HERE / "eiga_media.py"), *args]
        try:
            from kuhaku_cap import capped

            argv = capped(argv)
        except Exception:
            report()
        log = (self.film / "edit" / "worker.log") if self.film else Path(os.devnull)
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
        if not self.film:
            return False
        changed, progress = False, []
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
        for k, label in (("keep", "Must keep"), ("leave", "Leave out"), ("else", "Also")):
            if b.get(k):
                lines.append(f"{label}: {b[k]}")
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

    def system(self):
        rules = "\n".join(f"- {r}" for r in self.cfg["rules"])
        return (
            "You are the editor of a short film made by one person talking to a camera. You get the takes as "
            "timed phrases (seconds on each take's own timeline) and you return the cut as a list of shots in "
            "order. A shot plays take `take` from `a` to `b`. Pick the best delivery of each line (later takes "
            "are often better; avoid stumbles, repeats and false starts), keep the story clear and the film "
            "inside the asked length. Cut on phrase edges; the app snaps to exact word edges. To show another "
            "take's picture over a voice (B-roll, or to hide a jump between takes), give `over`. Write `why` "
            "as a few plain words.\n\nThe owner's rules, learned from earlier notes; follow them:\n" + rules
        )

    def first_cut(self):
        mat = self.material()
        if not mat:
            raise RuntimeError("no finished takes yet")
        prompt = f"{self.brief_text()}\n\n# Takes\n\n{mat}\n\nCut the first draft."
        schema = {
            "type": "object",
            "properties": {"shots": self.SHOTS, "summary": {"type": "string"}},
            "required": ["shots", "summary"],
        }
        ans = self.claude(prompt, self.system(), schema)
        self.host.later(self.new_draft, ans.get("shots"), ans.get("summary", ""), [])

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
            + "\n\nMake the next draft: act on every note. Reply to each note in one short plain sentence saying what you changed "
            "(or why not). If a note states a lasting preference that should hold for every film, add it to `rules` "
            "in a few words; otherwise leave `rules` empty."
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
                "summary": {"type": "string"},
            },
            "required": ["shots", "replies", "summary"],
        }
        ans = self.claude(prompt, self.system(), schema)
        self.host.later(
            self.new_draft, ans.get("shots"), ans.get("summary", ""), ans.get("replies") or [], ans.get("rules") or []
        )

    def new_draft(self, shots, summary, replies, rules=None):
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
        for r in rules or []:
            r = r.strip()
            if r and r not in self.cfg["rules"]:
                self.cfg["rules"].append(r)
        if rules:
            self.save_cfg()
        self.meta["drafts"].append(
            {"n": n, "shots": clean, "summary": summary, "made": time.strftime("%Y-%m-%d %H:%M"), "state": "working"}
        )
        self.save()
        self.render_draft(n)
        self.push(screen="review")

    def edit_of(self, d):
        b = self.meta.get("brief") or {}
        edit: dict = {"shots": d["shots"]}
        if b.get("music_file") and b.get("music") != "none":
            edit["music"] = {"src": b["music_file"], "db": -20}
        return edit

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
                }
            )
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
            },
        )
