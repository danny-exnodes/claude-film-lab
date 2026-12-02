"""`comfy.py run trellis2` (meta "module": "trellis2"), loaded by tools/comfy/comfy.py on use.

  python tools/comfy/comfy.py run trellis2 --image <subject on white>.png --out <asset>_raw_v<NN>.glb [--steps 20]
                     [--cfg 7.5] [--seed N] [--voxel-res 1024|1536] [--faces 200000] [--texture-size 1024|2048|4096]
                     [--allow-bg] (--ledger L.csv | --no-ledger) [--dry-run] [--review BUILD] [--keep-models]

TRELLIS.2 (Microsoft, MIT; the Comfy-Org int8 build, ComfyUI core nodes) turns ONE clean image of a subject into a
GLB with a PBR texture (base colour, metallic, roughness): its O-Voxel keeps open surfaces and thin parts (leaves,
cloth, wings, roofs), so it is the asset-kit model for houses, architecture, bamboo and plants; Hunyuan3D stays for
solid blanks (karst, big rocks, creatures to sculpt): blender-method.md, docs/MODELS.md.
The input must be the whole subject on plain white (as hunyuan3d; --allow-bg skips the border check): it is cropped
to the subject, padded to a white 1024x1024 square (85 % of the side) and given an alpha channel from the white
background (near-white = transparent, a 1.5 px feather), in a temp file; LoadImage's mask of that alpha (inverted:
ComfyUI's mask is 1 - alpha) drives ImageCropToMask. No BiRefNet is installed, so no background-removal node runs.
Graph: structure -> shape (--steps, --cfg) -> upsample to --voxel-res -> texture stages, decimated to --faces,
smoothed, UV-unwrapped and baked at --texture-size (the TRELLIS.2 branch of Comfy-Org's Pixal3D template; no remesh,
no AO or normal bake). The int8 build on the owner's 16 GB card is unmeasured (the fp16 original needs 24 GB).
Output: <out>.glb (written atomically, never replaced) + <out>.glb.json (seed, settings, input and its background
check, mesh counts, the PBR textures found in the GLB, graph, GPU seconds, licence, next step). Ledger: kind image,
model comfy:trellis2, size 1024x1024, cost 0. GPU lock, POST /free, --review, exit codes: as every `comfy.py run`.
Next: python tools/blender/blender.py mesh-check <out>.glb --concept <input>.png, then the asset kit
(python tools/env/env.py kit add ... --source trellis2).
"""
import importlib.util, json, os, secrets, shutil, struct, sys, tempfile, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))


def _geometry():
    sp = importlib.util.spec_from_file_location("film_comfy_geometry", os.path.join(HERE, "geometry.py"))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def alpha_from_white(src, dst, white=235, feather=1.5):
    """RGBA PNG of an RGB image on white: near-white pixels (every channel >= white) are transparent, with a small
    feather (Gaussian on the mask). -> share of opaque pixels."""
    import numpy as np
    from PIL import Image
    from scipy.ndimage import gaussian_filter
    with Image.open(src) as im:
        rgb = np.asarray(im.convert("RGB"))
    fg = (rgb < white).any(axis=2).astype(np.float32)
    a = np.clip(gaussian_filter(fg, feather) * 1.5, 0, 1) if feather else fg
    a = np.maximum(a, fg)
    Image.fromarray(np.dstack([rgb, np.round(a * 255).astype(np.uint8)]), "RGBA").save(dst, "PNG")
    return round(float(fg.mean()), 4)


def glb_textures(path):
    """Which PBR maps the GLB's materials carry: {"baseColor", "metallicRoughness", "normal", "occlusion",
    "images"} (bools / count), or None when unreadable."""
    try:
        with open(path, "rb") as f:
            magic, _, _, clen, ctype = struct.unpack("<4sIII4s", f.read(20))
            if magic != b"glTF" or ctype != b"JSON":
                return None
            g = json.loads(f.read(clen).decode("utf-8"))
    except (OSError, ValueError, struct.error):
        return None
    out = {"baseColor": False, "metallicRoughness": False, "normal": False, "occlusion": False,
           "images": len(g.get("images") or [])}
    for m in g.get("materials") or []:
        pbr = m.get("pbrMetallicRoughness") or {}
        out["baseColor"] |= "baseColorTexture" in pbr
        out["metallicRoughness"] |= "metallicRoughnessTexture" in pbr
        out["normal"] |= "normalTexture" in m
        out["occlusion"] |= "occlusionTexture" in m
    return out


def plan(c, a, meta, wid, geo):
    other = geo.generic_flags(a, allowed=("--steps", "--cfg", "--seed"))
    if other:
        c.refuse(f"{wid} makes a textured mesh from one image: {', '.join(other)} belong to the other workflows (its "
                 "inputs: --image, --steps, --cfg, --seed, --voxel-res, --faces, --texture-size, --allow-bg)")
    if not a.image:
        c.refuse(f"{wid} needs --image: one clean image of the subject, whole, on a plain white background")
    if not (os.path.isfile(a.image) and os.access(a.image, os.R_OK)):
        c.refuse(f"no such file: {a.image}")
    if c.image_size(a.image) is None:
        c.refuse(f"not a PNG/JPEG/WEBP image (or unreadable): {a.image}")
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
         "seed": a.seed if a.seed is not None else secrets.randbelow(2**32)}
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
    inp = meta["input"]
    m3d = c.mesh3d()
    try:
        bg = m3d.bg_check(a.image, inp["white"], inp["border"], inp["border_white"])
    except ImportError:
        c.refuse("Pillow and numpy are needed to check the input image (pip install Pillow numpy)")
    except Exception as e:
        c.refuse(f"cannot read {a.image} ({type(e).__name__}: {e})")
    if bg["empty"]:
        c.refuse(f"{a.image}: no subject found (the whole image is near-white)")
    if not bg["ok"] and not a.allow_bg:
        c.refuse(f"{a.image}: the background is not plain white or the subject touches the edge "
                 f"({bg['white_share']:.1%} of a {bg['border_px']} px border is white, {inp['border_white']:.0%} "
                 "needed): TRELLIS.2 gets its mask from the white background here; --allow-bg to send it anyway")
    if not bg["ok"]:
        c.warn(f"--allow-bg: {a.image} has a non-white border ({bg['white_share']:.1%} white): expect a worse mesh")
    p["bg"] = bg
    p["plate"] = geo.plate_check(a.image, inp["white"] if bg["ok"] else None)      # #193
    p["estimate"] = float((meta.get("estimate") or {}).get("seconds", 240))
    return p


def fill_graph(c, template, meta, wid, p, image):
    g = c.build_graph(template, meta, {"prefix": f"film-lab/{wid}"})
    for k in ("seed", "steps", "cfg", "voxel_res", "faces", "texture_size"):
        c.set_param(g, meta, k, p[k])
    c.set_param(g, meta, "image", image)
    bad = c.disallowed(g) or c.dangling(g)
    if bad:
        c.refuse(f"{wid}: filled graph is not runnable: {', '.join(bad)}")
    return g


def describe(c, graph, meta, lock):
    d, e = meta["defaults"], meta.get("estimate") or {}
    print(f"  inputs: --image (subject on white; --allow-bg skips the check) · --steps (default {d['steps']}) · --cfg "
          f"(default {d['cfg']:g}) · --seed · --voxel-res {'|'.join(map(str, meta['voxel_res']))} (default "
          f"{d['voxel_res']}) · --faces (default {d['faces']}) · --texture-size "
          f"{'|'.join(map(str, meta['texture_size']))} (default {d['texture_size']})")
    print(f"  constraints: one .glb with PBR texture · input squared to {meta['input']['size']}px with an alpha from the "
          "white background" + (f" · {e['note']}" if e.get("note") else ""))
    print(f"  licence: {meta.get('licence', '?')}")
    print(f"  graph: {len(graph)} nodes · verified against a live /object_info: "
          f"{'yes' if meta.get('verified') else 'no (unverified)'}")


def run(c, a, wid, template, meta, wf_sha):
    geo = _geometry()
    p = plan(c, a, meta, wid, geo)
    c.ledger_args(a)
    lock = c.load_lock()
    graph = fill_graph(c, template, meta, wid, p, "<subject>")
    models = c.model_entries(graph, lock)
    model = meta.get("ledger_model") or c.MODEL_PREFIX + wid
    size = meta["input"]["size"]
    est = p["estimate"]
    bg = p["bg"]
    print(f"workflow {wid} ({model}) · {len(graph)} nodes · steps {p['steps']} · cfg {p['cfg']:g} · voxel "
          f"{p['voxel_res']} · {p['faces']} faces · texture {p['texture_size']} · seed {p['seed']}")
    print(f"input {a.image}: {bg['size'][0]}x{bg['size'][1]}, border {bg['white_share']:.1%} white"
          f"{'' if bg['ok'] else ' (--allow-bg)'} -> cropped, padded to a white {size}x{size} square, alpha from the "
          "white background")
    if p.get("plate"):
        print(p["plate"]["line"])
    print("models: " + ", ".join(f for *_, f in models))
    print(f"estimate ~{est:.0f} s of GPU (estimate; int8 on 16 GB unmeasured)")
    print(f"licence: {meta.get('licence', '?')}")
    if a.dry_run:
        mdir = c.models_dir(c.layout(c.comfy_home()))
        if mdir and os.path.isdir(mdir):
            for _, _, _, entry, f in models:
                if not c.find_model(mdir, entry["folder"] if entry else "diffusion_models", f):
                    c.warn(f"model file not found under {mdir}: {f}")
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
        sq = os.path.join(tmpdir, "square.png")
        rgba = os.path.join(tmpdir, "subject.png")
        try:
            box = c.mesh3d().square_input(a.image, sq, size, 0.85, meta["input"]["white"])
            opaque = alpha_from_white(sq, rgba, meta["input"]["white"])
        except Exception as e:
            c.refuse(f"cannot prepare {a.image} ({type(e).__name__}: {e}); nothing sent")
        try:
            uploaded = c.upload(rgba, f"film-lab_{rid[:12]}_subject.png")
        except c.ComfyError as e:
            c.refuse(f"upload failed ({e}); nothing queued, no ledger row")
        inp = {"path": a.image, "sha256": c.sha256_file(a.image), "size": bg["size"], "background": bg,
               "bbox": box["bbox"], "touches_edge": box["touches_edge"], "opaque_share": opaque,
               "uploaded": uploaded, "uploaded_sha256": c.sha256_file(rgba), "uploaded_size": [size, size]}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    graph = fill_graph(c, template, meta, wid, p, uploaded)
    gsha = c.graph_sha(graph)
    pid = str(uuid.uuid4())
    client_id = "film-lab-" + rid[:12]
    req = {"kind": "image", "model": model, "size": f"{size}x{size}", "count": 1, "out": a.out, "task_id": pid}
    tag = (f"seed={p['seed']}; steps={p['steps']}; voxel={p['voxel_res']}; faces={p['faces']}; "
           f"texture={p['texture_size']}")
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
        hook = geo.review_hook(c, a, wid, "model", "comfy-trellis2")
        if hook:
            hook.key = f"comfy-{pid}"
            hook.start(f"{wid} · voxel {p['voxel_res']} · {p['steps']} steps · ~{est:.0f} s GPU (estimate)")
        res = geo.waiter(c)(a, graph, pid=pid, client_id=client_id, rid=rid, final=final, est=est, hook=hook, t0=t0,
                            job={"seed": p["seed"], "inputs": {a.image: inp["sha256"]}, "plan_sha256": gsha})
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
        counts = c.mesh3d().glb_counts(a.out)
        tex = glb_textures(a.out)
        if counts is None:
            c.warn(f"{a.out} is not a readable GLB (kept as downloaded)")
        elif tex and not tex["baseColor"]:
            c.warn(f"{a.out} has no base colour texture (the bake may have failed): check it in Blender")
        nxt = f"python tools/blender/blender.py mesh-check {a.out} --concept {a.image}"
        sidecar = {
            "tool": "tools/comfy/comfy.py", "workflow": wid, "model": model, "workflow_file_sha256": wf_sha,
            "graph_sha256": gsha, "prompt_id": pid, "req": rid, "seed": p["seed"], "steps": p["steps"],
            "cfg": p["cfg"], "voxel_res": p["voxel_res"], "faces": p["faces"], "texture_size": p["texture_size"],
            "input": inp, "plate": p.get("plate"), "mesh": counts, "textures": tex, "bytes": os.path.getsize(a.out),
            "licence": meta.get("licence"), "models": geo.models_info(models), "comfyui": geo.comfy_info(c, stats),
            "gpu_seconds": gpu, "wall_seconds": round(wall, 1), "output": item, "created": c.ark.utc_now(),
            "next": nxt, "graph": graph,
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
        print(f"saved {a.out} ({n}{t}{gpu:g} GPU s) + {os.path.basename(a.out)}.json")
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
