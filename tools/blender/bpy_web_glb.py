"""GLB for the web, inside Blender 5.x (CPU only: no render, no GPU). Run by tools/blender/web_glb.py export and by
tools/review/bpy_export_glb.py (the review watcher); imports tools/blender/web_glb.py for the maths.

    blender -b --factory-startup <file.blend> --python-exit-code 1 -P tools/blender/bpy_web_glb.py --
            [--full <x.glb>] [--preview <x_preview.glb> --max-tris 300000 --texture-size 1024 --image-format webp
            --compress draco|meshopt|none [--ktx2] --lod auto|off --hair drop|ribbons --hair-max 3000
            --proxy-from 64 --proxy-tris 1500 --gpu-instances auto|on|off --clamp-heightfield auto|off]
            [--animations auto|on|off] [--collection C] [--mesh-report <x_mesh.json>] [--stats <out.json>]
            [--motion <motion_check.json>] [--skip-if <fingerprint>] [--import-glb <file.glb>] [--decimate R]

--full     every object of the scene (or of --collection) as saved: modifiers applied, cameras/lights left out,
           actions with skins and shape keys when the objects have any (--animations auto), else posed armatures
           baked into the mesh (the old watcher export); *_LOD<n> collections left out. --decimate R: Decimate modifier
           (collapse) on every mesh first (legacy watcher flag).
--preview  the light copy. Static scene: a temporary scene built from the depsgraph instances (one mesh per unique
           source, its placements as linked duplicates; meshes used >= 16 times as EXT_mesh_gpu_instancing under an
           Empty), heightfield sentinel vertices clamped, stray instances dropped, triangle targets from
           web_glb.allocate (instances counted, proxies first), weld then Decimate, voxel remesh when Decimate is stuck.
           Animated objects: the originals with temporary Decimate modifiers on top of the stack (not on meshes with
           shape keys), actions exported with skins. <X>_LOD1 collections replace <X>; hair curves dropped and counted,
           or (--hair ribbons) Curve to Mesh ribbons of at most --hair-max strands. Textures copied in memory, scaled
           to --texture-size, exported as WebP q80; Draco or meshopt from Blender's own encoders.
Nothing is saved: the .blend is never written. Writes the GLB(s), the mesh sidecar (web_glb.mesh_report of the full
evaluated meshes) and the stats JSON (--stats, default <first output>.json): the old watcher keys objects, verts, faces,
tris, decimate plus fingerprint, rendered_tris, instances, ratios, fallback, lod, textures, compress, dropped, actions,
animated, seconds, warnings. --skip-if FP: when the content fingerprint is FP only {"unchanged": true, "fingerprint"}
is written.
"""
import hashlib
import json
import math
import os
import re
import sys
import time

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import web_glb  # noqa: E402

LOD_RE = re.compile(r"^(?P<base>.+)_LOD(?P<n>\d+)$", re.I)
SKIP_TYPES = {"CAMERA", "LIGHT", "LIGHT_PROBE", "SPEAKER", "LATTICE"}
MESHLIKE = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
GPU_INSTANCE_MIN = 16
CLAMP_K = 20.0
CLAMP_SHARE = 0.001


# --- arguments ---------------------------------------------------------------------------------------------------------
def parse(argv):
    import argparse
    p = argparse.ArgumentParser(prog="bpy_web_glb.py")
    p.add_argument("--full")
    p.add_argument("--preview")
    p.add_argument("--max-tris", type=int, default=web_glb.PREVIEW_TRIS)
    p.add_argument("--texture-size", type=int, default=1024)
    p.add_argument("--image-format", choices=("webp", "jpeg", "auto"), default="webp")
    p.add_argument("--compress", choices=("draco", "meshopt", "none"), default="draco")
    p.add_argument("--ktx2", action="store_true")
    p.add_argument("--lod", choices=("auto", "off"), default="auto")
    p.add_argument("--hair", choices=("drop", "ribbons"), default="drop")
    p.add_argument("--hair-max", type=int, default=3000)
    p.add_argument("--proxy-from", type=int, default=64)
    p.add_argument("--proxy-tris", type=int, default=1500)
    p.add_argument("--gpu-instances", choices=("auto", "on", "off"), default="auto")
    p.add_argument("--clamp-heightfield", choices=("auto", "off"), default="auto")
    p.add_argument("--animations", choices=("auto", "on", "off"), default="auto")
    p.add_argument("--collection")
    p.add_argument("--mesh-report")
    p.add_argument("--stats")
    p.add_argument("--motion")
    p.add_argument("--skip-if")
    p.add_argument("--import-glb")
    p.add_argument("--decimate", type=float, default=1.0)
    return p.parse_args(argv)


# --- collecting --------------------------------------------------------------------------------------------------------
def _all_collections(root):
    out, stack = [], [root]
    while stack:
        c = stack.pop()
        out.append(c)
        stack.extend(c.children)
    return out


def lod_collections(scene):
    """{base name: {n: collection}} of the <X>_LOD<n> collections of the scene."""
    out = {}
    for c in _all_collections(scene.collection):
        m = LOD_RE.match(c.name)
        if m:
            out.setdefault(m.group("base"), {})[int(m.group("n"))] = c
    return out


def collect(scene, collection=None, lod=False):
    """(objects to export, lod note). Cameras/lights, render-disabled objects and objects outside the view layer are
    left out; objects only in *_LOD<n> collections are left out, unless lod: then <X>_LOD1 replaces <X>."""
    if collection:
        coll = bpy.data.collections.get(collection)
        if coll is None:
            raise SystemExit(f"bpy_web_glb: no collection {collection!r} in this .blend")
        base = list(coll.all_objects)
    else:
        base = list(scene.objects)
    lods = lod_collections(scene)
    lod_members = {o.name for d in lods.values() for c in d.values() for o in c.all_objects}
    note = None
    chosen = [o for o in base if o.name not in lod_members or
              any(not LOD_RE.match(c.name) for c in o.users_collection)]
    if lod:
        swap = {b: d[1] for b, d in lods.items() if 1 in d and bpy.data.collections.get(b) is not None}
        if collection and collection in swap:
            chosen = list(swap[collection].all_objects)
            note = swap[collection].name
        elif not collection:
            for b, c in swap.items():
                drop = {o.name for o in bpy.data.collections[b].all_objects}
                chosen = [o for o in chosen if o.name not in drop] + list(c.all_objects)
            note = ", ".join(sorted(c.name for c in swap.values())) or None
    in_layer = set(bpy.context.view_layer.objects.keys())
    seen, out = set(), []
    for o in chosen:
        if o.name in seen or o.type in SKIP_TYPES or o.hide_render or o.name not in in_layer:
            continue
        seen.add(o.name)
        out.append(o)
    return out, note


def with_dependencies(objects):
    """objects + their parents + the armatures their Armature modifiers use (needed for skins)."""
    out, names = [], set()

    def add(o):
        if o is not None and o.name not in names:
            names.add(o.name)
            out.append(o)

    for o in objects:
        add(o)
        p = o.parent
        while p is not None:
            add(p)
            p = p.parent
        for m in getattr(o, "modifiers", []):
            if m.type == "ARMATURE" and m.object is not None:
                add(m.object)
    return out


# --- animation ---------------------------------------------------------------------------------------------------------
def _motion_bpy():
    """tools/blender/motion_bpy.py, loaded once by path under the module key its other users share (scene.py,
    motion_probe.py: film_blender_motion_bpy)."""
    key = "film_blender_motion_bpy"
    mod = sys.modules.get(key)
    if mod is None:
        import importlib.util
        sp = importlib.util.spec_from_file_location(key, os.path.join(HERE, "motion_bpy.py"))
        mod = importlib.util.module_from_spec(sp)
        sys.modules[key] = mod
        try:
            sp.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(key, None)
            raise
    return mod


def action_fcurves(action):
    """Every F-curve of an action: motion_bpy.action_fcurves, the lab's one reader of Blender 5 layered actions
    (layers > strips > channelbags) and of the legacy action.fcurves (#157; no private copy here)."""
    return _motion_bpy().action_fcurves(action)


def has_animation(objects):
    """True when an exported object (or its shape keys) has an action or NLA tracks, or an armature is exported and
    the file has actions with keys (export_animation_mode ACTIONS exports every action that fits it)."""
    for o in objects:
        for owner in (o, getattr(getattr(o, "data", None), "shape_keys", None)):
            ad = getattr(owner, "animation_data", None)
            if ad and (ad.action or len(ad.nla_tracks)):
                return True
    if any(o.type == "ARMATURE" for o in objects):
        return any(action_fcurves(a) for a in bpy.data.actions)
    return False


def actions_info(scene):
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    out = []
    for a in bpy.data.actions:
        if not action_fcurves(a):
            continue
        f0, f1 = (float(x) for x in a.frame_range)
        row = {"name": a.name, "frames": [int(round(f0)), int(round(f1))], "fps": round(fps, 3),
               "duration": round(max(0.0, f1 - f0) / fps, 4) if fps else 0.0}
        label = a.get("label_vi")
        if isinstance(label, str) and label.strip():
            row["label_vi"] = label.strip()[:80]
        out.append(row)
    return out


# --- fingerprint -------------------------------------------------------------------------------------------------------
def _np():
    import numpy as np
    return np


def fingerprint(objects):
    """sha1 (16 hex) of what a viewer would see: per object (sorted by name) type, rounded world matrix, evaluated
    vertex/polygon counts and coordinates, modifiers, materials (node types, image names/sizes), shape keys, bones,
    depsgraph instances it generates; per action name, frame range and its keyframe points."""
    np = _np()
    h = hashlib.sha1()
    dg = bpy.context.evaluated_depsgraph_get()
    upd = lambda *xs: h.update(("|".join(str(x) for x in xs) + "\n").encode("utf-8", "replace"))
    names = set()
    for o in sorted(objects, key=lambda x: x.name):
        names.add(o.name)
        upd("obj", o.name, o.type, [round(v, 5) for row in o.matrix_world for v in row])
        upd("mods", [(m.name, m.type, m.show_viewport, m.show_render) for m in getattr(o, "modifiers", [])])
        if o.type in MESHLIKE:
            ev = o.evaluated_get(dg)
            try:
                me = ev.to_mesh()
            except RuntimeError:
                me = None
            if me is not None:
                try:
                    co = np.empty(len(me.vertices) * 3, np.float32)
                    me.vertices.foreach_get("co", co)
                    upd("mesh", len(me.vertices), len(me.polygons))
                    h.update(np.round(co, 5).tobytes())
                finally:
                    ev.to_mesh_clear()
        for slot in getattr(o, "material_slots", []):
            m = slot.material
            if m is None:
                upd("mat", None)
                continue
            nodes = sorted((n.bl_idname, getattr(getattr(n, "image", None), "name", "")) for n in
                           (m.node_tree.nodes if m.node_tree else []))
            imgs = sorted((n.image.name, tuple(n.image.size)) for n in
                          (m.node_tree.nodes if m.node_tree else [])
                          if getattr(n, "image", None) is not None)
            upd("mat", m.name, nodes, imgs)
        sk = getattr(getattr(o, "data", None), "shape_keys", None)
        if sk:
            upd("keys", [k.name for k in sk.key_blocks])
        if o.type == "ARMATURE":
            upd("bones", [(b.name, [round(v, 5) for row in b.matrix_local for v in row]) for b in o.data.bones])
        ad = getattr(o, "animation_data", None)
        if ad and ad.action:
            upd("action", ad.action.name)
    inst = {}
    for i in dg.object_instances:
        if i.is_instance and i.parent is not None and i.parent.original.name in names:
            k = i.parent.original.name
            c, s = inst.get(k, (0, 0.0))
            inst[k] = (c + 1, s + sum(round(v, 4) for v in i.matrix_world.translation))
    upd("instances", sorted(inst.items()))
    for a in sorted(bpy.data.actions, key=lambda x: x.name):
        fcs = action_fcurves(a)
        upd("act", a.name, tuple(round(x, 3) for x in a.frame_range), len(fcs), a.get("label_vi"))
        for fc in fcs:
            pts = np.empty(len(fc.keyframe_points) * 2, np.float32)
            fc.keyframe_points.foreach_get("co", pts)
            upd("fc", fc.data_path, fc.array_index)
            h.update(np.round(pts, 5).tobytes())
    return h.hexdigest()[:16]


# --- gathering meshes --------------------------------------------------------------------------------------------------
class Group:
    """One unique source mesh: a new mesh datablock (evaluated, not linked to the scene) and its world matrices."""

    def __init__(self, key, name, mesh, has_shape_keys=False):
        self.key, self.name, self.mesh, self.matrices = key, name, mesh, []
        self.has_shape_keys = has_shape_keys
        self.fallback = None
        self.ratio = 1.0


def gather(objects, dg):
    """(groups, hair objects) from the depsgraph instances owned by `objects` (instances of a scatter count as
    placements of their source mesh)."""
    keep = {o.name for o in objects}
    groups, hair = {}, []
    for inst in dg.object_instances:
        ob = inst.object
        owner = inst.parent.original if inst.is_instance and inst.parent is not None else ob.original
        if owner is None or owner.name not in keep:
            continue
        if ob.type == "CURVES":
            if not inst.is_instance and owner.name not in hair:
                hair.append(owner.name)
            continue
        if ob.type not in MESHLIKE or ob.data is None:
            continue
        if inst.is_instance:
            key = ob.data.as_pointer()
        elif ob.type == "MESH" and not any(m.show_viewport or m.show_render for m in ob.original.modifiers):
            key = ("data", ob.original.data.name)                 # linked duplicates share one mesh
        else:
            key = ("own", ob.original.name)
        g = groups.get(key)
        if g is None:
            try:
                me = bpy.data.meshes.new_from_object(ob, preserve_all_data_layers=False, depsgraph=dg)
            except RuntimeError:
                continue
            slots = [s.material for s in getattr(ob, "material_slots", [])]
            if slots and len(slots) == len(me.materials):
                for i, m in enumerate(slots):
                    me.materials[i] = m
            name = ob.original.data.name if key[0:1] == ("data",) else ob.original.name
            sk = getattr(getattr(ob.original, "data", None), "shape_keys", None) is not None
            g = groups[key] = Group(key, name, me, sk)
        g.matrices.append(inst.matrix_world.copy())
    return list(groups.values()), hair


def tris_of(me):
    me.calc_loop_triangles()
    return len(me.loop_triangles)


def to_gltf(np, P):
    """Blender (x, y, z), Z up -> glTF (x, z, -y), Y up."""
    return np.stack([P[:, 0], P[:, 2], -P[:, 1]], axis=1)


def mesh_arrays(np, me, M):
    """(V world glTF float64 (n,3), F (m,3)) of a mesh under matrix M."""
    n = len(me.vertices)
    co = np.empty(n * 3, np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    A = np.array(M, dtype=np.float64)
    W = co @ A[:3, :3].T + A[:3, 3]
    me.calc_loop_triangles()
    tri = np.empty(len(me.loop_triangles) * 3, np.int64)
    me.loop_triangles.foreach_get("vertices", tri)
    return to_gltf(np, W), tri.reshape(-1, 3)


def report_parts(groups):
    np = _np()
    parts = []
    for g in groups:
        if not g.matrices:
            continue
        V, F = mesh_arrays(np, g.mesh, g.matrices[0])
        parts.append({"name": g.name, "V": V, "F": F, "has_uv": len(g.mesh.uv_layers) > 0,
                      "instances": len(g.matrices)})
    return parts


# --- fixes before the budget -------------------------------------------------------------------------------------------
def clamp_heightfield(g):
    """Clamp sentinel vertices of a heightfield (up coordinate > CLAMP_K x the robust height range away, at most
    CLAMP_SHARE of the mesh) to the robust bound. -> number of vertices clamped."""
    np = _np()
    me = g.mesh
    n = len(me.vertices)
    if n < 64:
        return 0
    co = np.empty(n * 3, np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    z = co[:, 2]
    lo, hi = np.percentile(z, 1), np.percentile(z, 99)
    rng = max(hi - lo, 1e-6 * max(1.0, float(np.ptp(co[:, :2]))))
    bad = (z < lo - CLAMP_K * rng) | (z > hi + CLAMP_K * rng)
    k = int(bad.sum())
    if not k or k > CLAMP_SHARE * n + 0.5:
        return 0
    co[bad & (z < lo), 2] = lo
    co[bad & (z > hi), 2] = hi
    me.vertices.foreach_set("co", co.reshape(-1))
    me.update()
    return k


def drop_stray_instances(g):
    """Drop placements far outside the robust box of the group's placements (a tree on a terrain hole)."""
    if len(g.matrices) < GPU_INSTANCE_MIN:
        return 0
    np = _np()
    P = np.array([list(m.translation) for m in g.matrices], dtype=np.float64)
    mask = web_glb.stray_mask(P)
    if not mask.any() or mask.all():
        return 0
    g.matrices = [m for m, bad in zip(g.matrices, mask) if not bad]
    return int(mask.sum())


def _temp_object(scene, me, name="__web_tmp"):
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    return ob


def _apply_modifier(scene, me, kind, **props):
    """A new mesh = me with one modifier applied (temporary object, evaluated copy)."""
    ob = _temp_object(scene, me)
    try:
        mod = ob.modifiers.new("web", kind)
        for k, v in props.items():
            setattr(mod, k, v)
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        return bpy.data.meshes.new_from_object(ob.evaluated_get(dg), preserve_all_data_layers=False, depsgraph=dg)
    finally:
        bpy.data.objects.remove(ob)


def weld(me):
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(me)
    dims = [max(v.co[i] for v in bm.verts) - min(v.co[i] for v in bm.verts) for i in range(3)] if bm.verts else [1, 1, 1]
    dist = max(1e-7, 1e-6 * math.sqrt(sum(d * d for d in dims)))
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=dist)
    bm.to_mesh(me)
    bm.free()
    me.update()


def decimate_to(scene, g, target):
    """Shrink g.mesh to about `target` triangles: weld, Decimate (collapse); voxel remesh then Decimate when the
    collapse is stuck (> 1.25 x target and > target + 1000: split normals, non-manifold soup)."""
    me = g.mesh
    tris = tris_of(me)
    if tris <= target:
        return tris
    weld(me)
    tris = tris_of(me)
    if tris <= target:
        return tris
    new = _apply_modifier(scene, me, "DECIMATE", decimate_type="COLLAPSE", ratio=max(1e-4, target / tris))
    got = tris_of(new)
    if got > 1.25 * target and got > target + 1000:
        bpy.data.meshes.remove(new)
        dims = me_dims(me)
        area = 2 * (dims[0] * dims[1] + dims[1] * dims[2] + dims[0] * dims[2]) or 1.0
        voxel = max(1e-5, math.sqrt(area / max(1, target)) * 0.7)
        rem = _apply_modifier(scene, me, "REMESH", mode="VOXEL", voxel_size=voxel)
        rt = tris_of(rem)
        if rt > target:
            new = _apply_modifier(scene, rem, "DECIMATE", decimate_type="COLLAPSE", ratio=max(1e-4, target / rt))
            bpy.data.meshes.remove(rem)
        else:
            new = rem
        g.fallback = "voxel"
        got = tris_of(new)
    g.ratio = round(got / max(1, tris), 4)
    g.mesh = new
    return got


def me_dims(me):
    if not len(me.vertices):
        return (1.0, 1.0, 1.0)
    np = _np()
    co = np.empty(len(me.vertices) * 3, np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    return tuple(float(x) for x in np.ptp(co, axis=0))


# --- hair ---------------------------------------------------------------------------------------------------------------
def hair_ribbons(obj, max_strands, width):
    """Geometry Nodes on a hair CURVES object: every k-th strand kept (at most max_strands), Curve to Mesh with a
    short line profile (a flat ribbon)."""
    ng = bpy.data.node_groups.new("__web_hair_ribbons", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    N = ng.nodes
    gi, go = N.new("NodeGroupInput"), N.new("NodeGroupOutput")
    strands = len(obj.data.curves) if hasattr(obj.data, "curves") else 0
    stride = max(1, int(math.ceil(strands / max(1, max_strands))))
    idx = N.new("GeometryNodeInputIndex")
    mod = N.new("ShaderNodeMath")
    mod.operation = "MODULO"
    mod.inputs[1].default_value = float(stride)
    cmp = N.new("FunctionNodeCompare")
    cmp.data_type = "FLOAT"
    cmp.operation = "NOT_EQUAL"
    cmp.inputs[1].default_value = 0.0
    dele = N.new("GeometryNodeDeleteGeometry")
    dele.domain = "CURVE"
    line = N.new("GeometryNodeCurvePrimitiveLine")
    line.inputs[0].default_value = (-width, 0.0, 0.0)
    line.inputs[1].default_value = (width, 0.0, 0.0)
    c2m = N.new("GeometryNodeCurveToMesh")
    L = ng.links
    L.new(idx.outputs[0], mod.inputs[0])
    L.new(mod.outputs[0], cmp.inputs[0])
    L.new(gi.outputs[0], dele.inputs[0])
    L.new(cmp.outputs[0], dele.inputs[1])
    L.new(dele.outputs[0], c2m.inputs[0])
    L.new(line.outputs[0], c2m.inputs[1])
    L.new(c2m.outputs[0], go.inputs[0])
    m = obj.modifiers.new("__web_hair", "NODES")
    m.node_group = ng
    return min(strands, max_strands) if strands else 0


# --- textures ----------------------------------------------------------------------------------------------------------
def downscale_images(objects, max_px):
    """Image Texture nodes of the exported materials point to in-memory copies scaled to max_px (longest side).
    -> number of images scaled. Nothing is saved; the full GLB was exported before."""
    if not max_px:
        return 0
    done, mats = {}, set()
    for o in objects:
        for s in getattr(o, "material_slots", []):
            if s.material is not None:
                mats.add(s.material)
        data = getattr(o, "data", None)
        for m in getattr(data, "materials", []) or []:
            if m is not None:
                mats.add(m)
    for m in mats:
        if not m.node_tree:
            continue
        for n in m.node_tree.nodes:
            img = getattr(n, "image", None)
            if img is None or n.bl_idname != "ShaderNodeTexImage":
                continue
            if img.name in done:
                n.image = done[img.name]
                continue
            w, h = img.size[:2]
            if not w or not h or max(w, h) <= max_px:
                continue
            s = max_px / max(w, h)
            try:
                cp = img.copy()
                cp.scale(max(1, int(w * s)), max(1, int(h * s)))
            except RuntimeError:
                continue
            done[img.name] = cp
            n.image = cp
    return len(done)


# --- export ------------------------------------------------------------------------------------------------------------
def select_only(objects):
    vl = bpy.context.view_layer
    keep = {o.name for o in objects}
    for o in vl.objects:
        try:
            o.select_set(o.name in keep)
        except RuntimeError:
            pass
    if objects:
        try:
            vl.objects.active = objects[0]
        except (RuntimeError, ReferenceError):
            pass


def export(path, objects, *, animated=False, compress="none", image_format="auto", ktx2=False, gpu_instances=False):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    select_only(objects)
    kw = dict(filepath=path, export_format="GLB", export_apply=True, export_yup=True, export_materials="EXPORT",
              export_cameras=False, export_lights=False, export_extras=True, use_selection=True,
              export_animations=bool(animated), export_skins=bool(animated), export_morph=True,
              export_morph_animation=bool(animated), export_animation_mode="ACTIONS", export_force_sampling=True,
              export_optimize_animation_size=True, export_gpu_instances=bool(gpu_instances),
              export_image_format={"webp": "WEBP", "jpeg": "JPEG"}.get(image_format, "AUTO"), export_image_quality=80)
    if compress == "draco":
        kw.update(export_draco_mesh_compression_enable=True, export_draco_mesh_compression_level=6,
                  export_draco_position_quantization=14, export_draco_normal_quantization=10,
                  export_draco_texcoord_quantization=12)
    elif compress == "meshopt":
        kw.update(export_meshopt_compression_enable=True)
    if ktx2:
        kw.update(export_image_add_compressed_images=True, export_compressed_images_type="KTX2",
                  export_compressed_images_fallback=True)
    bpy.ops.export_scene.gltf(**kw)
    return path


def static_preview(scene, groups, opts, stats):
    """Temporary objects for the groups under a collection __web_export; -> the objects to export, gpu flag."""
    budget = opts.max_tris or 0
    meshes = [{"name": str(i), "tris": tris_of(g.mesh), "instances": len(g.matrices)} for i, g in enumerate(groups)]
    targets = web_glb.allocate(meshes, budget, proxy_from=opts.proxy_from, proxy_tris=opts.proxy_tris) if budget \
        else {m["name"]: m["tris"] for m in meshes}
    ratios, fallback = {}, {}
    for i, g in enumerate(groups):
        t = targets[str(i)]
        if t < meshes[i]["tris"]:
            decimate_to(scene, g, t)
            ratios[g.name] = g.ratio
            if g.fallback:
                fallback[g.name] = g.fallback
    coll = bpy.data.collections.new("__web_export")
    scene.collection.children.link(coll)
    out, gpu = [], False
    for g in groups:
        if not g.matrices:
            continue
        grouped = opts.gpu_instances == "on" and len(g.matrices) > 1 or (
            opts.gpu_instances == "auto" and len(g.matrices) >= GPU_INSTANCE_MIN)
        parent = None
        if grouped:
            parent = bpy.data.objects.new(f"{g.name}_instances", None)
            coll.objects.link(parent)
            out.append(parent)
            gpu = True
        for k, M in enumerate(g.matrices):
            ob = bpy.data.objects.new(f"{g.name}" if k == 0 else f"{g.name}.{k:04d}", g.mesh)
            coll.objects.link(ob)
            if parent is not None:
                ob.parent = parent
            ob.matrix_world = M
            out.append(ob)
    bpy.context.view_layer.update()
    stats.update(ratios=ratios, fallback=fallback,
                 rendered_tris=sum(tris_of(g.mesh) * len(g.matrices) for g in groups),
                 instances=sum(len(g.matrices) for g in groups if len(g.matrices) > 1))
    if fallback:
        stats["warnings"].append(f"voxel remesh on {', '.join(sorted(fallback))}: UVs of those meshes are lost")
    return out, gpu


def animated_preview(scene, objects, opts, stats):
    """Temporary Decimate modifiers (top of the stack) on the meshes over their share of the budget."""
    dg = bpy.context.evaluated_depsgraph_get()
    meshes, obs = [], []
    for o in objects:
        if o.type != "MESH":
            continue
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        t = tris_of(me)
        ev.to_mesh_clear()
        meshes.append({"name": o.name, "tris": t, "instances": 1})
        obs.append(o)
    total = sum(m["tris"] for m in meshes)
    ratios, skipped = {}, []
    if opts.max_tris and total > opts.max_tris:
        targets = web_glb.allocate(meshes, opts.max_tris)
        for o, m in zip(obs, meshes):
            if targets[o.name] >= m["tris"]:
                continue
            if o.data.shape_keys is not None:
                skipped.append(o.name)
                continue
            mod = o.modifiers.new("__web_decimate", "DECIMATE")
            mod.decimate_type = "COLLAPSE"
            mod.ratio = max(1e-4, targets[o.name] / m["tris"])
            o.modifiers.move(len(o.modifiers) - 1, 0)
            ratios[o.name] = round(mod.ratio, 4)
    if skipped:
        stats["warnings"].append(f"not decimated (shape keys): {', '.join(skipped)}")
    stats.update(ratios=ratios, rendered_tris=None)
    return objects


def legacy_stats(objects):
    dg = bpy.context.evaluated_depsgraph_get()
    n = v = f = t = 0
    for o in objects:
        if o.type != "MESH":
            continue
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        try:
            n += 1
            v += len(me.vertices)
            f += len(me.polygons)
            t += sum(len(p.vertices) - 2 for p in me.polygons)
        finally:
            ev.to_mesh_clear()
    return {"objects": n, "verts": v, "faces": f, "tris": t}


def write_json(path, data):
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def import_glb(path):
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    bpy.ops.import_scene.gltf(filepath=os.path.abspath(path))


def run(opts):
    t0 = time.monotonic()
    timings, last = {}, [t0]

    def lap(name):
        now = time.monotonic()
        timings[name] = round(now - last[0], 2)
        last[0] = now
        print(f"bpy_web_glb: {name} {timings[name]} s", flush=True)

    if not (opts.full or opts.preview or opts.mesh_report):
        print("bpy_web_glb: nothing to do (--full / --preview / --mesh-report)", file=sys.stderr)
        return 2
    stats_path = opts.stats or ((opts.preview or opts.full or opts.mesh_report) + ".json")
    if opts.import_glb:
        import_glb(opts.import_glb)
    scene = bpy.context.scene
    objs, _ = collect(scene, opts.collection, lod=False)
    fp = fingerprint(objs)
    lap("fingerprint")
    if opts.skip_if and opts.skip_if == fp:
        write_json(stats_path, {"unchanged": True, "fingerprint": fp})
        print(f"bpy_web_glb: unchanged ({fp}): nothing exported")
        return 0
    animated = opts.animations == "on" or (opts.animations == "auto" and has_animation(objs))
    stats = {"fingerprint": fp, "animated": animated, "decimate": opts.decimate, "warnings": [],
             "compress": None, "dropped": {"hair_curves": 0, "objects": []}}
    stats.update(legacy_stats(objs))
    acts = actions_info(scene) if animated else []
    stats["actions"] = [a["name"] for a in acts]
    hair = [o for o in objs if o.type == "CURVES"]
    if opts.full:
        if opts.decimate < 1.0:
            for o in objs:
                if o.type == "MESH":
                    m = o.modifiers.new("review_decimate", "DECIMATE")
                    m.decimate_type = "COLLAPSE"
                    m.ratio = max(0.01, opts.decimate)
        export(opts.full, with_dependencies([o for o in objs if o.type != "CURVES"]), animated=animated)
        if opts.decimate < 1.0:
            for o in objs:
                m = o.modifiers.get("review_decimate") if o.type == "MESH" else None
                if m:
                    o.modifiers.remove(m)
        lap("full")
    pobjs, lod_note = (collect(scene, opts.collection, lod=opts.lod == "auto") if opts.preview else (objs, None))
    ribbons = bool(opts.preview and opts.hair == "ribbons" and not animated
                   and any(o.type == "CURVES" for o in pobjs))
    groups = None
    dg = bpy.context.evaluated_depsgraph_get()
    if opts.mesh_report:
        groups, hair_names = gather(objs, dg)
        motion = web_glb.load_motion(opts.motion, [a["name"] for a in acts] or None) if opts.motion else {}
        rep = web_glb.mesh_report(report_parts(groups), source="blender", actions=acts,
                                  dropped={"hair_curves": len(hair), "objects": [o.name for o in hair][:40]},
                                  motion=motion)
        web_glb.write_new(opts.mesh_report, rep)
        lap("mesh_report")
        if not opts.preview or animated or lod_note or ribbons:
            for g in groups:
                bpy.data.meshes.remove(g.mesh)
            groups = None
    if ribbons:
        diag = max(1e-3, math.sqrt(sum(d * d for d in scene_dims(pobjs))))
        for o in [o for o in pobjs if o.type == "CURVES"]:
            hair_ribbons(o, opts.hair_max, 0.0008 * diag)
        bpy.context.view_layer.update()
    if opts.preview:
        stats["lod"] = lod_note
        stats["textures"] = {"resized": downscale_images(pobjs, opts.texture_size), "max_px": opts.texture_size}
        kept_hair = ribbons
        stats["dropped"] = {"hair_curves": 0 if kept_hair else len([o for o in pobjs if o.type == "CURVES"]),
                            "objects": [] if kept_hair else [o.name for o in pobjs if o.type == "CURVES"][:40]}
        if animated:
            exp = animated_preview(scene, [o for o in pobjs if o.type != "CURVES"], opts, stats)
            export(opts.preview, with_dependencies(exp), animated=True, compress=opts.compress,
                   image_format=opts.image_format, ktx2=opts.ktx2)
        else:
            if groups is None:
                groups, _ = gather(pobjs, bpy.context.evaluated_depsgraph_get())
            clamped = sum(clamp_heightfield(g) for g in groups) if opts.clamp_heightfield == "auto" else 0
            strays = sum(drop_stray_instances(g) for g in groups)
            stats.update(clamped_verts=clamped, dropped_stray_instances=strays)
            lap("gather_fix")
            if clamped:
                stats["warnings"].append(f"{clamped} heightfield sentinel vertices clamped")
            if strays:
                stats["warnings"].append(f"{strays} stray instance(s) dropped")
            exp, gpu = static_preview(scene, groups, opts, stats)
            lap("budget")
            export(opts.preview, exp, animated=False, compress=opts.compress, image_format=opts.image_format,
                   ktx2=opts.ktx2, gpu_instances=gpu)
            stats["gpu_instances"] = gpu
        stats["compress"] = opts.compress
        lap("preview")
    if stats["dropped"]["hair_curves"]:
        stats["warnings"].append(f"{stats['dropped']['hair_curves']} hair curves object(s) dropped")
    stats["seconds"] = round(time.monotonic() - t0, 2)
    stats["timings"] = timings
    write_json(stats_path, stats)
    print(f"bpy_web_glb: {'preview ' + os.path.basename(opts.preview) if opts.preview else ''} "
          f"{'full ' + os.path.basename(opts.full) if opts.full else ''} ({stats['seconds']} s)")
    return 0


def scene_dims(objects):
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for o in objects:
        for c in getattr(o, "bound_box", []):
            p = o.matrix_world @ __import__("mathutils").Vector(c)
            lo = [min(a, b) for a, b in zip(lo, p)]
            hi = [max(a, b) for a, b in zip(hi, p)]
    return [b - a for a, b in zip(lo, hi)] if lo[0] != math.inf else [1.0, 1.0, 1.0]


def main(argv=None):
    if argv is None:
        argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    return run(parse(argv))


if __name__ == "__main__":
    sys.exit(main())
