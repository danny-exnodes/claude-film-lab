"""Inside Blender 5.x (headless, CPU, no render): put the rig of a rig plan on the full-detail creature mesh (phôi là
chính, issue #97). Run by tools/blender/blender.py auto-rig, never by hand:

  blender -b --factory-startup [CLEAN.blend] --python-exit-code 1 -P tools/blender/autorig.py -- --src CLEAN.blend|.glb
          --plan rig_plan.npz --plan-json rig_plan.json --out DIR --name NAME [--frames 48] [--no-test-actions]

1. the clean mesh (the .blend opened by Blender: its biggest visible mesh outside the "source" collection; or the GLB
   imported); its vertices are matched to the plan's by position (KD-tree, tolerance 1e-5 of the size): refused when
   more than 0.1 % do not match (the plan was made from another mesh);
2. armature from the plan's bones (edit bones, parents, connect, deform flags), IK constraints + pole targets on the
   limbs, spring chains as bones with custom properties film_spring_stiffness / film_spring_damping;
3. vertex groups from the plan's weights (exact floats, bmesh deform layer), Armature modifier with Preserve Volume;
4. --test-actions (default): four actions with custom property label_vi, baked per frame at 24 fps:
   test_walk_cycle ("Đi thử": body bobs, feet stepping in place through the IK targets), test_spine_wave ("Uốn sống
   lưng"), test_head_turn ("Quay đầu"), test_spring_shake ("Rung chuỗi": the body sways, the chains lag behind with the
   damped spring of tools/blender/phoi.py spring_follow); per action the metrics slide_mm (feet in stance, as the
   motion check measures it), max_bend_deg (adjacent spine bones, beyond rest), edge_stretch_p99 / _max (posed vs
   rest edge length; > 1.6 = torn, "rách");
5. DIR/<NAME>_rig.blend + DIR/rig_report.json. Existing files are never replaced (exit 1).
These are sanity numbers of the rig, not the motion-quality gate (blender-motion's motion check, issue #86).
Adapted from the owner's trial scripts than-long-p1/{p1_rig,p1_motion}.py (projects/.../film3d-blender/, the lab's
own code): armature/IK/weights assignment and the lag-bake rule.
"""
import json
import math
import os
import sys
import time

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector, kdtree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phoi  # noqa: E402  (numpy only on this path: spring_follow, edge_stretch, bend_angles)

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def opt(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


def say(msg):
    print(f"film-blender: {msg}", flush=True)


SRC = os.path.abspath(opt("--src"))
PLAN = os.path.abspath(opt("--plan"))
PLAN_JSON = os.path.abspath(opt("--plan-json"))
OUT = os.path.abspath(opt("--out"))
NAME = opt("--name") or "creature"
FRAMES = int(opt("--frames", "48"))
TEST = "--no-test-actions" not in argv
FPS = 24
FILES = {"blend": f"{NAME}_rig.blend", "json": "rig_report.json"}
LABELS = {"test_walk_cycle": "Đi thử", "test_spine_wave": "Uốn sống lưng", "test_head_turn": "Quay đầu",
          "test_spring_shake": "Rung chuỗi"}
TORN = 1.6


def _motion_bpy():
    """tools/blender/motion_bpy.py, loaded once by path under the module key its other users share (scene.py,
    motion_probe.py, bpy_web_glb.py: film_blender_motion_bpy)."""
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


def mesh_object():
    if SRC.lower().endswith((".glb", ".gltf")):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=SRC)
        obs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        if not obs:
            raise SystemExit(f"no mesh in {SRC}")
        bpy.ops.object.select_all(action="DESELECT")
        for o in obs:
            o.select_set(True)
        bpy.context.view_layer.objects.active = obs[0]
        bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
        if len(obs) > 1:
            bpy.ops.object.join()
        ob = bpy.context.view_layer.objects.active
        for o in [o for o in bpy.context.scene.objects if o.type != "MESH"]:
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        return ob
    src = bpy.data.collections.get("source")
    hidden = set(src.all_objects) if src else set()
    obs = [o for o in bpy.context.scene.objects if o.type == "MESH" and o not in hidden and not o.hide_get()]
    if not obs:
        raise SystemExit(f"no visible mesh outside the 'source' collection in {SRC}")
    ob = max(obs, key=lambda o: len(o.data.vertices))
    if ob.matrix_world != Matrix.Identity(4):
        bpy.ops.object.select_all(action="DESELECT")
        ob.select_set(True)
        bpy.context.view_layer.objects.active = ob
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return ob


def match(ob, Vp, size):
    """Blender vertex -> plan vertex, by position. SystemExit when more than 0.1 % stay unmatched."""
    me = ob.data
    n = len(me.vertices)
    Vb = np.empty(n * 3)
    me.vertices.foreach_get("co", Vb)
    Vb = Vb.reshape(-1, 3)
    kd = kdtree.KDTree(len(Vp))
    for i, p in enumerate(Vp):
        kd.insert(p, i)
    kd.balance()
    tol = max(1e-5 * size, 1e-7)
    m = np.empty(n, np.int64)
    bad = 0
    worst = 0.0
    for i, p in enumerate(Vb):
        _, j, dist = kd.find(p)
        m[i] = j
        worst = max(worst, dist)
        bad += dist > tol
    if bad > 0.001 * n:
        raise SystemExit(f"refusing: {bad} of {n} mesh vertices are not in the rig plan (worst {worst:.3g}): the plan "
                         "was made from another mesh (run mesh-regions on this clean GLB)")
    return m, Vb, {"verts": n, "plan_verts": int(len(Vp)), "unmatched": int(bad), "worst_distance": worst}


def build_armature(ob, bones):
    coll = ob.users_collection[0] if ob.users_collection else bpy.context.scene.collection
    arm = bpy.data.armatures.new(f"{NAME}_rig")
    rig = bpy.data.objects.new(f"{NAME}_rig", arm)
    coll.objects.link(rig)
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm.edit_bones
    for b in bones:
        e = eb.new(b["name"])
        e.head, e.tail, e.roll = Vector(b["head"]), Vector(b["tail"]), 0.0
        e.use_deform = bool(b["deform"])
    for b in bones:
        if b["parent"]:
            e = eb[b["name"]]
            e.parent = eb[b["parent"]]
            e.use_connect = bool(b["connect"]) and (e.parent.tail - e.head).length < 1e-5
    bpy.ops.object.mode_set(mode="POSE")
    for b in bones:
        pb = rig.pose.bones[b["name"]]
        pb.rotation_mode = "QUATERNION"
        if b.get("ik"):
            c = pb.constraints.new("IK")
            c.name = "IK"
            c.target, c.subtarget = rig, b["ik"]["target"]
            c.pole_target, c.pole_subtarget = rig, b["ik"]["pole"]
            c.pole_angle = 0.0
            c.chain_count = int(b["ik"]["chain_count"])
            c.use_tail = True
        if b.get("spring"):
            pb["film_spring_stiffness"] = float(b["spring"]["stiffness"])
            pb["film_spring_damping"] = float(b["spring"]["damping"])
    bpy.ops.object.mode_set(mode="OBJECT")
    return rig


def assign_weights(ob, rig, bones, m, vi, bi, w, n_plan):
    names = [b["name"] for b in bones]
    for b in bones:
        if b["deform"] and b["name"] not in ob.vertex_groups:
            ob.vertex_groups.new(name=b["name"])
    gidx = {vg.name: vg.index for vg in ob.vertex_groups}
    starts = np.searchsorted(vi, np.arange(n_plan + 1))
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    dl = bm.verts.layers.deform.verify()
    bm.verts.ensure_lookup_table()
    infl = 0
    for v in range(len(bm.verts)):
        p = m[v]
        dv = bm.verts[v][dl]
        k0, k1 = starts[p], starts[p + 1]
        infl = max(infl, k1 - k0)
        for k in range(k0, k1):
            dv[gidx[names[int(bi[k])]]] = float(w[k])
    bm.to_mesh(ob.data)
    bm.free()
    mod = ob.modifiers.new("Armature", "ARMATURE")
    mod.object = rig
    mod.use_deform_preserve_volume = True
    return infl


def evaluated_coords(ob):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg)
    me = ev.to_mesh()
    P = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", P)
    ev.to_mesh_clear()
    return P.reshape(-1, 3)


def local_axis(rig, name, axis):
    return Vector(rig.data.bones[name].matrix_local.to_3x3().inverted() @ Vector(axis)).normalized()


def key_rot(rig, name, axis, angle, frame):
    pb = rig.pose.bones[name]
    pb.rotation_quaternion = Quaternion(local_axis(rig, name, axis), float(angle))
    pb.keyframe_insert("rotation_quaternion", frame=frame)


def key_loc(rig, name, delta, frame):
    pb = rig.pose.bones[name]
    pb.location = rig.data.bones[name].matrix_local.to_3x3().inverted() @ Vector(delta)
    pb.keyframe_insert("location", frame=frame)


def start_action(rig):
    if rig.animation_data:
        rig.animation_data_clear()
    rig.animation_data_create()
    for pb in rig.pose.bones:
        pb.location = (0, 0, 0)
        pb.rotation_quaternion = (1, 0, 0, 0)
        pb.scale = (1, 1, 1)


def finish_action(rig, name, frames):
    act = rig.animation_data.action
    act.name = name
    act["label_vi"] = LABELS[name]
    act.use_fake_user = True
    act.frame_start, act.frame_end = frames[0], frames[-1]
    act.use_frame_range = True
    return act


def sample_frames(frames, k=7):
    idx = np.unique(np.linspace(0, len(frames) - 1, k).round().astype(int))
    return [frames[i] for i in idx]


def joint_chain(rig, names):
    J = [np.array(rig.matrix_world @ rig.pose.bones[n].head) for n in names]
    J.append(np.array(rig.matrix_world @ rig.pose.bones[names[-1]].tail))
    return np.array(J)


def measure(ob, rig, frames, rest, E, spine, stance=None):
    """-> metrics of the active action at sampled frames."""
    sc = bpy.context.scene
    p99, mx, bend = 1.0, 1.0, 0.0
    rest_bend = phoi.bend_angles(joint_chain_rest(rig, spine)) if len(spine) > 1 else np.zeros(0)
    for f in sample_frames(frames):
        sc.frame_set(f)
        a, b = phoi.edge_stretch(rest, evaluated_coords(ob), E)
        p99, mx = max(p99, a), max(mx, b)
        if len(spine) > 1:
            bend = max(bend, float(np.abs(phoi.bend_angles(joint_chain(rig, spine)) - rest_bend).max(initial=0)))
    slide = None
    if stance:
        slide = 0.0
        for name, fr in stance.items():
            ref = None
            for f in fr:
                sc.frame_set(f)
                p = np.array(rig.matrix_world @ rig.pose.bones[name].tail)
                if ref is None:
                    ref = p
                slide = max(slide, float(np.linalg.norm((p - ref)[:2])) * 1000.0)
    m = {"slide_mm": None if slide is None else round(slide, 2), "max_bend_deg": round(bend, 2),
         "edge_stretch_p99": round(p99, 4), "edge_stretch_max": round(mx, 4)}
    return m


def joint_chain_rest(rig, names):
    J = [np.array(rig.matrix_world @ rig.data.bones[n].head_local) for n in names]
    J.append(np.array(rig.matrix_world @ rig.data.bones[names[-1]].tail_local))
    return np.array(J)


def test_actions(ob, rig, bones, plan, rep):
    names = {b["name"]: b for b in bones}
    spine = [b["name"] for b in bones if b["kind"] in ("spine", "tail")]
    nsp = max(1, len(spine))
    limbs = [b for b in bones if b.get("ik")]
    chains = plan.get("chains") or []
    frames = list(range(1, FRAMES + 1))
    bpy.context.scene.render.fps = FPS
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = frames[0], frames[-1]
    rest = evaluated_coords(ob)
    E = np.empty(len(ob.data.edges) * 2, np.int64)
    ob.data.edges.foreach_get("vertices", E)
    E = E.reshape(-1, 2)
    size = float(np.ptp(rest, axis=0).max()) or 1.0
    Z = (0.0, 0.0, 1.0)
    acts, out = [], {}

    # walk: the body bobs and sways, each foot steps in place in turn (IK target up/down), stance = target at rest
    start_action(rig)
    stance = {}
    period = FRAMES
    lift = 0.05 * size
    for f in frames:
        t = (f - 1) / period
        if spine:
            key_loc(rig, spine[0], (0.01 * size * math.sin(2 * math.pi * 2 * t), 0.0,
                                    -0.012 * size * (1 - math.cos(2 * math.pi * 2 * t))), f)
        for k, b in enumerate(limbs):
            ph = (t + k / max(1, len(limbs))) % 1.0
            up = math.sin(math.pi * ph / 0.3) if ph < 0.3 else 0.0
            key_loc(rig, b["ik"]["target"], (0.0, 0.0, lift * up), f)
            if ph >= 0.3:
                stance.setdefault(b["name"], []).append(f)
    acts.append(finish_action(rig, "test_walk_cycle", frames))
    out["test_walk_cycle"] = measure(ob, rig, frames, rest, E, spine, stance=stance if limbs else None)
    rig.animation_data.action = None

    # spine wave: each spine bone turns about Z, a travelling sine
    start_action(rig)
    amp = math.radians(6.0)
    for f in frames:
        t = (f - 1) / FRAMES
        for i, n in enumerate(spine):
            key_rot(rig, n, Z, amp * math.sin(2 * math.pi * (t - i / nsp)), f)
    acts.append(finish_action(rig, "test_spine_wave", frames))
    out["test_spine_wave"] = measure(ob, rig, frames, rest, E, spine)
    rig.animation_data.action = None

    # head turn: +-40 degrees of yaw, a little pitch
    start_action(rig)
    if "head" in names:
        for f in frames:
            t = (f - 1) / FRAMES
            q = Quaternion(local_axis(rig, "head", Z), math.radians(40) * math.sin(2 * math.pi * t))
            q = q @ Quaternion(local_axis(rig, "head", (1, 0, 0)), math.radians(10) * math.sin(4 * math.pi * t))
            pb = rig.pose.bones["head"]
            pb.rotation_quaternion = q
            pb.keyframe_insert("rotation_quaternion", frame=f)
    acts.append(finish_action(rig, "test_head_turn", frames))
    out["test_head_turn"] = measure(ob, rig, frames, rest, E, spine)
    rig.animation_data.action = None

    # spring shake: the body sways (theta spread over the spine), each chain lags behind its parent
    start_action(rig)
    theta = np.radians(15.0) * np.sin(2 * np.pi * (np.array(frames) - 1) / (FRAMES / 2))
    cum = {n: (i + 1) / nsp for i, n in enumerate(spine)}
    cum["head"] = cum.get(spine[0], 1.0) if spine else 1.0
    cum["jaw"] = cum["head"]
    for fi, f in enumerate(frames):
        for n in spine:
            key_rot(rig, n, Z, theta[fi] / nsp, f)
    for c in chains:
        par_th = theta * cum.get(c["parent"], 1.0)
        b0 = names[c["bones"][0]]["spring"] or {"stiffness": 0.13, "damping": 0.82}
        psi = phoi.spring_follow(par_th, b0["stiffness"], b0["damping"], len(c["bones"]))
        prev = par_th
        for j, bn in enumerate(c["bones"]):
            loc = psi[:, j] - prev
            prev = psi[:, j]
            for fi, f in enumerate(frames):
                key_rot(rig, bn, Z, loc[fi], f)
    acts.append(finish_action(rig, "test_spring_shake", frames))
    out["test_spring_shake"] = measure(ob, rig, frames, rest, E, spine)
    rig.animation_data.action = None
    bpy.context.scene.frame_set(frames[0])
    for act in acts:
        out[act.name] = {"label_vi": act["label_vi"], "frames": [frames[0], frames[-1]], "fps": FPS,
                         "fcurves": len(action_fcurves(act)), "metrics": out[act.name]}
        mt = out[act.name]["metrics"]
        if mt["edge_stretch_max"] > TORN:
            rep["warnings"].append(f"{act.name}: an edge stretches {mt['edge_stretch_max']:.2f}x (> {TORN}: torn, "
                                   "\"rách\"): check the weights near the joints")
        if mt["slide_mm"] is not None and mt["slide_mm"] > 0.002 * size * 1000:
            rep["warnings"].append(f"{act.name}: feet slide {mt['slide_mm']:.1f} mm in stance (IK cannot reach?)")
    rig.animation_data.action = acts[0] if acts else None
    return out


def main():
    for f in FILES.values():
        if os.path.exists(os.path.join(OUT, f)):
            raise SystemExit(f"refusing: {os.path.join(OUT, f)} exists (nothing is overwritten)")
    t0 = time.time()
    with open(PLAN_JSON, encoding="utf-8") as f:
        plan = json.load(f)
    data = np.load(PLAN)
    Vp, vi, bi, w = data["V"].astype(np.float64), data["vi"], data["bi"], data["w"]
    rep = {"tool": "tools/blender/autorig.py", "blender": bpy.app.version_string, "src": SRC, "name": NAME,
           "seconds": {}, "warnings": list(plan.get("warnings") or []), "notes": []}
    ob = mesh_object()
    ob.name = f"{NAME}_mesh"
    size = float(np.ptp(Vp, axis=0).max()) or 1.0
    m, Vb, rep["match"] = match(ob, Vp, size)
    say(f"matched {rep['match']['verts']} vertices to the plan ({rep['match']['unmatched']} unmatched)")
    bones = plan["bones"]
    rig = build_armature(ob, bones)
    infl = assign_weights(ob, rig, bones, m, vi, bi, w, len(Vp))
    rep["seconds"]["rig"] = round(time.time() - t0, 1)
    rep["bones"] = {"total": len(bones), "deform": sum(1 for b in bones if b["deform"]),
                    "ik": [b["name"] for b in bones if b.get("ik")],
                    "spring": sum(1 for b in bones if b.get("spring"))}
    rep["chains"] = [{k: c[k] for k in ("region", "bones", "parent", "length")} for c in plan.get("chains") or []]
    rep["weights"] = {"entries": int(len(vi)), "max_influences": int(infl)}
    rig["film_rig"] = json.dumps({"version": plan.get("version", 1), "chains": len(rep["chains"])})
    say(f"armature {len(bones)} bones ({rep['bones']['spring']} spring), weights {len(vi)} entries")
    rep["actions"] = test_actions(ob, rig, bones, plan, rep) if TEST else {}
    rep["metrics"] = {k: v["metrics"] for k, v in rep["actions"].items()}
    rep["seconds"]["actions"] = round(time.time() - t0 - rep["seconds"]["rig"], 1)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, FILES["blend"]), compress=True)
    rep["files"] = FILES
    rep["seconds"]["total"] = round(time.time() - t0, 1)
    with open(os.path.join(OUT, FILES["json"]), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, ensure_ascii=False)
    say(f"done in {rep['seconds']['total']} s")


main()
