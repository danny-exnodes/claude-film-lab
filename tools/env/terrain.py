"""Heightfield + region map of a sa ban (sand table): the schemas, their validators and the builders of env.py saban.

terrain.npz v1 (tools/env/README.md; written by env.py saban and by tools/georef.py build; readers ignore unknown keys)
  height       float32 (N, N) metres, row 0 = north, column 0 = west; x east, y north, origin = the map centre
  size_m       float, side length of the square map in metres
  water_level  float (optional), river uint8 0/255 (optional), seen uint8 255 = trusted / 0 = filled (optional),
  tex          str, a PNG beside the npz (optional), source str (optional); extra keys allowed
region.npz v1
  cls          uint8 (N, N): 0 forest, 1 rice, 2 village, 3 river, 4 sand, 5 rock, 6 grass
  names        str array: exactly REGION_NAMES, in that order; extra keys allowed (georef: parcel, slope, ...)
Cell (r, c) of an N x N grid sits at x = (c / (N - 1) - 0.5) * size_m, y = (0.5 - r / (N - 1)) * size_m.
The plane fit and the point binning are adapted from the lab's own trial scripts (projects/.../film3d-blender/env360/
saban_build.py and saban-v13/sb_common.py, 2026-11-27). numpy + scipy + Pillow only.
"""
import json
import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REGION_NAMES = ("forest", "rice", "village", "river", "sand", "rock", "grass")
REGIONS_JSON = os.path.join(HERE, "regions.json")


# --- schemas ------------------------------------------------------------------------------------------------------
def _npz(path):
    try:
        return np.load(path, allow_pickle=False)
    except (OSError, ValueError) as e:
        raise ValueError(f"{path}: not a readable .npz ({type(e).__name__}: {e})")


def validate_terrain(path):
    """[problems] of a terrain.npz against v1 (empty list = valid)."""
    try:
        z = _npz(path)
    except ValueError as e:
        return [str(e)]
    out = []
    if "height" not in z.files:
        return [f"{path}: no 'height'"]
    h = z["height"]
    if h.dtype != np.float32:
        out.append(f"height is {h.dtype}, must be float32")
    if h.ndim != 2 or h.shape[0] != h.shape[1] or h.shape[0] < 2:
        out.append(f"height is {h.shape}, must be a square (N, N) grid")
    elif not np.isfinite(h).all():
        out.append("height has NaN/inf cells")
    if "size_m" not in z.files:
        out.append("no 'size_m'")
    else:
        try:
            s = float(z["size_m"])
            if not s > 0:
                out.append("size_m must be > 0")
        except (TypeError, ValueError):
            out.append("size_m must be a number")
    for k in ("river", "seen"):
        if k in z.files:
            a = z[k]
            if a.dtype != np.uint8 or a.shape != h.shape:
                out.append(f"{k} must be uint8 of the height's shape (got {a.dtype} {a.shape})")
            elif k == "river" and not set(np.unique(a).tolist()) <= {0, 255}:
                out.append("river must be 0/255")
    if "water_level" in z.files:
        try:
            float(z["water_level"])
        except (TypeError, ValueError):
            out.append("water_level must be a number")
    for k in ("tex", "source"):
        if k in z.files and z[k].dtype.kind not in "US":
            out.append(f"{k} must be a string")
    return [f"{path}: {p}" for p in out]


def validate_region(path, shape=None):
    """[problems] of a region.npz against v1 (empty list = valid); shape = the terrain's (N, N) when known."""
    try:
        z = _npz(path)
    except ValueError as e:
        return [str(e)]
    out = []
    if "cls" not in z.files:
        out.append("no 'cls'")
    else:
        c = z["cls"]
        if c.dtype != np.uint8 or c.ndim != 2:
            out.append(f"cls must be a 2-D uint8 grid (got {c.dtype} {c.shape})")
        elif c.size and int(c.max()) >= len(REGION_NAMES):
            out.append(f"cls has class {int(c.max())}, only 0..{len(REGION_NAMES) - 1} exist")
        if shape is not None and c.shape != tuple(shape):
            out.append(f"cls is {c.shape}, the terrain is {tuple(shape)}")
    if "names" not in z.files:
        out.append("no 'names'")
    elif tuple(str(x) for x in z["names"]) != REGION_NAMES:
        out.append(f"names must be exactly {list(REGION_NAMES)}")
    return [f"{path}: {p}" for p in out]


def load_terrain(path):
    z = _npz(path)
    T = {"height": z["height"].astype(np.float32), "size_m": float(z["size_m"]), "path": os.path.abspath(path)}
    for k in ("water_level",):
        if k in z.files:
            T[k] = float(z[k])
    for k in ("river", "seen"):
        if k in z.files:
            T[k] = z[k]
    for k in ("tex", "source"):
        if k in z.files:
            T[k] = str(z[k])
    return T


def load_region(path):
    z = _npz(path)
    return {"cls": z["cls"], "names": [str(x) for x in z["names"]]}


def save_terrain(path, height, size_m, **opt):
    if os.path.exists(path):
        raise FileExistsError(path)
    data = {"height": np.asarray(height, np.float32), "size_m": np.float64(size_m)}
    for k, v in opt.items():
        if v is None:
            continue
        if k in ("river", "seen"):
            data[k] = np.asarray(v, np.uint8)
        elif k in ("tex", "source"):
            data[k] = np.str_(v)
        else:
            data[k] = np.float64(v)
    np.savez_compressed(path, **data)
    return path


def save_region(path, cls):
    if os.path.exists(path):
        raise FileExistsError(path)
    np.savez_compressed(path, cls=np.asarray(cls, np.uint8), names=np.array(REGION_NAMES))
    return path


# --- grid helpers -------------------------------------------------------------------------------------------------
def cell_xy(n, size_m):
    """(X, Y) metres of every cell of an n x n grid (row 0 = north)."""
    t = np.linspace(-0.5, 0.5, n) * size_m
    return np.meshgrid(t, -t)


def to_cell(T_or_n, size_m, x, y):
    """Fractional (row, col) of points x, y on an n x n grid."""
    n = T_or_n if isinstance(T_or_n, int) else T_or_n["height"].shape[0]
    c = (np.asarray(x, float) / size_m + 0.5) * (n - 1)
    r = (0.5 - np.asarray(y, float) / size_m) * (n - 1)
    return r, c


def height_at(T, x, y):
    """Bilinear terrain height at x, y (clamped to the map)."""
    h = T["height"]
    n = h.shape[0]
    r, c = to_cell(n, T["size_m"], x, y)
    r, c = np.clip(r, 0, n - 1), np.clip(c, 0, n - 1)
    r0, c0 = np.floor(r).astype(int), np.floor(c).astype(int)
    r1, c1 = np.minimum(r0 + 1, n - 1), np.minimum(c0 + 1, n - 1)
    fr, fc = r - r0, c - c0
    return (h[r0, c0] * (1 - fr) * (1 - fc) + h[r0, c1] * (1 - fr) * fc + h[r1, c0] * fr * (1 - fc)
            + h[r1, c1] * fr * fc)


def sample_grid(a, T, x, y):
    """Nearest-cell value of a grid of the terrain's shape at x, y."""
    n = a.shape[0]
    r, c = to_cell(n, T["size_m"], x, y)
    return a[np.clip(np.round(r).astype(int), 0, n - 1), np.clip(np.round(c).astype(int), 0, n - 1)]


def slope_deg(T):
    h = T["height"].astype(np.float64)
    step = T["size_m"] / (h.shape[0] - 1)
    gy, gx = np.gradient(h, step)
    return np.degrees(np.arctan(np.hypot(gx, gy)))


def hillshade(height, size_m, azimuth=315.0, altitude=45.0):
    """0..1 shaded relief (light from the north-west)."""
    h = np.asarray(height, np.float64)
    step = size_m / (h.shape[0] - 1)
    gy, gx = np.gradient(h, step)
    gy = -gy                                        # rows run south
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az, alt = np.radians(azimuth), np.radians(altitude)
    return np.clip(np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect), 0, 1)


def fill_holes(grid, known):
    """Unknown cells take the value of the nearest known cell, then a light smoothing of only those cells."""
    from scipy.ndimage import distance_transform_edt, gaussian_filter
    if known.all():
        return grid
    if not known.any():
        raise ValueError("no known cell to fill from")
    _, (ri, ci) = distance_transform_edt(~known, return_indices=True)
    out = grid[ri, ci]
    sm = gaussian_filter(out, 2.0)
    return np.where(known, grid, sm).astype(grid.dtype)


# --- from a point map (MoGe) --------------------------------------------------------------------------------------
def fit_plane(P, iters=4, k=2.5):
    """Robust plane through 3-D points: SVD, then again on the points within k x MAD of it. -> (centroid, unit
    normal, inlier mask)."""
    P = np.asarray(P, float)
    keep = np.ones(len(P), bool)
    for _ in range(iters):
        c = P[keep].mean(0)
        _, _, vt = np.linalg.svd(P[keep] - c, full_matrices=False)
        n = vt[2]
        r = (P - c) @ n
        mad = np.median(np.abs(r[keep] - np.median(r[keep]))) + 1e-9
        keep = np.abs(r - np.median(r[keep])) < k * 1.4826 * mad
        if keep.sum() < 3:
            keep[:] = True
            break
    return c, n / np.linalg.norm(n), keep


def ground_frame(P, cam=(0.0, 0.0, 0.0), forward=(0.0, 0.0, -1.0)):
    """Rotate a point cloud so its ground plane is z = 0, the camera side up, and 'away from the camera' = +y
    (north). -> (local points (n,3), info)."""
    c, n, keep = fit_plane(P)
    cam = np.asarray(cam, float)
    if (cam - c) @ n < 0:
        n = -n
    f = np.asarray(forward, float)
    fy = f - (f @ n) * n
    if np.linalg.norm(fy) < 1e-6:                    # looking straight down: image up = north
        fy = np.array([0.0, 1.0, 0.0]) - n[1] * n
    fy /= np.linalg.norm(fy)
    fx = np.cross(fy, n)
    R = np.stack([fx, fy, n])
    L = (P - c) @ R.T
    # bumps of the terrain stand above the base plane: the plane goes through the low ground
    base = float(np.percentile(L[:, 2], 5))
    L[:, 2] -= base
    tilt = float(np.degrees(np.arccos(abs(n @ np.array([0.0, 1.0, 0.0])))))
    return L, {"centroid": c.tolist(), "normal": n.tolist(), "inliers": float(keep.mean()), "tilt_deg": round(tilt, 2)}


def grid_from_points(L, colors, size_m, n, pct=(1, 99)):
    """Bin local points (x, y, z) into an n x n heightfield that spans `size_m` (the points' x/y extent between the
    percentiles is scaled to size_m: MoGe's metric scale is only approximate). -> (height, seen, tex RGB, scale)."""
    lo = np.percentile(L[:, :2], pct[0], axis=0)
    hi = np.percentile(L[:, :2], pct[1], axis=0)
    ext = float(max(hi - lo))
    scale = size_m / max(ext, 1e-9)
    mid = (lo + hi) / 2
    X, Y, Z = (L[:, 0] - mid[0]) * scale, (L[:, 1] - mid[1]) * scale, L[:, 2] * scale
    r, c = to_cell(n, size_m, X, Y)
    r, c = np.round(r).astype(int), np.round(c).astype(int)
    ok = (r >= 0) & (r < n) & (c >= 0) & (c < n)
    idx = r[ok] * n + c[ok]
    cnt = np.bincount(idx, minlength=n * n).astype(float)
    hs = np.bincount(idx, weights=Z[ok], minlength=n * n)
    seen = cnt > 0
    height = np.zeros(n * n)
    height[seen] = hs[seen] / cnt[seen]
    height = height.reshape(n, n)
    seen = seen.reshape(n, n)
    height = fill_holes(height, seen)
    tex = np.zeros((n * n, 3))
    if colors is not None:
        for k in range(3):
            tex[:, k] = np.bincount(idx, weights=colors[ok, k], minlength=n * n)
        tex[seen.ravel()] /= cnt[seen.ravel(), None]
        tex = tex.reshape(n, n, 3)
        for k in range(3):
            tex[..., k] = fill_holes(tex[..., k], seen)
    else:
        tex = np.repeat(hillshade(height, size_m)[..., None], 3, 2)
    return height.astype(np.float32), (seen * 255).astype(np.uint8), np.clip(tex, 0, 1), scale


# --- from an image ------------------------------------------------------------------------------------------------
def grey_image(path, n):
    """A grey heightmap image as an n x n float grid 0..1 (16-bit PNGs keep their precision)."""
    from PIL import Image
    with Image.open(path) as im:
        if im.mode in ("I;16", "I;16B", "I;16L", "I"):
            a = np.asarray(im, np.float64)
            a = a / (65535.0 if a.max() > 255 else 255.0)
            im2 = Image.fromarray(a.astype(np.float32), "F")
        else:
            im2 = im.convert("F")
            im2 = Image.fromarray(np.asarray(im2, np.float32) / 255.0, "F")
        return np.asarray(im2.resize((n, n), Image.BILINEAR), np.float64)


def regions_palette():
    with open(REGIONS_JSON, encoding="utf-8") as f:
        data = json.load(f)
    return data


def classify_colours(path, n, palette=None):
    """A colour region map (one flat colour per class, tools/env/regions.json) -> cls uint8 (n, n) by nearest colour."""
    from PIL import Image
    pal = palette or regions_palette()
    cols = np.array([pal["classes"][name]["rgb"] for name in REGION_NAMES], float)
    with Image.open(path) as im:
        a = np.asarray(im.convert("RGB").resize((n, n), Image.NEAREST), float)
    d = ((a[:, :, None, :] - cols[None, None]) ** 2).sum(-1)
    return d.argmin(-1).astype(np.uint8)


def hypsometric(height):
    """A plain colour ramp of a heightfield (low green -> rock grey -> pale top), shaded: the texture of a heightmap
    sa ban without a region map."""
    h = np.asarray(height, float)
    t = (h - h.min()) / max(h.max() - h.min(), 1e-9)
    stops = np.array([[0.30, 0.45, 0.25], [0.45, 0.50, 0.30], [0.55, 0.52, 0.45], [0.85, 0.85, 0.82]])
    pos = np.array([0.0, 0.35, 0.7, 1.0])
    rgb = np.stack([np.interp(t, pos, stops[:, k]) for k in range(3)], -1)
    return rgb


def region_colours(cls, palette=None):
    pal = palette or regions_palette()
    cols = np.array([pal["classes"][name]["rgb"] for name in REGION_NAMES], float) / 255.0
    return cols[cls]


def save_png(path, rgb):
    from PIL import Image
    if os.path.exists(path):
        raise FileExistsError(path)
    a = np.asarray(rgb)
    if a.dtype != np.uint8:
        a = np.clip(a * 255 + 0.5, 0, 255).astype(np.uint8)
    Image.fromarray(a).save(path)
    return path


# --- meshes -------------------------------------------------------------------------------------------------------
def grid_mesh(height, size_m, max_verts=512, mask=None, z=None):
    """A heightfield as triangles in glTF axes (X = east, Y = up, Z = south), UV over the whole map (v down).
    max_verts: at most that many vertices per side (the grid is resampled). mask: cells to keep (a water plane).
    z: a constant height instead of the heightfield. -> (V, F, uv)."""
    from scipy.ndimage import zoom
    h = np.asarray(height, float)
    n = h.shape[0]
    m = min(n, max_verts)
    if m != n:
        h = zoom(h, m / n, order=1)
        if mask is not None:
            mask = zoom(mask.astype(float), m / n, order=0) > 0.5
        n = h.shape[0]
    X, Y = cell_xy(n, size_m)
    H = np.full_like(h, z) if z is not None else h
    V = np.stack([X.ravel(), H.ravel(), -Y.ravel()], 1)
    u = np.linspace(0, 1, n)
    U, Vv = np.meshgrid(u, u)
    uv = np.stack([U.ravel(), Vv.ravel()], 1)
    r, c = np.mgrid[0:n - 1, 0:n - 1]
    a = (r * n + c).ravel()
    b, cc, d = a + 1, a + n, a + n + 1
    quads = np.ones(len(a), bool)
    if mask is not None:
        mk = mask.astype(bool)
        quads = (mk[:-1, :-1] | mk[1:, :-1] | mk[:-1, 1:] | mk[1:, 1:]).ravel()
    F = np.concatenate([np.stack([a, cc, b], 1)[quads], np.stack([b, cc, d], 1)[quads]])
    if mask is not None:
        used = np.unique(F)
        remap = -np.ones(len(V), np.int64)
        remap[used] = np.arange(len(used))
        V, uv, F = V[used], uv[used], remap[F]
    return V, F, uv


def water_level_auto(height, river):
    """Water level from the river cells: their 30th height percentile (the bed rises along a valley)."""
    if river is None or not np.any(river):
        return None
    return float(np.percentile(np.asarray(height)[np.asarray(river) > 0], 30))
