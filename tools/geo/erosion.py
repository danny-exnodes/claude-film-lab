"""Erosion filter for heightfields, in numpy (georef build --erosion).

Idea and algorithm description: Rune Skovbo Johansen (runevision), "Fast and Gorgeous Erosion Filter" (blog, 2026-03;
the author's own code is under the Mozilla Public License 2.0; earlier work: Clay John "Eroded Terrain Noise" 2018,
Felix Westin "Terrain Erosion Noise" 2023). This is a REWRITE from the blog's description, made for the lab's terrain
test (film3d-blender/terrain-test/erosion_filter.py) and ported here; no line of the original code was copied. Listed
in THIRD_PARTY.md because the idea comes from it.

Gullies (cos/sin "phacelle" stripes running down the slope, cells with random pivots blended with their neighbours),
normalised length, "straight gullies" (the sign of the sine), a fade target (-1 valley ... +1 peak) with a slope mask,
octaves that fade on the ridge/crease mask of the previous one, a constant "pretend" slope. Not done: ridge rounding,
water traces.
"""
import numpy as np
from scipy import ndimage as ndi


def hash01(i, j, s):
    h = (i.astype(np.int64) * 73856093) ^ (j.astype(np.int64) * 19349663) ^ int(s * 83492791 % (2 ** 31))
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h = (h ^ (h >> 16)) & 0xFFFFFFFF
    return (h & 0xFFFFFF).astype(np.float32) / 16777216.0


def ease_out(t):
    v = 1.0 - np.clip(t, 0, 1)
    return 1.0 - v * v


def pow_inv(t, p):
    return 1.0 - np.power(1.0 - np.clip(t, 0, 1), p)


def phacelle(X, Y, nx, ny, lam, cell, seed):
    """Stripe noise: weighted mean of cos/sin of the neighbouring cells; stripes across (nx, ny); (cos, sin)
    normalised (a length above 0.5 becomes 1)."""
    ci, cj = np.floor(X / cell), np.floor(Y / cell)
    C, S, W = np.zeros_like(X), np.zeros_like(X), np.zeros_like(X)
    k = 2 * np.pi / lam
    sig2 = (0.62 * cell) ** 2
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            i, j = ci + di, cj + dj
            px = (i + 0.15 + 0.7 * hash01(i, j, seed)) * cell
            py = (j + 0.15 + 0.7 * hash01(i, j, seed + 17)) * cell
            dx, dy = X - px, Y - py
            w = np.exp(-(dx * dx + dy * dy) / (2 * sig2))
            t = (dx * nx + dy * ny) * k
            C += w * np.cos(t)
            S += w * np.sin(t)
            W += w
    C /= W + 1e-12
    S /= W + 1e-12
    mag = np.sqrt(C * C + S * S) + 1e-6
    f = np.minimum(2.0, 1.0 / mag)
    return C * f, S * f


def px(metres, cell, lo=1):
    return max(lo, int(round(metres / cell)))


def erosion_delta(h, cell_m, amp0=7.0, lam0=150.0, octaves=3, gain=0.4, detail=1.0, slope_ref=0.30,
                  pretend_slope=1.6, seed=3, protect=None, sigma_dir_m=20.0):
    """h [m] on a square grid of cell_m, row 0 = north. -> (delta [m], ridge value [-1..1], first mask)."""
    n = h.shape[0]
    hs = ndi.gaussian_filter(h, max(sigma_dir_m / cell_m, 1.0))
    gy, gx = np.gradient(hs, cell_m)
    gy = -gy
    gm = np.hypot(gx, gy)
    ux, uy = gx / (gm + 1e-6), gy / (gm + 1e-6)
    base = ndi.gaussian_filter(ndi.minimum_filter(hs, size=px(300, cell_m, 3)), 40.0 / cell_m)
    hloc = ndi.gaussian_filter(ndi.maximum_filter(hs - base, size=px(260, cell_m, 3)), 30.0 / cell_m) + 8.0
    ft0 = np.clip(2.0 * (hs - base) / hloc - 1.0, -1, 1)
    xs = np.arange(n) * cell_m
    X, Y = np.meshgrid(xs, xs)
    Yw = -Y
    m = ease_out(gm / slope_ref)
    ftk, dirx, diry = ft0.copy(), ux * pretend_slope, uy * pretend_slope
    delta, ridge, mk = np.zeros_like(h), np.zeros_like(h), m
    for o in range(octaves):
        lam = lam0 / (2 ** o)
        amp = amp0 * (gain ** o)
        dl = np.hypot(dirx, diry) + 1e-6
        nx, ny = -diry / dl, dirx / dl
        c, s = phacelle(X, Yw, nx, ny, lam, 1.6 * lam, seed + 11 * o)
        faded = ftk + (c - ftk) * mk
        delta += amp * (faded - ft0)
        sg = -np.sign(s) * (4.0 * amp / lam)
        dirx = dirx + sg * nx * mk
        diry = diry + sg * ny * mk
        mk = pow_inv(mk, detail) * ease_out(np.abs(s) * 1.6)
        ftk = faded
        ridge = faded
    if protect is not None:
        delta = delta * protect
    return delta.astype(np.float32), ridge.astype(np.float32), m.astype(np.float32)


def protect_mask(plain_w=None, river=None):
    """1 where erosion may act; plains, paddies and the river bed are kept."""
    prot = 1.0
    if plain_w is not None:
        prot = 1.0 - np.clip(np.asarray(plain_w, np.float32) * 1.5, 0, 1)
    if river is not None:
        prot = prot * (1.0 - np.clip(ndi.gaussian_filter((np.asarray(river) > 127).astype(np.float32), 3) * 2, 0, 1))
    return prot
