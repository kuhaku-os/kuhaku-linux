#!/usr/bin/env python3
"""Eiga's media worker: everything that touches pictures or sound, in its own process.

Eiga's window never decodes a frame. It starts this worker (with Kūhaku's venv Python, which has
numpy and Whisper) and reads the status files it leaves; the window stays quick whatever runs here.

    eiga_media.py takes FILM_DIR ID [ID…]   probe, thumbnail, review copy, sync, levels, words
    eiga_media.py draft FILM_DIR N          render edit/draft-N.json as renders/draft-N.mp4 (720p)
    eiga_media.py final FILM_DIR            render edit/final.json in full quality, with captions

The heavy work is native: ffmpeg decodes and encodes on the graphics chip (VA-API) where it can,
numpy does the sound maths, Whisper (CTranslate2) the words. Python only joins them up.

Status: each job writes JSON to a status file ({"step", "p", "done", "error"}) that the window
polls; results are files beside it, so a job survives the window closing.
"""

import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

PROXY_H = 720  # review copies: light enough to scrub instantly, sharp enough to judge
RENDER = "/dev/dri/renderD128"
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff"}


# --- small helpers ---------------------------------------------------------------------------
def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


class Status:
    """The job's status file: what it is doing now, how far, and how it ended."""

    def __init__(self, path):
        self.path, self.data, self.last = Path(path), {"step": "", "p": 0.0}, 0.0

    def set(self, step=None, p=None, force=False, **more):
        if step is not None:
            self.data["step"] = step
        if p is not None:
            self.data["p"] = round(max(0.0, min(1.0, p)), 3)
        self.data.update(more)
        now = time.monotonic()
        if force or now - self.last > 0.4:  # a few writes a second at most
            self.last = now
            write_json(self.path, self.data)

    def done(self, **more):
        self.set("done", 1.0, force=True, done=True, **more)

    def fail(self, error):
        self.set(force=True, done=True, error=str(error)[-300:])


def probe(src):
    """Duration, picture and sound of a file, from ffprobe."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(src)],
        capture_output=True,
        text=True,
    ).stdout
    info = json.loads(out or "{}")
    v = next(
        (
            s
            for s in info.get("streams", [])
            if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic") != 1
        ),
        None,
    )
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    fmt = info.get("format", {})
    r: dict = {
        "duration": float(fmt.get("duration") or 0),
        "size": int(fmt.get("size") or 0),
        "video": None,
        "audio": None,
    }
    if v:
        num, _, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1").partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else 0
        rot = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(sd["rotation"])
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
        if abs(rot) in (90, 270):
            w, h = h, w
        r["video"] = {
            "codec": v.get("codec_name"),
            "width": w,
            "height": h,
            "fps": round(fps, 3),
            "rate": v.get("avg_frame_rate"),
            "bitrate": int(v.get("bit_rate") or fmt.get("bit_rate") or 0),
        }
    if a:
        r["audio"] = {
            "codec": a.get("codec_name"),
            "rate": int(a.get("sample_rate") or 0),
            "channels": int(a.get("channels") or 0),
        }
    tags = fmt.get("tags", {})
    r["made"] = tags.get("creation_time") or tags.get("com.apple.quicktime.creationdate") or ""
    r["device"] = " ".join(
        x for x in (tags.get("com.apple.quicktime.make"), tags.get("com.apple.quicktime.model")) if x
    )
    return r


def ffmpeg(args, duration, status, step, base=0.0, share=1.0):
    """Run ffmpeg, reporting progress (0…1 of this step, mapped into base…base+share)."""
    argv = ["ffmpeg", "-hide_banner", "-v", "error", "-nostdin", "-y", "-progress", "pipe:1", *args]
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert p.stdout is not None
    for line in p.stdout:
        if line.startswith("out_time_us=") and duration > 0:
            try:
                t = int(line.split("=", 1)[1]) / 1e6
            except ValueError:
                continue
            status.set(step, base + share * min(1.0, t / duration))
    err = p.stderr.read() if p.stderr else ""
    if p.wait() != 0:
        raise RuntimeError(err.strip().splitlines()[-1] if err.strip() else "ffmpeg failed")


_vaapi: bool | None = None


def vaapi():
    """Whether the graphics chip can encode H.264 here (asked once)."""
    global _vaapi
    if _vaapi is None:
        _vaapi = (
            os.path.exists(RENDER)
            and subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-vaapi_device",
                    RENDER,
                    "-f",
                    "lavfi",
                    "-i",
                    "color=black:s=256x144:d=0.2",
                    "-vf",
                    "format=nv12,hwupload",
                    "-c:v",
                    "h264_vaapi",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
            ).returncode
            == 0
        )
    return _vaapi


def encoder(quality):
    """(video filter tail, encoder args): the graphics chip when it can, the processor otherwise.
    quality: 'proxy', 'draft' or 'final'."""
    qp = {"proxy": 26, "draft": 24, "final": 21}[quality]  # final: about 40 Mbit/s at 4K, what YouTube asks for
    if vaapi():
        return ",format=nv12,hwupload", ["-c:v", "h264_vaapi", "-qp", str(qp), "-g", "24"]
    crf = {"proxy": 26, "draft": 24, "final": 17}[quality]
    preset = "slow" if quality == "final" else "veryfast"
    return ",format=yuv420p", ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-g", "24"]


def hw_in(args):
    """Input args with the device declared, so hwupload has somewhere to go."""
    return (["-vaapi_device", RENDER] if vaapi() else []) + args


# --- sound -----------------------------------------------------------------------------------
def pcm(src, rate, start=0.0, dur=None):
    """Mono float32 samples of a file's sound at `rate`, decoded by ffmpeg."""
    import numpy as np

    argv = ["ffmpeg", "-v", "error", "-nostdin"]
    if start > 0:
        argv += ["-ss", f"{start:.3f}"]
    argv += ["-i", str(src)]
    if dur:
        argv += ["-t", f"{dur:.3f}"]
    argv += ["-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    raw = subprocess.run(argv, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def envelope(x, rate):
    """A 100 Hz loudness-change envelope, the shape two recordings of the same voice share."""
    import numpy as np

    hop = rate // 100
    d = np.abs(np.diff(x))
    n = len(d) // hop
    if n < 10:
        return np.zeros(0, dtype=np.float32)
    e = d[: n * hop].reshape(n, hop).mean(axis=1)
    e = np.log1p(e * 1000)
    e -= e.mean()
    e /= e.std() + 1e-9
    return e.astype(np.float32)


def align(short, long):
    """Where `short` sits in `long`, both 100 Hz envelopes: (lag in seconds, confidence).
    lag = time in `long` where `short` starts (may be negative: `short` began first).
    Confidence is how far the best match stands above the rest (a z-score); above ~8 is sure."""
    import numpy as np

    if len(short) < 200 or len(long) < 200:
        return 0.0, 0.0
    n = 1 << int(math.ceil(math.log2(len(short) + len(long))))
    cc = np.fft.irfft(np.fft.rfft(long, n) * np.conj(np.fft.rfft(short, n)), n)
    # cc[k] = sum long[i+k]·short[i]; negative lags wrap to the end
    lags = np.concatenate([np.arange(0, len(long)), np.arange(-(len(short) - 1), 0)])
    vals = np.concatenate([cc[: len(long)], cc[n - (len(short) - 1) :]])
    overlap = np.minimum(len(short), np.minimum(len(long) - lags, len(short) + lags)).clip(1)
    score = vals / np.sqrt(overlap)  # fair to short overlaps without letting them win by luck
    score[overlap < min(len(short), len(long)) * 0.5] = 0
    i = int(np.argmax(score))
    z = (score[i] - score.mean()) / (score.std() + 1e-9)
    return float(lags[i]) / 100.0, float(z)


def levels(x, rate):
    """Peak (dBFS), voice and room levels (dB) and the voice-over-room gap, from 50 ms windows."""
    import numpy as np

    if len(x) < rate:
        return {"peak": -99.0, "voice": -99.0, "room": -99.0, "gap": 0.0, "clips": []}
    hop = rate // 20
    n = len(x) // hop
    frames = x[: n * hop].reshape(n, hop)
    rms = 20 * np.log10(np.sqrt((frames**2).mean(axis=1)) + 1e-9)
    peak = 20 * np.log10(np.abs(x).max() + 1e-9)
    voice, room = float(np.percentile(rms, 90)), float(np.percentile(rms, 8))
    hot = np.abs(frames).max(axis=1) > 0.985
    clips = [round(i / 20, 2) for i in np.flatnonzero(hot)[:20]]
    return {
        "peak": round(float(peak), 1),
        "voice": round(voice, 1),
        "room": round(room, 1),
        "gap": round(voice - room, 1),
        "clips": clips,
    }


def wave(x, buckets=1200):
    """Peaks for drawing a waveform: `buckets` numbers 0…100."""
    import numpy as np

    if not len(x):
        return []
    n = max(1, len(x) // buckets)
    m = len(x) // n
    p = np.abs(x[: m * n]).reshape(m, n).max(axis=1)
    top = max(float(p.max()), 1e-6)
    return [int(v) for v in (np.sqrt(p / top) * 100).round()]


_whisper = None


def words(x, rate):
    """Every spoken word with its start and end (seconds), offline (faster-whisper on the processor)."""
    global _whisper
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None
    import numpy as np

    if _whisper is None:
        cores = max(1, (os.cpu_count() or 2) // 2)  # physical cores: hyperthreads only slow Whisper down
        name = os.environ.get("EIGA_WHISPER", "small")
        _whisper = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=min(cores, 8))
    if rate != 16000:
        raise ValueError("words() wants 16 kHz")
    segs, info = _whisper.transcribe(
        np.ascontiguousarray(x, dtype=np.float32), word_timestamps=True, beam_size=5, vad_filter=True
    )
    out = []
    for s in segs:
        for w in s.words or []:
            out.append([round(w.start, 2), round(w.end, 2), w.word.strip()])
    return {"lang": info.language, "words": out}


# --- takes -----------------------------------------------------------------------------------
def take_dir(film, tid):
    return Path(film) / "edit" / "takes" / tid


def verdict(info, lv, said):
    """Ready, Usable or Redo, and why, in one plain line."""
    dur = info.get("duration") or 0
    nwords = len((said or {}).get("words") or [])
    if dur < 15 or (said is not None and nwords < 8):
        return "Redo", "Stopped early." if dur < 60 else "Hardly any words."
    if lv["clips"]:
        t = lv["clips"][0]
        return "Redo", f"The sound clips at {int(t // 60)}:{int(t % 60):02d}."
    if lv["gap"] < 22:
        return "Usable", f"The room is loud next to your voice ({lv['gap']:.0f} dB, aim 35)."
    if lv["peak"] < -30:
        return "Usable", "The voice is very quiet."
    if lv["gap"] < 30:
        return "Ready", f"Clean enough sound ({lv['gap']:.0f} dB over the room)."
    return "Ready", "Clean sound."


def do_takes(film, ids):
    """Probe and thumbnail all first (seconds), then review copies, then sync, then listen."""
    film = Path(film)
    meta = read_json(film / "film.json", {})
    takes = {t["id"]: t for t in meta.get("takes", [])}
    stats = {tid: Status(take_dir(film, tid) / "status.json") for tid in ids}

    for tid in ids:  # 1. what it is, and a picture to show
        st, t, d = stats[tid], takes[tid], take_dir(film, tid)
        try:
            st.set("Reading", 0.02, force=True)
            info = probe(t["src"])
            write_json(d / "probe.json", info)
            if info["video"]:
                at = min(2.0, info["duration"] / 3)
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
                        t["src"],
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=-2:360",
                        "-q:v",
                        "4",
                        str(d / "thumb.jpg"),
                    ],
                    capture_output=True,
                )
        except Exception as e:
            st.fail(e)

    for tid in ids:  # 2. review copy (picture) and the camera's sound for listening
        st, t, d = stats[tid], takes[tid], take_dir(film, tid)
        info = read_json(d / "probe.json")
        if not info or st.data.get("error"):
            continue
        try:
            dur = info["duration"]
            if info["video"] and not (d / "proxy.mp4").exists():
                tail, enc = encoder("proxy")
                h = min(PROXY_H, info["video"]["height"] or PROXY_H)
                part = d / "proxy.part.mp4"
                if vaapi():
                    args = [
                        "-hwaccel",
                        "vaapi",
                        "-hwaccel_output_format",
                        "vaapi",
                        "-vaapi_device",
                        RENDER,
                        "-i",
                        t["src"],
                        "-vf",
                        f"scale_vaapi=w=-2:h={h}",
                        *enc[:-2],
                        "-g",
                        "12",
                    ]
                else:
                    args = ["-i", t["src"], "-vf", f"scale=-2:{h}{tail}", *enc[:-2], "-g", "12"]
                try:
                    ffmpeg(
                        [*args, "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", str(part)],
                        dur,
                        st,
                        "Making a review copy",
                        0.05,
                        0.6,
                    )
                except RuntimeError:
                    # some phone files trip the hardware scaler: the processor then
                    _tail, enc2 = (",format=yuv420p", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26"])
                    ffmpeg(
                        [
                            "-i",
                            t["src"],
                            "-vf",
                            f"scale=-2:{h}{_tail}",
                            *enc2,
                            "-g",
                            "12",
                            "-c:a",
                            "aac",
                            "-b:a",
                            "128k",
                            "-ac",
                            "2",
                            "-movflags",
                            "+faststart",
                            str(part),
                        ],
                        dur,
                        st,
                        "Making a review copy",
                        0.05,
                        0.6,
                    )
                os.replace(part, d / "proxy.mp4")
            st.set("Listening", 0.66, force=True)
        except Exception as e:
            st.fail(e)

    do_sync(film, meta)
    meta = read_json(film / "film.json", meta)  # the window may have stored new matches meanwhile
    sync = read_json(film / "edit" / "sync.json", {})

    for tid in ids:  # 3. levels and words from the best sound (the separate mic when there is one)
        st, t, d = stats[tid], takes[tid], take_dir(film, tid)
        info = read_json(d / "probe.json")
        if not info or st.data.get("error"):
            continue
        try:
            match = sync.get(tid)
            dur = info["duration"]
            if match:  # the separate recording, laid on this take's timeline
                x = pcm(match["src"], 16000, start=max(0.0, -match["offset"]), dur=dur)
                lead = max(0.0, match["offset"])
                if lead > 0:
                    import numpy as np

                    x = np.concatenate([np.zeros(int(lead * 16000), dtype=np.float32), x])
                src_note = "separate mic"
            else:
                x = pcm(t["src"], 16000)
                src_note = "camera"
            lv = levels(x, 16000)
            lv["from"] = src_note
            write_json(d / "levels.json", lv)
            write_json(d / "wave.json", wave(x))
            st.set("Hearing the words", 0.75, force=True)
            said = words(x, 16000) if len(x) > 16000 else {"lang": "", "words": []}
            if said is not None:
                write_json(d / "words.json", said)
            v, why = verdict(info, lv, said)
            write_json(d / "verdict.json", {"verdict": v, "why": why})
            st.done()
        except Exception as e:
            st.fail(e)


def do_sync(film, meta):
    """Lay each separate sound recording (a RODE, a recorder) under the camera takes it belongs to.

    Writes edit/sync.json: {video take id: {"src", "audio": audio take id, "offset", "z"}} where
    video time = sound time + offset."""
    takes = meta.get("takes", [])
    sounds = [t for t in takes if Path(t["src"]).suffix.lower() in AUDIO_EXT]
    videos = [t for t in takes if t not in sounds]
    out = read_json(Path(film) / "edit" / "sync.json", {}) or {}
    if not sounds or not videos:
        return
    env_s = {}
    for s in sounds:
        env_s[s["id"]] = envelope(pcm(s["src"], 8000), 8000)
    for v in videos:
        if v["id"] in out:
            continue
        ev = envelope(pcm(v["src"], 8000), 8000)
        found = sorted(((align(ev, env_s[s["id"]]), s) for s in sounds), key=lambda r: -r[0][1])
        (lag, z), s = found[0]
        runner = found[1][0][1] if len(found) > 1 else 0.0
        # sure: far above chance, and clearly better than every other recording (short clips peak lower)
        if z > 8 or (z > 5.5 and z > 1.6 * max(runner, 1.0)):
            out[v["id"]] = {"src": s["src"], "audio": s["id"], "offset": round(-lag, 3), "z": round(z, 1)}
    write_json(Path(film) / "edit" / "sync.json", out)


# --- music ---------------------------------------------------------------------------------
def tempo(x, rate):
    """Beats per minute from the onset envelope's autocorrelation (60–180), and how clear it is."""
    import numpy as np

    hop = rate // 100
    n = len(x) // hop
    if n < 800:
        return 0, 0.0
    e = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
    onset = np.maximum(0, np.diff(np.log1p(e * 100)))
    onset -= onset.mean()
    ac = np.fft.irfft(np.abs(np.fft.rfft(onset, 2 * len(onset))) ** 2)[: len(onset)]
    lo, hi = int(100 * 60 / 180), int(100 * 60 / 60)
    k = lo + int(np.argmax(ac[lo:hi]))
    clarity = float(ac[k] / (ac[0] + 1e-9))
    bpm = 6000 / k
    while bpm > 160:  # the autocorrelation often lands on half or double the felt beat
        bpm /= 2
    while bpm < 70:
        bpm *= 2
    return int(round(bpm)), round(clarity, 2)


def analyse_track(path):
    """What a piece of music is like, for choosing it: length, tempo, loudness, how its energy moves."""
    import numpy as np

    info = probe(path)
    x = pcm(path, 11025)
    if not len(x):
        return None
    bpm, clear = tempo(x, 11025)
    parts = np.array_split(x, 10)
    rms = [float(np.sqrt((p**2).mean()) + 1e-9) for p in parts]
    top = max(rms)
    loud = 20 * math.log10(float(np.sqrt((x**2).mean())) + 1e-9)
    tags = {}
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(path)],
            capture_output=True,
            text=True,
        ).stdout
        tags = {k.lower(): v for k, v in (json.loads(out or "{}").get("format", {}).get("tags") or {}).items()}
    except ValueError:
        pass
    return {
        "duration": round(info["duration"], 1),
        "bpm": bpm,
        "beat": "steady beat" if clear > 0.12 else "loose or no beat",
        "loudness": round(loud, 1),
        "energy": [int(r / top * 9) for r in rms],  # 0–9 across ten parts of the track
        "title": tags.get("title", ""),
        "artist": tags.get("artist", ""),
    }


def do_music(out, folders):
    """Analyse every track in the music folders (only new or changed ones) into `out`."""
    st = Status(Path(out).with_suffix(".status.json"))
    cache = read_json(out, {}) or {}
    files = []
    for f in folders:
        p = Path(f).expanduser()
        if p.is_dir():
            files += sorted(q for q in p.rglob("*") if q.suffix.lower() in AUDIO_EXT and not q.name.startswith("."))
    keep = {}
    for i, f in enumerate(files):
        key = str(f)
        stamp = int(f.stat().st_mtime)
        old = cache.get(key)
        if old and old.get("stamp") == stamp:
            keep[key] = old
            continue
        st.set(f"Listening to {f.stem}", i / max(1, len(files)))
        try:
            a = analyse_track(f)
            if a:
                a["stamp"] = stamp
                keep[key] = a
        except Exception as e:
            print("music:", f, e, file=sys.stderr)
        write_json(out, {**keep, **{k: v for k, v in cache.items() if k not in keep and Path(k).exists()}})
    write_json(out, keep)
    st.done()


def do_stills(film, n):
    """Candidate thumbnails: one still from the middle of each of the draft's longer shots."""
    film = Path(film)
    st = Status(film / "edit" / "stills.status.json")
    try:
        edit = read_json(film / "edit" / f"draft-{n}.json") or {}
        src = film / "renders" / f"draft-{n}.mp4"
        out = film / "renders" / "stills"
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob("*.jpg"):
            old.unlink()
        t, picks = 0.0, []
        for s in edit.get("shots") or []:
            d = float(s["b"]) - float(s["a"])
            if d > 2:
                picks.append((d, t + d * 0.45))
            t += d
        picks = sorted(sorted(picks, reverse=True)[:9], key=lambda p: p[1])
        for i, (_d, at) in enumerate(picks):
            st.set("Picking stills", i / max(1, len(picks)))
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
                    str(src),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "3",
                    str(out / f"{at:08.2f}.jpg"),
                ],
                capture_output=True,
            )
        st.done()
    except Exception as e:
        st.fail(e)


# --- renders ---------------------------------------------------------------------------------
def shot_inputs(film, meta, shots, full):
    """ffmpeg inputs and filter chains for a list of shots: picture from the take (review copy
    or original), sound from the separate mic when synced, faded 20/40 ms so no cut clicks."""
    takes = {t["id"]: t for t in meta.get("takes", [])}
    sync = read_json(Path(film) / "edit" / "sync.json", {}) or {}
    W, H = (3840, 2160) if full == "4k" else (1920, 1080) if full == "1080p" else (1280, 720)
    fps = meta.get("fps") or "24000/1001"
    args, chains, n = [], [], 0
    for i, s in enumerate(shots):
        t = takes[s["take"]]
        a, b = float(s["a"]), float(s["b"])
        dur = b - a
        d = take_dir(film, t["id"])
        info = read_json(d / "probe.json", {}) or {}
        pic = t["src"] if full else str(d / "proxy.mp4")
        over = s.get("over")  # another take's picture over this voice (B-roll)
        if over and over.get("take") in takes:
            ot = takes[over["take"]]
            opic = ot["src"] if full else str(take_dir(film, ot["id"]) / "proxy.mp4")
            args += ["-ss", f"{float(over.get('at', 0)):.3f}", "-t", f"{dur:.3f}", "-i", opic]
            vi = n
            n += 1
            if info.get("video"):  # the take's own sound still comes from the take
                args += ["-ss", f"{a:.3f}", "-t", f"{dur:.3f}", "-i", pic]
                own = n
                n += 1
            else:
                own = -1
        elif info.get("video"):
            args += ["-ss", f"{a:.3f}", "-t", f"{dur:.3f}", "-i", pic]
            vi = own = n
            n += 1
        else:
            args += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", f"color=black:s={W}x{H}:r={fps}"]
            vi = n
            own = -1
            n += 1
        m = sync.get(t["id"])
        if m:
            args += ["-ss", f"{max(0.0, a - m['offset']):.3f}", "-t", f"{dur:.3f}", "-i", m["src"]]
            ai = n
            n += 1
        elif info.get("audio") and own >= 0:
            ai = own
        else:
            args += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
            ai = n
            n += 1
        fo = max(0.0, dur - 0.04)
        chains.append(
            f"[{vi}:v]fps={fps},scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,trim=duration={dur:.3f},setpts=PTS-STARTPTS[v{i}];"
            f"[{ai}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={dur:.3f},apad=whole_dur={dur:.3f},asetpts=PTS-STARTPTS,afade=t=in:d=0.02,afade=t=out:st={fo:.3f}:d=0.04[a{i}]"
        )
    return args, chains, n


def music_cues(music, total):
    """The music plan as cues [{src, start, end, skip, db}] in film time. An old single-track plan
    ({src, db}) is one cue under the whole film; missing files are left out."""
    if isinstance(music, dict):
        music = [
            {
                "src": music.get("src", ""),
                "start": 0.0,
                "end": total,
                "skip": music.get("skip", 0),
                "db": music.get("db", -23),
            }
        ]
    out = []
    for c in music or []:
        a, b = max(0.0, float(c.get("start", 0))), min(total, float(c.get("end", total)))
        if b - a >= 1.0 and c.get("src") and Path(c["src"]).exists():
            out.append(
                {
                    "src": c["src"],
                    "start": a,
                    "end": b,
                    "skip": max(0.0, float(c.get("skip") or 0)),
                    "db": float(c.get("db", -23)),
                }
            )
    return out


def render(film, edit, out, full, status, captions=None):
    """One film file from an edit: shots joined, music under the voice, loudness for streaming."""
    film = Path(film)
    meta = read_json(film / "film.json", {})
    shots = edit.get("shots") or []
    if not shots:
        raise RuntimeError("The cut has no shots.")
    total = sum(float(s["b"]) - float(s["a"]) for s in shots)
    args, chains, n = shot_inputs(film, meta, shots, full)
    fc = (
        ";".join(chains)
        + ";"
        + "".join(f"[v{i}][a{i}]" for i in range(len(shots)))
        + f"concat=n={len(shots)}:v=1:a=1[vc][voice]"
    )
    cues = music_cues(edit.get("music"), total)
    if cues:
        beds = []
        for k, c in enumerate(cues):
            dur = c["end"] - c["start"]
            args += ["-stream_loop", "-1", "-ss", f"{c['skip']:.3f}", "-t", f"{dur + 0.1:.3f}", "-i", c["src"]]
            fade_in = 0.05 if c["start"] < 0.05 else 0.6  # the film's first note starts with it
            fade_out = min(1.5, dur / 3)
            fc += (
                f";[{n}:a]aresample=48000,aformat=channel_layouts=stereo,volume={c['db']:.1f}dB,"
                f"atrim=duration={dur:.3f},afade=t=in:d={fade_in:.2f},afade=t=out:st={dur - fade_out:.3f}:d={fade_out:.2f},"
                f"adelay={int(c['start'] * 1000)}:all=1[m{k}]"
            )
            beds.append(f"[m{k}]")
            n += 1
        joined = "".join(beds) + (f"amix=inputs={len(beds)}:duration=longest:normalize=0," if len(beds) > 1 else "")
        fc += f";{joined}apad=whole_dur={total:.3f},atrim=duration={total:.3f}[bed]"
        # a held duck: the music steps down under the voice and stays down through short pauses
        fc += (
            ";[voice]asplit[vo][key];[bed][key]sidechaincompress=threshold=0.02:ratio=4:attack=60:release=1500[ducked];"
            "[vo][ducked]amix=inputs=2:duration=first:normalize=0[mix]"
        )
        voice = "[mix]"
    else:
        voice = "[voice]"
    fc += f";{voice}loudnorm=I=-14:TP=-1:LRA=11[aout]"  # streaming loudness, drafts too: judge it as it will sound
    tail, enc = encoder("final" if full else "draft")
    fc += f";[vc]null{tail}[vout]"
    part = Path(out).with_suffix(".part.mp4")
    ffmpeg(
        [
            *hw_in(args),
            "-filter_complex",
            fc,
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            *enc,
            "-c:a",
            "aac",
            "-b:a",
            "256k" if full else "160k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            str(part),
        ],
        total,
        status,
        "Rendering",
        0.02,
        0.93,
    )
    os.replace(part, out)
    status.set("Listening", 0.96, force=True)
    x = pcm(out, 8000)
    write_json(Path(out).with_suffix(".wave.json"), wave(x, 1600))
    if captions:
        Path(out).with_suffix(".srt").write_text(captions)


def do_draft(film, n):
    film = Path(film)
    st = Status(film / "edit" / f"draft-{n}.status.json")
    try:
        st.set("Starting", 0.01, force=True)
        edit = read_json(film / "edit" / f"draft-{n}.json")
        (film / "renders").mkdir(exist_ok=True)
        render(film, edit, film / "renders" / f"draft-{n}.mp4", None, st)
        st.done()
    except Exception as e:
        st.fail(e)


def do_final(film):
    film = Path(film)
    st = Status(film / "edit" / "final.status.json")
    try:
        st.set("Starting", 0.01, force=True)
        job = read_json(film / "edit" / "final.json")
        (film / "renders").mkdir(exist_ok=True)
        out = film / "renders" / job["name"]
        render(film, job["edit"], out, job.get("quality", "4k"), st, captions=job.get("srt"))
        st.done(out=str(out))
    except Exception as e:
        st.fail(e)


if __name__ == "__main__":
    os.nice(5)  # the screen comes first
    cmd, film = sys.argv[1], sys.argv[2]
    if cmd == "takes":
        do_takes(film, sys.argv[3:])
    elif cmd == "draft":
        do_draft(film, int(sys.argv[3]))
    elif cmd == "final":
        do_final(film)
    elif cmd == "music":  # here `film` is the output file, then the folders
        do_music(film, sys.argv[3:])
    elif cmd == "stills":
        do_stills(film, int(sys.argv[3]))
