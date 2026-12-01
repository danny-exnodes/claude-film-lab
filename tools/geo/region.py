"""Region map of a georef heightfield, ported from the lab's terrain test (film3d-blender/terrain-test/region_dem.py, a
reduced saban-v11 region_map.py; same output format) with OpenStreetMap villages/roads/houses and the quarry filter.

Classes (region.npz v1, `cls` uint8): 0 forest, 1 rice, 2 village, 3 river, 4 sand, 5 rock, 6 grass; `names` holds
those 7 English names in that order. Rules: water = terrain river mask; plain = low slope and < 16 m above the water
level; rice = plain & (WorldCover cropland 40 or 55 % of the parcels); village = plain & (WorldCover built-up 50 or
an OSM place / building nearby); rock = the steepest 14 % (and > 33°); sand = plain within 14 m of the river.
Quarry / industrial filter: WorldCover built-up (50) or bare (60) within quarry_radius of slopes > 35° is a quarry
(a mythic film does not want cement quarries): rock on the steep part, forest elsewhere, never a village, unless
keep_quarries.
"""
import math

import numpy as np
from scipy import ndimage as ndi
from scipy.ndimage import distance_transform_edt, gaussian_filter, zoom
from scipy.spatial import cKDTree

NAMES = ("forest", "rice", "village", "river", "sand", "rock", "grass")
COLS = [(34, 92, 40), (214, 200, 70), (200, 60, 50), (40, 120, 220), (236, 222, 170), (130, 128, 122), (120, 170, 80)]
RICE = np.array([(0.030, 0.070, 0.008), (0.015, 0.050, 0.005), (0.058, 0.048, 0.008), (0.020, 0.040, 0.035)], np.float32)
RICE_P = [0.38, 0.40, 0.18, 0.04]
PLACE_R = {"town": 220.0, "village": 110.0, "hamlet": 70.0}


def disks(points, n, size_m):
    """bool (n, n) mask of disks [(x, y, r)] in local metres."""
    cell = size_m / (n - 1)
    xs = np.arange(n) * cell - size_m / 2
    ys = size_m / 2 - np.arange(n) * cell
    X, Y = np.meshgrid(xs, ys)
    m = np.zeros((n, n), bool)
    for x, y, r in points:
        m |= (X - x) ** 2 + (Y - y) ** 2 <= r * r
    return m


def inside(x, y, size_m):
    return abs(x) <= size_m / 2 and abs(y) <= size_m / 2


def quarry_mask(wc, slope_deg, cell, radius_m=150.0):
    steep = slope_deg > 35.0
    if not steep.any():
        return np.zeros(wc.shape, bool)
    near = distance_transform_edt(~steep) * cell <= radius_m
    return np.isin(wc, (50, 60)) & near


def region_map(t, vec=None, seed=11, rock_pct=86.0, quarry_radius=150.0, keep_quarries=False, detail=True):
    """t: terrain arrays (height, size_m, river, water_level, wc, dist_edge_river); vec: osm.vectors() in the grid
    frame. -> {"npz": arrays, "layout": dict, "meta": dict, "images": {name: uint8 array}}"""
    from geo import osm
    h = t["height"].astype(np.float32)
    n = h.shape[0]
    size = float(t["size_m"])
    cell = size / (n - 1)
    river = t["river"] > 127
    wl = float(t["water_level"])
    wc = t["wc"] if "wc" in t else np.zeros((n, n), np.uint8)
    d_edge = t["dist_edge_river"].astype(np.float32)
    vec = vec or {}
    rng = np.random.default_rng(seed)
    hs = gaussian_filter(h, 1.2)
    gy, gx = np.gradient(hs, cell)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    slope_b = np.degrees(np.arctan(np.hypot(*np.gradient(gaussian_filter(h, 3.0), cell))))
    dist_r = distance_transform_edt(~river) * cell if river.any() else np.full((n, n), 999.0, np.float32)
    hrel = h - wl
    cx = np.arange(n) * cell - size / 2
    cy = size / 2 - np.arange(n) * cell
    CX, CY = np.meshgrid(cx, cy)
    plain = (slope_b < 9.0) & (~river) & (hrel < 16.0)
    plain = ndi.binary_closing(ndi.binary_opening(plain, np.ones((3, 3))), np.ones((5, 5)))
    thr = max(float(np.percentile(slope, rock_pct)), 33.0)
    rock = (slope > thr) & ~river & ~plain
    sand = plain & (d_edge < 14.0)
    meadow = plain & ~sand
    quarry = np.zeros((n, n), bool) if keep_quarries else quarry_mask(wc, slope, cell, quarry_radius)
    built = (wc == 50) & ~quarry
    places = [(p["x"], p["y"], PLACE_R.get(p["kind"], 90.0)) for p in vec.get("places", [])
              if inside(p["x"], p["y"], size)]
    houses = [b for b in vec.get("buildings", []) if inside(b["x"], b["y"], size)]
    near_village = ndi.binary_dilation(built, iterations=max(1, int(round(9.4 / cell)))) | disks(places, n, size) | \
        disks([(b["x"], b["y"], 25.0) for b in houses], n, size)
    village = plain & near_village & ~quarry
    ang0 = 0.35
    nu, nv = int(size * 1.6 / 62.0) + 2, int(size * 1.6 / 44.0) + 2
    iu, iv = np.meshgrid(np.arange(-nu // 2, nu // 2 + 1), np.arange(-nv // 2, nv // 2 + 1))
    uu = (iu + 0.5 + rng.uniform(-0.14, 0.14, iu.shape)) * 62.0
    vv = (iv + 0.5 + rng.uniform(-0.14, 0.14, iu.shape)) * 44.0
    seeds = np.stack([(uu * math.cos(ang0) - vv * math.sin(ang0)).ravel(),
                      (uu * math.sin(ang0) + vv * math.cos(ang0)).ravel()], 1)
    seeds = seeds[(np.abs(seeds[:, 0]) < size * 0.75) & (np.abs(seeds[:, 1]) < size * 0.75)]
    tree = cKDTree(seeds)
    _, parcel = tree.query(np.stack([CX.ravel(), CY.ravel()], 1))
    parcel = parcel.reshape(n, n).astype(np.int32)
    state = rng.random(len(seeds) + 64)
    crop = ndi.binary_dilation(wc == 40, iterations=max(1, int(round(14.0 / cell))))
    paddy = meadow & ~village & (d_edge > 16.0) & ((state[parcel] < 0.55) | crop) & (slope_b < 7.0)
    cls = np.zeros((n, n), np.uint8)
    cls[meadow] = 6
    cls[paddy] = 1
    cls[sand] = 4
    cls[village] = 2
    cls[rock] = 5
    if quarry.any():
        cls[quarry & (slope > 35.0)] = 5
        cls[quarry & (slope <= 35.0)] = 0
    cls[river] = 3

    images = {}
    if detail:
        images.update(detail_images(n, size, tree, paddy, village, meadow, state, rng))

    def oh(k):
        return gaussian_filter((cls == k).astype(np.float32), 1.6)

    f_, p_, v_, r_, s_, k_, m_ = [oh(k) for k in range(7)]
    w1 = np.stack([f_, p_, v_, np.ones_like(f_)], -1)
    w2 = np.stack([k_, m_, np.clip(s_ + r_, 0, 1), np.ones_like(k_)], -1)
    pcols = np.array([(0.20, 0.42, 0.10), (0.56, 0.50, 0.14), (0.10, 0.16, 0.11), (0.32, 0.27, 0.15)], np.float32)
    tint = np.ones((n, n, 4), np.float32)
    tint[..., :3] = pcols[np.minimum((state[parcel] * 4).astype(int), 3)]
    arrays = {"cls": cls, "names": np.array(NAMES), "parcel": parcel,
              "corridor_m": np.full((n, n), 300.0, np.float32), "slope": slope.astype(np.float32),
              "dist_river": dist_r.astype(np.float32), "parcel_state": state.astype(np.float32),
              "w1": w1.astype(np.float16), "w2": w2.astype(np.float16), "tint": tint.astype(np.float16),
              "quarry": (quarry * 255).astype(np.uint8)}
    layout = {"villages": villages_of(village, cell, size), "roads": roads_of(vec.get("roads", []), size),
              "houses": [{"x": b["x"], "y": b["y"], "yaw": b.get("yaw", 0.0), "type": "house", "scale": 1.0}
                         for b in houses]}
    img = np.zeros((n, n, 3), np.uint8)
    for k, c in enumerate(COLS):
        img[cls == k] = c
    sh = np.clip(0.5 + 0.5 * (gx * -0.6 + gy * 0.8) * 2.0, 0.25, 1.1)[..., None]
    images["region_map"] = np.clip(img * sh, 0, 255).astype(np.uint8)
    meta = {"area_pct": {NAMES[k]: round(float((cls == k).mean()) * 100, 2) for k in range(7)},
            "rock_slope_threshold_deg": round(thr, 1), "quarry_px": int(quarry.sum()),
            "quarries_kept": bool(keep_quarries), "osm_places": len(places), "osm_buildings": len(houses),
            "osm_roads": len(layout["roads"])}
    return {"npz": arrays, "layout": layout, "meta": meta, "images": images}


def villages_of(village, cell, size):
    lab, k = ndi.label(village)
    out = []
    for i in range(1, k + 1):
        rr, cc = np.nonzero(lab == i)
        area = len(rr) * cell * cell
        if area < 400.0:
            continue
        out.append({"x": round(float(cc.mean() * cell - size / 2), 2), "y": round(float(size / 2 - rr.mean() * cell), 2),
                    "r": round(math.sqrt(area / math.pi), 2)})
    return out


def roads_of(roads, size):
    """OSM road polylines clipped to the square (points outside dropped; a road split where it leaves)."""
    out = []
    for r in roads:
        cur = []
        for x, y in r["pts"]:
            if inside(x, y, size):
                cur.append([x, y])
            elif cur:
                if len(cur) >= 2:
                    out.append(cur)
                cur = []
        if len(cur) >= 2:
            out.append(cur)
    return out


def detail_images(n, size, tree, paddy, village, meadow, state, rng):
    """detail_rgb / detail_mask / detail_aux at 2n x 2n (paddy colours, bunds), as region_map.py writes them."""
    d = 2 * n
    z2 = d / n
    cell2 = size / (d - 1)
    cx2 = np.arange(d) * cell2 - size / 2
    cy2 = size / 2 - np.arange(d) * cell2
    CX2, CY2 = np.meshgrid(cx2, cy2)
    _, parcel2 = tree.query(np.stack([CX2.ravel(), CY2.ravel()], 1))
    parcel2 = parcel2.reshape(d, d)
    paddy2 = zoom(paddy.astype(np.float32), z2, order=1)[:d, :d] > 0.5
    vil2 = zoom(village.astype(np.float32), z2, order=1)[:d, :d] > 0.5
    meadow2 = zoom((meadow & ~paddy).astype(np.float32), z2, order=1)[:d, :d] > 0.5
    edge = np.zeros((d, d), bool)
    edge[:-1] |= parcel2[:-1] != parcel2[1:]
    edge[:, :-1] |= parcel2[:, :-1] != parcel2[:, 1:]
    edge[1:] |= parcel2[:-1] != parcel2[1:]
    edge[:, 1:] |= parcel2[:, :-1] != parcel2[:, 1:]
    bund = edge & (paddy2 | meadow2) & ~vil2
    kind = np.minimum(np.searchsorted(np.cumsum(RICE_P), rng.random(len(state))), len(RICE) - 1)
    rgb = np.zeros((d, d, 3), np.float32)
    rgb[:] = (0.030, 0.070, 0.018)
    mott = 1.0 + 0.24 * ndi.gaussian_filter(rng.standard_normal((d, d)), 1.5) * 3.0
    rgb = np.where(paddy2[..., None], RICE[kind[parcel2]] * mott[..., None], rgb)
    rgb = np.where((meadow2 & ~paddy2)[..., None], np.array((0.040, 0.085, 0.022), np.float32) * mott[..., None], rgb)
    aux = np.zeros((d, d, 3), np.uint8)
    aux[..., 0] = (paddy2 & (kind[parcel2] == 3) & ~bund) * 255
    aux[..., 1] = bund * 255
    rgb = np.where(bund[..., None], np.array((0.085, 0.072, 0.036), np.float32), rgb)
    mask = (paddy2 | meadow2 | bund).astype(np.float32)
    rgb = np.where(vil2[..., None], np.array((0.075, 0.052, 0.030), np.float32), rgb)
    mask = np.maximum(mask, vil2.astype(np.float32) * 0.85)
    return {"detail_rgb": (np.clip(rgb, 0, 1) ** (1 / 2.2) * 255).astype(np.uint8),
            "detail_mask": (np.clip(mask, 0, 1) * 255).astype(np.uint8), "detail_aux": aux}
