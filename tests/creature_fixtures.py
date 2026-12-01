"""Synthetic creatures for the phôi tests (issue #97): closed, subdivided boxes welded into one mesh per part, in
Blender axes (Z up, front -Y), metres. No Blender, no files unless asked."""
import numpy as np


def grid_box(lo, hi, n=4):
    """A closed box from lo to hi with n x n quads (2n^2 triangles) per face, welded, outward winding. -> (V, F)."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    t = np.linspace(0.0, 1.0, n + 1)
    Vs, Fs, base = [], [], 0
    for axis in range(3):
        for side in (0, 1):
            a, b = [k for k in range(3) if k != axis]
            uu, vv = np.meshgrid(t, t, indexing="ij")
            P = np.zeros((n + 1, n + 1, 3))
            P[..., axis] = hi[axis] if side else lo[axis]
            P[..., a] = lo[a] + uu * (hi[a] - lo[a])
            P[..., b] = lo[b] + vv * (hi[b] - lo[b])
            idx = np.arange((n + 1) ** 2).reshape(n + 1, n + 1) + base
            q = np.stack([idx[:-1, :-1], idx[1:, :-1], idx[1:, 1:], idx[:-1, 1:]], -1).reshape(-1, 4)
            tri = np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])
            normal_sign = 1 if side else -1
            if (axis == 1) ^ (normal_sign < 0):         # a x b points along +axis except for axis 1
                tri = tri[:, ::-1]
            Vs.append(P.reshape(-1, 3))
            Fs.append(tri)
            base += (n + 1) ** 2
    V = np.concatenate(Vs)
    F = np.concatenate(Fs)
    key = np.round(V, 9)
    Vu, inv = np.unique(key, axis=0, return_inverse=True)
    return Vu, inv.reshape(-1)[F]


def join(parts):
    Vs, Fs, base = [], [], 0
    for V, F in parts:
        Vs.append(V)
        Fs.append(F + base)
        base += len(V)
    return np.concatenate(Vs), np.concatenate(Fs)


def quadruped(hair=True, tail=True, debris=False, n=6):
    """Body 0.5 x 2 x 0.4 m (y from -1 front to +1), head in front, four legs to the ground, optional hair rods on the
    back (3 rows of 3, 0.03 m thick, 0.35 m long), a tail rod, a loose debris box."""
    parts = [grid_box((-0.25, -1.0, 0.6), (0.25, 1.0, 1.0), n),
             grid_box((-0.15, -1.35, 0.85), (0.15, -0.95, 1.15), n)]
    for x in (-0.17, 0.17):
        for y in (-0.75, 0.75):
            parts.append(grid_box((x - 0.06, y - 0.06, 0.0), (x + 0.06, y + 0.06, 0.62), n))
    if hair:
        for y in (-0.6, -0.4, -0.2):
            for x in (-0.12, 0.0, 0.12):
                parts.append(grid_box((x - 0.015, y - 0.015, 0.98), (x + 0.015, y + 0.015, 1.35), n))
    if tail:
        parts.append(grid_box((-0.015, 0.98, 0.78), (0.015, 1.5, 0.81), n))
    if debris:
        parts.append(grid_box((1.5, 1.5, 1.5), (1.52, 1.52, 1.52), 1))
    return join(parts)
