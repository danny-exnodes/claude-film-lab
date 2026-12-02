#!/usr/bin/env python3
"""Split a multi-view character sheet into the per-view images of `comfy.py run pixal3d --views`, and check a set of
views (#196, #191). CPU only (numpy, Pillow, scipy): no ComfyUI, no GPU, no ledger row.

  python tools/comfy/sheet_split.py split SHEET --out DIR --slug S [--layout 2x2] [--order front,left,back,right]
                     [--bg auto|white|dark] [--panels X0,Y0,X1,Y1;...] [--bg-thr N] [--shadow SD]
                     [--scale height|common] [--mirror right=left]
                     [--size 1536] [--margin 0.06] [--cap 225] [--rgba] [--version 1]
                     [--part NAME=#RRGGBB[:TOL] ...] [--part-views front,left] [--strict]
      SHEET: one image with the views in a grid (--layout ROWSxCOLS: 2x2, 1x3, 1x4 ...), --order = the view of each
      cell in reading order (left to right, top to bottom; '_' skips a cell).
      Cells: on a white sheet from the empty gutters (the widest empty column runs, then in each column the widest
      empty row runs: no hard cut through a tail); on a dark or framed sheet from --panels (the inner box of each
      panel, reading order; a dark sheet without --panels is refused).
      Background: white = light grey pixels connected to the border (a soft cast shadow goes with it) and enclosed
      near-white gaps; dark = dark, not reddish regions (the floor, its reflection, the gaps inside coils). A grey
      subject (a clay render: no colour to tell it from a grey shadow) is masked by brightness instead, also with
      --bg-thr N (min channel >= N = background; default 228) and --shadow SD (removes a soft cast shadow, e.g.
      --bg-thr 170 --shadow 9); the report says which mask ran.
      Every view is cut out, composited on #FFFFFF (or kept as an RGBA cut-out with --rgba: a white-furred creature,
      a dark sheet; pixal3d --views reads the alpha, #195), scaled, its feet on one line, centred in a SIZE square
      with at least MARGIN on every side. --scale height (default): every view to ONE subject height (an AI sheet
      draws its cells at different scales); --scale common: one scale for all views (a rendered orthographic sheet).
      Without --rgba, subject pixels whose channels are all above CAP are scaled down to CAP (the 235 threshold of
      the white-background path would turn them into holes).
      --mirror right=left: the right view is the mirrored left one (a bilaterally symmetric design drawn once).
      Writes <slug>_<view>_v<NN>.png + <slug>_split_v<NN>.json (cells, scales, measurements, flags); never replaces a
      file. The measurements filter seeds: raw height spread of the cells, mirror IoUs (front/back with themselves,
      front with the mirrored back, left with the mirrored right and with the unmirrored right: a "right" cell that
      is a copy of the left one), head side, white pixels on the subject, enclosed white, margins, border. `flags`
      names what is off (SEED_LIMITS); --strict exits 1 when there is one.
      --part: pixels of a named colour (a pearl, an eye) per view and its largest blob; a view of --part-views
      without it is flagged. A colour test: it cannot tell a part from another part of the same colour.

  python tools/comfy/sheet_split.py check --dir DIR --slug S [--version 1] [--views front,left,back,right]
                     [--clay-dir D | --clay VIEW=MASK ...] [--out REPORT.json]
      The consistency check of a set of views. Per view: margins >= 5 %, the 2 % border white (or transparent),
      no white hole inside the silhouette, no subject pixel with all channels >= 235 (RGBA views: not applicable).
      With the clay render or mask of the SAME view (--clay-dir: <slug>_mask_<view>_v<NN>.png, else
      <slug>_clay_<view>_v<NN>.png): silhouette IoU >= 0.85, height within 2 % and feet line within 1 % of that
      view's clay (#191). Heights and mirror IoUs ACROSS views are measured and reported, never failed on their own:
      a perspective rig (FOV 20) shows a long body 13 % taller from the front than from the side, and an asymmetric
      pose cannot mirror; with clay, a pair fails only when it mirrors worse than its own clay pair (- 0.05).
      Exit 0 = every check passed, 1 = a check failed, 2 = refused (missing files, bad arguments).

Adapted from the lab's own experiment scripts (out/_v2-lab/b1/zhulong: grid/scripts/grid_split.py,
f/scripts/row_split.py, sheet/scripts/sheet_check.py and sheet_consistency.py).
"""
import argparse, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
VIEWS = ("front", "left", "back", "right")
SKIP = ("", "_", "-")
WHITE = 235                 # all three channels >= this = background for the white-background path (pixal3d, mesh3d)
# split: what `flags` reports (measured on the Chuc Long sheets, out/_v2-lab/w4/sheet/NOTES.md)
SEED_LIMITS = {"raw_height_spread": 0.10, "self_mirror_iou": 0.60, "head_side": 0.05}
# check: per view, against that view's own clay (#191)
CHECK_LIMITS = {"margin": 0.05, "border_white": 0.98, "iou_clay": 0.85, "height_vs_clay": 0.02,
                "feet_vs_clay": 0.01, "mirror_vs_clay": 0.05}


class Refused(Exception):
    pass


# --- masks ------------------------------------------------------------------------------------------------------------
def _keep_big(fg, share=0.002):
    """Drop the specks: connected parts smaller than `share` of the largest one."""
    import numpy as np
    from scipy import ndimage
    lab, n = ndimage.label(fg)
    if not n:
        return fg
    sizes = ndimage.sum(fg, lab, range(1, n + 1))
    return np.isin(lab, 1 + np.nonzero(sizes >= share * sizes.max())[0])


def mask_white(a, vmin=90, smax=0.06):
    """Subject of an RGB float array on a white sheet: background = light (max >= vmin), grey (saturation <= smax)
    pixels connected to the border (a soft grey cast shadow included) + enclosed near-white gaps (>= 245) larger
    than 0.05 % of the image (between legs and belly)."""
    import numpy as np
    from scipy import ndimage
    mx, mn = a.max(2), a.min(2)
    sat = (mx - mn) / np.maximum(mx, 1)
    cand = (mx >= vmin) & (sat <= smax)
    lab, _ = ndimage.label(cand)
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    bg = np.isin(lab, list(border))
    gap = (mn >= 245) & ~bg
    glab, gn = ndimage.label(gap)
    if gn:
        gs = ndimage.sum(gap, glab, range(1, gn + 1))
        bg |= np.isin(glab, 1 + np.nonzero(gs >= 0.0005 * gap.size)[0])
    return _keep_big(~bg)


def mask_bright(a, thr=228, shadow=0.0, shmin=135):
    """Subject of an RGB float array on a white sheet by brightness only (a grey clay subject has no colour to tell it
    from a grey shadow): background = min channel >= thr connected to the border + enclosed gaps that bright (>= 0.05 %
    of the image). shadow > 0 also removes a soft cast shadow: smooth regions (local std of the grey < shadow, 7 px
    window) that are not dark (min >= shmin) and touch the background, then light rims (min >= 190) touching it and
    enclosed light strips (min >= 215, >= 30 px)."""
    import numpy as np
    from scipy import ndimage
    mn = a.min(2)
    cand = mn >= thr
    lab, _ = ndimage.label(cand)
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    bg = np.isin(lab, list(border))
    gap = cand & ~bg
    glab, gn = ndimage.label(gap)
    if gn:
        gs = ndimage.sum(gap, glab, range(1, gn + 1))
        bg |= np.isin(glab, 1 + np.nonzero(gs >= 0.0005 * gap.size)[0])
    if shadow:
        g = a.mean(2)
        sd = np.sqrt(np.maximum(ndimage.uniform_filter(g * g, 7) - ndimage.uniform_filter(g, 7) ** 2, 0))
        smooth = (sd < shadow) & (mn >= shmin)
        for _ in range(3):
            lab3, _n = ndimage.label(smooth & ~bg)
            touch = set(np.unique(lab3[ndimage.binary_dilation(bg) & (lab3 > 0)])) - {0}
            if not touch:
                break
            bg |= np.isin(lab3, list(touch))
        lab4, _n = ndimage.label((mn >= 190) & ~bg)
        touch = set(np.unique(lab4[ndimage.binary_dilation(bg) & (lab4 > 0)])) - {0}
        bg |= np.isin(lab4, list(touch))
        lab5, n5 = ndimage.label((mn >= 215) & ~bg)
        if n5:
            s5 = ndimage.sum(np.ones_like(lab5), lab5, range(1, n5 + 1))
            bg |= np.isin(lab5, 1 + np.nonzero(s5 >= 30)[0])
    return _keep_big(ndimage.binary_opening(~bg, iterations=1))


def grey_subject(a):
    """True when the non-white pixels of a white sheet have almost no colour (a clay render): the colour mask cannot
    tell such a subject from the grey background."""
    import numpy as np
    mx, mn = a.max(2), a.min(2)
    fg = mn < WHITE
    if not fg.any():
        return False
    return float(np.median(((mx - mn) / np.maximum(mx, 1))[fg])) < 0.08


def mask_dark(a, vmax=80, redmin=8, minblob=30):
    """Subject of an RGB float array on a dark neutral studio panel: background = dark (max < vmax) and not reddish
    (R - max(G, B) < redmin), or almost black; every such region >= minblob px (border-connected or not: the gaps
    inside coils). One pixel is eroded from the cut-out (its dark fringe)."""
    import numpy as np
    from scipy import ndimage
    mx = a.max(2)
    red = a[..., 0] - np.maximum(a[..., 1], a[..., 2])
    cand = ((mx < vmax) & (red < redmin)) | (mx < 28)
    lab, n = ndimage.label(cand)
    sizes = ndimage.sum(cand, lab, range(1, n + 1)) if n else []
    bg = np.isin(lab, 1 + np.nonzero(np.asarray(sizes) >= minblob)[0])
    fg = _keep_big(ndimage.binary_opening(~bg, iterations=1))
    return ndimage.binary_erosion(fg, iterations=1)


def guess_bg(a):
    """'white' or 'dark' from the median of a 2 % border."""
    import numpy as np
    h, w = a.shape[:2]
    b = max(1, int(round(0.02 * min(h, w))))
    brd = np.concatenate([a[:b].reshape(-1, 3), a[-b:].reshape(-1, 3), a[:, :b].reshape(-1, 3), a[:, -b:].reshape(-1, 3)])
    return "white" if float(np.median(brd)) >= 128 else "dark"


def bbox(m):
    import numpy as np
    ys, xs = np.nonzero(m)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def iou(p, q):
    return float((p & q).sum() / max(1, (p | q).sum()))


def centred(m):
    """The mask shifted so that its bounding box is horizontally centred (for the mirror tests)."""
    import numpy as np
    x0, _, x1, _ = bbox(m)
    return np.roll(m, (m.shape[1] - (x1 - x0)) // 2 - x0, axis=1)


# --- cells ------------------------------------------------------------------------------------------------------------
def _runs(empty):
    out, s = [], None
    for i, e in enumerate(list(empty) + [False]):
        if e and s is None:
            s = i
        if not e and s is not None:
            out.append((s, i))
            s = None
    return out


def cuts(profile, n, tol=2):
    """The n-1 cut positions of a foreground profile (pixels per column or row): the middles of its n-1 widest empty
    runs that do not touch either end. -> (positions, runs); ValueError when there are not enough gutters."""
    if n <= 1:
        return [], []
    size = len(profile)
    inner = [(a, b) for a, b in _runs(profile <= tol) if a > 0 and b < size]
    if len(inner) < n - 1:
        raise ValueError(f"{len(inner)} empty gutter(s) found, {n - 1} needed")
    best = sorted(sorted(inner, key=lambda r: r[0] - r[1])[:n - 1])
    return [(a + b) // 2 for a, b in best], [[int(a), int(b)] for a, b in best]


def find_cells(a, rows, cols):
    """Cells (x0, y0, x1, y1) of a white sheet in reading order, from its gutters."""
    from scipy import ndimage
    fg = ndimage.binary_opening(a.min(2) < WHITE, iterations=1)
    h, w = fg.shape
    try:
        xc, gx = cuts(fg.sum(0), cols)
    except ValueError as e:
        raise Refused(f"columns: {e} (is --layout {rows}x{cols} right? a framed or dark sheet needs --panels)") from None
    xs = [0] + xc + [w]
    ys, gy = [], []
    for c in range(cols):
        try:
            yc, g = cuts(fg[:, xs[c]:xs[c + 1]].sum(1), rows)
        except ValueError as e:
            raise Refused(f"rows of column {c + 1}: {e} (is --layout {rows}x{cols} right?)") from None
        ys.append([0] + yc + [h])
        gy.append(g)
    cells = [(xs[c], ys[c][r], xs[c + 1], ys[c][r + 1]) for r in range(rows) for c in range(cols)]
    return cells, {"columns": gx, "rows": gy}


def parse_panels(text, w, h):
    cells = []
    for part in str(text).split(";"):
        try:
            x0, y0, x1, y1 = (int(v) for v in part.split(","))
        except ValueError:
            raise Refused(f"--panels {part!r}: use X0,Y0,X1,Y1;X0,Y0,X1,Y1;... (pixels, reading order)") from None
        if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
            raise Refused(f"--panels {part}: outside the {w}x{h} sheet or empty")
        cells.append((x0, y0, x1, y1))
    return cells


def parse_layout(text):
    m = re.fullmatch(r"\s*(\d)\s*[xX]\s*(\d)\s*", str(text))
    if not m or not int(m.group(1)) or not int(m.group(2)):
        raise Refused(f"--layout {text!r}: use ROWSxCOLS, e.g. 2x2, 1x3, 1x4")
    return int(m.group(1)), int(m.group(2))


def parse_part(text):
    m = re.fullmatch(r"([a-z][a-z0-9_-]*)=#([0-9a-fA-F]{6})(?::(\d{1,3}))?", str(text).strip())
    if not m:
        raise Refused(f"--part {text!r}: use NAME=#RRGGBB[:TOL], e.g. pearl=#F5B041:40")
    rgb = tuple(int(m.group(2)[i:i + 2], 16) for i in (0, 2, 4))
    return m.group(1), rgb, int(m.group(3) or 40)


# --- split ------------------------------------------------------------------------------------------------------------
def _resize(arr, size, mode=None):
    import numpy as np
    from PIL import Image
    return np.asarray(Image.fromarray(arr, mode).resize(size, Image.LANCZOS)).astype(np.float32)


def view_stats(out, fm, size, rgba):
    """Measurements of one finished view (out: uint8 RGB(A), fm: its subject mask)."""
    import numpy as np
    from scipy import ndimage
    x0, y0, x1, y1 = bbox(fm)
    white = out[..., :3].min(2) >= WHITE
    k = max(1, int(round(0.02 * size)))
    if rgba:
        edge = np.concatenate([out[:k, :, 3].ravel(), out[-k:, :, 3].ravel(), out[:, :k, 3].ravel(), out[:, -k:, 3].ravel()])
        border = float((edge == 0).mean())
    else:
        edge = np.concatenate([out[:k].reshape(-1, 3), out[-k:].reshape(-1, 3), out[:, :k].reshape(-1, 3),
                               out[:, -k:].reshape(-1, 3)])
        border = float((edge.min(1) >= 245).mean())
    return {"bbox": [x0, y0, x1, y1], "height_px": y1 - y0, "width_px": x1 - x0, "feet_y": y1,
            "margins": [round(x0 / size, 4), round(y0 / size, 4), round(1 - x1 / size, 4), round(1 - y1 / size, 4)],
            "border2_clear": round(border, 4), "white_on_subject_px": int((white & fm).sum()),
            "enclosed_px": int((ndimage.binary_fill_holes(fm) & ~fm).sum()), "subject_px": int(fm.sum())}


def top_third_x(m):
    """Where the top third of the silhouette sits across its width (0 = left edge, 1 = right edge): the head side
    of a standing creature."""
    import numpy as np
    x0, y0, x1, y1 = bbox(m)
    xs = np.nonzero(m[y0:y0 + max(1, (y1 - y0) // 3), x0:x1])[1]
    return round(float(xs.mean() / max(1, x1 - x0)), 3) if len(xs) else None


def pair_measures(masks):
    """Mirror IoUs of the views there are (masks: {view: bool array}, all the same square size)."""
    n = {v: centred(m) for v, m in masks.items()}
    out = {}
    for v in ("front", "back"):
        if v in n:
            out[f"{v}_self"] = round(iou(n[v], n[v][:, ::-1]), 4)
    if "front" in n and "back" in n:
        out["front_vs_flip_back"] = round(iou(n["front"], n["back"][:, ::-1]), 4)
    if "left" in n and "right" in n:
        out["left_vs_flip_right"] = round(iou(n["left"], n["right"][:, ::-1]), 4)
        out["left_vs_right_noflip"] = round(iou(n["left"], n["right"]), 4)
    return out


def seed_flags(rep, mirrored=()):
    """What is off in a split (advice for choosing a seed; SEED_LIMITS)."""
    lim, flags, f, t = SEED_LIMITS, [], rep["flip_iou"], rep["top_third_x"]
    if rep["raw_height_spread"] > lim["raw_height_spread"]:
        flags.append(f"cells drawn at different scales: raw height spread {rep['raw_height_spread']:.1%} "
                     f"(> {lim['raw_height_spread']:.0%})")
    for v in ("front", "back"):
        s = f.get(f"{v}_self")
        if s is not None and s < lim["self_mirror_iou"]:
            flags.append(f"{v} is not symmetric (mirror IoU {s:.2f} < {lim['self_mirror_iou']:.2f}): a swept tail or "
                         "a three-quarter view")
    if "right" not in mirrored and "left" not in mirrored and "left_vs_flip_right" in f:
        if f["left_vs_right_noflip"] > f["left_vs_flip_right"]:
            flags.append(f"right looks like a copy of left, not its mirror (IoU unmirrored "
                         f"{f['left_vs_right_noflip']:.2f} > mirrored {f['left_vs_flip_right']:.2f}): wrong view")
        a, b = t.get("left"), t.get("right")
        if a is not None and b is not None and (a - 0.5) * (b - 0.5) > lim["head_side"] ** 2:
            flags.append(f"left and right have the head on the same side (top third at {a:.2f} and {b:.2f} of the "
                         "width): one of them is the wrong view")
    for name, p in (rep.get("parts") or {}).items():
        for v in p.get("missing") or []:
            flags.append(f"part {name} not found in {v}")
    return flags


def split(sheet, out_dir, slug, *, layout="2x2", order=None, bg="auto", panels=None, scale="height", mirror=None,
          size=1536, margin=0.06, cap=225, rgba=False, version=1, parts=(), part_views=None, vmin=90, smax=0.06,
          bg_thr=None, shadow=0.0):
    """Cut `sheet` into views and write them; -> the report dict (also written as <slug>_split_v<NN>.json)."""
    import numpy as np
    from PIL import Image, ImageOps
    from scipy import ndimage
    rows, cols = parse_layout(layout)
    order = list(order or VIEWS[:rows * cols])
    if len(order) != rows * cols and not panels:
        raise Refused(f"--order has {len(order)} views, --layout {rows}x{cols} has {rows * cols} cells ('_' skips one)")
    named = [v for v in order if v not in SKIP]
    if not named or len(set(named)) != len(named) or any(v not in VIEWS for v in named):
        raise Refused(f"--order {','.join(order)}: each of {', '.join(VIEWS)} at most once ('_' skips a cell)")
    mirror = dict(mirror or {})
    for dst, src in mirror.items():
        if dst not in VIEWS or src not in named or dst in named:
            raise Refused(f"--mirror {dst}={src}: {src} must be a view of --order and {dst} a view that is not")
    if not 256 <= size <= 4096:
        raise Refused("--size must be 256..4096")
    if not 0 <= margin < 0.4:
        raise Refused("--margin must be 0..0.4 (share of the side)")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug or ""):
        raise Refused(f"--slug {slug!r}: lower-case letters, digits and '-' (docs/CONVENTIONS.md)")
    try:
        with Image.open(sheet) as im0:
            a = np.asarray(ImageOps.exif_transpose(im0).convert("RGB")).astype(np.float32)
    except Exception as e:                  # noqa: BLE001  (any image Pillow cannot read)
        raise Refused(f"cannot read {sheet} ({type(e).__name__}: {e})") from None
    h, w = a.shape[:2]
    bgm = guess_bg(a) if bg == "auto" else bg
    if panels:
        cells, gaps = parse_panels(panels, w, h), "given"
        if len(cells) != len(order):
            raise Refused(f"--panels has {len(cells)} boxes, --order {len(order)} views")
    elif bgm == "dark":
        raise Refused("a dark sheet needs --panels X0,Y0,X1,Y1;... (the inner box of every panel, reading order): "
                      "its cells cannot be found from white gutters")
    else:
        cells, gaps = find_cells(a, rows, cols)
    mask_mode = "dark" if bgm == "dark" else "bright" if (bg_thr is not None or shadow or grey_subject(a)) else "colour"
    thr = 228 if bg_thr is None else bg_thr
    tag = f"_v{int(version):02d}"
    paths = {v: os.path.join(out_dir, f"{slug}_{v}{tag}.png") for v in named + list(mirror)}
    report_path = os.path.join(out_dir, f"{slug}_split{tag}.json")
    taken = [p for p in list(paths.values()) + [report_path] if os.path.exists(p)]
    if taken:
        raise Refused(f"{', '.join(taken)} exist(s) (versions only go up: --version {int(version) + 1})")
    crops = {}
    for v, cell in zip(order, cells):
        if v in SKIP:
            continue
        x0, y0, x1, y1 = cell
        c = a[y0:y1, x0:x1]
        m = (mask_dark(c) if mask_mode == "dark" else mask_bright(c, thr, shadow) if mask_mode == "bright"
             else mask_white(c, vmin, smax))
        if not m.any():
            raise Refused(f"cell {v} {list(cell)}: no subject found")
        crops[v] = (c, m, bbox(m), cell)
    hts = {v: b[3] - b[1] for v, (_, _, b, _) in crops.items()}
    wds = {v: b[2] - b[0] for v, (_, _, b, _) in crops.items()}
    room = (1 - 2 * margin) * size
    if scale == "height":                    # every view to one subject height
        med = float(np.median(list(hts.values())))
        ht = med * min(room / max(wds[v] * med / hts[v] for v in crops), room / med)
        scales = {v: ht / hts[v] for v in crops}
        base = size - int(round((size - ht) / 2))
    elif scale == "common":                  # one scale: the largest extent of any view fits
        s = room / max(max(wds[v], hts[v]) for v in crops)
        scales = {v: s for v in crops}
        base = int(round((size + max(hts.values()) * s) / 2))
    else:
        raise Refused(f"--scale {scale!r}: height | common")
    rep = {"tool": "tools/comfy/sheet_split.py", "sheet": sheet, "sheet_size": [w, h], "layout": f"{rows}x{cols}",
           "order": order, "bg": bgm, "mask": mask_mode,
           "bg_thr": thr if mask_mode == "bright" else None, "shadow": shadow if mask_mode == "bright" else None, "cells": [list(c) for c in cells], "gutters": gaps, "scale_mode": scale,
           "size": size, "margin": margin, "cap": None if rgba else cap, "rgba": bool(rgba), "mirror": mirror,
           "views": {}}
    outs, masks = {}, {}
    for v, (c, m, b, cell) in crops.items():
        s = scales[v]
        x0, y0, x1, y1 = b
        w2, h2 = max(1, round((x1 - x0) * s)), max(1, round((y1 - y0) * s))
        rgb = _resize(c[y0:y1, x0:x1].clip(0, 255).astype(np.uint8), (w2, h2))
        al = _resize((m[y0:y1, x0:x1] * 255).astype(np.uint8), (w2, h2)) / 255
        al = np.where(al > 0.5, 1.0, np.clip(al, 0, 1))       # solid inside, a soft 1-2 px edge only
        capped = 0
        if not rgba:
            mn = rgb.min(2)
            hot = (al > 0.5) & (mn > cap)
            rgb = rgb * np.where(hot, cap / np.maximum(mn, 1), 1.0)[..., None]
            capped = int(hot.sum())
        ox, oy = (size - w2) // 2, base - h2
        fm = np.zeros((size, size), bool)
        fm[oy:oy + h2, ox:ox + w2] = al > 0.5
        if rgba:
            out = np.zeros((size, size, 4), np.float32)
            out[..., :3] = 255
            out[oy:oy + h2, ox:ox + w2, :3] = rgb
            out[oy:oy + h2, ox:ox + w2, 3] = al * 255
        else:
            out = np.full((size, size, 3), 255, np.float32)
            out[oy:oy + h2, ox:ox + w2] = rgb * al[..., None] + 255.0 * (1 - al[..., None])
        outs[v], masks[v] = out.round().clip(0, 255).astype(np.uint8), fm
        rep["views"][v] = {"cell": list(cell), "cell_bbox": list(b), "cell_height_px": hts[v],
                           "scale": round(float(s), 4), "capped_px": capped}
    for dst, src in mirror.items():
        outs[dst], masks[dst] = outs[src][:, ::-1].copy(), masks[src][:, ::-1].copy()
        rep["views"][dst] = dict(rep["views"][src], mirrored_from=src)
    for v in outs:
        rep["views"][v].update(view_stats(outs[v], masks[v], size, rgba), path=paths[v])
    oh = [rep["views"][v]["height_px"] for v in outs]
    rep["height_spread"] = round((max(oh) - min(oh)) / max(oh), 4)
    rep["raw_height_spread"] = round((max(hts.values()) - min(hts.values())) / max(hts.values()), 4)
    rep["feet_spread_px"] = max(rep["views"][v]["feet_y"] for v in outs) - min(rep["views"][v]["feet_y"] for v in outs)
    rep["flip_iou"] = pair_measures(masks)
    rep["top_third_x"] = {v: top_third_x(masks[v]) for v in outs}
    if parts:
        want = [v for v in (part_views or list(outs)) if v in outs]
        rep["parts"] = {}
        for name, rgbv, tol in parts:
            per = {}
            for v in outs:
                near = (np.abs(outs[v][..., :3].astype(np.int16) - np.array(rgbv, np.int16)).max(2) <= tol) & masks[v]
                lab, n = ndimage.label(near)
                big = int(ndimage.sum(near, lab, range(1, n + 1)).max()) if n else 0
                per[v] = {"px": int(near.sum()), "largest_blob_px": big,
                          "share": round(float(near.sum() / max(1, masks[v].sum())), 5)}
            rep["parts"][name] = {"rgb": list(rgbv), "tol": tol, "views": per,
                                  "missing": [v for v in want if per[v]["largest_blob_px"] < 16]}
    rep["limits"] = dict(SEED_LIMITS)
    rep["flags"] = seed_flags(rep, mirror)
    rep["seed_ok"] = not rep["flags"]
    os.makedirs(out_dir, exist_ok=True)
    for v, out in outs.items():
        Image.fromarray(out, "RGBA" if rgba else "RGB").save(paths[v], "PNG")
    _write_json(report_path, rep)
    rep["report"] = report_path
    return rep


def _write_json(path, obj):
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


# --- check (#191) -----------------------------------------------------------------------------------------------------
def load_view(path):
    """(silhouette, rgb float array, has_alpha) of one view: its alpha when it has a used one, else the white-sheet
    mask (light grey connected to the border = background, as the proxy path's check)."""
    import numpy as np
    from PIL import Image
    with Image.open(path) as im:
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            arr = np.asarray(im.convert("RGBA"))
            if (arr[..., 3] < 255).any():
                return arr[..., 3] > 127, arr[..., :3].astype(np.float32), True
        a = np.asarray(im.convert("RGB")).astype(np.float32)
    return mask_white(a, 200, 0.12), a, False


def load_clay(path, shape):
    """The silhouette of a clay reference at `shape`: a black/white mask (white = subject), or a clay render on white."""
    import numpy as np
    from PIL import Image
    with Image.open(path) as im:
        if im.size != (shape[1], shape[0]):
            im = im.convert("RGB").resize((shape[1], shape[0]), Image.NEAREST)
        a = np.asarray(im.convert("RGB")).astype(np.float32)
    g = a.mean(2)
    if float(((g < 16) | (g > 239)).mean()) >= 0.98 and float((g < 16).mean()) > 0.2:
        return g > 127                      # a mask: mostly black, the subject white
    return mask_white(a, 200, 0.12)


def check_views(paths, clay=None):
    """paths: {view: png}, clay: {view: mask or clay render} (optional). -> report dict with `pass` and `ok`."""
    import numpy as np
    from scipy import ndimage
    lim, clay = CHECK_LIMITS, dict(clay or {})
    rep, sil, csil, fails = {"tool": "tools/comfy/sheet_split.py", "views": {}, "limits": dict(lim)}, {}, {}, []
    for v, p in paths.items():
        m, a, has_alpha = load_view(p)
        if not m.any():
            raise Refused(f"{p}: no subject found")
        hh, ww = m.shape
        x0, y0, x1, y1 = bbox(m)
        k = max(1, int(round(0.02 * min(hh, ww))))
        if has_alpha:
            edge = np.concatenate([m[:k].ravel(), m[-k:].ravel(), m[:, :k].ravel(), m[:, -k:].ravel()])
            border = float((~edge).mean())
            holes = white_on = None
        else:
            edge = np.concatenate([a[:k].reshape(-1, 3), a[-k:].reshape(-1, 3), a[:, :k].reshape(-1, 3),
                                   a[:, -k:].reshape(-1, 3)])
            border = float((edge.min(1) >= 245).mean())
            white = a.min(2) >= WHITE
            holes = int((ndimage.binary_fill_holes(m) & ~m & white).sum())
            white_on = int((white & m).sum())
        r = {"file": p, "alpha": has_alpha, "size": [ww, hh], "height_px": y1 - y0, "feet_y": y1,
             "margins": [round(x0 / ww, 4), round(y0 / hh, 4), round(1 - x1 / ww, 4), round(1 - y1 / hh, 4)],
             "border2_clear": round(border, 4), "white_holes_px": holes, "white_on_subject_px": white_on}
        checks = {"margins": min(r["margins"]) >= lim["margin"], "border": border >= lim["border_white"]}
        if not has_alpha:
            checks["no_white_holes"] = holes == 0
            checks["no_white_on_subject"] = white_on == 0
        if v in clay:
            cm = load_clay(clay[v], m.shape)
            if not cm.any():
                raise Refused(f"{clay[v]}: no subject found in the clay reference")
            cx0, cy0, cx1, cy1 = bbox(cm)
            r.update(clay=clay[v], iou_clay=round(iou(m, cm), 4), clay_height_px=cy1 - cy0, clay_feet_y=cy1,
                     height_vs_clay=round(abs((y1 - y0) - (cy1 - cy0)) / (cy1 - cy0), 4),
                     feet_vs_clay=round(abs(y1 - cy1) / hh, 4))
            checks.update(iou_clay=r["iou_clay"] >= lim["iou_clay"],
                          height_vs_clay=r["height_vs_clay"] <= lim["height_vs_clay"],
                          feet_vs_clay=r["feet_vs_clay"] <= lim["feet_vs_clay"])
            csil[v] = cm
        r["pass"] = checks
        fails += [f"{v}: {k_}" for k_, ok in checks.items() if not ok]
        rep["views"][v], sil[v] = r, m
    hs = [rep["views"][v]["height_px"] for v in sil]
    rep["across_views"] = {"note": "reported, not failed on their own (#191: a perspective rig and an asymmetric pose "
                                   "differ between views by design)",
                           "height_spread": round((max(hs) - min(hs)) / (sum(hs) / len(hs)), 4),
                           "feet_spread_px": max(rep["views"][v]["feet_y"] for v in sil)
                           - min(rep["views"][v]["feet_y"] for v in sil)}
    same = len({m.shape for m in sil.values()}) == 1
    if same:
        for a_, b_, key in (("front", "back", "iou_front_backmirror"), ("left", "right", "iou_left_rightmirror")):
            if a_ in sil and b_ in sil:
                got = round(iou(sil[a_], sil[b_][:, ::-1]), 4)
                rep["across_views"][key] = got
                if a_ in csil and b_ in csil:
                    ref = round(iou(csil[a_], csil[b_][:, ::-1]), 4)
                    rep["across_views"]["clay_" + key] = ref
                    ok = got >= ref - lim["mirror_vs_clay"]
                    rep["across_views"][key + "_vs_clay_ok"] = ok
                    if not ok:
                        fails.append(f"{a_}/{b_}: mirrors worse than its clay pair ({got:.3f} < {ref:.3f} - "
                                     f"{lim['mirror_vs_clay']})")
    if csil and len(csil) == len(sil):
        ch = [rep["views"][v]["clay_height_px"] for v in sil]
        rep["across_views"]["clay_height_spread"] = round((max(ch) - min(ch)) / (sum(ch) / len(ch)), 4)
    rep["clay"] = sorted(csil)
    if not csil:
        rep["note"] = ("no clay reference: only the per-view image checks ran; give --clay-dir/--clay for the "
                       "silhouette, height and feet checks against each view's own clay render")
    rep["failed"] = fails
    rep["ok"] = not fails
    return rep


def find_views(d, slug, version, views):
    tag = f"_v{int(version):02d}.png"
    out = {v: os.path.join(d, f"{slug}_{v}{tag}") for v in views}
    return {v: p for v, p in out.items() if os.path.isfile(p)}


def find_clay(d, slug, version, views):
    tag, out = f"_v{int(version):02d}.png", {}
    for v in views:
        for kind in ("mask", "clay"):
            p = os.path.join(d, f"{slug}_{kind}_{v}{tag}")
            if os.path.isfile(p):
                out[v] = p
                break
    return out


# --- CLI --------------------------------------------------------------------------------------------------------------
def _pathsafe(out):
    """tools/pathsafe.py's verdict on an output path (None = fine, or this checkout has no pathsafe)."""
    path = os.path.join(os.path.dirname(HERE), "pathsafe.py")
    if not os.path.isfile(path):
        return None
    import importlib.util
    sp = importlib.util.spec_from_file_location("film_sheet_pathsafe", path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod.check_output(out, what="--out")


def cmd_split(a):
    why = _pathsafe(a.out)
    if why:
        raise Refused(why)
    mirror = {}
    for text in a.mirror or []:
        dst, sep, src = text.partition("=")
        if not sep:
            raise Refused(f"--mirror {text!r}: use DST=SRC, e.g. right=left")
        mirror[dst.strip()] = src.strip()
    rep = split(a.sheet, a.out, a.slug, layout=a.layout, order=a.order.split(",") if a.order else None, bg=a.bg,
                panels=a.panels, scale=a.scale, mirror=mirror, size=a.size, margin=a.margin, cap=a.cap, rgba=a.rgba,
                version=a.version, parts=[parse_part(p) for p in a.part or []],
                part_views=a.part_views.split(",") if a.part_views else None, bg_thr=a.bg_thr, shadow=a.shadow)
    print(f"sheet {a.sheet}: {rep['sheet_size'][0]}x{rep['sheet_size'][1]}, {rep['bg']} background (mask: "
          f"{rep['mask']}" + (f", --bg-thr {rep['bg_thr']:g} --shadow {rep['shadow']:g}" if rep["mask"] == "bright"
                              else "") + "), layout "
          f"{rep['layout']}, cells {rep['cells']}")
    for v, r in rep["views"].items():
        print(f"  {v:5} x{r['scale']:<6g} height {r['height_px']} px, feet y {r['feet_y']}, margins "
              f"{min(r['margins']):.1%}+, capped {r['capped_px']} px, white on subject {r['white_on_subject_px']} px"
              + (f" (mirror of {r['mirrored_from']})" if r.get("mirrored_from") else "") + f" -> {r['path']}")
    print(f"raw height spread {rep['raw_height_spread']:.1%} · after {rep['height_spread']:.1%} · mirror IoU "
          + ", ".join(f"{k} {v:.2f}" for k, v in rep["flip_iou"].items()))
    for f in rep["flags"]:
        print(f"FLAG: {f}")
    print(f"{'seed ok' if rep['seed_ok'] else str(len(rep['flags'])) + ' flag(s)'} · report {rep['report']}")
    print(f"next: python tools/comfy/sheet_split.py check --dir {a.out} --slug {a.slug} --version {a.version}")
    return 1 if a.strict and rep["flags"] else 0


def cmd_check(a):
    views = [v for v in a.views.split(",") if v]
    if any(v not in VIEWS for v in views):
        raise Refused(f"--views {a.views}: of {', '.join(VIEWS)}")
    paths = find_views(a.dir, a.slug, a.version, views)
    if not paths:
        raise Refused(f"no {a.slug}_<view>_v{int(a.version):02d}.png in {a.dir}")
    clay = find_clay(a.clay_dir, a.slug, a.clay_version or a.version, list(paths)) if a.clay_dir else {}
    for text in a.clay or []:
        v, sep, p = text.partition("=")
        if not sep or v not in VIEWS or not os.path.isfile(p):
            raise Refused(f"--clay {text!r}: use VIEW=FILE (an existing mask or clay render)")
        clay[v] = p
    if (a.clay_dir or a.clay) and not clay:
        raise Refused(f"no clay reference found ({a.slug}_mask_<view>_v<NN>.png or {a.slug}_clay_<view>_v<NN>.png "
                      f"in {a.clay_dir})")
    if a.out:
        why = _pathsafe(a.out)
        if why:
            raise Refused(why)
        if os.path.exists(a.out):
            raise Refused(f"{a.out} exists (versions only go up)")
    rep = check_views(paths, clay)
    rep["missing_views"] = [v for v in views if v not in paths]
    for v, r in rep["views"].items():
        bad = [k for k, ok in r["pass"].items() if not ok]
        extra = (f" · clay IoU {r['iou_clay']:.3f}, height {r['height_vs_clay']:.1%} off, feet "
                 f"{r['feet_vs_clay']:.1%} off") if "iou_clay" in r else ""
        print(f"  {'ok ' if not bad else 'BAD'} {v:5} height {r['height_px']} px, margins {min(r['margins']):.1%}+, "
              f"border {r['border2_clear']:.1%}{extra}" + (f" · failed: {', '.join(bad)}" if bad else ""))
    ac = rep["across_views"]
    print("across views (reported only): " + ", ".join(f"{k} {v}" for k, v in ac.items() if k != "note"))
    if rep.get("note"):
        print(f"note: {rep['note']}")
    if rep["missing_views"]:
        print(f"note: no file for {', '.join(rep['missing_views'])}")
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        _write_json(a.out, rep)
        print(f"report {a.out}")
    print("check passed" if rep["ok"] else "check FAILED: " + "; ".join(rep["failed"]))
    return 0 if rep["ok"] else 1


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("split", help="cut a multi-view sheet into per-view images + measurements")
    s.add_argument("sheet")
    s.add_argument("--out", required=True, metavar="DIR")
    s.add_argument("--slug", required=True)
    s.add_argument("--layout", default="2x2", metavar="ROWSxCOLS")
    s.add_argument("--order", default=None, metavar="V,V,...", help="view of each cell in reading order ('_' skips)")
    s.add_argument("--bg", choices=("auto", "white", "dark"), default="auto")
    s.add_argument("--panels", default=None, metavar="X0,Y0,X1,Y1;...")
    s.add_argument("--bg-thr", type=float, default=None, metavar="N",
                   help="white sheet, brightness mask: min channel >= N is background (default for a grey subject: 228)")
    s.add_argument("--shadow", type=float, default=0.0, metavar="SD",
                   help="brightness mask: also remove a soft cast shadow (local std below SD, e.g. 9)")
    s.add_argument("--scale", choices=("height", "common"), default="height")
    s.add_argument("--mirror", action="append", metavar="DST=SRC")
    s.add_argument("--size", type=int, default=1536)
    s.add_argument("--margin", type=float, default=0.06)
    s.add_argument("--cap", type=int, default=225)
    s.add_argument("--rgba", action="store_true", help="RGBA cut-outs instead of a white background")
    s.add_argument("--version", type=int, default=1)
    s.add_argument("--part", action="append", metavar="NAME=#RRGGBB[:TOL]")
    s.add_argument("--part-views", default=None, metavar="V,V")
    s.add_argument("--strict", action="store_true", help="exit 1 when a flag is raised")
    s.set_defaults(fn=cmd_split)
    c = sub.add_parser("check", help="consistency check of a set of views (per view, against its own clay)")
    c.add_argument("--dir", required=True)
    c.add_argument("--slug", required=True)
    c.add_argument("--version", type=int, default=1)
    c.add_argument("--views", default=",".join(VIEWS))
    c.add_argument("--clay-dir", default=None)
    c.add_argument("--clay-version", type=int, default=None)
    c.add_argument("--clay", action="append", metavar="VIEW=FILE")
    c.add_argument("--out", default=None, metavar="REPORT.json")
    c.set_defaults(fn=cmd_check)
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except Refused as e:
        print(f"refusing: {e}", file=sys.stderr)
        return 2
    except ImportError as e:
        print(f"refusing: numpy, Pillow and scipy are needed ({e})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
