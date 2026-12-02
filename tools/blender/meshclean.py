"""Inside Blender 5.x (headless): clean a raw image-to-3D blank WITHOUT changing its shape (phôi là chính, issue #97).
Run by tools/blender/blender.py mesh-clean, never by hand:

  blender -b --factory-startup --python-exit-code 1 -P tools/blender/meshclean.py -- --glb RAW.glb --out DIR
          --name NAME [--min-island 0.002] [--merge-dist 3e-5] [--hole-sides 24] [--keep-zone zones.json]
          [--keep-min-verts 30]

1. import the GLB, join its meshes, apply transforms (Blender axes: Z up);
2. drop the loose parts under --min-island of the vertices (debris of broken thin parts; the largest part always
   stays). With --keep-zone zones.json a small part whose centre lies in a zone and that has at least
   --keep-min-verts vertices stays in the mesh too (#223: loose whiskers and mane locks of the head are detail, not
   debris; clean.json "islands.kept_in_zone");
3. merge doubles closer than --merge-dist (the surface-net seams), dissolve zero-area faces, delete loose vertices,
   wire edges and duplicate faces;
4. fill holes of at most --hole-sides edges (0 = none), recalculate normals (outside);
5. NO remesh, NO smoothing, NO decimate: every kept vertex stays where it was (max_shift in clean.json = how far the
   merge moved one, at most --merge-dist);
6. write DIR/<NAME>_clean.glb (shape only), DIR/<NAME>_clean.blend (the clean mesh + the raw mesh hidden in collection
   "source") and DIR/clean.json (counts per step, holes filled, non-manifold edges left, seconds, Blender version).
Existing files are never replaced (exit 1). Progress lines start with "film-blender: ".
Adapted from the owner's trial scripts than-long-p1/p1_01_prep.py and phoi-first/phoi_test.py (projects/.../
film3d-blender/, the lab's own code): the clean steps; import/join as tools/blender/meshprep.py.
"""
import importlib.util
import json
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


GLB = os.path.abspath(opt("--glb"))
OUT = os.path.abspath(opt("--out"))
NAME = opt("--name") or os.path.splitext(os.path.basename(GLB))[0]
MIN_ISLAND = float(opt("--min-island", "0.002"))
MERGE = float(opt("--merge-dist", "3e-5"))
SIDES = int(opt("--hole-sides", "24"))
KEEP_ZONE = opt("--keep-zone")
KEEP_MIN = int(opt("--keep-min-verts", "30"))
FILES = {"glb": f"{NAME}_clean.glb", "blend": f"{NAME}_clean.blend", "json": "clean.json"}


def zone_keep(V, lab, ids, cnt, keep_ids):
    """Component ids under the size limit that --keep-zone saves (centre of the part's bounding box in a zone)."""
    if not KEEP_ZONE:
        return np.zeros(0, ids.dtype), []
    sp = importlib.util.spec_from_file_location("film_meshclean_meshtopo", os.path.join(HERE, "meshtopo.py"))
    mt = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mt)
    zones = mt.load_zones(KEEP_ZONE)
    out, info = [], []
    for i, c in zip(ids, cnt):
        if c < KEEP_MIN or i in keep_ids:
            continue
        P = V[lab == i]
        centre = (P.min(0) + P.max(0)) / 2
        if mt.in_zones(centre[None], zones)[0]:
            out.append(i)
            info.append({"verts": int(c), "size": round(float(np.ptp(P, axis=0).max()), 5),
                         "centre": [round(float(x), 5) for x in centre]})
    return np.array(out, ids.dtype), info


def components(n, edges):
    sp = importlib.util.spec_from_file_location("film_meshclean_meshcheck", os.path.join(HERE, "meshcheck.py"))
    mc = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mc)
    return mc.components(n, edges)


def activate(ob):
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob


def import_glb():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    bpy.ops.import_scene.gltf(filepath=GLB)
    obs = [o for o in sc.objects if o.type == "MESH"]
    if not obs:
        raise SystemExit(f"no mesh in {GLB}")
    bpy.ops.object.select_all(action="DESELECT")
    for o in obs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = obs[0]
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    if len(obs) > 1:
        bpy.ops.object.join()
    ob = bpy.context.view_layer.objects.active
    for o in [o for o in sc.objects if o.type != "MESH"]:
        bpy.data.objects.remove(o, do_unlink=True)
    activate(ob)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    ob.rotation_mode = "XYZ"
    return ob


def counts(bm):
    nm = sum(1 for e in bm.edges if not e.is_manifold)
    bd = sum(1 for e in bm.edges if e.is_boundary)
    tris = sum(len(f.verts) - 2 for f in bm.faces)
    return {"verts": len(bm.verts), "faces": len(bm.faces), "tris": tris, "boundary_edges": bd,
            "non_manifold_edges": nm}


def clean(ob, rep):
    me = ob.data
    n0 = len(me.vertices)
    V0 = np.empty(n0 * 3)
    me.vertices.foreach_get("co", V0)
    V0 = V0.reshape(-1, 3)
    E = np.empty(len(me.edges) * 2, np.int64)
    me.edges.foreach_get("vertices", E)
    # loose parts are counted on the mesh welded by exact position: a GLB with UVs (Pixal3D, TRELLIS) splits its
    # vertices along every UV seam, and each UV chart then read as a "loose part" under --min-island (#223: 99 % of
    # the Chuc Long blank was dropped as debris). Nothing is welded here; the merge below does that.
    _, weld = np.unique(V0, axis=0, return_inverse=True)
    weld = weld.reshape(-1)
    lab = components(int(weld.max()) + 1 if n0 else 0, weld[E.reshape(-1, 2)])[weld]
    ids, cnt = np.unique(lab, return_counts=True)
    keep_ids = ids[(cnt >= MIN_ISLAND * n0) | (cnt == cnt.max())] if MIN_ISLAND > 0 else ids
    zone_ids, zone_info = zone_keep(V0, lab, ids, cnt, set(keep_ids.tolist()))
    keep_ids = np.concatenate([keep_ids, zone_ids]) if len(zone_ids) else keep_ids
    keep = np.isin(lab, keep_ids)
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    rep["stages"]["import"] = counts(bm)
    t = time.time()
    bmesh.ops.delete(bm, geom=[bm.verts[i] for i in np.nonzero(~keep)[0]], context="VERTS")
    rep["stages"]["islands"] = {"parts": int(len(ids)), "kept": int(len(keep_ids)),
                                "removed": int(len(ids) - len(keep_ids)), "removed_verts": int((~keep).sum()),
                                "min_share": MIN_ISLAND}
    if KEEP_ZONE:
        rep["stages"]["islands"].update({"keep_zone": KEEP_ZONE, "keep_min_verts": KEEP_MIN,
                                         "kept_in_zone": zone_info})
    say(f"loose parts: {len(ids)}, kept {len(keep_ids)}, removed {(~keep).sum()} verts")
    before = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=MERGE)
    rep["stages"]["merge"] = {"merged_verts": before - len(bm.verts), "dist": MERGE}
    nf = len(bm.faces)
    bmesh.ops.dissolve_degenerate(bm, dist=MERGE * 0.01, edges=bm.edges)
    wire = [e for e in bm.edges if not e.link_faces]
    bmesh.ops.delete(bm, geom=wire, context="EDGES_FACES")
    loose_v = [v for v in bm.verts if not v.link_faces]
    bmesh.ops.delete(bm, geom=loose_v, context="VERTS")
    bm.verts.index_update()
    seen, dup = set(), []
    for f in bm.faces:
        k = tuple(sorted(v.index for v in f.verts))
        if k in seen:
            dup.append(f)
        else:
            seen.add(k)
    bmesh.ops.delete(bm, geom=dup, context="FACES_ONLY")
    rep["stages"]["tidy"] = {"degenerate_faces": nf - len(bm.faces) - len(dup), "wire_edges": len(wire),
                             "loose_verts": len(loose_v), "duplicate_faces": len(dup)}
    holes = {"sides": SIDES, "filled": 0, "boundary_before": sum(1 for e in bm.edges if e.is_boundary)}
    if SIDES > 0:
        bd = [e for e in bm.edges if e.is_boundary]
        if bd:
            try:
                res = bmesh.ops.holes_fill(bm, edges=bd, sides=SIDES)
                holes["filled"] = len(res.get("faces", []))
            except (RuntimeError, ValueError) as e:
                rep["notes"].append(f"holes_fill failed ({e}): holes left open")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    rep["stages"]["holes"] = holes
    rep["stages"]["final"] = counts(bm)
    rep["seconds"]["clean"] = round(time.time() - t, 1)
    bm.to_mesh(me)
    bm.free()
    me.update()
    sm = np.ones(len(me.polygons), bool)
    me.polygons.foreach_set("use_smooth", sm)
    # max_shift: how far a kept vertex moved (only the merge moves one, by at most MERGE)
    from mathutils import kdtree
    n1 = len(me.vertices)
    V1 = np.empty(n1 * 3)
    me.vertices.foreach_get("co", V1)
    V1 = V1.reshape(-1, 3)
    kd = kdtree.KDTree(n1)
    for i, p in enumerate(V1):
        kd.insert(p, i)
    kd.balance()
    shift = 0.0
    for p in V0[keep]:
        shift = max(shift, kd.find(p)[2])
    rep["max_shift"] = shift
    say(f"clean: {rep['stages']['final']['tris']} tris, {rep['stages']['final']['non_manifold_edges']} non-manifold "
        f"edges left, holes filled {holes['filled']}, max shift {shift:.3g}")


def export_glb(ob, path):
    activate(ob)
    kw = dict(filepath=path, export_format="GLB", use_selection=True, export_apply=True, export_yup=True)
    try:
        bpy.ops.export_scene.gltf(export_materials="NONE", **kw)
    except TypeError:
        bpy.ops.export_scene.gltf(**kw)


def main():
    for f in FILES.values():
        if os.path.exists(os.path.join(OUT, f)):
            raise SystemExit(f"refusing: {os.path.join(OUT, f)} exists (nothing is overwritten)")
    os.makedirs(OUT, exist_ok=True)
    t0 = time.time()
    rep = {"tool": "tools/blender/meshclean.py", "blender": bpy.app.version_string, "glb": GLB, "name": NAME,
           "stages": {}, "seconds": {}, "notes": []}
    raw = import_glb()
    raw.name = f"{NAME}_raw"
    rep["seconds"]["import"] = round(time.time() - t0, 1)
    ob = raw.copy()
    ob.data = raw.data.copy()
    ob.name = f"{NAME}_clean"
    bpy.context.scene.collection.objects.link(ob)
    clean(ob, rep)
    export_glb(ob, os.path.join(OUT, FILES["glb"]))
    src = bpy.data.collections.new("source")
    bpy.context.scene.collection.children.link(src)
    for c in list(raw.users_collection):
        c.objects.unlink(raw)
    src.objects.link(raw)
    raw.hide_render = raw.hide_viewport = True
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, FILES["blend"]), compress=True)
    rep["files"] = FILES
    rep["seconds"]["total"] = round(time.time() - t0, 1)
    with open(os.path.join(OUT, FILES["json"]), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    say(f"done in {rep['seconds']['total']} s")


main()
