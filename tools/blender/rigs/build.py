"""Blender helpers of the rig library (issue #86): armatures, chains, skin weights, baking a pose function to an
action. Runs inside Blender 5.x; load it by path (importlib) from a rig script, like tools/blender/rigs/demo.py:

    build = load("rigs/build.py")
    arm = build.new_armature("dragon_rig", coll)
    with build.editing(arm) as eb:
        names = build.add_chain(eb, "spine", points)             # spine.000 ... connected, head to tail
    build.skin(mesh, arm, [build.chain_weights(u, names) for u in params])   # B-spline 3-4 bones + Preserve Volume
    build.bake(arm, "undulate", range(1, 49), pose_fn, label_vi="Uốn mình", fps=24)

Rules of the motion standard (blender-method.md "Chuẩn chuyển động"): skin a long body with B-spline weights over
3-4 bones and Preserve Volume (never one or two bones per vertex); bake the actions with Bezier keys (or a key
every frame); key every angle that comes from atan2 unwrapped (motion.unwrap_to); name the contact, spine and
main bones in the armature's custom properties film_feet, film_spine, film_main so motion-check finds them.
"""
import contextlib
import importlib.util
import math
import os
import sys

import bpy
import mathutils

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(HERE)


def load(rel):
    """A module of tools/blender (rel = 'rigs/core.py', 'motion.py', 'motion_bpy.py'), loaded once by path."""
    key = "film_blender_" + rel.replace("/", "_").replace(".py", "")
    if key in sys.modules:
        return sys.modules[key]
    sp = importlib.util.spec_from_file_location(key, os.path.join(LAB, rel))
    mod = importlib.util.module_from_spec(sp)
    sys.modules[key] = mod
    sp.loader.exec_module(mod)
    return mod


core = load("rigs/core.py")
motion = load("motion.py")
motion_bpy = load("motion_bpy.py")
action_fcurves = motion_bpy.action_fcurves


# ------------------------------------------------------------------ armature
def new_armature(name, coll):
    data = bpy.data.armatures.new(name)
    ob = bpy.data.objects.new(name, data)
    coll.objects.link(ob)
    return ob


@contextlib.contextmanager
def editing(arm):
    """Edit mode on `arm` (background-safe): yields its edit_bones."""
    vl = bpy.context.view_layer
    for o in list(vl.objects):
        if o is not None:
            o.select_set(False)
    vl.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        yield arm.data.edit_bones
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")


def add_bone(eb, name, head, tail, parent=None, connect=False, roll=0.0, deform=True):
    b = eb.new(name)
    b.head, b.tail, b.roll = mathutils.Vector(head), mathutils.Vector(tail), roll
    b.use_deform = deform
    if parent is not None:
        b.parent = eb[parent] if isinstance(parent, str) else parent
        b.use_connect = connect
    return b


def add_chain(eb, prefix, points, parent=None, roll=0.0):
    """Connected bones prefix.000, prefix.001 ... through `points` (n + 1 points for n bones). -> names."""
    names = []
    prev = parent
    for i, (a, b) in enumerate(zip(points, points[1:])):
        name = f"{prefix}.{i:03d}"
        add_bone(eb, name, a, b, parent=prev, connect=prev is not None and i > 0, roll=roll)
        names.append(name)
        prev = name
    return names


# ------------------------------------------------------------------ meshes and skin
def mesh_object(name, verts, faces, coll, smooth=True):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], [tuple(f) for f in faces])
    me.validate()
    if smooth:
        me.shade_smooth()
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    return ob


def tube(points, radii, seg=12):
    """Verts/faces of a closed tube through `points` (rings at right angles to the path)."""
    verts, faces = [], []
    n = len(points)
    for i, p in enumerate(points):
        a = mathutils.Vector(points[max(0, i - 1)])
        b = mathutils.Vector(points[min(n - 1, i + 1)])
        t = (b - a).normalized()
        up = mathutils.Vector((0, 0, 1)) if abs(t.z) < 0.9 else mathutils.Vector((1, 0, 0))
        u = t.cross(up).normalized()
        v = u.cross(t).normalized()
        for k in range(seg):
            ang = 2 * math.pi * k / seg
            verts.append(tuple(mathutils.Vector(p) + radii[i] * (math.cos(ang) * u + math.sin(ang) * v)))
    for i in range(n - 1):
        for k in range(seg):
            faces.append((i * seg + k, i * seg + (k + 1) % seg, (i + 1) * seg + (k + 1) % seg, (i + 1) * seg + k))
    faces.append(tuple(range(seg - 1, -1, -1)))
    faces.append(tuple((n - 1) * seg + k for k in range(seg)))
    return verts, faces


def ellipsoid(centre, r, rings=12, seg=20):
    verts, faces = [], []
    cx, cy, cz = centre
    for i in range(1, rings):
        th = math.pi * i / rings
        for k in range(seg):
            ph = 2 * math.pi * k / seg
            verts.append((cx + r[0] * math.sin(th) * math.cos(ph), cy + r[1] * math.sin(th) * math.sin(ph),
                          cz + r[2] * math.cos(th)))
    top, bot = len(verts), len(verts) + 1
    verts += [(cx, cy, cz + r[2]), (cx, cy, cz - r[2])]
    for i in range(rings - 2):
        for k in range(seg):
            faces.append((i * seg + k, i * seg + (k + 1) % seg, (i + 1) * seg + (k + 1) % seg, (i + 1) * seg + k))
    for k in range(seg):
        faces.append((top, (k + 1) % seg, k))
        faces.append((bot, (rings - 2) * seg + k, (rings - 2) * seg + (k + 1) % seg))
    return verts, faces


def chain_weights(u, names, rigid=False):
    """[(bone name, weight)] of a point at u (0..1) along a chain: B-spline over 3-4 bones, or rigid (broken)."""
    w = core.rigid_weights(u, len(names)) if rigid else core.bspline_weights(u, len(names))
    return [(names[i], x) for i, x in w]


def skin(mesh_ob, arm, weights, preserve_volume=True):
    """Vertex groups from weights (one [(bone, w)] list per vertex), an Armature modifier, parented to the rig."""
    groups = {}
    for vi, ws in enumerate(weights):
        for bone, w in ws:
            g = groups.get(bone) or mesh_ob.vertex_groups.new(name=bone)
            groups[bone] = g
            g.add([vi], float(w), "REPLACE")
    mod = mesh_ob.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    mod.use_deform_preserve_volume = preserve_volume
    mesh_ob.parent = arm
    return mod


def set_props(arm, feet=(), spine=(), main=()):
    """film_feet / film_spine / film_main: the bones motion-check measures (comma-separated names)."""
    if feet:
        arm["film_feet"] = ",".join(feet)
    if spine:
        arm["film_spine"] = ",".join(spine)
    if main:
        arm["film_main"] = ",".join(main)


def axis_sign(arm, bone, world_axis=(1, 0, 0)):
    """+1 or -1: whether the bone's local X axis points along `world_axis` (rest pose)."""
    x = arm.data.bones[bone].matrix_local.col[0].xyz
    return 1.0 if x.dot(mathutils.Vector(world_axis)) >= 0 else -1.0


# ------------------------------------------------------------------ actions
def set_interpolation(action, mode):
    for fc in action_fcurves(action):
        for kp in fc.keyframe_points:
            kp.interpolation = mode
        fc.update()


def bake(arm, name, frames, pose_fn, interpolation="BEZIER", label_vi=None, fps=24, store=True):
    """Key pose_fn(frame) for every frame into a new action `name` on arm. pose_fn returns {bone: {"rot": (x, y, z)
    radians, "loc": (x, y, z)}, "_object": {"rot_z": radians}}; every channel it names is keyed. The action gets
    custom properties label_vi and film_fps, a fake user and (store) a muted NLA track so the file keeps it and
    motion-check / scene.py find it. -> the action."""
    ad = arm.animation_data_create()
    for tr in ad.nla_tracks:
        tr.mute = True
    act = bpy.data.actions.new(name)
    ad.action = act
    pose = arm.pose
    for f in frames:
        state = pose_fn(f)
        for bone, ch in state.items():
            if bone == "_object":
                if "rot_z" in ch:
                    arm.rotation_euler[2] = ch["rot_z"]
                    arm.keyframe_insert("rotation_euler", index=2, frame=f)
                continue
            pb = pose.bones[bone]
            if "rot" in ch:
                pb.rotation_mode = "XYZ"
                pb.rotation_euler = ch["rot"]
                pb.keyframe_insert("rotation_euler", frame=f)
            if "loc" in ch:
                pb.location = ch["loc"]
                pb.keyframe_insert("location", frame=f)
    set_interpolation(act, interpolation)
    act.use_fake_user = True
    if label_vi:
        act["label_vi"] = label_vi
    act["film_fps"] = float(fps)
    if store:
        tr = ad.nla_tracks.new()
        tr.name = name
        st = tr.strips.new(name, int(min(frames)), act)
        slots = getattr(st, "action_suitable_slots", None)
        if slots and getattr(st, "action_slot", None) is None:
            st.action_slot = slots[0]
        tr.mute = True
        ad.action = None
        for pb in pose.bones:                       # back to the rest pose
            pb.rotation_euler = (0, 0, 0)
            pb.location = (0, 0, 0)
        arm.rotation_euler = (0, 0, 0)
    return act


def wrap_yaw(frames, start_deg=170.0, end_deg=190.0):
    """{frame: yaw radians} straight from atan2 of a heading turning start_deg -> end_deg: it wraps +pi -> -pi in
    the middle (the #111 bug, the `wrap` variant of the demos)."""
    n = len(frames)
    out = {}
    for i, f in enumerate(frames):
        h = math.radians(start_deg + (end_deg - start_deg) * i / max(1, n - 1))
        out[f] = math.atan2(math.sin(h), math.cos(h))
    return out
