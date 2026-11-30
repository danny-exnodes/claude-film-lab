"""OpenStreetMap vectors (Overpass `out geom` JSON) in local metres: rivers, water areas, roads, places, buildings.

© OpenStreetMap contributors, ODbL: the credit travels with every layout made from these vectors."""
import math

import numpy as np

ROAD_KINDS = ("primary", "secondary", "tertiary", "unclassified", "residential", "track", "path")


def _pts(geom, proj):
    if not geom:
        return []
    lat = np.array([g["lat"] for g in geom], np.float64)
    lon = np.array([g["lon"] for g in geom], np.float64)
    x, y = proj.to_xy(lat, lon)
    return [[round(float(a), 2), round(float(b), 2)] for a, b in zip(np.atleast_1d(x), np.atleast_1d(y))]


def centroid(pts):
    a = np.asarray(pts, np.float64)
    return float(a[:, 0].mean()), float(a[:, 1].mean())


def principal_yaw(pts):
    """Direction (degrees, CCW from east) of the long side of a footprint."""
    a = np.asarray(pts, np.float64)
    if len(a) < 3:
        return 0.0
    c = a - a.mean(0)
    w, v = np.linalg.eigh(c.T @ c)
    d = v[:, int(np.argmax(w))]
    return round(math.degrees(math.atan2(d[1], d[0])) % 180.0, 1)


def vectors(data, proj):
    """{"rivers": [{"kind", "name", "pts"}], "water": [...], "roads": [...], "places": [{"kind","name","x","y"}],
    "buildings": [{"pts", "x", "y", "yaw"}]} from Overpass JSON."""
    out = {"rivers": [], "water": [], "roads": [], "places": [], "buildings": []}
    for el in (data or {}).get("elements", []):
        tags = el.get("tags") or {}
        typ = el.get("type")
        if typ == "node" and "place" in tags:
            x, y = proj.to_xy(el["lat"], el["lon"])
            out["places"].append({"kind": tags["place"], "name": tags.get("name", ""), "x": round(float(x), 2),
                                  "y": round(float(y), 2)})
            continue
        if typ == "relation":
            for m in el.get("members") or []:
                if m.get("role") in ("outer", "") and m.get("geometry"):
                    out["water"].append({"kind": tags.get("water", "water"), "name": tags.get("name", ""),
                                         "pts": _pts(m["geometry"], proj)})
            continue
        pts = _pts(el.get("geometry"), proj)
        if len(pts) < 2:
            continue
        if "waterway" in tags:
            out["rivers"].append({"kind": tags["waterway"], "name": tags.get("name", ""), "pts": pts})
        elif tags.get("natural") == "water":
            out["water"].append({"kind": tags.get("water", "water"), "name": tags.get("name", ""), "pts": pts})
        elif tags.get("highway") in ROAD_KINDS:
            out["roads"].append({"kind": tags["highway"], "name": tags.get("name", ""), "pts": pts})
        elif "building" in tags and len(pts) >= 3:
            cx, cy = centroid(pts)
            out["buildings"].append({"pts": pts, "x": round(cx, 2), "y": round(cy, 2), "yaw": principal_yaw(pts)})
    return out


def rasterize_lines(lines, n, size_m, width_m=0.0, step=None):
    """bool (n, n) mask of polylines [[x, y], ...] in local metres (row 0 = north) buffered by width_m/2."""
    from scipy import ndimage as ndi
    cell = size_m / (n - 1)
    mask = np.zeros((n, n), bool)
    step = step or cell / 2
    for pts in lines:
        a = np.asarray(pts, np.float64)
        for p, q in zip(a[:-1], a[1:]):
            seg = float(np.hypot(*(q - p)))
            k = max(2, int(seg / step) + 2)
            t = np.linspace(0, 1, k)[:, None]
            xy = p + (q - p) * t
            c = np.round((xy[:, 0] + size_m / 2) / cell).astype(int)
            r = np.round((size_m / 2 - xy[:, 1]) / cell).astype(int)
            ok = (c >= 0) & (c < n) & (r >= 0) & (r < n)
            mask[r[ok], c[ok]] = True
    if width_m > cell and mask.any():
        rad = width_m / 2 / cell
        mask = ndi.distance_transform_edt(~mask) <= rad
    return mask


def rasterize_polygons(polys, n, size_m):
    """bool (n, n) mask of the inside of closed polygons [[x, y], ...] (even-odd rule)."""
    cell = size_m / (n - 1)
    xs = np.arange(n) * cell - size_m / 2
    ys = size_m / 2 - np.arange(n) * cell
    X, Y = np.meshgrid(xs, ys)
    mask = np.zeros((n, n), bool)
    for pts in polys:
        a = np.asarray(pts, np.float64)
        if len(a) < 3:
            continue
        inside = np.zeros((n, n), bool)
        x0, y0 = a[:, 0], a[:, 1]
        x1, y1 = np.roll(x0, -1), np.roll(y0, -1)
        for xa, ya, xb, yb in zip(x0, y0, x1, y1):
            if ya == yb:
                continue
            cond = (ya > Y) != (yb > Y)
            xi = xa + (Y - ya) * (xb - xa) / (yb - ya)
            inside ^= cond & (X < xi)
        mask |= inside
    return mask
