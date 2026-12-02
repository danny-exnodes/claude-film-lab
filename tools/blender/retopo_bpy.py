"""Inside Blender 5.x (headless, CPU, nothing renders): the two Blender halves of blender.py retopo (issue #242).
Run by tools/blender/retopouv.py, never by hand:

  blender -b --factory-startup --python-exit-code 1 -P tools/blender/retopo_bpy.py -- --stage export --src SRC
          [--object NAME] --obj IN.obj --json export.json
  blender -b --factory-startup --python-exit-code 1 -P tools/blender/retopo_bpy.py -- --stage build --src SRC
          [--object NAME] --obj REMESHED.obj --out DIR --name NAME [--labels regions.npz --drop-labels a,b]
          [--bands 10] [--samples 40000] [--keep-ngons]

SRC: a sealed high mesh as .glb, .obj (Y forward, Z up = Blender axes as written by stage export) or FILE.blend
(--object picks the mesh object; default: the only one, else the one with the most faces).
export: the source joined, transforms applied, triangulated -> IN.obj in Blender axes (what the external remesher reads)
        + export.json (counts, bbox).
build:  the remesher's OBJ -> production body: largest island, faces on over-shared edges removed, faces of the
        --drop-labels regions removed (hard parts rebuilt as their own objects cover the hole), n-gons split to
        triangles and paired back to quads, then up to 4 rounds of [drop the face ring of bow-tie vertices and
        over-shared edges, fill holes (holes_fill, triangle_fill for the loops it refuses), poke + smooth the caps],
        normals outward. Measured: topology (tools/blender/meshtopo.py), self-intersecting faces (BVH overlap) in all,
        per band and per label, valence, edge density per band / label, sampled Hausdorff vs the source.
        -> DIR/<NAME>_retopo.blend (the body + the source hidden in collection "source"), DIR/<NAME>_retopo.glb
        (triangulated, shape only), DIR/<NAME>_retopo.obj (quads kept), DIR/retopo.json.
Existing files are never replaced (exit 1). Progress lines start with "film-blender: ".
Adapted from the lab's own experiment scripts out/_v2-lab/b1/zhulong/retopo/scripts/{build_v02,ab_metrics}.py and
geo/scripts/geomet.py (V2-B1 #202).
"""
import importlib.util
import json
import os
import sys
import time

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def opt(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


def say(msg):
    print(f"film-blender: {msg}", flush=True)


def _load(name):
    sp = importlib.util.spec_from_file_location("film_retopo_" + name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


MT = _load("meshtopo")
STAGE = opt("--stage")
SRC = os.path.abspath(opt("--src"))
OBJECT = opt("--object")
OBJ = os.path.abspath(opt("--obj"))


def activate(ob):
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob


def mesh_arrays(me):
    V = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", V)
    lt = np.empty(len(me.polygons), np.int64)
    me.polygons.foreach_get("loop_total", lt)
    lv = np.empty(len(me.loops), np.int64)
    me.loops.foreach_get("vertex_index", lv)
    faces = np.split(lv, np.cumsum(lt)[:-1]) if len(lt) else []
    return V.reshape(-1, 3), [f.tolist() for f in faces]


def load_source():
    """A .glb / .obj source as ONE mesh object in world space (transforms applied)."""
    low = SRC.lower()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if low.endswith(".obj"):
        V, faces = MT.read_obj(SRC)
        me = bpy.data.meshes.new("retopo_source")
        me.from_pydata(V.tolist(), [], faces)
        me.update()
        ob = bpy.data.objects.new("retopo_source", me)
        bpy.context.scene.collection.objects.link(ob)
        return ob
    bpy.ops.import_scene.gltf(filepath=SRC)
    obs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not obs:
        raise SystemExit(f"no mesh in {SRC}")
    bpy.ops.object.select_all(action="DESELECT")
    for o in obs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = obs[0]
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    if len(obs) > 1:
        bpy.ops.object.join()
    ob = bpy.context.view_layer.objects.active
    for o in [o for o in bpy.context.scene.objects if o.type != "MESH"]:
        bpy.data.objects.remove(o, do_unlink=True)
    activate(ob)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    ob.rotation_mode = "XYZ"
    ob.data.materials.clear()
    ob.name = ob.data.name = "retopo_source"
    return ob


def load_source_any():
    """load_source, with a .blend read as arrays first (its datablocks do not survive the factory reset)."""
    if not SRC.lower().endswith(".blend"):
        return load_source()
    bpy.ops.wm.open_mainfile(filepath=SRC)
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    if OBJECT:
        ob = bpy.data.objects.get(OBJECT)
        if ob is None or ob.type != "MESH":
            raise SystemExit(f"--object {OBJECT!r}: no such mesh object in {SRC} "
                             f"(meshes: {', '.join(sorted(o.name for o in meshes)[:20])})")
    elif not meshes:
        raise SystemExit(f"no mesh object in {SRC}")
    else:
        ob = max(meshes, key=lambda o: len(o.data.polygons))
    V, faces = mesh_arrays(ob.data)
    M = np.array(ob.matrix_world)
    V = V @ M[:3, :3].T + M[:3, 3]
    picked = ob.name
    bpy.ops.wm.read_factory_settings(use_empty=True)
    me = bpy.data.meshes.new("retopo_source")
    me.from_pydata(V.tolist(), [], faces)
    me.update()
    ob = bpy.data.objects.new("retopo_source", me)
    bpy.context.scene.collection.objects.link(ob)
    ob["source_object"] = picked
    return ob


def bbox(V):
    return [[round(float(x), 5) for x in V.min(0)], [round(float(x), 5) for x in V.max(0)]]


# ------------------------------------------------------------------ export
def stage_export():
    out_json = os.path.abspath(opt("--json"))
    for p in (OBJ, out_json):
        if os.path.exists(p):
            raise SystemExit(f"refusing: {p} exists (nothing is overwritten)")
    t0 = time.time()
    ob = load_source_any()
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    nfaces = len(bm.faces)
    bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
    V = np.array([v.co[:] for v in bm.verts], np.float64)
    F = [[v.index for v in f.verts] for f in bm.faces]
    bm.free()
    os.makedirs(os.path.dirname(OBJ), exist_ok=True)
    MT.write_obj(OBJ, V, F)
    rep = {"tool": "tools/blender/retopo_bpy.py export", "blender": bpy.app.version_string, "src": SRC,
           "object": ob.get("source_object") or OBJECT, "verts": len(V), "faces": nfaces, "tris": len(F),
           "bbox": bbox(V), "obj": os.path.basename(OBJ), "seconds": round(time.time() - t0, 1)}
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    say(f"export: {len(V)} verts, {len(F)} tris -> {os.path.basename(OBJ)}")


# ------------------------------------------------------------------ build
def face_islands(bm):
    seen, isl = set(), []
    for f in bm.faces:
        if f in seen:
            continue
        comp, st = [], [f]
        seen.add(f)
        while st:
            g = st.pop()
            comp.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h not in seen:
                        seen.add(h)
                        st.append(h)
        isl.append(comp)
    isl.sort(key=len, reverse=True)
    return isl


def drop_loose_verts(bm):
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")


def cleanup(bm, rep, labels, drop_ids, keep_ngons):
    isl = face_islands(bm)
    rep["dropped_islands"] = [len(c) for c in isl[1:]]
    bmesh.ops.delete(bm, geom=[f for c in isl[1:] for f in c], context="FACES")
    bad = [e for e in bm.edges if len(e.link_faces) > 2]
    rep["overshared_removed"] = len(bad)
    if bad:
        bmesh.ops.delete(bm, geom=list({f for e in bad for f in e.link_faces}), context="FACES")
    drop_loose_verts(bm)
    rep["label_faces_removed"] = 0
    if labels is not None and drop_ids:
        fc = np.array([f.calc_center_median()[:] for f in bm.faces])
        fl = MT.nearest_labels(fc, labels[0], labels[1])
        kill = [f for f, l in zip(list(bm.faces), fl) if int(l) in drop_ids]
        rep["label_faces_removed"] = len(kill)
        bmesh.ops.delete(bm, geom=kill, context="FACES")
        drop_loose_verts(bm)
    ng = [] if keep_ngons else [f for f in bm.faces if len(f.verts) > 4]
    rep["ngons_split"] = len(ng)
    if ng:
        tri = bmesh.ops.triangulate(bm, faces=ng, quad_method="BEAUTY", ngon_method="BEAUTY")
        bmesh.ops.join_triangles(bm, faces=tri["faces"], angle_face_threshold=np.radians(40),
                                 angle_shape_threshold=np.radians(40))
    rep["fill_faces"], rep["fix_rounds"] = 0, []
    for _ in range(4):      # bow-tie vertices / over-shared edges block holes_fill: drop their face ring, then fill
        nmv = [v for v in bm.verts if not v.is_manifold and v.link_faces]
        nme = [e for e in bm.edges if len(e.link_faces) > 2]
        nb0 = sum(1 for e in bm.edges if e.is_boundary)
        if not nmv and not nme and not nb0 and len(face_islands(bm)) == 1:
            break
        bow = nmv
        kill = {f for v in bow for f in v.link_faces} | {f for e in nme for f in e.link_faces}
        if kill:
            bmesh.ops.delete(bm, geom=list(kill), context="FACES")
            drop_loose_verts(bm)
        crumbs = face_islands(bm)[1:]       # a piece the deleted ring (or an earlier fill) left on its own
        if crumbs:
            rep["dropped_islands"] += [len(c) for c in crumbs]
            bmesh.ops.delete(bm, geom=[f for c in crumbs for f in c], context="FACES")
            drop_loose_verts(bm)
        bnd = [e for e in bm.edges if e.is_boundary]
        new_f = list(bmesh.ops.holes_fill(bm, edges=bnd, sides=0)["faces"]) if bnd else []
        rest = [e for e in bm.edges if e.is_boundary]
        if rest:            # loops holes_fill refuses (self-touching): triangle fill
            tf = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=rest)
            new_f += [g for g in tf["geom"] if isinstance(g, bmesh.types.BMFace)]
        if new_f:
            pk = bmesh.ops.poke(bm, faces=[f for f in new_f if f.is_valid and len(f.verts) > 3])
            vs = list({v for f in pk["faces"] for v in f.verts})
            if vs:
                bmesh.ops.smooth_vert(bm, verts=vs, factor=0.5, use_axis_x=True, use_axis_y=True, use_axis_z=True)
            rep["fill_faces"] += len(new_f)
        nb = sum(1 for e in bm.edges if e.is_boundary)
        rep["fix_rounds"].append({"bowtie_verts": len(bow), "overshared": len(nme), "boundary_before": nb0,
                                  "filled": len(new_f), "boundary_left": nb})
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)


def surface_samples(V, T, n, seed):
    a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    ar = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(T), n, p=ar / ar.sum())
    r1, r2 = rng.random(n), rng.random(n)
    s = np.sqrt(r1)
    return (1 - s)[:, None] * a[idx] + (s * (1 - r2))[:, None] * b[idx] + (s * r2)[:, None] * c[idx]


def tris_of(me):
    me.calc_loop_triangles()
    t = np.empty(len(me.loop_triangles) * 3, np.int64)
    me.loop_triangles.foreach_get("vertices", t)
    return t.reshape(-1, 3)


def one_way(P, bvh):
    d = np.empty(len(P))
    for i, p in enumerate(P):
        r = bvh.find_nearest(Vector(p))
        d[i] = r[3] if r[0] is not None else np.inf
    return d


def hausdorff(a, b, n, scale):
    """Sampled two-way surface distance (n points per side, fixed seeds), also in % of `scale` (the longest side)."""
    out = {}
    data = []
    for ob in (a, b):
        V, _ = mesh_arrays(ob.data)
        bvh = BVHTree.FromPolygons([Vector(x) for x in V], [p.vertices for p in ob.data.polygons])
        data.append((V, tris_of(ob.data), bvh))
    for key, (src, dst, seed) in (("retopo_to_source", (0, 1, 1)), ("source_to_retopo", (1, 0, 2))):
        d = one_way(surface_samples(data[src][0], data[src][1], n, seed), data[dst][2])
        out[key] = {"mean": round(float(d.mean()), 5), "p95": round(float(np.percentile(d, 95)), 5),
                    "max": round(float(d.max()), 5)}
    h95 = max(out["retopo_to_source"]["p95"], out["source_to_retopo"]["p95"])
    hm = max(out["retopo_to_source"]["max"], out["source_to_retopo"]["max"])
    out.update({"samples": n, "h95_pct_len": round(100 * h95 / scale, 3), "max_pct_len": round(100 * hm / scale, 3)})
    return out


def self_intersections(ob, V, faces, bands, axis, labels, names):
    """Faces whose BVH boxes/triangles overlap another face of the same mesh, in all + where (band, label)."""
    tree = BVHTree.FromPolygons([Vector(x) for x in V], faces, all_triangles=False)
    pairs = tree.overlap(tree)
    fids = sorted({i for pr in pairs for i in pr})
    rep = {"pairs": len(pairs), "faces": len(fids), "face_share": round(len(fids) / max(1, len(faces)), 5)}
    if fids:
        cent = np.array([V[faces[i]].mean(0) for i in fids])
        ax = "xyz".index(axis)
        lo, hi = float(V[:, ax].min()), float(V[:, ax].max())
        b = np.clip(((cent[:, ax] - lo) / max(hi - lo, 1e-12) * bands).astype(int), 0, bands - 1)
        rep["by_band"] = [int((b == k).sum()) for k in range(bands)]
        if labels is not None:
            fl = MT.nearest_labels(cent, labels[0], labels[1])
            rep["by_label"] = {names[int(k)]: int((fl == k).sum()) for k in np.unique(fl)}
    else:
        rep["by_band"] = [0] * bands
    return rep


def stage_build():
    out = os.path.abspath(opt("--out"))
    name = opt("--name")
    bands = int(opt("--bands", "10"))
    samples = int(opt("--samples", "40000"))
    files = {"blend": f"{name}_retopo.blend", "glb": f"{name}_retopo.glb", "obj": f"{name}_retopo.obj",
             "json": "retopo.json"}
    for f in files.values():
        if os.path.exists(os.path.join(out, f)):
            raise SystemExit(f"refusing: {os.path.join(out, f)} exists (nothing is overwritten)")
    os.makedirs(out, exist_ok=True)
    t0 = time.time()
    labels, names, drop_ids = None, [], set()
    if opt("--labels"):
        z = np.load(opt("--labels"), allow_pickle=False)
        names = [str(x) for x in z["names"]]
        labels = (z["V"].astype(np.float64), z["label"].astype(np.int64))
        want = [x for x in (opt("--drop-labels") or "").split(",") if x]
        missing = [x for x in want if x not in names]
        if missing:
            raise SystemExit(f"--drop-labels {','.join(missing)}: not in {opt('--labels')} ({', '.join(names)})")
        drop_ids = {names.index(x) for x in want}
    src = load_source_any()
    sV, _ = mesh_arrays(src.data)
    scale = float(np.ptp(sV, axis=0).max()) or 1.0
    V, faces = MT.read_obj(OBJ)
    rep = {"tool": "tools/blender/retopo_bpy.py build", "blender": bpy.app.version_string, "src": SRC,
           "object": src.get("source_object") or OBJECT, "remeshed_obj": OBJ, "name": name,
           "source": {"verts": len(src.data.vertices), "faces": len(src.data.polygons), "bbox": bbox(sV)},
           "remeshed": MT.topo(V, faces), "cleanup": {}, "notes": []}
    say(f"remeshed: {rep['remeshed']['faces']} faces ({rep['remeshed']['quads']} quads), "
        f"{rep['remeshed']['boundary_edges']} boundary edges, {rep['remeshed']['islands']} island(s)")
    me = bpy.data.meshes.new(f"{name}_retopo")
    me.from_pydata(V.tolist(), [], faces)
    me.update()
    bm = bmesh.new()
    bm.from_mesh(me)
    cleanup(bm, rep["cleanup"], labels, drop_ids, "--keep-ngons" in argv)
    bm.to_mesh(me)
    bm.free()
    me.update()
    me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), bool))
    ob = bpy.data.objects.new(f"{name}_retopo", me)
    bpy.context.scene.collection.objects.link(ob)
    V, faces = mesh_arrays(me)
    rep["topo"] = MT.topo(V, faces)
    rep["valence"] = MT.valence(V, faces)
    rep["density"] = MT.density_bands(V, faces, bands=bands)
    if labels is not None:
        vl = MT.nearest_labels(V, labels[0], labels[1])
        rep["density"]["regions"] = MT.density_regions(V, faces, vl, names)
        for i, n_ in enumerate(names):          # part_<label> vertex groups, as the experiment's production body
            idx = np.nonzero(vl == i)[0].tolist()
            if idx and i:
                ob.vertex_groups.new(name=f"part_{n_}").add(idx, 1.0, "REPLACE")
    rep["self_intersections"] = self_intersections(ob, V, faces, bands, rep["density"]["axis"], labels, names)
    rep["hausdorff"] = hausdorff(ob, src, samples, scale)
    rep["bbox"] = bbox(V)
    t = rep["topo"]
    say(f"retopo: {t['faces']} faces ({t['quads']} quads), " + ("manifold" if t["manifold"] else "NOT manifold")
        + f", {t['islands']} island(s), {rep['self_intersections']['faces']} self-intersecting faces, "
          f"h95 {rep['hausdorff']['h95_pct_len']} % of the length")
    MT.write_obj(os.path.join(out, files["obj"]), V, faces)
    activate(ob)
    kw = dict(filepath=os.path.join(out, files["glb"]), export_format="GLB", use_selection=True, export_apply=True,
              export_yup=True)
    try:
        bpy.ops.export_scene.gltf(export_materials="NONE", **kw)
    except TypeError:
        bpy.ops.export_scene.gltf(**kw)
    col = bpy.data.collections.new("source")
    bpy.context.scene.collection.children.link(col)
    for c in list(src.users_collection):
        c.objects.unlink(src)
    col.objects.link(src)
    src.hide_render = src.hide_viewport = True
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, files["blend"]), compress=True)
    rep["files"] = files
    rep["seconds"] = round(time.time() - t0, 1)
    rep["env_gpu_held"] = os.environ.get("FILM_GPU_HELD")
    with open(os.path.join(out, files["json"]), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    say(f"done in {rep['seconds']} s")


if STAGE == "export":
    stage_export()
elif STAGE == "build":
    stage_build()
else:
    raise SystemExit(f"--stage {STAGE!r}: export or build")
