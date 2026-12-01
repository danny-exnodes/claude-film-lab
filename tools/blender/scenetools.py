"""Scene checks and fixes inside Blender for the fast pipeline (issues #109, #110). Run by tools/blender/blender.py
(check --deep / --scene, lod-check, lod-fix) on an opened .blend; nothing is rendered, the opened file is never saved:

  blender -b --factory-startup FILE.blend --python-exit-code 1 -P tools/blender/scenetools.py -- --task inspect
          --result R.json [--camera NAME]
  ... --task info --result R.json [--camera NAME]       (frame range, fps, size, engine, cameras)
  ... --task lod-check --frames 330,331,890,891 --result R.json [--lod-mode path|camera] [--camera-path P] [--camera C]
  ... --task lod-fix --out NEW.blend --result R.json [--camera-path P] [--seed N] [--name tint_rand] [--camera C]

inspect: warnings for geometry-nodes hosts that pick LOD by camera distance each frame, for Object Info > Random on
the instances of such hosts (colours flicker), for DISTANCE-sampled noisy mist; info for a mist box much larger than the
camera path frustum and for a volume shown solid in the viewport. A scatter that stores tint_rand and has no camera
LOD gives no finding. lod-check: per pair of consecutive frames, LOD swaps per host, random_id changes at the same LOD,
missing instances, instance counts (depsgraph only). lod-fix: path LOD + tint_rand + Instancer attribute in the
instance materials, saved as a NEW .blend (the input is untouched).
"""
import argparse
import importlib.util
import json
import os
import sys
import time

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    sp = importlib.util.spec_from_file_location(f"film_blender_{name}", os.path.join(HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(sp)
    sys.modules[sp.name] = mod
    sp.loader.exec_module(mod)
    return mod


spec = _load("spec")
lodpath = _load("lodpath")
mist = _load("mist")


def say(msg):
    print(f"film-blender: {msg}", flush=True)


def parse(argv):
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    p = argparse.ArgumentParser(prog="scenetools.py")
    p.add_argument("--task", required=True, choices=("info", "inspect", "lod-check", "lod-fix"))
    p.add_argument("--result", required=True)
    p.add_argument("--camera", default=None)
    p.add_argument("--camera-path", default=None)
    p.add_argument("--frames", default=None)
    p.add_argument("--lod-mode", default="camera", choices=("path", "camera"))
    p.add_argument("--out", default=None)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--name", default="tint_rand")
    return p.parse_args(argv)


def camera(sc, name):
    cam = bpy.data.objects.get(name) if name else sc.camera
    if cam is None or cam.type != "CAMERA":
        raise SystemExit(f"camera {name or '(scene camera)'} not found")
    return cam


def path_points(sc, cam, a, every=1):
    """Camera positions: --camera-path, else sampled from the (animated) scene camera with GN modifiers muted."""
    if a.camera_path:
        return lodpath.load_path(a.camera_path, spec)["points"]
    if not lodpath.camera_animated(cam):
        return [list(cam.matrix_world.translation)]
    frames = range(sc.frame_start, sc.frame_end + 1, max(1, every))
    return lodpath.sample_camera(sc, cam, frames)


def rotation_findings():
    """Rotation findings of tools/blender/motion_bpy.py when that module exists (blender-motion), else []."""
    p = os.path.join(HERE, "motion_bpy.py")
    if not os.path.isfile(p):
        return []
    try:
        mod = _load("motion_bpy")
        fn = getattr(mod, "scene_rotation_findings", None)
        return list(fn(bpy.context.scene)) if fn else []
    except Exception as e:                      # noqa: BLE001 - optional check
        return [f"rotation check skipped ({type(e).__name__})"]


def inspect(a):
    sc = bpy.context.scene
    warns, info, hosts = [], [], []
    for ob, md, ng in lodpath.gn_hosts(sc):
        cam_lod = lodpath.find_camera_lod(ng) is not None
        iop = lodpath.instancing(ng)
        mats = lodpath.instance_materials(ng) if iop else []
        rnd = [m.name for m in mats if lodpath.random_users(m)]
        stored = sorted({n.inputs["Name"].default_value for n in ng.nodes
                         if n.bl_idname == "GeometryNodeStoreNamedAttribute"})
        hosts.append({"object": ob.name, "group": ng.name, "camera_lod": cam_lod, "instancers": len(iop),
                      "random_materials": rnd, "stored": stored})
        if cam_lod:
            warns.append(f"host {ob.name}: LOD by camera distance per frame (instances reorder, 'Topology differs', "
                         "no motion blur): render with --lod-mode path or fix the file with blender.py lod-fix")
            if rnd:
                warns.append(f"Object Info > Random on instances of {ob.name} with per-frame LOD: colours flicker "
                             f"(materials {', '.join(rnd)}; use lod-fix / tint_rand)")
        elif rnd:
            info.append(f"host {ob.name}: materials {', '.join(rnd)} read Object Info > Random (stable only while the "
                        "instance order is; tint_rand is safer)")
    cam = sc.camera
    pbox = None
    if cam is not None and mist.find_mist(sc):
        try:
            pts = path_points(sc, cam, a, every=4)
            zs = [p[2] for p in pts]
            pbox = mist.path_box(pts, mist.DEFAULTS["far"], min(0.0, min(zs)) - 50.0, max(zs) + 600.0)
        except Exception as e:                  # noqa: BLE001 - informative only
            info.append(f"mist box check skipped ({type(e).__name__})")
    w, i = mist.findings(sc, pbox)
    warns += w
    info += i
    for r in rotation_findings():
        warns.append(r)
    return {"task": "inspect", "file": bpy.data.filepath, "hosts": hosts,
            "mist": [mist.describe(o) for o in mist.find_mist(sc)], "warnings": warns, "info": info}


def info(a):
    """Frame range, fps, render size, engine and cameras of the opened file (blender.py --scene planning)."""
    sc = bpy.context.scene
    cam = bpy.data.objects.get(a.camera) if a.camera else sc.camera
    if a.camera and (cam is None or cam.type != "CAMERA"):
        raise SystemExit(f"camera {a.camera} not found")
    pct = sc.render.resolution_percentage / 100.0
    return {"task": "info", "file": bpy.data.filepath, "frame_start": sc.frame_start, "frame_end": sc.frame_end,
            "fps": sc.render.fps / (sc.render.fps_base or 1.0),
            "size": [int(sc.render.resolution_x * pct) // 2 * 2, int(sc.render.resolution_y * pct) // 2 * 2],
            "engine": sc.render.engine, "camera": cam.name if cam else None,
            "cameras": [o.name for o in bpy.data.objects if o.type == "CAMERA"]}


def instance_table(dg):
    cur, cnt = {}, {}
    for inst in dg.object_instances:
        if not inst.is_instance:
            continue
        host = inst.parent.name if inst.parent else "?"
        src = inst.object.data.name if inst.object.data else inst.object.name
        t = inst.matrix_world.translation
        cur[(host, round(t.x, 3), round(t.y, 3), round(t.z, 3))] = (src, inst.random_id)
        cnt[(host, src)] = cnt.get((host, src), 0) + 1
    return cur, cnt


def lod_check(a):
    sc = bpy.context.scene
    path = lodpath.load_path(a.camera_path, spec) if a.camera_path else None
    cam = camera(sc, a.camera) if (a.camera or sc.camera or not path) else None
    frames = [int(x) for x in str(a.frames).split(",") if x.strip()]
    movers = [cam] if cam else []          # with a path: the scene camera and every camera a LOD group measures from
    for ob, md, ng in lodpath.gn_hosts(sc):
        found = lodpath.find_camera_lod(ng)
        movers += [n.inputs["Object"].default_value for n in (found[0] if found else [])]
    movers = list(dict.fromkeys(m for m in movers if m is not None))
    lod = None
    if a.lod_mode == "path":
        pts = path["points"] if path else path_points(sc, cam, a)
        lod = lodpath.apply_scene(sc, pts, "path", say=say)
    if path:
        for m in movers:
            m.animation_data_clear()
            m.constraints.clear()
    prev, prevf, rows = None, None, []
    for f in frames:
        if path:
            k = path["cams"][min(max(f - 1, 0), len(path["cams"]) - 1)]
            for m in movers:
                m.location = k["pos"]
            bpy.context.view_layer.update()
        else:
            sc.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        cur, cnt = instance_table(dg)
        sw = None
        if prev is not None and prevf == f - 1:
            by, rnd = {}, 0
            for key, v in cur.items():
                pv = prev.get(key)
                if pv is None or pv[0] != v[0]:
                    by[key[0]] = by.get(key[0], 0) + 1
                elif pv[1] != v[1]:
                    rnd += 1
            missing = sum(1 for key in prev if key not in cur)
            sw = {"by_host": by, "total": sum(by.values()), "missing": missing, "random_id_changed_same_lod": rnd}
        rows.append({"frame": f, "instances": len(cur), "counts": {f"{h}|{s}": n for (h, s), n in cnt.items()},
                     "swaps": sw})
        say(f"lod-check frame {f}: {len(cur)} instances" + (f", swaps {sw['total']}, random_id changed "
                                                             f"{sw['random_id_changed_same_lod']}, missing {sw['missing']}"
                                                             if sw else ""))
        prev, prevf = cur, f
    pairs = [r["swaps"] for r in rows if r["swaps"]]
    return {"task": "lod-check", "file": bpy.data.filepath, "mode": a.lod_mode, "lod": lod, "frames": rows,
            "pairs": len(pairs), "swaps": sum(p["total"] for p in pairs),
            "random_id_changed": sum(p["random_id_changed_same_lod"] for p in pairs),
            "missing": sum(p["missing"] for p in pairs)}


def lod_fix(a):
    sc = bpy.context.scene
    cam = camera(sc, a.camera) if (a.camera or sc.camera) else None
    hosts = lodpath.gn_hosts(sc)
    cam_hosts = [h for h in hosts if lodpath.find_camera_lod(h[2])]
    lod = {"applied": "none", "hosts": []}
    skipped = []
    if cam_hosts:
        pts = lodpath.load_path(a.camera_path, spec)["points"] if a.camera_path else (
            path_points(sc, cam, a) if cam is not None else [])
        if lodpath.path_moves(pts):
            lod = lodpath.apply_scene(sc, pts, "path", say=say, hosts=cam_hosts)
        else:
            skipped.append("camera-distance LOD kept: no moving camera path (give --camera-path)")
    groups, rand, mats = set(), {}, {}
    for ob, md, ng in hosts:
        if ng.name in groups or not lodpath.instancing(ng):
            continue
        groups.add(ng.name)
        rand[ng.name] = lodpath.add_stable_random(ng, a.name, a.seed)
        for m in lodpath.instance_materials(ng):
            if m.name not in mats:
                mats[m.name] = lodpath.instancer_attribute(m, a.name)
    out = os.path.abspath(a.out)
    bpy.ops.wm.save_as_mainfile(filepath=out, copy=True, check_existing=True)
    say(f"lod-fix -> {out}")
    return {"task": "lod-fix", "file": bpy.data.filepath, "out": out, "lod": lod, "stable_random": rand,
            "materials": {k: v for k, v in mats.items()}, "name": a.name, "seed": a.seed, "skipped": skipped}


def main():
    a = parse(sys.argv)
    t0 = time.perf_counter()
    res = {"info": info, "inspect": inspect, "lod-check": lod_check, "lod-fix": lod_fix}[a.task](a)
    res["seconds"] = round(time.perf_counter() - t0, 2)
    with open(a.result, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, default=str)
    say(f"{a.task} done ({res['seconds']} s)")


if __name__ == "__main__":
    main()
