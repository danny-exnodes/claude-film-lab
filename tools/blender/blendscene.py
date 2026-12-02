"""Render an existing .blend as is (blender.py render|still|playblast|bench --scene FILE.blend[#Camera] without a spec;
issue #108). Run by tools/blender/blender.py (the .blend is opened by Blender before this script; it is never saved):

  blender -b --factory-startup FILE.blend --python-exit-code 1 -P tools/blender/blendscene.py -- --out D
          [--camera NAME] [--frames A:B | A,B,C] [--size WxH] [--preset NAME] [--camera-path P.json]
          [--lod-mode auto|path|camera|off] [--mist keep|cheap|final|compositor|hide] [--mp4 PATH] [--no-dof]
          [--presets-file F.json] [--subject-mask NAME,NAME]

Keeps the file's world, sun, mist, materials and engine; --preset (tools/blender/render_presets.json) sets engine,
samples, bounces, motion blur, size and mist recipe. --camera-path keys the camera from a path json (keyframes,
points, samples or a shot3d.json; tools/blender/lodpath.py) and sets the frame range to it. Frames render one by one
with frame_set + render(write_still=True) (EEVEE motion blur stays cheap), beauty/NNNN.png (frame numbers of the
.blend) + render.json. File Output nodes of the file's compositor are muted (they could write anywhere).
--lod-mode defaults to auto with a --preset and to off without one (#155: a plain render keeps the file's LOD).
--presets-file: another render_presets.json (bench ablations; render.json `profile_file`). render.json gets `profile`
+ `profile_sha256` (#130); the preset's `device` picks the GPU backend unless FILM_BLENDER_DEVICE is set.
A Workbench preset with `auto_exposure` (playblast-wb, #187): view transform Standard + exposure from one probe frame
(exposure_probe.png in --out), a default world becomes a light sky; render.json `workbench_view`.
--subject-mask (bench, #164): after the beauty frames a Workbench pass writes mask/NNNN.png, white where the named
objects / collections (and their children) are visible, black elsewhere (occlusion kept, mist hidden, no blur).
A Cycles file renders on the GPU only (tools/blender/gpudevice.py, #115): OptiX, CUDA by FILM_BLENDER_DEVICE=CUDA; no
GPU or FILM_BLENDER_DEVICE=CPU -> exit 4 before any frame. render.json "device" is the device used.
Progress lines start with "film-blender:" (same protocol as scene.py). Exit code 1 (via --python-exit-code) on error.
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import sys
import time

import bpy
import mathutils

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    sp = importlib.util.spec_from_file_location(f"film_blender_{name}", os.path.join(HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(sp)
    sys.modules[sp.name] = mod
    sp.loader.exec_module(mod)
    return mod


spec = _load("spec")
rp = _load("render_presets")
lodpath = _load("lodpath")
mist = _load("mist")
gpudevice = _load("gpudevice")
DENOISE_ON_GPU = True       # = scene.py DENOISE_ON_GPU (#185; not imported: scene.py is loaded only for the mp4)


def say(msg):
    print(f"film-blender: {msg}", flush=True)


def parse(argv):
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    p = argparse.ArgumentParser(prog="blendscene.py")
    p.add_argument("--out", required=True)
    p.add_argument("--camera", default=None)
    p.add_argument("--frames", default=None)
    p.add_argument("--size", default=None)
    p.add_argument("--preset", default=None)
    p.add_argument("--camera-path", default=None)
    p.add_argument("--lod-mode", default=None, choices=("auto", "path", "camera", "off"),
                   help="default: auto with --preset, off without (#155)")
    p.add_argument("--mist", default=None, choices=mist.MODES)
    p.add_argument("--mp4", default=None)
    p.add_argument("--no-dof", action="store_true")
    p.add_argument("--presets-file", default=None, help="render_presets.json to read --preset from (bench ablations)")
    p.add_argument("--subject-mask", default=None, help="objects/collections (comma) of the subject: mask/NNNN.png")
    p.add_argument("--mask-only", action="store_true", help="with --subject-mask: the mask pass only, no beauty frames")
    p.add_argument("--no-render", action="store_true", help="set everything up, write render.json, render nothing (tests)")
    return p.parse_args(argv)


def parse_frames(text, first, last):
    """A:B or A,B,C in the .blend's own frame numbers (first..last inclusive)."""
    if not text:
        return list(range(first, last + 1))
    out = []
    for part in str(text).split(","):
        part = part.strip()
        if ":" in part:
            a, b = (int(x) for x in part.split(":"))
            out += list(range(a, b + 1))
        elif part:
            out.append(int(part))
    bad = [f for f in out if not first <= f <= last]
    if bad or not out:
        raise SystemExit(f"--frames {text}: frames must be within {first}..{last}")
    return sorted(dict.fromkeys(out))


def pick_device(sc, preset=None):
    """Cycles on the GPU only (tools/blender/gpudevice.py, #115): the preset's device (OptiX by default), CUDA by
    FILM_BLENDER_DEVICE=CUDA; no such GPU -> "film-blender: no GPU: ..." and exit 4, never the CPU. -> device label."""
    return gpudevice.use_gpu(sc, say=say, env=rp.device_env(preset))


SUBJECT_COLLECTIONS = ("film_subject", "bench_creature")      # --subject-mask auto (bench-v2: the serpent + hair)


def subject_objects(names):
    """Objects of the subject: named objects or every object of named collections, with their children. `auto`:
    the collections of SUBJECT_COLLECTIONS and the objects with a true `film_subject` property (may be empty)."""
    out = set()
    if names.strip() == "auto":
        todo = [o for o in bpy.data.objects if o.get("film_subject")]
        for c in SUBJECT_COLLECTIONS:
            if c in bpy.data.collections:
                todo += list(bpy.data.collections[c].all_objects)
        while todo:
            o = todo.pop()
            if o not in out:
                out.add(o)
                todo += list(o.children)
        return out
    for n in [x.strip() for x in names.split(",") if x.strip()]:
        ob = bpy.data.objects.get(n)
        coll = bpy.data.collections.get(n)
        if ob is None and coll is None:
            raise SystemExit(f"--subject-mask {n}: no object or collection of that name")
        todo = [ob] if ob else list(coll.all_objects)
        while todo:
            o = todo.pop()
            if o not in out:
                out.add(o)
                todo += list(o.children)
    return out


def render_masks(sc, frames, out, names):
    """Workbench pass after the beauty frames: subject white, everything else (instances too) black, mist hidden.
    -> render.json `subject_mask`."""
    subj = subject_objects(names)
    if not subj:
        say(f"subject mask: no subject found ({names}): no mask")
        return None
    for o in bpy.data.objects:
        o.color = (1.0, 1.0, 1.0, 1.0) if o in subj else (0.0, 0.0, 0.0, 1.0)
    mist.apply(sc, "hide", say=say)
    for o in bpy.data.objects:
        if o.type == "VOLUME":
            o.hide_render = True
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light, sh.color_type = "FLAT", "OBJECT"
    for attr in ("show_shadows", "show_cavity", "show_specular_highlight", "show_object_outline", "use_dof",
                 "show_xray"):
        try:
            setattr(sh, attr, False)
        except (AttributeError, TypeError):
            pass
    sc.display.render_aa = "8"
    sc.render.use_motion_blur = False
    sc.render.film_transparent = False
    if sc.world:
        sc.world.color = (0.0, 0.0, 0.0)
    sc.view_settings.view_transform = "Standard"
    try:
        sc.view_settings.look = "None"
    except TypeError:
        pass
    sc.view_settings.exposure, sc.view_settings.gamma = 0.0, 1.0
    sc.render.dither_intensity = 0.0
    sc.render.use_compositing = False
    im = sc.render.image_settings
    im.color_mode, im.color_depth = "BW", "8"
    os.makedirs(os.path.join(out, "mask"), exist_ok=True)
    t0 = time.perf_counter()
    for f in frames:
        sc.frame_set(f)
        sc.render.filepath = os.path.join(out, "mask", f"{f:04d}.png")
        bpy.ops.render.render(write_still=True)
    say(f"subject mask ({len(subj)} objects): {len(frames)} frames {time.perf_counter() - t0:.1f} s")
    return {"objects": sorted(o.name for o in subj), "frames": len(frames), "dir": "mask"}


def key_camera(sc, cam, path):
    """Key the camera from a loaded path (lodpath.load_path) at frames frame_start.. ; -> number of frames."""
    cam.animation_data_clear()
    cam.data.animation_data_clear()
    cam.rotation_mode = "XYZ"
    prev = None
    f0 = sc.frame_start
    for i, c in enumerate(path["cams"]):
        f = f0 + i
        cam.location = c["pos"]
        if "yaw" in c:
            m = lodpath.path_camera_matrix(c["yaw"], c.get("pitch", 0.0), c.get("roll", 0.0))
            eul = mathutils.Matrix(m).to_euler("XYZ", prev) if prev is not None else mathutils.Matrix(m).to_euler("XYZ")
        elif "target" in c:
            d = mathutils.Vector(c["target"]) - mathutils.Vector(c["pos"])
            q = d.to_track_quat("-Z", "Y")
            if c.get("roll"):
                q = q @ mathutils.Quaternion((0, 0, 1), math.radians(c["roll"]))
            eul = q.to_euler("XYZ", prev) if prev is not None else q.to_euler("XYZ")
        else:
            eul = None
        if eul is not None:
            cam.rotation_euler = eul
            prev = eul
            cam.keyframe_insert("rotation_euler", frame=f)
        cam.keyframe_insert("location", frame=f)
        if c.get("lens"):
            cam.data.lens = c["lens"]
            cam.data.keyframe_insert("lens", frame=f)
    n = len(path["cams"])
    sc.frame_end = f0 + n - 1
    fps = path.get("fps") or sc.render.fps
    sc.render.fps, sc.render.fps_base = int(round(fps)), 1.0
    return n


def mist_box(sc, cam, path, far):
    """Box of what the camera sees along the path: frustum box when orientations are known, else the points' box."""
    pts = path["points"]
    fwd = [lodpath.cam_forward(c) for c in path["cams"]]
    lens = next((c.get("lens") for c in path["cams"] if c.get("lens")), cam.data.lens)
    w, h = sc.render.resolution_x, sc.render.resolution_y
    fov_h = math.degrees(2 * math.atan(cam.data.sensor_width / 2 / lens))
    fov_v = math.degrees(2 * math.atan(math.tan(math.radians(fov_h) / 2) * h / max(w, 1)))
    zs = [p[2] for p in pts]
    z_lo, z_hi = min(0.0, min(zs)) - 50.0, max(zs) + 600.0
    if all(f is not None for f in fwd):
        cams = [{"pos": p, "forward": f} for p, f in zip(pts, fwd)]
        return mist.frustum_box(cams[::max(1, len(cams) // 200)], far, fov_h, fov_v, z_lo, z_hi)
    return mist.path_box(pts, far, z_lo, z_hi)


def main():
    a = parse(sys.argv)
    try:                                  # FILM_BLENDER_DEVICE=CPU (or junk) stops here, before anything is set up
        gpudevice.wanted()
    except gpudevice.DeviceError as e:
        gpudevice.no_gpu(str(e))
    sc = bpy.context.scene
    blend = bpy.data.filepath
    out = os.path.abspath(a.out)
    cam = bpy.data.objects.get(a.camera) if a.camera else sc.camera
    if cam is None or cam.type != "CAMERA":
        raise SystemExit(f"camera {a.camera or '(scene camera)'} not found in {os.path.basename(blend)} "
                         f"({', '.join(o.name for o in bpy.data.objects if o.type == 'CAMERA') or 'no camera'})")
    sc.camera = cam
    if a.no_dof:
        cam.data.dof.use_dof = False
    path = None
    if a.camera_path:
        path = lodpath.load_path(a.camera_path, spec)
        say(f"camera path {os.path.basename(a.camera_path)} ({path['format']}): {key_camera(sc, cam, path)} frames")
    frames = parse_frames(a.frames, sc.frame_start, sc.frame_end)
    pct = sc.render.resolution_percentage / 100.0
    W, H = int(sc.render.resolution_x * pct) // 2 * 2, int(sc.render.resolution_y * pct) // 2 * 2
    if a.size:
        W, H = (int(x) for x in a.size.lower().split("x"))
    spec_size = (W, H)
    preset = rp.get(a.preset, rp.load(a.presets_file) if a.presets_file else None) if a.preset else None
    lod_mode = a.lod_mode or ("auto" if preset else "off")
    skipped = []
    if hasattr(sc.cycles, "denoising_use_gpu"):   # OIDN on the GPU for every Cycles render (#185, scene.py
        sc.cycles.denoising_use_gpu = DENOISE_ON_GPU   # DENOISE_ON_GPU), the file's own setting too; a preset wins
    if preset:
        W, H = rp.render_size(preset, spec_size)
        skipped = rp.apply(sc, preset, say)
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = W, H, 100
    device = "GPU (EEVEE)" if sc.render.engine.startswith("BLENDER_EEVEE") else (
        pick_device(sc, preset) if sc.render.engine == "CYCLES" else sc.render.engine)
    for name in dir(sc.render):
        if name.startswith("use_stamp"):
            try:
                setattr(sc.render, name, False)
            except (AttributeError, TypeError):
                pass
    im = sc.render.image_settings
    im.media_type, im.file_format, im.color_mode, im.color_depth = "IMAGE", "PNG", "RGB", rp.color_depth(preset)
    muted = 0
    ng = getattr(sc, "compositing_node_group", None)
    for n in (ng.nodes if ng else []):
        if n.bl_idname == "CompositorNodeOutputFile" and not n.mute:
            n.mute = True
            muted += 1
    if muted:
        say(f"{muted} File Output node(s) of the file's compositor muted")

    if path is None and lod_mode in ("auto", "path"):
        hosts = [h for h in lodpath.gn_hosts(sc) if lodpath.find_camera_lod(h[2])]
        pts = lodpath.sample_camera(sc, cam) if hosts else []
        lod = lodpath.apply_scene(sc, pts, lod_mode, say=say, hosts=hosts)
        if pts:
            path = {"points": pts, "cams": [{"pos": p} for p in pts]}
    else:
        lod = lodpath.apply_scene(sc, path["points"] if path else [], lod_mode, say=say)
    mode = a.mist or (preset or {}).get("mist", "keep")
    box = None
    if mode == "cheap":
        if path is None:
            path = {"points": lodpath.sample_camera(sc, cam), "cams": []}
            path["cams"] = [{"pos": p} for p in path["points"]]
        box = mist_box(sc, cam, path, mist.DEFAULTS["far"])
    mist_info = mist.apply(sc, mode, box=box, say=say)

    os.makedirs(os.path.join(out, "beauty"), exist_ok=True)
    fps = sc.render.fps / (sc.render.fps_base or 1.0)
    say(f"scene built: {W}x{H} {fps:g} fps, {len(frames)} of {sc.frame_end - sc.frame_start + 1} frames, "
        f"engine {sc.render.engine} ({device}), file {os.path.basename(blend)}, camera {cam.name}")
    wb_view = None
    if preset and preset.get("auto_exposure") and not (a.no_render or a.mask_only):   # #187: Workbench playblast
        # the probe frame is the middle of the scene's range, not of this run's --frames: a resumed render, a frame
        # subset and every segment of one clip get the same exposure
        sc.frame_set((sc.frame_start + sc.frame_end) // 2)
        wb_view = rp.workbench_exposure(bpy, sc, preset, os.path.join(out, "exposure_probe.png"), say)
    times = []
    t_all = time.perf_counter()
    for i, f in enumerate([] if (a.no_render or a.mask_only) else frames, 1):
        sc.frame_set(f)
        sc.render.filepath = os.path.join(out, "beauty", f"{f:04d}.png")
        t0 = time.perf_counter()
        bpy.ops.render.render(write_still=True)
        dt = time.perf_counter() - t0
        times.append(round(dt, 3))
        say(f"frame {f} ({i}/{len(frames)}) {dt:.2f} s")
    total = time.perf_counter() - t_all
    denoise_gpu = getattr(sc.cycles, "denoising_use_gpu", None) if sc.render.engine == "CYCLES" else None
    engine = sc.render.engine
    masks = render_masks(sc, frames, out, a.subject_mask) if (a.subject_mask and not a.no_render) else None
    mp4 = None
    if a.mp4 and times:
        scene_py = _load("scene")
        scene_py.encode_mp4(os.path.join(out, "beauty"), frames, int(round(fps)), (W, H), os.path.abspath(a.mp4))
        mp4 = {"file": os.path.relpath(os.path.abspath(a.mp4), out).replace(os.sep, "/"), "encoder": "blender"}
    h = hashlib.sha256()
    with open(blend, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    contiguous = frames == list(range(frames[0], frames[-1] + 1))
    info = {
        "tool": "tools/blender/blendscene.py", "scene": {"file": blend, "sha256": h.hexdigest(), "camera": cam.name},
        "blender": bpy.app.version_string, "engine": engine, "device": device, "look": None,
        "size": [W, H], "spec_size": list(spec_size), "fps": fps,
        "frame_count": sc.frame_end - sc.frame_start + 1, "frame_range": [sc.frame_start, sc.frame_end],
        "frames": [frames[0], frames[-1]] if contiguous else frames, "passes": [],
        "camera_path": os.path.abspath(a.camera_path) if a.camera_path else None,
        "seconds_per_frame": times, "mean_seconds_per_frame": round(sum(times) / len(times), 3) if times else None,
        "total_seconds": round(total, 2), "mp4": mp4, "preset": preset["name"] if preset else None,
        **rp.profile(preset, a.presets_file), "denoising_use_gpu": denoise_gpu, "subject_mask": masks, "workbench_view": wb_view,
        "render_size": [W, H], "preset_skipped": skipped, "lod": lod, "mist": mist_info,
        "compositor_file_outputs_muted": muted, "rendered": not a.no_render,
    }
    with open(os.path.join(out, "render.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
    say(f"done: {len(frames)} frames, {info['mean_seconds_per_frame']} s/frame -> {out}")


if __name__ == "__main__":
    main()
