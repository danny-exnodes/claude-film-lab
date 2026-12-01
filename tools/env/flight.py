"""Flycam flight paths over a sa ban and the detail-corridor check (env.py flight, env.py corridor).

flight.json is either the owner's route.json
    {"fps": 24, "fov_x": 65, "min_clear": 45, "smooth_s": 0.6,
     "segments": [{"type": "fly", "dur": 6, "pts": [[u, v, agl_m], ...], "look": "ahead" | [u, v, h]},
                  {"type": "orbit", "dur": 5, "centre": [u, v], "radius": 350, "a0": 200, "a1": 560, "agl": 160,
                   "look_h": 0.75}]}
  (u, v in 0..1 over the map, u east, v south; agl = metres above the terrain; needs --terrain), or the samples form
    {"fps": 24, "samples": [[t, x, y, z, yaw_deg, pitch_deg, fov_x_deg], ...]}
  (metres, the terrain.npz frame: x east, y north, z up; yaw 0 = looking north, 90 = east; pitch > 0 = up), which is
  what env.py flight writes and tools/blender's path LOD (lodpath) reads.
The route expansion is adapted from the lab's own trial script (projects/.../film3d-blender/saban-v13/saban_flight.py).
"""
import json
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:                      # siblings (terrain.py) when loaded by path
    sys.path.insert(0, _HERE)
ASPECT = 16 / 9


def _catmull(P, n):
    P = np.asarray(P, float)
    if len(P) == 1:
        return np.repeat(P, n, 0)
    P = np.vstack([P[0] - (P[1] - P[0]), P, P[-1] + (P[-1] - P[-2])])
    out = []
    segs = len(P) - 3
    per = max(2, n // segs)
    for i in range(segs):
        p0, p1, p2, p3 = P[i], P[i + 1], P[i + 2], P[i + 3]
        for t in np.linspace(0, 1, per, endpoint=False):
            out.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                              + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
    out.append(P[-2])
    out = np.array(out)
    d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(out, axis=0), axis=1))]
    s = np.linspace(0, d[-1], n) if d[-1] > 0 else np.zeros(n)
    return np.stack([np.interp(s, d, out[:, k]) for k in range(out.shape[1])], 1)


def expand_route(R, T):
    """route.json + terrain -> samples (n, 7)."""
    from scipy.ndimage import gaussian_filter1d, maximum_filter
    import terrain as tr
    fps = float(R.get("fps", 24))
    size = T["size_m"]

    def uv_xy(u, v):
        return (u - 0.5) * size, (0.5 - v) * size
    pos, look = [], []
    for S in R["segments"]:
        n = max(2, int(round(float(S["dur"]) * fps)))
        if S.get("type", "fly") == "fly":
            pts = []
            for u, v, agl in S["pts"]:
                x, y = uv_xy(u, v)
                pts.append([x, y, float(tr.height_at(T, x, y)) + agl])
            P = _catmull(pts, n)
            if S.get("look", "ahead") == "ahead":
                L = np.vstack([P[min(len(P) - 1, i + int(1.4 * fps))] for i in range(len(P))])
                L[-1] = P[-1] + (P[-1] - P[-2]) * 1.4 * fps if len(P) > 1 else L[-1]
                L[:, 2] = P[:, 2] - S.get("look_drop", 0.18) * np.linalg.norm(L[:, :2] - P[:, :2], axis=1) \
                    + S.get("look_dz", -15.0)
            else:
                x, y = uv_xy(S["look"][0], S["look"][1])
                L = np.tile([x, y, S["look"][2]], (n, 1))
        else:
            cx, cy = uv_xy(*S["centre"])
            ang = np.radians(np.linspace(S["a0"], S["a1"], n))
            px, py = cx + S["radius"] * np.sin(ang), cy + S["radius"] * np.cos(ang)
            top = float(tr.height_at(T, cx, cy))
            P = np.stack([px, py, np.maximum(tr.height_at(T, px, py) + S["agl"], top * 0.9 + S["agl"])], 1)
            L = np.tile([cx, cy, top * S.get("look_h", 0.75)], (n, 1))
        pos.append(P)
        look.append(L)
    pos, look = np.vstack(pos), np.vstack(look)
    sg = float(R.get("smooth_s", 0.6)) * fps
    if sg > 0 and len(pos) > 3:
        pos = np.stack([gaussian_filter1d(pos[:, k], sg, mode="nearest") for k in range(3)], 1)
        look = np.stack([gaussian_filter1d(look[:, k], sg * 1.6, mode="nearest") for k in range(3)], 1)
    h = T["height"]
    cells = max(3, int(80 / (size / h.shape[0])))
    gmax = maximum_filter(h, size=cells)
    r, c = tr.to_cell(h.shape[0], size, pos[:, 0], pos[:, 1])
    gm = gmax[np.clip(np.round(r).astype(int), 0, h.shape[0] - 1), np.clip(np.round(c).astype(int), 0, h.shape[0] - 1)]
    pos[:, 2] = np.maximum(pos[:, 2], gm + float(R.get("min_clear", 45)))
    fov = float(R.get("fov_x", 65))
    out, prev = [], None
    for i in range(len(pos)):
        d = look[i] - pos[i]
        yaw = math.degrees(math.atan2(d[0], d[1]))
        if prev is not None:
            while yaw - prev > 180:
                yaw -= 360
            while yaw - prev < -180:
                yaw += 360
        prev = yaw
        pitch = math.degrees(math.atan2(d[2], math.hypot(d[0], d[1])))
        out.append([i / fps, pos[i, 0], pos[i, 1], pos[i, 2], yaw, pitch, fov])
    return np.array(out, float)


def load_flight(path, T=None):
    """-> {"fps", "samples": (n, 7) array, "source": "samples" | "route"}."""
    with open(path, encoding="utf-8") as f:
        R = json.load(f)
    if isinstance(R, dict) and "samples" in R:
        S = np.asarray(R["samples"], float)
        if S.ndim != 2 or S.shape[1] != 7 or not len(S):
            raise ValueError(f"{path}: samples must be [[t, x, y, z, yaw_deg, pitch_deg, fov_x_deg], ...]")
        return {"fps": float(R.get("fps", 24)), "samples": S, "source": "samples"}
    if isinstance(R, dict) and "segments" in R:
        if T is None:
            raise ValueError(f"{path}: a route with segments (u, v, agl) needs --terrain T.npz")
        return {"fps": float(R.get("fps", 24)), "samples": expand_route(R, T), "source": "route"}
    raise ValueError(f"{path}: neither a route (segments) nor a samples flight")


def samples_json(fl):
    return {"version": 1, "fps": fl["fps"],
            "samples": [[round(float(v), 4) for v in row] for row in fl["samples"]]}


def basis(yaw_deg, pitch_deg):
    """(forward, right, up) in the terrain frame (x east, y north, z up)."""
    y, p = math.radians(yaw_deg), math.radians(pitch_deg)
    f = np.array([math.sin(y) * math.cos(p), math.cos(y) * math.cos(p), math.sin(p)])
    r = np.array([math.cos(y), -math.sin(y), 0.0])
    u = np.cross(r, f)
    return f, r, u


def in_frustum(points, sample, margin=0.0, aspect=ASPECT, far=None):
    """Boolean per point: inside the camera frustum of one sample (+ margin as a share of the half-angle tangent)."""
    t, x, y, z, yaw, pitch, fov = sample
    f, r, u = basis(yaw, pitch)
    d = np.asarray(points, float) - np.array([x, y, z])
    depth = d @ f
    tx = math.tan(math.radians(fov) / 2) * (1 + margin)
    ty = tx / aspect
    with np.errstate(divide="ignore", invalid="ignore"):
        ok = (depth > 0.1) & (np.abs(d @ r) <= depth * tx) & (np.abs(d @ u) <= depth * ty)
    if far is not None:
        ok &= depth <= far
    return ok


def densify(S, step=2.0):
    """Path positions every <= step metres (linear between samples)."""
    P = S[:, 1:4]
    out = [P[0]]
    for a, b in zip(P[:-1], P[1:]):
        n = max(1, int(math.ceil(np.linalg.norm(b - a) / step)))
        out.extend(a + (b - a) * (np.arange(1, n + 1)[:, None] / n))
    return np.array(out)


def path_distance(points, S, step=2.0):
    """Distance of every point to the flight path (3-D)."""
    from scipy.spatial import cKDTree
    if not len(points):
        return np.zeros(0)
    d, _ = cKDTree(densify(S, step)).query(np.asarray(points, float))
    return d


def visible_any(points, S, margin=0.15, every=1, far=None):
    """Boolean per point: inside the frustum (+ margin) of at least one sample (every n-th sample)."""
    pts = np.asarray(points, float)
    vis = np.zeros(len(pts), bool)
    for s in S[::max(1, every)]:
        todo = ~vis
        if not todo.any():
            break
        vis[todo] |= in_frustum(pts[todo], s, margin, far=far)
    return vis


def boundary_midpoints(parts):
    """Midpoints of the open (boundary) edges of mesh parts, in the terrain frame (glTF X, -Z, Y)."""
    out = []
    for p in parts:
        F = p["F"]
        e = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
        u, cnt = np.unique(e, axis=0, return_counts=True)
        b = u[cnt == 1]
        if len(b):
            V = p["V"]
            m = (V[b[:, 0]] + V[b[:, 1]]) / 2
            out.append(np.stack([m[:, 0], -m[:, 2], m[:, 1]], 1))
    return np.concatenate(out) if out else np.zeros((0, 3))


def corridor(S, fps, T, inst=None, holes=None, near=60.0, clear=2.0, every=1, far=None):
    """The detail-corridor check of a flight. inst = {"xyz" (n,3), "lod" (n,) 0 lod0 / 1 lod1 / 2 impostor /
    3 culled}; holes = (k,3) points of mesh holes (boundary edges) and untrusted terrain (seen == 0). A culled
    instance farther than `far` is the matte's job and is not counted in the frame check.
    -> {"verdict", "seconds": [rows], "problems": [...], "counts"}."""
    from scipy.spatial import cKDTree
    import terrain as tr
    n = len(S)
    pos = S[:, 1:4]
    ground = tr.height_at(T, pos[:, 0], pos[:, 1])
    agl = pos[:, 2] - ground
    low = agl < clear
    near_lod = np.zeros(n, int)
    near_hole = np.zeros(n, int)
    culled_vis = np.zeros(n, int)
    if inst is not None and len(inst["xyz"]):
        xyz, lod = np.asarray(inst["xyz"], float), np.asarray(inst["lod"])
        coarse = (lod == 1) | (lod == 2)
        if coarse.any():
            kd = cKDTree(xyz[coarse])
            near_lod = np.array([len(x) for x in kd.query_ball_point(pos, near)])
        culled = lod == 3
        if culled.any():
            cp = xyz[culled]
            for i in range(0, n, max(1, every)):
                culled_vis[i] = int(in_frustum(cp, S[i], far=far).sum())
    if holes is not None and len(holes):
        kd = cKDTree(np.asarray(holes, float))
        near_hole = np.array([len(x) for x in kd.query_ball_point(pos, near)])
    bad = low | (near_lod > 0) | (near_hole > 0) | (culled_vis > 0)
    rows = []
    secs = int(math.ceil(n / fps))
    for sec in range(secs):
        sl = slice(int(sec * fps), min(n, int((sec + 1) * fps)))
        if sl.start >= n:
            break
        mid = (sl.start + sl.stop - 1) // 2
        why = []
        if low[sl].any():
            why.append(f"below {clear:g} m above ground (min {agl[sl].min():.1f} m)")
        if near_lod[sl].any():
            why.append(f"{int(near_lod[sl].max())} light-LOD instance(s) within {near:g} m")
        if near_hole[sl].any():
            why.append(f"{int(near_hole[sl].max())} mesh hole / untrusted terrain point(s) within {near:g} m")
        if culled_vis[sl].any():
            why.append(f"{int(culled_vis[sl].max())} culled instance(s) in the frame")
        rows.append({"t": sec, "x": round(float(pos[mid, 0]), 1), "y": round(float(pos[mid, 1]), 1),
                     "agl_m": round(float(agl[sl].min()), 1), "ok": not why, "why": why})
    problems = [f"{r['t']} s: " + "; ".join(r["why"]) for r in rows if not r["ok"]]
    return {"verdict": "FAIL" if bad.any() else "PASS", "seconds": rows, "problems": problems,
            "counts": {"samples": n, "too_low": int(low.sum()), "near_light_lod": int((near_lod > 0).sum()),
                       "near_hole": int((near_hole > 0).sum()), "culled_in_frame": int((culled_vis > 0).sum())},
            "near_m": near, "clear_m": clear}
