#!/usr/bin/env python3
"""Turn an image (PNG, JPG, GIF, WebP, SVG...) into a channel "logomark" for channels.json.

The bridge draws every channel logo from a 32x32 grid of letters, one letter per color
(see "logomark" in the README). This shrinks an image to that grid, reduces it to a few
colors and prints the JSON to paste into a channel:

    python3 tools/logomark.py logo.png --color "#c0392b" --preview preview.png

Colors close to the channel's own shades (c, d, l) or the built-in palette (k, n, s, p, g, o)
reuse those letters; the rest get letters of their own in "palette". Needs ffmpeg; SVGs use
rsvg-convert when it's installed. No Python packages needed.
"""
import argparse
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from spelunkr2jellyfin import logo_palette, render_logo  # noqa: E402

GRID = 32
SPARE = "abefhijmqrtuvwxyz"     # letters not used by the built-in palette


def rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def hexc(c):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in c)


def dist(a, b):
    """Rough perceptual distance (weighted RGB, the 'redmean' formula)."""
    rm = (a[0] + b[0]) / 2
    dr, dg, db = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return math.sqrt((2 + rm / 256) * dr * dr + 4 * dg * dg + (2 + (255 - rm) / 256) * db * db)


def load(path, fit, scaler, ffmpeg, bg):
    """The image as GRID*GRID RGBA pixels."""
    with tempfile.TemporaryDirectory() as tmp:
        src = path
        if path.lower().endswith(".svg") and shutil.which("rsvg-convert"):
            src = os.path.join(tmp, "svg.png")
            subprocess.run(["rsvg-convert", "-w", "512", "-a", "-o", src, path], check=True)
        if fit == "cover":
            vf = "scale=%d:%d:force_original_aspect_ratio=increase:flags=%s,crop=%d:%d" % (GRID, GRID, scaler, GRID, GRID)
        elif fit == "stretch":
            vf = "scale=%d:%d:flags=%s" % (GRID, GRID, scaler)
        else:
            vf = ("scale=%d:%d:force_original_aspect_ratio=decrease:flags=%s,format=rgba,"
                  "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black@0" % (GRID, GRID, scaler, GRID, GRID))
        vf = "format=rgba," + vf + ",format=rgba"
        raw = subprocess.run([ffmpeg, "-v", "error", "-i", src, "-frames:v", "1", "-vf", vf,
                              "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"],
                             check=True, capture_output=True).stdout
    if len(raw) != GRID * GRID * 4:
        sys.exit("ffmpeg returned %d bytes, expected %d" % (len(raw), GRID * GRID * 4))
    px = [tuple(raw[i:i + 4]) for i in range(0, len(raw), 4)]
    if bg:                       # treat this color as see-through (images without transparency)
        b = rgb(bg)
        px = [(r, g, bl, 0) if dist((r, g, bl), b) < 40 else (r, g, bl, a) for r, g, bl, a in px]
    return px


def kmeans(points, k, seed=1):
    """Plain k-means with k-means++ start; deterministic."""
    uniq = list(dict.fromkeys(points))
    if len(uniq) <= k:
        return uniq
    rnd = random.Random(seed)
    centers = [rnd.choice(points)]
    while len(centers) < k:
        d = [min(dist(p, c) for c in centers) ** 2 for p in points]
        total = sum(d)
        if not total:
            break
        r, acc = rnd.random() * total, 0
        for p, w in zip(points, d):
            acc += w
            if acc >= r:
                centers.append(p)
                break
    for _ in range(30):
        groups = [[] for _ in centers]
        for p in points:
            groups[min(range(len(centers)), key=lambda i: dist(p, centers[i]))].append(p)
        new = [tuple(sum(v[j] for v in g) / len(g) for j in range(3)) if g else c for g, c in zip(groups, centers)]
        if new == centers:
            break
        centers = new
    return centers


def convert(px, colors, channel_color, snap, alpha):
    opaque = [p[:3] for p in px if p[3] >= alpha]
    if not opaque:
        sys.exit("the image is entirely transparent")
    known = logo_palette(channel_color)          # c, d, l from the channel color + the fixed ones
    letters, extra, spare = {}, {}, iter(SPARE)
    centers = kmeans(opaque, colors)
    for c in centers:
        best = min(known, key=lambda k: dist(c, rgb(known[k])))
        if dist(c, rgb(known[best])) <= snap:
            letters[c] = best
        else:
            name = next(spare, None)
            if name is None:
                sys.exit("too many colors; lower --colors")
            letters[c] = name
            extra[name] = hexc(c)
    rows = []
    for y in range(GRID):
        row = ""
        for x in range(GRID):
            p = px[y * GRID + x]
            row += "." if p[3] < alpha else letters[min(centers, key=lambda c: dist(p[:3], c))]
        rows.append(row)
    used = {ch for r in rows for ch in r}
    lm = {"type": "pixel", "rows": rows}
    if any(k in used for k in extra):
        lm["palette"] = {k: v for k, v in extra.items() if k in used}
    return lm


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("image", help="PNG, JPG, GIF, WebP, SVG... (anything ffmpeg can read)")
    ap.add_argument("--color", default="#666666", help="the channel's color, so its shades reuse c/d/l (default #666666)")
    ap.add_argument("--colors", type=int, default=6, help="how many colors to keep (default 6)")
    ap.add_argument("--snap", type=float, default=60,
                    help="how close a color must be to a built-in one to reuse its letter; 0 never reuses (default 60)")
    ap.add_argument("--fit", choices=["contain", "cover", "stretch"], default="contain",
                    help="contain keeps the whole image (default), cover fills the square and crops")
    ap.add_argument("--scaler", default="area",
                    help="ffmpeg scaler: area (default, smooth) or neighbor (for pixel art already on a grid)")
    ap.add_argument("--alpha", type=int, default=128, help="pixels less opaque than this become see-through (default 128)")
    ap.add_argument("--transparent", metavar="HEX", help="also treat this background color as see-through, e.g. #ffffff")
    ap.add_argument("--preview", metavar="PNG", help="also write the logo as the bridge draws it")
    ap.add_argument("--scale", type=int, default=8, help="preview pixel size (default 8)")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--compact", action="store_true", help="print the JSON on one line")
    a = ap.parse_args()

    lm = convert(load(a.image, a.fit, a.scaler, a.ffmpeg, a.transparent), a.colors, a.color, a.snap, a.alpha)
    if a.preview:
        with open(a.preview, "wb") as f:
            f.write(render_logo({"color": a.color, "logomark": lm}, scale=a.scale))
    if a.compact:
        print(json.dumps({"logomark": lm}))
    else:   # one grid row per line, so it reads like the picture
        rows = ",\n      ".join(json.dumps(r) for r in lm["rows"])
        pal = (',\n    "palette": %s' % json.dumps(lm["palette"])) if lm.get("palette") else ""
        print('"logomark": {\n    "type": "pixel",\n    "rows": [\n      %s\n    ]%s\n}' % (rows, pal))


if __name__ == "__main__":
    main()
