"""bench-v2 terrain and scatter points (issue #127): numpy only, no bpy, so the same arrays are made inside Blender
(tools/blender/bench/scene_bpy.py) and in the tests. Randomness is a counter-based hash (splitmix64 on uint64), not a
numpy Generator: the points depend only on (seed, kind, index), on any numpy version.

    X, Y, Z = grid(cfg)                       # the terrain heightfield the builder turns into a mesh
    pts = scatter(cfg, "grass", (X, Y, Z))    # {"pos": (n, 3), "rot_z": (n,), "scale": (n,), "tint_rand": (n,)}
"""
import math

import numpy as np

try:
    from . import benchspec as bs          # package import (tests)
except ImportError:                         # loaded by path (Blender)
    import importlib.util as _ilu
    import os as _os
    import sys as _sys
    _p = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "benchspec.py")
    bs = _sys.modules.get("film_bench_benchspec")
    if bs is None:
        _sp = _ilu.spec_from_file_location("film_bench_benchspec", _p)
        bs = _ilu.module_from_spec(_sp)
        _sys.modules[_sp.name] = bs
        _sp.loader.exec_module(bs)

KIND_SALT = {"pines": 101, "grass": 202, "stones": 303, "terrain": 404}
DRY_M = 0.25                                # points stand at least this high above the water


def splitmix(x):
    """splitmix64 of a uint64 array (wrapping arithmetic) -> uint64 array."""
    with np.errstate(over="ignore"):
        z = (np.asarray(x, dtype=np.uint64) + np.uint64(0x9E3779B97F4A7C15))
        z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        return z ^ (z >> np.uint64(31))


def uniform(seed, salt, index, channel):
    """Uniform floats in [0, 1) for integer `index` (array), one stream per (seed, salt, channel)."""
    with np.errstate(over="ignore"):
        base = splitmix(np.uint64(seed) * np.uint64(1000003) + np.uint64(salt) * np.uint64(7919)
                        + np.uint64(channel) * np.uint64(104729))
        h = splitmix(np.asarray(index, dtype=np.uint64) ^ base)
    return (h >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def _lattice(ix, iy, seed):
    with np.errstate(over="ignore"):
        k = (ix.astype(np.int64).astype(np.uint64) * np.uint64(73856093)) ^ \
            (iy.astype(np.int64).astype(np.uint64) * np.uint64(19349663))
    return uniform(seed, KIND_SALT["terrain"], k, 0)


def noise2(x, y, seed):
    """Value noise 0..1 with smoothstep interpolation."""
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    x0, y0 = np.floor(x), np.floor(y)
    fx, fy = x - x0, y - y0
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a = _lattice(x0, y0, seed)
    b = _lattice(x0 + 1, y0, seed)
    c = _lattice(x0, y0 + 1, seed)
    d = _lattice(x0 + 1, y0 + 1, seed)
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def fbm(x, y, seed, octaves=4):
    total, amp, norm, f = 0.0, 1.0, 0.0, 1.0
    for o in range(octaves):
        total = total + amp * noise2(x * f + 17.3 * o, y * f - 9.1 * o, seed + 31 * o)
        norm += amp
        amp *= 0.5
        f *= 2.02
    return total / norm


def smoothstep(a, b, x):
    k = np.clip((np.asarray(x, dtype=np.float64) - a) / (b - a), 0.0, 1.0)
    return k * k * (3 - 2 * k)


def river_x(y):
    y = np.asarray(y, dtype=np.float64)
    return 18.0 * np.sin(y / 85.0) + 6.0 * np.sin(y / 37.0 + 1.3)


def bank_distance(x, y):
    return np.abs(np.asarray(x, dtype=np.float64) - river_x(y))


def height(x, y, seed):
    """Terrain height: a river bed (-1.5 m) between soft banks, valley walls rising ~70 m at 300 m from the river,
    big noise (upward only) on the slopes and fine noise on the banks."""
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    d = bank_distance(x, y)
    base = -1.5 + 2.5 * smoothstep(8.0, 20.0, d) + 0.0009 * np.maximum(d - 20.0, 0.0) ** 2
    big = fbm(x / 70.0, y / 70.0, seed, 4) * 14.0 * smoothstep(15.0, 60.0, d)     # only up: no ponds on the slopes
    fine = (fbm(x / 8.0, y / 8.0, seed + 5, 2) - 0.5) * 0.8 * smoothstep(9.0, 14.0, d)
    return base + big + fine


def grid(cfg):
    """(xs, ys, Z) of the terrain heightfield: terrain_res columns across, rows in proportion along Y."""
    x0, x1 = bs.TERRAIN["x"]
    y0, y1 = bs.TERRAIN["y"]
    nx = int(cfg["terrain_res"])
    ny = max(8, int(round(nx * (y1 - y0) / (x1 - x0))))
    xs = np.linspace(x0, x1, nx)
    ys = np.linspace(y0, y1, ny)
    X, Y = np.meshgrid(xs, ys)
    return xs, ys, height(X, Y, cfg["seed"])


def sample_grid(g, x, y):
    """Bilinear height of the heightfield `g` = (xs, ys, Z) at points (x, y): the points sit on the mesh."""
    xs, ys, Z = g
    fx = np.clip((np.asarray(x) - xs[0]) / (xs[-1] - xs[0]) * (len(xs) - 1), 0, len(xs) - 1.000001)
    fy = np.clip((np.asarray(y) - ys[0]) / (ys[-1] - ys[0]) * (len(ys) - 1), 0, len(ys) - 1.000001)
    i, j = np.floor(fx).astype(np.int64), np.floor(fy).astype(np.int64)
    u, v = fx - i, fy - j
    z00, z10, z01, z11 = Z[j, i], Z[j, i + 1], Z[j + 1, i], Z[j + 1, i + 1]
    return (z00 * (1 - u) + z10 * u) * (1 - v) + (z01 * (1 - u) + z11 * u) * v


def _weight(kind, d, y):
    """Acceptance weight 0..1 of a candidate (denser near the river and the camera for grass and stones)."""
    if kind == "grass":
        return 0.25 + 0.75 * (1.0 - smoothstep(11.0, 140.0, d)) * (1.0 - 0.6 * smoothstep(0.0, 260.0, y))
    if kind == "stones":
        return 0.2 + 0.8 * (1.0 - smoothstep(7.0, 70.0, d))
    return 0.55 + 0.45 * smoothstep(24.0, 120.0, d)


def scatter(cfg, kind, g=None):
    """The exact count of points of `kind` (cfg["counts"][kind]) in its band, above the water, by rejection sampling
    with hashed candidates (in the band, above the water + DRY_M): candidate i is accepted or not on its own,
    the first `count` accepted are kept.
    -> {"pos": (n, 3) float64, "rot_z": (n,), "scale": (n,), "tint_rand": (n,)}."""
    n = int(cfg["counts"][kind])
    sp = bs.SCATTER[kind]
    seed, salt = cfg["seed"], KIND_SALT[kind]
    if n <= 0:
        z = np.zeros(0)
        return {"pos": np.zeros((0, 3)), "rot_z": z, "scale": z, "tint_rand": z}
    if g is None:
        g = grid(cfg)
    d0, d1 = sp["d"]
    y0, y1 = sp["y"]
    xs, ys = [], []
    got, start, batch = 0, 0, max(4096, n * 3)
    while got < n:
        idx = np.arange(start, start + batch, dtype=np.uint64)
        y = y0 + (y1 - y0) * uniform(seed, salt, idx, 1)
        side = np.where(uniform(seed, salt, idx, 2) < 0.5, -1.0, 1.0)
        d = d0 + (d1 - d0) * uniform(seed, salt, idx, 3)
        x = river_x(y) + side * d
        x0, x1 = bs.TERRAIN["x"]
        ok = (x > x0 + 1) & (x < x1 - 1) & (uniform(seed, salt, idx, 4) < _weight(kind, d, y))
        ok &= sample_grid(g, x, y) > bs.TERRAIN["water_z"] + DRY_M      # nothing grows under the water
        xs.append(x[ok])
        ys.append(y[ok])
        got += int(ok.sum())
        start += batch
        if start > 400 * max(n, 1000):
            raise RuntimeError(f"scatter {kind}: band too small for {n} points")
    x = np.concatenate(xs)[:n]
    y = np.concatenate(ys)[:n]
    z = sample_grid(g, x, y)
    k = np.arange(n, dtype=np.uint64)
    s0, s1 = sp["scale"]
    return {"pos": np.stack([x, y, z], axis=1),
            "rot_z": 2.0 * math.pi * uniform(seed, salt, k, 5),
            "scale": s0 + (s1 - s0) * uniform(seed, salt, k, 6) ** 1.5,
            "tint_rand": uniform(seed, salt, k, 7)}


def digest(arrays):
    """sha256 (hex, 16) of float arrays rounded to 1e-4 (stable across platforms' last-bit differences)."""
    import hashlib
    h = hashlib.sha256()
    for a in arrays:
        q = np.round(np.asarray(a, dtype=np.float64) * 1e4).astype(np.int64)
        h.update(str(q.shape).encode())
        h.update(q.tobytes())
    return h.hexdigest()[:16]
