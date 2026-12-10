#!/usr/bin/env python3
"""Eiga's filming worker: the live picture, the sound check and the recording, in its own process.

    eiga_capture.py FILM_DIR

It reads what to do from FILM_DIR/edit/capture.json ({"camera", "mic", "seq", "do": "record" |
"stop" | "quit", "take"}) and writes what is happening to FILM_DIR/edit/live.json: the address of
the live picture (a local MJPEG stream), the sound levels with one line of advice, and each
finished recording.

The camera is any USB video device (a webcam, a capture card, a camera in USB streaming mode).
ffmpeg reads it once and splits it: the recording, encoded on the graphics chip, and a small
picture for the screen. The sound comes from the chosen microphone through PipeWire, measured
here every tenth of a second, so the advice is about the room as it is now.
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RENDER = "/dev/dri/renderD128"


def write_json(path, data):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


# --- devices ------------------------------------------------------------------------------------
def camera_modes(dev):
    """[(format, width, height)] the device offers, largest first (Motion-JPEG preferred)."""
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-f", "v4l2", "-list_formats", "all", "-i", dev],
        capture_output=True,
        text=True,
        timeout=8,
    ).stderr
    modes = []
    for line in out.splitlines():
        m = re.search(r"(Compressed|Raw)\s*:\s*(\w+)\s*:.*?:\s*([\dx ]+)$", line)
        if not m:
            continue
        fmt = m.group(2)
        for size in m.group(3).split():
            w, _, h = size.partition("x")
            if w.isdigit() and h.isdigit():
                modes.append((fmt, int(w), int(h)))
    good = [x for x in modes if x[0] in ("mjpeg", "h264", "yuyv422", "nv12")]
    return sorted(good, key=lambda x: (x[0] == "mjpeg" or x[0] == "h264", x[1] * x[2]), reverse=True)


def cameras():
    """Video devices that can film (not infrared sensors), with a name and the best mode."""
    out = []
    base = Path("/sys/class/video4linux")
    for d in sorted(base.glob("video*"), key=lambda p: int(p.name[5:])) if base.exists() else []:
        try:
            if (d / "index").read_text().strip() != "0":
                continue
            name = (d / "name").read_text().strip()
        except OSError:
            continue
        dev = f"/dev/{d.name}"
        try:
            modes = camera_modes(dev)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if not modes:
            continue  # an infrared sensor or a metadata node
        fmt, w, h = modes[0]
        out.append({"dev": dev, "name": name.split(":")[0].strip(), "mode": f"{w}×{h}", "format": fmt})
    return out


def mic_label(s):
    """Say where the sound comes from, not what the chip is called."""
    desc = s.get("description") or s["name"]
    port = str(s.get("active_port") or "")
    if s["name"].startswith("alsa_input.pci"):  # the computer's own sound chip
        if "Digital Microphone" in desc or port.endswith("Mic1") and "Digital" in desc:
            return "The laptop’s own microphones"
        if "Headset" in desc or "Stereo Microphone" in desc or port.endswith("Mic2"):
            return "Headphone socket: a mic plugged into the laptop"
    if s["name"].startswith("bluez_"):
        return f"{desc} (Bluetooth: phone-call quality while it records)"
    return desc


def mics():
    """Sound inputs (not the speakers' monitors), the chosen default first."""
    try:
        data = json.loads(
            subprocess.run(["pactl", "-f", "json", "list", "sources"], capture_output=True, text=True, timeout=5).stdout
            or "[]"
        )
        default = subprocess.run(
            ["pactl", "get-default-source"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    out = [{"name": s["name"], "label": mic_label(s)} for s in data if not s["name"].endswith(".monitor")]
    return sorted(out, key=lambda m: m["name"] != default)


# --- the picture --------------------------------------------------------------------------------
class Picture:
    """The latest small JPEG, and everyone waiting for the next one."""

    def __init__(self):
        self.jpeg = b""
        self.n = 0
        self.cv = threading.Condition()

    def put(self, jpeg):
        with self.cv:
            self.jpeg, self.n = jpeg, self.n + 1
            self.cv.notify_all()


PIC = Picture()


class Stream(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def do_GET(self):
        if self.path.startswith("/frame.jpg"):
            body = PIC.jpeg
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        seen = 0
        try:
            while True:
                with PIC.cv:
                    if PIC.n == seen:
                        PIC.cv.wait(timeout=5)
                    jpeg, seen = PIC.jpeg, PIC.n
                if jpeg:
                    self.wfile.write(
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(jpeg)).encode()
                        + b"\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
        except (BrokenPipeError, ConnectionResetError):
            return


def read_jpegs(pipe):
    """Whole JPEG pictures out of ffmpeg's image2pipe output."""
    buf = b""
    while True:
        got = pipe.read(1 << 16)
        if not got:
            return
        buf += got
        while True:
            a = buf.find(b"\xff\xd8")
            b = buf.find(b"\xff\xd9", a + 2)
            if a < 0 or b < 0:
                if a > 0:
                    buf = buf[a:]
                break
            PIC.put(buf[a : b + 2])
            buf = buf[b + 2 :]


# --- the sound ----------------------------------------------------------------------------------
class Sound:
    """Levels of the chosen microphone, ten times a second; voice and room from the last 30 s."""

    def __init__(self):
        self.rms: list[float] = []
        self.peak = -99.0
        self.hold_peak = -99.0
        self.proc: subprocess.Popen | None = None

    def start(self, mic):
        self.stop()
        if not mic:
            return
        self.proc = subprocess.Popen(
            [
                "ffmpeg",
                "-hide_banner",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "pulse",
                "-i",
                mic,
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "f32le",
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        threading.Thread(target=self.read, args=(self.proc,), daemon=True).start()

    def stop(self):
        if self.proc:
            self.proc.kill()
            self.proc = None
        self.rms = []

    def read(self, proc):
        import numpy as np

        while proc.poll() is None:
            raw = proc.stdout.read(1600 * 4)
            if len(raw) < 1600 * 4:
                return
            x = np.frombuffer(raw, dtype=np.float32)
            r = 20 * np.log10(float(np.sqrt((x**2).mean())) + 1e-9)
            p = 20 * np.log10(float(np.abs(x).max()) + 1e-9)
            self.rms = (self.rms + [r])[-300:]
            self.peak = p
            self.hold_peak = max(p, self.hold_peak - 0.5)

    def state(self):
        if len(self.rms) < 20:
            return {"listening": bool(self.proc), "advice": "Listening…" if self.proc else "Choose a microphone."}
        s = sorted(self.rms)
        voice = s[int(len(s) * 0.9)]
        room = s[int(len(s) * 0.08)]
        gap = voice - room
        talked = voice > room + 12
        if self.hold_peak > -1.5:
            advice, ok = "Too loud: it clips. Turn the microphone's gain down.", False
        elif not talked:
            advice, ok = "Say a few sentences as you will in the take; the check listens to the last 30 seconds.", True
        elif voice < -32:
            advice, ok = "Your voice is quiet. Move the microphone closer, about a hand away.", False
        elif gap < 30:
            advice, ok = (
                "The room is loud next to your voice. Move the microphone closer or make the room quieter. This can only be fixed now, not in the cut.",
                False,
            )
        else:
            advice, ok = "The sound is good.", True
        return {
            "listening": True,
            "now": round(self.rms[-1], 1),
            "peak": round(self.hold_peak, 1),
            "voice": round(voice, 1),
            "room": round(room, 1),
            "gap": round(gap, 1) if talked else None,
            "advice": advice,
            "ok": ok,
        }


# --- the camera ---------------------------------------------------------------------------------
class Camera:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.dev = ""
        self.mode: tuple | None = None
        self.file = ""
        self.error = ""

    def input_args(self):
        assert self.mode is not None
        fmt, w, h = self.mode
        args = ["-f", "v4l2", "-thread_queue_size", "512"]
        if fmt in ("mjpeg", "h264"):
            args += ["-input_format", fmt]
        args += ["-video_size", f"{w}x{h}", "-framerate", "30", "-i", self.dev]
        return args

    def open(self, dev):
        self.close()
        self.dev, self.error = dev, ""
        if not dev:
            return
        try:
            modes = camera_modes(dev)
        except (OSError, subprocess.TimeoutExpired):
            modes = []
        if not modes:
            self.error = "This camera does not answer."
            return
        self.mode = next((m for m in modes if m[1] <= 3840), modes[0])
        self.preview()

    def preview(self):
        """Only the small picture."""
        self.stop_proc()
        self.spawn(
            [*self.input_args(), "-vf", "scale=-2:480", "-q:v", "7", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]
        )

    def record(self, path, mic):
        """The recording and the small picture from one reading of the camera."""
        self.stop_proc()
        self.file = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        hw = os.path.exists(RENDER)
        args = (["-vaapi_device", RENDER] if hw else []) + self.input_args()
        if mic:
            args += ["-f", "pulse", "-thread_queue_size", "1024", "-i", mic]
        rec = "format=nv12,hwupload" if hw else "format=yuv420p"
        enc = (
            ["-c:v", "h264_vaapi", "-qp", "20", "-g", "60"]
            if hw
            else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
        )
        args += ["-filter_complex", f"[0:v]split=2[a][b];[a]{rec}[rec];[b]scale=-2:480[pv]", "-map", "[rec]"]
        if mic:
            args += ["-map", "1:a", "-c:a", "aac", "-b:a", "256k", "-ar", "48000"]
        args += [*enc, "-movflags", "+frag_keyframe+empty_moov", str(path)]  # readable even if cut off
        args += ["-map", "[pv]", "-q:v", "7", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]
        self.spawn(args)

    def spawn(self, args):
        self.proc = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-v", "error", "-y", *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        threading.Thread(target=read_jpegs, args=(self.proc.stdout,), daemon=True).start()

    def stop_proc(self):
        if self.proc:
            try:
                if self.proc.stdin:
                    self.proc.stdin.write(b"q")  # ffmpeg finishes the file properly
                    self.proc.stdin.flush()
                self.proc.wait(timeout=8)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                self.proc.kill()
            err = (self.proc.stderr.read() or b"").decode(errors="replace").strip() if self.proc.stderr else ""
            if err and self.proc.returncode not in (0, 255):
                self.error = err.splitlines()[-1][:200]
            self.proc = None

    def close(self):
        self.stop_proc()
        self.dev, self.mode = "", None


def main(film, parent=0):
    film = Path(film)
    ctl, live = film / "edit" / "capture.json", film / "edit" / "live.json"
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stream)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sound, cam = Sound(), Camera()
    want: dict = {}
    seq, since, done = 0, 0.0, []
    while True:
        try:
            c = json.loads(ctl.read_text())
        except (OSError, ValueError):
            c = {}
        if c.get("do") == "quit":
            break
        if parent and not Path(f"/proc/{parent}").exists():
            if since:  # Eiga went away mid-take: keep what was filmed
                cam.preview()
            break
        if c.get("mic") != want.get("mic"):
            sound.start(c.get("mic", ""))
        if c.get("camera") != want.get("camera") and not since:
            cam.open(c.get("camera", ""))
        want = c
        if c.get("seq", 0) > seq:
            seq = c["seq"]
            if c.get("do") == "record" and not since:
                path = film / "footage" / f"{c.get('take') or time.strftime('Take %H%M%S')}.mp4"
                if cam.dev:
                    cam.record(path, c.get("mic", ""))
                since = time.time()
            elif c.get("do") == "stop" and since:
                if cam.dev and cam.file:
                    cam.preview()
                    done.append({"seq": seq, "file": cam.file, "length": round(time.time() - since, 1)})
                    cam.file = ""
                else:
                    done.append({"seq": seq, "file": "", "length": round(time.time() - since, 1)})
                since = 0.0
        if cam.proc and cam.proc.poll() is not None and not cam.error:
            err = (cam.proc.stderr.read() or b"").decode(errors="replace").strip() if cam.proc.stderr else ""
            cam.error = (err.splitlines()[-1] if err else "The camera stopped.")[:200]
            cam.proc = None
        write_json(
            live,
            {
                "port": server.server_address[1],
                "camera": {
                    "dev": cam.dev,
                    "mode": f"{cam.mode[1]}×{cam.mode[2]} 30p" if cam.mode else "",
                    "error": cam.error,
                },
                "sound": sound.state(),
                "recording": round(time.time() - since, 1) if since else 0,
                "done": done[-10:],
                "at": time.time(),
            },
        )
        time.sleep(0.2)
    cam.close()
    sound.stop()


if __name__ == "__main__":
    if sys.argv[1] == "devices":
        print(json.dumps({"cameras": cameras(), "mics": mics()}))
    else:
        main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 0)
