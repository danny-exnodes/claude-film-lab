"""`comfy.py run mesh-solid` (meta "module": "mesh_solid"), loaded by tools/comfy/comfy.py on use (#201).

  python tools/comfy/comfy.py run mesh-solid --mesh <asset>_raw_v<NN>.glb --out <asset>_solid_v<NN>.glb
                     [--remesh-res 512] [--fill 20] [--holes 0.03] [--drop-small 0.01] [--revoxel RES]
                     (--ledger L.csv | --no-ledger) [--dry-run] [--review BUILD] [--keep-models] [--timeout S]

A mesh soup (the raw GLB of Pixal3D / TRELLIS.2 / Hunyuan3D: many shells, open edges, double walls) -> ONE closed
shell, with ComfyUI core mesh nodes only and no model weights:
  Load3D -> Get3DComponents -> RemeshMesh (sign_mode solid: a global inside/outside cut, --fill = the cost of closing
  an opening, --remesh-res = the voxel grid: 256 ~ 100k faces, 512 ~ 1M) -> FillHoles (holes up to --holes perimeter)
  -> GetMeshInfo -> SaveGLB.
The graph is the one the lab's experiment ran over the API (out/_v2-lab/b1/zhulong/geo: 2 s at 256 and 512, 4 s at
1024, one piece, no open edge). It left ~100 edges shared by more than two faces where two sheets touch: not yet
manifold. For a manifold hero mesh re-voxel the result in Blender (`blender.py mesh-prep`, the experiment's way), or
try --revoxel RES: a second RemeshMesh pass (sign_mode sdf, manifold dual contouring) after FillHoles. That pass has
NOT been run on the lab PC yet (tools/comfy/README.md, "mesh-solid").
The texture of the input does not survive a remesh: the result is geometry (bake onto it later).
The input GLB is uploaded to ComfyUI's input/3d folder under a per-run name, with a 4 px white PNG that Load3D wants
as its viewport image. RemeshMesh runs on the GPU: the run takes the lab's GPU lock like every `comfy.py run`.
Output: <out>.glb (never replaced) + <out>.glb.json (settings, input sha256 and counts, mesh counts, GetMeshInfo's
text, graph, GPU seconds, next step). Ledger: kind image, model comfy:mesh-solid, cost 0. Exit codes, --review,
--resume, server-down handling: as every `comfy.py run`.
"""
import os, struct, sys, time, uuid, zlib

HERE = os.path.dirname(os.path.abspath(__file__))


def stub_png():
    """A 4x4 white RGB PNG (stdlib): Load3D only loads its viewport images, the mesh graph never reads them."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = (b"\x00" + b"\xff" * 12) * 4
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def upload_file(c, data, name, subfolder=""):
    """POST /upload/image of `data` as `name` into ComfyUI's input/<subfolder>. -> the name a node takes."""
    fields = {"type": "input", "overwrite": "false"}
    if subfolder:
        fields["subfolder"] = subfolder
    mime = "image/png" if name.lower().endswith(".png") else "application/octet-stream"
    body, ctype = c.multipart(fields, "image", name, data, mime)
    r = c.call("POST", "/upload/image", raw=body, ctype=ctype, timeout=c.UPLOAD_TIMEOUT)
    got = r.get("name") or name
    return f"{r['subfolder']}/{got}" if r.get("subfolder") else got


def plan(c, a, meta, wid, geo):
    other = geo.generic_flags(a)
    if a.image:
        other.insert(0, "--image")
    if other:
        c.refuse(f"{wid} closes a mesh: {', '.join(other)} belong to the other workflows (its inputs: --mesh, "
                 "--remesh-res, --fill, --holes, --drop-small, --revoxel)")
    if not a.mesh:
        c.refuse(f"{wid} needs --mesh IN.glb: the raw mesh to close (the GLB of pixal3d, trellis2 or hunyuan3d)")
    if not (os.path.isfile(a.mesh) and os.access(a.mesh, os.R_OK)):
        c.refuse(f"no such file: {a.mesh}")
    if not a.mesh.lower().endswith(".glb"):
        c.refuse(f"--mesh {a.mesh}: a .glb is expected (Get3DComponents also reads gltf/obj/stl: convert it first)")
    counts = c.mesh3d().glb_counts(a.mesh)
    if counts is None or not counts["tris"]:
        c.refuse(f"--mesh {a.mesh}: not a readable GLB with triangles")
    if not a.out.lower().endswith(".glb"):
        c.refuse(f"--out {a.out}: {wid} saves a GLB: name it <asset>_solid_v<NN>.glb")
    if os.path.abspath(a.out) == os.path.abspath(a.mesh):
        c.refuse("--out is the input mesh: the source is never replaced (versions only go up)")
    c.ark.guard_output(a.out)
    if os.path.exists(a.out + ".json"):
        c.refuse(f"sidecar exists: {a.out}.json (versions only go up)")
    d, lim, r = meta["defaults"], meta["limits"], meta["resolution"]
    p = {"res": a.remesh_res if a.remesh_res is not None else r["default"],
         "fill": float(a.fill if a.fill is not None else d["fill"]),
         "holes": float(a.holes if a.holes is not None else d["holes"]),
         "drop_small": float(a.drop_small if a.drop_small is not None else d["drop_small"]),
         "revoxel": a.revoxel, "counts": counts}
    for key, flag in (("res", "--remesh-res"), ("revoxel", "--revoxel")):
        if p[key] is not None and not r["min"] <= p[key] <= r["max"]:
            c.refuse(f"{flag} {p[key]}: {r['min']}..{r['max']} (the voxel grid: 256 ~ 100k faces, 512 ~ 1M)")
    for key, flag in (("fill", "--fill"), ("holes", "--holes"), ("drop_small", "--drop-small")):
        lo, hi = lim[key]
        if not lo <= p[key] <= hi:
            c.refuse(f"{flag} {p[key]:g}: {lo:g}..{hi:g}")
    e = meta.get("estimate") or {}
    grid = max(p["res"], p["revoxel"] or 0)
    p["estimate"] = float(e.get("seconds", 15)) * (2 if p["revoxel"] else 1) * max(1.0, (grid / 1024) ** 3)
    return p


def fill_graph(c, template, meta, wid, p, mesh, stub):
    v = {"mesh": mesh, "res": p["res"], "fill": p["fill"], "holes": p["holes"], "drop_small": p["drop_small"],
         "prefix": f"film-lab/{wid}"}
    if p["revoxel"]:
        v["revoxel"] = p["revoxel"]
    else:
        v["drop"] = ["revoxel"]
    g = c.build_graph(template, meta, v)
    img = g[meta["stub_node"]]["inputs"]["image"]
    for k in ("image", "mask", "normal"):
        img[k] = stub
    bad = c.disallowed(g) or c.dangling(g)
    if bad:
        c.refuse(f"{wid}: filled graph is not runnable: {', '.join(bad)}")
    return g


def describe(c, graph, meta, lock):
    d, r, e = meta["defaults"], meta["resolution"], meta.get("estimate") or {}
    print(f"  inputs: --mesh IN.glb (a raw mesh soup) · --remesh-res {r['min']}..{r['max']} (default {r['default']}) · "
          f"--fill (default {d['fill']:g}) · --holes (default {d['holes']:g}) · --drop-small (default "
          f"{d['drop_small']:g}) · --revoxel RES (a second, manifold pass; not measured yet)")
    print("  constraints: one .glb, geometry only (the texture does not survive a remesh) · no model weights"
          + (f" · {e['note']}" if e.get("note") else ""))
    print(f"  licence: {meta.get('licence', '?')}")
    print(f"  graph: {len(graph)} nodes · verified against a live /object_info: "
          f"{'yes' if meta.get('verified') else 'no (unverified)'}")


def run(c, a, wid, template, meta, wf_sha):
    geo = c.comfy_module("geometry")
    p = plan(c, a, meta, wid, geo)
    c.ledger_args(a)
    graph = fill_graph(c, template, meta, wid, p, "<mesh>", "<stub>")
    plan_sha = c.graph_sha(graph)           # placeholder upload names: the same for every run of the same command
    c.resume_check(a, plan_sha)
    models = c.model_entries(graph, c.load_lock())
    model = meta.get("ledger_model") or c.MODEL_PREFIX + wid
    est = p["estimate"]
    knobs = (f"grid {p['res']} · fill {p['fill']:g} · holes {p['holes']:g} · drop-small {p['drop_small']:g}"
             + (f" · revoxel {p['revoxel']} (sdf, manifold: not measured yet)" if p["revoxel"] else ""))
    print(f"workflow {wid} ({model}) · {len(graph)} nodes · {knobs}")
    print(f"input {a.mesh}: {p['counts']['verts']} verts, {p['counts']['tris']} tris, "
          f"{os.path.getsize(a.mesh) / 1e6:.1f} MB -> one closed shell (geometry only)")
    print("models: none (ComfyUI core mesh nodes)")
    print(f"estimate ~{est:.0f} s of GPU (estimate)")
    print(f"licence: {meta.get('licence', '?')}")
    c.auto_timeout(a, est)
    if a.dry_run:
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
    c.out_gate(a, 1, (64, 64), extra_mb=c.MESH_MB)          # #175: path + disk before the GPU queue
    c.hold_gpu(wid)
    c.recheck_outputs(a)
    rid = c.ark.new_req()
    sha = c.sha256_file(a.mesh)
    try:
        with open(a.mesh, "rb") as f:
            up_mesh = upload_file(c, f.read(), f"film-lab_{rid[:12]}_mesh.glb", "3d")
        up_stub = upload_file(c, stub_png(), f"film-lab_{rid[:12]}_stub.png")
    except (c.ComfyError, OSError) as e:
        c.refuse(f"upload failed ({e}); nothing queued, no ledger row")
    inp = {"path": a.mesh, "sha256": sha, "bytes": os.path.getsize(a.mesh), "mesh": p["counts"],
           "uploaded": up_mesh, "stub": up_stub}
    graph = fill_graph(c, template, meta, wid, p, up_mesh, up_stub)
    gsha = c.graph_sha(graph)
    pid = str(uuid.uuid4())
    client_id = "film-lab-" + rid[:12]
    req = {"kind": "image", "model": model, "size": f"{p['res']}x{p['res']}", "count": 1, "out": a.out,
           "task_id": pid}
    tag = "; ".join(x for x in (f"res={p['res']}; fill={p['fill']:g}; holes={p['holes']:g}; "
                                f"drop_small={p['drop_small']:g}"
                                + (f"; revoxel={p['revoxel']}" if p["revoxel"] else ""), c.resume_tag(a)) if x)
    c.ark.make_out_dir(a.out)
    hook = None
    c.ark.reserve(a, req, rid, tag=tag)
    t0 = time.monotonic()
    state = {"logged": False}
    if not a.keep_models:
        c.GPU_HOLD.callback(c.free_models)

    def final(status, note="", usage="", cat=None):
        if not state["logged"]:
            c.ark.log_row(a, req, rid, status, "; ".join(x for x in (tag, note) if x), usage=usage)
            state["logged"] = True
            if status != "ok":
                c.job_status(a, status, cat or status)
            if hook and status != "ok":
                hook.failed(f"{status}: {cat}" if cat else status)

    try:
        hook = geo.review_hook(c, a, wid, "model", f"comfy-{wid}")
        if hook:
            hook.key = f"comfy-{pid}"
            hook.start(f"{wid} · {knobs} · ~{est:.0f} s GPU (estimate)")
        res = c.queue_and_wait(a, graph, pid=pid, client_id=client_id, rid=rid, final=final, est=est, hook=hook,
                               t0=t0, job={"seed": None, "inputs": {a.mesh: sha}, "plan_sha256": plan_sha})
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
        if counts is None:
            c.warn(f"{a.out} is not a readable GLB (kept as downloaded)")
        nxt = [f"python tools/blender/blender.py mesh-check {a.out}",
               f"python tools/blender/blender.py mesh-prep {a.out} --out <dir>   (re-voxel: manifold, then quads)"]
        sidecar = {
            "tool": "tools/comfy/comfy.py", "workflow": wid, "model": model, "workflow_file_sha256": wf_sha,
            "graph_sha256": gsha, "prompt_id": pid, "req": rid,
            "params": {k: p[k] for k in ("res", "fill", "holes", "drop_small", "revoxel")},
            "input": inp, "mesh": counts, "mesh_info": geo.node_text(entry, meta.get("info_node", "5")),
            "bytes": os.path.getsize(a.out), "licence": meta.get("licence"), "models": [],
            "comfyui": geo.comfy_info(c, stats), "gpu_seconds": gpu, "wall_seconds": round(wall, 1), "output": item,
            "created": c.ark.utc_now(), "next": nxt, "graph": graph,
        }
        c.write_json_atomic(a.out + ".json", sidecar)
        c.job_done(a)
        final("ok", "", usage)
        if hook:
            geo.publish_glb(c, hook, os.path.splitext(os.path.basename(a.out))[0], a.out, counts)
            hook.finish([], gpu_s=gpu, message=f"{gpu:g} GPU s")
        n = f"{counts['verts']} verts, {counts['tris']} tris, " if counts else ""
        print(f"saved {a.out} ({n}{gpu:g} GPU s) + {os.path.basename(a.out)}.json")
        print(f"next: {nxt[0]}\n      {nxt[1]}")
        return 0
    except BaseException as e:
        if not state["logged"]:
            if isinstance(e, c.ark.Interrupted):
                final("interrupted", f"{e} ({c.stop_prompt(pid)})", f"gpu_s={round(time.monotonic() - t0, 1)}",
                      cat="stopped")
            else:
                final("failed", c.ark.err_note(e), cat=f"error ({type(e).__name__})")
        raise
