"""Sample the actions of a rig inside Blender for motion-check (issue #86). Run by tools/blender/motioncli.py:

  blender -b --factory-startup --python-exit-code 1 -P tools/blender/motion_probe.py -- --src <file>.blend[#Coll]|<f>.glb
          --out samples.json [--action NAME ...] [--feet B,B] [--spine PREFIX] [--frames A:B] [--step N]
          [--no-penetration] [--bbox]

Each action is played directly on its owner (active action + slot, the owner's NLA muted), every --step frame is
evaluated and the probe writes, per action: the lowest point of each foot bone, the root, the main bones, the
centreline of the deformed mesh along the spine chain (vertices binned by their rest position along the chain,
4 bins per bone), keyed transform curves (keys and interpolation counts), rotation channels, new intersecting face
pairs between body regions against the rest pose (<= 24 sampled frames), the rig height and (--bbox) the bounding
box over the whole action. tools/blender/motion.py turns the samples into motion_check.json. Nothing is rendered.
A missing collection or action is written as {"refused": "..."} (blender.py exit 2). CPU only.
"""
import argparse
import importlib.util
import json
import math
import os
import sys

import bpy
import mathutils

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    key = f"film_blender_{name}"
    if key in sys.modules:
        return sys.modules[key]
    sp = importlib.util.spec_from_file_location(key, os.path.join(HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(sp)
    sys.modules[key] = mod
    sp.loader.exec_module(mod)
    return mod


motion = _load("motion")
motion_bpy = _load("motion_bpy")
FOOT_WORDS = ("foot", "toe", "paw", "hoof", "claw", "talon")
TRANSFORM = ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")
PEN_FRAMES = 24
BINS_PER_BONE = 4


class Refused(Exception):
    pass


def say(msg):
    print(f"film-blender: {msg}", flush=True)


def parse(argv):
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    p = argparse.ArgumentParser(prog="motion_probe.py")
    p.add_argument("--src", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--action", action="append", default=[])
    p.add_argument("--feet", default=None)
    p.add_argument("--spine", default=None)
    p.add_argument("--frames", default=None)
    p.add_argument("--step", type=int, default=1)
    p.add_argument("--no-penetration", action="store_true")
    p.add_argument("--bbox", action="store_true")
    return p.parse_args(argv)


# ------------------------------------------------------------------ loading
def load_src(src):
    """-> (objects of the model, collection name or None, the scene fps the actions were keyed at)."""
    path, _, coll = src.partition("#")
    if path.lower().endswith((".glb", ".gltf")):
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=path)
        return [o for o in bpy.data.objects if o not in before], None, float(bpy.context.scene.render.fps)
    if not coll:
        bpy.ops.wm.open_mainfile(filepath=path)
        sc = bpy.context.scene
        return list(sc.objects), None, sc.render.fps / (sc.render.fps_base or 1.0)
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    fps = None
    with bpy.data.libraries.load(path, link=False) as (src_, dst):
        if coll not in src_.collections:
            raise Refused(f"collection {coll!r} is not in {os.path.basename(path)} "
                          f"({', '.join(src_.collections) or 'none'})")
        dst.collections = [coll]
        if src_.scenes:
            dst.scenes = [src_.scenes[0]]
    if dst.scenes and dst.scenes[0] is not None:
        s0 = dst.scenes[0]
        fps = s0.render.fps / (s0.render.fps_base or 1.0)
    c = dst.collections[0]
    bpy.context.scene.collection.children.link(c)
    return list(c.all_objects), coll, float(fps or bpy.context.scene.render.fps)


def owners_of(objects):
    """{action name: owner object} for every action an object of the model plays or keeps on its NLA."""
    out = {}
    for o in objects:
        for act, _slot, _scale in motion_bpy.played_actions(o):
            out.setdefault(act.name, o)
        ad = o.animation_data
        if ad:
            for tr in ad.nla_tracks:                 # muted tracks too: the stored actions of a rig file
                for st in tr.strips:
                    if st.action is not None:
                        out.setdefault(st.action.name, o)
    return out


def guess_owner(act, objects):
    """An owner for an action no object plays: the object its slot names, else an armature for pose curves."""
    for slot in getattr(act, "slots", ()):
        ident = getattr(slot, "identifier", "")
        for o in objects:
            if ident == "OB" + o.name:
                return o
    pose = any(fc.data_path.startswith("pose.") for fc in motion_bpy.action_fcurves(act))
    arms = [o for o in objects if o.type == "ARMATURE"]
    if pose and arms:
        return arms[0]
    return next((o for o in objects if o.animation_data), arms[0] if arms else None)


def play(owner, act):
    """Play `act` alone on `owner`: NLA muted, the action assigned with a suitable slot."""
    ad = owner.animation_data_create()
    for tr in ad.nla_tracks:
        tr.mute = True
    ad.action = act
    slots = getattr(ad, "action_suitable_slots", None)
    if slots and getattr(ad, "action_slot", None) is None:
        ad.action_slot = slots[0]


# ------------------------------------------------------------------ bones
def _names(prop):
    if prop is None:
        return []
    if isinstance(prop, str):
        return [x.strip() for x in prop.split(",") if x.strip()]
    try:
        return [str(x) for x in prop]
    except TypeError:
        return []


def deform_bones(arm):
    return [b for b in arm.data.bones if b.use_deform]


def find_feet(arm, flag):
    if arm is None:
        return []
    names = _names(flag) or _names(arm.get("film_feet"))
    if names:
        miss = [n for n in names if n not in arm.data.bones]
        if miss:
            raise Refused(f"foot bone {miss[0]!r} is not in {arm.name}")
        return names
    out = []
    for b in arm.data.bones:
        low = b.name.lower()
        if any(w in low for w in FOOT_WORDS) and not any(c.name.lower() != low and any(w in c.name.lower() for w in
                                                                                       FOOT_WORDS) for c in b.children):
            out.append(b.name)             # the last foot/toe bone of each chain (the one touching the ground)
    return out


def find_spine(arm, prefix):
    """Bones of the body chain, head to tail: film_spine, --spine prefix, else the longest single-child chain."""
    if arm is None:
        return []
    names = _names(arm.get("film_spine"))
    if prefix:
        names = [b.name for b in arm.data.bones if b.name.startswith(prefix)]
        names = order_chain(arm, names)
    if names:
        return [n for n in names if n in arm.data.bones]
    best = []
    for b in arm.data.bones:
        if b.parent is not None and len(b.parent.children) == 1 and b.parent.use_deform:
            continue                       # not the start of a chain
        chain, cur = [], b
        while cur is not None and cur.use_deform:
            chain.append(cur.name)
            kids = [c for c in cur.children if c.use_deform]
            cur = kids[0] if len(kids) == 1 else None
        if len(chain) > len(best):
            best = chain
    return best if len(best) >= 6 else []


def order_chain(arm, names):
    s = set(names)
    roots = [n for n in names if arm.data.bones[n].parent is None or arm.data.bones[n].parent.name not in s]
    out = []
    for r in roots[:1]:
        cur = arm.data.bones[r]
        while cur is not None and cur.name in s:
            out.append(cur.name)
            kids = [c for c in cur.children if c.name in s]
            cur = kids[0] if kids else None
    return out


def find_main(arm, feet, flag=None):
    if arm is None:
        return []
    names = _names(arm.get("film_main"))
    if names:
        return [n for n in names if n in arm.data.bones]
    roots = [b.name for b in arm.data.bones if b.parent is None]
    leaves = [b.name for b in arm.data.bones if not b.children and b.use_deform and b.name not in feet]
    return list(dict.fromkeys(roots + leaves))[:12]


def bone_world(arm_ev, name, which="head"):
    pb = arm_ev.pose.bones[name]
    return arm_ev.matrix_world @ (pb.head if which == "head" else pb.tail)


# ------------------------------------------------------------------ meshes, centreline, penetration
def meshes_of(objects, arm):
    """Mesh objects of the model (those deformed by `arm` first)."""
    ms = [o for o in objects if o.type == "MESH"]
    if arm is None:
        return ms
    dep = [o for o in ms if any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers) or o.parent == arm]
    return dep or ms


def keep_armature_only(meshes):
    """Hide every modifier after the Armature one (subdivision, ...) so evaluated vertices match the originals."""
    state = []
    for o in meshes:
        seen = False
        for m in o.modifiers:
            if m.type == "ARMATURE":
                seen = True
                continue
            if seen or m.type in ("SUBSURF", "MULTIRES", "REMESH", "DECIMATE"):
                state.append((m, m.show_viewport))
                m.show_viewport = False
    return state


def eval_coords(o, dg):
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        mw = ev.matrix_world
        return [mw @ v.co for v in me.vertices]
    finally:
        ev.to_mesh_clear()


def chain_param(points, p):
    """(u along the polyline in bone units, distance) of point p: nearest point on the chain."""
    best = (0.0, 1e18)
    for i, (a, b) in enumerate(zip(points, points[1:])):
        ab = b - a
        L2 = ab.length_squared or 1e-12
        t = max(0.0, min(1.0, (p - a).dot(ab) / L2))
        d = (a + ab * t - p).length
        if d < best[1]:
            best = (i + t, d)
    return best


def spine_bins(arm, spine, meshes):
    """[(mesh, [(vertex index, position along the chain in bins)])] at rest: vertices weighted mostly to the spine
    chain. centreline() spreads each vertex over the two nearest bin centres (linear weights), so a ring of vertices
    lying on a bin boundary never splits unevenly (a zig-zag centreline)."""
    if not spine:
        return []
    bones = arm.data.bones
    pts = [arm.matrix_world @ bones[spine[0]].head_local] + [arm.matrix_world @ bones[n].tail_local for n in spine]
    nb = len(spine) * BINS_PER_BONE
    sset = set(spine)
    out = []
    for o in meshes:
        gidx = {g.index: g.name for g in o.vertex_groups}
        mw = o.matrix_world
        rows = []
        for v in o.data.vertices:
            ws = [(gidx.get(g.group), g.weight) for g in v.groups]
            tot = sum(w for _, w in ws)
            sp = sum(w for n, w in ws if n in sset)
            if tot <= 0 or sp < 0.5 * tot:
                continue
            u, _d = chain_param(pts, mw @ v.co)
            rows.append((v.index, min(float(nb), max(0.0, u * BINS_PER_BONE))))
        if rows:
            out.append((o, rows))
    return out


def centreline(bins, dg, nb):
    acc = [[0.0, 0.0, 0.0, 0.0] for _ in range(nb)]
    for o, rows in bins:
        co = eval_coords(o, dg)
        for vi, s in rows:
            if vi >= len(co):
                continue
            c = co[vi]
            x = min(nb - 1.0, max(0.0, s - 0.5))           # bin centres at 0.5, 1.5, ...
            b0 = int(math.floor(x))
            fr = x - b0
            for b, w in ((b0, 1.0 - fr), (min(nb - 1, b0 + 1), fr)):
                if w > 0:
                    a = acc[b]
                    a[0] += w * c.x
                    a[1] += w * c.y
                    a[2] += w * c.z
                    a[3] += w
    return [[a[0] / a[3], a[1] / a[3], a[2] / a[3]] for a in acc if a[3] > 1e-9]


def branch_of(bone):
    """Walk up from a bone while its parent has no other child: the body part (region) the bone belongs to."""
    b = bone
    while b.parent is not None and len(b.parent.children) == 1:
        b = b.parent
    return b.name


def face_regions(meshes, arm):
    """{(mesh name, region): [polygon indices]}; regions = a mesh object, split by the body part (branch) of each
    face's dominant bone."""
    out = {}
    for o in meshes:
        gidx = {g.index: g.name for g in o.vertex_groups}
        vreg = []
        for v in o.data.vertices:
            best = max(((gidx.get(g.group), g.weight) for g in v.groups), key=lambda x: x[1], default=(None, 0))
            bone = arm.data.bones.get(best[0]) if (arm is not None and best[0]) else None
            vreg.append(branch_of(bone) if bone else "")
        for p in o.data.polygons:
            key = (o.name, vreg[p.vertices[0]] if vreg else "")
            out.setdefault(key, []).append(p.index)
    return out


def overlap_pairs(meshes, regions, dg):
    """Intersecting face pairs between different regions (faces sharing a vertex excluded) in the posed state."""
    from mathutils.bvhtree import BVHTree
    data = {}
    for o in meshes:
        co = eval_coords(o, dg)
        data[o.name] = (co, [tuple(p.vertices) for p in o.data.polygons])
    trees = {}
    for key, polys in regions.items():
        co, faces = data[key[0]]
        sub = [faces[i] for i in polys]
        trees[key] = (BVHTree.FromPolygons(co, sub, all_triangles=False), polys)
    keys = sorted(trees)
    n = 0
    for i, ka in enumerate(keys):
        for kb in keys[i + 1:]:
            ta, pa = trees[ka]
            tb, pb = trees[kb]
            for x, y in ta.overlap(tb):
                if ka[0] == kb[0]:
                    fa = set(data[ka[0]][1][pa[x]])
                    if fa.intersection(data[kb[0]][1][pb[y]]):
                        continue
                n += 1
    return n


def bbox_of(meshes, dg):
    lo, hi = [1e18] * 3, [-1e18] * 3
    for o in meshes:
        ev = o.evaluated_get(dg)
        for c in ev.bound_box:
            w = ev.matrix_world @ mathutils.Vector(c)
            lo = [min(a, b) for a, b in zip(lo, w)]
            hi = [max(a, b) for a, b in zip(hi, w)]
    return (lo, hi) if hi[0] >= lo[0] else None


# ------------------------------------------------------------------ curves
def curves_of(act, slot):
    """Transform curves (keys + interpolation counts) and rotation channels of one action."""
    fcs, rots, quats = [], [], {}
    for fc in motion_bpy.action_fcurves(act, slot):
        dp = fc.data_path
        if not dp.split(".")[-1].startswith(TRANSFORM) and not any(dp.endswith(t) for t in TRANSFORM):
            continue
        keys = [[round(kp.co[0], 4), kp.co[1]] for kp in fc.keyframe_points]
        interp = {}
        for kp in fc.keyframe_points[:-1]:          # the last key's mode shapes nothing
            interp[kp.interpolation] = interp.get(kp.interpolation, 0) + 1
        label = motion.channel_label(act.name, dp, fc.array_index)
        fcs.append({"label": label, "keys": keys, "interp": interp})
        if dp.endswith("rotation_euler") and len(keys) >= 2:
            rots.append({"label": label, "kind": "euler", "keys": [tuple(k) for k in keys]})
        elif dp.endswith("rotation_quaternion"):
            quats.setdefault(dp, {})[fc.array_index] = {k[0]: k[1] for k in keys}
    for dp, comps in quats.items():
        if len(comps) == 4:
            frames = sorted(set.intersection(*(set(c) for c in comps.values())))
            if len(frames) >= 2:
                rots.append({"label": motion.channel_label(act.name, dp), "kind": "quat",
                             "keys": [(f, comps[0][f], comps[1][f], comps[2][f], comps[3][f]) for f in frames]})
    return fcs, rots


# ------------------------------------------------------------------ main
def sample_action(a, act, owner, objects, fps):
    sc = bpy.context.scene
    play(owner, act)
    slot = getattr(owner.animation_data, "action_slot", None)
    arm = owner if owner.type == "ARMATURE" else next((o for o in objects if o.type == "ARMATURE"), None)
    f0, f1 = (int(round(x)) for x in act.frame_range)
    if a.frames:
        f0, f1 = (int(x) for x in a.frames.split(":"))
    frames = list(range(f0, f1 + 1, max(1, a.step)))
    if frames[-1] != f1:
        frames.append(f1)
    feet = find_feet(arm, a.feet)
    spine = find_spine(arm, a.spine)
    main = find_main(arm, feet)
    meshes = meshes_of(objects, arm)
    warnings = []
    hidden = keep_armature_only(meshes)
    bins = spine_bins(arm, spine, meshes) if spine else []
    if spine and not bins:
        warnings.append("spine chain found but no mesh vertex is weighted to it: centreline from the bones")
    nb = len(spine) * BINS_PER_BONE
    root_bone = next((b.name for b in arm.data.bones if b.parent is None), None) if arm else None
    tracks = {"feet": {n: [] for n in feet}, "main": {n: [] for n in main}, "root": [], "centre": []}
    ends = {}                                  # the end of each foot bone that touches the ground: lower at rest
    for n in feet:
        b = arm.data.bones[n]
        h, t = arm.matrix_world @ b.head_local, arm.matrix_world @ b.tail_local
        ends[n] = "head" if h.z < t.z - 1e-4 else "tail"
    lo, hi = [1e18] * 3, [-1e18] * 3
    for f in frames:
        sc.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        aev = arm.evaluated_get(dg) if arm else None
        for n in feet:
            p = bone_world(aev, n, ends[n])
            tracks["feet"][n].append([f, p.x, p.y, p.z])
        for n in main:
            pb = aev.data.bones[n]
            p = bone_world(aev, n, "tail" if not pb.children else "head")
            tracks["main"][n].append([f, p.x, p.y, p.z])
        if aev is not None and root_bone:
            p = bone_world(aev, root_bone, "head")
        else:
            p = owner.evaluated_get(dg).matrix_world.translation
        tracks["root"].append([f, p.x, p.y, p.z])
        if spine:
            if bins:
                cl = centreline(bins, dg, nb)
            else:
                cl = [list(bone_world(aev, spine[0], "head"))] + [list(bone_world(aev, n, "tail")) for n in spine]
            tracks["centre"].append([f, cl])
        box = bbox_of(meshes, dg)
        if box:
            lo = [min(x, y) for x, y in zip(lo, box[0])]
            hi = [max(x, y) for x, y in zip(hi, box[1])]
    pen, pen_why = None, None
    if a.no_penetration:
        pen_why = "skipped (--no-penetration)"
    elif not meshes:
        pen_why = "no mesh"
    else:
        regions = face_regions(meshes, arm)
        if len(regions) < 2:
            pen_why = "one body region (nothing to intersect)"
        else:
            if arm is not None:
                arm.data.pose_position = "REST"
            sc.frame_set(frames[0])
            rest = overlap_pairs(meshes, regions, bpy.context.evaluated_depsgraph_get())
            if arm is not None:
                arm.data.pose_position = "POSE"
            k = max(1, int(math.ceil(len(frames) / PEN_FRAMES)))
            pf = frames[::k]
            counts = []
            for f in pf:
                sc.frame_set(f)
                counts.append(overlap_pairs(meshes, regions, bpy.context.evaluated_depsgraph_get()))
            pen = {"rest": rest, "frames": pf, "counts": counts, "regions": len(regions)}
    for m, shown in hidden:
        m.show_viewport = shown
    fcs, rots = curves_of(act, slot)
    height = (hi[2] - lo[2]) if hi[0] >= lo[0] else 1.0
    out = {"owner": owner.name, "fps": float(act.get("film_fps") or fps), "frames": [f0, f1], "step": a.step,
           "label_vi": act.get("label_vi"), "height": round(height, 5),
           "bones": {"feet": feet, "spine": spine, "main": main},
           "feet": tracks["feet"], "root": tracks["root"], "main": tracks["main"],
           "spine": {"bones": spine, "centrelines": tracks["centre"]} if spine else
           {"bones": [], "why": "no chain of 6+ bones (film_spine, --spine)"},
           "penetration": pen, "penetration_why": pen_why, "fcurves": fcs, "rotations": rots, "warnings": warnings}
    if a.bbox and hi[0] >= lo[0]:
        out["bbox"] = [lo, hi]
    return out


def main():
    a = parse(sys.argv)
    try:
        objects, coll, fps = load_src(a.src)
        owners = owners_of(objects)
        names = a.action or list(owners)
        missing = [n for n in names if n not in bpy.data.actions]
        if missing:
            raise Refused(f"action {missing[0]!r} is not in {os.path.basename(a.src.split('#')[0])} "
                          f"({', '.join(x.name for x in bpy.data.actions) or 'none'})")
        result = {}
        for n in names:
            act = bpy.data.actions[n]
            owner = owners.get(n) or guess_owner(act, objects)
            if owner is None:
                raise Refused(f"no object of the model can play action {n!r}")
            say(f"sampling {n} on {owner.name}")
            result[n] = sample_action(a, act, owner, objects, fps)
        doc = {"tool": "tools/blender/motion_probe.py", "version": 1, "src": a.src, "collection": coll,
               "blender": bpy.app.version_string, "fps": fps, "actions": result}
    except Refused as e:
        doc = {"refused": str(e)}
        say(f"refused: {e}")
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    say("done")


if __name__ == "__main__":
    main()
