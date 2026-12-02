"""UV numbers without Blender (numpy only), shared by blender.py uv and its Blender script (issues #242, #220):
texel density (px per metre), stretch, UV islands, and the texels where two UV islands overlap.

Input everywhere: triangles as P (t,3,3) positions, U (t,3,2) UVs (UDIM: tile 1001 + floor(u) + 10 * floor(v)) and
TV (t,3) vertex ids of the corners.
Overlap (#220): each tile is rasterised at `res` x `res`; a texel belongs to a triangle when its CENTRE lies inside it,
so two islands that only touch never share a texel, and one that lies over another shares every texel of the
overlap. A bake writes such a texel twice and Deform Curves on Surface cannot bind there (it silently leaves the
curve where it was): the count must be 0.
"""
import numpy as np

EPS = 1e-7


def tile_of(U):
    """UDIM number of each triangle from its UV centroid."""
    c = np.asarray(U, np.float64).mean(1)
    return (1001 + np.floor(c[:, 0]) + 10 * np.floor(c[:, 1])).astype(np.int64)


def tri_metrics(P, U):
    """-> dict: a3 (3D area), a2 (UV area), s1 >= s2 (singular values of the 3D->UV map; NaN where degenerate),
    good (both areas non-zero), det (signed UV area x 2)."""
    P, U = np.asarray(P, np.float64), np.asarray(U, np.float64)
    e1, e2 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]
    nrm = np.cross(e1, e2)
    a3 = 0.5 * np.linalg.norm(nrm, axis=1)
    u1, u2 = U[:, 1] - U[:, 0], U[:, 2] - U[:, 0]
    det = u1[:, 0] * u2[:, 1] - u1[:, 1] * u2[:, 0]
    a2 = 0.5 * np.abs(det)
    x = e1 / np.maximum(np.linalg.norm(e1, axis=1, keepdims=True), 1e-300)
    n = nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-300)
    y = np.cross(n, x)
    Pm = np.stack([np.stack([np.einsum("ij,ij->i", e1, x), np.einsum("ij,ij->i", e1, y)], 1),
                   np.stack([np.einsum("ij,ij->i", e2, x), np.einsum("ij,ij->i", e2, y)], 1)], 2)
    Um = np.stack([u1, u2], 2)
    good = (a3 > 1e-12) & (a2 > 1e-14) & (np.abs(np.linalg.det(Pm)) > 1e-14)
    sv = np.full((len(P), 2), np.nan)
    if good.any():
        sv[good] = np.linalg.svd(Um[good] @ np.linalg.inv(Pm[good]), compute_uv=False)
    return {"a3": a3, "a2": a2, "s1": sv[:, 0], "s2": sv[:, 1], "good": good, "det": det}


def _wpercentile(x, w, q):
    o = np.argsort(x)
    cw = np.cumsum(w[o]) / w.sum()
    return float(x[o][min(len(o) - 1, int(np.searchsorted(cw, q)))])


def stats(P, U, res, groups=None):
    """Per group (name -> triangle mask; always "all"): triangles, area_m2, texel px/m (median, p05; `res` = pixels
    per tile side, a number or one per triangle), stretch = s1 / s2 (1 = conformal; p50, p95 and p99 weighted by 3D
    area), degenerate UV triangles, and the UV area of the group in tile units."""
    m = tri_metrics(P, U)
    res = np.broadcast_to(np.asarray(res, np.float64), m["a3"].shape)
    texel = np.sqrt(m["a2"] / np.maximum(m["a3"], 1e-300)) * res
    aniso = m["s1"] / np.maximum(m["s2"], 1e-300)
    out = {}
    for name, mask in [("all", np.ones(len(texel), bool))] + list((groups or {}).items()):
        mask = np.asarray(mask, bool)
        g = mask & m["good"]
        row = {"tris": int(mask.sum()), "degenerate_uv_tris": int((mask & ~m["good"]).sum()),
               "area_m2": round(float(m["a3"][mask].sum()), 4), "uv_area": round(float(m["a2"][mask].sum()), 5)}
        if g.any():
            w = m["a3"][g]
            row.update({"texel_px_m_median": round(float(np.median(texel[g])), 1),
                        "texel_px_m_p05": round(float(np.percentile(texel[g], 5)), 1),
                        "texel_px_m_median_areaw": round(_wpercentile(texel[g], w, 0.5), 1),
                        "stretch_p50": round(float(np.median(aniso[g])), 3),
                        "stretch_p95_areaw": round(_wpercentile(aniso[g], w, 0.95), 3),
                        "stretch_p99_areaw": round(_wpercentile(aniso[g], w, 0.99), 3)})
        out[name] = row
    return out


def _labels(n, pairs):
    lab = np.arange(n, dtype=np.int64)
    if not len(pairs):
        return lab
    u, v = pairs[:, 0], pairs[:, 1]
    while True:
        lu, lv = lab[u], lab[v]
        diff = lu != lv
        if not diff.any():
            return lab
        lo, hi = np.minimum(lu[diff], lv[diff]), np.maximum(lu[diff], lv[diff])
        np.minimum.at(lab, hi, lo)
        while True:
            nxt = lab[lab]
            if np.array_equal(nxt, lab):
                break
            lab = nxt


def islands(TV, U, decimals=6):
    """UV island id (0..k-1) of each triangle: triangles are joined when they share a mesh vertex AND its UV there
    (rounded to `decimals`). A seam splits the UV of its vertices, so charts come apart there."""
    TV = np.asarray(TV, np.int64)
    U = np.asarray(U, np.float64)
    t = len(TV)
    if not t:
        return np.zeros(0, np.int64)
    key = np.concatenate([TV.reshape(-1, 1).astype(np.float64), np.round(U.reshape(-1, 2), decimals)], 1)
    _, uvid = np.unique(key, axis=0, return_inverse=True)
    uvid = uvid.reshape(t, 3)
    n = int(uvid.max()) + 1
    lab = _labels(n, np.concatenate([uvid[:, [0, 1]], uvid[:, [1, 2]]]))
    _, isl = np.unique(lab[uvid[:, 0]], return_inverse=True)
    return isl.astype(np.int64)


def overlap(U, island, res=1024, max_pairs=10):
    """Texels (centre sampling) covered by triangles of two DIFFERENT islands, per UDIM tile.
    -> {"res", "overlap_px", "fold_px", "tris": triangles that lie on such a texel (bool mask), "fold_tris", "tiles":
    {"1001": {"covered_px", "overlap_px", "overlap_share", "fold_px", "fill", "pairs": [[island a, island b, px]]}}}.
    fold_px: texels whose centre lies strictly inside two triangles of the SAME island (the chart folds over itself).
    Triangles that span a tile border are rasterised in the tile of their centroid only (a packed island never spans
    one). The first triangle to reach a texel owns it; every later one from another island counts the texel once."""
    U = np.asarray(U, np.float64)
    island = np.asarray(island, np.int64)
    tiles = tile_of(U)
    flagged = np.zeros(len(U), bool)
    folded = np.zeros(len(U), bool)
    out = {"res": int(res), "overlap_px": 0, "fold_px": 0, "tiles": {}}
    for tile in np.unique(tiles):
        sel = np.nonzero(tiles == tile)[0]
        off = np.array([(tile - 1001) % 10, (tile - 1001) // 10], np.float64)
        owner = np.full((res, res), -1, np.int64)           # triangle id that owns the texel
        over = np.zeros((res, res), bool)
        fold = np.zeros((res, res), bool)
        pairs = {}
        X = (U[sel] - off) * res                            # pixel units; texel (i, j) has its centre at (i+.5, j+.5)
        lo = np.clip(np.ceil(X.min(1) - 0.5).astype(np.int64), 0, res - 1)
        hi = np.clip(np.floor(X.max(1) - 0.5).astype(np.int64), 0, res - 1)
        for k in np.nonzero((hi[:, 0] >= lo[:, 0]) & (hi[:, 1] >= lo[:, 1]))[0]:
            a, b, c = X[k]
            d = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if d == 0.0:
                continue
            xs = np.arange(lo[k, 0], hi[k, 0] + 1) + 0.5
            ys = np.arange(lo[k, 1], hi[k, 1] + 1) + 0.5
            px, py = np.meshgrid(xs, ys)
            w0 = ((b[0] - px) * (c[1] - py) - (b[1] - py) * (c[0] - px)) / d
            w1 = ((c[0] - px) * (a[1] - py) - (c[1] - py) * (a[0] - px)) / d
            inside = (w0 >= 0) & (w1 >= 0) & (w0 + w1 <= 1)
            if not inside.any():
                continue
            t = int(sel[k])
            sub_o = owner[lo[k, 1]:hi[k, 1] + 1, lo[k, 0]:hi[k, 0] + 1]
            sub_v = over[lo[k, 1]:hi[k, 1] + 1, lo[k, 0]:hi[k, 0] + 1]
            prev = sub_o[inside]
            same = (prev >= 0) & (island[np.maximum(prev, 0)] == island[t])
            clash = (prev >= 0) & ~same
            deep = (w0 > EPS) & (w1 > EPS) & (w0 + w1 < 1 - EPS)        # not on an edge shared with a neighbour
            if same.any():
                fhit = np.zeros_like(inside)
                fhit[inside] = same
                fhit &= deep
                if fhit.any():
                    sub_f = fold[lo[k, 1]:hi[k, 1] + 1, lo[k, 0]:hi[k, 0] + 1]
                    sub_f[fhit] = True
                    folded[t] = True
            if clash.any():
                flagged[t] = True
                flagged[np.unique(prev[clash])] = True
                hit = np.zeros_like(inside)
                hit[inside] = clash
                fresh = hit & ~sub_v                        # a texel counts once, for the pair that reached it first
                for other, n in zip(*np.unique(island[sub_o[fresh]], return_counts=True)):
                    key = (int(min(other, island[t])), int(max(other, island[t])))
                    pairs[key] = pairs.get(key, 0) + int(n)
                sub_v[hit] = True
            free = np.zeros_like(inside)
            free[inside] = prev < 0
            sub_o[free] = t
        covered, n_over, n_fold = int((owner >= 0).sum()), int(over.sum()), int(fold.sum())
        top = sorted(pairs.items(), key=lambda kv: -kv[1])[:max_pairs]
        out["tiles"][str(int(tile))] = {"covered_px": covered, "overlap_px": n_over,
                                        "overlap_share": round(n_over / covered, 5) if covered else 0.0,
                                        "fold_px": n_fold, "fill": round(covered / (res * res), 4),
                                        "pairs": [[a, b, n] for (a, b), n in top]}
        out["overlap_px"] += n_over
        out["fold_px"] += n_fold
    out["tris"] = flagged
    out["fold_tris"] = folded
    return out
