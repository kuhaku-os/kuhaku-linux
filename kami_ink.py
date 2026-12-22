"""Kami's drawings: strokes kept inside an ordinary SVG file, so any program can show the drawing and
Kami can go on drawing it.

A drawing is {"w": 1000, "h": 400, "strokes": [{"c": "ink", "w": 3, "p": [[x, y, pressure], …]}]}.
Its width is always 1000 of its own units, whatever the screen. In the SVG each stroke is a path (what
other programs draw) with its points beside it in data-p (what Kami reads back).
"""

import io
import math
import re
from pathlib import Path
from xml.etree import ElementTree

WIDTH = 1000
MAX_HEIGHT = 20000
COLOURS = {"ink": "#111111", "grey": "#8a8a8a", "red": "#e0301e", "mark": "#e0301e"}
MARK_ALPHA = 0.18  # the marker lets the writing under it through
SVG = "{http://www.w3.org/2000/svg}"


def _num(v, low, high, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return min(high, max(low, v)) if math.isfinite(v) else default


def clean(data):
    """A drawing as it may be saved: known colours, finite numbers, nothing else."""
    strokes = []
    for s in (data or {}).get("strokes") or []:
        pts = [
            [
                round(_num(p[0], -50, WIDTH + 50, 0), 1),
                round(_num(p[1], -50, MAX_HEIGHT, 0), 1),
                round(_num(p[2] if len(p) > 2 else 0.5, 0, 1, 0.5), 2),
            ]
            for p in s.get("p") or []
            if len(p) >= 2
        ]
        if pts:
            c = s.get("c")
            strokes.append({"c": c if c in COLOURS else "ink", "w": round(_num(s.get("w"), 0.5, 80, 3), 1), "p": pts})
    return {"w": WIDTH, "h": round(_num((data or {}).get("h"), 40, MAX_HEIGHT, 320)), "strokes": strokes}


def _path(pts):
    """A smooth line through the points: curves that meet halfway between them."""
    if len(pts) == 1:
        return f"M{pts[0][0]:g} {pts[0][1]:g}h0.1"
    d = [f"M{pts[0][0]:g} {pts[0][1]:g}"]
    for a, b in zip(pts[1:-1], pts[2:], strict=True):
        d.append(f"Q{a[0]:g} {a[1]:g} {(a[0] + b[0]) / 2:g} {(a[1] + b[1]) / 2:g}")
    d.append(f"L{pts[-1][0]:g} {pts[-1][1]:g}")
    return "".join(d)


def to_svg(data):
    d = clean(data)
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" data-kami="ink" width="{d["w"]}" height="{d["h"]}" '
        f'viewBox="0 0 {d["w"]} {d["h"]}" fill="none" stroke-linecap="round" stroke-linejoin="round">'
    ]
    for s in d["strokes"]:
        press = sum(p[2] for p in s["p"]) / len(s["p"])
        width = s["w"] if s["c"] == "mark" else s["w"] * (0.55 + 0.9 * press)
        soft = f' stroke-opacity="{MARK_ALPHA}"' if s["c"] == "mark" else ""
        pts = " ".join(f"{x:g},{y:g},{p:g}" for x, y, p in s["p"])
        out.append(
            f'<path data-c="{s["c"]}" data-w="{s["w"]:g}" stroke="{COLOURS[s["c"]]}"{soft} '
            f'stroke-width="{width:.2f}" d="{_path(s["p"])}" data-p="{pts}"/>'
        )
    return "\n".join([*out, "</svg>\n"])


def is_ink(path):
    """Whether this SVG is one of Kami's drawings (any other SVG is just a picture)."""
    try:
        with Path(path).open(encoding="utf-8") as f:
            return 'data-kami="ink"' in f.read(400)
    except (OSError, UnicodeDecodeError):
        return False


def from_svg(text):
    root = ElementTree.fromstring(text)
    strokes = []
    for el in root.iter(f"{SVG}path"):
        pts = [[float(v) for v in p.split(",")] for p in (el.get("data-p") or "").split()]
        strokes.append({"c": el.get("data-c"), "w": el.get("data-w"), "p": pts})
    return clean({"h": root.get("height"), "strokes": strokes})


def to_png(data, scale=1.0, paper="#ffffff"):
    """The drawing as a PNG on paper: for the clipboard and for the AI to look at."""
    import cairo

    d = clean(data)
    scale = min(scale, 8000 / d["h"])
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, int(d["w"] * scale)), max(1, int(d["h"] * scale)))
    cr = cairo.Context(surface)

    def colour(hexa, alpha=1.0):
        r, g, b = (int(hexa[i : i + 2], 16) / 255 for i in (1, 3, 5))
        cr.set_source_rgba(r, g, b, alpha)

    colour(paper)
    cr.paint()
    cr.scale(scale, scale)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for s in d["strokes"]:
        pts = s["p"]
        if s["c"] == "mark":  # one path, or it would darken where its pieces overlap
            colour(COLOURS["mark"], MARK_ALPHA)
            cr.set_line_width(s["w"])
            cr.move_to(pts[0][0], pts[0][1])
            for p in pts[1:] or [[pts[0][0] + 0.1, pts[0][1]]]:
                cr.line_to(p[0], p[1])
            cr.stroke()
            continue
        colour(COLOURS[s["c"]])
        for a, b in zip(pts, pts[1:] or [[pts[0][0] + 0.1, pts[0][1], pts[0][2]]], strict=False):
            cr.set_line_width(s["w"] * (0.55 + 0.9 * (a[2] + b[2]) / 2))
            cr.move_to(a[0], a[1])
            cr.line_to(b[0], b[1])
            cr.stroke()
    out = io.BytesIO()
    surface.write_to_png(out)
    return out.getvalue()


NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}\.[a-z0-9]{2,5}$")


def safe_name(name):
    """A file name beside the notes that cannot lead anywhere else."""
    return bool(NAME.match(name or ""))
