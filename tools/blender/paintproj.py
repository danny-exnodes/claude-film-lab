"""Inside Blender 5.x (headless): the Blender steps of the multi-view texture paint (tools/comfy/project_paint.py, issue
#97). Run by project_paint.py, never by hand:

  blender -b --factory-startup [MODEL.blend] --python-exit-code 1 -P tools/blender/paintproj.py -- --mode uv
          --model MODEL.blend|.glb --work DIR --name NAME [--margin 0.002]
      Smart UV Project on the FULL-DETAIL mesh (no remesh) -> DIR/<NAME>_uv.blend (+ uv.json); CPU, no render.
  blender -b --factory-startup DIR/<NAME>_uv.blend ... -P paintproj.py -- --mode clay --work DIR --views views.json
          [--samples 24] [--only v1,v2] [--cpu]
      one RGBA clay render per view (grey clay, white sky, transparent film) -> DIR/clay/<view>.png; Cycles (GPU).
  blender -b --factory-startup DIR/<NAME>_uv.blend ... -P paintproj.py -- --mode bake --work DIR --views views.json
          --use v1,v2,... --seed N [--size 8192] [--power 3] [--margin 24] [--cpu]
      per view and vertex: projected image coordinates + weight (visible by BVH ray x facing x pixel density x the mask
      ramp of check), EMIT bake of the weighted blend into the UV atlas -> DIR/tex/albedo_raw.png, coverage_raw.png,
      island.png + DIR/tex/bake_report.json (per view: visible vertices; seams: disagreement of the views).
Armatures are put in their rest position first (a rigged .blend paints in its rest pose). Never overwrites (exit 1).
Adapted from the owner's trial scripts phuong-hoang-p1/{p1_clay,p1_project,p1_seams}.py (projects/.../film3d-blender/,
the lab's own code): clay set-up, per-view attributes, the blend material and the bake.
"""
import json
import math
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import projmath as PM  # noqa: E402

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def opt(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


def say(msg):
    print(f"film-blender: {msg}", flush=True)


MODE = opt("--mode")
WORK = os.path.abspath(opt("--work", "."))
NAME = opt("--name", "creature")
CPU = "--cpu" in argv


def refuse_existing(paths):
    for p in paths:
        if os.path.exists(p):
            raise SystemExit(f"refusing: {p} exists (nothing is overwritten)")


def mesh_object():
    model = opt("--model")
    if model and model.lower().endswith((".glb", ".gltf")):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=os.path.abspath(model))
        obs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        if not obs:
            raise SystemExit(f"no mesh in {model}")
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
        ob.name = f"{NAME}_mesh"
        return ob
    for o in bpy.data.objects:
        if o.type == "ARMATURE":
            o.data.pose_position = "REST"
    src = bpy.data.collections.get("source")
    hidden = set(src.all_objects) if src else set()
    obs = [o for o in bpy.context.scene.objects if o.type == "MESH" and o not in hidden and not o.hide_get()]
    if not obs:
        raise SystemExit("no visible mesh outside the 'source' collection")
    return max(obs, key=lambda o: len(o.data.vertices))


def activate(ob):
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob


def mode_uv():
    out = os.path.join(WORK, f"{NAME}_uv.blend")
    refuse_existing([out, os.path.join(WORK, "uv.json")])
    t0 = time.time()
    ob = mesh_object()
    me = ob.data
    margin = float(opt("--margin", "0.002"))
    for uv in list(me.uv_layers):
        me.uv_layers.remove(uv)
    layer = me.uv_layers.new(name="paint")
    me.uv_layers.active = layer
    activate(ob)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=margin, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    layer = me.uv_layers["paint"]                    # the edit-mode round trip rebuilt the layer
    uvs = np.empty(len(me.loops) * 2, np.float32)
    layer.data.foreach_get("uv", uvs)
    uvs = uvs.reshape(-1, 2)
    os.makedirs(WORK, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=True)
    rep = {"tool": "tools/blender/paintproj.py --mode uv", "blender": bpy.app.version_string, "object": ob.name,
           "verts": len(me.vertices), "faces": len(me.polygons), "loops": len(me.loops), "uv_layer": layer.name,
           "uv_min": [round(float(x), 4) for x in uvs.min(0)], "uv_max": [round(float(x), 4) for x in uvs.max(0)],
           "margin": margin, "blend": os.path.basename(out), "seconds": round(time.time() - t0, 1)}
    with open(os.path.join(WORK, "uv.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    say(f"uv: {len(me.polygons)} faces unwrapped (Smart UV Project) -> {out}")


def gpu_cycles(sc, samples):
    sc.render.engine = "CYCLES"
    cy = sc.cycles
    cy.samples = samples
    if not CPU:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for kind in ("OPTIX", "CUDA"):
            try:
                prefs.compute_device_type = kind
                prefs.get_devices()
                if any(d.type == kind for d in prefs.devices):
                    for d in prefs.devices:
                        d.use = d.type == kind
                    cy.device = "GPU"
                    break
            except TypeError:
                continue
    else:
        cy.device = "CPU"


def load_views():
    with open(os.path.abspath(opt("--views")), encoding="utf-8") as f:
        return json.load(f)


def mode_clay():
    views = load_views()
    only = set((opt("--only") or "").split(",")) - {""}
    out = os.path.join(WORK, "clay")
    os.makedirs(out, exist_ok=True)
    todo = [v for v in views if (not only or v in only)]
    refuse_existing([os.path.join(out, f"{v}.png") for v in todo])
    st = mesh_object()
    sc = bpy.context.scene
    gpu_cycles(sc, int(opt("--samples", "24")))
    sc.cycles.use_denoising = True
    W, H = views[todo[0]]["res"] if todo else PM.SIZE
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = W, H, 100
    sc.render.film_transparent = True
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    sc.view_settings.view_transform = "Standard"
    w = sc.world or bpy.data.worlds.new("w")
    sc.world = w
    w.use_nodes = True
    bg = w.node_tree.nodes["Background"]
    bg.inputs[0].default_value = (1, 1, 1, 1)
    bg.inputs[1].default_value = 0.55
    mat = bpy.data.materials.new("Clay")
    mat.use_nodes = True
    b = mat.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.42, 0.40, 0.38, 1)
    b.inputs["Roughness"].default_value = 1.0
    st.data.materials.clear()
    st.data.materials.append(mat)
    cam = bpy.data.objects.new("paint_cam", bpy.data.cameras.new("paint_cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    sun = bpy.data.objects.new("paint_sun", bpy.data.lights.new("paint_sun", "SUN"))
    sun.data.energy = 2.6
    sc.collection.objects.link(sun)
    sun.parent = cam
    sun.rotation_euler = (math.radians(32), math.radians(-28), 0)
    for name in todo:
        v = views[name]
        cam.data.lens, cam.data.sensor_width, cam.data.sensor_fit = v["lens"], v["sensor"], "HORIZONTAL"
        cam.matrix_world = Matrix(v["matrix"])
        sc.render.filepath = os.path.join(out, f"{name}.png")
        t = time.time()
        bpy.ops.render.render(write_still=True)
        say(f"clay {name} {time.time() - t:.1f} s")


def load_np(path):
    im = bpy.data.images.load(path)
    w, h = im.size
    a = np.empty(w * h * 4, np.float32)
    im.pixels.foreach_get(a)
    bpy.data.images.remove(im)
    return a.reshape(h, w, 4)


def mode_bake():
    views = load_views()
    use = [v for v in (opt("--use") or "").split(",") if v]
    seed = opt("--seed", "1717")
    size, power, margin = int(opt("--size", "8192")), float(opt("--power", "3")), int(opt("--margin", "24"))
    tex = os.path.join(WORK, "tex")
    os.makedirs(tex, exist_ok=True)
    refuse_existing([os.path.join(tex, f) for f in ("albedo_raw.png", "coverage_raw.png", "island.png",
                                                    "bake_report.json")])
    st = mesh_object()
    me = st.data
    if not me.uv_layers:
        raise SystemExit("the mesh has no UV layer (run project_paint.py uv first)")
    nv = len(me.vertices)
    dg = bpy.context.evaluated_depsgraph_get()
    ev = st.evaluated_get(dg)
    em = ev.to_mesh()
    P = np.empty(nv * 3)
    em.vertices.foreach_get("co", P)
    P = P.reshape(-1, 3)
    N = np.empty(nv * 3)
    em.vertex_normals.foreach_get("vector", N)
    N = N.reshape(-1, 3)
    em.calc_loop_triangles()
    T = np.empty(len(em.loop_triangles) * 3, np.int64)
    em.loop_triangles.foreach_get("vertices", T)
    T = T.reshape(-1, 3)
    ev.to_mesh_clear()
    bvh = BVHTree.FromPolygons([tuple(p) for p in P.tolist()], [tuple(t) for t in T.tolist()])
    rep, Ws, Cs, ref = {}, [], [], None
    for i, name in enumerate(use):
        v = views[name]
        ui, vi, depth = PM.project(P, v)
        face = PM.facing(N, P, v)
        mraw = load_np(os.path.join(WORK, "masks", f"{name}.png"))[..., 0]
        img = load_np(os.path.join(WORK, "views", f"{name}_s{seed}_v01.png"))[..., :3]
        Wp, Hp = v["res"]
        px = np.clip(np.nan_to_num(ui * Wp).astype(int), 0, Wp - 1)
        py = np.clip(np.nan_to_num(vi * Hp).astype(int), 0, Hp - 1)
        mh, mw = mraw.shape
        mpx, mpy = np.clip(px * mw // Wp, 0, mw - 1), np.clip(py * mh // Hp, 0, mh - 1)
        ok = (ui > 0) & (ui < 1) & (vi > 0) & (vi < 1) & (depth > 0.01) & (face > 0.05) & (mraw[mpy, mpx] > 0.02)
        C = np.asarray(v["matrix"])[:3, 3]
        rel = P - C
        dist = np.linalg.norm(rel, axis=1)
        vis = np.zeros(nv, bool)
        Cv = Vector(C)
        for k in np.nonzero(ok)[0]:
            hit = bvh.ray_cast(Cv, Vector(rel[k] / dist[k]), dist[k] + 0.02)
            vis[k] = hit[0] is None or hit[3] > dist[k] - 0.012
        dens = PM.density(depth, v)
        ref = ref or float(np.median(dens[vis])) if vis.any() else (ref or 1.0)
        w = PM.view_weights(face, dens, mraw[mpy, mpx], vis, ref).astype(np.float32)
        ih, iw = img.shape[:2]
        Cs.append(img[np.clip(py * ih // Hp, 0, ih - 1), np.clip(px * iw // Wp, 0, iw - 1)])
        Ws.append(w)
        ua = me.attributes.get(f"pp_uv_{i}") or me.attributes.new(f"pp_uv_{i}", "FLOAT2", "POINT")
        ua.data.foreach_set("vector", np.stack([np.nan_to_num(ui), np.nan_to_num(vi)], 1).astype(np.float32).ravel())
        wa = me.attributes.get(f"pp_w_{i}") or me.attributes.new(f"pp_w_{i}", "FLOAT", "POINT")
        wa.data.foreach_set("value", w)
        rep[name] = {"visible_verts": int((w > 0).sum()), "mean_w": round(float(w[w > 0].mean()), 4) if (w > 0).any()
                     else 0.0}
        say(f"project {name}: {rep[name]['visible_verts']} vertices")
    dis, nuse = PM.disagreement(np.array(Cs), np.array(Ws)) if Ws else (np.zeros(nv), np.zeros(nv, int))
    two = nuse >= 2
    seams = {"mean_disagreement": round(float(dis[two].mean()), 4) if two.any() else None,
             "pct_gt_0.15": round(100 * float((dis[two] > 0.15).mean()), 2) if two.any() else None,
             "unseen_verts_pct": round(100 * float((nuse == 0).mean()), 2)}
    mat = bpy.data.materials.new("pp_bake")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    def node(t, **k):
        n = nt.nodes.new(t)
        for a, b in k.items():
            setattr(n, a, b)
        return n

    def math_(op, a, b):
        n = node("ShaderNodeMath")
        n.operation = op
        for idx, val in ((0, a), (1, b)):
            if hasattr(val, "outputs"):
                nt.links.new(val.outputs[0], n.inputs[idx])
            else:
                n.inputs[idx].default_value = val
        return n

    acc_c = acc_w = None
    for i, name in enumerate(use):
        imn = node("ShaderNodeTexImage")
        imn.image = bpy.data.images.load(os.path.join(WORK, "views", f"{name}_s{seed}_v01.png"))
        imn.image.colorspace_settings.name = "sRGB"
        imn.extension = "EXTEND"
        au = node("ShaderNodeAttribute", attribute_name=f"pp_uv_{i}")
        nt.links.new(au.outputs["Vector"], imn.inputs["Vector"])
        aw = node("ShaderNodeAttribute", attribute_name=f"pp_w_{i}")
        wp = math_("POWER", 0.0, power)
        nt.links.new(aw.outputs["Fac"], wp.inputs[0])
        sc_ = node("ShaderNodeVectorMath")
        sc_.operation = "SCALE"
        nt.links.new(imn.outputs["Color"], sc_.inputs[0])
        nt.links.new(wp.outputs[0], sc_.inputs["Scale"])
        if acc_c is None:
            acc_c, acc_w = sc_, wp
        else:
            a1 = node("ShaderNodeVectorMath")
            a1.operation = "ADD"
            nt.links.new(acc_c.outputs[0], a1.inputs[0])
            nt.links.new(sc_.outputs[0], a1.inputs[1])
            acc_c, acc_w = a1, math_("ADD", acc_w, wp)
    if acc_c is None:
        raise SystemExit("no view to bake (--use)")
    inv = math_("DIVIDE", 1.0, math_("MAXIMUM", acc_w, 1e-8))
    fin = node("ShaderNodeVectorMath")
    fin.operation = "SCALE"
    nt.links.new(acc_c.outputs[0], fin.inputs[0])
    nt.links.new(inv.outputs[0], fin.inputs["Scale"])
    em_ = node("ShaderNodeEmission")
    outn = node("ShaderNodeOutputMaterial")
    nt.links.new(em_.outputs[0], outn.inputs["Surface"])
    tgt = node("ShaderNodeTexImage")
    me.materials.clear()
    me.materials.append(mat)
    sc = bpy.context.scene
    gpu_cycles(sc, 1)
    sc.cycles.use_denoising = False
    sc.cycles.bake_type = "EMIT"
    sc.render.bake.margin, sc.render.bake.margin_type, sc.render.bake.use_clear = margin, "EXTEND", True
    sc.view_settings.view_transform = "Standard"
    activate(st)
    seconds = {}

    def bake(name, srgb=True):
        t = time.time()
        img = bpy.data.images.new(name, size, size, alpha=False, float_buffer=not srgb)
        img.colorspace_settings.name = "sRGB" if srgb else "Non-Color"
        tgt.image = img
        nt.nodes.active = tgt
        bpy.ops.object.bake(type="EMIT")
        img.filepath_raw = os.path.join(tex, f"{name}.png")
        img.file_format = "PNG"
        img.save()
        seconds[name] = round(time.time() - t, 1)
        say(f"baked {name} ({seconds[name]} s)")

    nt.links.new(fin.outputs[0], em_.inputs["Color"])
    bake("albedo_raw")
    cov = math_("MULTIPLY", acc_w, 40.0)
    cc = node("ShaderNodeCombineColor")
    for k in range(3):
        nt.links.new(cov.outputs[0], cc.inputs[k])
    nt.links.new(cc.outputs[0], em_.inputs["Color"])
    bake("coverage_raw", srgb=False)
    one = node("ShaderNodeRGB")
    one.outputs[0].default_value = (1, 1, 1, 1)
    nt.links.new(one.outputs[0], em_.inputs["Color"])
    bake("island", srgb=False)
    with open(os.path.join(tex, "bake_report.json"), "w", encoding="utf-8") as f:
        json.dump({"tool": "tools/blender/paintproj.py --mode bake", "blender": bpy.app.version_string,
                   "views": use, "power": power, "size": size, "margin": margin, "per_view": rep, "seams": seams,
                   "seconds": seconds, "device": sc.cycles.device}, f, indent=1)


if __name__ == "__main__":
    {"uv": mode_uv, "clay": mode_clay, "bake": mode_bake}[MODE]()
