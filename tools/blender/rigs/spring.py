"""Sample rig: secondary motion (issue #86) - a tail / whisker / mane chain hanging off a driven base bone. The base
nods and swings (the body's motion); `follow` bakes the chain with rigs/core.spring_chain: each link follows the
one before with a damped spring, so the lag grows toward the tip and the tip overshoots a little and settles
(follow-through). The tube is skinned with B-spline weights. Broken variant `linear`: the chain copies the base
with no lag, keyed every few frames with LINEAR interpolation (stiff, mechanical).
add_secondary() is the reusable part: bake follow-through onto any chain of an agent's rig.
Runs inside Blender; loaded by tools/blender/rigs/demo.py."""
import math

import build as _b      # demo.py puts tools/blender/rigs/ on sys.path
from build import add_bone, add_chain, bake, chain_weights, core, editing, mesh_object, new_armature, set_props, skin, tube

N_LINKS = 8
LENGTH = 1.2
BASE_Z = 1.0


def build(coll, broken=None):
    arm = new_armature("spring_rig", coll)
    with editing(arm) as eb:
        add_bone(eb, "base", (0.0, -0.2, BASE_Z), (0.0, 0.0, BASE_Z))
        pts = [(0.0, LENGTH * i / N_LINKS, BASE_Z - 0.05 * (i / N_LINKS) ** 2) for i in range(N_LINKS + 1)]
        names = add_chain(eb, "tail", pts, parent="base")
    rings = N_LINKS * 4 + 1
    path = [(0.0, LENGTH * i / (rings - 1), BASE_Z - 0.05 * (i / (rings - 1)) ** 2) for i in range(rings)]
    radii = [0.06 * (1.0 - 0.8 * i / (rings - 1)) for i in range(rings)]
    verts, faces = tube(path, radii, seg=10)
    tail = mesh_object("spring_tail", verts, faces, coll)
    w = []
    for i in range(rings):
        w += [chain_weights(i / (rings - 1), names)] * 10
    skin(tail, arm, w)
    set_props(arm, spine=names, main=("base", names[-1]))
    return {"arm": arm, "meshes": [tail], "bones": names}


def drive(frames, fps, seconds):
    """Base motion (degrees): a nod and a swing with quick starts, the kind of body motion a tail must follow."""
    out = []
    for f in frames:
        t = (f - 1) / float(fps)
        k = (t / seconds) % 1.0
        nod = 25.0 * core.min_jerk(min(1.0, k / 0.25)) - 25.0 * core.min_jerk(min(1.0, max(0.0, (k - 0.5) / 0.25)))
        swing = 30.0 * math.sin(2.0 * math.pi * k)
        out.append((nod, swing))
    return out


def add_secondary(arm, chain, base_angles, fps, freq_hz=2.5, damping=0.5):
    """Follow-through of `chain` behind a driver: base_angles = [(x_deg, z_deg)] per frame (the driver's motion).
    -> {frame index: {bone: (x, y, z) radians}} of LOCAL bend per link (each link bends by its lag behind the one
    before), ready for build.bake."""
    xs = core.spring_chain([a[0] for a in base_angles], len(chain), fps, freq_hz, damping)
    zs = core.spring_chain([a[1] for a in base_angles], len(chain), fps, freq_hz, damping)
    out = []
    for i in range(len(base_angles)):
        prev_x, prev_z = base_angles[i]
        row = {}
        for k, name in enumerate(chain):
            row[name] = (math.radians(xs[k][i] - prev_x), 0.0, math.radians(zs[k][i] - prev_z))
            prev_x, prev_z = xs[k][i], zs[k][i]
        out.append(row)
    return out


def bake_follow(rig, fps=24, seconds=2.0, broken=None):
    arm, names = rig["arm"], rig["bones"]
    frames = list(range(1, int(round(seconds * fps)) + 1))
    base = drive(frames, fps, seconds)
    yaw = _b.wrap_yaw(frames) if broken == "wrap" else None
    if broken == "linear":
        keys = sorted(set(list(range(1, frames[-1] + 1, 6)) + [frames[-1]]))

        def stiff(f):
            nod, swing = base[f - 1]
            out = {"base": {"rot": (math.radians(nod), 0.0, math.radians(swing))}}
            for nm in names:
                out[nm] = {"rot": (0.0, 0.0, 0.0)}
            return out
        return bake(arm, "follow", keys, stiff, interpolation="LINEAR", label_vi="Rung theo", fps=fps)
    lag = add_secondary(arm, names, base, fps)

    def pose(f):
        nod, swing = base[f - 1]
        out = {"base": {"rot": (math.radians(nod), 0.0, math.radians(swing))}}
        for nm, r in lag[f - 1].items():
            out[nm] = {"rot": r}
        if yaw:
            out["_object"] = {"rot_z": yaw[f]}
        return out
    return bake(arm, "follow", frames, pose, label_vi="Rung theo", fps=fps)
