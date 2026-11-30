"""Camera and projection maths of the multi-view texture paint (tools/comfy/project_paint.py, issue #97); numpy only,
so the same functions run on the CPU side and inside Blender (tools/blender/paintproj.py).

Blender axes (Z up, the concept's front looks along -Y), metres. A view is a dict {name, az, el, frame, lens, sensor,
res [W, H], matrix (4x4 camera-to-world, columns right/up/back/position: the camera looks down its -Z), dist}.
az 0 = camera in front of the creature (on -Y), 90 = at its left (+X); el = degrees above the horizon.
Adapted from the owner's trial scripts phuong-hoang-p1/{p1_clay,p1_project,p1_seams}.py (projects/.../film3d-blender/,
the lab's own code): the distance fit (binary search, 7 % margin), the projection and the view weights.
"""
import math

import numpy as np

SENSOR = 36.0
SIZE = (1664, 928)


def view_dir(az, el):
    """Unit vector from the subject towards the camera."""
    a, e = math.radians(az), math.radians(el)
    return np.array([math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)])


def look_matrix(center, d, dist):
    """4x4 camera-to-world matrix of a camera at center + d * dist looking at center (Blender: looks down -Z)."""
    d = np.asarray(d, np.float64) / np.linalg.norm(d)
    up = np.array([0.0, 0.0, 1.0]) if abs(d[2]) < 0.999 else np.array([0.0, 1.0, 0.0])
    r = np.cross(up, d)
    r /= np.linalg.norm(r)
    u = np.cross(d, r)
    M = np.eye(4)
    M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = r, u, d, np.asarray(center, np.float64) + d * dist
    return M


def fit_distance(P, center, d, lens=70.0, sensor=SENSOR, res=SIZE, margin=0.07, lo=0.05, hi=None):
    """Smallest camera distance (binary search) at which every point fits inside the frame with `margin` left."""
    P = np.asarray(P, np.float64)
    d = np.asarray(d, np.float64) / np.linalg.norm(d)
    M = look_matrix(center, d, 0.0)
    r, u = M[:3, 0], M[:3, 1]
    Q = P - np.asarray(center, np.float64)
    x, y, z = Q @ r, Q @ u, Q @ d
    f = lens / sensor
    asp = res[1] / res[0]
    hi = hi or max(1.0, 40.0 * float(np.abs(Q).max()) + 1.0)

    def ok(D):
        dep = D - z
        return dep.min() > 0.01 and np.abs(f * x / dep).max() < 0.5 * (1 - margin) and \
            np.abs(f * y / dep).max() < 0.5 * asp * (1 - margin)

    for _ in range(50):
        mid = 0.5 * (lo + hi)
        if ok(mid):
            hi = mid
        else:
            lo = mid
    return hi


def project(P, view):
    """-> (u, v, depth): image coordinates 0..1 (v up from the bottom, as Blender's images) and camera depth."""
    M = np.asarray(view["matrix"], np.float64)
    r, u, d, C = M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3]
    rel = np.asarray(P, np.float64) - C
    x, y, z = rel @ r, rel @ u, rel @ d
    depth = -z
    f = view["lens"] / view["sensor"]
    W, H = view["res"]
    with np.errstate(divide="ignore", invalid="ignore"):
        ui = 0.5 + f * x / depth
        vi = 0.5 + (f * y / depth) * (W / H)
    return ui, vi, depth


def facing(N, P, view):
    """cos of the angle between the vertex normal and the direction to the camera (1 = faces it)."""
    C = np.asarray(view["matrix"], np.float64)[:3, 3]
    rel = C - np.asarray(P, np.float64)
    dist = np.maximum(np.linalg.norm(rel, axis=1), 1e-12)
    return np.einsum("ij,ij->i", np.asarray(N, np.float64), rel / dist[:, None])


def density(depth, view):
    """Image pixels per metre at that depth."""
    return view["lens"] / view["sensor"] * view["res"][0] / np.maximum(np.asarray(depth, np.float64), 1e-9)


def view_weights(face, dens, mask, visible, ref):
    """Weight of one view per vertex: visible x facing ramp x pixel density (relative to ref) x mask ramp."""
    fterm = np.clip((np.asarray(face, np.float64) - 0.05) / 0.75, 0, 1)
    return np.where(visible, fterm * (np.asarray(dens) / ref) * np.asarray(mask, np.float64), 0.0)


def blend(colors, weights, power=3.0):
    """Per vertex: sum(w^p * c) / sum(w^p) over the views. colors (k, n, 3), weights (k, n) -> (n, 3), coverage (n,)."""
    W = np.asarray(weights, np.float64) ** power
    tot = W.sum(0)
    out = (W[..., None] * np.asarray(colors, np.float64)).sum(0) / np.maximum(tot, 1e-12)[:, None]
    return out, tot


def disagreement(colors, weights, keep=0.25):
    """Seams/ghosts: per vertex the weighted mean abs difference of the views that matter (w >= keep x the best).
    -> (disagreement (n,), views used (n,))."""
    W = np.asarray(weights, np.float64)
    C = np.asarray(colors, np.float64)
    best = W.max(0)
    use = (W >= keep * best[None]) & (W > 1e-3)
    Wu = np.where(use, W, 0)
    tot = np.maximum(Wu.sum(0), 1e-12)
    mean = (Wu[..., None] * C).sum(0) / tot[:, None]
    dis = (Wu * np.abs(C - mean[None]).mean(2)).sum(0) / tot
    return dis, use.sum(0)


# ------------------------------------------------------------------ view presets
RING8 = [(az, 10, "all") for az in range(0, 360, 45)]
DEFAULT26 = ([(az, 8, "all") for az in range(0, 360, 45)] + [(az, 35, "all") for az in range(0, 360, 45)]
             + [(90, 86, "all"), (0, -45, "all"), (180, -45, "all")]
             + [(0, 6, "head"), (35, 6, "head"), (-35, 6, "head"), (90, 4, "head")]
             + [(40, 4, "legs"), (150, 4, "legs"), (90, 4, "legs")])
PRESETS = {"default26": DEFAULT26, "ring8": RING8}


def view_name(az, el, frame):
    a = int(round(az)) % 360
    e = int(round(el))
    return f"{frame}_a{a:03d}_e{'m' if e < 0 else ''}{abs(e):02d}"


def frame_points(V, frame, masks=None):
    """The vertices a view frames: all, head (front 22 % along -Y, upper half), legs (lowest 30 %), or a region."""
    V = np.asarray(V, np.float64)
    if frame == "all":
        return V
    lo, hi = V.min(0), V.max(0)
    if frame == "head":
        sel = (V[:, 1] <= lo[1] + 0.22 * (hi[1] - lo[1])) & (V[:, 2] >= lo[2] + 0.4 * (hi[2] - lo[2]))
    elif frame == "legs":
        sel = V[:, 2] <= lo[2] + 0.3 * (hi[2] - lo[2])
    elif masks is not None and frame in masks:
        sel = masks[frame]
    else:
        raise ValueError(f"frame {frame!r}: all, head, legs or a region of --frame-regions")
    return V[sel] if sel.any() else V


def plan_views(V, specs, lens=70.0, size=SIZE, masks=None):
    """[(az, el, frame)] -> {name: view} with fitted cameras."""
    views = {}
    for az, el, frame in specs:
        P = frame_points(V, frame, masks)
        c = 0.5 * (P.min(0) + P.max(0))
        d = view_dir(az, el)
        dist = fit_distance(P, c, d, lens, SENSOR, size)
        M = look_matrix(c, d, dist)
        name = view_name(az, el, frame)
        views[name] = {"name": name, "az": az, "el": el, "frame": frame, "lens": float(lens), "sensor": SENSOR,
                       "res": [int(size[0]), int(size[1])], "matrix": [[round(float(x), 6) for x in row] for row in M],
                       "dist": round(float(dist), 5)}
    return views
