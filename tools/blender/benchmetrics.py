"""Image metrics of the fast pipeline (issues #108, #109), numpy + Pillow, CPU only: SSIM against a reference render,
the flicker index of consecutive frames and a contact sheet. Used by `blender.py bench` and `blender.py flicker`.

Flicker (the lab's metric of 2026-11-30, re-implemented): frames to grey 640x360; for each 16x16 block of frame k the
best match in frame k+1 within +-10 px (motion compensated) gives a residual (mean |diff|, 0..255). Textured blocks
(std > 4: leaves, bark, grass) and smooth blocks (std < 1.5: sky, water) are reported apart; the index compared
between presets is the median textured residual (`tex`), as a ratio to the reference render's on the same frames.
Colour noise, LOD swaps and tint changes raise `tex` with no camera-motion excuse.
"""
import glob
import os
import subprocess

import numpy as np
from PIL import Image, ImageDraw

W, H, BLOCK, RADIUS = 640, 360, 16, 10
TEXTURED, SMOOTH = 4.0, 1.5


def load_gray(path, size=(W, H)):
    """float32 (h, w) grey 0..255, box-resized to size."""
    with Image.open(path) as im:
        return np.asarray(im.convert("L").resize(size, Image.BOX), np.float32)


def _box(x, r):
    """Mean over a (2r+1)^2 window (edges replicated), via summed-area tables."""
    k = 2 * r + 1
    p = np.pad(x, r, mode="edge").astype(np.float64)
    s = np.cumsum(np.cumsum(p, 0), 1)
    s = np.pad(s, ((1, 0), (1, 0)))
    out = s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k]
    return out / (k * k)


def ssim(a, b, r=3):
    """Mean SSIM of two grey float arrays (0..255) of the same shape, 7x7 uniform window."""
    a = np.asarray(a, np.float64)
    b = np.asarray(b, np.float64)
    if a.shape != b.shape:
        raise ValueError(f"ssim: shapes differ {a.shape} vs {b.shape}")
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    ma, mb = _box(a, r), _box(b, r)
    va = _box(a * a, r) - ma * ma
    vb = _box(b * b, r) - mb * mb
    cov = _box(a * b, r) - ma * mb
    s = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))
    return float(s.mean())


def _blocks(x, b):
    h, w = (x.shape[0] // b) * b, (x.shape[1] // b) * b
    return x[:h, :w].reshape(h // b, b, w // b, b)


def pair_residual(a, b, block=BLOCK, radius=RADIUS):
    """(best residual per block of a matched in b within +-radius px, std per block of a)."""
    h, w = (a.shape[0] // block) * block, (a.shape[1] // block) * block
    a = a[:h, :w]
    bp = np.pad(b[:h, :w], radius, mode="edge")
    best = np.full((h // block, w // block), 1e9, np.float32)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            sh = bp[radius + dy:radius + dy + h, radius + dx:radius + dx + w]
            best = np.minimum(best, _blocks(np.abs(a - sh), block).mean((1, 3)))
    return best, _blocks(a, block).std((1, 3))


def flicker(frames, block=BLOCK, radius=RADIUS):
    """frames: grey arrays in order (>= 2). -> {"tex", "smooth", "ratio", "p95", "textured_share", "pairs"}
    (medians over the pairs; tex/smooth None when no block of that kind)."""
    if len(frames) < 2:
        raise ValueError("flicker needs at least 2 consecutive frames")
    rows = []
    for k in range(len(frames) - 1):
        res, std = pair_residual(frames[k], frames[k + 1], block, radius)
        tex, smo = std > TEXTURED, std < SMOOTH
        rows.append((float(np.median(res[tex])) if tex.any() else np.nan,
                     float(np.median(res[smo])) if smo.any() else np.nan,
                     float(np.percentile(res[tex], 95)) if tex.any() else np.nan, float(tex.mean())))
    r = np.array(rows)

    def med(col):
        v = r[:, col]
        return None if np.all(np.isnan(v)) else round(float(np.nanmedian(v)), 4)
    tex, smo = med(0), med(1)
    return {"tex": tex, "smooth": smo, "ratio": round(tex / max(smo or 0.0, 0.3), 4) if tex is not None else None,
            "p95": med(2), "textured_share": round(float(np.nanmean(r[:, 3])), 4), "pairs": len(rows)}


def frame_files(folder, start=0, count=None):
    files = sorted(glob.glob(os.path.join(folder, "*.png")))
    return files[start:start + count] if count else files[start:]


def frames_from_mp4(ff, path, start, count, size=(W, H), fps=24.0):
    """count grey frames from an mp4 (ffmpeg rawvideo), starting at frame `start`."""
    w, h = size
    cmd = [ff, "-loglevel", "error", "-ss", f"{start / float(fps):.4f}", "-i", path, "-frames:v", str(count),
           "-vf", f"scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    n = len(raw) // (w * h)
    return [np.frombuffer(raw[i * w * h:(i + 1) * w * h], np.uint8).reshape(h, w).astype(np.float32)
            for i in range(n)]


def contact_sheet(tiles, out, width=480, title=None):
    """tiles: [(label, png path)] -> one PNG row-wrapped at 3 per row (never overwrites: caller checks)."""
    ims = []
    for label, path in tiles:
        with Image.open(path) as im:
            im = im.convert("RGB")
            hh = max(1, round(im.height * width / im.width))
            ims.append((label, im.resize((width, hh), Image.LANCZOS)))
    if not ims:
        return None
    cols = min(3, len(ims))
    rows = -(-len(ims) // cols)
    th = max(im.height for _, im in ims) + 22
    top = 26 if title else 0
    sheet = Image.new("RGB", (cols * width, rows * th + top), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    if title:
        d.text((8, 6), title, fill=(230, 230, 230))
    for i, (label, im) in enumerate(ims):
        x, y = (i % cols) * width, top + (i // cols) * th
        sheet.paste(im, (x, y + 22))
        d.text((x + 6, y + 5), label, fill=(230, 230, 230))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    sheet.save(out, "PNG")
    return out
