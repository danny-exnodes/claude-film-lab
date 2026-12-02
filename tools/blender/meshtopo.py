"""Polygon-mesh numbers without Blender (numpy only), shared by blender.py retopo / uv and their Blender scripts
(issue #242): OBJ in/out for the external retopology CLIs, a topology report (manifold or not and why), edge density
by band along the body and by labelled region.

A mesh here is (V (n,3) float, faces: list of vertex-index lists, 3..k corners each). Nothing is welded or repaired:
the report says what the mesh is.
"""
import numpy as np


class ObjError(Exception):
    pass


# ------------------------------------------------------------------ OBJ (positions + faces only)
def read_obj(path):
    """-> (V (n,3) float64, faces [[i, ...], ...]). Only `v` and `f` lines are read (v/vt/vn corners: the v index;
    negative indices count from the end); a face with fewer than 3 distinct corners is dropped."""
    V, faces = [], []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("v "):
                    p = line.split()
                    V.append((float(p[1]), float(p[2]), float(p[3])))
                elif line.startswith("f "):
                    idx = []
                    for tok in line.split()[1:]:
                        i = int(tok.split("/")[0])
                        idx.append(i - 1 if i > 0 else len(V) + i)
                    if len(set(idx)) >= 3:
                        faces.append(idx)
    except (OSError, ValueError, IndexError) as e:
        raise ObjError(f"{path}: not a readable OBJ ({type(e).__name__}: {e})")
    if not V or not faces:
        raise ObjError(f"{path}: no vertices or no faces")
    V = np.asarray(V, np.float64)
    top = max(max(f) for f in faces)
    low = min(min(f) for f in faces)
    if top >= len(V) or low < 0:
        raise ObjError(f"{path}: a face points at vertex {top + 1 if top >= len(V) else low + 1} of {len(V)}")
    return V, faces


def write_obj(path, V, faces):
    """Positions and faces only, 6 significant decimals of a metre-scale model kept (%.9g)."""
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write("# film-lab meshtopo.write_obj\n")
        for x, y, z in np.asarray(V, np.float64):
            f.write(f"v {x:.9g} {y:.9g} {z:.9g}\n")
        for face in faces:
            f.write("f " + " ".join(str(int(i) + 1) for i in face) + "\n")


# ------------------------------------------------------------------ topology
def _labels(n, pairs):
    """Connected-component label (smallest member id) of n items joined by an (k,2) pair array."""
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


def corners(faces):
    """-> (corner vertex ids, next corner's vertex id, face id of each corner, face sizes)."""
    size = np.fromiter((len(f) for f in faces), np.int64, len(faces))
    cv = np.fromiter((i for f in faces for i in f), np.int64, int(size.sum()))
    start = np.concatenate([[0], np.cumsum(size)[:-1]])
    fid = np.repeat(np.arange(len(faces)), size)
    pos = np.arange(len(cv)) - start[fid]
    nxt = cv[start[fid] + (pos + 1) % size[fid]]
    return cv, nxt, fid, size


def edges(faces, n):
    """Unique undirected edges -> (E (k,2), faces per edge (k,), edge id of each corner (corner -> next corner))."""
    cv, nxt, _, _ = corners(faces)
    key = np.minimum(cv, nxt) * np.int64(n) + np.maximum(cv, nxt)
    uniq, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    return np.stack([uniq // n, uniq % n], 1), cnt, inv


def topo(V, faces):
    """The numbers the retopo report needs. manifold = closed 2-manifold: no boundary edge, no edge shared by more
    than two faces, no bow-tie vertex (its faces form more than one fan), no vertex without a face."""
    n = len(V)
    cv, nxt, fid, size = corners(faces)
    E, cnt, einv = edges(faces, n)
    nf = len(faces)
    # islands: faces joined through any shared edge
    order = np.argsort(einv, kind="stable")
    se, sf = einv[order], fid[order]
    same = se[1:] == se[:-1]
    flab = _labels(nf, np.stack([sf[:-1][same], sf[1:][same]], 1))
    isl, isl_n = np.unique(flab, return_counts=True)
    # bow-tie vertices: corners of one vertex joined when their faces share an edge at that vertex
    nc = len(cv)
    cid = np.arange(nc)
    start = np.concatenate([[0], np.cumsum(size)[:-1]])
    nxt_c = start[fid] + (cid - start[fid] + 1) % size[fid]
    # each corner c owns edge (c -> next): that edge touches vertex cv[c] at corner c and vertex nxt at corner nxt_c
    e_of, at_a, at_b = einv[order], cid[order], nxt_c[order]
    va, vb = cv[at_a], cv[at_b]
    pair = e_of[1:] == e_of[:-1]
    # two corners on the same edge: join the corners that sit on the same vertex
    a0, b0, a1, b1 = at_a[:-1][pair], at_b[:-1][pair], at_a[1:][pair], at_b[1:][pair]
    sv = va[:-1][pair] == va[1:][pair]
    j = np.concatenate([np.stack([a0, np.where(sv, a1, b1)], 1), np.stack([b0, np.where(sv, b1, a1)], 1)])
    clab = _labels(nc, j)
    fans = np.zeros(n, np.int64)
    uc = np.unique(clab)
    np.add.at(fans, cv[uc], 1)
    used = np.zeros(n, bool)
    used[cv] = True
    rep = {"verts": int(n), "faces": int(nf), "tris": int((size - 2).sum()), "quads": int((size == 4).sum()),
           "ngons": int((size > 4).sum()), "triangles": int((size == 3).sum()),
           "boundary_edges": int((cnt == 1).sum()), "overshared_edges": int((cnt > 2).sum()),
           "nonmanifold_verts": int((fans > 1).sum()), "loose_verts": int((~used).sum()),
           "islands": int(len(isl)), "largest_island_share": round(float(isl_n.max() / nf), 4) if nf else 0.0,
           "euler": int(used.sum() - len(E) + nf)}
    rep["manifold"] = bool(nf and rep["boundary_edges"] == 0 and rep["overshared_edges"] == 0
                           and rep["nonmanifold_verts"] == 0 and rep["loose_verts"] == 0)
    return rep


def valence(V, faces):
    """Share of interior vertices whose valence is not 4 (a quad mesh's irregular vertices) + the histogram."""
    n = len(V)
    E, cnt, _ = edges(faces, n)
    val = np.bincount(E.reshape(-1), minlength=n)
    onb = np.zeros(n, bool)
    onb[E[cnt == 1].reshape(-1)] = True
    v = val[(val > 0) & ~onb]
    return {"irregular_vert_share": round(float((v != 4).mean()), 4) if len(v) else None,
            "valence_hist": {str(k): int((v == k).sum()) for k in range(2, 9)}}


# ------------------------------------------------------------------ density
def _axis(V, axis):
    if axis in (0, 1, 2):
        return int(axis)
    if isinstance(axis, str) and axis.lower() in ("x", "y", "z"):
        return "xyz".index(axis.lower())
    return int(np.argmax(np.ptp(np.asarray(V, np.float64), axis=0)))      # "auto": the longest side


def density_bands(V, faces, bands=10, axis="auto"):
    """Edge length and face share in `bands` equal slices along `axis` (auto = the longest side): where the mesh is
    dense. -> {"axis", "bands": [{"lo", "hi", "faces", "face_share", "edge_median", "area"}], "edge_median",
    "densest_vs_median": the smallest band median / the overall median (< 1 = that band is denser)}."""
    V = np.asarray(V, np.float64)
    ax = _axis(V, axis)
    E, _, _ = edges(faces, len(V))
    el = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
    em = (V[E[:, 0], ax] + V[E[:, 1], ax]) / 2
    cv, _, fid, size = corners(faces)
    fc = np.bincount(fid, weights=V[cv, ax], minlength=len(faces)) / size
    lo, hi = float(V[:, ax].min()), float(V[:, ax].max())
    cuts = np.linspace(lo, hi, bands + 1)
    eb = np.clip(np.searchsorted(cuts, em, side="right") - 1, 0, bands - 1)
    fb = np.clip(np.searchsorted(cuts, fc, side="right") - 1, 0, bands - 1)
    out = []
    for b in range(bands):
        m = eb == b
        out.append({"lo": round(float(cuts[b]), 5), "hi": round(float(cuts[b + 1]), 5), "faces": int((fb == b).sum()),
                    "face_share": round(float((fb == b).mean()), 4) if len(fb) else 0.0,
                    "edge_median": round(float(np.median(el[m])), 6) if m.any() else None})
    med = float(np.median(el)) if len(el) else 0.0
    meds = [b["edge_median"] for b in out if b["edge_median"]]
    return {"axis": "xyz"[ax], "bands": out, "edge_median": round(med, 6),
            "densest_vs_median": round(min(meds) / med, 3) if meds and med else None}


def density_regions(V, faces, vert_label, names):
    """Edge length and face share per labelled region (a face/edge belongs to the label most of its corners carry;
    ties to the higher id, like mesh-regions' sheets)."""
    V = np.asarray(V, np.float64)
    lab = np.asarray(vert_label, np.int64)
    E, _, _ = edges(faces, len(V))
    el = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
    elab = np.maximum(lab[E[:, 0]], lab[E[:, 1]])
    flab = np.array([np.bincount(lab[f]).argmax() if len(f) else 0 for f in faces], np.int64)
    med = float(np.median(el)) if len(el) else 0.0
    out = {}
    for i, name in enumerate(names):
        m = elab == i
        nfa = int((flab == i).sum())
        if not m.any() and not nfa:
            continue
        em = float(np.median(el[m])) if m.any() else None
        out[str(name)] = {"faces": nfa, "face_share": round(nfa / max(1, len(faces)), 4),
                          "edge_median": round(em, 6) if em else None,
                          "vs_median": round(em / med, 3) if em and med else None}
    return out


def load_zones(path):
    """The zones of a zones.json (as blender.py mesh-regions: {"zones": [{"name", "box": {"x|y|z": [lo, hi]}} |
    {"name", "near": [x, y, z, r]}]}) for in_zones; ValueError when it holds none."""
    import json
    with open(path, encoding="utf-8") as f:
        spec = json.load(f)
    zones = spec.get("zones") if isinstance(spec, dict) else None
    if not isinstance(zones, list) or not zones:
        raise ValueError(f"{path}: needs a non-empty 'zones' list")
    for z in zones:
        if not isinstance(z, dict) or (z.get("box") is None) == (z.get("near") is None):
            raise ValueError(f"{path}: every zone needs exactly one of box or near")
    return zones


def in_zones(P, zones):
    """Bool per point: inside any zone (box: per-axis [lo, hi]; near: within r of a point). Blender axes."""
    P = np.asarray(P, np.float64).reshape(-1, 3)
    hit = np.zeros(len(P), bool)
    for z in zones or []:
        if z.get("box") is not None:
            m = np.ones(len(P), bool)
            for ax, (lo, hi) in z["box"].items():
                c = P[:, "xyz".index(ax)]
                m &= (c >= float(lo)) & (c <= float(hi))
        else:
            x, y, zz, r = (float(v) for v in z["near"])
            m = np.linalg.norm(P - (x, y, zz), axis=1) <= r
        hit |= m
    return hit


def nearest_labels(P, LV, LL, chunk=4096):
    """Label of the nearest labelled vertex for every point (scipy cKDTree when there, else brute force in chunks)."""
    P, LV = np.asarray(P, np.float64), np.asarray(LV, np.float64)
    try:
        from scipy.spatial import cKDTree
        return np.asarray(LL)[cKDTree(LV).query(P)[1]]
    except ImportError:
        pass
    try:                                    # inside Blender (its Python has no scipy)
        from mathutils import kdtree
    except ImportError:
        kdtree = None
    if kdtree is not None:
        kd = kdtree.KDTree(len(LV))
        for i, p in enumerate(LV):
            kd.insert(p, i)
        kd.balance()
        return np.asarray(LL)[np.fromiter((kd.find(p)[1] for p in P), np.int64, len(P))]
    else:
        out = np.empty(len(P), np.int64)
        chunk = max(1, min(chunk, int(2e7 // max(1, len(LV)))))
        for s in range(0, len(P), chunk):
            d = ((P[s:s + chunk, None, :] - LV[None]) ** 2).sum(-1)
            out[s:s + chunk] = np.argmin(d, 1)
        return np.asarray(LL)[out]
