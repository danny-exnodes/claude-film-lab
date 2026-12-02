"""Inside Blender 5.x (headless): turn a raw image-to-3D GLB (Hunyuan3D: a triangle soup, not watertight, loose debris)
into a sculpt blank. Run by tools/blender/blender.py mesh-prep, never by hand:

  blender -b --factory-startup --python-exit-code 1 -P tools/blender/meshprep.py -- --glb RAW.glb --out DIR
          --name NAME [--voxel auto|SIZE|0] [--quad-faces N] [--decimate N] [--min-island F]
          [--keep-zone zones.json] [--keep-min-verts 30]

1. import the GLB, join its meshes, apply transforms (Blender axes: Z up; the concept view is seen from -Y);
2. fill the open boundary loops (#189: the voxel remesh is an OpenVDB level set, an open mesh has no inside; a box with
   one triangle missing came back empty or in shreds, depending on how the voxel grid fell), then voxel remesh (Remesh
   modifier, VOXEL; auto size = longest side / 300, ~1.3 cm on a 4 m creature): closes the surface-net seams, one
   manifold skin (prep.json "holes");
3. drop loose parts smaller than F (share of the vertices, default 0.002): debris of broken thin parts. With
   --keep-zone zones.json (#223: a 60 m dragon lost 11 of 17 loose pieces here, two of them whiskers 5.9 m and 4.9 m
   long) a small loose part whose centre lies in a zone and that has at least --keep-min-verts vertices is NOT
   deleted: it goes to the object <NAME>_loose (collection "loose", file <NAME>_loose.glb), outside the retopology,
   to be re-attached or turned into groom guides (prep.json "islands.kept_loose");
4. retopology: QuadriFlow to N quads (default 20000; edge flow, no rig loops yet), or --decimate N triangles, or
   neither (--quad-faces 0); QuadriFlow that fails falls back to decimate (prep.json says so). Before QuadriFlow the
   mesh is scaled to a 50-unit longest side and vertices closer than 2e-4 there are merged (#200: Blender rejects
   edges within 1e-4 per axis as "needs to be manifold"), then scaled back (prep.json "quadriflow_prep");
5. write DIR/<NAME>_prep.glb (shape only), DIR/<NAME>_prep.blend (the prep mesh with a clay material + the raw mesh
   hidden in collection "source", the bake source) and DIR/prep.json (counts per stage, seconds, Blender version).
Existing files are never replaced (exit 1). Progress lines start with "film-blender: ".
Adapted from the owner's trial script blender_h3d.py (projects/.../film3d-blender/hunyuan3d/, the lab's own code):
import/join/transform handling; the remesh steps are new.
"""
import json
import os
import sys
import time

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def opt(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


def say(msg):
    print(f"film-blender: {msg}", flush=True)


GLB = os.path.abspath(opt("--glb"))
OUT = os.path.abspath(opt("--out"))
NAME = opt("--name") or os.path.splitext(os.path.basename(GLB))[0]
VOXEL = opt("--voxel", "auto")
QUAD = int(opt("--quad-faces", "20000"))
DEC = int(opt("--decimate", "0"))
MIN_ISLAND = float(opt("--min-island", "0.002"))
KEEP_ZONE = opt("--keep-zone")
KEEP_MIN = int(opt("--keep-min-verts", "30"))
FILES = {"glb": f"{NAME}_prep.glb", "blend": f"{NAME}_prep.blend", "json": "prep.json"}
LOOSE_GLB = f"{NAME}_loose.glb"


def keep_zones():
    """The zones of --keep-zone and tools/blender/meshtopo.in_zones (numpy only), or (None, None)."""
    if not KEEP_ZONE:
        return None, None
    import importlib.util
    sp = importlib.util.spec_from_file_location("film_meshprep_meshtopo",
                                                os.path.join(os.path.dirname(os.path.abspath(__file__)), "meshtopo.py"))
    mt = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mt)
    return mt.load_zones(KEEP_ZONE), mt.in_zones


def counts(ob):
    import numpy as np
    me = ob.data
    lt = np.zeros(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("loop_total", lt)
    return {"verts": len(me.vertices), "faces": len(me.polygons), "tris": int((lt - 2).sum()),
            "quads": int((lt == 4).sum()), "dims": [round(x, 4) for x in ob.dimensions]}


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
    for o in [o for o in sc.objects if o.type != "MESH"]:      # the glTF hierarchy's empties
        bpy.data.objects.remove(o, do_unlink=True)
    activate(ob)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    ob.rotation_mode = "XYZ"            # the importer leaves QUATERNION: a later rotation_euler would be ignored
    ob.data.materials.clear()
    attrs = ob.data.attributes          # projected colours of the raw mesh mean nothing after a remesh
    for name in [a.name for a in attrs if a.name.startswith(("Color", "Col")) and not a.is_internal]:
        attrs.remove(attrs[name])
    return ob


def apply_modifier(ob, kind, **props):
    m = ob.modifiers.new(kind.title(), kind)
    for k, v in props.items():
        setattr(m, k, v)
    activate(ob)
    bpy.ops.object.modifier_apply(modifier=m.name)


def drop_islands(ob, share):
    """Separate loose parts, delete those under `share` of the vertices, join the rest. -> (object, kept, removed,
    removed verts, loose object or None, [kept loose parts]). A small part inside a --keep-zone is kept apart."""
    import numpy as np
    zones, in_zones = keep_zones()
    total = len(ob.data.vertices)
    activate(ob)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.separate(type="LOOSE")
    bpy.ops.object.mode_set(mode="OBJECT")
    parts = [o for o in bpy.context.selected_objects if o.type == "MESH"]
    parts.sort(key=lambda o: len(o.data.vertices), reverse=True)
    keep = [o for i, o in enumerate(parts) if i == 0 or len(o.data.vertices) >= share * total]
    gone = [o for o in parts if o not in keep]
    saved, info = [], []
    if zones:
        for o in gone:
            co = np.empty(len(o.data.vertices) * 3)
            o.data.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            centre = (co.min(0) + co.max(0)) / 2
            if len(co) >= KEEP_MIN and in_zones(centre[None], zones)[0]:
                saved.append(o)
                info.append({"verts": len(co), "size": round(float(np.ptp(co, axis=0).max()), 5),
                             "centre": [round(float(x), 5) for x in centre]})
        gone = [o for o in gone if o not in saved]
    removed_verts = sum(len(o.data.vertices) for o in gone)
    for o in gone:
        bpy.data.objects.remove(o, do_unlink=True)
    loose = None
    if saved:
        bpy.ops.object.select_all(action="DESELECT")
        for o in saved:
            o.select_set(True)
        bpy.context.view_layer.objects.active = saved[0]
        if len(saved) > 1:
            bpy.ops.object.join()
        loose = bpy.context.view_layer.objects.active
        loose.name = f"{NAME}_loose"
    bpy.ops.object.select_all(action="DESELECT")
    for o in keep:
        o.select_set(True)
    bpy.context.view_layer.objects.active = keep[0]
    if len(keep) > 1:
        bpy.ops.object.join()
    return bpy.context.view_layer.objects.active, len(keep), len(gone), removed_verts, loose, info


def fill_holes(ob):
    """Issue #189: cap every open boundary loop before the voxel remesh. Blender's voxel remesh builds an OpenVDB level
    set: through a hole the inside floods as 'outside', and the part comes back empty or as shreds (the result changes
    with the voxel grid alignment), so the largest part could vanish and a piece of debris be kept as the model. The
    caps are triangulated; an edge that cannot be capped stays open and is counted. -> report dict."""
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    if any(e.is_boundary for e in bm.edges):
        # a glTF with its vertices split per face is all boundary: weld first, or every triangle would get a cap
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=(max(ob.dimensions) or 1.0) * 1e-6)
    open_edges = [e for e in bm.edges if e.is_boundary]
    rep = {"boundary_edges_before": len(open_edges), "faces_added": 0, "boundary_edges_after": len(open_edges)}
    if open_edges:
        caps = bmesh.ops.holes_fill(bm, edges=open_edges, sides=0)["faces"]
        tris = bmesh.ops.triangulate(bm, faces=caps)["faces"] if caps else []
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        rep["faces_added"] = len(tris)
        rep["boundary_edges_after"] = sum(1 for e in bm.edges if e.is_boundary)
        bm.to_mesh(ob.data)
        ob.data.update()
    bm.free()
    return rep


QF_NORM = 50.0          # QuadriFlow runs with the longest side scaled to this many units, then scaled back
QF_MERGE = 2e-4         # merge distance in that frame (4e-6 of the longest side; the auto voxel is 1/300 of it)
QF_CLOSE = 1e-4         # Blender's per-axis limit (compare_v3v3 in object_remesh.cc, mesh_is_manifold_consistent)


def close_pairs(bm, limit=QF_CLOSE):
    """Edges whose two vertices are within `limit` on every axis: what QuadriFlow rejects."""
    return sum(1 for e in bm.edges if all(abs(a - b) <= limit for a, b in zip(e.verts[0].co, e.verts[1].co)))


def quadriflow_prep(ob):
    """Issue #200: Blender 5.3 QuadriFlow cancels with a misleading 'needs to be manifold' when two linked vertices
    lie within 1e-4 (object units, per axis); the voxel remesh leaves a few such edges, so mesh-prep always fell back
    to decimate. Scale the mesh so its longest side is QF_NORM (the limit is absolute: a small model would trip it on
    every edge), merge vertices closer than QF_MERGE, and return the factor to undo after QuadriFlow + a report."""
    import bmesh
    from mathutils import Matrix
    longest = max(ob.dimensions) or 1.0
    k = QF_NORM / longest
    ob.data.transform(Matrix.Scale(k, 4))
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    before_v, before_pairs = len(bm.verts), close_pairs(bm)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=QF_MERGE)
    rep = {"scale": round(k, 6), "merge_dist_units": QF_MERGE, "merge_dist_m": round(QF_MERGE / k, 8),
           "close_pairs_before": before_pairs, "close_pairs_left": close_pairs(bm),
           "verts_merged": before_v - len(bm.verts),
           "nonmanifold_edges_after": sum(1 for e in bm.edges if not e.is_manifold)}
    bm.to_mesh(ob.data)
    bm.free()
    ob.data.update()
    return k, rep


def unscale(ob, k):
    from mathutils import Matrix
    ob.data.transform(Matrix.Scale(1.0 / k, 4))
    ob.data.update()
    bpy.context.view_layer.update()     # ob.dimensions (prep.json, the GLB) reads the evaluated bounding box


def clay(ob):
    m = bpy.data.materials.new("Clay")
    m.use_nodes = True
    p = m.node_tree.nodes.get("Principled BSDF")
    if p:
        p.inputs["Base Color"].default_value = (0.49, 0.45, 0.40, 1.0)
        p.inputs["Roughness"].default_value = 0.55
    ob.data.materials.clear()
    ob.data.materials.append(m)


def export_glb(ob, path):
    activate(ob)
    kw = dict(filepath=path, export_format="GLB", use_selection=True, export_apply=True, export_yup=True)
    try:
        bpy.ops.export_scene.gltf(export_materials="NONE", **kw)
    except TypeError:                   # an exporter without that option
        bpy.ops.export_scene.gltf(**kw)


def main():
    for f in FILES.values():
        if os.path.exists(os.path.join(OUT, f)):
            raise SystemExit(f"refusing: {os.path.join(OUT, f)} exists (nothing is overwritten)")
    os.makedirs(OUT, exist_ok=True)
    t0 = time.time()
    rep = {"tool": "tools/blender/meshprep.py", "blender": bpy.app.version_string, "glb": GLB, "name": NAME,
           "stages": {}, "seconds": {}, "notes": []}
    raw = import_glb()
    raw.name = f"{NAME}_raw"
    loose = None
    rep["stages"]["import"] = counts(raw)
    rep["seconds"]["import"] = round(time.time() - t0, 1)
    say(f"imported {rep['stages']['import']['tris']} tris, {rep['stages']['import']['verts']} verts")
    ob = raw.copy()
    ob.data = raw.data.copy()
    ob.name = f"{NAME}_prep"
    bpy.context.scene.collection.objects.link(ob)
    longest = max(ob.dimensions) or 1.0
    voxel = longest / 300.0 if VOXEL == "auto" else float(VOXEL)
    rep["voxel_size"] = round(voxel, 6)
    if voxel > 0:
        t = time.time()
        rep["holes"] = fill_holes(ob)
        if rep["holes"]["boundary_edges_before"]:
            say(f"holes: {rep['holes']['boundary_edges_before']} open edges, {rep['holes']['faces_added']} cap faces, "
                f"{rep['holes']['boundary_edges_after']} left open")
        apply_modifier(ob, "REMESH", mode="VOXEL", voxel_size=voxel, adaptivity=0.0, use_smooth_shade=True)
        rep["stages"]["voxel"] = counts(ob)
        rep["seconds"]["voxel"] = round(time.time() - t, 1)
        say(f"voxel remesh {voxel:.5g}: {rep['stages']['voxel']['faces']} faces")
    if MIN_ISLAND > 0:
        t = time.time()
        ob, kept, removed, rv, loose, kept_loose = drop_islands(ob, MIN_ISLAND)
        rep["stages"]["islands"] = {"kept": kept, "removed": removed, "removed_verts": rv, "min_share": MIN_ISLAND}
        if KEEP_ZONE:
            rep["stages"]["islands"].update({"keep_zone": KEEP_ZONE, "keep_min_verts": KEEP_MIN,
                                             "kept_loose": kept_loose})
            say(f"loose parts kept apart (--keep-zone): {len(kept_loose)}")
        rep["seconds"]["islands"] = round(time.time() - t, 1)
        say(f"loose parts: kept {kept}, removed {removed} ({rv} verts)")
    ob.name = f"{NAME}_prep"
    t = time.time()
    method, target = "none", None
    if DEC > 0:
        method, target = "decimate", DEC
    elif QUAD > 0:
        method, target = "quadriflow", QUAD
        k, rep["quadriflow_prep"] = quadriflow_prep(ob)
        say(f"quadriflow prep: merged {rep['quadriflow_prep']['verts_merged']} verts "
            f"({rep['quadriflow_prep']['close_pairs_before']} too-short edges)")
        before = len(ob.data.polygons)
        activate(ob)
        try:
            res = bpy.ops.object.quadriflow_remesh(mode="FACES", target_faces=QUAD, use_mesh_symmetry=False,
                                                   use_preserve_sharp=False, use_preserve_boundary=False,
                                                   smooth_normals=True, seed=0)
            ok = "FINISHED" in res and 0 < len(ob.data.polygons) != before
        except (RuntimeError, TypeError) as e:
            ok, res = False, str(e).strip().splitlines()[-1:]
        unscale(ob, k)
        if not ok:
            rep["notes"].append(f"QuadriFlow failed ({res}): decimated to {QUAD * 2} triangles instead")
            say(rep["notes"][-1])
            method, target = "decimate (quadriflow failed)", QUAD * 2
    if method.startswith("decimate"):
        tris = counts(ob)["tris"]
        apply_modifier(ob, "DECIMATE", decimate_type="COLLAPSE", ratio=min(1.0, target / max(1, tris)))
    rep["retopo"] = {"method": method, "target": target}
    rep["seconds"]["retopo"] = round(time.time() - t, 1)
    for p in ob.data.polygons:
        p.use_smooth = True
    rep["stages"]["final"] = counts(ob)
    say(f"retopo {method}: {rep['stages']['final']['faces']} faces ({rep['stages']['final']['quads']} quads)")
    clay(ob)
    if loose is not None:
        if os.path.exists(os.path.join(OUT, LOOSE_GLB)):
            raise SystemExit(f"refusing: {os.path.join(OUT, LOOSE_GLB)} exists (nothing is overwritten)")
        clay(loose)
        export_glb(loose, os.path.join(OUT, LOOSE_GLB))
        lc = bpy.data.collections.new("loose")
        bpy.context.scene.collection.children.link(lc)
        for c in list(loose.users_collection):
            c.objects.unlink(loose)
        lc.objects.link(loose)
        rep["loose"] = {"glb": LOOSE_GLB, "object": loose.name, **counts(loose)}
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
