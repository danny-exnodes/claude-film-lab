"""Mesh work of env.py mesh / fill (numpy + scipy): the depth-edge cut of a MoGe mesh, cameras, z-buffer splatting,
hole masks and the scale alignment of a new MoGe view.

MoGe's perspective GLB (ComfyUI MoGePointMapToMesh) is in glTF camera axes: the camera at the origin, looking down
-Z, +Y up (OpenCV x right, y down, z forward flipped to (x, -y, -z)). A camera here is {"pos", "R" (rows = right, up,
back: world -> camera), "fx", "fy", "w", "h"}; a point is in front when its camera z < 0.
"""
import math

import numpy as np

# measured on the 2026-11-27 trial (MoGe-3 on a clean plate): how far a camera may leave the photo's viewpoint
CAMERA_LIMITS = {"dolly_pct": 8, "orbit_deg": 5, "hidden_faces_from_deg": 8,
                 "note": "MoGe mesh of one image: dolly up to 8 % of the distance and orbit +-5 deg show almost no "
                         "holes; from 8 deg on the hidden faces show (env.py fill closes them)"}


def intrinsics(fov_x, w, h, fov_y=None):
    fx = (w / 2) / math.tan(math.radians(fov_x) / 2)
    fy = (h / 2) / math.tan(math.radians(fov_y) / 2) if fov_y else fx
    return fx, fy


def camera(pos, target, fov_x, size, up=(0.0, 1.0, 0.0), fov_y=None):
    """A pinhole camera at pos looking at target (glTF axes, +Y up)."""
    pos, target = np.asarray(pos, float), np.asarray(target, float)
    back = pos - target
    back /= np.linalg.norm(back)
    right = np.cross(np.asarray(up, float), back)
    if np.linalg.norm(right) < 1e-9:
        right = np.array([1.0, 0, 0])
    right /= np.linalg.norm(right)
    upv = np.cross(back, right)
    w, h = int(size[0]), int(size[1])
    fx, fy = intrinsics(fov_x, w, h, fov_y)
    return {"pos": pos, "R": np.stack([right, upv, back]), "fx": fx, "fy": fy, "w": w, "h": h, "fov_x": float(fov_x)}


def origin_camera(fov_x, size, fov_y=None):
    """MoGe's own camera: origin, looking down -Z."""
    return camera((0, 0, 0), (0, 0, -1), fov_x, size, fov_y=fov_y)


def camera_from_json(c):
    """{"pos", "target", "fov_x", "size": [w, h]} (glTF axes) -> camera."""
    return camera(c["pos"], c["target"], c["fov_x"], c["size"], c.get("up", (0.0, 1.0, 0.0)), c.get("fov_y"))


def project(V, cam):
    """-> (px, py, depth): pixel coordinates (x right, y down, pixel centres at .5) and the distance in front of the
    camera (> 0 = visible side)."""
    P = (np.asarray(V, float) - cam["pos"]) @ cam["R"].T
    depth = -P[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        px = cam["w"] / 2 + cam["fx"] * P[:, 0] / depth
        py = cam["h"] / 2 - cam["fy"] * P[:, 1] / depth
    return px, py, depth


def unproject(px, py, depth, cam):
    """Pixel + depth in front of the camera -> world points (inverse of project)."""
    x = (np.asarray(px, float) - cam["w"] / 2) / cam["fx"] * depth
    y = (cam["h"] / 2 - np.asarray(py, float)) / cam["fy"] * depth
    P = np.stack([x, y, -np.asarray(depth, float)], -1)
    return P @ cam["R"] + cam["pos"]


# --- the cut ------------------------------------------------------------------------------------------------------
def _components(n, F):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    g = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n))
    return connected_components(g, directed=False)[1]


def compact(part, keep_faces):
    """The part with only the kept faces and the vertices they use (uv/N/color follow)."""
    F = part["F"][keep_faces]
    used = np.unique(F)
    remap = -np.ones(len(part["V"]), np.int64)
    remap[used] = np.arange(len(used))
    out = dict(part)
    out["F"] = remap[F]
    for k in ("V", "uv", "N", "color"):
        if out.get(k) is not None:
            out[k] = np.asarray(out[k])[used]
    return out


def cut_mesh(part, edge=0.04, sky=None, far_pct=98.0, keep_sky=False, min_part=0.01):
    """Cut a MoGe mesh (camera at the origin): faces across depth jumps (max/min vertex distance > 1 + edge; 0 = off),
    sky (a boolean per vertex, else beyond the far_pct distance percentile, unless keep_sky) and loose parts under
    min_part of the faces left. -> (part, stats)."""
    V, F = part["V"], part["F"]
    d = np.linalg.norm(V, axis=1)
    fd = d[F]
    keep = np.ones(len(F), bool)
    st = {"faces_in": int(len(F)), "verts_in": int(len(V))}
    if edge and edge > 0:
        ratio = fd.max(1) / np.maximum(fd.min(1), 1e-9)
        bad = ratio > 1 + edge
        keep &= ~bad
        st["edge_faces"] = int(bad.sum())
    if not keep_sky:
        if sky is not None:
            bad = np.asarray(sky)[F].any(1)
            st["sky_from"] = "mask"
        elif far_pct and far_pct < 100:
            bad = fd.max(1) > np.percentile(d, far_pct)
            st["sky_from"] = f"distance > {far_pct:g}th percentile"
        else:
            bad = np.zeros(len(F), bool)
            st["sky_from"] = "none"
        st["sky_faces"] = int((keep & bad).sum())
        keep &= ~bad
    if min_part and keep.any():
        lab = _components(len(V), F[keep])
        flab = lab[F[keep][:, 0]]
        sizes = np.bincount(flab)
        small = sizes[flab] < min_part * keep.sum()
        idx = np.nonzero(keep)[0]
        keep[idx[small]] = False
        st["loose_faces"] = int(small.sum())
        st["parts_kept"] = int((sizes >= min_part * len(flab)).sum())
    out = compact(part, keep)
    st.update(faces_out=int(len(out["F"])), verts_out=int(len(out["V"])))
    return out, st


def sky_from_mask(part, mask, fov_x=None, fov_y=None):
    """Per-vertex sky flag from MoGe's mask PNG (white = valid): by projecting through the sidecar's FOV when known,
    else by the vertex UV (glTF: v down)."""
    m = np.asarray(mask)
    h, w = m.shape[:2]
    if fov_x:
        cam = origin_camera(fov_x, (w, h), fov_y)
        px, py, _ = project(part["V"], cam)
    elif part.get("uv") is not None:
        px, py = part["uv"][:, 0] * w, part["uv"][:, 1] * h
    else:
        return None
    x = np.clip(np.floor(np.nan_to_num(px)), 0, w - 1).astype(int)
    y = np.clip(np.floor(np.nan_to_num(py)), 0, h - 1).astype(int)
    return m[y, x] < 0.5


# --- splatting ----------------------------------------------------------------------------------------------------
def dense_points(part, colors):
    """Vertices + face centroids + edge midpoints (with colours): enough samples to splat a mesh without gaps."""
    V, F = part["V"], part["F"]
    P = [V, V[F].mean(1), (V[F[:, 0]] + V[F[:, 1]]) / 2, (V[F[:, 1]] + V[F[:, 2]]) / 2, (V[F[:, 2]] + V[F[:, 0]]) / 2]
    C = [colors, colors[F].mean(1), (colors[F[:, 0]] + colors[F[:, 1]]) / 2, (colors[F[:, 1]] + colors[F[:, 2]]) / 2,
         (colors[F[:, 2]] + colors[F[:, 0]]) / 2]
    return np.concatenate(P), np.concatenate(C)


def splat(P, C, cam, close=2):
    """Z-buffer splat of points (nearest wins) -> (rgb (h, w, 3), depth (h, w) with inf where empty, covered mask
    after a small closing (`close` px) that fills the gaps between samples, not real holes)."""
    from scipy.ndimage import binary_closing, distance_transform_edt
    w, h = cam["w"], cam["h"]
    px, py, depth = project(P, cam)
    ok = np.isfinite(px) & np.isfinite(py) & (depth > 1e-6)
    x, y = np.floor(px[ok]).astype(int), np.floor(py[ok]).astype(int)
    ins = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    x, y, z, c = x[ins], y[ins], depth[ok][ins], C[ok][ins]
    idx = y * w + x
    order = np.lexsort((z, idx))
    idx, z, c = idx[order], z[order], c[order]
    first = np.ones(len(idx), bool)
    first[1:] = idx[1:] != idx[:-1]
    zbuf = np.full(w * h, np.inf)
    rgb = np.full((w * h, 3), 0.5)
    zbuf[idx[first]] = z[first]
    rgb[idx[first]] = c[first]
    zbuf, rgb = zbuf.reshape(h, w), rgb.reshape(h, w, 3)
    hit = np.isfinite(zbuf)
    cov = binary_closing(hit, iterations=close, border_value=1) if close else hit
    cov |= hit
    if hit.any() and (cov & ~hit).any():
        _, (ri, ci) = distance_transform_edt(~hit, return_indices=True)
        fill = cov & ~hit
        rgb[fill] = rgb[ri[fill], ci[fill]]
        zbuf[fill] = zbuf[ri[fill], ci[fill]]
    return rgb, zbuf, cov


def align_scale(new_depth, old_depth):
    """Robust scale s with s * new ~ old on the pixels both see (median of the ratios, then one trimmed pass).
    -> (s, residual = median |s*new - old| / old, pixels used)."""
    ok = np.isfinite(new_depth) & np.isfinite(old_depth) & (new_depth > 0) & (old_depth > 0)
    if ok.sum() < 16:
        return None, None, int(ok.sum())
    r = old_depth[ok] / new_depth[ok]
    s = float(np.median(r))
    dev = np.abs(r / s - 1)
    keep = dev <= np.quantile(dev, 0.8)
    s = float(np.median(r[keep]))
    res = float(np.median(np.abs(s * new_depth[ok] - old_depth[ok]) / old_depth[ok]))
    return s, res, int(ok.sum())
