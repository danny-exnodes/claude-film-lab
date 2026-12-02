"""`comfy.py run` of the geometry workflows (meta "module": "geometry": moge, moge-pano, da3), loaded by
tools/comfy/comfy.py on use (it passes its helpers as `c`, so the GPU lock, the ledger writer and the test fakes are
the same objects).

  python tools/comfy/comfy.py run moge --image <clean plate>.png --out <dir>/<name>_v<NN>.glb [--detail 0..9] [--fov DEG]
                     [--edge 0.04] [--refine 3] (--ledger L.csv | --no-ledger) [--dry-run] [--review BUILD] [--keep-models]
      MoGe-3 ViT-L: <out>.glb (textured mesh, metres, faces across depth jumps above --edge dropped) +
      <stem>_depth.png (16-bit, near = white, normalized per image: a relative map, not metres) + <stem>_normal.png
      (OpenGL) + <stem>_mask.png (white = valid, black = sky / no depth) + <out>.json (fov_x_deg, fov_y_deg, focal_px,
      image size, mesh counts, files, the clean-plate metrics of the input, graph, GPU seconds).
  python tools/comfy/comfy.py run moge-pano --image <equirect>.png --out <dir>/<name>_v<NN>.glb [--detail N] [--edge F]
      MoGe panorama: an equirect (2:1; another aspect is warned) -> <out>.glb + <stem>_depth.png + <out>.json (no FOV).
  python tools/comfy/comfy.py run da3 --image IMG --out <dir>/<name>_v<NN>.png [--work-px 1008]
      Depth Anything 3 Mono-Large: <out> (16-bit depth, near = white, normalized per image) + <stem>_sky.png + <out>.json.
  python tools/comfy/comfy.py run da3 --video CLIP.mp4 --out <dir>/<name>_depth_v<NN> [--work-px 504]
      the depth of every frame: <out>/depth/0001.png ... (16-bit, near = white) + <out>/depth.json. DA3Render's
      min_max normalizes each frame on its own (near = 1), so the frames are aligned here, frame to frame (robust
      least squares on the pixels both see), and mapped into ONE range for the whole clip (0.5/99.5 percentiles): the
      depth pass of an H3 clip for tools/compose/grade.py --depth, relative (no metres).
The input image is scaled to the workflow's max side (Lanczos, a temp copy; the source is never touched). Refused
(exit 2, nothing sent): flags of the other workflows, a missing/unreadable input, --video on moge, --image and --video
together, an output (or any of its derived files) that exists. Ledger: kind image, model comfy:<workflow>, cost 0.
GPU lock, POST /free before the lock is released, --review, exit codes: as every `comfy.py run`.
"""
import json, os, shutil, sys, tempfile, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
PLATE = os.path.join(os.path.dirname(HERE), "env", "plate.py")
GENERIC = (("--last", "last"), ("--ref", "ref"), ("--guide", "guide"), ("--ref-size", "ref_size"),
           ("--seconds", "seconds"), ("--res", "res"), ("--keep-frames", "keep_frames"), ("--prompt", "prompt"),
           ("--prompt-file", "prompt_file"), ("--negative", "negative"), ("--size", "size"), ("--turbo", "turbo"),
           ("--lightning", "lightning"), ("--denoise", "denoise"), ("--ref-mode", "ref_mode"), ("--fit", "fit"),
           ("--steps", "steps"),
           ("--cfg", "cfg"), ("--seed", "seed"))


CLIP_FRAMES_GATE = 300      # frames reserved on disk for a da3 --video run (16-bit depth PNGs)


def generic_flags(a, allowed=()):
    """The generic run flags given that this workflow does not take."""
    return [flag for flag, dest in GENERIC if flag not in allowed and getattr(a, dest, None) not in (None, False)]


def _plate_mod():
    import importlib.util
    sp = importlib.util.spec_from_file_location("film_env_plate", PLATE)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def subject_metrics(rgb, white):
    """Clean-plate metrics of a subject on a plain white background (#193), measured on the subject's pixels only
    (every channel > `white` (0..255) is background): contrast, brightness, clipped and sharpness of the subject;
    haze is not measurable without a scene (0). None when no subject pixel is found."""
    import numpy as np
    from scipy.ndimage import binary_erosion, laplace
    fg = ~(rgb > white / 255.0).all(axis=2)
    if not fg.any():
        return None
    y = rgb @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    inner = binary_erosion(fg, iterations=2)                 # the silhouette edge against white is not "sharpness"
    lap = laplace(y)[inner if inner.any() else fg]
    v = y[fg]
    return {"haze": 0.0, "contrast": round(float(v.std()), 4), "sharpness": round(float(lap.var()), 6),
            "brightness": round(float(v.mean()), 4), "clipped": round(float(((v < 0.02) | (v > 0.98)).mean()), 4),
            "size": [int(rgb.shape[1]), int(rgb.shape[0])], "subject_share": round(float(fg.mean()), 4)}


def plate_check(path, subject_white=None):
    """tools/env/plate.py's clean-plate verdict of an image, None when the module is missing or the image unreadable.
    subject_white (0..255): the image is a subject on a plain white background (the image-to-3D workflows, once their
    background check passed): the white page is not haze, brightness or clipping (#193: every correct sheet image
    was warned as hazy/bright/clipped), so the verdict is taken on the subject's pixels only ("scope": "subject")."""
    if not os.path.isfile(PLATE):
        return None
    try:
        mod = _plate_mod()
        if subject_white is None:
            rep = mod.check(path)
            rep["line"] = mod.line(path, rep)
            return rep
        m = subject_metrics(mod.load_rgb(path), subject_white)
        if m is None:
            return None
        rep = mod.verdict(m)
        rep["scope"] = "subject"
        if rep["status"] == "ok":
            rep["line"] = f"clean plate ok (subject on white, measured on the subject only): {path}"
        else:
            rep["line"] = (f"clean plate WARN (subject on white, measured on the subject only): {path}: "
                           + "; ".join(rep["reasons"]) + " (the subject must be clear, evenly lit, high contrast)")
        return rep
    except Exception:                       # noqa: BLE001  (a check only: never blocks a run)
        return None


def stem_of(out):
    return os.path.splitext(out)[0]


def derived_paths(meta, out):
    """{name: path} of the files a still run writes (outputs with an ext)."""
    st = stem_of(out)
    return {k: (out if not v.get("suffix") else st + v["suffix"] + v["ext"])
            for k, v in (meta.get("outputs") or {}).items() if v.get("ext")}


# --- the poll loop ----------------------------------------------------------------------------------------------------
def _queue_and_wait_local(c, a, graph, *, pid, client_id, rid, final, est, hook=None, steps=None, t0=None, job=None):
    """POST /prompt and poll /history until the prompt ends. -> (entry, wall seconds) on success, else None after
    final(status, note, usage, cat=...) was called. A private copy of comfy.py's loop until infra's
    comfy.queue_and_wait lands (same signature; `job` is ignored here)."""
    t0 = time.monotonic() if t0 is None else t0
    try:
        c.call("POST", "/prompt", {"prompt": graph, "client_id": client_id, "prompt_id": pid})
    except c.ComfyError as e:
        detail = " ".join((e.body or str(e)).split())[:300]
        final("failed", "prompt refused by ComfyUI: " + detail, cat="prompt refused")
        print(f"ComfyUI refused the prompt: {detail}", file=sys.stderr)
        return None
    print(f"queued prompt {pid} (req {rid[:12]})", flush=True)
    entry, last_state, last_print, errors, st = None, None, 0.0, 0, {}
    while True:
        el = time.monotonic() - t0
        try:
            hist = c.call("GET", f"/history/{pid}")
            errors = 0
        except c.ComfyError as e:
            errors += 1
            if errors > c.POLL_ERRORS:
                gone = c.wait_gone(pid)
                final("failed", f"polling stopped: {e}; {gone}", f"gpu_s={round(el, 1)}", cat="server lost")
                print(f"lost the server while polling ({e}); {gone}", file=sys.stderr)
                return None
            hist = {}
        entry = hist.get(pid)
        st = (entry or {}).get("status") or {}
        if entry and (st.get("completed") or st.get("status_str") in ("success", "error")):
            break
        if el > a.timeout:
            note = c.stop_prompt(pid)
            final("interrupted", f"timeout after {a.timeout:g}s ({note})", f"gpu_s={round(el, 1)}", cat="timeout")
            print(f"timeout after {a.timeout:g}s: prompt {pid} stopped ({note})", file=sys.stderr)
            return None
        s = c.queue_state(pid)
        if hook:
            hook.update(min(0.9, el / est) if est else 0.0, f"{s} · {int(el)} s / ~{int(est)} s")
        if s != last_state or el - last_print >= c.PROGRESS_SECONDS:
            print(f"step {s} elapsed {int(el)}s", flush=True)
            last_state, last_print = s, el
        time.sleep(c.POLL_SECONDS)
    wall = time.monotonic() - t0
    gpu = c.gpu_seconds(entry, wall)
    msgs = c.exec_messages(entry)
    if st.get("status_str") != "success" or "execution_error" in msgs or "execution_interrupted" in msgs:
        if "execution_interrupted" in msgs:
            final("interrupted", "interrupted on the server", f"gpu_s={gpu:g}", cat="interrupted on the server")
            print(f"prompt {pid} was interrupted", file=sys.stderr)
            return None
        err = msgs.get("execution_error") or {}
        why = f"{err.get('node_type', '?')} (node {err.get('node_id', '?')}): {err.get('exception_message', st)}"
        final("failed", "execution error: " + " ".join(str(why).split())[:300], f"gpu_s={gpu:g}",
              cat="execution error")
        print(f"ComfyUI execution error: {why}", file=sys.stderr)
        return None
    return entry, wall


def waiter(c):
    """infra's comfy.queue_and_wait when this checkout has it, else the private copy above."""
    import functools
    wait = getattr(c, "queue_and_wait", None) or functools.partial(_queue_and_wait_local, c)  # r4-dedupe: infra comfy.queue_and_wait
    return wait


def set_timeout(c, a, est):
    fn = getattr(c, "auto_timeout", None)
    if fn:
        return fn(a, est)
    return a.timeout


def job_done(c, a):
    fn = getattr(c, "job_done", None)
    if fn:
        fn(a)


def node_items(entry, node):
    """Every file item ({filename, subfolder, type}) of one output node of a finished prompt, in order."""
    out = []
    for v in ((entry.get("outputs") or {}).get(node) or {}).values():
        if isinstance(v, list):
            out += [x for x in v if isinstance(x, dict) and x.get("filename")]
    return out


def node_text(entry, node):
    """The text a PreviewAny node shows (ui text), or None."""
    v = ((entry.get("outputs") or {}).get(node) or {}).get("text")
    if isinstance(v, list) and v:
        return str(v[0])
    return str(v) if isinstance(v, str) else None


def to_float(text):
    try:
        return round(float(str(text).strip().strip('"')), 4)
    except (TypeError, ValueError):
        return None


def comfy_info(c, stats):
    sys_ = stats.get("system", {})
    return {"version": sys_.get("comfyui_version"), "pytorch": sys_.get("pytorch_version"),
            "python": (sys_.get("python_version") or "").split(" ")[0],
            "device": ((stats.get("devices") or [{}])[0]).get("name"), "offline": c.offline_flag(stats),
            "url": c.base_url()}


def models_info(models):
    return [{"file": f, "folder": e["folder"] if e else None, "size": e.get("size") if e else None,
             "sha256": e.get("sha256") if e else None} for _, _, _, e, f in models]


def review_hook(c, a, wid, kind, engine):
    """A tools/review JobHook (build kind `kind`) for --review BUILD / $FILM_REVIEW_BUILD, else None. Never raises."""
    bid = (getattr(a, "review", None) or os.environ.get("FILM_REVIEW_BUILD") or "").strip()
    if not bid or a.dry_run:
        return None
    try:
        import importlib.util
        sp = importlib.util.spec_from_file_location("film_review_client", c.REVIEW_CLIENT)
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        tags = dict(getattr(mod, "path_tags", lambda *_: {})(a.out, a.ledger), engine=engine)
        return mod.job_hook(bid, "comfy", kind, tags=tags, label=wid)
    except Exception as e:
        c.warn(f"review publishing off ({type(e).__name__}: {e})")
        return None


def prepare_image(src, dst, max_side):
    """A PNG copy of src scaled (Lanczos) so its long side is at most max_side. -> (w, h) sent."""
    from PIL import Image, ImageOps
    with Image.open(src) as im0:
        im = ImageOps.exif_transpose(im0).convert("RGB")
        s = max_side / max(im.size) if max_side else 1
        if s < 1:
            im = im.resize((max(1, round(im.size[0] * s)), max(1, round(im.size[1] * s))), Image.LANCZOS)
        im.save(dst, "PNG")
        return im.size


# --- da3 clip depth -----------------------------------------------------------------------------------------------
def read_gray16(path):
    """A depth PNG (8 or 16 bit, grey or RGB) as float64 0..1."""
    import numpy as np
    from PIL import Image
    with Image.open(path) as im:
        if im.mode in ("I;16", "I;16B", "I;16L", "I"):
            a = np.asarray(im, dtype=np.float64)
            return a / (65535.0 if a.max() > 255 else 255.0)
        a = np.asarray(im.convert("RGB") if im.mode not in ("L", "RGB") else im, dtype=np.float64)
        if a.ndim == 3:
            a = a[..., 0]
        return a / 255.0


def write_gray16(path, a):
    import numpy as np
    from PIL import Image
    v = np.clip(np.round(a * 65535.0), 0, 65535).astype(np.uint16)
    Image.fromarray(v).save(path)          # mode I;16


def stabilize_depth(frames, sample=4096, seed=0):
    """Per-frame normalized depth maps (near = 1) -> one range for the clip. Each frame is mapped onto the previous
    (already aligned) frame by a robust linear fit d' = s*d + t on a fixed pixel sample (two passes, the worst 20 %
    residuals dropped), then the whole sequence is scaled by its 0.5/99.5 percentiles into 0..1.
    -> (aligned frames, {"scale": [...], "offset": [...], "lo", "hi"})."""
    import numpy as np
    if not frames:
        return [], {"scale": [], "offset": [], "lo": 0.0, "hi": 1.0}
    h, w = frames[0].shape
    rng = np.random.default_rng(seed)
    idx = rng.choice(h * w, size=min(sample, h * w), replace=False)
    out, scales, offsets = [frames[0].astype(np.float64)], [1.0], [0.0]
    for f in frames[1:]:
        x, y = f.reshape(-1)[idx], out[-1].reshape(-1)[idx]
        keep = np.ones_like(x, bool)
        s, t = 1.0, 0.0
        for _ in range(2):
            A = np.stack([x[keep], np.ones(keep.sum())], 1)
            (s, t), *_ = np.linalg.lstsq(A, y[keep], rcond=None)
            r = np.abs(s * x + t - y)
            keep = r <= np.quantile(r, 0.8)
        if not np.isfinite(s) or s <= 0:
            s, t = 1.0, 0.0
        out.append(s * f + t)
        scales.append(round(float(s), 6))
        offsets.append(round(float(t), 6))
    allv = np.concatenate([o.reshape(-1)[idx] for o in out])
    lo, hi = float(np.quantile(allv, 0.005)), float(np.quantile(allv, 0.995))
    span = max(hi - lo, 1e-9)
    return [np.clip((o - lo) / span, 0, 1) for o in out], {"scale": scales, "offset": offsets, "lo": round(lo, 6),
                                                           "hi": round(hi, 6)}


# --- plan -------------------------------------------------------------------------------------------------------------
def plan(c, a, meta, wid):
    """Every local refusal of a geometry run; -> plan dict (nothing is sent)."""
    other = generic_flags(a)
    if other:
        c.refuse(f"{wid} takes no {', '.join(other)} (MoGe/DA3 are deterministic and take no prompt; its inputs: "
                 + ("--image or --video, --work-px" if wid == "da3" else "--image, --detail, --edge, --refine"
                    + (", --fov" if wid == "moge" else "")) + ")")
    video = getattr(a, "video", None)
    if video and a.image:
        c.refuse(f"{wid}: --image or --video, not both")
    src = video or a.image
    if not src:
        c.refuse(f"{wid} needs --image <clean plate>.png" + (" or --video CLIP.mp4" if wid == "da3" else ""))
    if not (os.path.isfile(src) and os.access(src, os.R_OK)):
        c.refuse(f"no such file: {src}")
    size = None
    if not video:
        size = c.image_size(src)
        if size is None:
            c.refuse(f"not a PNG/JPEG/WEBP image (or unreadable): {src}")
    elif not src.lower().endswith((".mp4", ".mov", ".webm", ".mkv")):
        c.refuse(f"--video {src}: an .mp4/.mov/.webm/.mkv clip")
    d = meta.get("defaults") or {}
    p = {"video": bool(video), "src": src, "size": size}
    if wid in ("moge", "moge-pano"):
        p["detail"] = a.detail if a.detail is not None else d["detail"]
        p["edge"] = a.edge if a.edge is not None else d["edge"]
        p["refine"] = a.refine if a.refine is not None else d["refine"]
        if not 0 <= p["detail"] <= 9:
            c.refuse("--detail must be 0..9")
        if not 0 <= p["edge"] <= 1:
            c.refuse("--edge must be 0..1 (0 = keep every face)")
        if not 0 <= p["refine"] <= 8:
            c.refuse("--refine must be 0..8")
        if wid == "moge":
            p["fov"] = float(a.fov) if a.fov is not None else float(d["fov"])
            if not 0 <= p["fov"] <= 170:
                c.refuse("--fov must be 0 (estimated) .. 170 degrees")
        asp = (meta.get("input") or {}).get("aspect")
        if asp and size and abs(size[0] / size[1] - asp) > 0.02 * asp:
            c.warn(f"{src} is {size[0]}x{size[1]} ({size[0] / size[1]:.3f}:1), not an equirect of {asp:g}:1: the "
                   "panorama will be distorted")
        if not a.out.lower().endswith(".glb"):
            c.refuse(f"--out {a.out}: {wid} saves a GLB (+ depth PNGs): name it <dir>/<name>_v<NN>.glb")
    else:
        p["work_px"] = a.work_px if a.work_px is not None else d["work_px_video" if video else "work_px"]
        if p["work_px"] % 14 or not 140 <= p["work_px"] <= 2520:
            c.refuse("--work-px must be a multiple of 14 in 140..2520 (504, 1008)")
        if video:
            if os.path.splitext(a.out)[1]:
                c.refuse(f"--out {a.out}: da3 --video writes a folder: name it <dir>/<name>_depth_v<NN>")
        elif not a.out.lower().endswith(".png"):
            c.refuse(f"--out {a.out}: da3 saves a 16-bit PNG: name it <dir>/<name>_v<NN>.png")
    if video:
        if os.path.exists(a.out) and (not os.path.isdir(a.out) or os.listdir(a.out)):
            c.refuse(f"{a.out} exists (versions only go up: use the next _v<NN>)")
        p["files"] = {"folder": a.out}
    else:
        files = derived_paths(meta, a.out)
        taken = [f for f in list(files.values()) + [a.out + ".json"] if os.path.exists(f)]
        if taken:
            c.refuse(f"{', '.join(taken)} exists (versions only go up: use the next _v<NN>)")
        p["files"] = files
    if not video:
        p["plate"] = plate_check(src)
        if p["plate"] and p["plate"]["status"] != "ok":
            c.warn(p["plate"]["line"])
    e = meta.get("estimate") or {}
    p["estimate"] = float(e.get("seconds", 30))
    return p


def outputs_taken(p, a):
    if p["video"]:
        return [a.out] if os.path.isdir(a.out) and os.listdir(a.out) else []
    return [f for f in list(p["files"].values()) + [a.out + ".json"] if os.path.exists(f) and os.path.getsize(f)]


def fill_graph(c, template, meta, wid, p, upload):
    g = c.build_graph(template, meta, {"prefix": f"film-lab/{wid}"})
    if wid == "da3":
        c.drop_optional(g, meta, "image_input" if p["video"] else "video_input")
        if p["video"]:
            c.drop_optional(g, meta, "sky")
        c.set_param(g, meta, "video" if p["video"] else "image", upload)
        c.set_param(g, meta, "work_px", p["work_px"])
    else:
        c.set_param(g, meta, "image", upload)
        for k in ("detail", "edge", "refine", "fov"):
            if k in p and k in meta["params"]:
                c.set_param(g, meta, k, p[k])
    bad = c.disallowed(g) or c.dangling(g)
    if bad:
        c.refuse(f"{wid}: filled graph is not runnable: {', '.join(bad)}")
    return g


def describe(c, graph, meta, lock):
    """The `comfy.py workflows` lines of a geometry workflow."""
    d, e, wid = meta.get("defaults") or {}, meta.get("estimate") or {}, meta["id"]
    if wid == "da3":
        print(f"  inputs: --image IMG (-> 16-bit depth + sky mask) | --video CLIP (-> a folder of 16-bit depth frames, "
              f"one range) · --work-px (default {d.get('work_px')} still, {d.get('work_px_video')} clip)")
    else:
        print(f"  inputs: --image ({'equirect 2:1' if wid == 'moge-pano' else 'clean plate'}) · --detail 0..9 (default "
              f"{d.get('detail')}) · --edge (default {d.get('edge')}) · --refine (default {d.get('refine')})"
              + (" · --fov DEG (default 0 = estimated)" if wid == "moge" else ""))
    outs = ", ".join(k for k in (meta.get("outputs") or {}))
    print(f"  outputs: {outs} + <out>.json sidecar" + (f" · {e['note']}" if e.get("note") else ""))
    print(f"  licence: {meta.get('licence', '?')}")
    print(f"  graph: {len(graph)} nodes · verified against a live /object_info: "
          f"{'yes' if meta.get('verified') else 'no (unverified)'}")


# --- run --------------------------------------------------------------------------------------------------------------
def run(c, a, wid, template, meta, wf_sha):
    p = plan(c, a, meta, wid)
    c.ledger_args(a)
    lock = c.load_lock()
    graph = fill_graph(c, template, meta, wid, p, "<input>")
    models = c.model_entries(graph, lock)
    model = meta.get("ledger_model") or c.MODEL_PREFIX + wid
    est = p["estimate"]
    knobs = (f"work px {p['work_px']}" if wid == "da3" else
             f"detail {p['detail']} · edge {p['edge']:g} · refine {p['refine']}"
             + (f" · fov {p['fov']:g}" if wid == "moge" else ""))
    print(f"workflow {wid} ({model}) · {len(graph)} nodes · {knobs}")
    if p["video"]:
        print(f"input clip {p['src']} -> {a.out}/depth/NNNN.png (16-bit, near = white, one range for the clip)")
    else:
        w, h = p["size"]
        mx = (meta.get("input") or {}).get("max_side")
        print(f"input {p['src']}: {w}x{h}" + (f" -> long side {mx} (Lanczos copy)" if mx and max(w, h) > mx else ""))
        print("outputs: " + ", ".join(os.path.basename(f) for f in p["files"].values()) + f" + {os.path.basename(a.out)}.json")
        if p.get("plate"):
            print(p["plate"]["line"])
    print("models: " + ", ".join(f for *_, f in models))
    print(f"estimate ~{est:.0f} s of GPU (estimate)")
    print(f"licence: {meta.get('licence', '?')}")
    if a.dry_run:
        mdir = c.models_dir(c.layout(c.comfy_home()))
        if mdir and os.path.isdir(mdir):
            for _, _, _, entry, f in models:
                if not c.find_model(mdir, entry["folder"] if entry else "geometry_estimation", f):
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
    if p["video"]:              # #175: path + disk before the GPU queue (a clip's frame count is not known yet)
        c.out_gate(a, CLIP_FRAMES_GATE, p["size"])
    else:
        c.out_gate(a, 1, p["size"], extra_mb=c.MESH_MB)
    c.hold_gpu(wid)
    taken = outputs_taken(p, a)
    if taken:
        c.refuse(f"{', '.join(taken)} appeared while this run waited for the GPU (versions only go up); nothing sent, "
                 "no ledger row")
    rid = c.ark.new_req()
    tmpdir = tempfile.mkdtemp(prefix="film-comfy-")
    try:
        if p["video"]:
            send, sent = p["src"], None
            name = f"film-lab_{rid[:12]}_clip{os.path.splitext(p['src'])[1].lower()}"
        else:
            send = os.path.join(tmpdir, "input.png")
            try:
                sent = prepare_image(p["src"], send, (meta.get("input") or {}).get("max_side"))
            except Exception as e:
                c.refuse(f"cannot read {p['src']} ({type(e).__name__}: {e}); nothing sent")
            name = f"film-lab_{rid[:12]}_input.png"
        try:
            uploaded = c.upload(send, name)
        except c.ComfyError as e:
            c.refuse(f"upload failed ({e}); nothing queued, no ledger row")
        inp = {"path": p["src"], "sha256": c.sha256_file(p["src"]), "uploaded": uploaded,
               "uploaded_sha256": c.sha256_file(send)}
        if sent:
            inp.update(size=list(p["size"]), uploaded_size=list(sent))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    graph = fill_graph(c, template, meta, wid, p, uploaded)
    gsha = c.graph_sha(graph)
    pid = str(uuid.uuid4())
    client_id = "film-lab-" + rid[:12]
    size = f"{p['size'][0]}x{p['size'][1]}" if p["size"] else "clip"
    req = {"kind": "image", "model": model, "size": size, "count": 1, "out": a.out, "task_id": pid}
    tag = "; ".join(f"{k}={p[k]}" for k in ("detail", "edge", "refine", "fov", "work_px") if k in p)
    if p["video"]:
        os.makedirs(a.out, exist_ok=True)
    else:
        c.ark.make_out_dir(a.out)
    hook = None
    a.timeout = set_timeout(c, a, est)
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
        hook = review_hook(c, a, wid, "image" if wid == "da3" else "model", f"comfy-{wid}")
        if hook:
            hook.key = f"comfy-{pid}"
            hook.start(f"{wid} · {knobs} · ~{est:.0f} s GPU (estimate)")
        res = waiter(c)(a, graph, pid=pid, client_id=client_id, rid=rid, final=final, est=est, hook=hook, t0=t0,
                        job={"seed": None, "inputs": {p["src"]: inp["sha256"]}, "plan_sha256": gsha})
        if res is None:
            return c.FAILED
        entry, wall = res
        gpu = c.gpu_seconds(entry, wall)
        usage = f"gpu_s={gpu:g}"
        saved, missing, texts = {}, [], {}
        try:
            if p["video"]:
                saved = save_clip_depth(c, entry, meta, a.out, p, inp)
            else:
                for k, spec_ in (meta.get("outputs") or {}).items():
                    if spec_.get("text"):
                        texts[k] = to_float(node_text(entry, spec_["node"]))
                        continue
                    items = [x for x in node_items(entry, spec_["node"])
                             if str(x["filename"]).lower().endswith(spec_["ext"])]
                    if not items:
                        missing.append(k)
                        continue
                    c.download_view(items[0], p["files"][k])
                    saved[k] = p["files"][k]
        except (c.ComfyError, OSError, ValueError) as e:
            final("failed", f"download failed: {e}; the outputs are in ComfyUI's output folder (film-lab/{wid}*)",
                  usage, cat="download failed")
            print(f"DOWNLOAD FAILED ({e}); the outputs are in ComfyUI's output folder (film-lab/{wid}*)",
                  file=sys.stderr)
            return c.FAILED
        main_key = "depth" if wid == "da3" else "glb"
        if not p["video"] and main_key in missing:
            final("failed", f"no {main_key} in the prompt's history outputs", usage, cat="no output")
            print(f"the prompt finished but its history lists no {main_key} output", file=sys.stderr)
            return c.FAILED
        if missing:
            c.warn(f"no {', '.join(missing)} in the prompt's history outputs (the rest is saved)")
        sidecar = {
            "tool": "tools/comfy/comfy.py", "workflow": wid, "model": model, "workflow_file_sha256": wf_sha,
            "graph_sha256": gsha, "prompt_id": pid, "req": rid, "input": inp, "plate": p.get("plate"),
            "params": {k: p[k] for k in ("detail", "edge", "refine", "fov", "work_px") if k in p},
            "files": {k: os.path.basename(v) for k, v in saved.items()} if not p["video"] else saved,
            "licence": meta.get("licence"), "models": models_info(models), "comfyui": comfy_info(c, stats),
            "gpu_seconds": gpu, "wall_seconds": round(wall, 1), "created": c.ark.utc_now(), "graph": graph,
        }
        if wid in ("moge", "moge-pano"):
            counts = c.mesh3d().glb_counts(a.out) if os.path.isfile(a.out) else None
            sidecar["mesh"] = counts
            sidecar["image_size"] = list(p["size"])
            if wid == "moge":
                sidecar.update(fov_x_deg=texts.get("fov_x_deg"), fov_y_deg=texts.get("fov_y_deg"),
                               focal_px=texts.get("focal_px"))
            sidecar["next"] = f"python tools/env/env.py mesh {a.out} --out {stem_of(a.out)}_env.glb"
        if p["video"]:
            c.write_json_atomic(os.path.join(a.out, "depth.json"), dict(saved["depth_json"], **{
                k: v for k, v in sidecar.items() if k not in ("files",)}))
        else:
            c.write_json_atomic(a.out + ".json", sidecar)
        final("ok", "", usage)
        job_done(c, a)
        if hook:
            if wid in ("moge", "moge-pano") and os.path.isfile(a.out):
                hook.rv.step(os.path.splitext(os.path.basename(a.out))[0], glb=a.out, stats=sidecar.get("mesh") or {})
            imgs = [] if p["video"] else [{"label": os.path.basename(v), "image": v} for k, v in saved.items()
                                          if v.lower().endswith(".png")]
            hook.finish(imgs, gpu_s=gpu, message=f"{gpu:g} GPU s")
        if p["video"]:
            print(f"saved {saved['depth_json']['frames']} depth frames -> {a.out}/depth/ + depth.json ({gpu:g} GPU s)")
        else:
            extra = (f" · fov_x {sidecar.get('fov_x_deg')}° fov_y {sidecar.get('fov_y_deg')}°" if wid == "moge" else "")
            print(f"saved {', '.join(os.path.basename(v) for v in saved.values())} + {os.path.basename(a.out)}.json"
                  f" ({gpu:g} GPU s){extra}")
            if sidecar.get("next"):
                print(f"next: {sidecar['next']}")
        return 0
    except BaseException as e:
        if not state["logged"]:
            if isinstance(e, c.ark.Interrupted):
                final("interrupted", f"{e} ({c.stop_prompt(pid)})", f"gpu_s={round(time.monotonic() - t0, 1)}",
                      cat="stopped")
            else:
                final("failed", c.ark.err_note(e), cat=f"error ({type(e).__name__})")
        raise


def save_clip_depth(c, entry, meta, out, p, inp):
    """Download every depth frame of a da3 --video run, align them into one range, write <out>/depth/NNNN.png."""
    items = [x for x in node_items(entry, meta["outputs"]["depth"]["node"]) if str(x["filename"]).lower().endswith(".png")]
    if not items:
        raise ValueError("no depth frames in the prompt's history outputs")
    raw = os.path.join(out, ".raw")
    os.makedirs(raw, exist_ok=True)
    frames = []
    try:
        for i, it in enumerate(sorted(items, key=lambda x: str(x["filename"])), 1):
            dst = os.path.join(raw, f"{i:04d}.png")
            c.download_view(it, dst)
            frames.append(read_gray16(dst))
        aligned, fit = stabilize_depth(frames)
        dd = os.path.join(out, "depth")
        os.makedirs(dd, exist_ok=True)
        for i, f in enumerate(aligned, 1):
            write_gray16(os.path.join(dd, f"{i:04d}.png"), f)
    finally:
        shutil.rmtree(raw, ignore_errors=True)
    info = {"relative": True, "near": "white", "bit_depth": 16, "frames": len(aligned), "source": p["src"],
            "source_sha256": inp["sha256"], "normalization": "DA3Render min_max per frame, aligned frame to frame "
            "(robust least squares) and mapped to one range (0.5/99.5 percentiles)", "align": fit,
            "grade_hint": f"python tools/compose/grade.py <clip frames> <OUT> --style styles/<id> --depth {out}/depth "
                          "--depth-range NEAR FAR (relative depth: take the range from the Blender shot)"}
    return {"depth": "depth", "depth_json": info}
