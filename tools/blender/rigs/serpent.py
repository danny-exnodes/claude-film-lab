"""Sample rig: serpent / dragon body (issue #86). A spine of N bones (default 24) along +Y (head at -Y, the asset's
front), a tapered tube skinned with cubic B-spline weights over 3-4 bones + Preserve Volume, and `undulate`: a
travelling wave head -> tail (lateral, with a smaller vertical wave). Broken variant `kink`: rigid weights (one bone
per vertex): the body bends at the joints only ("gãy khúc"). A long creature that coils tighter than this needs more
bones or a Curve modifier along a spline (blender-method.md), never fewer weights.
Runs inside Blender; loaded by tools/blender/rigs/demo.py."""
import math

import build as _b      # demo.py puts tools/blender/rigs/ on sys.path
from build import add_chain, bake, chain_weights, core, editing, mesh_object, new_armature, set_props, skin, tube

N_BONES = 24
LENGTH = 4.0
RADIUS = 0.13


def build(coll, broken=None, n=N_BONES, length=LENGTH, radius=RADIUS):
    arm = new_armature("serpent_rig", coll)
    y0 = -length / 2.0
    pts = [(0.0, y0 + length * i / n, radius) for i in range(n + 1)]
    with editing(arm) as eb:
        names = add_chain(eb, "spine", pts)
    rings = n * 4 + 1
    path = [(0.0, y0 + length * i / (rings - 1), radius) for i in range(rings)]
    radii = [radius * (1.0 - 0.75 * (i / (rings - 1)) ** 1.5) for i in range(rings)]
    verts, faces = tube(path, radii, seg=12)
    body = mesh_object("serpent_body", verts, faces, coll)
    weights = []
    for i in range(rings):                  # one ring of 12 vertices per sample along the body (tube caps add none)
        weights += [chain_weights(i / (rings - 1), names, rigid=(broken == "kink"))] * 12
    skin(body, arm, weights, preserve_volume=True)
    set_props(arm, spine=names, main=(names[0], names[-1]))
    return {"arm": arm, "meshes": [body], "bones": names}


def bake_undulate(rig, fps=24, seconds=2.0, broken=None):
    arm, names = rig["arm"], rig["bones"]
    n = len(names)
    frames = list(range(1, int(round(seconds * fps)) + 1))
    yaw = _b.wrap_yaw(frames) if broken == "wrap" else None

    def pose(f):
        t = (f - 1) / float(fps)
        lat = core.wave_angles(n, t, amp_deg=20.0, wavelength_bones=12.0, period_s=seconds, envelope=(0.4, 1.0))
        ver = core.wave_angles(n, t, amp_deg=4.0, wavelength_bones=16.0, period_s=seconds, envelope=(0.2, 0.6),
                               phase=1.1)
        out = {nm: {"rot": (math.radians(ver[i]), 0.0, math.radians(lat[i]))} for i, nm in enumerate(names)}
        if yaw:
            out["_object"] = {"rot_z": yaw[f]}
        return out
    return bake(arm, "undulate", frames, pose, label_vi="Uốn mình", fps=fps)
