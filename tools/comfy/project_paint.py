#!/usr/bin/env python3
"""Texture a creature's full-detail mesh from many painted views (phôi là chính, issue #97): clay renders from planned
cameras -> Qwen-Image-Edit repaints each view after the approved concept -> the painted views are projected back and
baked into the UV atlas -> the texels no view saw are filled. The process of the owner's Phượng hoàng p1/p2 trials.

  python tools/comfy/project_paint.py plan <model.blend|.glb> --work <dir> [--mesh clean.glb]
                                       [--views default26|ring8|views.json] [--frame-regions regions.npz] [--lens 70]
                                       [--size 1664x928]
        cameras fitted to the mesh (numpy, tools/blender/projmath.py) -> <work>/views.json
  python tools/comfy/project_paint.py uv <model> --work <dir> [--margin 0.002]
        Blender (CPU, no render): Smart UV Project on the full-detail mesh -> <work>/<name>_uv.blend
  python tools/comfy/project_paint.py clay <model> --work <dir> [--samples 24] [--cpu]
        Blender, Cycles (GPU lock): one RGBA clay render per view -> <work>/clay/<view>.png
  python tools/comfy/project_paint.py paint <model> --work <dir> --ref concept.png --prompt-file F.txt
                                       [--prompt-head F] [--prompt-legs F] [--seed 1717] [--lightning 8]
                                       [--ref-mode vl|full] [--lora FILE[:S] ...] (--ledger L | --no-ledger)
                                       [--review BUILD] [--dry-run]
        one `comfy.py run qwen-edit` per view (the clay composited on white is image 1, the concept Picture 2),
        --keep-models on all but the last; existing outputs are skipped (resumable); stops at the first failure and
        frees ComfyUI's VRAM (`comfy.py free`); never retries -> <work>/views/<view>_s<seed>_v01.png
  python tools/comfy/project_paint.py check <model> --work <dir> [--seed 1717] [--erode 6] [--min-iou 0.85]
                                       [--keep-low]
        numpy/scipy: per view the silhouette IoU painted vs clay, extra/missing area, a soft mask ramp
        (<work>/masks/<view>.png), check.json (views under --min-iou are left out of the bake unless --keep-low),
        paint_sheet.png
  python tools/comfy/project_paint.py bake <model> --work <dir> [--seed 1717] [--size 8192] [--power 3]
                                       [--margin 24] [--thr 0.12] [--reach 28] [--cpu]
        Blender, Cycles EMIT bake (GPU lock unless --cpu): tex/albedo_raw.png, coverage_raw.png, island.png,
        bake_report.json (seams = disagreement of the views); then the fill (numpy/scipy): uncovered texels take the
        nearest covered one within --reach px, else the mean of their UV island -> tex/albedo.png + fill_report.json
  python tools/comfy/project_paint.py run <model> --work <dir> --ref ... --prompt-file ... --ledger L [...]
        plan, uv, clay, paint, check, bake in turn; a step whose outputs exist is skipped
  python tools/comfy/project_paint.py status <model> --work <dir> [--seed 1717]

The model is the clean GLB of blender.py mesh-clean or a .blend of it (the auto-rig .blend paints in its rest pose;
`plan` then needs --mesh <clean.glb>). Blender runs with cwd = --work; the GPU lock is tools/gpu_run.py's.
The ledger is written by comfy.py only (one row per view, comfy:qwen-edit, cost 0); FILM_AGENT + --no-ledger is refused.
Exit codes: 0 ok · 1 a step ran and failed (Blender, a comfy job) · 2 refused before anything ran.
Adapted from the owner's trial scripts phuong-hoang-p1/{p1_paint,p1_check,p1_fill}.py (projects/.../film3d-blender/,
the lab's own code).
"""
import argparse
import contextlib
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
COMFY = os.path.join(HERE, "comfy.py")
PAINTPROJ = os.path.join(TOOLS, "blender", "paintproj.py")
REVIEW_CLIENT = os.path.join(TOOLS, "review", "client.py")
FAILED, REFUSED = 1, 2
SIZE_RE = re.compile(r"\s*(\d+)\s*[xX]\s*(\d+)\s*")


class Refused(Exception):
    """Exit 2: nothing ran."""


class Failed(Exception):
    """Exit 1."""


def _load(name, path):
    sp = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def pm():
    return _load("film_pp_projmath", os.path.join(TOOLS, "blender", "projmath.py"))


def mcheck():
    return _load("film_pp_meshcheck", os.path.join(TOOLS, "blender", "meshcheck.py"))


def name_of(model):
    stem = os.path.splitext(os.path.basename(model))[0]
    return re.sub(r"_(clean|rig|uv)$", "", stem) or stem


def paths(a):
    w = os.path.abspath(a.work)
    n = name_of(a.model)
    return {"work": w, "name": n, "views": os.path.join(w, "views.json"), "uv": os.path.join(w, f"{n}_uv.blend"),
            "clay": os.path.join(w, "clay"), "clay_in": os.path.join(w, "clay_in"), "painted": os.path.join(w, "views"),
            "masks": os.path.join(w, "masks"), "check": os.path.join(w, "check.json"),
            "sheet": os.path.join(w, "paint_sheet.png"), "tex": os.path.join(w, "tex")}


def read_views(p):
    try:
        with open(p["views"], encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        raise Refused(f"{p['views']}: missing or unreadable (run the plan step first)")


def painted_path(p, view, seed):
    return os.path.join(p["painted"], f"{view}_s{seed}_v01.png")


# ------------------------------------------------------------------ Blender
def blender_exe():
    bl = _load("film_pp_blender", os.path.join(TOOLS, "blender", "blender.py"))
    path, why = bl.find()
    if not path:
        raise Failed(f"Blender not found: {why}")
    return path


def gpu():
    return _load("film_pp_gpu", os.path.join(TOOLS, "gpu_run.py"))


def run_blender(cmd, cwd, timeout=None):
    """Blender with cwd = the work folder; its film-blender: lines echoed. -> return code (Failed on a timeout)."""
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace")
    except OSError as e:
        raise Failed(f"cannot start Blender: {e}")
    tail = []
    try:
        for line in proc.stdout:
            line = line.rstrip("\n")
            tail = (tail + [line])[-30:]
            if line.startswith("film-blender: "):
                print(f"blender: {line[14:]}", flush=True)
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise Failed(f"Blender did not finish in {timeout} s (killed)")
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    if rc:
        raise Failed(f"Blender exited with {rc}:\n" + "\n".join(tail[-12:]))
    return rc


def blender_cmd(blend, mode, extra):
    head = [blender_exe(), "-b", "--factory-startup"] + ([blend] if blend else [])
    return head + ["--python-exit-code", "1", "-P", PAINTPROJ, "--", "--mode", mode] + extra


@contextlib.contextmanager
def gpu_turn(label, needed=True):
    if not needed:
        yield
        return
    g = gpu()
    agent = (os.environ.get("FILM_AGENT") or "").strip()
    try:
        with g.gpu_lock(g.clean_label(f"{agent + ': ' if agent else ''}{label}"), g.default_wait()):
            yield
    except g.GpuBusy as e:
        raise Refused(f"{e} (FILM_GPU_WAIT); nothing ran")


# ------------------------------------------------------------------ steps
def step_plan(a, p):
    P = pm()
    if os.path.exists(p["views"]):
        raise Refused(f"{p['views']} exists (nothing is overwritten; use a new --work)")
    mesh = a.mesh or (a.model if a.model.lower().endswith(".glb") else None)
    if not mesh:
        raise Refused("plan reads the mesh: give the clean GLB (--mesh <name>_clean.glb) for a .blend model")
    mc = mcheck()
    if not os.path.isfile(mesh):
        raise Refused(f"no such file: {mesh}")
    try:
        V, F, _ = mc.read_glb(mesh)
    except mc.GlbError as e:
        raise Refused(f"{mesh}: {e}")
    import numpy as np
    V = np.stack([V[:, 0], -V[:, 2], V[:, 1]], 1)            # glTF -> Blender axes
    m = SIZE_RE.fullmatch(a.size or "")
    if not m:
        raise Refused(f"--size {a.size!r}: WxH")
    size = (int(m.group(1)), int(m.group(2)))
    if a.views in P.PRESETS:
        specs = P.PRESETS[a.views]
    else:
        try:
            with open(a.views, encoding="utf-8") as f:
                specs = [(float(v["az"]), float(v["el"]), str(v.get("frame", "all"))) for v in json.load(f)]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Refused(f"--views {a.views}: default26, ring8 or a JSON list of {{az, el, frame}} ({e})")
    masks = None
    if a.frame_regions:
        try:
            z = np.load(a.frame_regions)
            names = [str(x) for x in z["names"]]
            rV = z["V"].astype(np.float64)
            from scipy.spatial import cKDTree
            idx = cKDTree(rV).query(V)[1]
            masks = {n: z["label"][idx] == i for i, n in enumerate(names)}
        except (OSError, ValueError, KeyError) as e:
            raise Refused(f"--frame-regions {a.frame_regions}: not a regions.npz ({e})")
    try:
        views = P.plan_views(V, specs, a.lens, size, masks)
    except ValueError as e:
        raise Refused(str(e))
    os.makedirs(p["work"], exist_ok=True)
    write_json(p["views"], views)
    print(f"plan: {len(views)} views ({a.views}) · lens {a.lens:g} · {size[0]}x{size[1]} -> {p['views']}")
    return 0


def step_uv(a, p):
    if os.path.exists(p["uv"]):
        raise Refused(f"{p['uv']} exists (nothing is overwritten)")
    if not os.path.isfile(a.model):
        raise Refused(f"no such file: {a.model}")
    blend = os.path.abspath(a.model) if a.model.lower().endswith(".blend") else None
    cmd = blender_cmd(blend, "uv", ["--model", os.path.abspath(a.model), "--work", p["work"], "--name", p["name"],
                                    "--margin", f"{a.margin:g}"])
    if a.dry_run:
        print(show(cmd))
        return 0
    os.makedirs(p["work"], exist_ok=True)
    run_blender(cmd, p["work"], a.timeout)              # CPU only: no GPU lock
    return 0


def step_clay(a, p):
    views = read_views(p)
    if not os.path.isfile(p["uv"]):
        raise Refused(f"{p['uv']} missing (run the uv step first)")
    todo = [v for v in views if not os.path.exists(os.path.join(p["clay"], f"{v}.png"))]
    if not todo:
        print("clay: every view is rendered")
        return 0
    cmd = blender_cmd(p["uv"], "clay", ["--work", p["work"], "--views", p["views"], "--samples", str(a.samples),
                                         "--only", ",".join(todo)] + (["--cpu"] if a.cpu else []))
    if a.dry_run:
        print(show(cmd))
        return 0
    with gpu_turn(f"project_paint clay {p['name']}", not a.cpu):
        run_blender(cmd, p["work"], a.timeout)
    return 0


def ledger_flags(a):
    ledger = a.ledger or os.environ.get("FILM_LEDGER")
    agent = (os.environ.get("FILM_AGENT") or "").strip()
    if a.no_ledger and agent:
        raise Refused(f"--no-ledger is for ad-hoc tests in the main session (FILM_AGENT={agent} is set)")
    if a.no_ledger and ledger:
        raise Refused("--no-ledger and --ledger together: pick one")
    if not ledger and not a.no_ledger:
        raise Refused("paint needs --ledger (or FILM_LEDGER): every view is a comfy job logged at cost 0")
    return ["--no-ledger"] if a.no_ledger else ["--ledger", ledger]


def prompt_for(a, frame):
    f = {"head": a.prompt_head, "legs": a.prompt_legs}.get(frame) or a.prompt_file
    return f


def step_paint(a, p):
    views = read_views(p)
    if not a.ref or not os.path.isfile(a.ref):
        raise Refused(f"--ref {a.ref}: the approved concept image is required")
    for f in (a.prompt_file, a.prompt_head, a.prompt_legs):
        if f and not os.path.isfile(f):
            raise Refused(f"no such prompt file: {f}")
    if not a.prompt_file:
        raise Refused("--prompt-file F.txt is required (what to paint; keep the exact shape, white background)")
    led = ledger_flags(a)
    missing = [v for v in views if not os.path.isfile(os.path.join(p["clay"], f"{v}.png"))]
    if missing:
        raise Refused(f"{len(missing)} clay render(s) missing ({missing[0]}, ...): run the clay step first")
    todo = [v for v in views if not os.path.exists(painted_path(p, v, a.seed))]
    print(f"paint: {len(views) - len(todo)} of {len(views)} views already painted, {len(todo)} to go")
    if not todo:
        return 0
    from PIL import Image
    kept = False
    for i, v in enumerate(todo):
        inp = os.path.join(p["clay_in"], f"{v}.png")
        if not a.dry_run and not os.path.exists(inp):
            os.makedirs(p["clay_in"], exist_ok=True)
            with Image.open(os.path.join(p["clay"], f"{v}.png")) as im0:
                im = im0.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[3])
                bg.save(inp)
        last = i == len(todo) - 1
        cmd = [sys.executable, COMFY, "run", "qwen-edit", "--image", inp, "--ref", os.path.abspath(a.ref),
               "--ref-mode", a.ref_mode, "--prompt-file", os.path.abspath(prompt_for(a, views[v].get("frame"))),
               "--lightning", a.lightning, "--seed", str(a.seed), "--out", painted_path(p, v, a.seed)] + led
        for x in a.lora or []:
            cmd += ["--lora", x]
        if not last:
            cmd.append("--keep-models")
        if a.review:
            cmd += ["--review", a.review]
        print(f"paint {i + 1}/{len(todo)} {v}", flush=True)
        if a.dry_run:
            print(show(cmd))
            continue
        os.makedirs(p["painted"], exist_ok=True)
        rc = subprocess.run(cmd).returncode
        if rc != 0:
            if kept and not a.dry_run:
                subprocess.run([sys.executable, COMFY, "free"])
            print(f"paint: {v} failed (exit {rc}); stopped here, nothing retried (run again to resume)",
                  file=sys.stderr)
            return REFUSED if rc == REFUSED and i == 0 else FAILED
        kept = not last
    return 0


def silhouettes(clay_png, painted_png, erode):
    """(clay alpha mask, painted subject mask, ramp mask 0..1, stats) of one view."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage as ndi
    with Image.open(clay_png) as im:
        A = np.asarray(im.convert("RGBA"))[..., 3] > 128
    with Image.open(painted_png) as im:
        im = im.convert("RGB")
        if im.size != (A.shape[1], A.shape[0]):
            im = im.resize((A.shape[1], A.shape[0]), Image.LANCZOS)
        rgb = np.asarray(im).astype(int)
    M = (255 - rgb).max(2) > 28
    M = ndi.binary_fill_holes(ndi.binary_closing(M, iterations=2))
    M = ndi.binary_opening(M, iterations=1)
    iou = float((A & M).sum() / max(1, (A | M).sum()))
    extra = float((M & ~A).sum() / max(1, A.sum()))
    miss = float((A & ~M).sum() / max(1, A.sum()))
    dist = ndi.distance_transform_edt(A & M)
    ramp = np.clip((dist - erode) / 14.0, 0, 1)
    return A, M, ramp, {"iou": round(iou, 4), "extra": round(extra, 4), "missing": round(miss, 4),
                        "valid_px": int((ramp > 0).sum())}


def step_check(a, p):
    import numpy as np
    from PIL import Image
    views = read_views(p)
    if os.path.exists(p["check"]):
        raise Refused(f"{p['check']} exists (nothing is overwritten; delete it by hand to check again)")
    done = [v for v in views if os.path.isfile(painted_path(p, v, a.seed))]
    if not done:
        raise Refused("no painted view yet (run the paint step first)")
    os.makedirs(p["masks"], exist_ok=True)
    rep, tiles = {}, []
    for v in done:
        A, M, ramp, st = silhouettes(os.path.join(p["clay"], f"{v}.png"), painted_path(p, v, a.seed), a.erode)
        mp = os.path.join(p["masks"], f"{v}.png")
        if not os.path.exists(mp):
            Image.fromarray((ramp * 255).astype(np.uint8)).save(mp)
        rep[v] = st
        tiles.append((f"{v} IoU {st['iou']:.2f}", painted_path(p, v, a.seed)))
        print(f"{v:22s} IoU {st['iou']:.3f}  extra {st['extra']:.3f}  missing {st['missing']:.3f}")
    low = sorted(v for v, st in rep.items() if st["iou"] < a.min_iou)
    use = [v for v in done if a.keep_low or v not in low]
    data = {"tool": "tools/comfy/project_paint.py check", "seed": a.seed, "erode": a.erode, "min_iou": a.min_iou,
            "views": rep, "low": low, "use": use,
            "mean_iou": round(float(np.mean([r["iou"] for r in rep.values()])), 4),
            "missing_views": [v for v in views if v not in rep]}
    write_json(p["check"], data)
    mcheck().compare_sheet(p["sheet"], tiles, title=f"{p['name']}: {len(done)} painted views, mean IoU "
                                                    f"{data['mean_iou']:.3f}, {len(low)} under {a.min_iou:g}")
    if low:
        print(f"WARNING: {len(low)} view(s) under IoU {a.min_iou:g}: {', '.join(low)} "
              + ("(kept: --keep-low)" if a.keep_low else "(left out of the bake; repaint or --keep-low)"))
    print(f"check: mean IoU {data['mean_iou']:.3f}, {len(use)} view(s) for the bake -> {p['check']}, {p['sheet']}")
    publish(a, p, f"{p['name']} paint check", [("paint sheet", p["sheet"])])
    return 0


def fill(tex, thr=0.12, reach=28):
    """Uncovered texels (coverage <= thr inside a UV island) take the nearest covered texel within reach px, else the
    mean colour of their island. -> report dict; writes tex/albedo.png + tex/fill_report.json."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage as ndi
    Image.MAX_IMAGE_PIXELS = None
    out = os.path.join(tex, "albedo.png")
    if os.path.exists(out):
        raise Refused(f"{out} exists (nothing is overwritten)")
    with Image.open(os.path.join(tex, "albedo_raw.png")) as im:
        alb = np.asarray(im.convert("RGB")).copy()
    with Image.open(os.path.join(tex, "coverage_raw.png")) as im:
        cov = np.asarray(im.convert("L")) / 255.0
    with Image.open(os.path.join(tex, "island.png")) as im:
        isl = np.asarray(im.convert("L")) > 128
    valid = (cov > thr) & isl
    holes = isl & ~valid
    res = alb.copy()
    near = np.zeros_like(holes)
    if valid.any():
        dist, (iy, ix) = ndi.distance_transform_edt(~valid, return_indices=True)
        near = holes & (dist <= reach)
        res[near] = alb[iy[near], ix[near]]
    rest = holes & ~near
    lab, n = ndi.label(isl)
    by_mean = 0
    gmean = alb[valid].mean(0) if valid.any() else np.array([128, 128, 128])
    for k in np.unique(lab[rest]) if rest.any() else []:
        m = lab == k
        src = valid & m
        res[rest & m] = (alb[src].mean(0) if src.any() else gmean).astype(np.uint8)
        by_mean += int((rest & m).sum())
    Image.fromarray(res).save(out)
    n_isl = max(1, int(isl.sum()))
    rep = {"tool": "tools/comfy/project_paint.py fill", "thr": thr, "reach": reach, "islands": int(n),
           "covered_pct": round(100 * float(valid.sum()) / n_isl, 2),
           "holes_pct_of_island": round(100 * float(holes.sum()) / n_isl, 2),
           "filled_nearest_pct": round(100 * float(near.sum()) / n_isl, 2),
           "filled_island_mean_pct": round(100 * by_mean / n_isl, 2)}
    write_json(os.path.join(tex, "fill_report.json"), rep)
    return rep


def step_bake(a, p):
    if not os.path.isfile(p["uv"]):
        raise Refused(f"{p['uv']} missing (run the uv step first)")
    try:
        with open(p["check"], encoding="utf-8") as f:
            chk = json.load(f)
    except (OSError, ValueError):
        raise Refused(f"{p['check']} missing (run the check step first)")
    if chk.get("seed") != a.seed:
        raise Refused(f"check.json was made for seed {chk.get('seed')}, not --seed {a.seed}")
    use = chk.get("use") or []
    if not use:
        raise Refused("check.json lists no view for the bake (every view under --min-iou?)")
    raw = os.path.join(p["tex"], "albedo_raw.png")
    if not os.path.exists(raw):
        cmd = blender_cmd(p["uv"], "bake", ["--work", p["work"], "--views", p["views"], "--use", ",".join(use),
                                             "--seed", str(a.seed), "--size", str(a.tex_size),
                                             "--power", f"{a.power:g}", "--margin", str(a.bake_margin)]
                          + (["--cpu"] if a.cpu else []))
        if a.dry_run:
            print(show(cmd))
            print(f"then (CPU): fill --thr {a.thr:g} --reach {a.reach} -> {os.path.join(p['tex'], 'albedo.png')}")
            return 0
        with gpu_turn(f"project_paint bake {p['name']}", not a.cpu):
            run_blender(cmd, p["work"], a.timeout)
    elif a.dry_run:
        print(f"bake done; then (CPU): fill -> {os.path.join(p['tex'], 'albedo.png')}")
        return 0
    rep = fill(p["tex"], a.thr, a.reach)
    print(f"fill: covered {rep['covered_pct']}% of the islands, {rep['filled_nearest_pct']}% nearest, "
          f"{rep['filled_island_mean_pct']}% island mean -> {os.path.join(p['tex'], 'albedo.png')}")
    publish(a, p, f"{p['name']} albedo", [("albedo", os.path.join(p["tex"], "albedo.png"))])
    return 0


def step_status(a, p):
    views = {}
    with contextlib.suppress(Refused):
        views = read_views(p)
    rows = [("views.json", os.path.exists(p["views"]), f"{len(views)} views"),
            (os.path.basename(p["uv"]), os.path.exists(p["uv"]), ""),
            ("clay/", bool(views) and all(os.path.isfile(os.path.join(p["clay"], f"{v}.png")) for v in views),
             f"{sum(os.path.isfile(os.path.join(p['clay'], f'{v}.png')) for v in views)}/{len(views)}"),
            ("views/ (painted)", bool(views) and all(os.path.isfile(painted_path(p, v, a.seed)) for v in views),
             f"{sum(os.path.isfile(painted_path(p, v, a.seed)) for v in views)}/{len(views)} (seed {a.seed})"),
            ("check.json", os.path.exists(p["check"]), ""),
            ("tex/albedo_raw.png", os.path.exists(os.path.join(p["tex"], "albedo_raw.png")), ""),
            ("tex/albedo.png", os.path.exists(os.path.join(p["tex"], "albedo.png")), "")]
    for what, ok, note in rows:
        print(f"{'done' if ok else 'todo':5} {what:24} {note}")
    return 0


def step_run(a, p):
    for name, fn, done in (("plan", step_plan, lambda: os.path.exists(p["views"])),
                           ("uv", step_uv, lambda: os.path.exists(p["uv"])),
                           ("clay", step_clay, None), ("paint", step_paint, None),
                           ("check", step_check, lambda: os.path.exists(p["check"])),
                           ("bake", step_bake, lambda: os.path.exists(os.path.join(p["tex"], "albedo.png")))):
        if done and done():
            print(f"run: {name} done, skipped")
            continue
        print(f"run: {name}", flush=True)
        rc = fn(a, p)
        if rc:
            return rc
        if a.dry_run and name in ("plan", "uv", "clay"):
            print(f"run: dry-run stops after {name} (the next steps need its files)")
            return 0
    return 0


# ------------------------------------------------------------------ helpers
def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def show(cmd):
    return " ".join(f'"{c}"' if " " in c else c for c in cmd)


def publish(a, p, msg, images):
    """The sheet/albedo as a review build (--review BUILD or FILM_REVIEW_BUILD); offline-safe, never raises."""
    bid = (getattr(a, "review", None) or os.environ.get("FILM_REVIEW_BUILD") or "").strip()
    if not bid or getattr(a, "dry_run", False):
        return
    try:
        mod = _load("film_pp_review", REVIEW_CLIENT)
        hook = mod.job_hook(bid, "blender", "render", tags={"engine": "blender", "kind": "model",
                                                             "subject": p["name"]})
        hook.start(msg)
        hook.finish([{"label": lab, "image": path, "engine": "project_paint"} for lab, path in images
                     if os.path.isfile(path)])
    except Exception as e:
        print(f"project_paint: review publishing off ({type(e).__name__}: {e})", file=sys.stderr)


STEPS = {"plan": step_plan, "uv": step_uv, "clay": step_clay, "paint": step_paint, "check": step_check,
         "bake": step_bake, "run": step_run, "status": step_status}


def parser():
    ap = argparse.ArgumentParser(prog="project_paint.py", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("step", choices=list(STEPS))
    ap.add_argument("model", help="the clean GLB (mesh-clean) or a .blend of it")
    ap.add_argument("--work", required=True, help="the paint folder (views.json, clay/, views/, masks/, tex/)")
    ap.add_argument("--mesh", default=None, help="plan: the clean GLB when the model is a .blend")
    ap.add_argument("--views", default="default26", help="plan: default26 | ring8 | views.json [{az, el, frame}]")
    ap.add_argument("--frame-regions", default=None, help="plan: regions.npz (frames named after regions)")
    ap.add_argument("--lens", type=float, default=70.0, help="plan: focal length mm (default 70)")
    ap.add_argument("--size", default="1664x928", help="plan: view size WxH (default 1664x928)")
    ap.add_argument("--margin", type=float, default=0.002, help="uv: island margin (default 0.002)")
    ap.add_argument("--samples", type=int, default=24, help="clay: Cycles samples (default 24)")
    ap.add_argument("--cpu", action="store_true", help="clay/bake: Cycles on the CPU (no GPU lock; slow)")
    ap.add_argument("--ref", default=None, help="paint: the approved concept (Picture 2)")
    ap.add_argument("--prompt-file", default=None, help="paint: UTF-8 prompt for the views")
    ap.add_argument("--prompt-head", default=None, help="paint: prompt for the head close-ups")
    ap.add_argument("--prompt-legs", default=None, help="paint: prompt for the leg close-ups")
    ap.add_argument("--seed", type=int, default=1717, help="paint/check/bake: one seed for every view (default 1717)")
    ap.add_argument("--lightning", choices=["4", "8"], default="8", help="paint: Lightning LoRA (default 8)")
    ap.add_argument("--ref-mode", choices=["vl", "full"], default="vl", help="paint: --ref-mode of qwen-edit (vl)")
    ap.add_argument("--lora", action="append", default=None, metavar="FILE[:S]", help="paint: comfy.py --lora")
    ap.add_argument("--ledger", default=None, help="paint: the episode's ledger.csv (env FILM_LEDGER)")
    ap.add_argument("--no-ledger", action="store_true", help="paint: ad-hoc test (main session only)")
    ap.add_argument("--erode", type=int, default=6, help="check: px of the silhouette edge left out (default 6)")
    ap.add_argument("--min-iou", type=float, default=0.85, help="check: views under it are left out (0.85)")
    ap.add_argument("--keep-low", action="store_true", help="check: keep the views under --min-iou")
    ap.add_argument("--tex-size", type=int, default=8192, help="bake: atlas size (default 8192)")
    ap.add_argument("--power", type=float, default=3.0, help="bake: blend power of the view weights (default 3)")
    ap.add_argument("--bake-margin", type=int, default=24, help="bake: px bleed (default 24)")
    ap.add_argument("--thr", type=float, default=0.12, help="fill: coverage threshold (default 0.12)")
    ap.add_argument("--reach", type=int, default=28, help="fill: px to the nearest covered texel (default 28)")
    ap.add_argument("--timeout", type=float, default=None, help="kill Blender after S seconds")
    ap.add_argument("--review", default=None, metavar="BUILD", help="publish the sheet/albedo (and the comfy jobs)")
    ap.add_argument("--dry-run", action="store_true", help="print the commands, run nothing")
    return ap


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    a = parser().parse_args(argv)
    p = paths(a)
    try:
        return STEPS[a.step](a, p) or 0
    except Refused as e:
        print(f"project_paint: refused: {e}", file=sys.stderr)
        return REFUSED
    except Failed as e:
        print(f"project_paint: {e}", file=sys.stderr)
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
