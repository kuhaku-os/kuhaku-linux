#!/usr/bin/env python3
"""Eiga's music builder: an original score, synthesised from scratch for one film (no samples).

Nothing in it belongs to anyone else, so it can never draw a copyright claim. Claude writes the
plan from the cut (how many bars each part lasts, how much is going on, where a hit lands);
this renders it with numpy alone: piano, warm pads, plucked arpeggios, soft drums, sub bass,
risers and impacts, a reverb, a gentle limiter.

    eiga_score.py PLAN.json OUT.wav

PLAN: {"bpm": 96, "style": "a"|"b", "sections": [{"bars": 4, "level": -1..4, "melody": true,
"riser": false}], "hits": [seconds]}
level -1 silence · 0 piano alone · 1 + warm pad · 2 + pulsing arpeggio and soft kick ·
3 steady groove (kick, claps, bass) · 4 upbeat lift (driving kick, open hats, stabs, lead).
style "a": Bm–G–D–A, straight and easy to follow; "b": D–A/C#–Bm–G, brighter, marimba.
"""

import json
import sys
import wave
from pathlib import Path
from typing import Any

import numpy as np

SR = 48000
rng = np.random.default_rng(11)


def midi(n):
    return 440.0 * 2 ** ((n - 69) / 12)


# --- filters: Butterworth magnitude applied in the frequency domain (zero phase, numpy only) ----
def _filt(x, gain_of_f):
    n = len(x)
    if n == 0:
        return x
    m = 1 << int(np.ceil(np.log2(n + 64)))
    f = np.fft.rfftfreq(m, 1 / SR)
    return np.fft.irfft(np.fft.rfft(x, m) * gain_of_f(f), m)[:n]


def lp(x, fc, order=2):
    fc = min(fc, SR / 2 - 100)
    return _filt(x, lambda f: 1 / np.sqrt(1 + (f / fc) ** (2 * order)))


def hp(x, fc, order=2):
    return _filt(x, lambda f: 1 / np.sqrt(1 + (fc / np.maximum(f, 1e-3)) ** (2 * order)))


def bp(x, lo, hi):
    return hp(lp(x, hi), lo)


def sweep_lp(x, f0, f1):
    """A lowpass whose cutoff glides from f0 to f1 (exponentially), by overlapping windows."""
    n = len(x)
    blk, hop = 2048, 1024
    out = np.zeros(n + blk)
    win = np.hanning(blk)
    pad = np.concatenate([x, np.zeros(blk)])
    f = np.fft.rfftfreq(blk, 1 / SR)
    for s in range(0, n, hop):
        fc = min(f0 * (f1 / f0) ** (s / max(n - 1, 1)), SR / 2 - 100)
        seg = pad[s : s + blk] * win
        out[s : s + blk] += np.fft.irfft(np.fft.rfft(seg) / np.sqrt(1 + (f / fc) ** 4), blk)
    return out[:n]  # Hann windows at half overlap add up to one


def convolve(a, b):
    n = len(a) + len(b) - 1
    m = 1 << int(np.ceil(np.log2(n)))
    return np.fft.irfft(np.fft.rfft(a, m) * np.fft.rfft(b, m), m)[:n]


def env_adsr(n, a, d, s, r):
    a, d, r = int(a * SR), int(d * SR), int(r * SR)
    e = np.ones(n) * s
    if a:
        e[: min(a, n)] = np.linspace(0, 1, a)[: min(a, n)]
    if d and a < n:
        e[a : min(a + d, n)] = np.linspace(1, s, d)[: min(a + d, n) - a]
    if r:
        e[max(0, n - r) :] *= np.linspace(1, 0, min(r, n))
    return e


# --- voices -------------------------------------------------------------------------------------
def piano(f, dur, vel=0.6):
    n = int((dur + 2.5) * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    B = 0.0004
    for k in range(1, 12):
        fk = f * k * np.sqrt(1 + B * k * k)
        if fk > SR / 2.2:
            break
        amp = (1.0 / k**1.3) * (1 + 0.5 * vel * (k > 2))
        dec = np.exp(-t * (0.7 + 0.5 * k) * (0.6 + f / 900))
        out += amp * np.sin(2 * np.pi * fk * t + rng.uniform(0, 6.28)) * dec
    out += lp(rng.standard_normal(n), 2500) * np.exp(-t * 120) * 0.12
    out *= env_adsr(n, 0.003, 0, 1, 0.05)
    off = int(dur * SR)
    if off < n:
        out[off:] *= np.exp(-np.arange(n - off) / SR * 6)
    return out * vel * 0.35


def pad(f, dur, bright=1.0):
    n = int((dur + 1.5) * SR)
    t = np.arange(n) / SR
    out = np.zeros((n, 2))
    for i, det in enumerate([-0.12, -0.05, 0.0, 0.06, 0.13]):
        saw = 2 * ((f * (1 + det / 100 * 8) * t + rng.uniform(0, 1)) % 1) - 1
        pan = i / 4
        out[:, 0] += saw * (1 - pan)
        out[:, 1] += saw * pan
    cut = 600 + 1500 * bright
    out = np.stack([lp(out[:, 0], cut, 4), lp(out[:, 1], cut, 4)], 1)
    return out * env_adsr(n, 1.0, 0.5, 0.8, 1.5)[:, None] * 0.045


def pluck(f, dur=0.3, bright=1.0):
    n = int((dur + 0.5) * SR)
    t = np.arange(n) / SR
    saw = 2 * ((f * t) % 1) - 1 + 0.5 * (2 * ((f * 1.005 * t) % 1) - 1)
    return sweep_lp(saw, 4000 * bright, 350) * np.exp(-t * 8) * 0.10


def marimba(f, dur=0.3, bright=1.0):
    n = int(0.9 * SR)
    t = np.arange(n) / SR
    y = (
        np.sin(2 * np.pi * f * t) * np.exp(-t * 9)
        + 0.35 * np.sin(2 * np.pi * f * 3.99 * t) * np.exp(-t * 28)
        + 0.15 * np.sin(2 * np.pi * f * 9.2 * t) * np.exp(-t * 60)
    )
    return y * 0.13


def stab(freqs, dur):
    n = int((dur + 0.4) * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    for f in freqs:
        for det in (-0.07, 0.07):
            y += 2 * ((f * (1 + det / 100 * 6) * t) % 1) - 1
    return sweep_lp(y, 6000, 500) * np.exp(-t * 5) * 0.05


def lead(f, dur):
    n = int((dur + 0.6) * SR)
    t = np.arange(n) / SR
    vib = 1 + 0.004 * np.sin(2 * np.pi * 5.2 * t) * np.clip(t * 2, 0, 1)
    ph = 2 * np.pi * np.cumsum(f * vib) / SR
    y = np.sin(ph) + 0.35 * np.sin(2 * ph) + 0.15 * np.sin(3 * ph)
    return lp(y, 3500) * env_adsr(n, 0.04, 0.2, 0.7, 0.4) * 0.11


def kick(strength=1.0):
    n = int(0.55 * SR)
    t = np.arange(n) / SR
    f = 44 + 140 * np.exp(-t * 28)
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 6.5)
    y += lp(rng.standard_normal(n), 4000) * np.exp(-t * 250) * 0.25
    return np.tanh(y * 1.6 * strength) * 0.8


def clap():
    n = int(0.4 * SR)
    t = np.arange(n) / SR
    nz = bp(rng.standard_normal(n), 900, 5000)
    e = np.zeros(n)
    for d in (0, 0.011, 0.023):
        k = int(d * SR)
        e[k:] += np.exp(-(t[: n - k]) * 90)
    e += np.exp(-t * 14) * 0.35
    return nz * e * 0.22


def hat(open_=False):
    n = int((0.28 if open_ else 0.05) * SR)
    t = np.arange(n) / SR
    return hp(rng.standard_normal(n), 7500, 4) * np.exp(-t * (14 if open_ else 80)) * 0.07


def sub(f, dur):
    n = int((dur + 0.2) * SR)
    t = np.arange(n) / SR
    y = np.tanh(1.5 * (np.sin(2 * np.pi * f * t) + 0.2 * np.sin(4 * np.pi * f * t)))
    return y * env_adsr(n, 0.008, 0.1, 0.85, 0.12) * 0.24


def riser(dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    e = (t / dur) ** 2.2
    y = sweep_lp(rng.standard_normal(n), 300, 9000) * e * 0.10
    y = y + np.sin(2 * np.pi * np.cumsum(200 * (2 ** (3 * t / dur))) / SR) * e * 0.03
    return np.stack([y, np.roll(y, 240)], 1)


def impact():
    n = int(3.5 * SR)
    t = np.arange(n) / SR
    f = 30 + 70 * np.exp(-t * 9)
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 1.4) * 0.8
    y += lp(rng.standard_normal(n), 1200) * np.exp(-t * 5) * 0.18
    return np.stack([y, y], 1)


def reverb_ir(sec=3.4):
    n = int(sec * SR)
    t = np.arange(n) / SR
    ir = rng.standard_normal((n, 2)) * np.exp(-t * 6.9 / sec)[:, None]
    ir = np.stack([lp(ir[:, 0], 6500), lp(ir[:, 1], 5500)], 1)
    ir[: int(0.02 * SR)] *= np.linspace(0, 1, int(0.02 * SR))[:, None]
    return ir / np.sqrt((ir**2).sum(0))


def add(buf, x, at):
    s = int(at * SR)
    if s >= len(buf) or s < 0:
        return
    if x.ndim == 1:
        x = np.stack([x, x], 1)
    x = x.copy()
    f = min(len(x), 480)
    x[-f:] *= np.linspace(1, 0, f)[:, None]
    x[:24] *= np.linspace(0, 1, 24)[:, None]
    e = min(len(buf), s + len(x))
    buf[s:e] += x[: e - s]


STYLES: dict[str, dict[str, Any]] = {
    "a": {  # Bm – G – D – A, straight and easy to follow
        "chords": [
            {"root": 47, "voice": [54, 59, 62, 66], "top": [71, 74]},
            {"root": 43, "voice": [50, 55, 59, 62], "top": [67, 71]},
            {"root": 50, "voice": [54, 57, 62, 66], "top": [69, 74]},
            {"root": 45, "voice": [52, 57, 61, 64], "top": [69, 73]},
        ],
        "motif": [
            [(0, 74), (1.5, 73), (2, 71), (3, 69)],
            [(0, 71), (2, 74), (3, 76)],
            [(0, 78), (1.5, 76), (2, 74), (3, 73)],
            [(0, 73), (2, 69), (3.5, 71)],
        ],
        "lead": [
            [(0, 86, 1.5), (1.5, 85, 0.5), (2, 83, 2)],
            [(0, 83, 2), (2, 86, 2)],
            [(0, 90, 1.5), (1.5, 88, 0.5), (2, 86, 2)],
            [(0, 85, 3), (3, 81, 1)],
        ],
        "pluck": pluck,
    },
    "b": {  # D – A/C# – Bm – G, brighter, a marimba-like pluck
        "chords": [
            {"root": 50, "voice": [54, 57, 62, 66], "top": [74, 78]},
            {"root": 49, "voice": [52, 57, 61, 64], "top": [73, 76]},
            {"root": 47, "voice": [54, 59, 62, 66], "top": [71, 74]},
            {"root": 43, "voice": [55, 59, 62, 67], "top": [71, 74]},
        ],
        "motif": [
            [(0, 78), (0.5, 76), (1, 74), (2, 76), (3, 74)],
            [(0, 73), (1, 76), (2.5, 73)],
            [(0, 74), (0.5, 76), (1, 78), (2, 81), (3, 78)],
            [(0, 79), (1.5, 78), (2, 74), (3, 76)],
        ],
        "lead": [
            [(0, 90, 1), (1, 88, 1), (2, 86, 2)],
            [(0, 85, 2), (2, 88, 2)],
            [(0, 86, 1), (1, 88, 1), (2, 90, 2)],
            [(0, 91, 1.5), (1.5, 90, 0.5), (2, 86, 2)],
        ],
        "pluck": marimba,
    },
}


def render(plan, progress=None):
    style = STYLES.get(plan.get("style", "a"), STYLES["a"])
    chords, motif, leads, plk = style["chords"], style["motif"], style["lead"], style["pluck"]
    bpm = float(plan.get("bpm", 96))
    beat = 60 / bpm
    bar = 4 * beat
    secs = plan["sections"]
    total_bars = sum(int(s["bars"]) for s in secs)
    N = int((total_bars * bar + 6) * SR)
    dry = np.zeros((N, 2))
    send = np.zeros_like(dry)
    drums = np.zeros_like(dry)
    bassbus = np.zeros_like(dry)
    t0, bi, done = 0.0, 0, 0
    for si, sec in enumerate(secs):
        L, nb = int(sec["level"]), int(sec["bars"])
        nxt = int(secs[si + 1]["level"]) if si + 1 < len(secs) else -1
        if sec.get("riser") or (nxt >= 3 and nxt > L):
            rl = min(nb, 2) * bar
            add(send, riser(rl) * 0.8, t0 + nb * bar - rl)
            add(dry, riser(rl) * 0.6, t0 + nb * bar - rl)
        for b in range(nb):
            done += 1
            if progress:
                progress(done / max(1, total_bars))
            ch = chords[bi % 4]
            tb = t0 + b * bar
            last_bar = b == nb - 1
            if L < 0:
                bi += 1
                continue
            vel = 0.30 if L >= 3 else 0.38
            for i, m in enumerate(ch["voice"]):
                add(send, piano(midi(m), bar * 0.95, vel), tb + i * 0.018)
            if sec.get("melody", True) and L < 4:
                for bt, m in motif[bi % 4]:
                    p = piano(midi(m), beat * 1.3, 0.55)
                    add(dry, p * 0.55, tb + bt * beat)
                    add(send, p, tb + bt * beat)
            if L >= 1:
                for m in ch["voice"][1:] + ch["top"][:1]:
                    add(send, pad(midi(m), bar, 0.4 + 0.25 * L), tb)
            if L >= 2:
                arp = ch["voice"][1:] + ch["top"][:1]
                steps = 16 if L >= 3 else 8
                step = bar / steps
                for k in range(steps):
                    note = arp[k % len(arp)] + (12 if (k % 8 >= 4 and L >= 4) else 0)
                    pl = plk(midi(note), bright=0.6 + 0.15 * L)
                    pan = 0.5 + 0.4 * np.sin(k * 1.7)
                    add(dry, np.stack([pl * (1 - pan), pl * pan], 1) * 0.75, tb + k * step)
                    add(send, pl * 0.45, tb + k * step)
                if L == 2:
                    for q in (0, 2):
                        add(drums, kick(0.6) * 0.45, tb + q * beat)
            if L >= 3:
                for q in range(4):
                    add(drums, kick(1.0 if L >= 4 else 0.8) * (1.0 if L >= 4 else 0.75), tb + q * beat)
                    add(drums, hat() * (0.8 if L >= 4 else 0.6), tb + q * beat + beat / 2)
                    if L >= 4:
                        add(drums, hat() * 0.4, tb + q * beat + beat * 0.25)
                        add(drums, hat() * 0.4, tb + q * beat + beat * 0.75)
                        add(drums, hat(True) * 0.7, tb + q * beat + beat / 2)
                fill = last_bar and nxt > L
                for q in (1, 3):
                    if fill and q == 3:
                        for k in range(4):
                            add(drums, clap() * (0.5 + 0.15 * k), tb + 3 * beat + k * beat / 4)
                    else:
                        add(drums, clap() * (0.9 if L >= 4 else 0.55), tb + q * beat)
                r = midi(ch["root"] - 12)
                if L >= 4:
                    for k in range(8):
                        add(bassbus, sub(r * (2 if k % 2 else 1), beat * 0.45), tb + k * beat / 2)
                else:
                    add(bassbus, sub(r, bar * 0.9), tb)
            if L >= 4:
                add(dry, stab([midi(m) for m in ch["voice"][1:]], beat * 0.5), tb)
                add(send, stab([midi(m) for m in ch["voice"][1:]], beat * 0.5) * 0.8, tb + 2.5 * beat)
                for bt, m, d in leads[bi % 4]:
                    ld = lead(midi(m), d * beat)
                    add(dry, ld * 0.8, tb + bt * beat)
                    add(send, ld * 0.7, tb + bt * beat)
            bi += 1
        t0 += nb * bar
    for h in plan.get("hits", []):
        add(dry, impact() * 0.85, float(h))
    ir = reverb_ir()
    wet = np.stack([convolve(send[:, 0], ir[:, 0])[:N], convolve(send[:, 1], ir[:, 1])[:N]], 1)
    kenv = lp(np.abs(drums[:, 0]), 10)  # the kick pumps the bed and bass a little
    duck = 1 - np.clip(kenv * 2.0, 0, 0.5)
    mix = dry * 0.9 + wet * 0.55 * duck[:, None] + bassbus * duck[:, None] * 0.9 + drums * 0.62
    mix = np.stack([hp(mix[:, 0], 28), hp(mix[:, 1], 28)], 1)
    mix = np.tanh(mix * 1.5) / 1.5
    return mix * (0.89 / (np.abs(mix).max() + 1e-9))


def write_wav(path, x):
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


if __name__ == "__main__":
    from eiga_media import Status

    plan_path, out = Path(sys.argv[1]), Path(sys.argv[2])
    st = Status(out.with_suffix(".status.json"))
    try:
        st.set("Composing", 0.01, force=True)
        mix = render(json.loads(plan_path.read_text()), lambda p: st.set("Composing", 0.9 * p))
        st.set("Writing it down", 0.95, force=True)
        part = out.with_suffix(".part.wav")
        write_wav(part, mix)
        part.replace(out)
        st.done(out=str(out))
    except Exception as e:
        st.fail(e)
