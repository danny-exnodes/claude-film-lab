#!/usr/bin/env python3
"""Scenes from images and sa ban tools (method: blender; tools/env/README.md). numpy + scipy + Pillow; the GPU steps
are `tools/comfy/comfy.py run` subprocesses (local, free, ledger rows cost 0).

  python tools/env/env.py plate-check IMG [--json F]
      clean-plate check of an image meant for geometry (haze, contrast, sharpness, brightness, clipping)
  python tools/env/env.py pano <clean.png> --out <dir> --ledger L (--fov DEG | --moge <x.glb>.json) [--views 6] [--caps]
                     [--width 4096] [--prompt-file F] [--seed N] [--mesh] [--review BUILD] [--dry-run]
      360 panorama by outpainting: the source is projected into an equirect, every view (360/views degree steps, 90 deg
      FOV, + zenith/nadir with --caps) is rendered from it, its empty part is filled by comfy.py run qwen-edit and
      projected back with a feather -> <dir>/pano_v<NN>.png + pano_v<NN>.json (views, coverage, seam report);
      --mesh then runs comfy.py run moge-pano on it
  python tools/env/env.py mesh <moge.glb> --out <dir>/<name>_env_v<NN>.glb [--edge 0.04] [--keep-sky] [--far-pct 98]
                     [--min-part 0.01]
      cut a MoGe mesh: faces across depth jumps, sky (the <stem>_mask.png beside it, else beyond a far distance
      percentile) and small loose parts; texture and UVs kept; <out>.json with counts and the camera-limit table
  python tools/env/env.py fill <env.glb> --cams <cams.json> --out <dir> --ledger L [--rounds 1] [--prompt-file F]
                     [--seed N] [--review BUILD] [--dry-run]
      hole-fill loop: splat the mesh into each new camera -> hole mask -> comfy.py run qwen-edit fills the view ->
      comfy.py run moge on it -> scale aligned on the pixels both see -> only the triangles inside the holes are added
      -> <dir>/<stem>_fill_v<NN>.glb + fill.json (holes before/after per camera, scale, residual)
  python tools/env/env.py saban <image> --out <dir> [--kind moge|heightmap] [--glb <moge.glb>] [--size-m 3000]
                     [--grid 1024] [--z-range M] [--regions <colour map>.png] [--water-level auto|M] [--ledger L] [--dry-run]
      the bare terrain of a sa ban: (moge) an oblique clay / shaded-relief image through comfy.py run moge (or --glb of
      an earlier run) -> plane fit -> heightfield in metres (--size-m sets the scale MoGe cannot know); (heightmap) a
      grey image -> height x --z-range, no GPU. -> terrain.npz, terrain_preview.png, terrain_tex.png, terrain.glb,
      water.glb (with a water level), region.npz (with --regions), saban.json
  python tools/env/env.py flight <F.json> --out <samples.json> [--terrain T.npz]
      a route (segments over the terrain) or samples flight -> the samples form {"fps", "samples": [[t, x, y, z,
      yaw_deg, pitch_deg, fov_x_deg], ...]}
  python tools/env/env.py kit add <kit> --id ID --kind K --lod0 X.glb [--lod1 Y.glb] [--impostor Z.png] --height-m H
                     --source S --licence TEXT [--interior] [--tags a,b]
  python tools/env/env.py kit lod <kit> --id ID [--ratio 0.15]       LOD1 by vertex clustering (only when missing)
  python tools/env/env.py kit check <kit>                            LOD0+LOD1, metre scale, source, licence, interior
  python tools/env/env.py kit index <kit>                            kit.json + KIT-INDEX.md
  python tools/env/env.py scatter --terrain T.npz --kit K.json --rules rules.json --out S_v<NN>.npz [--regions R.npz]
                     [--layout layout.json] [--flight F.json] [--near 60] [--mid 400] [--far 2500] [--seed N]
      rule-based scatter; with a flight the LOD of every instance is chosen once from its distance to the path
  python tools/env/env.py corridor --flight F.json --terrain T.npz [--scatter S.npz] [--mesh env.glb] [--near 60]
                     [--clear 2] [--far 2500] --out report.json
      the detail corridor along the flight: no light-LOD instance and no mesh hole / untrusted terrain within --near,
      the camera at least --clear above the ground, no culled instance in the frame; per-second report
  python tools/env/env.py demo --out <dir> [--seed N] [--blend]
      a sample sa ban without GPU or downloads: procedural terrain + regions, a kit of 3 kinds with LOD1, rules, a
      flight, the scatter, a corridor PASS (+ blender.py scatter into a .blend with --blend when Blender is found)

Outputs are never overwritten (versions go up: _v<NN>). pano and fill are resumable (their state file in --out) and
call nothing with --dry-run. Exit codes: 0 ok (corridor: PASS) · 1 a called tool failed (corridor: FAIL) · 2 refused
here, nothing called or written.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
COMFY = os.path.join(TOOLS, "comfy", "comfy.py")
BLENDER_CLI = os.path.join(TOOLS, "blender", "blender.py")
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import envmesh  # noqa: E402
import flight as fl  # noqa: E402
import glb  # noqa: E402
import kit as kitmod  # noqa: E402
import pano as pn  # noqa: E402
import plate  # noqa: E402
import scatter as sc  # noqa: E402
import terrain as tr  # noqa: E402

REFUSED, FAILED = 2, 1
PANO_PROMPT = ("Extend this landscape into the flat grey area so the scene continues seamlessly: the same light, "
               "season, haze-free air and horizon line, no people, no text, no frame. Keep everything that is "
               "already painted exactly as it is.")
FILL_PROMPT = ("Fill the flat grey holes of this view so they continue the surrounding landscape seamlessly (rock, "
               "earth, plants as around them). Keep everything that is already painted exactly as it is.")


class Refused(Exception):
    """Exit 2: nothing was called or written."""


def say(msg=""):
    print(msg, flush=True)


def run_cmd(argv):
    """Run one tool (output straight to the terminal) -> exit code. Tests replace this function."""
    return subprocess.run(argv).returncode


def show(argv):
    out = []
    for a in argv[1:] if argv and argv[0] == sys.executable else argv:
        if out and out[-1] == "--prompt":
            a = " ".join(a.split())
            a = a if len(a) <= 80 else a[:77] + "..."
        out.append(a if all(ch.isalnum() or ch in "._/\\:=,+-#" for ch in a) else '"' + a + '"')
    return ("python " if argv and argv[0] == sys.executable else "") + " ".join(out)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def next_version(folder, stem, exts):
    n = 1
    while any(os.path.exists(os.path.join(folder, f"{stem}{n:02d}{e}")) for e in exts):
        n += 1
    return os.path.join(folder, f"{stem}{n:02d}{exts[0]}")


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise Refused(f"{path}: unreadable ({type(e).__name__})")


def new_file(path):
    if os.path.exists(path):
        raise Refused(f"{path} exists (nothing is overwritten; use the next _v<NN>)")
    return path


def need_file(path, what):
    if not path or not os.path.isfile(path):
        raise Refused(f"{what} {path}: no such file")
    return path


def ledger_of(a):
    led = getattr(a, "ledger", None) or os.environ.get("FILM_LEDGER")
    if not led:
        raise Refused("--ledger out/<project>/<id>/ledger.csv (env FILM_LEDGER): comfy.py writes one row per image "
                      "or mesh, cost 0")
    return led


def read_rgb(path):
    from PIL import Image
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"), np.float64) / 255.0


def save_rgb(path, a):
    from PIL import Image
    Image.fromarray(pn.to_u8(np.clip(a, 0, 1))).save(path)


def comfy_argv(wid, image, out, ledger, a, *extra, prompt=None):
    argv = [sys.executable, COMFY, "run", wid, "--image", image]
    if prompt is not None:
        argv += ["--prompt", prompt]
    argv += list(extra) + ["--out", out, "--ledger", ledger]
    if getattr(a, "review", None):
        argv += ["--review", a.review]
    return argv


def free_vram():
    code = run_cmd([sys.executable, COMFY, "free"])
    if code:
        print(f"env: comfy.py free exited {code}: ComfyUI may still hold its models in VRAM", file=sys.stderr)


def prompt_text(a, default):
    if getattr(a, "prompt_file", None):
        try:
            with open(a.prompt_file, encoding="utf-8-sig") as f:
                t = f.read().strip()
        except OSError as e:
            raise Refused(f"--prompt-file {a.prompt_file}: {e}")
        if not t:
            raise Refused(f"--prompt-file {a.prompt_file} is empty")
        return t
    return default


# ------------------------------------------------------------------------------------------------ plate-check
def cmd_plate_check(a):
    need_file(a.image, "image")
    rep = plate.check(a.image)
    say(plate.line(a.image, rep))
    for k, v in rep["metrics"].items():
        say(f"  {k}: {v}")
    if a.json:
        write_json(new_file(a.json), dict(rep, image=os.path.abspath(a.image)))
    return 0


# ------------------------------------------------------------------------------------------------ pano
def cmd_pano(a):
    need_file(a.image, "image")
    fov = a.fov
    if fov is None and a.moge:
        side = read_json(need_file(a.moge, "--moge"))
        fov = (side or {}).get("fov_x_deg")
        if not fov:
            raise Refused(f"--moge {a.moge}: no fov_x_deg in that sidecar (comfy.py run moge writes it)")
    if not fov or not 10 <= float(fov) <= 170:
        raise Refused("--fov DEG (the source's horizontal field of view) or --moge <x.glb>.json of a comfy.py run moge "
                      "on it")
    fov = float(fov)
    if a.views < 3 or a.views > 12:
        raise Refused("--views 3..12")
    W = int(a.width)
    if W % 2 or W < 512:
        raise Refused("--width must be even and >= 512 (the equirect is width x width/2)")
    H = W // 2
    prompt = prompt_text(a, PANO_PROMPT)
    rep = plate.check(a.image)
    if rep["status"] != "ok":
        print(plate.line(a.image, rep), file=sys.stderr)
    src_sha = sha256_file(a.image)
    state_path = os.path.join(a.out, "pano_state.json")
    state = read_json(state_path) or {}
    if state and (state.get("source_sha256") != src_sha or state.get("fov") != fov or state.get("width") != W
                  or state.get("views_n") != a.views or state.get("caps") != bool(a.caps)):
        raise Refused(f"{a.out} holds a panorama of another source or other settings ({state_path}): use a new --out")
    state.update(tool="tools/env/env.py pano", source=os.path.abspath(a.image), source_sha256=src_sha, fov=fov,
                 width=W, views_n=a.views, caps=bool(a.caps), prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())
    state.setdefault("views", {})
    ledger = (getattr(a, "ledger", None) or os.environ.get("FILM_LEDGER") or "<ledger.csv>") if a.dry_run         else ledger_of(a)
    src = read_rgb(a.image)
    sh, sw = src.shape[:2]
    eq = np.zeros((H, W, 3))
    wsum = np.zeros((H, W))

    def paste(img, yaw, pitch, f, feather):
        nonlocal eq, wsum
        col, w = pn.equirect_from_persp(img, yaw, pitch, f, W, H, feather)
        w2 = w * (1 - np.clip(wsum, 0, 1))
        tot = wsum + w2
        m = tot > 0
        eq[m] = (eq[m] * wsum[m, None] + col[m] * w2[m, None]) / tot[m, None]
        wsum = tot

    paste(src, 0.0, 0.0, fov, 0.04)
    plan = pn.view_plan(a.views, a.caps)
    vw = vh = int(a.view_px)
    # which views need a fill is pure geometry: the coverage after the source and every earlier view
    cover = (wsum > 0.5).astype(float)
    todo = []
    for name, yaw, pitch, f in plan:
        known = pn.persp_from_equirect(cover, yaw, pitch, f, vw, vh, order=0) > 0.5
        share = float(known.mean())
        _, w = pn.equirect_from_persp(np.zeros((vh, vw, 1)), yaw, pitch, f, W, H, feather=0)
        cover = np.maximum(cover, w)
        if share < 0.995:
            todo.append(name)
    say(f"pano: {os.path.basename(a.image)} {sw}x{sh} fov {fov:g} -> equirect {W}x{H} · {len(plan)} views of 90 deg "
        f"({', '.join(n for n, *_ in plan)}) · {len(todo)} to fill with qwen-edit -> {a.out}")
    calls = 0
    for name, yaw, pitch, f in plan:
        rec = state["views"].get(name) or {}
        fill = os.path.join(a.out, rec["fill"]) if rec.get("fill") else None
        if name not in todo:
            say(f"  {name} (yaw {yaw:g}, pitch {pitch:g}): covered")
            continue
        if fill and os.path.isfile(fill):
            say(f"  {name}: done ({rec['fill']})")
        else:
            view = pn.persp_from_equirect(eq, yaw, pitch, f, vw, vh)
            known = pn.persp_from_equirect(wsum, yaw, pitch, f, vw, vh) > 0.5
            view[~known] = 0.5
            vin = os.path.join(a.out, "views", f"{name}_in.png")
            fill = next_version(os.path.join(a.out, "views"), f"{name}_fill_v", (".png", ".png.json"))
            last = name == todo[-1] and not a.mesh
            argv = comfy_argv("qwen-edit", vin, fill, ledger, a, "--seed", str(a.seed), prompt=prompt)
            if not last:
                argv.append("--keep-models")
            say(f"  {name} (yaw {yaw:g}, pitch {pitch:g}): {1 - known.mean():.0%} empty -> qwen-edit\n      {show(argv)}")
            if a.dry_run:
                continue
            os.makedirs(os.path.dirname(vin), exist_ok=True)
            save_rgb(vin, view)
            code = run_cmd(argv)
            calls += 1
            if code or not os.path.isfile(fill):
                print(f"env: stopped: qwen-edit of view {name} exited {code} (not retried; see its ledger row)",
                      file=sys.stderr)
                if calls > 1 or "--keep-models" in argv:     # this call or an earlier one kept the models loaded
                    free_vram()
                return code or FAILED
            state["views"][name] = {"fill": os.path.relpath(fill, a.out).replace(os.sep, "/"),
                                    "sha256": sha256_file(fill), "yaw": yaw, "pitch": pitch}
            write_json(state_path, state)
        if a.dry_run:
            continue
        img = read_rgb(fill)
        if img.shape[:2] != (vh, vw):
            from PIL import Image
            img = np.asarray(Image.fromarray(pn.to_u8(img)).resize((vw, vh), Image.LANCZOS), np.float64) / 255.0
        paste(img, yaw, pitch, f, 0.12)
    if a.dry_run:
        if a.mesh:
            say(f"  then: {show(comfy_argv('moge-pano', os.path.join(a.out, 'pano_v<NN>.png'), os.path.join(a.out, 'pano_v<NN>.glb'), ledger, a))}")
        say("dry-run: nothing called, nothing written")
        return 0
    hole = wsum < 0.05
    if hole.any():
        from scipy.ndimage import distance_transform_edt
        _, (ri, ci) = distance_transform_edt(hole, return_indices=True)
        eq[hole] = eq[ri[hole], ci[hole]]
    out = next_version(a.out, "pano_v", (".png", ".json", ".glb"))
    save_rgb(out, eq)
    info = {"tool": "tools/env/env.py pano", "source": os.path.abspath(a.image), "source_sha256": src_sha, "fov": fov,
            "size": [W, H], "views": state["views"], "filled_by_nearest": round(float(hole.mean()), 5),
            "seam": pn.seam_report(eq), "pano": os.path.basename(out)}
    write_json(os.path.splitext(out)[0] + ".json", info)
    state.setdefault("panos", []).append(os.path.basename(out))
    write_json(state_path, state)
    say(f"pano: {out} (seam wrap/step {info['seam']['wrap_over_step']:.2f}, {info['filled_by_nearest']:.2%} filled "
        "by nearest) + .json")
    if a.mesh:
        glb_out = os.path.splitext(out)[0] + ".glb"
        argv = comfy_argv("moge-pano", out, glb_out, ledger, a)
        say(f"  moge-pano\n      {show(argv)}")
        code = run_cmd(argv)
        if code:
            print(f"env: stopped: moge-pano exited {code} (not retried)", file=sys.stderr)
            if calls:
                free_vram()
            return code
    return 0


# ------------------------------------------------------------------------------------------------ mesh
def moge_sidecar(path):
    side = read_json(path + ".json") if os.path.isfile(path + ".json") else None
    return side or {}


def cmd_mesh(a):
    need_file(a.glb, "mesh")
    if not a.out.lower().endswith(".glb"):
        raise Refused(f"--out {a.out}: a .glb (<name>_env_v<NN>.glb)")
    new_file(a.out)
    new_file(a.out + ".json")
    try:
        parts = glb.read(a.glb)
    except glb.GlbError as e:
        raise Refused(str(e))
    side = moge_sidecar(a.glb)
    stem = os.path.splitext(a.glb)[0]
    mask_path = stem + "_mask.png"
    mask = None
    if os.path.isfile(mask_path) and not a.keep_sky:
        from PIL import Image
        with Image.open(mask_path) as im:
            mask = np.asarray(im.convert("L"), np.float64) / 255.0
    out_parts, stats = [], []
    for p in parts:
        sky = envmesh.sky_from_mask(p, mask, side.get("fov_x_deg"), side.get("fov_y_deg")) if mask is not None else None
        q, st = envmesh.cut_mesh(p, a.edge, sky, a.far_pct, a.keep_sky, a.min_part)
        if len(q["F"]):
            out_parts.append(q)
        stats.append(st)
    if not out_parts:
        raise Refused(f"{a.glb}: nothing left after the cut (try --edge 0 or --keep-sky)")
    glb.write_parts(a.out, out_parts)
    info = {"tool": "tools/env/env.py mesh", "source": os.path.abspath(a.glb), "source_sha256": sha256_file(a.glb),
            "edge": a.edge, "keep_sky": a.keep_sky, "far_pct": a.far_pct, "min_part": a.min_part,
            "mask": os.path.basename(mask_path) if mask is not None else None, "parts": stats,
            "in": glb.counts(parts), "out": glb.counts(out_parts), "camera_limits": envmesh.CAMERA_LIMITS}
    write_json(a.out + ".json", info)
    say(f"mesh: {info['in']['tris']} -> {info['out']['tris']} triangles (" + "; ".join(
        f"edges {s.get('edge_faces', 0)}, sky {s.get('sky_faces', 0)}, loose {s.get('loose_faces', 0)}" for s in stats)
        + f") -> {a.out} + .json")
    say(f"camera limits of a one-image mesh: dolly <= {envmesh.CAMERA_LIMITS['dolly_pct']} %, orbit "
        f"+-{envmesh.CAMERA_LIMITS['orbit_deg']} deg (env.py fill for more)")
    return 0


# ------------------------------------------------------------------------------------------------ fill
def load_cams(path):
    data = read_json(need_file(path, "--cams"))
    cams = data.get("cameras") if isinstance(data, dict) else data
    if not isinstance(cams, list) or not cams:
        raise Refused(f"--cams {path}: {{\"cameras\": [{{\"name\", \"pos\", \"target\", \"fov_x\", \"size\"}}]}}")
    out = []
    for i, c in enumerate(cams):
        try:
            name = str(c.get("name") or f"c{i + 1:02d}")
            cam = envmesh.camera_from_json(dict(c, size=c.get("size") or [1024, 576]))
        except (KeyError, TypeError, ValueError) as e:
            raise Refused(f"--cams {path}: camera {i}: needs pos, target, fov_x ({type(e).__name__}: {e})")
        out.append((name, cam, c))
    return out


def splat_parts(parts, cam):
    P, C = [], []
    for p in parts:
        pp, cc = envmesh.dense_points(p, glb.vertex_colors(p))
        P.append(pp)
        C.append(cc)
    return envmesh.splat(np.concatenate(P), np.concatenate(C), cam)


def add_view(parts, new_parts, cam, zbuf, hole, grow=2):
    """Scale-align a MoGe mesh of a filled view (its own camera at the origin) to the scene, keep its triangles that
    fall inside the hole mask, place them in the world. -> (kept parts, scale, residual, faces)."""
    from scipy.ndimage import binary_dilation
    me = envmesh.origin_camera(cam["fov_x"], (cam["w"], cam["h"]))
    allV = np.concatenate([p["V"] for p in new_parts])
    px, py, d = envmesh.project(allV, me)
    x = np.clip(np.floor(np.nan_to_num(px)), 0, cam["w"] - 1).astype(int)
    y = np.clip(np.floor(np.nan_to_num(py)), 0, cam["h"] - 1).astype(int)
    old = zbuf[y, x]
    s, res, used = envmesh.align_scale(d, np.where(hole[y, x], np.inf, old))
    if s is None:
        return [], None, None, 0
    hm = binary_dilation(hole, iterations=grow)
    kept, off, faces = [], 0, 0
    for p in new_parts:
        n = len(p["V"])
        inside = hm[y[off:off + n], x[off:off + n]] & (d[off:off + n] > 0)
        fk = inside[p["F"]].all(1)
        off += n
        if not fk.any():
            continue
        q = envmesh.compact(p, fk)
        q["V"] = (q["V"] * s) @ cam["R"] + cam["pos"]
        kept.append(q)
        faces += int(len(q["F"]))
    return kept, s, res, faces


def cmd_fill(a):
    need_file(a.glb, "mesh")
    cams = load_cams(a.cams)
    if a.rounds < 1 or a.rounds > 5:
        raise Refused("--rounds 1..5")
    prompt = prompt_text(a, FILL_PROMPT)
    ledger = (getattr(a, "ledger", None) or os.environ.get("FILM_LEDGER") or "<ledger.csv>") if a.dry_run \
        else ledger_of(a)
    try:
        parts = glb.read(a.glb)
    except glb.GlbError as e:
        raise Refused(str(e))
    src_sha = sha256_file(a.glb)
    state_path = os.path.join(a.out, "fill_state.json")
    state = read_json(state_path) or {}
    if state and state.get("source_sha256") != src_sha:
        raise Refused(f"{a.out} holds a fill of another mesh ({state_path}): use a new --out")
    state.update(tool="tools/env/env.py fill", source=os.path.abspath(a.glb), source_sha256=src_sha)
    state.setdefault("steps", {})
    if not a.dry_run:
        os.makedirs(a.out, exist_ok=True)
    report, calls = [], 0
    say(f"fill: {os.path.basename(a.glb)} ({glb.counts(parts)['tris']} triangles) · {len(cams)} camera(s) x "
        f"{a.rounds} round(s) -> {a.out}")
    for r in range(1, a.rounds + 1):
        for name, cam, raw in cams:
            key = f"r{r}_{name}"
            rgb, zbuf, cov = splat_parts(parts, cam)
            hole = ~cov
            before = float(hole.mean())
            row = {"round": r, "camera": name, "holes_before": round(before, 5)}
            if before < 0.002:
                say(f"  {key}: {before:.2%} holes: nothing to fill")
                row["holes_after"] = row["holes_before"]
                report.append(row)
                continue
            rec = state["steps"].get(key) or {}
            render = os.path.join(a.out, f"{key}_render.png")
            fill_png = os.path.join(a.out, rec["fill"]) if rec.get("fill") else \
                next_version(a.out, f"{key}_fill_v", (".png", ".png.json"))
            moge_glb = os.path.join(a.out, rec["moge"]) if rec.get("moge") else \
                next_version(a.out, f"{key}_moge_v", (".glb", ".glb.json"))
            jobs = []
            if not os.path.isfile(fill_png):
                jobs.append(("qwen-edit", comfy_argv("qwen-edit", render, fill_png, ledger, a, "--seed", str(a.seed),
                                                     "--keep-models", prompt=prompt)))
            if not os.path.isfile(moge_glb):
                jobs.append(("moge", comfy_argv("moge", fill_png, moge_glb, ledger, a, "--fov", f"{cam['fov_x']:g}",
                                                "--keep-models")))
            say(f"  {key}: {before:.2%} holes" + ("" if jobs else " · fill and MoGe done"))
            for label, argv in jobs:
                say(f"      {show(argv)}")
            if a.dry_run:
                report.append(row)
                continue
            if not os.path.isfile(render):
                view = rgb.copy()
                view[hole] = 0.5
                save_rgb(render, view)
                save_rgb(os.path.join(a.out, f"{key}_holes.png"), np.repeat(hole[..., None], 3, 2).astype(float))
            for label, argv in jobs:
                code = run_cmd(argv)
                calls += 1
                out = argv[argv.index("--out") + 1]
                if code or not os.path.isfile(out):
                    print(f"env: stopped: {label} of {key} exited {code} (not retried; see its ledger row)",
                          file=sys.stderr)
                    free_vram()
                    return code or FAILED
                state["steps"].setdefault(key, {})["fill" if label == "qwen-edit" else "moge"] = \
                    os.path.relpath(out, a.out).replace(os.sep, "/")
                write_json(state_path, state)
            try:
                new_parts = glb.read(moge_glb)
            except glb.GlbError as e:
                print(f"env: {e}", file=sys.stderr)
                if calls:                    # qwen-edit/moge ran with --keep-models: give the VRAM back
                    free_vram()
                return FAILED
            kept, s, res, faces = add_view(parts, new_parts, cam, zbuf, hole)
            if s is None:
                say(f"  {key}: too few pixels seen by both to align the scale: view skipped")
                row["skipped"] = "no overlap to align"
                report.append(row)
                continue
            parts = parts + kept
            _, _, cov2 = splat_parts(parts, cam)
            row.update(holes_after=round(float((~cov2).mean()), 5), scale=round(s, 5), residual=round(res, 5),
                       faces_added=faces)
            say(f"  {key}: scale {s:.4f} (residual {res:.1%}), {faces} triangles added, holes {before:.2%} -> "
                f"{row['holes_after']:.2%}")
            report.append(row)
    if calls:
        free_vram()
    if a.dry_run:
        say("dry-run: nothing called, nothing written")
        return 0
    stem = os.path.splitext(os.path.basename(a.glb))[0]
    out = next_version(a.out, f"{stem}_fill_v", (".glb", ".json"))
    glb.write_parts(out, parts)
    info = {"tool": "tools/env/env.py fill", "source": os.path.abspath(a.glb), "source_sha256": src_sha,
            "cameras": [n for n, *_ in cams], "rounds": a.rounds, "report": report, "out": os.path.basename(out),
            "counts": glb.counts(parts)}
    write_json(os.path.join(a.out, "fill.json"), info)
    write_json(os.path.splitext(out)[0] + ".json", info)
    say(f"fill: {out} ({info['counts']['tris']} triangles) + fill.json")
    return 0


# ------------------------------------------------------------------------------------------------ saban
def build_saban(out, height, size_m, tex_rgb, seen=None, cls=None, water_level=None, source="", extra=None):
    """Write the sa ban files of a heightfield into a new folder. -> saban.json dict."""
    os.makedirs(out, exist_ok=True)
    river = None
    if cls is not None:
        river = ((cls == tr.REGION_NAMES.index("river")) * 255).astype(np.uint8)
        tr.save_region(os.path.join(out, "region.npz"), cls)
    if water_level == "auto":
        water_level = tr.water_level_auto(height, river)
    tr.save_png(os.path.join(out, "terrain_tex.png"), tex_rgb)
    shade = tr.hillshade(height, size_m)
    tr.save_png(os.path.join(out, "terrain_preview.png"), np.repeat(shade[..., None], 3, 2) * 0.85
                + np.asarray(tex_rgb) * 0.15)
    tr.save_terrain(os.path.join(out, "terrain.npz"), height, size_m, water_level=water_level, river=river,
                    seen=seen, tex="terrain_tex.png", source=source)
    V, F, uv = tr.grid_mesh(height, size_m, 512)
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.fromarray(np.clip(np.asarray(tex_rgb) * 255 + 0.5, 0, 255).astype(np.uint8)).save(buf, "PNG")
    glb.write_parts(os.path.join(out, "terrain.glb"), [{"V": V, "F": F, "uv": uv, "texture": buf.getvalue()}])
    files = ["terrain.npz", "terrain_tex.png", "terrain_preview.png", "terrain.glb"]
    if water_level is not None:
        wmask = (np.asarray(height) <= water_level + 0.5)
        if river is not None:
            from scipy.ndimage import binary_dilation
            wmask &= binary_dilation(river > 0, iterations=3)
        if wmask.any():
            Vw, Fw, uvw = tr.grid_mesh(height, size_m, 512, mask=wmask, z=water_level)
            glb.write_parts(os.path.join(out, "water.glb"), [{"V": Vw, "F": Fw, "uv": uvw,
                                                              "color": np.tile([0.2, 0.35, 0.45], (len(Vw), 1))}])
            files.append("water.glb")
    if cls is not None:
        files.append("region.npz")
    h = np.asarray(height)
    info = {"tool": "tools/env/env.py saban", "size_m": size_m, "grid": int(h.shape[0]),
            "height_m": [round(float(h.min()), 2), round(float(h.max()), 2)],
            "water_level": None if water_level is None else round(float(water_level), 3),
            "seen_share": None if seen is None else round(float((np.asarray(seen) > 0).mean()), 4),
            "regions": None if cls is None else {n: round(float((cls == i).mean()), 4)
                                                 for i, n in enumerate(tr.REGION_NAMES)},
            "files": files, "source": source}
    info.update(extra or {})
    problems = tr.validate_terrain(os.path.join(out, "terrain.npz"))
    if cls is not None:
        problems += tr.validate_region(os.path.join(out, "region.npz"), h.shape)
    if problems:
        raise RuntimeError("written files fail their schema: " + "; ".join(problems))
    write_json(os.path.join(out, "saban.json"), info)
    return info


def cmd_saban(a):
    need_file(a.image, "image")
    if os.path.exists(a.out) and (not os.path.isdir(a.out) or os.listdir(a.out)):
        raise Refused(f"{a.out} exists and is not empty (a sa ban is written into a new folder: saban_v<NN>)")
    if not 32 <= a.grid <= 4096:
        raise Refused("--grid 32..4096")
    if not a.size_m > 0:
        raise Refused("--size-m must be > 0")
    if a.regions:
        need_file(a.regions, "--regions")
    wl = a.water_level
    if wl not in (None, "auto"):
        try:
            wl = float(wl)
        except ValueError:
            raise Refused("--water-level auto | metres")
    rep = plate.check(a.image)
    if rep["status"] != "ok":
        print(plate.line(a.image, rep), file=sys.stderr)
    cls = tr.classify_colours(a.regions, a.grid) if a.regions else None
    if a.kind == "heightmap":
        if not a.z_range or a.z_range <= 0:
            raise Refused("--kind heightmap needs --z-range M (metres between black and white)")
        if a.glb:
            raise Refused("--glb is for --kind moge")
        say(f"saban: heightmap {a.image} -> {a.grid}x{a.grid} grid, {a.size_m:g} m, z range {a.z_range:g} m -> {a.out}")
        if a.dry_run:
            say("dry-run: nothing written")
            return 0
        height = (tr.grey_image(a.image, a.grid) * a.z_range).astype(np.float32)
        tex = tr.region_colours(cls) if cls is not None else tr.hypsometric(height)
        tex = tex * (0.55 + 0.45 * tr.hillshade(height, a.size_m))[..., None]
        info = build_saban(a.out, height, a.size_m, tex, seen=None, cls=cls, water_level=wl,
                           source=f"heightmap {os.path.basename(a.image)}", extra={"kind": "heightmap",
                                                                                   "z_range": a.z_range,
                                                                                   "plate": rep})
    else:
        moge = a.glb
        if not moge:
            ledger = ledger_of(a) if not a.dry_run else (getattr(a, "ledger", None) or "<ledger.csv>")
            moge = os.path.join(a.out, "saban_moge_v01.glb")
            argv = comfy_argv("moge", a.image, moge, ledger, a, "--edge", "0")
            say(f"saban: moge {a.image} -> plane fit -> {a.grid}x{a.grid} heightfield, {a.size_m:g} m -> {a.out}\n"
                f"      {show(argv)}")
            if a.dry_run:
                say("dry-run: nothing called, nothing written")
                return 0
            os.makedirs(a.out, exist_ok=True)
            code = run_cmd(argv)
            if code or not os.path.isfile(moge):
                print(f"env: stopped: comfy.py run moge exited {code} (not retried)", file=sys.stderr)
                return code or FAILED
        else:
            need_file(moge, "--glb")
            say(f"saban: {moge} -> plane fit -> {a.grid}x{a.grid} heightfield, {a.size_m:g} m -> {a.out}")
            if a.dry_run:
                say("dry-run: nothing written")
                return 0
        try:
            parts = glb.read(moge)
        except glb.GlbError as e:
            raise Refused(str(e))
        P = np.concatenate([p["V"] for p in parts])
        C = np.concatenate([glb.vertex_colors(p) for p in parts])
        L, frame = tr.ground_frame(P)
        height, seen, tex, scale = tr.grid_from_points(L, C, a.size_m, a.grid)
        info = build_saban(a.out, height, a.size_m, tex, seen=seen, cls=cls, water_level=wl,
                           source=f"moge {os.path.basename(moge)}",
                           extra={"kind": "moge", "moge": os.path.abspath(moge), "plane": frame,
                                  "scale_to_size_m": round(float(scale), 5), "plate": rep})
    say(f"saban: {', '.join(info['files'])} + saban.json in {a.out} · height {info['height_m'][0]:g}..{info['height_m'][1]:g} m"
        + (f" · water {info['water_level']:g} m" if info["water_level"] is not None else ""))
    return 0


# ------------------------------------------------------------------------------------------------ flight
def load_terrain_opt(path):
    if not path:
        return None
    need_file(path, "--terrain")
    bad = tr.validate_terrain(path)
    if bad:
        raise Refused("; ".join(bad))
    return tr.load_terrain(path)


def cmd_flight(a):
    need_file(a.flight, "flight")
    T = load_terrain_opt(a.terrain)
    try:
        F = fl.load_flight(a.flight, T)
    except ValueError as e:
        raise Refused(str(e))
    new_file(a.out)
    write_json(a.out, fl.samples_json(F))
    S = F["samples"]
    say(f"flight: {len(S)} samples at {F['fps']:g} fps ({S[-1, 0]:.1f} s, from {F['source']}) -> {a.out}")
    return 0


# ------------------------------------------------------------------------------------------------ kit
def cmd_kit(a):
    try:
        if a.kit_cmd == "add":
            rec = kitmod.add(a.kit, a.id, a.kind, a.lod0, a.height_m, a.source, a.licence, a.lod1, a.impostor,
                             a.interior, (a.tags or "").split(","))
            m = rec["measured"]
            say(f"kit add: {rec['id']} ({rec['kind']}, {m['tris']} triangles, {m['height_m']:g} m measured / "
                f"{rec['height_m']:g} m) -> {kitmod.asset_dir(a.kit, rec['id'])}")
            if abs(m["height_m"] - rec["height_m"]) > kitmod.HEIGHT_TOL * rec["height_m"]:
                print(f"env: WARN {rec['id']}: the GLB is {m['height_m']:g} m tall, not {rec['height_m']:g} m "
                      "(kit check will fail it)", file=sys.stderr)
            return 0
        if a.kit_cmd == "lod":
            rec, info = kitmod.lod(a.kit, a.id, a.ratio)
            say(f"kit lod: {a.id} {info['tris_lod0']} -> {info['tris_lod1']} triangles (cell {info['cell_m']} m) -> "
                f"{rec['lod']['lod1']}")
            return 0
        if a.kit_cmd == "check":
            err, warn = kitmod.check(a.kit)
            for w in warn:
                say(f"WARN {w}")
            for e in err:
                say(f"ERROR {e}")
            say(f"kit check: {len(kitmod.records(a.kit))} asset(s), {len(err)} error(s), {len(warn)} warning(s)")
            return FAILED if err else 0
        if a.kit_cmd == "index":
            data = kitmod.index(a.kit)
            say(f"kit index: {len(data['assets'])} asset(s) -> {os.path.join(a.kit, 'kit.json')}, KIT-INDEX.md")
            return 0
    except kitmod.KitError as e:
        raise Refused(str(e))
    return REFUSED


# ------------------------------------------------------------------------------------------------ scatter
def cmd_scatter(a):
    T = load_terrain_opt(a.terrain)
    R = None
    if a.regions:
        need_file(a.regions, "--regions")
        bad = tr.validate_region(a.regions, T["height"].shape)
        if bad:
            raise Refused("; ".join(bad))
        R = tr.load_region(a.regions)
    layout = read_json(need_file(a.layout, "--layout")) if a.layout else None
    need_file(a.kit, "--kit")
    try:
        kit, _ = kitmod.load_kit(a.kit)
        rules, rsha = sc.load_rules(need_file(a.rules, "--rules"))
    except (kitmod.KitError, sc.ScatterError, ValueError) as e:
        raise Refused(str(e))
    F = None
    if a.flight:
        try:
            F = fl.load_flight(need_file(a.flight, "--flight"), T)
        except ValueError as e:
            raise Refused(str(e))
    if not a.out.lower().endswith(".npz"):
        raise Refused(f"--out {a.out}: S_v<NN>.npz")
    new_file(a.out)
    new_file(os.path.splitext(a.out)[0] + ".json")
    if not 0 < a.near < a.mid < a.far:
        raise Refused("--near < --mid < --far (metres)")
    try:
        S = sc.scatter(T, kit, rules, a.seed, R, layout, F, a.near, a.mid, a.far)
    except sc.ScatterError as e:
        raise Refused(str(e))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    meta = {"tool": "tools/env/env.py scatter", "terrain": os.path.abspath(a.terrain), "kit": os.path.abspath(a.kit),
            "rules": os.path.abspath(a.rules), "rules_sha256": rsha, "seed": a.seed,
            "regions": os.path.abspath(a.regions) if a.regions else None,
            "flight": os.path.abspath(a.flight) if a.flight else None}
    sc.save(a.out, S, meta)
    info = S["_info"]
    say(f"scatter: {info['instances']} instances -> {a.out} + .json")
    for k, c in info["counts"].items():
        say(f"  {k}: {c['total']} (lod0 {c['lod0']}, lod1 {c['lod1']}, impostor {c['impostor']}, culled {c['culled']})")
    return 0


# ------------------------------------------------------------------------------------------------ corridor
def cmd_corridor(a):
    T = load_terrain_opt(a.terrain)
    try:
        F = fl.load_flight(need_file(a.flight, "--flight"), T)
    except ValueError as e:
        raise Refused(str(e))
    new_file(a.out)
    inst = None
    if a.scatter:
        S = sc.load(need_file(a.scatter, "--scatter"))
        inst = {"xyz": np.stack([S["x"], S["y"], S["z"]], 1), "lod": S["lod"]}
    holes = []
    if a.mesh:
        try:
            holes.append(fl.boundary_midpoints(glb.read(need_file(a.mesh, "--mesh"))))
        except glb.GlbError as e:
            raise Refused(str(e))
    if T.get("seen") is not None and np.any(T["seen"] == 0):
        X, Y = tr.cell_xy(T["height"].shape[0], T["size_m"])
        m = T["seen"] == 0
        holes.append(np.stack([X[m], Y[m], T["height"][m]], 1))
    holes = np.concatenate(holes) if holes else None
    rep = fl.corridor(F["samples"], F["fps"], T, inst, holes, a.near, a.clear, far=a.far)
    rep.update(tool="tools/env/env.py corridor", flight=os.path.abspath(a.flight), terrain=os.path.abspath(a.terrain),
               scatter=os.path.abspath(a.scatter) if a.scatter else None,
               mesh=os.path.abspath(a.mesh) if a.mesh else None)
    write_json(a.out, rep)
    for p in rep["problems"][:20]:
        say(f"  FAIL {p}")
    say(f"corridor: {rep['verdict']} ({rep['counts']['samples']} samples, near {a.near:g} m, clear {a.clear:g} m) -> "
        f"{a.out}")
    return 0 if rep["verdict"] == "PASS" else FAILED


# ------------------------------------------------------------------------------------------------ demo
def cmd_demo(a):
    import demo
    if os.path.exists(a.out) and (not os.path.isdir(a.out) or os.listdir(a.out)):
        raise Refused(f"{a.out} exists and is not empty")
    info = demo.build(a.out, a.seed, say=say)
    code = 0 if info["corridor"] == "PASS" else FAILED
    if a.blend:
        blend = os.path.join(a.out, "saban_v01.blend")
        argv = [sys.executable, BLENDER_CLI, "scatter", info["scatter"], "--kit", info["kit_json"], "--terrain",
                info["terrain"], "--out", blend, "--water"]
        say(f"  blender build\n      {show(argv)}")
        c = run_cmd(argv)
        if c:
            print(f"env: blender.py scatter exited {c}", file=sys.stderr)
            return c
    return code


# ------------------------------------------------------------------------------------------------ CLI
def parser():
    p = argparse.ArgumentParser(prog="env.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sp = p.add_subparsers(dest="cmd", required=True)
    q = sp.add_parser("plate-check", help="clean-plate check of an image meant for geometry")
    q.add_argument("image")
    q.add_argument("--json", default=None, help="also write the report here (must not exist)")
    q = sp.add_parser("pano", help="360 panorama by outpainting views with qwen-edit")
    q.add_argument("image")
    q.add_argument("--out", required=True, help="work folder (state, views, pano_v<NN>.png)")
    q.add_argument("--ledger", default=None, help="the episode's ledger.csv (env FILM_LEDGER)")
    q.add_argument("--fov", type=float, default=None, help="horizontal field of view of the source (degrees)")
    q.add_argument("--moge", default=None, help="<x.glb>.json of comfy.py run moge on the source (its fov_x_deg)")
    q.add_argument("--views", type=int, default=6, help="views around the horizon (default 6: 60 deg steps)")
    q.add_argument("--caps", action="store_true", help="also the zenith and the nadir")
    q.add_argument("--width", type=int, default=4096, help="equirect width (height = width / 2; default 4096)")
    q.add_argument("--view-px", type=int, default=1024, help="side of each square view (default 1024)")
    q.add_argument("--prompt-file", default=None, help="qwen-edit prompt (default: continue the scene seamlessly)")
    q.add_argument("--seed", type=int, default=1717)
    q.add_argument("--mesh", action="store_true", help="then comfy.py run moge-pano on the panorama")
    q.add_argument("--review", default=None, metavar="BUILD", help="pass-through to comfy.py")
    q.add_argument("--dry-run", action="store_true")
    q = sp.add_parser("mesh", help="cut a MoGe mesh: depth edges, sky, loose parts")
    q.add_argument("glb")
    q.add_argument("--out", required=True, help="<dir>/<name>_env_v<NN>.glb (must not exist)")
    q.add_argument("--edge", type=float, default=0.04, help="max/min vertex distance above 1 + edge cuts a face")
    q.add_argument("--keep-sky", action="store_true", help="keep the sky / far faces")
    q.add_argument("--far-pct", type=float, default=98.0, help="no mask: faces beyond this distance percentile are sky")
    q.add_argument("--min-part", type=float, default=0.01, help="drop loose parts under this share of the faces")
    q = sp.add_parser("fill", help="hole-fill loop: splat, qwen-edit, moge, align, merge")
    q.add_argument("glb")
    q.add_argument("--cams", required=True, help='{"cameras": [{"name", "pos", "target", "fov_x", "size"}]} (glTF axes)')
    q.add_argument("--out", required=True, help="work folder")
    q.add_argument("--ledger", default=None, help="the episode's ledger.csv (env FILM_LEDGER)")
    q.add_argument("--rounds", type=int, default=1)
    q.add_argument("--prompt-file", default=None)
    q.add_argument("--seed", type=int, default=1717)
    q.add_argument("--review", default=None, metavar="BUILD")
    q.add_argument("--dry-run", action="store_true")
    q = sp.add_parser("saban", help="the bare terrain of a sa ban from one image")
    q.add_argument("image")
    q.add_argument("--out", required=True, help="a new folder (saban_v<NN>)")
    q.add_argument("--kind", choices=("moge", "heightmap"), default="moge")
    q.add_argument("--glb", default=None, help="--kind moge: the GLB of an earlier comfy.py run moge")
    q.add_argument("--size-m", type=float, default=3000.0, help="side of the map in metres (default 3000)")
    q.add_argument("--grid", type=int, default=1024, help="heightfield cells per side (default 1024)")
    q.add_argument("--z-range", type=float, default=None, help="--kind heightmap: metres from black to white")
    q.add_argument("--regions", default=None, help="colour region map (tools/env/regions.json palette)")
    q.add_argument("--water-level", default=None, help="auto (from the river) | metres")
    q.add_argument("--ledger", default=None, help="the episode's ledger.csv (env FILM_LEDGER; for comfy.py run moge)")
    q.add_argument("--review", default=None, metavar="BUILD")
    q.add_argument("--dry-run", action="store_true")
    q = sp.add_parser("flight", help="a route or samples flight -> the samples form")
    q.add_argument("flight")
    q.add_argument("--out", required=True, help="samples.json (must not exist)")
    q.add_argument("--terrain", default=None, help="terrain.npz (needed by a route with segments)")
    q = sp.add_parser("kit", help="the asset kit: add, lod, check, index")
    ks = q.add_subparsers(dest="kit_cmd", required=True)
    k = ks.add_parser("add", help="copy an asset into the kit")
    k.add_argument("kit")
    k.add_argument("--id", required=True)
    k.add_argument("--kind", required=True, help=", ".join(kitmod.KINDS))
    k.add_argument("--lod0", required=True, help="the full-detail GLB (metres, glTF Y-up)")
    k.add_argument("--lod1", default=None, help="a light GLB (else env.py kit lod makes one)")
    k.add_argument("--impostor", default=None, help="a PNG card for far away")
    k.add_argument("--height-m", type=float, required=True, help="the real height (metres)")
    k.add_argument("--source", required=True, help=", ".join(kitmod.SOURCES) + " (cc0:<site>:<id>)")
    k.add_argument("--licence", required=True)
    k.add_argument("--interior", action="store_true", help="it has an interior (a house the camera flies through)")
    k.add_argument("--tags", default=None, help="comma list (flythrough, ...)")
    k = ks.add_parser("lod", help="LOD1 by vertex clustering (only when missing)")
    k.add_argument("kit")
    k.add_argument("--id", required=True)
    k.add_argument("--ratio", type=float, default=0.15, help="triangles of LOD1 / LOD0 (default 0.15)")
    k = ks.add_parser("check", help="LOD0 + LOD1, metre scale, source, licence, interior, variants")
    k.add_argument("kit")
    k = ks.add_parser("index", help="kit.json + KIT-INDEX.md")
    k.add_argument("kit")
    q = sp.add_parser("scatter", help="rule-based scatter (+ path LOD with --flight)")
    q.add_argument("--terrain", required=True)
    q.add_argument("--kit", required=True, help="kit.json")
    q.add_argument("--rules", required=True)
    q.add_argument("--out", required=True, help="S_v<NN>.npz (must not exist)")
    q.add_argument("--regions", default=None, help="region.npz")
    q.add_argument("--layout", default=None, help="layout.json (roads for road_dist_m)")
    q.add_argument("--flight", default=None, help="flight.json: LOD from the distance to the path")
    q.add_argument("--near", type=float, default=60.0)
    q.add_argument("--mid", type=float, default=400.0)
    q.add_argument("--far", type=float, default=2500.0)
    q.add_argument("--seed", type=int, default=1)
    q = sp.add_parser("corridor", help="the detail-corridor check of a flight")
    q.add_argument("--flight", required=True)
    q.add_argument("--terrain", required=True)
    q.add_argument("--scatter", default=None, help="S.npz of env.py scatter")
    q.add_argument("--mesh", default=None, help="a scene mesh (GLB in the terrain's glTF axes): its holes")
    q.add_argument("--near", type=float, default=60.0)
    q.add_argument("--clear", type=float, default=2.0, help="metres the camera stays above the ground")
    q.add_argument("--far", type=float, default=2500.0, help="culled instances beyond this are the matte's job")
    q.add_argument("--out", required=True, help="report.json (must not exist)")
    q = sp.add_parser("demo", help="a sample sa ban without GPU or downloads")
    q.add_argument("--out", required=True)
    q.add_argument("--seed", type=int, default=1)
    q.add_argument("--blend", action="store_true", help="also build the .blend (blender.py scatter; needs Blender)")
    return p


def _pathsafe():
    path = os.path.join(TOOLS, "pathsafe.py")
    if not os.path.isfile(path):
        return None
    sp = importlib.util.spec_from_file_location("film_pathsafe_env", path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def check_outputs(a):
    """#99: --out / --json (and the kit folder of `kit add|lod|index`) must not land on C: through a relative,
    drive-relative or system-drive path (tools/pathsafe.py). Refused before anything is written."""
    ps = _pathsafe()
    if ps is None:
        return
    targets = [("--out", getattr(a, "out", None)), ("--json", getattr(a, "json", None))]
    if a.cmd == "kit" and getattr(a, "kit_cmd", None) in ("add", "lod", "index"):
        targets.append(("kit", getattr(a, "kit", None)))
    for what, val in targets:
        why = ps.check_output(val, what=what) if val else None
        if why:
            raise Refused(why)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):        # a Windows pipe (cp1252) must not crash on Vietnamese text
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    a = parser().parse_args(argv)
    fn = {"plate-check": cmd_plate_check, "pano": cmd_pano, "mesh": cmd_mesh, "fill": cmd_fill, "saban": cmd_saban,
          "flight": cmd_flight, "kit": cmd_kit, "scatter": cmd_scatter, "corridor": cmd_corridor,
          "demo": cmd_demo}[a.cmd]
    try:
        check_outputs(a)
        return fn(a)
    except Refused as e:
        print(f"env: refused: {e}", file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    sys.exit(main())
