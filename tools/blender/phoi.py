"""Phôi là chính (issue #97): the numpy core of blender.py mesh-regions and auto-rig. The Hunyuan3D blank keeps 100 % of
its detail: nothing here moves a vertex; it only measures, labels and weights them.

Coordinates: Blender axes (Z up, the concept's front looks along -Y), the mesh's own units (metres). from_gltf() turns a
GLB's Y-up positions into these; the Blender scripts (autorig.py, meshclean.py) read the same numbers.

- Regions: voxelize_solid() (surface samples -> closing -> fill holes), core_distance() (morphological OPENING of the
  solid by a ball of `radius`, two Euclidean distance transforms; d(v) = distance from a vertex to the opened "core
  body", ~0 on the body, large on hair, mane, beard, horns, tail tufts), regions() (thin = d > thin, split by zones),
  clumps() (connected pieces of a region, cut by k-means on their root points), guess_landmarks().
- Rig: catmull()/resample() spine curves, seg_param(), b3() cubic B-spline kernel, the Weights collector (finalize =
  top-k influences, normalised, never an unweighted vertex), build_rig_plan() (spine B-spline, head/jaw masks, limbs
  with IK, tail, spring chains for the hair clumps), check_plan(), validate_landmarks(), landmarks_from_bones()
  (a UniRig skeleton -> landmarks).
- Motion maths: spring_follow() (damped spring lag of a chain), edge_stretch() ("rách" = torn edges), bend_angles().

numpy everywhere; scipy (ndimage, spatial) only in voxelize_solid/core_distance/nearest (the CPU side of blender.py).
Blender's Python has numpy but no scipy: autorig.py imports only spring_follow/edge_stretch/bend_angles from here.
Adapted from the lab owner's trial scripts than-long-p1/{p1_01_prep,p1_rig,p1_rigtools,p1_motion}.py (projects/
son-hai-kinh/.../film3d-blender/, the lab's own code): the Thần p1 rules (V_OPEN 2 cm, R_OPEN 7.5 cm, thin > 3.5 cm,
B-spline spine, leg masks, lag chains), generalised from that creature's hard-coded layout to rig.json landmarks.
"""
import importlib.util
import json
import math
import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
_MC = None
RIG_VERSION = 1


def _mc():
    """tools/blender/meshcheck.py (components, weld, read_glb), loaded by path once."""
    global _MC
    if _MC is None:
        sp = importlib.util.spec_from_file_location("film_phoi_meshcheck", os.path.join(HERE, "meshcheck.py"))
        _MC = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(_MC)
    return _MC


# ------------------------------------------------------------------ axes, topology
def from_gltf(V):
    """glTF (Y up, front +Z) -> Blender (Z up, front -Y): (x, y, z) -> (x, -z, y)."""
    V = np.asarray(V, np.float64)
    return np.stack([V[:, 0], -V[:, 2], V[:, 1]], 1)


def to_gltf(V):
    V = np.asarray(V, np.float64)
    return np.stack([V[:, 0], V[:, 2], -V[:, 1]], 1)


def edges_of(F):
    """Unique undirected edges (k, 2) of a triangle list."""
    F = np.asarray(F, np.int64)
    E = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
    return np.unique(E, axis=0)


def islands(F, n):
    """Loose-part label (smallest vertex id of its part) of each of n vertices."""
    return _mc().components(n, edges_of(F) if len(F) else np.zeros((0, 2), np.int64))


def keep_islands(V, F, share):
    """The meshprep/meshclean rule: the largest part is always kept, the others when they have at least `share` of the
    vertices. -> (kept vertex mask, number of dropped parts, dropped vertices)."""
    n = len(V)
    lab = islands(F, n)
    used = np.zeros(n, bool)
    used[np.asarray(F).reshape(-1)] = True
    ids, cnt = np.unique(lab[used], return_counts=True)
    if not len(ids):
        return used, 0, 0
    keep_ids = ids[(cnt >= share * used.sum()) | (cnt == cnt.max())]
    keep = used & np.isin(lab, keep_ids)
    return keep, int(len(ids) - len(keep_ids)), int(used.sum() - keep.sum())


def load_mesh(path):
    """A GLB as (V Blender axes, F) welded by exact position (glTF splits vertices at seams). GlbError when unreadable."""
    mc = _mc()
    V, F, info = mc.read_glb(path)
    V, F = mc.weld(V, F)
    deg = (F[:, 0] == F[:, 1]) | (F[:, 1] == F[:, 2]) | (F[:, 0] == F[:, 2])
    return from_gltf(V), F[~deg], info


# ------------------------------------------------------------------ solid, core, distance
def surface_points(V, F, step, chunk=200000):
    """Points on every triangle at most `step` apart (the vertices included): what a voxel grid rasterises."""
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    out = [V]
    for s in range(0, len(F), chunk):
        T = F[s:s + chunk]
        A, B, C = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
        L = np.max(np.stack([np.linalg.norm(B - A, axis=1), np.linalg.norm(C - B, axis=1),
                             np.linalg.norm(A - C, axis=1)]), axis=0)
        k = np.clip(np.ceil(L / step), 1, 64).astype(int)
        for kk in np.unique(k):
            sel = k == kk
            a, b = np.meshgrid(np.arange(kk + 1), np.arange(kk + 1), indexing="ij")
            m = (a + b) <= kk
            u, v = (a[m] / kk)[None, :, None], (b[m] / kk)[None, :, None]
            P = A[sel][:, None] * (1 - u - v) + B[sel][:, None] * u + C[sel][:, None] * v
            out.append(P.reshape(-1, 3))
    return np.concatenate(out)


def grid_for(V, voxel, pad, max_voxels):
    lo = np.asarray(V, np.float64).min(0) - pad * voxel
    hi = np.asarray(V, np.float64).max(0) + pad * voxel
    shape = tuple(int(x) for x in np.ceil((hi - lo) / voxel) + 1)
    total = int(np.prod(shape, dtype=np.int64))
    if total > max_voxels:
        raise ValueError(f"voxel grid {shape[0]}x{shape[1]}x{shape[2]} = {total / 1e6:.0f} M voxels > "
                         f"{max_voxels / 1e6:.0f} M: give a bigger --voxel")
    return lo, shape


def voxelize_solid(V, F, voxel, pad=3, max_voxels=80e6):
    """-> (solid bool grid, origin, shell voxel count): the surface rasterised (samples <= voxel/2 apart), closed by
    one voxel, interior filled. A Hunyuan surface-net soup encloses its volume even where it is non-manifold."""
    from scipy import ndimage
    lo, shape = grid_for(V, voxel, pad, max_voxels)
    P = surface_points(V, F, voxel / 2.0)
    idx = np.clip(np.floor((P - lo) / voxel).astype(np.int64), 0, np.array(shape) - 1)
    grid = np.zeros(shape, bool)
    grid[idx[:, 0], idx[:, 1], idx[:, 2]] = True
    shell = int(grid.sum())
    st = ndimage.generate_binary_structure(3, 1)
    solid = ndimage.binary_fill_holes(ndimage.binary_closing(grid, structure=st, iterations=1))
    return solid | grid, lo, shell


def auto_voxel(V, radius):
    dims = np.ptp(np.asarray(V, np.float64), axis=0)
    return float(max(float(dims.max()) / 400.0, radius / 4.0, 1e-6))


def core_distance(V, F, voxel="auto", radius=0.075, max_voxels=80e6, want_root=True):
    """d (per vertex, mesh units) = distance from the vertex to the core body (the solid opened by a ball of `radius`):
    ~0 on the body surface, the length out along hair, beard, horns and tufts. root (n,3) = the nearest core point of
    each vertex (the vertex itself on the body). -> (d, root, info). ValueError when the grid would be too big."""
    from scipy import ndimage
    import time
    t0 = time.time()
    V = np.asarray(V, np.float64)
    if radius <= 0:
        raise ValueError("--radius must be > 0")
    vox = auto_voxel(V, radius) if voxel in (None, "auto") else float(voxel)
    if vox <= 0:
        raise ValueError("--voxel must be > 0")
    pad = int(math.ceil(radius / vox)) + 3
    solid, lo, shell = voxelize_solid(V, F, vox, pad, max_voxels)
    edt_in = ndimage.distance_transform_edt(solid) * vox
    eroded = edt_in > radius
    del edt_in
    notes = []
    if not eroded.any():
        notes.append(f"radius {radius:g} is thicker than the whole body: no core left, every vertex is body")
        opened = solid
    else:
        opened = (ndimage.distance_transform_edt(~eroded) * vox) <= radius + 0.5 * vox
        opened &= solid
    del eroded
    dist = ndimage.distance_transform_edt(~opened) * vox
    coords = ((V - lo) / vox - 0.5).T
    d = ndimage.map_coordinates(dist, coords, order=1, mode="nearest")
    d = np.maximum(d - 0.5 * vox, 0.0)                    # a surface vertex sits up to half a voxel off the core
    del dist
    root = V.copy()
    if want_root:
        far = np.nonzero(d > 0)[0]
        if len(far):
            st = ndimage.generate_binary_structure(3, 1)
            edge = opened & ~ndimage.binary_erosion(opened, structure=st)
            ci = np.argwhere(edge)
            if len(ci):
                from scipy.spatial import cKDTree
                centers = lo + (ci + 0.5) * vox
                _, j = cKDTree(centers).query(V[far])
                root[far] = centers[j]
    filled = int(solid.sum())
    info = {"voxel": round(vox, 6), "radius": radius, "grid": list(solid.shape), "voxels": int(solid.size),
            "shell_voxels": shell, "solid_voxels": filled, "core_voxels": int(opened.sum()),
            "fill_ratio": round(filled / max(1, shell), 3), "seconds": round(time.time() - t0, 2), "notes": notes}
    if filled <= 1.05 * shell:
        info["notes"].append("the surface did not enclose a volume (holes bigger than a voxel?): d is measured from a "
                             "shell; run mesh-clean first or give a bigger --voxel")
    return d, root, info


# ------------------------------------------------------------------ regions and clumps
DEFAULT_THIN = 0.035


def parse_zones(spec):
    """Validate a zones spec {"thin": m, "zones": [{"name", "box": {"x"|"y"|"z": [lo, hi]} | "near": [x, y, z, r],
    "chain": bool}]} -> normalised dict; ValueError with the problem."""
    spec = dict(spec or {})
    thin = float(spec.get("thin", DEFAULT_THIN))
    if not thin > 0:
        raise ValueError("zones: thin must be > 0")
    zones = []
    for i, z in enumerate(spec.get("zones") or []):
        if not isinstance(z, dict):
            raise ValueError(f"zones[{i}]: must be an object")
        name = str(z.get("name") or "")
        if not name or not name.replace("-", "").replace("_", "").isalnum() or name in ("body", "thin"):
            raise ValueError(f"zones[{i}].name {name!r}: letters/digits/-/_ only, not body or thin")
        box, near = z.get("box"), z.get("near")
        if (box is None) == (near is None):
            raise ValueError(f"zones[{i}] ({name}): give exactly one of box or near")
        if box is not None:
            if not isinstance(box, dict) or not box or set(box) - {"x", "y", "z"}:
                raise ValueError(f"zones[{i}] ({name}).box: keys x, y, z with [lo, hi]")
            for k, v in box.items():
                if not (isinstance(v, (list, tuple)) and len(v) == 2 and float(v[0]) < float(v[1])):
                    raise ValueError(f"zones[{i}] ({name}).box.{k}: [lo, hi] with lo < hi")
            box = {k: [float(v[0]), float(v[1])] for k, v in box.items()}
        if near is not None:
            if not (isinstance(near, (list, tuple)) and len(near) == 4 and float(near[3]) > 0):
                raise ValueError(f"zones[{i}] ({name}).near: [x, y, z, radius > 0]")
            near = [float(x) for x in near]
        zones.append({"name": name, "box": box, "near": near, "chain": bool(z.get("chain", True))})
    names = [z["name"] for z in zones]
    if len(set(names)) != len(names):
        raise ValueError("zones: names must be unique")
    return {"thin": thin, "zones": zones}


def regions(V, d, spec=None):
    """-> (label int8 per vertex, names, chain flags): 0 = body (d <= thin); thin vertices go to the first zone that
    contains them, the rest to region "thin". Positions are never changed."""
    spec = parse_zones(spec)
    V = np.asarray(V, np.float64)
    thin = np.asarray(d) > spec["thin"]
    label = np.zeros(len(V), np.int8)
    names, chain = ["body"], [False]
    left = thin.copy()
    for z in spec["zones"]:
        m = left.copy()
        if z["box"]:
            for k, (lo, hi) in z["box"].items():
                c = V[:, "xyz".index(k)]
                m &= (c >= lo) & (c <= hi)
        else:
            x, y, zz, r = z["near"]
            m &= np.linalg.norm(V - np.array([x, y, zz]), axis=1) <= r
        names.append(z["name"])
        chain.append(z["chain"])
        label[m] = len(names) - 1
        left &= ~m
    if left.any() or not spec["zones"]:
        names.append("thin")
        chain.append(True)
        label[left] = len(names) - 1
    if len(names) > 127:
        raise ValueError("too many zones (127 at most)")
    return label, names, chain


def kmeans(X, K, iters=10):
    """Farthest-point start + Lloyd (port of p1_rigtools.kmeans). -> (centres (K,3), label per row)."""
    X = np.asarray(X, np.float64)
    K = max(1, min(int(K), len(X)))
    c = [X[np.argmax(np.linalg.norm(X - X.mean(0), axis=1))]]
    dd = np.linalg.norm(X - c[0], axis=1)
    for _ in range(K - 1):
        c.append(X[dd.argmax()])
        dd = np.minimum(dd, np.linalg.norm(X - c[-1], axis=1))
    c = np.array(c)

    def assign(c):
        best, lab = np.full(len(X), np.inf), np.zeros(len(X), np.int64)
        for k in range(len(c)):
            dk = ((X - c[k]) ** 2).sum(1)
            m = dk < best
            best[m], lab[m] = dk[m], k
        return lab

    for _ in range(iters):
        lab = assign(c)
        for k in range(K):
            if (lab == k).any():
                c[k] = X[lab == k].mean(0)
    return c, assign(c)


def clumps(V, F, label, root, chain, spacing, max_clumps=80, min_verts=12):
    """Connected pieces of each chain region (the sub-mesh of its vertices), each cut by k-means on the root points into
    pieces about `spacing` wide, at most max_clumps per region (merged by k-means on the clump roots).
    -> (clump id per vertex, -1 = none; per-region counts)."""
    V, root = np.asarray(V, np.float64), np.asarray(root, np.float64)
    label = np.asarray(label)
    n = len(V)
    clump = np.full(n, -1, np.int32)
    E = edges_of(F)
    counts, nxt = {}, 0
    for r in range(1, int(label.max()) + 1 if len(label) else 1):
        if r >= len(chain) or not chain[r]:
            continue
        m = label == r
        if not m.any():
            continue
        e = E[m[E[:, 0]] & m[E[:, 1]]]
        lab = _mc().components(n, e)
        ids = np.unique(lab[m])
        pieces = []
        for i in ids:
            mem = np.nonzero(m & (lab == i))[0]
            if len(mem) < min_verts:
                continue
            ext = float(np.ptp(root[mem], axis=0).max()) if len(mem) > 1 else 0.0
            k = int(np.clip(math.ceil(ext / max(spacing, 1e-9)), 1, 12))
            if k > 1:
                _, sub = kmeans(root[mem], k)
                pieces += [mem[sub == j] for j in range(k) if (sub == j).sum() >= min_verts]
            else:
                pieces.append(mem)
        if len(pieces) > max_clumps:
            cen = np.array([root[p].mean(0) for p in pieces])
            _, grp = kmeans(cen, max_clumps)
            pieces = [np.concatenate([p for p, g in zip(pieces, grp) if g == k]) for k in range(max_clumps)
                      if (grp == k).any()]
        for p in pieces:
            clump[p] = nxt
            nxt += 1
        counts[r] = len(pieces)
    return clump, counts


def merge_clumps(clump, root, region_mask, K):
    """Merge the clumps inside region_mask down to K (k-means on their root centres); returns a new clump array."""
    clump = np.asarray(clump).copy()
    ids = np.unique(clump[region_mask & (clump >= 0)])
    if len(ids) <= K:
        return clump
    cen = np.array([np.asarray(root)[clump == i].mean(0) for i in ids])
    _, grp = kmeans(cen, K)
    for i, g in zip(ids, grp):
        clump[clump == i] = ids[np.nonzero(grp == g)[0][0]]
    return clump


# ------------------------------------------------------------------ landmarks
def guess_landmarks(V, d, thin=DEFAULT_THIN, names=None):
    """A first rig.json from the core body (every field the artist must check is marked "guess"): body axis = the
    longer horizontal axis, spine = centroids of the upper core in slices along it, head end = the end that stands
    higher, feet = blobs of core vertices near the ground (lowest 8 %), one limb of 4 joints per foot."""
    V = np.asarray(V, np.float64)
    core = V[np.asarray(d) <= thin]
    if len(core) < 50:
        core = V
    lo, hi = core.min(0), core.max(0)
    dims = hi - lo
    ax = 0 if dims[0] >= dims[1] else 1
    h = float(dims[2]) or 1.0
    nb = 12
    edges = np.linspace(lo[ax], hi[ax], nb + 1)
    spine = []
    for i in range(nb):
        s = core[(core[:, ax] >= edges[i]) & (core[:, ax] <= edges[i + 1])]
        if len(s) < 5:
            continue
        zc = s[:, 2].min() + 0.55 * np.ptp(s[:, 2])
        up = s[s[:, 2] >= zc]
        p = up.mean(0) if len(up) else s.mean(0)
        p[2] = 0.5 * (zc + s[:, 2].max())
        spine.append(p)
    spine = np.array(spine) if spine else np.array([lo + dims * 0.25, lo + dims * 0.75])
    if spine[0][2] < spine[-1][2]:
        spine = spine[::-1]                                # head end first: the end that stands higher
    head_dir = spine[0] - spine[1]
    head_dir /= max(np.linalg.norm(head_dir), 1e-9)
    end = core[np.argmax((core - spine[0]) @ head_dir)]
    tip = spine[0] + head_dir * max(float((end - spine[0]) @ head_dir), 0.05 * float(dims.max()))
    limbs = []
    low = core[core[:, 2] <= lo[2] + 0.08 * h]
    if len(low) >= 4:
        cell = max(float(dims[:2].max()) / 40.0, 1e-6)
        ij = np.floor((low[:, :2] - lo[:2]) / cell).astype(int)
        occ = np.zeros(ij.max(0) + 3, bool)
        occ[ij[:, 0] + 1, ij[:, 1] + 1] = True
        from_lab = _label2d(occ)
        lab = from_lab[ij[:, 0] + 1, ij[:, 1] + 1]
        ids, cnt = np.unique(lab, return_counts=True)
        order = ids[np.argsort(-cnt)][:4]
        sp_c = resample(catmull(spine, 10), max(float(dims.max()) / 40.0, 1e-6))
        for k, i in enumerate(sorted(order, key=lambda i: low[lab == i][:, ax].mean())):
            blob = low[lab == i]
            c = blob.mean(0)
            hip = sp_c[np.argmin(np.linalg.norm(sp_c[:, :2] - c[:2], axis=1))].copy()
            hip[:2] = 0.6 * hip[:2] + 0.4 * c[:2]
            hip[2] -= 0.15 * h
            ground = np.array([c[0], c[1], lo[2]])
            ankle = ground + np.array([0, 0, 0.15 * h])
            knee = 0.5 * (hip + ankle)
            fwd = np.zeros(3)
            fwd[ax] = float(np.sign(head_dir[ax]) or 1.0) * 0.08 * h
            side = "L" if c[0] >= (lo[0] + hi[0]) / 2 else "R"
            front = (c[ax] - (lo[ax] + hi[ax]) / 2) * np.sign(head_dir[ax]) > 0
            name = f"leg_{'F' if front else 'B'}{side}"
            while any(l["name"] == name for l in limbs):
                name += "x"
            limbs.append({"name": name, "joints": [hip.tolist(), (knee + fwd).tolist(), ankle.tolist(),
                                                   (ground + fwd).tolist()],
                          "pole": (knee + 3 * fwd).tolist(), "foot": True, "guess": True})
    chain_regions = [n for n in (names or [])[1:]]
    return {"version": RIG_VERSION, "units": "m", "front": "-Y", "guess": True,
            "spine": [[round(float(x), 4) for x in p] for p in spine],
            "head": {"pivot": [round(float(x), 4) for x in spine[0]], "tip": [round(float(x), 4) for x in tip],
                     "guess": True},
            "jaw": None, "limbs": limbs, "toes": None, "tail": None,
            "chains": {"regions": chain_regions, "max_per_region": 20}}


def _label2d(occ):
    """4-connected components of a 2D bool grid (label per cell, 0 = empty) without scipy."""
    H, W = occ.shape
    idx = np.arange(H * W).reshape(H, W)
    e = []
    for a, b in ((idx[:-1, :], idx[1:, :]), (idx[:, :-1], idx[:, 1:])):
        m = occ.reshape(-1)[a.reshape(-1)] & occ.reshape(-1)[b.reshape(-1)]
        e.append(np.stack([a.reshape(-1)[m], b.reshape(-1)[m]], 1))
    lab = _mc().components(H * W, np.concatenate(e)) + 1
    lab[~occ.reshape(-1)] = 0
    return lab.reshape(H, W)


def _pt(x, what):
    a = np.asarray(x, np.float64).reshape(-1)
    if a.shape != (3,) or not np.isfinite(a).all():
        raise ValueError(f"{what}: [x, y, z] expected")
    return a


def validate_landmarks(lm, bbox=None, margin=0.10):
    """-> list of problems (empty = ok). bbox = (lo, hi) of the mesh: every landmark must lie within it + margin."""
    errs = []
    if not isinstance(lm, dict):
        return ["rig.json: not an object"]
    if lm.get("version", RIG_VERSION) != RIG_VERSION:
        errs.append(f"rig.json: version {lm.get('version')} (only {RIG_VERSION} is read)")
    pts = []

    def take(x, what):
        try:
            p = _pt(x, what)
            pts.append((what, p))
            return p
        except (ValueError, TypeError) as e:
            errs.append(str(e))
            return None

    sp = lm.get("spine")
    if not isinstance(sp, list) or len(sp) < 2:
        errs.append("spine: at least 2 points, head end first")
    else:
        for i, p in enumerate(sp):
            take(p, f"spine[{i}]")
    hd = lm.get("head")
    if not isinstance(hd, dict):
        errs.append("head: {pivot, tip} expected")
    else:
        a, b = take(hd.get("pivot"), "head.pivot"), take(hd.get("tip"), "head.tip")
        if a is not None and b is not None and np.linalg.norm(a - b) < 1e-6:
            errs.append("head: pivot and tip are the same point")
    if lm.get("jaw") is not None:
        jw = lm["jaw"]
        if not isinstance(jw, dict):
            errs.append("jaw: {hinge, tip} or null")
        else:
            take(jw.get("hinge"), "jaw.hinge"), take(jw.get("tip"), "jaw.tip")
    names = set()
    for i, L in enumerate(lm.get("limbs") or []):
        nm = str((L or {}).get("name") or "")
        if not nm or nm in names or not nm.replace("_", "").replace("-", "").isalnum():
            errs.append(f"limbs[{i}].name {nm!r}: unique, letters/digits/_/-")
        names.add(nm)
        J = (L or {}).get("joints")
        if not isinstance(J, list) or not 3 <= len(J) <= 4:
            errs.append(f"limbs[{i}] ({nm}).joints: 3 or 4 points (hip, knee, ankle[, toe])")
            continue
        P = [take(p, f"limbs[{i}].joints[{k}]") for k, p in enumerate(J)]
        if all(p is not None for p in P):
            for k in range(len(P) - 1):
                if np.linalg.norm(P[k + 1] - P[k]) < 1e-6:
                    errs.append(f"limbs[{i}] ({nm}): joints {k} and {k + 1} are the same point (zero-length bone)")
        if L.get("pole") is not None:
            take(L["pole"], f"limbs[{i}].pole")
    for i, T in enumerate(lm.get("toes") or []):
        if not isinstance(T, dict) or T.get("limb") not in names or not isinstance(T.get("joints"), list) \
                or len(T["joints"]) < 2:
            errs.append(f"toes[{i}]: {{limb: <a limb name>, joints: [2+ points]}}")
            continue
        for k, p in enumerate(T["joints"]):
            take(p, f"toes[{i}].joints[{k}]")
    if lm.get("tail") is not None:
        if not isinstance(lm["tail"], list) or len(lm["tail"]) < 2:
            errs.append("tail: at least 2 points (from the last spine point outwards) or null")
        else:
            for k, p in enumerate(lm["tail"]):
                take(p, f"tail[{k}]")
    ch = lm.get("chains") or {}
    if not isinstance(ch, dict) or not isinstance(ch.get("regions", []), list):
        errs.append("chains: {regions: [names], max_per_region: N}")
    elif int(ch.get("max_per_region", 20)) < 1:
        errs.append("chains.max_per_region must be >= 1")
    if bbox is not None and not errs:
        lo, hi = (np.asarray(b, np.float64) for b in bbox)
        pad = (hi - lo) * margin + 1e-9
        for what, p in pts:
            if (p < lo - pad).any() or (p > hi + pad).any():
                errs.append(f"{what} {np.round(p, 3).tolist()} is outside the mesh's bounding box (+{margin:.0%}): "
                            "wrong units or axes? (Blender axes, Z up, metres)")
    return errs


def landmarks_from_bones(bones, height=None):
    """A UniRig/Blender skeleton [{name, parent, head, tail}] (Blender axes) -> rig.json landmarks (all "guess"):
    spine = the longest chain of joints that stays in the upper 60 % of the height, head end = the higher end, limbs =
    chains that end near the ground (their last 4 joints)."""
    by = {b["name"]: b for b in bones}
    kids = {}
    for b in bones:
        kids.setdefault(b.get("parent"), []).append(b["name"])
    pts = np.array([b["head"] for b in bones] + [b["tail"] for b in bones], np.float64)
    zlo, zhi = float(pts[:, 2].min()), float(pts[:, 2].max())
    h = height or (zhi - zlo) or 1.0

    def path_to_root(n):
        out = []
        while n:
            out.append(n)
            n = by[n].get("parent")
        return out[::-1]

    leaves = [b["name"] for b in bones if not kids.get(b["name"])]
    paths = [path_to_root(n) for n in leaves]
    up = lambda n: min(by[n]["head"][2], by[n]["tail"][2]) > zlo + 0.4 * h
    best = []
    for i, pa in enumerate(paths):                 # longest upper path through two leaves (via their common part)
        for pb in paths[i:]:
            k = 0
            while k < min(len(pa), len(pb)) and pa[k] == pb[k]:
                k += 1
            chain = pa[::-1][:len(pa) - k + 1] + pb[k:] if k else pa[::-1] + pb
            seg = [n for n in chain if up(n)]
            if len(seg) > len(best):
                best = seg
    spine = []
    for n in best:
        for p in (by[n]["head"], by[n]["tail"]):
            if not spine or np.linalg.norm(np.array(p) - np.array(spine[-1])) > 1e-6:
                spine.append([float(x) for x in p])
    if len(spine) < 2:
        raise ValueError("bones: no chain of 2+ joints in the upper body (is it a skeleton in Blender axes?)")
    if spine[0][2] < spine[-1][2]:
        spine = spine[::-1]
    sp = np.array(spine)
    d = sp[0] - sp[1]
    tip = (sp[0] + d / max(np.linalg.norm(d), 1e-9) * max(np.linalg.norm(d), 0.05 * h)).tolist()
    limbs, used = [], set(best)
    for pa in paths:
        leaf = by[pa[-1]]
        if min(leaf["tail"][2], leaf["head"][2]) > zlo + 0.15 * h:
            continue
        own = [n for n in pa if n not in used]
        if not own:
            continue
        J = [by[own[0]]["head"]] + [by[n]["tail"] for n in own]
        J = [list(map(float, p)) for p in J][-4:]
        if len(J) < 3:
            continue
        side = "L" if J[-1][0] >= 0 else "R"
        name = f"leg_{len(limbs)}{side}"
        limbs.append({"name": name, "joints": J, "pole": None, "foot": True, "guess": True})
        used.update(own)
    return {"version": RIG_VERSION, "units": "m", "front": "-Y", "guess": True, "source": "bones",
            "spine": spine, "head": {"pivot": spine[0], "tip": tip, "guess": True}, "jaw": None, "limbs": limbs,
            "toes": None, "tail": None, "chains": {"regions": [], "max_per_region": 20}}


# ------------------------------------------------------------------ rig maths (port of p1_rigtools)
def ss(e0, e1, x):
    t = np.clip((np.asarray(x, np.float64) - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def catmull(points, per=40, alpha=0.5):
    """Centripetal Catmull-Rom through the points (ends extrapolated), `per` samples per span, last point kept."""
    P = np.asarray(points, np.float64)
    if len(P) < 2:
        return P.copy()
    P = np.vstack([2 * P[0] - P[1], P, 2 * P[-1] - P[-2]])
    out = []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        t0 = 0.0
        t1 = t0 + max(np.linalg.norm(p1 - p0), 1e-9) ** alpha
        t2 = t1 + max(np.linalg.norm(p2 - p1), 1e-9) ** alpha
        t3 = t2 + max(np.linalg.norm(p3 - p2), 1e-9) ** alpha
        t = np.linspace(t1, t2, per, endpoint=False)[:, None]
        A1 = (t1 - t) / (t1 - t0) * p0 + (t - t0) / (t1 - t0) * p1
        A2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
        A3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
        B1 = (t2 - t) / (t2 - t0) * A1 + (t - t0) / (t2 - t0) * A2
        B2 = (t3 - t) / (t3 - t1) * A2 + (t - t1) / (t3 - t1) * A3
        out.append((t2 - t) / (t2 - t1) * B1 + (t - t1) / (t2 - t1) * B2)
    out.append(P[-2][None])
    return np.vstack(out)


def resample(P, seg):
    """Points at equal arc length, about `seg` apart (at least 2)."""
    P = np.asarray(P, np.float64)
    L = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))])
    n = max(2, int(round(L[-1] / max(seg, 1e-12))) + 1)
    s = np.linspace(0, L[-1], n)
    return np.stack([np.interp(s, L, P[:, k]) for k in range(3)], 1)


def seg_param(P, A, B, chunk=20000):
    """Nearest-segment parameter u = i + t of points P on the polyline of segments A[i]->B[i], and the distance."""
    P, A, B = (np.asarray(x, np.float64) for x in (P, A, B))
    ab = B - A
    L2 = np.maximum((ab * ab).sum(1), 1e-12)
    u, dist = np.empty(len(P)), np.empty(len(P))
    for s in range(0, len(P), chunk):
        Q = P[s:s + chunk]
        t = np.clip(((Q[:, None, :] - A[None]) * ab[None]).sum(2) / L2[None], 0, 1)
        C = A[None] + t[..., None] * ab[None]
        D = np.linalg.norm(Q[:, None, :] - C, axis=2)
        i = D.argmin(1)
        r = np.arange(len(Q))
        u[s:s + chunk] = i + t[r, i]
        dist[s:s + chunk] = D[r, i]
    return u, dist


def b3(x):
    """Cubic B-spline kernel (support 4, partition of unity on the integers)."""
    x = np.abs(np.asarray(x, np.float64))
    return np.where(x < 1, 2 / 3 - x ** 2 + x ** 3 / 2, np.where(x < 2, (2 - x) ** 3 / 6, 0.0))


def spine_weights(u, nbones, scale=1.25):
    """B-spline weights of points at segment parameter u (0..nbones) over nbones bones: -> list of (bone index array,
    weight array), the weights of each point summing to 1 (3-5 bones, smooth along the spine)."""
    u = np.asarray(u, np.float64)
    base = np.floor(u - 0.5).astype(np.int64)
    terms = []
    for off in range(-2, 4):
        k = base + off
        w = b3((u - (k + 0.5)) / scale)
        terms.append((k, np.where((k >= 0) & (k < nbones), w, 0.0)))
    tot = np.maximum(sum(w for _, w in terms), 1e-12)
    return [(np.clip(k, 0, nbones - 1), w / tot) for k, w in terms]


class Weights:
    """Sparse (vertex, bone, weight) contributions; finalize() merges, keeps the top-k per vertex and normalises."""

    def __init__(self, nv):
        self.nv, self.vi, self.bi, self.w = nv, [], [], []

    def add(self, vids, bone, w):
        w = np.broadcast_to(np.asarray(w, np.float64), np.shape(vids))
        m = w > 1e-4
        if m.any():
            self.vi.append(np.asarray(vids)[m])
            self.bi.append(np.broadcast_to(np.asarray(bone), np.shape(vids))[m])
            self.w.append(w[m])

    def finalize(self, nb, topk=4, fallback=None):
        """-> (vi, bi, w) sorted by vertex, at most topk per vertex, summing to 1. fallback: bone index per vertex
        for vertices nothing weighted (else they stay unweighted: check_plan reports them)."""
        vi = np.concatenate(self.vi) if self.vi else np.zeros(0, np.int64)
        bi = np.concatenate(self.bi) if self.bi else np.zeros(0, np.int64)
        w = np.concatenate(self.w) if self.w else np.zeros(0)
        if fallback is not None:
            have = np.zeros(self.nv, bool)
            have[vi] = True
            miss = np.nonzero(~have)[0]
            vi, bi, w = np.concatenate([vi, miss]), np.concatenate([bi, np.asarray(fallback)[miss]]), \
                np.concatenate([w, np.ones(len(miss))])
        key = vi.astype(np.int64) * nb + bi
        uk, inv = np.unique(key, return_inverse=True)
        ws = np.bincount(inv.reshape(-1), weights=w)
        vi, bi = uk // nb, uk % nb
        order = np.lexsort((-ws, vi))
        vi, bi, ws = vi[order], bi[order], ws[order]
        rank = np.arange(len(vi)) - np.searchsorted(vi, vi)
        keep = rank < topk
        vi, bi, ws = vi[keep], bi[keep], ws[keep]
        tot = np.bincount(vi, weights=ws, minlength=self.nv)
        return vi.astype(np.int32), bi.astype(np.int32), (ws / np.maximum(tot[vi], 1e-12)).astype(np.float32)


# ------------------------------------------------------------------ rig plan
def _bone(name, head, tail, parent, kind, connect=False, deform=True, ik=None, spring=None):
    return {"name": name, "head": [round(float(x), 5) for x in head], "tail": [round(float(x), 5) for x in tail],
            "parent": parent, "kind": kind, "connect": bool(connect), "deform": bool(deform), "ik": ik,
            "spring": spring}


def chain_joints(V, g, root, members, nl, seg_min):
    """Joints of one spring chain through a hair clump: its root (mean root point of the members near the body), then
    the centroid of the members at each distance level out to the clump's 98th percentile."""
    gm = max(float(np.percentile(g[members], 98)), 1e-6)
    lev = np.linspace(0, gm, nl + 1)
    near = g[members] < 0.2 * gm
    joints = [(root[members][near] if near.sum() > 5 else root[members]).mean(0)]
    band = 0.55 * gm / nl
    for j in range(1, nl + 1):
        sel = members[np.abs(g[members] - lev[j]) < band]
        if len(sel) < 5:
            sel = members[np.argsort(np.abs(g[members] - lev[j]))[:10]]
        joints.append(V[sel].mean(0))
    J = np.array(joints)
    for j in range(1, len(J)):                     # never a degenerate bone
        dv = J[j] - J[j - 1]
        nd = np.linalg.norm(dv)
        if nd < seg_min:
            dirv = dv / nd if nd > 1e-9 else np.array([0.0, 0.0, -1.0])
            J[j] = J[j - 1] + dirv * seg_min
    return J, lev, gm


def build_rig_plan(V, d, label, clump, root, names, lm, *, spine_seg=0.45, chain_bones=4, topk=4, chunk=60000):
    """Bones + skin weights for the full-detail mesh from rig.json landmarks (Blender axes). -> plan dict:
    bones [{name, head, tail, parent, kind spine|tail|head|jaw|limb|toe|ik|pole|chain, connect, deform, ik, spring}],
    chains [{region, clump, bones, parent, length}], weights (vi, bi, w) arrays, info."""
    V, d, root = np.asarray(V, np.float64), np.asarray(d, np.float64), np.asarray(root, np.float64)
    label, clump = np.asarray(label), np.asarray(clump).copy()
    N = len(V)
    size = float(np.ptp(V, axis=0).max()) or 1.0
    bones, warnings = [], []
    # spine (+ tail as its continuation: one B-spline over both)
    S = resample(catmull(np.asarray(lm["spine"], np.float64), 40), spine_seg)
    nsp = len(S) - 1
    T = None
    if lm.get("tail"):
        Tc = np.vstack([S[-1:], np.asarray(lm["tail"], np.float64)])
        T = resample(catmull(Tc, 40), spine_seg)
    path = np.vstack([S, T[1:]]) if T is not None else S
    A, B = path[:-1], path[1:]
    ntl = len(path) - 1 - nsp
    spine_names = [f"spine_{i:02d}" for i in range(nsp)] + [f"tail_{i:02d}" for i in range(ntl)]
    for i, nm in enumerate(spine_names):
        bones.append(_bone(nm, A[i], B[i], spine_names[i - 1] if i else None, "spine" if i < nsp else "tail",
                           connect=i > 0))
    hp, htip = np.asarray(lm["head"]["pivot"], np.float64), np.asarray(lm["head"]["tip"], np.float64)
    Lh = float(np.linalg.norm(htip - hp))
    hax = (htip - hp) / Lh
    bones.append(_bone("head", hp, htip, spine_names[0], "head"))
    jaw = lm.get("jaw")
    if jaw:
        jh, jt = np.asarray(jaw["hinge"], np.float64), np.asarray(jaw["tip"], np.float64)
        bones.append(_bone("jaw", jh, jt, "head", "jaw"))
    mid = (A + B) / 2

    def spine_near(p, lo=0):
        return spine_names[lo + int(np.argmin(np.linalg.norm(mid[lo:] - p, axis=1)))]

    limbs = {}
    for L in lm.get("limbs") or []:
        J = np.asarray(L["joints"], np.float64)
        nm = L["name"]
        parts = ["upper", "lower", "foot"][:len(J) - 1]
        par = spine_near(J[0], min(3, max(0, nsp - 1)) if nsp > 4 else 0)
        for k, part in enumerate(parts):
            bones.append(_bone(f"{nm}_{part}", J[k], J[k + 1], par if k == 0 else f"{nm}_{parts[k - 1]}", "limb",
                               connect=k > 0))
        last = f"{nm}_{parts[-1]}"
        fv = J[-1] - J[-2]
        fv = fv / max(np.linalg.norm(fv), 1e-9) * max(0.1 * np.linalg.norm(J[-1] - J[0]), 1e-3)
        bones.append(_bone(f"IK_{nm}", J[-1], J[-1] + fv, None, "ik", deform=False))
        pole = np.asarray(L["pole"], np.float64) if L.get("pole") is not None else \
            J[1] + (J[1] - 0.5 * (J[0] + J[-1])) * 2.0
        bones.append(_bone(f"POLE_{nm}", pole, pole + np.array([0, 0, 0.1 * np.linalg.norm(J[-1] - J[0])]), None,
                           "pole", deform=False))
        for b in bones:
            if b["name"] == last:
                b["ik"] = {"target": f"IK_{nm}", "pole": f"POLE_{nm}", "chain_count": len(parts)}
        limbs[nm] = J
    for t, Tt in enumerate(lm.get("toes") or []):
        J = np.asarray(Tt["joints"], np.float64)
        par = f"{Tt['limb']}_{['upper', 'lower', 'foot'][len(limbs[Tt['limb']]) - 2]}"
        for k in range(len(J) - 1):
            bones.append(_bone(f"toe{t:02d}_{k}", J[k], J[k + 1], par if k == 0 else f"toe{t:02d}_{k - 1}", "toe",
                               connect=k > 0))
    # chains (spring) through the clumps of the chain regions
    ch = lm.get("chains") or {}
    want = set(ch.get("regions") or [])
    rid = {n: i for i, n in enumerate(names)}
    unknown = sorted(want - set(names[1:]))
    if unknown:
        warnings.append(f"chains.regions {', '.join(unknown)}: no such region in regions.npz ({', '.join(names[1:])})")
    chain_mask = np.isin(label, [rid[n] for n in want if n in rid])
    maxper = int(ch.get("max_per_region", 20))
    for n in want:
        if n in rid:
            clump = merge_clumps(clump, root, label == rid[n], maxper)
    g = d
    chains = []
    seg_min = 0.25 * spine_seg
    for c in np.unique(clump[chain_mask & (clump >= 0)]):
        M = np.nonzero(chain_mask & (clump == c))[0]
        if len(M) < 12:
            continue
        gm = max(float(np.percentile(g[M], 98)), 1e-6)
        nl = int(np.clip(round(gm / spine_seg), 1, max(1, chain_bones)))
        J, lev, gm = chain_joints(V, g, root, M, nl, seg_min)
        rpt = J[0]
        rel = rpt - hp
        if (rel @ hax) > -0.16 * Lh and np.linalg.norm(rel - (rel @ hax) * hax) < 1.2 * Lh:
            par = "jaw" if jaw and np.linalg.norm(rpt - (jh + jt) / 2) < np.linalg.norm(rpt - (hp + htip) / 2) \
                else "head"
        else:
            par = spine_near(rpt)
        region = names[int(label[M[0]])]
        cid = len(chains)
        cn = [f"chain_{region}_{cid:02d}_{j}" for j in range(len(J) - 1)]
        for j in range(len(J) - 1):
            bones.append(_bone(cn[j], J[j], J[j + 1], par if j == 0 else cn[j - 1], "chain", connect=j > 0,
                               spring={"stiffness": round(0.13 / (1 + 0.45 * j), 4), "damping": 0.82}))
        chains.append({"region": region, "clump": int(c), "bones": cn, "parent": par, "length": round(gm, 4),
                       "levels": [round(float(x), 5) for x in lev], "members": M})
    bidx = {b["name"]: i for i, b in enumerate(bones)}
    nb = len(bones)
    W = Weights(N)
    limb_r = {nm: float(np.linalg.norm(J[1] - J[0]) + np.linalg.norm(J[2] - J[1])) for nm, J in limbs.items()}
    limb_in, limb_out = {}, {}
    for nm, J in limbs.items():                    # membership radii: at least the limb's own thickness at the foot
        Ll = limb_r[nm]
        low = np.nonzero(V[:, 2] < J[-2][2])[0]
        dist = seg_param(V[low], J[:-1], J[1:])[1] if len(low) else np.zeros(0)
        near = dist[dist < 0.5 * Ll]
        r_est = float(np.percentile(near, 90)) if len(near) >= 8 else 0.1 * Ll
        limb_in[nm], limb_out[nm] = max(0.18 * Ll, 1.3 * r_est), max(0.32 * Ll, 2.2 * r_est)

    def body(P, ids, Wt, scale=None):
        rel = P - hp
        along = rel @ hax
        off = np.linalg.norm(rel - along[:, None] * hax, axis=1)
        mh = ss(-0.16 * Lh, 0.28 * Lh, along) * ss(1.2 * Lh, 0.8 * Lh, off)
        msum = np.zeros(len(P))
        members = {}
        for nm, J in limbs.items():
            Ll = limb_r[nm]
            _, dist = seg_param(P, J[:-1], J[1:])
            m = ss(limb_out[nm], limb_in[nm], dist) * ss(J[0][2] + 0.12 * Ll, J[0][2] - 0.2 * Ll, P[:, 2])
            members[nm] = m
            msum += m
        msum = np.clip(msum, 0, 1)
        s = np.ones(len(P)) if scale is None else scale
        if jaw:
            dj = seg_param(P, jh[None], jt[None])[1]
            dh = seg_param(P, hp[None], htip[None])[1]
            mj = mh * ss(-0.1 * Lh, 0.1 * Lh, dh - dj)
        else:
            mj = np.zeros(len(P))
        Wt.add(ids, bidx["head"], s * (1 - msum) * (mh - mj))
        if jaw:
            Wt.add(ids, bidx["jaw"], s * (1 - msum) * mj)
        u, _ = seg_param(P, A, B)
        fs = s * (1 - msum) * (1 - mh)
        for k, w in spine_weights(u, len(A)):
            for kk in np.unique(k):
                sel = k == kk
                Wt.add(ids[sel], kk, (w * fs)[sel])        # spine/tail bones are the first len(A) bones
        for nm, m in members.items():
            J = limbs[nm]
            f = s * m / np.maximum(msum, 1.0)
            Ll = limb_r[nm]
            parts = ["upper", "lower", "foot"][:len(J) - 1]
            e = [np.exp(-(seg_param(P, J[k:k + 1], J[k + 1:k + 2])[1] / (0.14 * Ll)) ** 2) + 1e-6
                 for k in range(len(parts))]
            tot = sum(e)
            for k, part in enumerate(parts):
                Wt.add(ids, bidx[f"{nm}_{part}"], f * e[k] / tot)

    rigid = ~chain_mask | (clump < 0)
    in_chain = np.zeros(N, bool)
    for c in chains:
        in_chain[c["members"]] = True
    body_ids = np.nonzero(~in_chain)[0]
    for s0 in range(0, len(body_ids), chunk):
        ids = body_ids[s0:s0 + chunk]
        body(V[ids], ids, W)
    for c in chains:
        M = c["members"]
        lev = np.asarray(c["levels"])
        blend = max(0.25 * c["length"], 1e-6)
        a = ss(0.0, blend, g[M])
        body(V[M], M, W, scale=1 - a)
        mids = (lev[:-1] + lev[1:]) / 2
        nl = len(c["bones"])
        for j, bn in enumerate(c["bones"]):
            onehot = np.zeros(nl)
            onehot[j] = 1
            wj = np.interp(g[M], mids, onehot) if nl > 1 else np.ones(len(M))
            W.add(M, bidx[bn], a * wj)
    del rigid
    fb = np.asarray(seg_param(V, A, B)[0]).astype(np.int64).clip(0, len(A) - 1) if N else np.zeros(0, np.int64)
    vi, bi, w = W.finalize(nb, topk, fallback=fb)
    for c in chains:
        c.pop("members")
    info = {"spine_bones": nsp, "tail_bones": ntl, "limbs": sorted(limbs), "chains": len(chains),
            "chain_bones": sum(len(c["bones"]) for c in chains), "bones": nb,
            "deform_bones": sum(1 for b in bones if b["deform"]), "verts": N,
            "weights_per_vertex": round(len(vi) / max(1, N), 3), "size": round(size, 4)}
    return {"version": RIG_VERSION, "bones": bones, "chains": chains, "weights": (vi, bi, w), "info": info,
            "warnings": warnings}


def check_plan(plan, n, topk):
    """-> problems before Blender: every vertex weighted, weights sum to 1 (1e-4), <= topk influences, no zero-length
    bone, parents known, unique names."""
    errs = []
    names = [b["name"] for b in plan["bones"]]
    if len(set(names)) != len(names):
        errs.append("bone names are not unique")
    known = set(names)
    for b in plan["bones"]:
        if np.linalg.norm(np.subtract(b["tail"], b["head"])) < 1e-6:
            errs.append(f"bone {b['name']}: zero length")
        if b["parent"] is not None and b["parent"] not in known:
            errs.append(f"bone {b['name']}: unknown parent {b['parent']}")
    vi, bi, w = plan["weights"]
    if len(vi) and (bi.max() >= len(names) or bi.min() < 0):
        errs.append("a weight names a bone index past the bones")
    cnt = np.bincount(vi, minlength=n) if len(vi) else np.zeros(n, int)
    if (cnt == 0).any():
        errs.append(f"{int((cnt == 0).sum())} vertices have no weight")
    if cnt.max(initial=0) > topk:
        errs.append(f"a vertex has {int(cnt.max())} influences (> topk {topk})")
    tot = np.bincount(vi, weights=w, minlength=n) if len(vi) else np.zeros(n)
    bad = np.abs(tot[cnt > 0] - 1) > 1e-4
    if bad.any():
        errs.append(f"{int(bad.sum())} vertices have weights that do not sum to 1")
    deform = {i for i, b in enumerate(plan["bones"]) if b["deform"]}
    if len(bi) and not set(np.unique(bi).tolist()) <= deform:
        errs.append("a non-deforming bone (IK/pole) carries weights")
    return errs


# ------------------------------------------------------------------ motion maths
def spring_follow(theta, stiffness=0.13, damping=0.82, links=4):
    """Damped-spring lag of a chain driven by its parent's angle series theta (T,) (radians): link j follows link j-1
    (link 0 follows theta) with om = om * damping + (target - psi) * k_j, k_j = stiffness / (1 + 0.45 j) (the p1
    lag_bake rule). -> psi (T, links) world angles; the bone's local rotation is psi[:, j] - psi[:, j-1]."""
    theta = np.asarray(theta, np.float64)
    psi = np.zeros((len(theta), links))
    om = np.zeros(links)
    cur = np.full(links, theta[0] if len(theta) else 0.0)
    for t in range(len(theta)):
        target = theta[t]
        for j in range(links):
            k = stiffness / (1 + 0.45 * j)
            om[j] = om[j] * damping + (target - cur[j]) * k
            cur[j] += om[j]
            target = cur[j]
        psi[t] = cur
    return psi


def edge_stretch(rest, posed, E):
    """-> (p99, max) of posed/rest edge length ratio (> 1.6 = torn, "rách")."""
    rest, posed, E = np.asarray(rest, np.float64), np.asarray(posed, np.float64), np.asarray(E, np.int64)
    if not len(E):
        return 1.0, 1.0
    l0 = np.linalg.norm(rest[E[:, 0]] - rest[E[:, 1]], axis=1)
    l1 = np.linalg.norm(posed[E[:, 0]] - posed[E[:, 1]], axis=1)
    ok = l0 > 1e-9
    r = l1[ok] / l0[ok]
    return (float(np.percentile(r, 99)), float(r.max())) if len(r) else (1.0, 1.0)


def bend_angles(J):
    """Angle (degrees) between consecutive segments of a joint chain (n,3) -> (n-2,)."""
    J = np.asarray(J, np.float64)
    a, b = J[1:-1] - J[:-2], J[2:] - J[1:-1]
    c = (a * b).sum(1) / np.maximum(np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1), 1e-12)
    return np.degrees(np.arccos(np.clip(c, -1, 1)))


# ------------------------------------------------------------------ files
def save_plan(path_npz, path_json, plan, V, extra=None):
    """rig_plan.npz (V, vi, bi, w) + rig_plan.json (bones, chains, info, warnings)."""
    vi, bi, w = plan["weights"]
    np.savez_compressed(path_npz, V=np.asarray(V, np.float32), vi=vi, bi=bi, w=w)
    data = {k: plan[k] for k in ("version", "bones", "chains", "info", "warnings")}
    data.update(extra or {})
    tmp = path_json + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path_json)


# ------------------------------------------------------------------ penetration (issue #216)
# How deep does a point (a hair root, a tongue vertex, a whisker guide) sit inside a collider? On an image-to-3D
# mesh two cheap answers are WRONG: even/odd ray counting (the head of Chuc Long has 146 self-intersecting faces:
# where two shells overlap a ray crosses the surface twice and the point counts as outside) and "below the nearest
# face along its normal" (inner faces of an overlap point the other way: phantom depths up to 7 m were measured).
# The two measures here do not care how the surface is stitched:
#   solid_depth:    the DEFORMED collider rasterised to a solid voxel grid (voxelize_solid: surface, closed by one
#                   voxel, interior filled), then a Euclidean distance transform -> signed depth with one voxel of
#                   error, any number of points for free once the grid exists;
#   winding_number: the generalised winding number (sum of the solid angles of every triangle / 4 pi): >= 0.5 inside,
#                   also inside an overlap (there it is ~2); exact for a closed soup, O(points x triangles).
def solid_field(V, F, voxel=None, pad=3, max_voxels=80e6):
    """-> {"depth": float32 grid, "origin", "voxel", "shape", "solid_voxels"}: depth > 0 inside the solid (metres to
    the nearest outside voxel), < 0 outside (minus the distance to the solid). V, F: the collider as it is posed NOW
    (apply the armature first). voxel default: longest side / 300."""
    from scipy import ndimage
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    if voxel is None:
        voxel = float(np.ptp(V, axis=0).max()) / 300.0 or 1e-6
    solid, lo, _ = voxelize_solid(V, F, voxel, pad=pad, max_voxels=max_voxels)
    inside = ndimage.distance_transform_edt(solid) * voxel
    outside = ndimage.distance_transform_edt(~solid) * voxel
    depth = np.where(solid, inside - 0.5 * voxel, -(outside - 0.5 * voxel)).astype(np.float32)
    return {"depth": depth, "origin": np.asarray(lo, np.float64), "voxel": float(voxel), "shape": solid.shape,
            "solid_voxels": int(solid.sum())}


def solid_depth(field, P):
    """Signed depth of each point in a solid_field (trilinear; a point outside the grid is far outside: -inf)."""
    from scipy import ndimage
    P = np.asarray(P, np.float64).reshape(-1, 3)
    g = (P - field["origin"]) / field["voxel"] - 0.5      # voxel i covers [i, i+1): its centre is at i + 0.5
    d = ndimage.map_coordinates(field["depth"], g.T, order=1, mode="nearest")
    out = (g < -0.5).any(1) | (g > np.array(field["shape"]) - 0.5).any(1)
    d = d.astype(np.float64)
    d[out] = -np.inf
    return d


def winding_number(P, V, F, chunk=2000000):
    """Generalised winding number of each point against the triangle soup (van Oosterom & Strackee solid angles).
    ~1 inside a closed outward-oriented shell, ~0 outside, ~2 where two shells overlap; |w| >= 0.5 = inside."""
    P = np.asarray(P, np.float64).reshape(-1, 3)
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    A, B, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    w = np.zeros(len(P))
    step = max(1, int(chunk // max(1, len(F))))
    for s in range(0, len(P), step):
        p = P[s:s + step, None, :]
        a, b, c = A[None] - p, B[None] - p, C[None] - p
        la, lb, lc = (np.linalg.norm(x, axis=2) for x in (a, b, c))
        num = np.einsum("ijk,ijk->ij", a, np.cross(b, c))
        den = (la * lb * lc + np.einsum("ijk,ijk->ij", a, b) * lc + np.einsum("ijk,ijk->ij", b, c) * la
               + np.einsum("ijk,ijk->ij", c, a) * lb)
        w[s:s + step] = (2.0 * np.arctan2(num, den)).sum(1) / (4.0 * np.pi)
    return w


def penetration_report(P, V, F, *, voxel=None, threshold=0.05, method="solid", field=None, max_voxels=80e6):
    """Penetration of the points P into the collider (V, F as posed now). method "solid" (default): solid_field +
    solid_depth, error about one voxel, so `threshold` should be >= voxel (the report says when it is not);
    "winding": inside = |winding number| >= 0.5 (no depth: "deep" then counts every inside point).
    -> {"method", "points", "inside", "inside_share", "deep" (depth > threshold), "deep_share", "depth_p50",
    "depth_p95", "depth_max" (of the inside points), "voxel", "threshold", "notes"} + "depth" / "winding" arrays under
    the key "arrays" (not for JSON)."""
    P = np.asarray(P, np.float64).reshape(-1, 3)
    notes = []
    if method == "winding":
        w = winding_number(P, V, F)
        inside = np.abs(w) >= 0.5
        rep = {"method": "winding", "points": int(len(P)), "inside": int(inside.sum()),
               "inside_share": round(float(inside.mean()), 5) if len(P) else 0.0, "deep": int(inside.sum()),
               "deep_share": round(float(inside.mean()), 5) if len(P) else 0.0, "depth_p50": None,
               "depth_p95": None, "depth_max": None, "voxel": None, "threshold": threshold,
               "notes": ["winding number: inside or not, no depth"], "arrays": {"winding": w}}
        return rep
    if method != "solid":
        raise ValueError(f"method {method!r}: solid or winding")
    field = field or solid_field(V, F, voxel=voxel, max_voxels=max_voxels)
    d = solid_depth(field, P)
    inside = d > 0
    deep = d > threshold
    if threshold < field["voxel"]:
        notes.append(f"threshold {threshold:g} < voxel {field['voxel']:g}: depths under one voxel are noise")
    di = d[inside]
    return {"method": "solid", "points": int(len(P)), "inside": int(inside.sum()),
            "inside_share": round(float(inside.mean()), 5) if len(P) else 0.0, "deep": int(deep.sum()),
            "deep_share": round(float(deep.mean()), 5) if len(P) else 0.0,
            "depth_p50": round(float(np.median(di)), 5) if len(di) else 0.0,
            "depth_p95": round(float(np.percentile(di, 95)), 5) if len(di) else 0.0,
            "depth_max": round(float(di.max()), 5) if len(di) else 0.0, "voxel": field["voxel"],
            "threshold": threshold, "notes": notes, "arrays": {"depth": d}}
