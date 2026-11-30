"""Heightfield of a sa bàn from a real DEM (georef build), ported from the lab's terrain test
(film3d-blender/terrain-test/dem_make_terrain.py, same author; no third-party code).

The 30 m DEM decides the LAYOUT (ranges, valleys, river bed); it is too soft for cliffs (11-18 % of the area steeper
than 45° against 31 % in the hand-made sa bàn), so the lab shapes the cliffs: steep transfer t^(1/steep), optional cliff
step (--cliff), ridged detail, then (georef.py) the erosion filter.

Steps: (1) wide ring window (--ring-km, ~12.5 m/px) relative to the floor (WorldCover water median, else p3);
(2) cliff shaping on the ring window: h' = floor + Hloc f(t), t = (h - floor) / Hloc; (3) the shaping delta resampled
onto the N x N grid + ridged detail on steep relief, fading to the edges; (4) river (WorldCover 80 ∪ buffered OSM
rivers) carved river_depth below water_level. Output keys are those of terrain.npz v1 (docs: tools/geo/README.md).
"""
import math

import numpy as np
from scipy import ndimage as ndi


def sstep(lo, hi, x):
    t = np.clip((x - lo) / (hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


def px(metres, cell, lo=1):
    return max(lo, int(round(metres / cell)))


def grid_xy(n, size_m, rot_deg=0.0):
    """(X, Y) local metres of an n x n grid (row 0 = north) and the same rotated CCW by rot_deg (sampling frame)."""
    xs = (np.arange(n) / (n - 1) - 0.5) * size_m
    ys = (0.5 - np.arange(n) / (n - 1)) * size_m
    X, Y = np.meshgrid(xs, ys)
    t = math.radians(rot_deg)
    return X, Y, X * math.cos(t) - Y * math.sin(t), X * math.sin(t) + Y * math.cos(t)


def heightfield(sample, n, size_m, ring_m, rot_deg=0.0, wc=None, river_extra=None, steep=1.6, cliff=0.0,
                detail_amp=7.0, water_level=1.9, river_depth=1.2, vscale=1.0, seed=7, floor_window=False):
    """sample(x, y) -> metres above sea at local metres (arrays). wc: WorldCover classes on the n x n grid (or None);
    river_extra: bool mask (OSM rivers). -> (dict of terrain.npz arrays, stats dict)."""
    rng = np.random.default_rng(seed)
    cell = size_m / (n - 1)
    nb = int(min(1024, max(64, ring_m / 12.5)))
    cb = ring_m / (nb - 1)
    _, _, BXr, BYr = grid_xy(nb, ring_m, rot_deg)
    big = sample(BXr, BYr).astype(np.float32)
    X, Y, Xr, Yr = grid_xy(n, size_m, rot_deg)
    cen = sample(Xr, Yr).astype(np.float32)
    wc = np.zeros((n, n), np.uint8) if wc is None else wc.astype(np.uint8)
    water = ndi.gaussian_filter((wc == 80).astype(np.float32), max(3.0 * 2.34 / cell, 0.7)) > 0.45
    if water.sum() > 500:
        water = ndi.binary_opening(water, np.ones((3, 3)))
    if river_extra is not None:
        water |= river_extra
    if water.sum() > 0.004 * n * n:
        floor = float(np.median(cen[water]))
        wsrc = "worldcover-water" if (wc == 80).any() else "osm-river"
    else:
        floor = float(np.percentile(big if floor_window else cen, 3))
        wsrc = "p3-window" if floor_window else "p3"
        water[:] = False
    big = np.maximum(big - floor, -6.0) * vscale
    cen = np.maximum(cen - floor, -6.0) * vscale
    # 2. cliff shaping on the ring window
    hs = ndi.gaussian_filter(big, 1.0)
    base = ndi.gaussian_filter(ndi.minimum_filter(hs, size=px(500, cb, 3)), 100.0 / cb)
    rel = np.clip(hs - base, 0, None)
    hloc = ndi.gaussian_filter(ndi.maximum_filter(rel, size=px(400, cb, 3)), 60.0 / cb) + 20.0
    t = np.clip(rel / hloc, 0, 1)
    eps, g = 0.04, 1.0 / steep
    f = ((t + eps) ** g - eps ** g) / ((1 + eps) ** g - eps ** g)
    if cliff > 0:
        u = np.clip((t - 0.10) / 0.28, 0, 1)
        f = (1 - cliff) * f + cliff * (0.82 * u * u * (3 - 2 * u) + 0.18 * t)
    big_s = (big + (hloc * f - rel) * (rel > 0)).astype(np.float32)
    dlt = (big_s - big).astype(np.float32)
    pr = (0.5 - Y / ring_m) * (nb - 1)
    pc = (X / ring_m + 0.5) * (nb - 1)
    dl_c = ndi.map_coordinates(dlt, [pr, pc], order=3, mode="nearest")
    h = cen + dl_c
    # 3. ridged detail on steep relief
    hc_s = ndi.gaussian_filter(h, max(4.0 * 2.34 / cell, 0.7))
    gy, gx = np.gradient(hc_s, cell)
    slope = np.hypot(gx, gy)
    base_c = ndi.gaussian_filter(ndi.minimum_filter(hc_s, size=px(500, cell, 3)), 100.0 / cell)
    relc = np.clip(hc_s - base_c, 0, None)
    wgt = np.clip(relc / 50.0, 0, 1) * sstep(0.25, 0.85, slope)
    det = np.zeros_like(h)
    for sig_m, k in ((45.0, 1.0), (20.0, 0.55), (9.0, 0.3), (4.5, 0.17)):
        g_ = ndi.gaussian_filter(rng.standard_normal((n, n)).astype(np.float32), max(sig_m / cell, 0.5))
        g_ /= g_.std() + 1e-6
        det += k * ((1.0 - np.minimum(np.abs(g_) / 2.2, 1.0)) - 0.45)
    half = size_m / 2
    edge = np.minimum(np.minimum(X + half, half - X), np.minimum(Y + half, half - Y))
    h = h + detail_amp * det * wgt * sstep(0, min(200.0, size_m / 6), edge)
    # 4. river and water level
    wl = water_level
    h = h + wl
    if water.any():
        rs = np.clip(ndi.gaussian_filter(water.astype(np.float32), 2.0) * 1.6, 0, 1)
        h = h * (1 - rs) + (wl - river_depth) * rs
        h = np.where(~water & (h < wl + 0.2) & ndi.binary_dilation(water, iterations=6), wl + 0.2, h)
    h = np.maximum(h, wl - river_depth)
    slope_s = np.hypot(*np.gradient(ndi.gaussian_filter(h, 2.0), cell))
    plain = np.clip(1.0 - slope_s / 0.10, 0, 1) * (relc < 14.0)
    plain = ndi.gaussian_filter(plain.astype(np.float32), 2.0)
    if water.any():
        dist_edge = ndi.distance_transform_edt(~water) * cell - ndi.distance_transform_edt(water) * cell
    else:
        dist_edge = np.full((n, n), 999.0, np.float32)
    arrays = {"height": h.astype(np.float32), "size_m": np.float32(size_m),
              "river": (water * 255).astype(np.uint8), "water_level": np.float32(wl),
              "plain_w": plain.astype(np.float32), "dist_edge_river": dist_edge.astype(np.float32),
              "wc": wc.astype(np.uint8), "ring_h": (big_s + wl).astype(np.float32), "ring_size_m": np.float32(ring_m)}
    stats = {"water_src": wsrc, "floor_asl_m": round(floor, 1), "steep_dh_p95_m": round(float(np.percentile(np.abs(dl_c), 95)), 1)}
    stats.update(slope_stats(h, cell, water))
    return arrays, stats


def slope_stats(h, cell, water=None):
    sl = np.degrees(np.arctan(np.hypot(*np.gradient(ndi.gaussian_filter(h, 2.0), cell))))
    out = {"h_min": round(float(h.min()), 1), "h_max": round(float(h.max()), 1), "h_p50": round(float(np.median(h)), 1),
           "slope_gt30_pct": round(float((sl > 30).mean() * 100), 1), "slope_gt45_pct": round(float((sl > 45).mean() * 100), 1),
           "flat_lt5_pct": round(float((sl < 5).mean() * 100), 1)}
    if water is not None:
        out["river_pct"] = round(float(np.asarray(water).mean() * 100), 2)
    return out


def hillshade_preview(h, cell, river=None):
    """uint8 RGB preview: grey by height x hillshade, water blue."""
    gy, gx = np.gradient(ndi.gaussian_filter(h, 0.8), cell)
    sh = np.clip(0.55 + 0.9 * (-gx * 0.5 + gy * 0.7) / np.sqrt(1 + gx ** 2 + gy ** 2), 0.15, 1.2)
    span = max(float(h.max() - h.min()), 1.0)
    img = np.stack([np.clip(0.25 + (h - h.min()) / span * 0.75, 0, 1)] * 3, -1) * 255 * sh[..., None]
    if river is not None:
        img[np.asarray(river) > 127] = (40, 120, 220)
    return np.clip(img, 0, 255).astype(np.uint8)
