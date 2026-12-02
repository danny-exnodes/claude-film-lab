"""`comfy.py run pixal3d` / `run pixal3d-mv` (meta "module": "pixal3d"), loaded by tools/comfy/comfy.py on use.

  python tools/comfy/comfy.py run pixal3d --image <front on white>.png [--views LEFT,BACK,RIGHT]
                     --out <asset>_raw_v<NN>.glb [--fov DEG] [--steps 20] [--cfg 7.5] [--seed N]
                     [--voxel-res 1024|1536] [--faces 200000] [--texture-size 1024|2048|4096] [--allow-bg]
                     (--ledger L.csv | --no-ledger) [--dry-run] [--review BUILD] [--keep-models]

Pixal3D (TencentARC, MIT; the Comfy-Org int8 build, ComfyUI core nodes) is TRELLIS.2 with pixel-aligned conditioning:
the DINOv3 features of the image (upsampled by NAF) are back-projected into the voxel grid through a camera, so the
mesh follows the picture more closely than TRELLIS.2's global image tokens (docs/MODELS.md). The graph is trellis2's
(structure -> shape -> upsample -> texture, decimate, smooth, unwrap, bake) with Pixal3DConditioning and the Pixal3D
weights; the two TRELLIS.2 VAEs are shared (same files).
One image (`pixal3d`): the input is checked, cropped and given an alpha from the white background as for trellis2;
ImageCropToMask pads it by 1.1 (the subject spans 1/1.1 of the frame, the model's rig). The camera's horizontal FOV
comes from MoGe-3 on that crop (MoGeGeometryToFOV, the template's way; written to the sidecar), or --fov DEG (a
render whose lens is known: then MoGe is not loaded).
Several views (`--views`, or `run pixal3d-mv`): --image is the FRONT, --views the LEFT,BACK,RIGHT views (in that order,
an empty slot or '_' skips one: ',back.png'; at least one), 90 degrees apart at the same height, each whole on plain
white, or an RGBA cut-out (a PNG with transparency: its alpha is the mask, no 235 threshold; #195: a white-furred
subject, views cut from a dark sheet by tools/comfy/sheet_split.py --rgba). They are framed here
at ONE common scale (the largest subject extent of all views x 1.1, each view centred on its subject; the template's
per-view ImageCropToMask would scale a long body differently in front and side views), composited on black (the
node's input), 1024 px, then Pixal3DMultiViewConditioning with --fov (default 20 degrees: near-orthographic rig
renders, most multi-view generators).
Output: <out>.glb (written atomically, never replaced) + <out>.glb.json (seed, settings, fov (estimated or given),
inputs and their background checks, mesh counts, textures, graph, GPU seconds, licence, next step). Ledger: kind
image, model comfy:pixal3d | comfy:pixal3d-mv, size 1024x1024, cost 0. GPU lock, POST /free, --review, exit codes:
as every `comfy.py run`.
Next: python tools/blender/blender.py mesh-check <out>.glb --concept <front>.png
"""
import importlib.util, math, os, secrets, shutil, sys, tempfile, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
VIEW_ORDER = ("left", "back", "right")
SKIP = ("", "_", "-")          # a skipped view ('-' only as --views=-,b.png: argparse reads a leading '-' as a flag)


def _load(stem):
    sp = importlib.util.spec_from_file_location(f"film_comfy_{stem}", os.path.join(HERE, f"{stem}.py"))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def parse_views(text):
    """'L,B,R' (an empty slot or '_' skips one) -> {'left': path, ...} of the given views; ValueError when malformed."""
    parts = [p.strip() for p in str(text).split(",")]
    if not 1 <= len(parts) <= 3:
        raise ValueError(f"--views takes 1-3 comma-separated files in the order {','.join(VIEW_ORDER)} "
                         f"(an empty slot or '_' skips one), got {len(parts)}")
    out = {name: p for name, p in zip(VIEW_ORDER, parts) if p not in SKIP}
    if not out:
        raise ValueError("--views: every view is skipped: give at least one of left, back, right")
    return out


ALPHA_CUT = 128             # an RGBA view: alpha >= this is the subject (bounding box, checks)


def read_view(path):
    """(rgb uint8 HxWx3, alpha uint8 HxW or None) of a view. The alpha is returned only when the file has one that
    is used (some pixel below 255): a cut-out PNG (#195); an opaque RGBA file is a white-background view."""
    import numpy as np
    from PIL import Image, ImageOps
    with Image.open(path) as im0:
        im = ImageOps.exif_transpose(im0)
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            arr = np.asarray(im.convert("RGBA"))
            if (arr[..., 3] < 255).any():
                return arr[..., :3].copy(), arr[..., 3].copy()
            return arr[..., :3].copy(), None
        return np.asarray(im.convert("RGB")).copy(), None


def mask_box(fg):
    """(x0, y0, x1, y1) of a boolean subject mask (rows/cols with >= 8 px, else any), or None."""
    import numpy as np
    xs, ys = np.nonzero(fg.sum(0) >= 8)[0], np.nonzero(fg.sum(1) >= 8)[0]
    if not len(xs) or not len(ys):
        xs, ys = np.nonzero(fg.any(0))[0], np.nonzero(fg.any(1))[0]
    if not len(xs) or not len(ys):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def fg_box(rgb, white):
    """(x0, y0, x1, y1) of the non-white subject of an RGB array (rows/cols with >= 8 px, else any), or None."""
    return mask_box((rgb < white).any(axis=2))


def alpha_bg_check(alpha, border=0.02, need=0.98):
    """mesh3d.bg_check for a cut-out: `need` of a `border` frame must be transparent (the subject whole, nothing
    left of the old background). Same keys ("white_share" = the transparent share of the frame) + mask "alpha"."""
    import numpy as np
    fg = alpha >= ALPHA_CUT
    h, w = fg.shape
    b = max(2, int(round(min(w, h) * border)))
    frame = np.concatenate([fg[:b].ravel(), fg[-b:].ravel(), fg[b:-b, :b].ravel(), fg[b:-b, -b:].ravel()])
    share = 1.0 - float(frame.mean()) if frame.size else 0.0
    return {"ok": bool(share >= need and fg.any()), "white_share": round(share, 4), "border_px": b,
            "foreground": round(float(fg.mean()), 4), "size": [w, h], "empty": not bool(fg.any()), "mask": "alpha"}


def frame_views(paths, dsts, size=1024, pad=1.1, white=235, feather=1.5):
    """Frame several views of one subject at ONE scale: a square of side pad x (largest subject extent of all views)
    centred on each view's subject, the subject composited on black, Lanczos to `size`. The mask of a view is its
    alpha channel when the file is a cut-out (RGBA with transparency, #195: a white-furred subject, a view cut from
    a dark sheet), else everything that is not near-white (`white`, feathered).
    -> [{bbox, side, opaque_share, mask: "alpha"|"white"}] per view."""
    import numpy as np
    from PIL import Image
    from scipy.ndimage import gaussian_filter
    rgbs, alphas, boxes = [], [], []
    for p in paths:
        rgb, alpha = read_view(p)
        box = mask_box(alpha >= ALPHA_CUT) if alpha is not None else fg_box(rgb, white)
        if box is None:
            raise ValueError(f"{p}: no subject found (the whole image is "
                             f"{'transparent' if alpha is not None else 'near-white'})")
        rgbs.append(rgb)
        alphas.append(alpha)
        boxes.append(box)
    side = int(math.ceil(pad * max(max(x1 - x0, y1 - y0) for x0, y0, x1, y1 in boxes)))
    info = []
    for rgb, alpha, box, dst in zip(rgbs, alphas, boxes, dsts):
        x0, y0, x1, y1 = box
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        h, w = rgb.shape[:2]
        canvas = np.full((side, side, 3), 255, np.uint8)
        sx0, sy0 = cx - side // 2, cy - side // 2
        ax0, ay0, ax1, ay1 = max(0, sx0), max(0, sy0), min(w, sx0 + side), min(h, sy0 + side)
        canvas[ay0 - sy0:ay1 - sy0, ax0 - sx0:ax1 - sx0] = rgb[ay0:ay1, ax0:ax1]
        if alpha is not None:
            a = np.zeros((side, side), np.float32)
            a[ay0 - sy0:ay1 - sy0, ax0 - sx0:ax1 - sx0] = alpha[ay0:ay1, ax0:ax1].astype(np.float32) / 255.0
            fg = a >= ALPHA_CUT / 255.0
        else:
            fg = (canvas < white).any(axis=2).astype(np.float32)
            a = np.maximum(np.clip(gaussian_filter(fg, feather) * 1.5, 0, 1), fg) if feather else fg
        comp = np.round(canvas.astype(np.float32) * a[..., None]).astype(np.uint8)
        Image.fromarray(comp, "RGB").resize((size, size), Image.LANCZOS).save(dst, "PNG")
        info.append({"bbox": list(box), "side": side, "opaque_share": round(float(fg.mean()), 4),
                     "mask": "alpha" if alpha is not None else "white"})
    return info


def check_image(c, path, inp, allow_bg, what, mv=False):
    if not (os.path.isfile(path) and os.access(path, os.R_OK)):
        c.refuse(f"no such file: {path}")
    if c.image_size(path) is None:
        c.refuse(f"not a PNG/JPEG/WEBP image (or unreadable): {path}")
    try:
        alpha = read_view(path)[1] if mv else None
        if alpha is not None:               # a cut-out (#195): its alpha is the mask, the colours are not judged
            bg = alpha_bg_check(alpha, inp["border"], inp["border_white"])
        else:
            bg = c.mesh3d().bg_check(path, inp["white"], inp["border"], inp["border_white"])
    except ImportError:
        c.refuse("Pillow and numpy are needed to check the input image (pip install Pillow numpy)")
    except Exception as e:
        c.refuse(f"cannot read {path} ({type(e).__name__}: {e})")
    cut = bg.get("mask") == "alpha"
    if bg["empty"]:
        c.refuse(f"{path}: no subject found (the whole image is {'transparent' if cut else 'near-white'})")
    if not bg["ok"] and not allow_bg:
        if cut:
            c.refuse(f"{path} ({what}): the cut-out touches the edge or its background is not transparent "
                     f"({bg['white_share']:.1%} of a {bg['border_px']} px border is transparent, "
                     f"{inp['border_white']:.0%} needed): Pixal3D takes the alpha of an RGBA view as its mask; "
                     "--allow-bg to send it anyway")
        c.refuse(f"{path} ({what}): the background is not plain white or the subject touches the edge "
                 f"({bg['white_share']:.1%} of a {bg['border_px']} px border is white, {inp['border_white']:.0%} "
                 "needed): Pixal3D gets its mask from the white background here (or, with --views, from the alpha "
                 "of an RGBA cut-out); --allow-bg to send it anyway")
    if not bg["ok"]:
        c.warn(f"--allow-bg: {path} has a non-{'transparent' if cut else 'white'} border "
               f"({bg['white_share']:.1%} {'transparent' if cut else 'white'}): expect a worse mesh")
    return bg


def plan(c, a, meta, wid, geo):
    other = geo.generic_flags(a, allowed=("--steps", "--cfg", "--seed"))
    if other:
        c.refuse(f"{wid} makes a textured mesh from images: {', '.join(other)} belong to the other workflows (its "
                 "inputs: --image, --views, --fov, --steps, --cfg, --seed, --voxel-res, --faces, --texture-size, "
                 "--allow-bg)")
    if not a.image:
        c.refuse(f"{wid} needs --image: one clean image of the subject (the front with --views), whole, on plain white")
    views = {}
    if a.views is not None:
        try:
            views = parse_views(a.views)
        except ValueError as e:
            c.refuse(str(e))
    if wid == "pixal3d-mv" and not views:
        c.refuse("pixal3d-mv needs --views LEFT,BACK,RIGHT (1-3, '_' skips one) beside --image (the front); one "
                 "image: run pixal3d")
    if not a.out.lower().endswith(".glb"):
        c.refuse(f"--out {a.out}: {wid} saves a GLB: name it <asset>_raw_v<NN>.glb")
    c.ark.guard_output(a.out)
    if os.path.exists(a.out + ".json"):
        c.refuse(f"sidecar exists: {a.out}.json (versions only go up)")
    d = meta["defaults"]
    p = {"steps": a.steps if a.steps is not None else d["steps"], "cfg": float(a.cfg if a.cfg is not None else d["cfg"]),
         "voxel_res": a.voxel_res if a.voxel_res is not None else d["voxel_res"],
         "faces": a.faces if a.faces is not None else d["faces"],
         "texture_size": a.texture_size if a.texture_size is not None else d["texture_size"],
         "seed": a.seed if a.seed is not None else secrets.randbelow(2**32), "views": views}
    if not 1 <= p["steps"] <= 100:
        c.refuse("--steps must be 1..100")
    if not 0 < p["cfg"] <= 30:
        c.refuse("--cfg must be > 0 and <= 30")
    if p["voxel_res"] not in meta["voxel_res"]:
        c.refuse(f"--voxel-res {p['voxel_res']}: {wid} knows {' | '.join(map(str, meta['voxel_res']))}")
    if p["texture_size"] not in meta["texture_size"]:
        c.refuse(f"--texture-size {p['texture_size']}: {wid} knows {' | '.join(map(str, meta['texture_size']))}")
    if not 1000 <= p["faces"] <= 5_000_000:
        c.refuse("--faces must be 1000..5000000")
    if not 0 <= p["seed"] <= 0xFFFFFFFFFFFFFFFF:
        c.refuse("--seed must be 0..2^64-1")
    f = meta["fov"]
    if a.fov is not None and not f["min"] <= a.fov <= f["max"]:
        c.refuse(f"--fov {a.fov:g}: {f['min']:g}..{f['max']:g} degrees (horizontal)")
    p["fov"] = a.fov if a.fov is not None else f["default"]          # "moge" = estimated (one image only)
    inp = meta["input"]
    p["bg"] = check_image(c, a.image, inp, a.allow_bg, "front" if views else "input", mv=bool(views))
    p["view_bg"] = {name: check_image(c, path, inp, a.allow_bg, name, mv=True) for name, path in views.items()}
    # #193; a cut-out front (#195) has no white page to measure the subject against: no plate verdict
    p["plate"] = None if p["bg"].get("mask") == "alpha" else \
        geo.plate_check(a.image, inp["white"] if p["bg"]["ok"] else None)
    p["estimate"] = float((meta.get("estimate") or {}).get("seconds", 300))
    return p


def fill_graph(c, template, meta, wid, p, uploads):
    """uploads: {'image': name} (one image) or {'image': front, 'left'/'back'/'right': name} (multi-view)."""
    v = {"prefix": f"film-lab/{wid}"}
    for name in meta.get("images") or {}:
        v[name] = uploads.get(name)
    if p["fov"] != "moge" and "moge" in (meta.get("optional") or {}):
        v["drop"] = ["moge"]
    g = c.build_graph(template, meta, v)
    for k in ("seed", "steps", "cfg", "voxel_res", "faces", "texture_size"):
        c.set_param(g, meta, k, p[k])
    if p["fov"] != "moge":
        c.set_param(g, meta, "fov", float(p["fov"]))
    c.set_param(g, meta, "image", uploads["image"])
    bad = c.disallowed(g) or c.dangling(g)
    if bad:
        c.refuse(f"{wid}: filled graph is not runnable: {', '.join(bad)}")
    return g


def describe(c, graph, meta, lock):
    d, e = meta["defaults"], meta.get("estimate") or {}
    mv = bool(meta.get("views"))
    fov = meta["fov"]["default"]
    print(f"  inputs: --image ({'the front, ' if mv else ''}subject on white; --allow-bg skips the check)"
          + (" · --views LEFT,BACK,RIGHT (1-3, '_' skips)" if mv else " · --views (-> pixal3d-mv)")
          + f" · --fov (default {'estimated by MoGe-3' if fov == 'moge' else f'{fov:g}'}) · --steps (default "
          f"{d['steps']}) · --cfg (default {d['cfg']:g}) · --seed · --voxel-res {'|'.join(map(str, meta['voxel_res']))}"
          f" (default {d['voxel_res']}) · --faces (default {d['faces']}) · --texture-size "
          f"{'|'.join(map(str, meta['texture_size']))} (default {d['texture_size']})")
    print(f"  constraints: one .glb with PBR texture · "
          + ("views framed at one common scale, composited on black, 1024 px" if mv else
             f"input squared to {meta['input']['size']}px with an alpha from the white background, padded x1.1")
          + (f" · {e['note']}" if e.get("note") else ""))
    print(f"  licence: {meta.get('licence', '?')}")
    print(f"  graph: {len(graph)} nodes · verified against a live /object_info: "
          f"{'yes' if meta.get('verified') else 'no (unverified)'}")


def run(c, a, wid, template, meta, wf_sha):
    if a.views is not None and wid == "pixal3d" and meta.get("multiview"):
        wid = meta["multiview"]
        template, meta, wf_sha = c.load_workflow(wid)
    geo = _load("geometry")
    t2 = _load("trellis2")
    p = plan(c, a, meta, wid, geo)
    c.ledger_args(a)
    mv = bool(p["views"])
    names = {"image": "<front>" if mv else "<subject>", **{k: f"<{k}>" for k in p["views"]}}
    graph = fill_graph(c, template, meta, wid, p, names)
    lock = c.load_lock()
    models = c.model_entries(graph, lock)
    model = meta.get("ledger_model") or c.MODEL_PREFIX + wid
    size = meta["input"]["size"]
    est = p["estimate"]
    bg = p["bg"]
    fov_txt = "estimated by MoGe-3" if p["fov"] == "moge" else f"{float(p['fov']):g} deg"
    print(f"workflow {wid} ({model}) · {len(graph)} nodes · steps {p['steps']} · cfg {p['cfg']:g} · voxel "
          f"{p['voxel_res']} · {p['faces']} faces · texture {p['texture_size']} · fov {fov_txt} · seed {p['seed']}")
    if mv:
        print(f"views: front {a.image} + " + ", ".join(f"{k} {v}" for k, v in p["views"].items())
              + f" -> framed at one scale (x{meta.get('pad', 1.1):g}), on black, {size}x{size}")
        cut = [k for k, b in [("front", bg)] + list(p["view_bg"].items()) if b.get("mask") == "alpha"]
        if cut:
            print(f"mask from the alpha channel (RGBA cut-out): {', '.join(cut)}"
                  + ("" if len(cut) == len(p["views"]) + 1 else "; the other views: from the white background"))
    else:
        print(f"input {a.image}: {bg['size'][0]}x{bg['size'][1]}, border {bg['white_share']:.1%} white"
              f"{'' if bg['ok'] else ' (--allow-bg)'} -> cropped, padded to a white {size}x{size} square, alpha from "
              "the white background, ImageCropToMask x1.1")
    if p.get("plate"):
        print(p["plate"]["line"])
    print("models: " + ", ".join(f for *_, f in models))
    print(f"estimate ~{est:.0f} s of GPU (estimate)")
    print(f"licence: {meta.get('licence', '?')}")
    if a.dry_run:
        mdir = c.models_dir(c.layout(c.comfy_home()))
        if mdir and os.path.isdir(mdir):
            for _, _, _, entry, f in models:
                if not c.find_model(mdir, entry["folder"] if entry else "diffusion_models", f):
                    c.warn(f"model file not found under {mdir}: {f} (python tools/comfy/comfy.py models --fetch "
                           f"{(entry or {}).get('set', meta.get('model_set'))})")
        print("dry-run: nothing uploaded or queued, no ledger row")
        return 0
    stats = c.system_stats()
    if stats is None:
        c.refuse(f"ComfyUI is not reachable at {c.base_url()}: start it with `python tools/comfy/comfy.py start` "
                 "(nothing sent)")
    if not c.offline_flag(stats):
        c.warn("this ComfyUI was not started with --offline: paid partner nodes are loaded (run never queues them: "
               "allow list)")
    try:
        problems = c.server_problems(graph, models)
    except c.ComfyError as e:
        c.refuse(f"/object_info failed ({e}); nothing sent")
    if problems:
        c.refuse("the server cannot run this graph, nothing sent:\n  " + "\n  ".join(problems))
    c.out_gate(a, 1, (2048, 2048), extra_mb=c.MESH_MB)      # #175: path + disk before the GPU queue
    c.hold_gpu(wid)
    c.recheck_outputs(a)
    rid = c.ark.new_req()
    tmpdir = tempfile.mkdtemp(prefix="film-comfy-")
    try:
        uploads, inp = {}, {"path": a.image, "sha256": c.sha256_file(a.image), "size": bg["size"], "background": bg}
        try:
            if mv:
                order = ["front"] + list(p["views"])
                srcs = [a.image] + list(p["views"].values())
                dsts = [os.path.join(tmpdir, f"{n}.png") for n in order]
                framed = frame_views(srcs, dsts, size, meta.get("pad", 1.1), meta["input"]["white"])
            else:
                sq = os.path.join(tmpdir, "square.png")
                rgba = os.path.join(tmpdir, "subject.png")
                box = c.mesh3d().square_input(a.image, sq, size, 0.85, meta["input"]["white"])
                opaque = t2.alpha_from_white(sq, rgba, meta["input"]["white"])
        except Exception as e:
            c.refuse(f"cannot prepare the input ({type(e).__name__}: {e}); nothing sent")
        try:
            if mv:
                views = {}
                for n, src, dst, fr in zip(order, srcs, dsts, framed):
                    up = c.upload(dst, f"film-lab_{rid[:12]}_{n}.png")
                    uploads["image" if n == "front" else n] = up
                    views[n] = {"path": src, "sha256": c.sha256_file(src), "uploaded": up,
                                "uploaded_sha256": c.sha256_file(dst), "background": bg if n == "front"
                                else p["view_bg"][n], **fr}
                inp["views"] = views
            else:
                uploads["image"] = c.upload(rgba, f"film-lab_{rid[:12]}_subject.png")
                inp.update({"bbox": box["bbox"], "touches_edge": box["touches_edge"], "opaque_share": opaque,
                            "uploaded": uploads["image"], "uploaded_sha256": c.sha256_file(rgba),
                            "uploaded_size": [size, size]})
        except c.ComfyError as e:
            c.refuse(f"upload failed ({e}); nothing queued, no ledger row")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    graph = fill_graph(c, template, meta, wid, p, uploads)
    gsha = c.graph_sha(graph)
    pid = str(uuid.uuid4())
    client_id = "film-lab-" + rid[:12]
    req = {"kind": "image", "model": model, "size": f"{size}x{size}", "count": 1, "out": a.out, "task_id": pid}
    fov_tag = "moge" if p["fov"] == "moge" else f"{float(p['fov']):g}"
    tag = (f"seed={p['seed']}; steps={p['steps']}; voxel={p['voxel_res']}; faces={p['faces']}; "
           f"texture={p['texture_size']}; fov={fov_tag}" + (f"; views=front+{'+'.join(p['views'])}" if mv else ""))
    c.ark.make_out_dir(a.out)
    hook = None
    a.timeout = geo.set_timeout(c, a, est)
    c.ark.reserve(a, req, rid, tag=tag)
    t0 = time.monotonic()
    state = {"logged": False}
    if not a.keep_models:
        c.GPU_HOLD.callback(c.free_models)

    def final(status, note="", usage="", cat=None):
        if not state["logged"]:
            c.ark.log_row(a, req, rid, status, "; ".join(x for x in (tag, note) if x), usage=usage)
            state["logged"] = True
            if hook and status != "ok":
                hook.failed(f"{status}: {cat}" if cat else status)

    try:
        hook = geo.review_hook(c, a, wid, "model", f"comfy-{wid}")
        if hook:
            hook.key = f"comfy-{pid}"
            hook.start(f"{wid} · voxel {p['voxel_res']} · {p['steps']} steps · ~{est:.0f} s GPU (estimate)")
        res = geo.waiter(c)(a, graph, pid=pid, client_id=client_id, rid=rid, final=final, est=est, hook=hook, t0=t0,
                            job={"seed": p["seed"], "inputs": {a.image: inp["sha256"],
                                                               **{v: c.sha256_file(v) for v in p["views"].values()}},
                                 "plan_sha256": gsha})
        if res is None:
            return c.FAILED
        entry, wall = res
        gpu = c.gpu_seconds(entry, wall)
        usage = f"gpu_s={gpu:g}"
        item = c.find_output(entry, meta["output"]["node"], ".glb")
        if not item:
            final("failed", "no .glb in the prompt's history outputs", usage, cat="no output")
            print("the prompt finished but its history lists no .glb output", file=sys.stderr)
            return c.FAILED
        try:
            c.download_view(item, a.out)
        except (c.ComfyError, OSError) as e:
            final("failed", f"download failed: {e}; the mesh is in ComfyUI's output folder: "
                            f"{item.get('subfolder', '')}/{item['filename']}", usage, cat="download failed")
            print(f"DOWNLOAD FAILED ({e}); the mesh is in ComfyUI's output folder as "
                  f"{item.get('subfolder', '')}/{item['filename']}", file=sys.stderr)
            return c.FAILED
        fov = {"source": "given", "deg": float(p["fov"])} if p["fov"] != "moge" else \
            {"source": "moge-3", "deg": geo.to_float(geo.node_text(entry, meta.get("fov_node", "34")))}
        counts = c.mesh3d().glb_counts(a.out)
        tex = t2.glb_textures(a.out)
        if counts is None:
            c.warn(f"{a.out} is not a readable GLB (kept as downloaded)")
        elif tex and not tex["baseColor"]:
            c.warn(f"{a.out} has no base colour texture (the bake may have failed): check it in Blender")
        nxt = f"python tools/blender/blender.py mesh-check {a.out} --concept {a.image}"
        sidecar = {
            "tool": "tools/comfy/comfy.py", "workflow": wid, "model": model, "workflow_file_sha256": wf_sha,
            "graph_sha256": gsha, "prompt_id": pid, "req": rid, "seed": p["seed"], "steps": p["steps"],
            "cfg": p["cfg"], "voxel_res": p["voxel_res"], "faces": p["faces"], "texture_size": p["texture_size"],
            "fov": fov, "input": inp, "plate": p.get("plate"), "mesh": counts, "textures": tex,
            "bytes": os.path.getsize(a.out), "licence": meta.get("licence"), "models": geo.models_info(models),
            "comfyui": geo.comfy_info(c, stats), "gpu_seconds": gpu, "wall_seconds": round(wall, 1), "output": item,
            "created": c.ark.utc_now(), "next": nxt, "graph": graph,
        }
        c.write_json_atomic(a.out + ".json", sidecar)
        final("ok", "", usage)
        geo.job_done(c, a)
        if hook:
            hook.rv.step(os.path.splitext(os.path.basename(a.out))[0], glb=a.out, stats=counts or {})
            hook.finish([], gpu_s=gpu, message=f"{gpu:g} GPU s")
        n = f"{counts['verts']} verts, {counts['tris']} tris, " if counts else ""
        t = ("textures " + "+".join(k for k in ("baseColor", "metallicRoughness", "normal") if tex.get(k)) + ", ") \
            if tex else ""
        f = f"fov {fov['deg']:g} ({fov['source']}), " if fov.get("deg") is not None else ""
        print(f"saved {a.out} ({n}{t}{f}{gpu:g} GPU s) + {os.path.basename(a.out)}.json")
        print(f"next: {nxt}")
        return 0
    except BaseException as e:
        if not state["logged"]:
            if isinstance(e, c.ark.Interrupted):
                final("interrupted", f"{e} ({c.stop_prompt(pid)})", f"gpu_s={round(time.monotonic() - t0, 1)}",
                      cat="stopped")
            else:
                final("failed", c.ark.err_note(e), cat=f"error ({type(e).__name__})")
        raise
