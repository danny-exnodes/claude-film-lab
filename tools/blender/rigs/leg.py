"""Sample rig: bird biped legs (issue #86). Pelvis (root, travels forward: root motion) and per side thigh - shin -
tarsus - toe in the sagittal plane. `walk`: each foot follows rigs/core.foot_cycle in the world (planted in stance,
C1 swing with a sin^2 lift, the two feet half a cycle apart), the knee from two_bone_ik (pole forward), the toe lies
flat in stance and curls in the swing, the pelvis dips twice per cycle and sways to the stance leg. Broken variant
`slide`: the feet are keyed in body space (no foot lock): they drift with the body while on the ground ("chân lủng
lẳng / trượt"). Runs inside Blender; loaded by tools/blender/rigs/demo.py."""
import math

import build as _b      # demo.py puts tools/blender/rigs/ on sys.path
from build import add_bone, axis_sign, bake, core, editing, ellipsoid, mesh_object, new_armature, set_props, skin, tube

HIP_Z, HIP_X = 1.0, 0.11
SEG = {"thigh": 0.36, "shin": 0.40, "tarsus": 0.30, "toe": 0.16}
REST = {"thigh": math.radians(-70.0), "shin": math.radians(-115.0), "tarsus": math.radians(-80.0),
        "toe": math.radians(-180.0)}       # absolute angles in the YZ plane (atan2(z, y)); front = -Y
STRIDE, DUTY, LIFT = 0.55, 0.62, 0.10


def _ray(p, ang, length):
    return (p[0], p[1] + length * math.cos(ang), p[2] + length * math.sin(ang))


def _rest_points(x):
    hip = (x, 0.0, HIP_Z)
    knee = _ray(hip, REST["thigh"], SEG["thigh"])
    ankle = _ray(knee, REST["shin"], SEG["shin"])
    toe0 = _ray(ankle, REST["tarsus"], SEG["tarsus"])
    tip = _ray(toe0, REST["toe"], SEG["toe"])
    return hip, knee, ankle, toe0, tip


def build(coll, broken=None):
    arm = new_armature("leg_rig", coll)
    sides = {"L": HIP_X, "R": -HIP_X}
    with editing(arm) as eb:
        add_bone(eb, "pelvis", (0.0, 0.12, HIP_Z + 0.02), (0.0, -0.18, HIP_Z + 0.02))
        for s, x in sides.items():
            hip, knee, ankle, toe0, tip = _rest_points(x)
            add_bone(eb, f"thigh.{s}", hip, knee, parent="pelvis")
            add_bone(eb, f"shin.{s}", knee, ankle, parent=f"thigh.{s}", connect=True)
            add_bone(eb, f"tarsus.{s}", ankle, toe0, parent=f"shin.{s}", connect=True)
            add_bone(eb, f"toe.{s}", toe0, tip, parent=f"tarsus.{s}", connect=True)
    meshes = []
    v, f = ellipsoid((0.0, -0.02, HIP_Z + 0.16), (0.16, 0.26, 0.14))
    body = mesh_object("leg_body", v, f, coll)
    skin(body, arm, [[("pelvis", 1.0)]] * len(v))
    meshes.append(body)
    for s, x in sides.items():
        pts = _rest_points(x)
        names = [f"thigh.{s}", f"shin.{s}", f"tarsus.{s}", f"toe.{s}"]
        path, weights, radii = [], [], []
        for k, (a, b) in enumerate(zip(pts, pts[1:])):
            for j in range(4 if k < 3 else 5):
                u = j / 4.0
                path.append(tuple(a[i] + (b[i] - a[i]) * u for i in range(3)))
                radii.append(0.035 - 0.006 * k)
                weights.append(names[k])
        path[0] = (x, 0.0, HIP_Z - 0.02)                    # the leg starts under the body, with a gap
        verts, faces = tube(path, radii, seg=8)
        leg = mesh_object(f"leg_{s}", verts, faces, coll)
        skin(leg, arm, [[(w, 1.0)] for w in weights for _ in range(8)])
        meshes.append(leg)
    set_props(arm, feet=("toe.L", "toe.R"), main=("pelvis",))
    signs = {b.name: axis_sign(arm, b.name) for b in arm.data.bones}
    return {"arm": arm, "meshes": meshes, "signs": signs, "sides": sides}


def bake_walk(rig, fps=24, seconds=2.0, broken=None, cycles=2):
    """`cycles` steps of each foot over `seconds`, the pelvis travelling forward (-Y) STRIDE per cycle."""
    arm, signs = rig["arm"], rig["signs"]
    frames = list(range(1, int(round(seconds * fps)) + 1))
    yaw = _b.wrap_yaw(frames) if broken == "wrap" else None
    period = seconds / cycles

    def pose(f):
        t = (f - 1) / float(fps)
        ph = t / period
        bob, sway = core.pelvis(ph, bob=0.018, sway=0.0)   # sideways sway needs hip roll: not in this planar rig
        travel = -STRIDE * ph
        out = {"pelvis": {"loc": _pelvis_loc(arm, (sway, travel, bob))}}
        for s, x in rig["sides"].items():
            off = 0.0 if s == "L" else 0.5
            hip, knee0, ankle0, toe0, tip0 = _rest_points(x)
            hip = (hip[0] + sway, hip[1] + travel, hip[2] + bob)
            if broken == "slide":           # feet in body space: they swing under the body and never lock
                p = (ph + off) % 1.0
                fx = 0.5 * STRIDE * math.cos(2 * math.pi * p)
                fz = LIFT * max(0.0, math.sin(2 * math.pi * p)) ** 2
                toe = (x + sway, toe0[1] + travel + fx, toe0[2] + fz)
                curl = 0.0
            else:
                fx, fz, _c = core.foot_world(ph + off, DUTY, STRIDE, LIFT)
                plant = STRIDE * off - STRIDE * DUTY / 2.0   # lands half a stance ahead of the hip, leaves behind
                toe = (x, toe0[1] - fx + plant, toe0[2] + fz)
                curl = core.toe_curl(ph + off, DUTY, 30.0)
            ankle = _b.mathutils.Vector(toe) - _b.mathutils.Vector(_ray((0, 0, 0), REST["tarsus"], SEG["tarsus"]))
            knee, _ok = core.two_bone_ik(hip, tuple(ankle), SEG["thigh"], SEG["shin"],
                                         (x, hip[1] - 1.0, hip[2] - 0.2))
            ang = {"thigh": math.atan2(knee[2] - hip[2], knee[1] - hip[1]),
                   "shin": math.atan2(ankle[2] - knee[2], ankle[1] - knee[1]),
                   "tarsus": REST["tarsus"], "toe": REST["toe"] - math.radians(curl)}   # toes lift and curl
            acc = 0.0
            for name in ("thigh", "shin", "tarsus", "toe"):
                d = _wrap(ang[name] - REST[name] - acc)
                acc += d
                out[f"{name}.{s}"] = {"rot": (signs[f"{name}.{s}"] * d, 0.0, 0.0)}
        if yaw:
            out["_object"] = {"rot_z": yaw[f]}
        return out
    return bake(arm, "walk", frames, pose, label_vi="Đi", fps=fps)


def _wrap(a):
    return math.atan2(math.sin(a), math.cos(a))


def _pelvis_loc(arm, world_delta):
    """A world-space offset (dx, dy, dz) as the pelvis bone's local location (its rest axes)."""
    m = arm.data.bones["pelvis"].matrix_local.to_3x3()
    return tuple(m.transposed() @ _b.mathutils.Vector(world_delta))
