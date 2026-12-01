"""Sample rig: bird wings (issue #86). Body bone (root) and per side the arm chain wing_upper - wing_fore - wing_hand
(shoulder, elbow, wrist) with the feather groups secondaries (on the forearm) and primaries (on the hand); a body
ellipsoid and one wing card per side skinned with B-spline weights along the arm and blended into the feather
bones toward the trailing edge. `flap` follows rigs/core.wing_pose: a downstroke shorter than the upstroke, elbow,
wrist and feathers lagging the shoulder (overlapping action), the wing folding back and the feathers twisting on the
upstroke, the body bobbing against the wing. Broken variants: `hinge` (one rigid bone per wing, three LINEAR keys:
"cánh đập như quạt giấy") and `penetrate` (the stroke swings the wing through the body).
Runs inside Blender; loaded by tools/blender/rigs/demo.py."""
import math

import build as _b      # demo.py puts tools/blender/rigs/ on sys.path
from build import add_bone, bake, chain_weights, core, editing, ellipsoid, mesh_object, new_armature, set_props, skin

BODY_Z = 1.0
BODY_R = (0.2, 0.34, 0.15)
SHOULDER_X = 0.215
SEGS = (0.3, 0.3, 0.26)           # upper arm, forearm, hand
SPAN_N, CHORD_N = 24, 4


def build(coll, broken=None):
    arm = new_armature("wing_rig", coll)
    with editing(arm) as eb:
        add_bone(eb, "body", (0.0, 0.2, BODY_Z), (0.0, -0.25, BODY_Z))
        for s, sgn in (("L", 1.0), ("R", -1.0)):
            x = [SHOULDER_X, SHOULDER_X + SEGS[0], SHOULDER_X + SEGS[0] + SEGS[1], SHOULDER_X + sum(SEGS)]
            p = [(sgn * v, 0.0, BODY_Z) for v in x]
            add_bone(eb, f"wing_upper.{s}", p[0], p[1], parent="body")
            add_bone(eb, f"wing_fore.{s}", p[1], p[2], parent=f"wing_upper.{s}", connect=True)
            add_bone(eb, f"wing_hand.{s}", p[2], p[3], parent=f"wing_fore.{s}", connect=True)
            add_bone(eb, f"secondaries.{s}", (sgn * (x[1] + 0.05), 0.02, BODY_Z), (sgn * (x[2] - 0.02), 0.2, BODY_Z),
                     parent=f"wing_fore.{s}")
            add_bone(eb, f"primaries.{s}", (sgn * (x[2] + 0.04), 0.02, BODY_Z), (sgn * (x[3] + 0.06), 0.16, BODY_Z),
                     parent=f"wing_hand.{s}")
    v, f = ellipsoid((0.0, 0.0, BODY_Z), BODY_R)
    body = mesh_object("wing_bird_body", v, f, coll)
    skin(body, arm, [[("body", 1.0)]] * len(v))
    meshes = [body]
    for s, sgn in (("L", 1.0), ("R", -1.0)):
        arm_bones = [f"wing_upper.{s}", f"wing_fore.{s}", f"wing_hand.{s}"]
        verts, weights, faces = [], [], []
        span = sum(SEGS)
        for i in range(SPAN_N + 1):
            u = i / SPAN_N
            chord = 0.26 - 0.08 * u
            for j in range(CHORD_N + 1):
                c = j / CHORD_N
                verts.append((sgn * (SHOULDER_X + 0.005 + span * u), chord * c, BODY_Z))
                if broken == "hinge":
                    weights.append([(arm_bones[0], 1.0)])
                    continue
                r = min(1.0, max(0.0, (u - 0.22) / 0.18))           # feathers start on the forearm, not the root
                fe = 0.6 * c * r * r * (3 - 2 * r)
                w = {b: x * (1.0 - fe) for b, x in chain_weights(u, arm_bones)}
                k = min(1.0, max(0.0, (u - 0.45) / 0.25))         # secondaries -> primaries along the span
                k = k * k * (3 - 2 * k)
                if fe > 0:
                    w[f"secondaries.{s}"] = w.get(f"secondaries.{s}", 0.0) + fe * (1 - k)
                    w[f"primaries.{s}"] = w.get(f"primaries.{s}", 0.0) + fe * k
                weights.append([(b, x) for b, x in w.items() if x > 1e-6])
        for i in range(SPAN_N):
            for j in range(CHORD_N):
                a = i * (CHORD_N + 1) + j
                q = (a, a + CHORD_N + 1, a + CHORD_N + 2, a + 1)
                faces.append(q if sgn > 0 else q[::-1])
        wing = mesh_object(f"wing_card_{s}", verts, faces, coll)
        skin(wing, arm, weights)
        meshes.append(wing)
    set_props(arm, main=("body", "wing_hand.L", "wing_hand.R"))
    return {"arm": arm, "meshes": meshes}


def bake_flap(rig, fps=24, seconds=2.0, broken=None, beats=2):
    """`beats` wing beats over `seconds`."""
    arm = rig["arm"]
    frames = list(range(1, int(round(seconds * fps)) + 1))
    period = seconds / beats
    yaw = _b.wrap_yaw(frames) if broken == "wrap" else None
    if broken == "hinge":                    # three keys per beat, LINEAR, no lag, no fold: a paper fan
        step = max(1, int(round(period * fps / 2)))
        keys = sorted(set(list(range(1, frames[-1] + 1, step)) + [frames[-1]]))

        def fan(f):
            up = ((f - 1) // step) % 2 == 0
            a = math.radians(45.0 if up else -40.0)
            return {"wing_upper.L": {"rot": (a, 0.0, 0.0)}, "wing_upper.R": {"rot": (a, 0.0, 0.0)}}
        return bake(arm, "flap", keys, fan, interpolation="LINEAR", label_vi="Vỗ cánh", fps=fps)
    params = {"amp": 110.0, "offset": -10.0} if broken == "penetrate" else None

    def pose(f):
        t = (f - 1) / float(fps)
        p = core.wing_pose(t / period, params)
        out = {"body": {"loc": (0.0, 0.0, 0.0)}}
        out["body"]["loc"] = _body_loc(arm, p["body_z"])
        for s, mirror in (("L", 1.0), ("R", -1.0)):
            for joint, bone in (("shoulder", "wing_upper"), ("elbow", "wing_fore"), ("wrist", "wing_hand"),
                                ("primaries", "primaries"), ("secondaries", "secondaries")):
                x, y, z = p[joint]
                out[f"{bone}.{s}"] = {"rot": (math.radians(x), math.radians(mirror * y), math.radians(mirror * z))}
        if yaw:
            out["_object"] = {"rot_z": yaw[f]}
        return out
    return bake(arm, "flap", frames, pose, label_vi="Vỗ cánh", fps=fps)


def _body_loc(arm, dz):
    m = arm.data.bones["body"].matrix_local.to_3x3()
    return tuple(m.transposed() @ _b.mathutils.Vector((0.0, 0.0, dz)))
