"""Inside Blender 5.x (headless, CPU, nothing renders or bakes): UV layout of a creature body in UDIM tiles
(issues #242, #212, #220). Run by tools/blender/retopouv.py (blender.py uv), never by hand:

  blender -b --factory-startup BODY.blend --python-exit-code 1 -P tools/blender/uv_bpy.py -- --out DIR --name NAME
          [--object NAME] [--regions uv_regions.json] [--thin-group part_thin] [--px-per-m 200] [--overlap-res 1024]
          [--slim-iterations 30] [--check-only]

The mesh's topology is never changed: only edge seams and the UV layer "UVMap" (every other UV layer is removed).
1. regions: each face goes to the first region of uv_regions.json whose box holds its centre (a region without a box
   takes the rest; no file = one region "body", kind plain). Faces of the --thin-group vertex group (double-sided
   sheets: mane, fins, flames) are "thin".
2. seams: region borders, thin borders; kind head: the planes of "split", the midline (x = 0, up/down-facing faces)
   unless "midline": false, then k-means charts of about "chart_m2" square metres (position + normal); kind plain:
   k-means only; thin sheets are split into their two sides (sign of normal . the sheet's smallest PCA axis);
   kind tube: ONE cut along the belly (down-facing faces are cheap) from the ring toward one neighbour region to the
   ring toward the other (or to the far tip), plus ring cuts every "seg" metres; kind limb: one cut from the ring to
   the limb's lowest point on the side facing away from "front"; crumbs of a few faces are merged back; a chart that
   is still not a disk (handles) gets the cut graph of a spanning tree.
3. SLIM (uv.unwrap MINIMUM_STRETCH); a chart SLIM folded, flipped (> 5 % of its area) or spiked is unwrapped again
   with ABF, then with smart project. A face counts as SLIM-solved only when its chart was.
4. pack per group: a region with "tiles" > 1 (auto: area x px_per_m^2 / (res^2 x 0.55)) is spread over that many
   tiles by area; islands are scaled to one texel density per group, then packed one group at a time into the next
   UDIM tile. The group is selected in FACE select mode with every vertex and edge deselected first (#212: in vertex
   mode the flush also selected border faces of the neighbouring chart, which were packed into the wrong tile on
   top of other islands) and the selected face count is checked (uv.json "select_mismatch", exit 1 when not empty).
5. uv.json: charts, seams, tiles, px/m and stretch per region (tools/blender/uvcheck.py), SLIM-solved share, and the
   texels where two islands overlap, per tile (#220). --check-only does step 5 on the UV layer the mesh has.
Writes DIR/<NAME>_uv.blend (not with --check-only) and DIR/uv.json; existing files are never replaced (exit 1).
Adapted from the lab's own experiment out/_v2-lab/b1/zhulong/uv3/scripts/uv_v03.py (V2-B1 #203, #210); the belly
cost there came from a colour bake, here from the face normals only.
"""
import heapq
import importlib.util
import json
import math
import os
import sys
import time

import bmesh
import bpy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def opt(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


def say(msg):
    print(f"film-blender: {msg}", flush=True)


def _load(name):
    sp = importlib.util.spec_from_file_location("film_uv_" + name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


UC = _load("uvcheck")
OUT = os.path.abspath(opt("--out"))
NAME = opt("--name")
CHECK_ONLY = "--check-only" in argv
PX_M = float(opt("--px-per-m", "200"))
OVERLAP_RES = int(opt("--overlap-res", "1024"))
SLIM_IT = int(opt("--slim-iterations", "30"))
THIN_GROUP = opt("--thin-group", "part_thin")
PACK_EFF = 0.55             # share of a tile a concave pack fills (measured on the Chuc Long head tiles)
TUBE_MIN_FACES, CRUMB_FACES = 200, 4
FILES = {"blend": None if CHECK_ONLY else f"{NAME}_uv.blend", "json": "uv.json"}
KINDS = ("head", "tube", "limb", "plain")
DEFAULT_REGION = {"name": "body", "kind": "plain"}


def load_regions():
    path = opt("--regions")
    if not path:
        return {"front": "-Y", "regions": [dict(DEFAULT_REGION)]}
    with open(path, encoding="utf-8") as f:
        spec = json.load(f)
    regs = spec.get("regions")
    if not isinstance(regs, list) or not regs:
        raise SystemExit(f"--regions {path}: needs a non-empty 'regions' list")
    seen = set()
    for r in regs:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str) or r["name"] in seen:
            raise SystemExit(f"--regions {path}: every region needs its own 'name'")
        seen.add(r["name"])
        r.setdefault("kind", "plain")
        if r["kind"] not in KINDS:
            raise SystemExit(f"--regions {path}: region {r['name']}: kind must be one of {', '.join(KINDS)}")
        for ax, lim in (r.get("box") or {}).items():
            if ax not in "xyz" or not isinstance(lim, list) or len(lim) != 2:
                raise SystemExit(f"--regions {path}: region {r['name']}: box is {{\"x|y|z\": [lo|null, hi|null]}}")
    if all(r.get("box") for r in regs):
        regs.append(dict(DEFAULT_REGION, name="rest" if "rest" not in seen else "rest_"))
    front = str(spec.get("front", "-Y")).upper()
    if front not in ("-Y", "+Y", "Y", "-X", "+X", "X"):
        raise SystemExit(f"--regions {path}: front must be -Y, +Y, -X or +X")
    return {"front": front, "regions": regs}


def pick_object():
    name = opt("--object")
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    if name:
        ob = bpy.data.objects.get(name)
        if ob is None or ob.type != "MESH":
            raise SystemExit(f"--object {name!r}: no such mesh object (meshes: "
                             f"{', '.join(sorted(o.name for o in meshes)[:20])})")
        return ob
    own = [o for o in meshes if not any(c.name == "source" for c in o.users_collection)]
    if not own:
        raise SystemExit("no mesh object outside the 'source' collection: give --object")
    return max(own, key=lambda o: len(o.data.polygons))


SPEC = load_regions()
REGS = SPEC["regions"]
for f_ in FILES.values():
    if f_ and os.path.exists(os.path.join(OUT, f_)):
        raise SystemExit(f"refusing: {os.path.join(OUT, f_)} exists (nothing is overwritten)")
t0 = time.time()
body = pick_object()
if bpy.context.object and bpy.context.object.mode != "OBJECT":
    bpy.ops.object.mode_set(mode="OBJECT")
for o in bpy.context.scene.objects:
    o.select_set(False)
if body.name not in bpy.context.view_layer.objects:
    bpy.context.scene.collection.objects.link(body)
body.hide_set(False)
body.hide_viewport = False
body.select_set(True)
bpy.context.view_layer.objects.active = body
me = body.data
NF = len(me.polygons)
if NF < 4:
    raise SystemExit(f"{body.name}: {NF} faces, nothing to unwrap")
M = np.array(body.matrix_world)


def world(co):
    return co @ M[:3, :3].T + M[:3, 3]


# ------------------------------------------------------------------ faces: centre, normal, area, region, thin
def face_arrays():
    cen = np.empty(NF * 3)
    nor = np.empty(NF * 3)
    area = np.empty(NF)
    me.polygons.foreach_get("center", cen)
    me.polygons.foreach_get("normal", nor)
    me.polygons.foreach_get("area", area)
    R = M[:3, :3]
    sc = abs(np.linalg.det(R)) ** (1.0 / 3.0)
    nor = nor.reshape(-1, 3) @ np.linalg.inv(R)
    nor /= np.maximum(np.linalg.norm(nor, axis=1, keepdims=True), 1e-12)
    return world(cen.reshape(-1, 3)), nor, area * sc * sc


fcen, fnor, farea = face_arrays()


def region_ids():
    rid = np.full(NF, -1, np.int64)
    for k, r in enumerate(REGS):
        m = rid < 0
        for ax, (lo, hi) in (r.get("box") or {}).items():
            c = fcen[:, "xyz".index(ax)]
            if lo is not None:
                m &= c >= lo
            if hi is not None:
                m &= c < hi
        rid[m] = k
    rid[rid < 0] = len(REGS) - 1
    return rid


frid = region_ids()


def thin_faces():
    g = body.vertex_groups.get(THIN_GROUP) if THIN_GROUP else None
    if g is None:
        return np.zeros(NF, bool)
    vthin = np.zeros(len(me.vertices), bool)
    for v in me.vertices:
        for ge in v.groups:
            if ge.group == g.index and ge.weight > 0.5:
                vthin[v.index] = True
    return np.array([sum(vthin[i] for i in p.vertices) * 2 > len(p.vertices) for p in me.polygons], bool)


fthin = thin_faces()
fkey = frid * 2 + fthin                 # charts never join two keys
RES = np.array([int(REGS[k].get("res", 2048)) for k in frid])


def region_name(k):
    return REGS[int(k)]["name"]


# ------------------------------------------------------------------ report on a UV layer (also --check-only)
def uv_report(tiles_res=None):
    m = body.data
    uvl = m.uv_layers.active
    if uvl is None:
        raise SystemExit(f"{body.name}: no UV layer to measure")
    m.calc_loop_triangles()
    nt = len(m.loop_triangles)
    lt = np.empty(nt * 3, np.int64)
    vt = np.empty(nt * 3, np.int64)
    tp = np.empty(nt, np.int64)
    m.loop_triangles.foreach_get("loops", lt)
    m.loop_triangles.foreach_get("vertices", vt)
    m.loop_triangles.foreach_get("polygon_index", tp)
    uv = np.empty(len(m.loops) * 2)
    uvl.data.foreach_get("uv", uv)
    co = np.empty(len(m.vertices) * 3)
    m.vertices.foreach_get("co", co)
    P = world(co.reshape(-1, 3))[vt.reshape(-1, 3)]
    U = uv.reshape(-1, 2)[lt.reshape(-1, 3)]
    tile = UC.tile_of(U)
    res = RES[tp].astype(np.float64)
    if tiles_res:
        res = np.array([tiles_res.get(int(t), r) for t, r in zip(tile, res)], np.float64)
    groups = {region_name(k): frid[tp] == k for k in range(len(REGS))}
    if fthin.any():
        groups["thin"] = fthin[tp]
        for k in range(len(REGS)):
            if REGS[k]["kind"] == "head":
                groups[region_name(k) + "_skin"] = (frid[tp] == k) & ~fthin[tp]
    st = UC.stats(P, U, res, groups)
    isl = UC.islands(vt.reshape(-1, 3), U)
    ov = UC.overlap(U, isl, OVERLAP_RES)
    faces_over = np.unique(tp[ov.pop("tris")])
    ov["fold_faces"] = int(len(np.unique(tp[ov.pop("fold_tris")])))
    ov["faces"] = int(len(faces_over))
    ov["faces_by_region"] = {region_name(k): int((frid[faces_over] == k).sum()) for k in range(len(REGS))
                             if (frid[faces_over] == k).any()}
    per_tile = {}
    for t in np.unique(tile):
        mk = tile == t
        g = UC.stats(P[mk], U[mk], res[mk])["all"]
        per_tile[str(int(t))] = {"res": int(np.median(res[mk])), "tris": g["tris"], "area_m2": g["area_m2"],
                                 "uv_fill": g["uv_area"], "texel_px_m_median": g.get("texel_px_m_median")}
    return {"uv_layer": uvl.name, "islands": int(isl.max() + 1) if len(isl) else 0, "stats": st, "tiles": per_tile,
            "overlap": ov}


def finish(rep):
    os.makedirs(OUT, exist_ok=True)
    rep["files"] = FILES
    rep["seconds"] = round(time.time() - t0, 1)
    rep["env_gpu_held"] = os.environ.get("FILM_GPU_HELD")
    if FILES["blend"]:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, FILES["blend"]), compress=True, copy=True)
    with open(os.path.join(OUT, FILES["json"]), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    ov = rep["uv"]["overlap"]
    say(f"uv: {rep['uv']['islands']} islands, overlap {ov['overlap_px']} texels at {ov['res']} px/tile "
        f"({ov['faces']} faces) in {rep['seconds']} s")


BASE = {"tool": "tools/blender/uv_bpy.py", "blender": bpy.app.version_string, "blend": bpy.data.filepath,
        "object": body.name, "faces": NF, "check_only": CHECK_ONLY,
        "regions": [{"name": r["name"], "kind": r["kind"], "faces": int((frid == k).sum()),
                     "area_m2": round(float(farea[frid == k].sum()), 3)} for k, r in enumerate(REGS)],
        "thin_faces": int(fthin.sum()),
        "params": {"px_per_m": PX_M, "overlap_res": OVERLAP_RES, "slim_iterations": SLIM_IT, "thin_group": THIN_GROUP,
                   "front": SPEC["front"], "regions_file": opt("--regions")}}
if CHECK_ONLY:
    BASE["uv"] = uv_report()
    finish(BASE)
    sys.exit(0)

# ------------------------------------------------------------------ seams
for layer in list(me.uv_layers):
    me.uv_layers.remove(layer)
bm = bmesh.new()
bm.from_mesh(me)
bm.faces.ensure_lookup_table()
bm.edges.ensure_lookup_table()
bm.verts.ensure_lookup_table()
bm.normal_update()
for e in bm.edges:
    e.seam = False
adj = [[] for _ in range(NF)]
for e in bm.edges:
    lf = e.link_faces
    if len(lf) == 2:
        adj[lf[0].index].append(lf[1].index)
        adj[lf[1].index].append(lf[0].index)
seams = {"region": 0, "thin": 0, "head": 0, "kmeans": 0, "thin_side": 0, "tube_cut": 0, "seg_ring": 0, "limb_cut": 0,
         "cutgraph": 0, "tiny_merged": 0}
FRONT = SPEC["front"].lstrip("+")
REAR = np.zeros(3)
REAR["XY".index(FRONT[-1])] = 1.0 if FRONT.startswith("-") else -1.0    # the direction a limb's rear side faces


def wpos(v):
    return M[:3, :3] @ np.array(v.co) + M[:3, 3]


for e in bm.edges:
    lf = e.link_faces
    if len(lf) != 2:
        continue
    a, b = lf[0].index, lf[1].index
    if frid[a] != frid[b]:
        e.seam = True
        seams["region"] += 1
    elif fthin[a] != fthin[b]:
        e.seam = True
        seams["thin"] += 1
    elif REGS[frid[a]]["kind"] == "head" and not fthin[a]:
        r = REGS[frid[a]]
        cut = any((fcen[a]["xyz".index(ax)] < v) != (fcen[b]["xyz".index(ax)] < v)
                  for ax, v in (r.get("split") or {}).items())
        if not cut and r.get("midline", True):
            p, q = wpos(e.verts[0]), wpos(e.verts[1])
            cut = (p[0] <= 0.0) != (q[0] <= 0.0) and abs((fnor[a][2] + fnor[b][2]) / 2) > 0.35
        if cut:
            e.seam = True
            seams["head"] += 1


def kmeans_region(k):
    """k-means charts (position + 4 x normal, area-weighted) on the region's non-thin faces; seeds are fixed."""
    r = REGS[k]
    idx = np.nonzero((frid == k) & ~fthin)[0]
    if len(idx) < 8:
        return 0
    m2 = r.get("chart_m2")
    if not m2:
        if r["kind"] != "plain":
            return 0
        m2 = farea[idx].sum() / 12.0
    kk = max(1, int(round(farea[idx].sum() / m2)))
    if kk < 2:
        return 0
    rng = np.random.default_rng(0)
    span = float(np.ptp(fcen[idx], axis=0).max()) or 1.0
    X = np.hstack([fcen[idx], 0.3 * span * fnor[idx]])
    C = [X[rng.integers(len(X))]]
    for _ in range(1, kk):
        d = np.min(((X[:, None, :] - np.array(C)[None]) ** 2).sum(-1), 1)
        C.append(X[rng.choice(len(X), p=d / d.sum())])
    C = np.array(C)
    w = farea[idx]
    for _ in range(15):
        a = np.argmin(((X[:, None, :] - C[None]) ** 2).sum(-1), 1)
        for j in range(kk):
            mk = a == j
            if mk.any():
                C[j] = (X[mk] * w[mk, None]).sum(0) / w[mk].sum()
    lab = np.full(NF, -1)
    lab[idx] = a
    n = 0
    for e in bm.edges:
        lf = e.link_faces
        if len(lf) == 2 and not e.seam and lab[lf[0].index] >= 0 and lab[lf[0].index] != lab[lf[1].index] \
                and lab[lf[1].index] >= 0:
            e.seam = True
            n += 1
    return n


for k_, r_ in enumerate(REGS):
    if r_["kind"] in ("head", "plain"):
        seams["kmeans"] += kmeans_region(k_)


def charts():
    seen = np.zeros(NF, bool)
    out = []
    for f in bm.faces:
        if seen[f.index]:
            continue
        comp, st = [], [f]
        seen[f.index] = True
        while st:
            g = st.pop()
            comp.append(g.index)
            for e in g.edges:
                if e.seam or len(e.link_faces) != 2:
                    continue
                for h in e.link_faces:
                    if not seen[h.index]:
                        seen[h.index] = True
                        st.append(h)
        out.append(comp)
    return out


def split_thin_sides():
    n = 0
    for c in charts():
        if not fthin[c[0]] or len(c) < 12:
            continue
        P = fcen[c]
        w = farea[c] / farea[c].sum()
        mu = (P * w[:, None]).sum(0)
        cov = ((P - mu).T * w) @ (P - mu)
        ax = np.linalg.eigh(cov)[1][:, 0]                 # smallest principal axis = the sheet's normal
        side = (fnor[c] @ ax > 0).astype(int)
        pos = {f: i for i, f in enumerate(c)}
        for _ in range(4):                                # majority smoothing
            new = side.copy()
            for i, f in enumerate(c):
                nb = [side[pos[h]] for h in adj[f] if h in pos]
                if nb:
                    s = sum(nb)
                    if s * 2 > len(nb):
                        new[i] = 1
                    elif s * 2 < len(nb):
                        new[i] = 0
            side = new
        if side.min() == side.max():
            continue
        for f in c:
            for e in bm.faces[f].edges:
                lf = e.link_faces
                if len(lf) == 2 and not e.seam and lf[0].index in pos and lf[1].index in pos and \
                        side[pos[lf[0].index]] != side[pos[lf[1].index]]:
                    e.seam = True
                    n += 1
    return n


seams["thin_side"] = split_thin_sides()


def chart_edges(fs):
    """Interior non-seam edges and boundary edges (seam, open, or toward another chart) of a face set."""
    inner, bnd = set(), set()
    for i in fs:
        for e in bm.faces[i].edges:
            lf = e.link_faces
            if len(lf) == 2 and not e.seam and lf[0].index in fs and lf[1].index in fs:
                inner.add(e.index)
            else:
                bnd.add(e.index)
    return inner, bnd


def boundary_loops(bnd):
    vmap = {}
    for k in bnd:
        for v in bm.edges[k].verts:
            vmap.setdefault(v.index, []).append(k)
    seen, loops = set(), []
    for k in bnd:
        if k in seen:
            continue
        st, comp = [k], []
        seen.add(k)
        while st:
            x = st.pop()
            comp.append(x)
            for v in bm.edges[x].verts:
                for y in vmap[v.index]:
                    if y not in seen:
                        seen.add(y)
                        st.append(y)
        verts = {v.index for x in comp for v in bm.edges[x].verts}
        loops.append({"edges": comp, "verts": verts, "len": sum(bm.edges[x].calc_length() for x in comp)})
    loops.sort(key=lambda d: -d["len"])
    return loops


def edge_cost_belly(e):
    nz = sum(fnor[f.index][2] for f in e.link_faces) / len(e.link_faces)
    return e.calc_length() * (0.15 + 3.0 * (1.0 + nz) ** 2)       # down-facing (nz = -1) is cheap


def edge_cost_rear(e):
    d = sum(float(fnor[f.index] @ REAR) for f in e.link_faces) / len(e.link_faces)
    return e.calc_length() * (0.2 + 2.0 * (1.0 - d))


def dijkstra(inner, sources, targets, costf):
    vadj = {}
    for k in inner:
        e = bm.edges[k]
        a, b = e.verts[0].index, e.verts[1].index
        c = costf(e)
        vadj.setdefault(a, []).append((b, c, k))
        vadj.setdefault(b, []).append((a, c, k))
    dist, prev = {}, {}
    pq = []
    for s in sources:
        dist[s] = 0.0
        heapq.heappush(pq, (0.0, s))
    hit = None
    while pq:
        d, v = heapq.heappop(pq)
        if d > dist.get(v, 1e30):
            continue
        if v in targets and d > 0:
            hit = v
            break
        for w, c, k in vadj.get(v, ()):
            nd = d + c
            if nd < dist.get(w, 1e30):
                dist[w] = nd
                prev[w] = (v, k)
                heapq.heappush(pq, (nd, w))
    if hit is None:
        return []
    path, v = [], hit
    while v in prev:
        v, k = prev[v]
        path.append(k)
    return path


def geodesic(inner, sources):
    vadj = {}
    for k in inner:
        e = bm.edges[k]
        a, b = e.verts[0].index, e.verts[1].index
        ln = e.calc_length()
        vadj.setdefault(a, []).append((b, ln))
        vadj.setdefault(b, []).append((a, ln))
    dist = {s: 0.0 for s in sources}
    pq = [(0.0, s) for s in sources]
    heapq.heapify(pq)
    while pq:
        d, v = heapq.heappop(pq)
        if d > dist.get(v, 1e30):
            continue
        for w, ln in vadj.get(v, ()):
            if d + ln < dist.get(w, 1e30):
                dist[w] = d + ln
                heapq.heappush(pq, (d + ln, w))
    return dist


def ring_cuts(c, inner, dist, total, seg):
    nseg = max(1, int(round(total / seg)))
    fd = {i: np.mean([dist.get(v.index, 0.0) for v in bm.faces[i].verts]) for i in c}
    for j in range(1, nseg):
        th = total * j / nseg
        for k in inner:
            e = bm.edges[k]
            a, b = e.link_faces[0].index, e.link_faces[1].index
            if (fd[a] < th) != (fd[b] < th) and not e.seam:
                e.seam = True
                seams["seg_ring"] += 1
    return nseg


def tube_cuts():
    """kind tube: one continuous belly cut between the rings toward the two neighbour regions with the longest shared
    border (thin sheets and limbs do not count), or from the one ring to the far tip."""
    n, info = 0, []
    for c in charts():
        r = REGS[frid[c[0]]]
        if r["kind"] != "tube" or fthin[c[0]] or len(c) < TUBE_MIN_FACES:
            continue
        fs = set(c)
        inner, bnd = chart_edges(fs)
        side, side_len = {}, {}
        for k in bnd:
            e = bm.edges[k]
            for f in e.link_faces:
                o = f.index
                if o in fs or fthin[o] or REGS[frid[o]]["kind"] == "limb" or frid[o] == frid[c[0]]:
                    continue
                side.setdefault(int(frid[o]), set()).update(v.index for v in e.verts)
                side_len[int(frid[o])] = side_len.get(int(frid[o]), 0.0) + e.calc_length()
        order = sorted(side, key=lambda q: -side_len[q])
        if not order:
            continue
        src = side[order[0]]
        if len(order) > 1 and side[order[1]] - src:
            tgt = side[order[1]] - src
        else:
            dist = geodesic(inner, src)
            tgt = {max(dist, key=dist.get)}
        path = dijkstra(inner, src, tgt, edge_cost_belly)
        for k in path:
            bm.edges[k].seam = True
        n += len(path)
        nseg = 0
        if r.get("seg") and path:
            dist = geodesic(inner, src)
            total = max(dist.get(v.index, 0.0) for k in path for v in bm.edges[k].verts)
            nseg = ring_cuts(c, inner, dist, total, float(r["seg"]))
        info.append({"region": r["name"], "faces": len(c), "segments": nseg, "from": region_name(order[0]),
                     "to": region_name(order[1]) if len(order) > 1 else "tip",
                     "cut_len": round(sum(bm.edges[k].calc_length() for k in path), 3)})
    return n, info


def merge_tiny(min_faces=CRUMB_FACES):
    """Charts of a few faces (k-means and side-split crumbs): merged into the ONE same-key neighbour chart that
    shares the most seam edges."""
    n = 0
    ch = charts()
    cid = np.empty(NF, np.int64)
    for j, c in enumerate(ch):
        cid[c] = j
    amin = float(np.median(farea)) * min_faces * 0.25
    for j, c in enumerate(ch):
        if len(c) >= min_faces and farea[c].sum() >= amin:
            continue
        fs = set(c)
        cand = {}
        for i in c:
            for e in bm.faces[i].edges:
                lf = e.link_faces
                if e.seam and len(lf) == 2:
                    o = lf[0].index if lf[1].index in fs else lf[1].index
                    if o not in fs and fkey[o] == fkey[i]:
                        cand.setdefault(int(cid[o]), []).append(e)
        if not cand:
            continue
        best = max(cand, key=lambda q: len(cand[q]))
        for e in cand[best]:
            e.seam = False
            n += 1
        cid[c] = best
    return n


seams["tube_cut"], tube_info = tube_cuts()
seams["tiny_merged"] = merge_tiny()


def limb_cuts():
    """kind limb: a chart still a sock (closed at the paw): cut from its longest loop to its lowest vertex, rear side."""
    n, info = 0, []
    for c in charts():
        r = REGS[frid[c[0]]]
        if r["kind"] != "limb" or fthin[c[0]] or len(c) < 30:
            continue
        fs = set(c)
        inner, bnd = chart_edges(fs)
        lo = boundary_loops(bnd)
        if not lo:
            continue
        vs = {v.index for i in c for v in bm.faces[i].verts} - set().union(*[x["verts"] for x in lo])
        if not vs:
            continue
        tip = min(vs, key=lambda v: wpos(bm.verts[v])[2])
        path = dijkstra(inner, lo[0]["verts"], {tip}, edge_cost_rear)
        for k in path:
            bm.edges[k].seam = True
        n += len(path)
        if r.get("seg") and path:
            dist = geodesic(inner, lo[0]["verts"])
            ring_cuts(c, inner, dist, dist.get(tip, 0.0), float(r["seg"]))
        info.append({"region": r["name"], "faces": len(c), "ring_len": round(lo[0]["len"], 3),
                     "cut_len": round(sum(bm.edges[k].calc_length() for k in path), 3)})
    return n, info


seams["limb_cut"], limb_info = limb_cuts()
zs = np.array([wpos(v)[2] for v in bm.verts])
zlo, zhi = float(zs.min()), float(zs.max())
near_thin = np.array([fthin[i] or any(fthin[j] for j in adj[i]) for i in range(NF)], float)


def cut_cost(e):
    """High = visible = stays in the spanning tree (not cut); low, down-facing and next-to-a-fin edges are cut first."""
    lf = e.link_faces
    nz = sum(fnor[f.index][2] for f in lf) / max(1, len(lf))
    zm = ((wpos(e.verts[0])[2] + wpos(e.verts[1])[2]) / 2 - zlo) / max(1e-6, zhi - zlo)
    hid = max(near_thin[f.index] for f in lf)
    return e.calc_length() * (1.0 + 3.0 * zm) * (1.5 + nz) * (1.0 - 0.85 * hid)


def genus(c):
    fs = set(c)
    inner, bnd = chart_edges(fs)
    vs = {v.index for i in c for v in bm.faces[i].verts}
    chi = len(vs) - len(inner | bnd) + len(c)
    b = len(boundary_loops(bnd))
    return (2 - chi - b) // 2, chi, b


def cut_graph(fids):
    """Seams that open a chart with handles (or a closed one) into a disk: everything outside a maximum spanning tree
    of the dual graph, pruned of its dangling branches."""
    fs = set(fids)
    edges = set()
    for i in fids:
        edges.update(e.index for e in bm.faces[i].edges)
    interior = [bm.edges[k] for k in edges if not bm.edges[k].seam and len(bm.edges[k].link_faces) == 2
                and all(h.index in fs for h in bm.edges[k].link_faces)]
    interior.sort(key=cut_cost, reverse=True)
    parent = {i: i for i in fids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    tree = set()
    for e in interior:
        a, b = find(e.link_faces[0].index), find(e.link_faces[1].index)
        if a != b:
            parent[a] = b
            tree.add(e.index)
    comp = [k for k in edges if k not in tree]
    deg, vedges = {}, {}
    for k in comp:
        for v in bm.edges[k].verts:
            deg[v.index] = deg.get(v.index, 0) + 1
            vedges.setdefault(v.index, []).append(k)
    alive = set(comp)
    q = [v for v, d in deg.items() if d == 1]
    while q:
        v = q.pop()
        if deg.get(v, 0) != 1:
            continue
        for k in vedges[v]:
            if k in alive:
                alive.discard(k)
                for w in bm.edges[k].verts:
                    deg[w.index] -= 1
                    if deg[w.index] == 1:
                        q.append(w.index)
                break
    n = 0
    for k in alive:
        e = bm.edges[k]
        if not e.seam and len(e.link_faces) == 2 and all(h.index in fs for h in e.link_faces):
            e.seam = True
            n += 1
    return n


handles = []
for c_ in charts():
    if len(c_) < 3:
        continue
    g_, chi_, b_ = genus(c_)
    if chi_ != 1:
        n_ = cut_graph(c_)
        seams["cutgraph"] += n_
        handles.append({"region": region_name(frid[c_[0]]), "thin": bool(fthin[c_[0]]), "faces": len(c_),
                        "genus": g_, "loops": b_, "cut_edges": n_})
ch1 = charts()
seam_len = float(sum(e.calc_length() for e in bm.edges if e.seam))
bm.to_mesh(me)
me.update()
bm.free()

# ------------------------------------------------------------------ unwrap
uvl = me.uv_layers.new(name="UVMap")
me.uv_layers.active = uvl
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
t_u = time.time()
bpy.ops.uv.unwrap(method="MINIMUM_STRETCH", fill_holes=True, correct_aspect=True, margin=0.002, iterations=SLIM_IT,
                  use_weights=False)
t_unwrap = time.time() - t_u
bpy.ops.object.mode_set(mode="OBJECT")
me = body.data
lstart = np.empty(NF, np.int64)
ltot = np.empty(NF, np.int64)
me.polygons.foreach_get("loop_start", lstart)
me.polygons.foreach_get("loop_total", ltot)
vco = np.empty(len(me.vertices) * 3)
me.vertices.foreach_get("co", vco)
vco = world(vco.reshape(-1, 3))
lvert = np.empty(len(me.loops), np.int64)
me.loops.foreach_get("vertex_index", lvert)
EDGE_FLOOR = float(np.median(np.sqrt(farea))) * 0.005


def load_uv():
    u = np.empty(len(body.data.loops) * 2)
    body.data.uv_layers["UVMap"].data.foreach_get("uv", u)
    return u.reshape(-1, 2)


uv = load_uv()


def uv_sarea(fi):
    p = uv[lstart[fi]:lstart[fi] + ltot[fi]]
    return 0.5 * (np.dot(p[:, 0], np.roll(p[:, 1], -1)) - np.dot(p[:, 1], np.roll(p[:, 0], -1)))


def chart_bad(c):
    """Per face: flipped against the chart's orientation, or UV scale < 0.1 x the chart's scale."""
    sa = np.array([uv_sarea(i) for i in c])
    a3c = farea[c]
    tot = sa.sum()
    sgn = 1.0 if tot >= 0 else -1.0
    rc = math.sqrt(abs(tot) / max(a3c.sum(), 1e-12))
    r = np.sqrt(np.abs(sa) / np.maximum(a3c, 1e-12))
    return (sa * sgn <= 0) | (r < 0.1 * rc), rc


def spiked(c, rc):
    """A UV edge > 20 x its 3D length (x the chart's scale): the chart's extent explodes and the tile pack shrinks
    every other island."""
    for i in c:
        L = np.arange(lstart[i], lstart[i] + ltot[i])
        Ln = np.roll(L, -1)
        l2 = np.linalg.norm(uv[Ln] - uv[L], axis=1)
        l3 = np.maximum(np.linalg.norm(vco[lvert[Ln]] - vco[lvert[L]], axis=1), EDGE_FLOOR)
        if (l2 > 20.0 * rc * l3).any():
            return True
    return False


def collapsed(c):
    bad, rc = chart_bad(c)
    a3c = farea[c]
    return rc < 1e-9 or float(a3c[bad].sum() / max(a3c.sum(), 1e-12)) > 0.05 or spiked(c, rc)


def select_faces(fids, hide_others=False):
    """Edit mode, FACE select mode, every vertex and edge deselected first, then exactly the faces `fids` (#212: in
    vertex mode the flush also selected the border faces of the neighbouring chart). hide_others: every other face is
    hidden too, so a UV operator cannot touch a loop outside the group whatever its own selection rule is (Blender
    5.3 uv.average_islands_scale moved the border loops of unselected neighbour faces and tore them: islands are
    scaled here in numpy instead, and packed with the rest hidden). -> number of faces selected."""
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.context.tool_settings.mesh_select_mode = (False, False, True)
    b2 = bmesh.from_edit_mesh(body.data)
    b2.select_mode = {"FACE"}
    for f in b2.faces:
        f.hide_set(False)
    for v in b2.verts:
        v.select = False
    for e in b2.edges:
        e.select = False
    for f in b2.faces:
        f.select = False
    for f in b2.faces:
        if f.index in fids:
            f.select_set(True)
        elif hide_others:
            f.hide_set(True)
    b2.select_flush_mode()
    nsel = sum(1 for f in b2.faces if f.select and not f.hide)
    bmesh.update_edit_mesh(body.data)
    return nsel


def reveal_all():
    b2 = bmesh.from_edit_mesh(body.data)
    for f in b2.faces:
        f.hide_set(False)
    bmesh.update_edit_mesh(body.data)


def torn(tag):
    if not os.environ.get("FILM_UV_DEBUG"):
        return
    if body.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
        back = True
    else:
        back = False
    u = load_uv()
    n = 0
    for c in ch1:
        _, rc = chart_bad_uv(c, u)
        for i in c:
            L = np.arange(lstart[i], lstart[i] + ltot[i])
            Ln = np.roll(L, -1)
            l2 = np.linalg.norm(u[Ln] - u[L], axis=1)
            l3 = np.maximum(np.linalg.norm(vco[lvert[Ln]] - vco[lvert[L]], axis=1), EDGE_FLOOR)
            if (l2 > 20.0 * rc * l3).any():
                n += 1
    say(f"debug {tag}: {n} torn faces")
    if back:
        bpy.ops.object.mode_set(mode="EDIT")


def chart_bad_uv(c, u):
    sa = np.array([0.5 * (np.dot(u[lstart[i]:lstart[i] + ltot[i], 0], np.roll(u[lstart[i]:lstart[i] + ltot[i], 1], -1))
                          - np.dot(u[lstart[i]:lstart[i] + ltot[i], 1], np.roll(u[lstart[i]:lstart[i] + ltot[i], 0], -1)))
                   for i in c])
    return None, math.sqrt(abs(sa.sum()) / max(farea[c].sum(), 1e-12))


torn("after slim")
unsolved = [c for c in ch1 if collapsed(c)]
unsolved_ids = {id(c) for c in unsolved}
strict_bad = 0
for c_ in ch1:
    if id(c_) not in unsolved_ids:
        strict_bad += int(chart_bad(c_)[0].sum())
n_uns = sum(len(c) for c in unsolved)
fallback = {"abf_charts": 0, "smart_project_charts": 0}
sel_mismatch = []
if unsolved:
    us = {i for c in unsolved for i in c}
    if select_faces(us) != len(us):
        sel_mismatch.append({"step": "abf", "want": len(us)})
    bpy.ops.uv.unwrap(method="ANGLE_BASED", fill_holes=True, correct_aspect=True, margin=0.002)
    bpy.ops.object.mode_set(mode="OBJECT")
    uv = load_uv()
    still = [c for c in unsolved if collapsed(c)]
    fallback = {"abf_charts": len(unsolved) - len(still), "smart_project_charts": len(still)}
    if still:
        sp_ = {i for c in still for i in c}
        if select_faces(sp_) != len(sp_):
            sel_mismatch.append({"step": "smart_project", "want": len(sp_)})
        bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.003, correct_aspect=True)
        bpy.ops.object.mode_set(mode="OBJECT")

# ------------------------------------------------------------------ pack per group, one UDIM tile each
PACK_SHAPES = ("CONCAVE", "CONVEX", "AABB")
body.data.calc_loop_triangles()
_nt = len(body.data.loop_triangles)
TRI_L = np.empty(_nt * 3, np.int64)
TRI_V = np.empty(_nt * 3, np.int64)
TRI_P = np.empty(_nt, np.int64)
body.data.loop_triangles.foreach_get("loops", TRI_L)
body.data.loop_triangles.foreach_get("vertices", TRI_V)
body.data.loop_triangles.foreach_get("polygon_index", TRI_P)
TRI_L, TRI_V = TRI_L.reshape(-1, 3), TRI_V.reshape(-1, 3)


def face_loop_mask(fids):
    fm = np.zeros(NF, bool)
    fm[list(fids)] = True
    return np.repeat(fm, ltot)          # loops are stored face after face


def group_overlap(fids):
    """Texels shared by two islands of this group right after its pack (object mode; UVs still in tile 1001)."""
    fm = np.zeros(NF, bool)
    fm[list(fids)] = True
    k = fm[TRI_P]
    U = load_uv()[TRI_L[k]]
    return int(UC.overlap(U, UC.islands(TRI_V[k], U), OVERLAP_RES)["overlap_px"])


groups = []
for k_, r_ in enumerate(REGS):
    cl = [c for c in ch1 if frid[c[0]] == k_]
    if not cl:
        continue
    res = int(r_.get("res", 2048))
    area = float(sum(farea[c].sum() for c in cl))
    want = r_.get("tiles", "auto" if r_["kind"] == "head" else 1)
    px = float(r_.get("px_per_m", PX_M))
    nt_ = max(1, math.ceil(area * px ** 2 / (res ** 2 * PACK_EFF))) if want == "auto" else max(1, int(want))
    nt_ = min(nt_, len(cl))
    bins = [[] for _ in range(nt_)]
    load = [0.0] * nt_
    for c in sorted(cl, key=lambda c: -farea[c].sum()):
        j = load.index(min(load))
        bins[j].append(c)
        load[j] += float(farea[c].sum())
    margin = float(r_.get("margin", 0.003 if r_["kind"] == "head" else 0.005))
    for j in range(nt_):
        if bins[j]:
            groups.append((r_["name"] + (str(j + 1) if nt_ > 1 else ""), bins[j], res, margin))
bpy.context.scene.tool_settings.use_uv_select_sync = True
DEGEN = float(np.median(farea)) * 0.02
degenerate = {i for c in ch1 if farea[c].sum() < DEGEN for i in c}      # zero-area crumbs: parked in a tile corner
tiles, tiles_res, rescaled = {}, {}, []
tile_of_face = {}
for k_, (gname, cl, res, marg) in enumerate(groups):
    tile = 1001 + k_ % 10 + 10 * (k_ // 10)
    du, dv = k_ % 10, k_ // 10
    fids = {i for c in cl for i in c} - degenerate
    for c in cl:
        for i in c:
            tile_of_face[i] = (du, dv)
    nsel = select_faces(fids, hide_others=True)
    if nsel != len(fids):
        sel_mismatch.append({"step": "pack", "tile": tile, "want": len(fids), "selected": nsel})
    # one texel density per group: every chart is scaled to the group's median UV/3D scale around its UV centroid
    # (own code, see select_faces); a chart folded to a sliver keeps a sane area but a huge extent: shrunk further
    b2 = bmesh.from_edit_mesh(body.data)
    lay = b2.loops.layers.uv.active
    b2.faces.ensure_lookup_table()
    cl_ok = [c for c in cl if not (set(c) & degenerate)]
    sc_ = []
    for c in cl_ok:
        a_uv = 0.0
        for i in c:
            p = [l[lay].uv.copy() for l in b2.faces[i].loops]
            a_uv += 0.5 * abs(sum(p[j].x * p[j - 1].y - p[j - 1].x * p[j].y for j in range(len(p))))
        sc_.append(math.sqrt(a_uv / max(float(farea[c].sum()), 1e-12)))
    med = float(np.median(sc_)) if sc_ else 0.0
    small = float(np.median([farea[c].sum() for c in cl_ok])) if cl_ok else 0.0
    for c, s_ in zip(cl_ok, sc_):
        pts = [l[lay].uv for i in c for l in b2.faces[i].loops]
        dd = math.hypot(max(p.x for p in pts) - min(p.x for p in pts), max(p.y for p in pts) - min(p.y for p in pts))
        vv = vco[[v.index for i in c for v in b2.faces[i].verts]]
        d3 = float(np.linalg.norm(vv.max(0) - vv.min(0)))
        ext = dd / max(med * d3, 1e-12) if med else 0.0
        sliver = ext > 3.0 and float(farea[c].sum()) <= small
        if med and s_ > 0:
            f_ = min(med / s_, 3.0 * med / s_ / ext if sliver else 1e30)
            cx = sum(p.x for p in pts) / len(pts)
            cy = sum(p.y for p in pts) / len(pts)
            for i in c:
                for l in b2.faces[i].loops:
                    u = l[lay].uv
                    l[lay].uv = (cx + (u.x - cx) * f_, cy + (u.y - cy) * f_)
            if sliver:
                rescaled.append({"tile": tile, "faces": len(c), "x": round(s_ / med, 1), "ext": round(ext, 1)})
    bmesh.update_edit_mesh(body.data)
    torn(f"{gname} scaled")
    tries = []
    for shape in PACK_SHAPES:           # #220: a pack that leaves two islands on one texel is packed again, coarser
        if tries:
            select_faces(fids, hide_others=True)
        bpy.ops.uv.pack_islands(udim_source="CLOSEST_UDIM", rotate=True, margin_method="FRACTION", margin=marg,
                                shape_method=shape)
        reveal_all()
        bpy.ops.object.mode_set(mode="OBJECT")
        px = group_overlap(fids)
        tries.append({"shape": shape, "overlap_px": px})
        if px == 0:
            break
    torn(f"{gname} packed")
    uv_now = load_uv()
    uv_now[face_loop_mask(fids)] += (du, dv)
    body.data.uv_layers["UVMap"].data.foreach_set("uv", uv_now.reshape(-1))
    body.data.update()
    tiles[tile] = {"group": gname, "res": res, "charts": len(cl), "faces": len(fids), "pack_margin": marg,
                   "pack": tries, "area_m2": round(float(sum(farea[c].sum() for c in cl)), 3)}
    tiles_res[tile] = res
if degenerate:
    bpy.ops.object.mode_set(mode="EDIT")
    b2 = bmesh.from_edit_mesh(body.data)
    lay = b2.loops.layers.uv.active
    b2.faces.ensure_lookup_table()
    for i in degenerate:
        du, dv = tile_of_face.get(i, (0, 0))
        for l in b2.faces[i].loops:
            l[lay].uv = (du + 0.0005, dv + 0.0005)
    bmesh.update_edit_mesh(body.data)
    bpy.ops.object.mode_set(mode="OBJECT")

# ------------------------------------------------------------------ report
rep = dict(BASE)
rep["uv"] = uv_report(tiles_res)
for t_, row in rep["uv"]["tiles"].items():
    if int(t_) in tiles:
        row.update(tiles[int(t_)])
nreg = {}
for c_ in ch1:
    key = "thin" if fthin[c_[0]] else region_name(frid[c_[0]])
    nreg[key] = nreg.get(key, 0) + 1
rep.update({"seams": seams, "seam_len": round(seam_len, 3), "charts": len(ch1), "charts_by_region": nreg,
            "tube_cuts": tube_info, "limb_cuts": limb_info, "handles": handles[:20], "n_handles": len(handles),
            "slim_unsolved_charts": len(unsolved), "slim_unsolved_faces": n_uns, "fallback": fallback,
            "strict_bad_faces_in_solved": strict_bad, "slim_solved_face_share": round(1 - n_uns / NF, 4),
            "slim_solved_face_share_strict": round(1 - (n_uns + strict_bad) / NF, 4),
            "zero_area_faces_parked": len(degenerate), "rescaled_charts": rescaled[:50],
            "select_mismatch": sel_mismatch, "seconds_unwrap": round(t_unwrap, 1)})
finish(rep)
if sel_mismatch:
    raise SystemExit(f"selection mismatch while packing (#212): {sel_mismatch[:3]}")
