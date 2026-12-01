"""Equirect <-> perspective projections for env.py pano (numpy + scipy; no py360convert, no cv2).

Adapted from the lab's own trial scripts (projects/.../film3d-blender/env360/pano_tools.py, 2026-11-27).
Convention = MoGe panorama (comfy/ldm/moge/panorama.py): u in [0,1] left -> right, v in [0,1] top -> bottom,
  theta = (1 - u) * 2 pi, phi = v * pi, dir = (sin phi cos theta, sin phi sin theta, cos phi)   (Z up)
The image centre u = .5 looks at -X, right of it is +Y. A view is (yaw, pitch) in degrees: yaw 0 = the centre of the
equirect, yaw > 0 = to the right (+u), pitch > 0 = up; fov_x = horizontal field of view of the perspective view.
"""
import math

import numpy as np
from scipy.ndimage import map_coordinates


def uv_to_dir(u, v):
    th = (1 - u) * 2 * np.pi
    ph = v * np.pi
    return np.stack([np.sin(ph) * np.cos(th), np.sin(ph) * np.sin(th), np.cos(ph)], -1).astype(np.float64)


def dir_to_uv(d):
    d = d / np.linalg.norm(d, axis=-1, keepdims=True)
    ph = np.arccos(np.clip(d[..., 2], -1, 1))
    th = np.arctan2(d[..., 1], d[..., 0]) % (2 * np.pi)
    return (1 - th / (2 * np.pi)) % 1.0, ph / np.pi


def view_basis(yaw, pitch):
    """(forward, right, up) unit vectors of a view."""
    f = uv_to_dir(np.float64(0.5 + yaw / 360.0), np.float64(0.5 - pitch / 180.0))
    z = np.array([0, 0, 1.0])
    r = np.cross(f, z)
    if np.linalg.norm(r) < 1e-6:                                 # looking at a pole
        r = uv_to_dir(np.float64(0.5 + yaw / 360.0 + 0.25), np.float64(0.5))
    r = r / np.linalg.norm(r)
    u = np.cross(r, f)
    return f, r, u


def view_rays(yaw, pitch, fov_x, w, h):
    """(h, w, 3) unit ray directions of a perspective view."""
    f, r, u = view_basis(yaw, pitch)
    t = math.tan(math.radians(fov_x) / 2)
    xs = ((np.arange(w) + 0.5) / w * 2 - 1) * t
    ys = (1 - (np.arange(h) + 0.5) / h * 2) * t * h / w
    X, Y = np.meshgrid(xs, ys)
    d = f[None, None] + X[..., None] * r[None, None] + Y[..., None] * u[None, None]
    return d / np.linalg.norm(d, axis=-1, keepdims=True)


def sample_equirect(eq, u, v, order=1):
    """eq (H, W[, C]) float; u, v arrays in [0, 1] -> samples (u wraps around)."""
    H, W = eq.shape[:2]
    x = u * W - 0.5
    y = np.clip(v * H - 0.5, 0, H - 1)
    if eq.ndim == 2:
        return map_coordinates(eq, [y, x], order=order, mode="grid-wrap")
    return np.stack([map_coordinates(eq[..., c], [y, x], order=order, mode="grid-wrap")
                     for c in range(eq.shape[2])], -1)


def persp_from_equirect(eq, yaw, pitch, fov_x, w, h, order=1):
    u, v = dir_to_uv(view_rays(yaw, pitch, fov_x, w, h))
    return sample_equirect(eq, u, v, order)


def equirect_from_persp(img, yaw, pitch, fov_x, W, H, feather=0.08):
    """Paint a perspective image (h, w, C) into an (H, W) equirect. -> (colour (H, W, C), weight (H, W) in 0..1,
    1 inside, falling to 0 over `feather` of the half-width at the view's border, 0 outside)."""
    h, w = img.shape[:2]
    u, v = np.meshgrid((np.arange(W) + 0.5) / W, (np.arange(H) + 0.5) / H)
    d = uv_to_dir(u, v)
    f, r, up = view_basis(yaw, pitch)
    z = d @ f
    t = math.tan(math.radians(fov_x) / 2)
    with np.errstate(divide="ignore", invalid="ignore"):
        nx = (d @ r) / z / t
        ny = (d @ up) / z / (t * h / w)
    inside = (z > 1e-6) & (np.abs(nx) < 1) & (np.abs(ny) < 1)
    px = np.where(inside, (nx * 0.5 + 0.5) * w - 0.5, 0)
    py = np.where(inside, (0.5 - ny * 0.5) * h - 0.5, 0)
    col = np.stack([map_coordinates(img[..., c], [py, px], order=1, mode="nearest") for c in range(img.shape[2])], -1)
    edge = np.minimum(1 - np.abs(nx), 1 - np.abs(ny))
    wgt = np.where(inside, np.clip(edge / feather, 0, 1) if feather else 1.0, 0.0)
    return col, wgt


def coverage(yaw, pitch, fov_x, w, h, W, H):
    """Share of the sphere a view covers (equirect pixels weighted by their solid angle)."""
    _, wgt = equirect_from_persp(np.zeros((h, w, 1)), yaw, pitch, fov_x, W, H, feather=0)
    rows = np.sin((np.arange(H) + 0.5) / H * np.pi)[:, None]
    return float(((wgt > 0) * rows).sum() / (rows.sum() * W))


def view_plan(n=6, caps=False, fov=90.0):
    """[(name, yaw, pitch, fov)]: n views around the horizon (360/n degree steps, the source at yaw 0 first) + the
    zenith and nadir with caps."""
    out = [(f"v{i:02d}", round(i * 360.0 / n, 3) if i <= n // 2 else round(i * 360.0 / n - 360, 3), 0.0, fov)
           for i in range(n)]
    order = [0] + [k for j in range(1, n // 2 + 1) for k in (j, n - j) if k < n]
    seen, plan = set(), []
    for k in order:
        if k not in seen:
            seen.add(k)
            plan.append(out[k])
    if caps:
        plan += [("up", 0.0, 89.9, fov), ("down", 0.0, -89.9, fov)]
    return plan


def seam_report(eq):
    """eq (H, W, 3) uint8 or float. Left/right wrap discontinuity vs the typical column step, and polar row spread."""
    a = eq.astype(np.float64)
    if a.max() > 1.5:
        a = a / 255.0
    step = float(np.abs(a[:, 1:] - a[:, :-1]).mean())
    wrap = float(np.abs(a[:, 0] - a[:, -1]).mean())
    return {"mean_col_step": round(step, 5), "wrap_step": round(wrap, 5),
            "wrap_over_step": round(wrap / max(step, 1e-6), 3),
            "row_std_top": round(float(a[:4].std(axis=1).mean()), 5),
            "row_std_bottom": round(float(a[-4:].std(axis=1).mean()), 5)}


def to_u8(a):
    return np.clip(a * 255 + 0.5, 0, 255).astype(np.uint8)
