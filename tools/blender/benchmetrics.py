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
# subject (#164): mask growth (px at 640x360), block size and the share of a block that makes it a subject block
SUBJECT_GROW, SUBJECT_BLOCK, SUBJECT_COVER = 2, 8, 0.25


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


def ssim_map(a, b, r=3):
    """Per-pixel SSIM of two grey float arrays (0..255) of the same shape, 7x7 uniform window."""
    a = np.asarray(a, np.float64)
    b = np.asarray(b, np.float64)
    if a.shape != b.shape:
        raise ValueError(f"ssim: shapes differ {a.shape} vs {b.shape}")
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    ma, mb = _box(a, r), _box(b, r)
    va = _box(a * a, r) - ma * ma
    vb = _box(b * b, r) - mb * mb
    cov = _box(a * b, r) - ma * mb
    return ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))


def ssim(a, b, r=3, mask=None):
    """Mean SSIM of two grey float arrays (0..255) of the same shape; with mask (0..255 or bool, same shape) the mean
    over the masked pixels only (None when the mask is empty)."""
    s = ssim_map(a, b, r)
    if mask is None:
        return float(s.mean())
    m = np.asarray(mask) > (0 if np.asarray(mask).dtype == bool else 127)
    return float(s[m].mean()) if m.any() else None


def load_mask(path, size=(W, H), grow=SUBJECT_GROW):
    """Subject mask (white = subject) as bool (h, w) at the metric size, grown by `grow` px so motion blur and DOF
    edges of the beauty count as subject."""
    m = load_gray(path, size) > 127
    if grow > 0:
        m = _box(m.astype(np.float64), grow) > 0
    return m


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


def flicker(frames, block=BLOCK, radius=RADIUS, masks=None):
    """frames: grey arrays in order (>= 2). -> {"tex", "smooth", "ratio", "p95", "textured_share", "pairs"}
    (medians over the pairs; tex/smooth None when no block of that kind). masks (bool arrays, one per frame, #164):
    adds "subject" = median residual of the SUBJECT_BLOCK px blocks the subject covers (>= SUBJECT_COVER of the block,
    textured or not: a creature is small in a wide shot) and "subject_share" (share of those blocks)."""
    if len(frames) < 2:
        raise ValueError("flicker needs at least 2 consecutive frames")
    rows, subj = [], []
    for k in range(len(frames) - 1):
        res, std = pair_residual(frames[k], frames[k + 1], block, radius)
        tex, smo = std > TEXTURED, std < SMOOTH
        rows.append((float(np.median(res[tex])) if tex.any() else np.nan,
                     float(np.median(res[smo])) if smo.any() else np.nan,
                     float(np.percentile(res[tex], 95)) if tex.any() else np.nan, float(tex.mean())))
        if masks is not None:
            sres, _ = pair_residual(frames[k], frames[k + 1], SUBJECT_BLOCK, radius)
            cover = _blocks(np.asarray(masks[k], np.float32), SUBJECT_BLOCK).mean((1, 3)) >= SUBJECT_COVER
            subj.append((float(np.median(sres[cover])) if cover.any() else np.nan, float(cover.mean())))
    r = np.array(rows)

    def med(col, arr=r):
        v = arr[:, col]
        return None if np.all(np.isnan(v)) else round(float(np.nanmedian(v)), 4)
    tex, smo = med(0), med(1)
    out = {"tex": tex, "smooth": smo, "ratio": round(tex / max(smo or 0.0, 0.3), 4) if tex is not None else None,
           "p95": med(2), "textured_share": round(float(np.nanmean(r[:, 3])), 4), "pairs": len(rows)}
    if masks is not None:
        sa = np.array(subj)
        out["subject"] = med(0, sa)
        out["subject_share"] = round(float(np.nanmean(sa[:, 1])), 4)
    return out


def frame_files(folder, start=0, count=None):
    files = sorted(glob.glob(os.path.join(folder, "*.png")))
    return files[start:start + count] if count else files[start:]


def mp4_cmd(ff, path, start, count, size=(W, H)):
    """ffmpeg command of frames_from_mp4: frame-exact at any frame rate (select by frame number, not a 24 fps seek)."""
    w, h = size
    return [ff, "-loglevel", "error", "-i", path, "-vf",
            f"select=gte(n\\,{int(start)}),scale={w}:{h}:flags=area,format=gray", "-fps_mode", "passthrough",
            "-frames:v", str(count), "-f", "rawvideo", "-"]


def frames_from_mp4(ff, path, start, count, size=(W, H), fps=None):
    """count grey frames from an mp4 (ffmpeg rawvideo), starting at frame `start` (frame number, any fps; `fps` is
    ignored, kept for old callers)."""
    w, h = size
    cmd = mp4_cmd(ff, path, start, count, size)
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
