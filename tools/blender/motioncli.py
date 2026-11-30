"""blender.py CLI module of the motion tools (issues #79, #86, #111; DECISIONS 2.1). Loaded by tools/blender/blender.py;
`bl` is blender.py's live globals (Refused, Failed, run_blender, claim_out, gpu_turn, review_hook, ...).

  python tools/blender/blender.py motion-check <model>.blend[#Collection] | <model>.glb | <scene>.blend
        [--action NAME ...] [--feet B,B] [--spine PREFIX] [--frames A:B] [--step N] [--ground-speed auto|0|M]
        [--max-slide-mm 5] [--max-kink-deg K] [--max-pop-deg P] [--max-penetration 0] [--max-linear 0.05]
        [--max-jerk-ratio J] [--max-rot-step 90] [--no-penetration] [--json F] [--dry-run] [--timeout S]
      motion numbers of every action (Blender in the background on the CPU, no GPU lock, nothing rendered):
      foot slide, kinks along the body, curvature pops, body penetration, LINEAR keys, jerk, rotation jumps.
      Exit 0 all within the limits · 1 a metric over its limit, or Blender failed · 2 refused.
  python tools/blender/blender.py motion-test <model>.blend#<Collection> --out out/<project>/<id>/renders3d/motion-<asset>/
        [--action NAME ...] [--views side,front] [--size 640x360] [--look clay] [motion-check flags] [--review B]
      motion-check (motion_check.json) + one low-resolution clip per action and view (<action>_<view>.mp4, a floor
      with tick marks so foot slide shows) under one GPU turn + motion.json. Exit 1 when a metric fails (the clips are
      still made so the fault can be seen).
  python tools/blender/blender.py rig-demo wing|leg|serpent|spring --out <dir> [--broken VARIANT] [--fps 24]
        [--seconds 2]
      a sample rig of tools/blender/rigs/ with its actions in a new .blend (+ rig.json): the starting point of a rig
      script and the fixture of the motion tests; --broken makes the deliberately wrong variant (hinge, penetrate,
      slide, kink, linear, wrap).
  render | still | keyframes --no-dof               render sharp (camera.dof not applied)
  render | still | keyframes --allow-rotation-jumps  a 360-degree rotation step is a warning, not an error
  check <shot3d.json> --deep                         scene.py --pose-only: focus targets (bone/object) and rotation jumps
"""
import importlib.util
import json
import math
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE = os.path.join(HERE, "motion_probe.py")
RIG_DEMO = os.path.join(HERE, "rigs", "demo.py")
RIG_KINDS = {"wing": ("hinge", "penetrate", "wrap"), "leg": ("slide", "wrap"), "serpent": ("kink", "wrap"),
             "spring": ("linear", "wrap")}
RIG_ACTIONS = {"wing": "flap", "leg": "walk", "serpent": "undulate", "spring": "follow"}
MOTION_SIZE = "640x360"
MOTION_VIEWS = "side,front"
RE_MOTION_DIR = re.compile(r"^motion-(?P<asset>[a-z0-9][a-z0-9_-]*?)(?:_v\d{2})?$")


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


def _utf8_stdio():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass


# ------------------------------------------------------------------ parsers (blender.py main)
def add_parsers(sp, common, review_arg, bl):
    """motion-check, motion-test, rig-demo -> {name: fn(a)}."""
    q = sp.add_parser("motion-check", help="motion numbers of a rig's actions (CPU, no render): foot slide, kinks, "
                                           "pops, penetration, LINEAR keys, jerk, rotation jumps")
    q.add_argument("src", help="<model>.blend[#Collection], <model>.glb/.gltf or a whole <scene>.blend")
    _check_flags(q)
    q.add_argument("--json", default=None, help="write motion_check.json here (must not exist)")
    q.add_argument("--dry-run", action="store_true", help="print the Blender command, run nothing")
    q.add_argument("--timeout", type=float, default=None, help="kill Blender after S seconds")
    q = sp.add_parser("motion-test", help="motion-check + one low-res clip per action and view (side, front) "
                                          "-> renders3d/motion-<asset>/")
    q.add_argument("src", help="<model>.blend#<Collection> or <model>.glb")
    q.add_argument("--out", required=True, help="renders3d/motion-<asset>[_v<NN>]/ (new or empty)")
    q.add_argument("--views", default=MOTION_VIEWS, help=f"side, front (default {MOTION_VIEWS})")
    q.add_argument("--size", default=MOTION_SIZE, help=f"WxH of the clips (default {MOTION_SIZE})")
    q.add_argument("--samples", type=int, default=None, help="render samples (default: the look's preview samples)")
    _check_flags(q)
    common(q, preview=False)
    review_arg(q)
    q = sp.add_parser("rig-demo", help="a sample rig (wing, leg, serpent, spring) with its actions in a new .blend")
    q.add_argument("kind", choices=sorted(RIG_KINDS))
    q.add_argument("--out", required=True, help="new or empty folder: <kind>_demo.blend + rig.json")
    q.add_argument("--broken", default=None,
                   help="the deliberately wrong variant: wing hinge|penetrate|wrap, leg slide|wrap, serpent kink|wrap, "
                        "spring linear|wrap")
    q.add_argument("--fps", type=int, default=24)
    q.add_argument("--seconds", type=float, default=2.0, help="length of the action (one cycle)")
    q.add_argument("--dry-run", action="store_true", help="print the Blender command, run nothing")
    q.add_argument("--timeout", type=float, default=None, help="kill Blender after S seconds")
    return {"motion-check": lambda a: cmd_motion_check(a, bl), "motion-test": lambda a: cmd_motion_test(a, bl),
            "rig-demo": lambda a: cmd_rig_demo(a, bl)}


def _check_flags(q):
    q.add_argument("--action", nargs="+", default=None, help="only these actions (default: every action)")
    q.add_argument("--feet", default=None, help="foot bones B,B (default: film_feet, else foot/toe/paw/hoof/claw/talon)")
    q.add_argument("--spine", default=None, help="name prefix of the spine chain (default: film_spine, else the "
                                                 "longest chain of 6+ bones)")
    q.add_argument("--frames", default=None, help="A:B (default: the action's frame range)")
    q.add_argument("--step", type=int, default=1, help="sample every Nth frame (default 1)")
    q.add_argument("--ground-speed", default="auto",
                   help="auto (in-place cycles walk on a treadmill), 0 (feet fixed in the world) or metres per frame")
    q.add_argument("--max-slide-mm", type=float, default=None, help=f"default {motion.THRESHOLDS['slide_mm']:g}")
    q.add_argument("--max-kink-deg", type=float, default=None, help=f"default {motion.THRESHOLDS['kink_deg']:g}")
    q.add_argument("--max-pop-deg", type=float, default=None, help=f"default {motion.THRESHOLDS['pop_deg']:g}")
    q.add_argument("--max-penetration", type=int, default=None, help="default 0")
    q.add_argument("--max-linear", type=float, default=None, help=f"default {motion.THRESHOLDS['linear_ratio']:g}")
    q.add_argument("--max-jerk-ratio", type=float, default=None, help=f"default {motion.THRESHOLDS['jerk_ratio']:g}")
    q.add_argument("--max-rot-step", type=float, default=None, help="default 90 (degrees per frame)")
    q.add_argument("--no-penetration", action="store_true", help="skip the penetration test (heavy meshes)")


def render_flags(q, cmd, bl):
    if cmd in ("render", "still", "keyframes"):
        q.add_argument("--no-dof", action="store_true", help="render sharp: camera.dof is not applied (keys for post blur)")
        q.add_argument("--allow-rotation-jumps", action="store_true",
                       help="a 360-degree rotation step is a warning in render.json instead of an error")


def render_args(a, shot, bl):
    extra = []
    if getattr(a, "no_dof", False):
        extra.append("--no-dof")
    if getattr(a, "allow_rotation_jumps", False):
        extra.append("--allow-rotation-jumps")
    return extra


# ------------------------------------------------------------------ check --deep (scene.py --pose-only)
def deep_check(a, shot, bl):
    """Pose every frame of the shot in Blender (background, CPU, no render): focus targets resolved, rotation jumps.
    -> 0 ok (or no spec) · 1 warnings with --strict · 2 errors."""
    if shot is None:
        return 0
    _utf8_stdio()
    blender = bl.blender_or_fail(False)
    work = tempfile.mkdtemp(prefix="film-pose-")
    try:
        cmd = bl.command(blender, a.spec, work, ["--pose-only"], scene=getattr(a, "scene", None))
        rc, _built, tail = bl.run_blender(cmd, getattr(a, "timeout", None))
        try:
            with open(os.path.join(work, "pose.json"), encoding="utf-8") as f:
                pose = json.load(f)
        except (OSError, ValueError):
            pose = None
        if rc != 0 or pose is None:
            print(f"ERROR deep check: Blender exited with {rc} (pose only):\n" + "\n".join(tail[-12:]))
            return 2
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return report_pose(pose, shot, getattr(a, "strict", False))


def report_pose(pose, shot, strict=False):
    """Print a pose.json (focus per key time, rotation findings, errors) -> exit code of the deep check."""
    frames = {fr["frame"]: fr for fr in pose.get("frames") or []}
    fps = pose.get("fps") or shot["fps"]
    dof = shot["camera"].get("dof")
    if dof:
        times = [k["t"] for k in dof.get("keys") or []] or [0.0]
        for t in times:
            fr = frames.get(int(round(t * fps)) + 1)
            fo = (fr or {}).get("focus")
            if fo:
                print(f"focus t={t:g}s frame {fr['frame']}: {fo['target']} at {fo['distance_m']:g} m, f/{fo['fstop']:g}"
                      + (" (behind the camera: clamped)" if fo.get("behind") else ""))
    rot = (pose.get("checks") or {}).get("rotation") or []
    errors = list(pose.get("errors") or [])
    for r in rot:
        print(motion.finding_text(r))
    for e in errors:
        print(f"ERROR {e}")
    n_err = len(errors) + sum(1 for r in rot if r.get("level") == "error")
    n_warn = sum(1 for r in rot if r.get("level") == "warn") + sum(1 for fr in frames.values()
                                                                  if (fr.get("focus") or {}).get("behind"))
    print(f"deep check: {len(frames)} frames posed, {n_err} error(s), {n_warn} warning(s)")
    if n_err:
        return 2
    return 1 if strict and n_warn else 0


# ------------------------------------------------------------------ motion-check
def src_arg(bl, src, need_collection=False):
    """(absolute path, collection or None, kind 'blend'|'glb'); Refused when the file is missing."""
    path, _, coll = str(src).partition("#")
    low = path.lower()
    if low.endswith(".blend"):
        kind = "blend"
    elif low.endswith((".glb", ".gltf")):
        kind = "glb"
        if coll:
            raise bl.Refused(f"{src}: #Collection is for .blend files")
    else:
        raise bl.Refused(f"{src}: give <model>.blend[#Collection] or <model>.glb/.gltf")
    if not os.path.isfile(path):
        raise bl.Refused(f"no such file: {path}")
    if need_collection and kind == "blend" and not coll:
        raise bl.Refused(f"{src}: motion-test needs <model>.blend#<Collection> (the creature, not the whole scene)")
    return os.path.abspath(path), (coll or None), kind


def limits_of(a):
    lim = {}
    for key, attr in (("slide_mm", "max_slide_mm"), ("kink_deg", "max_kink_deg"), ("pop_deg", "max_pop_deg"),
                      ("penetration", "max_penetration"), ("linear_ratio", "max_linear"),
                      ("jerk_ratio", "max_jerk_ratio"), ("rot_step_deg", "max_rot_step")):
        v = getattr(a, attr, None)
        if v is not None:
            if v < 0:
                raise ValueError(f"--{attr.replace('_', '-')} must be >= 0")
            lim[key] = v
    return lim


def ground_arg(text):
    t = str(text).strip().lower()
    if t == "auto":
        return "auto"
    v = float(t)
    if v < 0:
        raise ValueError
    return v


def probe_command(blender, a, path, coll, out_json, bbox=False):
    cmd = [blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P", PROBE, "--",
           "--src", path + (f"#{coll}" if coll else ""), "--out", os.path.abspath(out_json), "--step", str(a.step)]
    for name in a.action or []:
        cmd += ["--action", name]
    if a.feet:
        cmd += ["--feet", a.feet]
    if a.spine:
        cmd += ["--spine", a.spine]
    if a.frames:
        cmd += ["--frames", a.frames]
    if a.no_penetration:
        cmd.append("--no-penetration")
    if bbox:
        cmd.append("--bbox")
    return cmd


def _validate_check(a, bl):
    try:
        lim = limits_of(a)
    except ValueError as e:
        raise bl.Refused(str(e))
    try:
        ground = ground_arg(a.ground_speed)
    except ValueError:
        raise bl.Refused(f"--ground-speed {a.ground_speed!r}: auto, 0 or metres per frame (>= 0)")
    if a.step < 1:
        raise bl.Refused("--step must be at least 1")
    if a.frames and not re.fullmatch(r"\s*\d+\s*:\s*\d+\s*", a.frames):
        raise bl.Refused(f"--frames {a.frames!r}: A:B (first and last frame of the action)")
    if a.frames:
        x, y = (int(v) for v in a.frames.split(":"))
        if x >= y:
            raise bl.Refused(f"--frames {a.frames}: the first frame must come before the last")
    if a.feet is not None and not [b for b in a.feet.split(",") if b.strip()]:
        raise bl.Refused("--feet: give bone names B,B")
    return lim, ground


def run_probe(a, bl, path, coll, out_json, bbox=False):
    """Run motion_probe.py; -> samples dict. Refused for a missing collection/action, Failed when Blender fails."""
    blender = bl.blender_or_fail(False)
    cmd = probe_command(blender, a, path, coll, out_json, bbox)
    rc, _built, tail = bl.run_blender(cmd, a.timeout)
    try:
        with open(out_json, encoding="utf-8") as f:
            samples = json.load(f)
    except (OSError, ValueError):
        samples = None
    if samples and samples.get("refused"):
        raise bl.Refused(samples["refused"])
    if rc != 0 or samples is None:
        raise bl.Failed(f"Blender exited with {rc} (motion probe):\n" + "\n".join(tail[-15:]))
    if not samples.get("actions"):
        raise bl.Refused(f"{os.path.basename(path)}: no action to check (keyed actions are played by an object of "
                         f"the file or named with --action)")
    return samples


def cmd_motion_check(a, bl):
    _utf8_stdio()
    path, coll, _kind = src_arg(bl, a.src)
    lim, ground = _validate_check(a, bl)
    if a.json and os.path.exists(a.json):
        raise bl.Refused(f"{a.json} exists (nothing is overwritten; use a new name, e.g. _v02)")
    if a.dry_run:
        blender = bl.blender_or_fail(True)
        cmd = probe_command(blender, a, path, coll, os.path.join(tempfile.gettempdir(), "motion_samples.json"))
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        print("then (CPU): metrics + table" + (f", {a.json}" if a.json else ""))
        return 0
    work = tempfile.mkdtemp(prefix="film-motion-")
    try:
        samples = run_probe(a, bl, path, coll, os.path.join(work, "samples.json"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    skip = ("penetration",) if a.no_penetration else ()
    rep = motion.report(samples, path, lim, ground, skip)
    print(f"motion-check {os.path.basename(path)}{'#' + coll if coll else ''}: "
          f"{len(rep['actions'])} action(s) -> {'OK' if rep['ok'] else 'FAIL'}")
    for line in motion.table(rep):
        print(line)
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)), exist_ok=True)
        bl.write_json(a.json, rep)
        print(f"-> {a.json}")
    return 0 if rep["ok"] else 1


# ------------------------------------------------------------------ motion-test
def views_arg(bl, text):
    names = [v.strip() for v in str(text).split(",") if v.strip()]
    bad = [v for v in names if v not in bl.spec.MOTION_VIEWS]
    if not names or bad:
        raise bl.Refused(f"--views: {(bad or ['(none)'])[0]!r} is not one of {', '.join(bl.spec.MOTION_VIEWS)}")
    return list(dict.fromkeys(names))


def asset_of(out, path):
    """The asset id of a motion test: from the folder name motion-<asset>[_v<NN>], else the model file's stem."""
    m = RE_MOTION_DIR.match(os.path.basename(os.path.normpath(out)))
    if m:
        return m.group("asset")
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    return re.sub(r"[^a-z0-9_-]+", "-", stem).strip("-") or "asset"


def floor_assets(lo, hi):
    """A floor under the action's bounding box and tick marks every `step` metres around it (foot slide shows)."""
    ext = max(hi[0] - lo[0], hi[1] - lo[1], 0.2)
    step = 10 ** round(math.log10(ext / 4.0))
    z = float(lo[2])
    cx, cy = (lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0
    half = max(ext * 1.5, 3 * step)
    out = [{"id": "floor", "src": "prim:plane", "at": [cx, cy, z - 0.001], "scale": [half * 2, half * 2, 1],
            "color": "#9a958c", "mask": False, "lines": False}]
    n = 0
    k = int(half // step)
    for i in range(-k, k + 1):
        for j in range(-k, k + 1):
            if n >= 60:
                break
            n += 1
            s = step * 0.08
            out.append({"id": f"tick-{n:02d}", "src": "prim:cube", "at": [cx + i * step, cy + j * step, z + s * 0.1],
                        "scale": [s, s, s * 0.2], "color": "#2b2b2b", "mask": False, "lines": False})
    return out


def motion_spec(bl, path, coll, action, info, view, size, look):
    """shot3d.json of one motion test clip: the model plays `action` in place of its own, static camera framing the
    bounding box of the whole action, floor with tick marks."""
    lo, hi = info["bbox"]
    fps = int(round(float(info.get("fps") or 24)))
    f0, f1 = info["frames"]
    seconds = max((f1 - f0 + 1) / float(fps), 1.0 / fps)
    cam = bl.spec.motion_camera(lo, hi, view, list(size))
    src = path + (f"#{coll}" if coll else "")
    asset = {"id": "model", "src": src, "anim": {"action": action}}
    if path.lower().endswith(".blend"):
        asset["anim"]["fps"] = float(info.get("fps") or 24)
    return {"version": 1, "title": f"motion test {action} {view}", "size": list(size), "fps": fps,
            "seconds": round(seconds, 4), "seed": 0, "look": look, "engine": "eevee",
            "world": {"mist": 0.0, "sun": [45, 135]}, "assets": [asset] + floor_assets(lo, hi),
            "camera": {"move": "static", "from": [round(x, 4) for x in cam["pos"]],
                       "target": [round(x, 4) for x in cam["target"]], "lens": cam["lens"]},
            "passes": [], "depth_range": [0.05, max(100.0, cam["distance"] * 4)]}


def cmd_motion_test(a, bl):
    _utf8_stdio()
    path, coll, _kind = src_arg(bl, a.src, need_collection=True)
    lim, ground = _validate_check(a, bl)
    views = views_arg(bl, a.views)
    size = bl.size_of(a.size)
    look = a.look or "clay"
    if look not in bl.spec.look_ids():
        raise bl.Refused(f"--look {look!r} is not one of {', '.join(bl.spec.look_ids())}")
    bl.check_out_dir(a.out)
    asset = asset_of(a.out, path)
    if a.dry_run:
        blender = bl.blender_or_fail(True)
        cmd = probe_command(blender, a, path, coll, os.path.join(a.out, "motion_samples.json"), bbox=True)
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        print(f"then (one GPU turn): one clip per action x view ({', '.join(views)}) at {size[0]}x{size[1]}, look "
              f"{look} -> {os.path.join(a.out, '<action>_<view>.mp4')}, motion_check.json, motion.json")
        return 0
    hook = bl.review_hook(a, kind="motion", subject=asset)
    with bl.claim_out(a.out):
        res = bl.with_review(hook, f"motion test {asset}",
                             lambda: _motion_test_claimed(a, bl, path, coll, asset, views, size, look, lim, ground, hook))
    rep, made = res
    print(f"motion-test {asset}: {len(made)} clip(s), motion-check {'OK' if rep['ok'] else 'FAIL'} -> {a.out}")
    for line in motion.table(rep):
        print(line)
    return 0 if rep["ok"] else 1


def _motion_test_claimed(a, bl, path, coll, asset, views, size, look, lim, ground, hook):
    work = os.path.join(a.out, ".work-probe")
    os.makedirs(work, exist_ok=True)
    try:
        samples = run_probe(a, bl, path, coll, os.path.join(work, "samples.json"), bbox=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    skip = ("penetration",) if a.no_penetration else ()
    rep = motion.report(samples, path, lim, ground, skip)
    bl.write_json(os.path.join(a.out, "motion_check.json"), rep)
    os.makedirs(os.path.join(a.out, "specs"), exist_ok=True)
    jobs = []
    for action, s in samples["actions"].items():
        if not s.get("bbox"):
            raise bl.Failed(f"motion probe gave no bounding box for action {action!r}")
        for view in views:
            data = motion_spec(bl, path, coll, action, s, view, size, look)
            sp = os.path.join(a.out, "specs", f"{action}_{view}.json")
            bl.write_json(sp, data)
            errors = bl.spec.validate(data, os.path.dirname(sp))
            if errors:
                raise bl.Failed(f"motion test spec {action}_{view}: " + "; ".join(errors))
            jobs.append((action, view, sp, data))
    renders, made, n = [], [], len(jobs)
    ff = bl.ffmpeg_path()
    with bl.gpu_turn(a, hook):                      # every clip under one GPU turn (re-entrant lock)
        for i, (action, view, sp, data) in enumerate(jobs, 1):
            if hook:
                hook.update((i - 1) / max(1, n), f"{action} {view} · {i}/{n}", force=True)
            clip = os.path.join(a.out, f"{action}_{view}.mp4")
            w = os.path.join(a.out, f".work-{action}-{view}")
            extra = ["--passes", "none"] + (["--samples", str(a.samples)] if a.samples else [])
            if not ff:
                extra += ["--mp4", os.path.join(os.path.abspath(w), "beauty.mp4")]
            try:
                info = bl.render_into(sp, w, extra, a.engine or data["engine"], a)
                frames = info.get("frames") or []
                if ff:
                    bl.encode_ffmpeg(ff, os.path.join(w, "beauty"), frames[0] if frames else 1, info["fps"],
                                     os.path.join(w, "beauty.mp4"))
                if not os.path.isfile(os.path.join(w, "beauty.mp4")):
                    raise bl.Failed(f"no clip for {action} {view}")
                bl.move_new(os.path.join(w, "beauty.mp4"), clip)
            finally:
                shutil.rmtree(w, ignore_errors=True)
            ok = rep["actions"][action]["ok"]
            made.append({"action": action, "view": view, "file": os.path.basename(clip),
                         "spec": f"specs/{action}_{view}.json", "engine": info.get("engine"),
                         "seconds_per_frame": info.get("mean_seconds_per_frame")})
            renders.append({"label": f"{asset} {action} {view} · {'OK' if ok else 'FAIL'}", "video": clip,
                            "image": None, "frames": len(info.get("frames") or []) or None, "fps": info.get("fps"),
                            "engine": f"blender {info.get('engine', '')}".strip()})
            print(f"motion-test {action} {view} -> {clip}", flush=True)
    summary = {"tool": "tools/blender/blender.py motion-test", "version": 1, "asset": asset, "src": path,
               "src_sha256": rep.get("src_sha256"), "collection": coll, "size": list(size), "look": look,
               "views": views, "actions": {}, "ok": rep["ok"]}
    for action, ar in rep["actions"].items():
        summary["actions"][action] = {
            "label_vi": ar.get("label_vi"), "fps": ar.get("fps"), "frames": ar.get("frames"), "ok": ar["ok"],
            "clips": {m["view"]: m["file"] for m in made if m["action"] == action},
            "failed": [k for k, v in ar["metrics"].items() if v.get("ok") is False]}
    bl.write_json(os.path.join(a.out, "motion.json"), summary)
    return (rep, made), renders


# ------------------------------------------------------------------ rig-demo
def cmd_rig_demo(a, bl):
    _utf8_stdio()
    if a.broken and a.broken not in RIG_KINDS[a.kind]:
        raise bl.Refused(f"--broken {a.broken!r}: the {a.kind} rig has {', '.join(RIG_KINDS[a.kind])}")
    if not 1 <= a.fps <= 120:
        raise bl.Refused("--fps must be 1..120")
    if not 0.25 <= a.seconds <= 60:
        raise bl.Refused("--seconds must be 0.25..60")
    bl.check_out_dir(a.out)
    blender = bl.blender_or_fail(a.dry_run)
    cmd = [blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P", RIG_DEMO, "--",
           "--kind", a.kind, "--out", os.path.abspath(a.out), "--fps", str(a.fps), "--seconds", f"{a.seconds:g}"]
    if a.broken:
        cmd += ["--broken", a.broken]
    if a.dry_run:
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return 0
    with bl.claim_out(a.out):
        rc, _built, tail = bl.run_blender(cmd, a.timeout)
    if rc != 0:
        raise bl.Failed(f"Blender exited with {rc} (rig demo):\n" + "\n".join(tail[-15:]))
    try:
        with open(os.path.join(a.out, "rig.json"), encoding="utf-8") as f:
            rig = json.load(f)
    except (OSError, ValueError):
        raise bl.Failed(f"Blender finished but wrote no readable {os.path.join(a.out, 'rig.json')}")
    print(f"rig-demo {a.kind}{' (' + a.broken + ')' if a.broken else ''}: {rig.get('bones_count', '?')} bones, "
          f"actions {', '.join(rig.get('actions') or [])} -> {os.path.join(a.out, rig.get('blend', ''))}#"
          f"{rig.get('collection', a.kind)}")
    return 0
