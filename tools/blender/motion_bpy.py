"""Blender side of the motion tools (issues #79, #86, #111): runs inside Blender 5.x (bpy), loaded by path from
tools/blender/scene.py, motion_probe.py and the rigs:

    action_fcurves(action)              # every F-curve of an action: Blender 5 layered actions (layers > strips >
                                        # channelbags) and the legacy action.fcurves of older files
    played_actions(ob)                  # [(action, slot or None, scale)] the object plays: active action + NLA strips
    rotation_channels(objects)          # keyed rotation channels as motion.scan_channels input
    rotation_scan(objects)              # findings of motion.rotation_jumps / quaternion_flips (ERROR = a flash)
    setup_dof(cam, dof, enabled)        # camera.dof -> cam.data.dof
    focus_resolver(built)               # resolve(focus, t) -> world point of an asset, bone or object, evaluated

Other scripts that read F-curves load this file and call action_fcurves (DECISIONS 2.2: the one Blender-5 reader).
"""
import importlib.util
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


# ------------------------------------------------------------------ F-curves (#111, #86)
def action_fcurves(action, slot=None):
    """Every F-curve of an action. Blender >= 4.4 stores them per layer > strip > channelbag (one bag per slot); a
    slot limits the result to that slot's bag. Older actions (and Blender < 4.4) keep action.fcurves."""
    if action is None:
        return []
    layers = getattr(action, "layers", None)
    if layers is not None and len(layers):
        out = []
        for layer in layers:
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", ()):
                    if slot is not None and getattr(bag, "slot", None) is not None and bag.slot != slot:
                        continue
                    out.extend(bag.fcurves)
        return out
    return list(getattr(action, "fcurves", ()) or ())


def played_actions(ob):
    """[(action, slot or None, nla scale)] that `ob` plays: its active action and the actions of its unmuted NLA
    strips (scene.py plays imported actions as an NLA strip)."""
    ad = getattr(ob, "animation_data", None)
    if ad is None:
        return []
    out = []
    if ad.action is not None:
        out.append((ad.action, getattr(ad, "action_slot", None), 1.0))
    for tr in ad.nla_tracks:
        if tr.mute:
            continue
        for st in tr.strips:
            if st.action is not None and not st.mute:
                out.append((st.action, getattr(st, "action_slot", None), float(st.scale or 1.0)))
    return out


def _owner_label(ob):
    return ob.name


def rotation_channels(objects, dense_only=False):
    """Keyed rotation channels of the actions the objects play -> [{"label", "kind": "euler"|"quat", "keys"}].
    Euler keys are (action frame, radians); quaternion channels give (frame, w, x, y, z) at the frames every
    component is keyed. dense_only keeps curves keyed about every frame (what #111 asked for); default all."""
    out, seen = [], set()
    for ob in objects:
        for act, slot, _scale in played_actions(ob):
            if (ob.name, act.name) in seen:
                continue
            seen.add((ob.name, act.name))
            quats = {}
            for fc in action_fcurves(act, slot):
                dp = fc.data_path
                pts = [(kp.co[0], kp.co[1]) for kp in fc.keyframe_points]
                if len(pts) < 2:
                    continue
                if dense_only and (pts[-1][0] - pts[0][0]) / (len(pts) - 1) > 1.5:
                    continue
                if dp.endswith("rotation_euler"):
                    out.append({"label": motion.channel_label(_owner_label(ob), dp, fc.array_index) + f" ({act.name})",
                                "kind": "euler", "keys": pts})
                elif dp.endswith("rotation_quaternion"):
                    quats.setdefault(dp, {})[fc.array_index] = dict(pts)
            for dp, comps in quats.items():
                if len(comps) < 4:
                    continue
                frames = sorted(set.intersection(*(set(c) for c in comps.values())))
                keys = [(f, comps[0][f], comps[1][f], comps[2][f], comps[3][f]) for f in frames]
                if len(keys) >= 2:
                    out.append({"label": motion.channel_label(_owner_label(ob), dp) + f" ({act.name})", "kind": "quat",
                                "keys": keys})
    return out


def rotation_scan(objects, max_step_deg=motion.MAX_STEP_DEG):
    """Rotation findings (motion.finding_text prints them) of every keyed rotation channel the objects play."""
    return motion.scan_channels(rotation_channels(objects), max_step_deg=max_step_deg)


# ------------------------------------------------------------------ depth of field (#79)
def setup_dof(cam, dof, enabled=True):
    """camera.dof of a normalized shot -> cam.data.dof (use_dof false when dof is missing, off, or --no-dof)."""
    d = cam.data.dof
    on = bool(dof) and bool(enabled) and bool(dof.get("enabled", True))
    d.use_dof = on
    if dof:
        d.aperture_fstop = float(dof.get("fstop", 2.8))
        d.aperture_blades = int(dof.get("blades", 0))
        d.aperture_rotation = math.radians(float(dof.get("rotation", 0.0)))
        d.aperture_ratio = float(dof.get("ratio", 1.0))
    return on


def apply_focus(cam, focus):
    """Set the focus distance and f-stop of one frame (spec.focus_at result)."""
    cam.data.dof.focus_distance = float(focus["distance"])
    cam.data.dof.aperture_fstop = float(focus["fstop"])


def _descendants(ob):
    out = []
    for c in ob.children:
        out.append(c)
        out += _descendants(c)
    return out


def _bbox_centre(objects, dg):
    lo = [1e18] * 3
    hi = [-1e18] * 3
    for o in objects:
        ev = o.evaluated_get(dg)
        for c in ev.bound_box:
            w = ev.matrix_world @ mathutils.Vector(c)
            lo = [min(a, b) for a, b in zip(lo, w)]
            hi = [max(a, b) for a, b in zip(hi, w)]
    if hi[0] < lo[0]:
        return None
    return [(a + b) / 2.0 for a, b in zip(lo, hi)]


def _base(name):
    """'Head.001' -> 'Head' (Blender renames on import when a name is taken)."""
    head, dot, tail = name.rpartition(".")
    return head if dot and tail.isdigit() and len(tail) == 3 else name


class FocusError(RuntimeError):
    """A camera.dof focus names a bone or object the asset does not have."""


def focus_resolver(built):
    """resolve(focus, t) for spec.focus_at, reading the posed scene (call after the frame is posed): `asset` = the
    centre of its evaluated bounding box (meshes and hair), `asset.part` = a pose bone (midpoint of head and tail) of
    an armature in the asset, else an object of the asset named `part` (a `.001` suffix tolerated), else a part of a
    preset rig (giot: body, hipL, ...). FocusError lists what the asset has."""
    roots = {a["id"]: (root, rig) for a, root, rig in built}

    def resolve(focus, t):
        aid, _, part = str(focus).partition(".")
        root, rig = roots[aid]
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        kids = _descendants(root)
        if not part:
            geo = [o for o in kids if o.type in ("MESH", "CURVES")]
            c = _bbox_centre(geo, dg) if geo else None
            return c if c is not None else list(root.matrix_world.translation)
        bones = []
        for arm in (o for o in kids if o.type == "ARMATURE"):
            ev = arm.evaluated_get(dg)
            pb = ev.pose.bones.get(part)
            if pb is not None:
                head, tail = ev.matrix_world @ pb.head, ev.matrix_world @ pb.tail
                return list((head + tail) * 0.5)
            bones += [b.name for b in arm.pose.bones]
        for o in kids:
            if o.name == part or _base(o.name) == part:
                return list(o.evaluated_get(dg).matrix_world.translation)
        if rig and part in (rig.get("parts") or {}):
            return list(rig["parts"][part].matrix_world.translation)
        names = bones or [_base(o.name) for o in kids if o.type != "EMPTY"] or list((rig or {}).get("parts") or [])
        shown = ", ".join(names[:15]) + (", ..." if len(names) > 15 else "")
        raise FocusError(f"camera.dof.focus: bone or object {part!r} not in asset {aid!r} ({shown or 'nothing named'})")
    return resolve
