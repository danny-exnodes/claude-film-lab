"""blender.py subcommands for a creature's Hunyuan3D blank kept as the sculpture (phôi là chính, issue #97), loaded by
tools/blender/blender.py as a CLI module (add_parsers). The blank keeps 100 % of its detail: these commands clean,
label and rig it, they never remesh or smooth it.

  python tools/blender/blender.py mesh-clean <raw.glb> --out <dir> [--min-island 0.002] [--merge-dist 3e-5]
                                  [--keep-zone zones.json [--keep-min-verts 30]]
                                  [--hole-sides 24 | --no-fill] [--concept c.png] [--turntable [--stills front,34,side]
                                  [--frames N] [--front DEG]] [--dry-run] [--timeout S] [--review BUILD]
        Blender (tools/blender/meshclean.py, CPU): loose debris dropped, doubles merged, holes filled, normals out;
        no remesh, no smoothing; --keep-zone: small loose parts whose centre lies in a zone of zones.json (the head:
        whiskers, mane locks) are kept, not dropped as debris (#223) -> <name>_clean.glb/.blend + clean.json; on
        the CPU side clean_report.json (mesh report
        raw vs clean, dropped share, silhouette IoU raw/clean/concept, warnings) and compare.png. The GPU lock only
        for the --turntable render (a clay turntable of the clean mesh); the clean itself never holds it.
  python tools/blender/blender.py mesh-regions <clean.glb> --out <dir> [--radius 0.075] [--voxel auto|SIZE]
                                  [--thin 0.035] [--zones zones.json] [--max-clumps 80] [--spacing S] [--concept c.png]
                                  [--dry-run] [--review BUILD]
        no Blender, no GPU (numpy + scipy, tools/blender/phoi.py): distance of every vertex to the core body (the
        solid opened by a ball of --radius), regions (thin = farther than --thin; --zones splits them by box/near),
        clumps (connected pieces cut about --spacing wide) -> regions.npz (V, F, d, label, clump, root, names; Blender
        axes), regions.json, regions_preview.glb (vertex colours), regions_sheet.png, landmarks_guess.json (a first
        rig.json to edit).
  python tools/blender/blender.py auto-rig <clean.blend|clean.glb> --regions <dir>/regions.npz
                                  (--landmarks rig.json | --landmarks-from bones.json) --out <dir> [--spine-seg S]
                                  [--chain-bones 4] [--topk 4] [--frames 48] [--no-test-actions] [--dry-run]
                                  [--timeout S] [--review BUILD]
        numpy plan (rig_plan.npz/.json: spine B-spline weights, head/jaw, limbs with IK, tail, spring chains for the
        hair clumps; refused before Blender when a vertex is unweighted, weights do not sum to 1, more than --topk
        influences, a landmark lies outside the mesh, a bone has zero length), then Blender (tools/blender/autorig.py,
        CPU, no render, no GPU lock): armature + vertex groups on the full-detail mesh, four test actions with their
        sanity metrics (slide_mm, max_bend_deg, edge_stretch_p99/max) -> <name>_rig.blend + rig_report.json.
        --landmarks-from takes a UniRig skeleton dumped by tools/geo3d/geo3d.py rig auto (bones.json).

rig.json (landmarks, Blender axes Z up, front -Y, metres): {"version": 1, "units": "m", "front": "-Y", "spine": [[x,y,z],
...] (head end first), "head": {"pivot", "tip"}, "jaw": {"hinge", "tip"} | null, "limbs": [{"name", "joints": [3-4
points: hip, knee, ankle[, toe]], "pole": [x,y,z] | null}], "toes": [{"limb", "joints"}] | null, "tail": [[x,y,z], ...]
| null, "chains": {"regions": [names], "max_per_region": 20}}. zones.json: {"thin": 0.035, "zones": [{"name": "mane",
"box": {"y": [lo, hi], "z": [lo, hi]}} | {"name", "near": [x, y, z, r]}, "chain": true]}.
Exit codes as blender.py: 0 ok · 1 Blender failed · 2 refused before anything was written.
"""
import importlib.util
import json
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MESHCLEAN = os.path.join(HERE, "meshclean.py")
AUTORIG = os.path.join(HERE, "autorig.py")
CLEAN_STILLS = "front,34,side"
PALETTE = [(230, 25, 75), (60, 180, 75), (255, 225, 25), (0, 130, 200), (245, 130, 48), (145, 30, 180),
           (70, 240, 240), (240, 50, 230), (210, 245, 60), (250, 190, 212), (0, 128, 128), (170, 110, 40)]
BODY_GREY = (150, 150, 150)
_PHOI = None


def phoi():
    global _PHOI
    if _PHOI is None:
        sp = importlib.util.spec_from_file_location("film_blender_phoi", os.path.join(HERE, "phoi.py"))
        _PHOI = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(_PHOI)
    return _PHOI


def clean_name(bl, glb):
    """'than-long_raw_v02.glb' -> 'than-long_v02' (files <name>_clean.glb)."""
    return bl.prep_name(glb)


def rig_name(src):
    """'than-long_v02_clean.blend' -> 'than-long_v02' (files <name>_rig.blend)."""
    stem = os.path.splitext(os.path.basename(str(src)))[0]
    return re.sub(r"_clean$", "", stem) or stem


def utf8_stdio():
    """A Windows pipe (cp1252) must not crash on the Vietnamese action labels (same block as comfy.py main)."""
    import sys
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass


def show(cmd):
    return " ".join(f'"{c}"' if " " in c else c for c in cmd)


def need_numpy(bl):
    try:
        import numpy  # noqa: F401
        import scipy  # noqa: F401
    except ImportError as e:
        raise bl.Refused(f"mesh-regions/auto-rig need numpy and scipy ({e})")


# ------------------------------------------------------------------ mesh-clean
def frame_masks(mc, meshes, view, size=512, pad=4):
    """Silhouettes of several meshes in ONE orthographic frame (the bounds of the first mesh's main part): the clean
    mesh keeps every vertex where it was, so raw vs clean is compared pixel for pixel, never re-normalised."""
    import numpy as np
    from PIL import Image, ImageDraw
    V0, F0 = mc.main_part(np.asarray(meshes[0][0], np.float64), np.asarray(meshes[0][1]))
    P0 = mc.project(V0[np.unique(F0)] if len(F0) else V0, view)
    lo, hi = P0.min(0), P0.max(0)
    span = float(max(hi - lo)) or 1.0
    s = (size - 2 * pad) / span
    w = int(np.ceil((hi[0] - lo[0]) * s)) + 2 * pad + 1
    h = int(np.ceil((hi[1] - lo[1]) * s)) + 2 * pad + 1
    out = []
    for V, F in meshes:
        P = mc.project(np.asarray(V, np.float64), view)
        X, Y = (P[:, 0] - lo[0]) * s + pad, (hi[1] - P[:, 1]) * s + pad
        img = Image.new("L", (w, h), 0)
        d = ImageDraw.Draw(img)
        for t in np.stack([X[F], Y[F]], axis=-1).round(2).tolist():
            d.polygon([tuple(q) for q in t], fill=255, outline=255)
        out.append(np.asarray(img) > 0)
    return out


def keep_zone_args(a, bl):
    """--keep-zone zones.json [--keep-min-verts N] for meshclean.py / meshprep.py ([] without it); Refused when the
    file is not a zones.json with at least one zone (#223)."""
    if not getattr(a, "keep_zone", None):
        return []
    try:
        with open(a.keep_zone, encoding="utf-8") as f:
            spec = phoi().parse_zones(json.load(f))
    except OSError as e:
        raise bl.Refused(f"--keep-zone {a.keep_zone}: cannot read it ({e})")
    except (ValueError, TypeError, AttributeError) as e:
        raise bl.Refused(f"--keep-zone {a.keep_zone}: {e}")
    if not spec["zones"]:
        raise bl.Refused(f"--keep-zone {a.keep_zone}: no zone in it")
    if not 1 <= a.keep_min_verts <= 10000000:
        raise bl.Refused("--keep-min-verts must be 1..10000000")
    return ["--keep-zone", os.path.abspath(a.keep_zone), "--keep-min-verts", str(a.keep_min_verts)]


def cmd_mesh_clean(a, bl):
    mc = bl._load_meshcheck()
    if not 0 <= a.min_island < 0.5:
        raise bl.Refused("--min-island must be 0 (keep every loose part) .. 0.5 (share of the vertices)")
    if not 0 <= a.merge_dist < 1:
        raise bl.Refused("--merge-dist must be >= 0 and small (mesh units; default 3e-5)")
    if not 0 <= a.hole_sides <= 10000:
        raise bl.Refused("--hole-sides must be 0..10000 (0 = fill no hole)")
    if a.frames is not None and a.frames < 2:
        raise bl.Refused("--frames must be at least 2")
    look = a.look or "clay"
    if look not in bl.spec.look_ids():
        raise bl.Refused(f"--look {look!r} is not one of {', '.join(bl.spec.look_ids())}")
    stills = bl.stills_arg(a.stills)
    V, F, info = bl.read_mesh(mc, a.glb)
    concept = bl.concept_arg(mc, a.concept)
    bl.check_out_dir(a.out)
    name = clean_name(bl, a.glb)
    blender = bl.blender_or_fail(a.dry_run)
    sides = 0 if a.no_fill else a.hole_sides
    cmd = [blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P", MESHCLEAN, "--",
           "--glb", os.path.abspath(a.glb), "--out", os.path.abspath(a.out), "--name", name,
           "--min-island", f"{a.min_island:g}", "--merge-dist", f"{a.merge_dist:g}", "--hole-sides", str(sides)]
    cmd += keep_zone_args(a, bl)
    tt_out = os.path.join(a.out, "turntable")
    if a.dry_run:
        print(show(cmd))
        if a.turntable:
            print(f"then (GPU lock): turntable {os.path.join(a.out, name + '_clean.glb')} --look {look} --stills "
                  f"{','.join(stills) or 'none'} --out {tt_out}")
        print(f"then (CPU): clean_report.json, silhouette_raw.png, silhouette_clean.png, compare.png in {a.out}")
        return 0
    raw = mc.mesh_stats(V, F)
    print(bl.mesh_line("raw", raw))
    hook = bl.review_hook(a, kind="model", subject=name)
    with bl.claim_out(a.out):
        rep = bl.with_review(hook, f"mesh-clean {name}",
                             lambda: _clean_claimed(a, bl, mc, cmd, name, look, stills, (V, F, info, raw), concept,
                                                    tt_out, hook))
    st = rep["clean"]["stats"]
    print(bl.mesh_line("clean", st) + f" · dropped {rep['dropped_share']:.1%} of the vertices")
    print(f"raw vs clean: silhouette IoU {rep['iou_raw_clean']:.3f}")
    for k in ("raw", "clean"):
        if rep["silhouette"].get(k):
            print(bl.iou_line(k, rep["silhouette"][k]))
    for w in rep["warnings"]:
        print(f"WARNING: {w}")
    print(f"mesh-clean {name} -> {a.out} (clean_report.json, {rep['clean']['glb']}, {rep['clean']['blend']}, "
          "compare.png" + (", turntable/" if a.turntable else "") + ")")
    return 0


def _clean_claimed(a, bl, mc, cmd, name, look, stills, raw_mesh, concept, tt_out, hook):
    V, F, info, raw = raw_mesh
    tt = None

    def run_clean():
        if hook:
            hook.update(0.05, "clean in Blender", force=True)
        rc, _, tail = bl.run_blender(cmd, a.timeout)
        if rc != 0:
            raise bl.Failed(f"Blender exited with {rc}:\n" + "\n".join(tail[-15:]))
        try:
            with open(os.path.join(a.out, "clean.json"), encoding="utf-8") as f:
                cj = json.load(f)
            return cj, os.path.join(a.out, cj["files"]["glb"])
        except (OSError, ValueError, KeyError, TypeError):
            raise bl.Failed(f"Blender finished but wrote no readable {os.path.join(a.out, 'clean.json')}")

    cj, glb = run_clean()                  # meshclean.py: CPU work, no GPU lock (#115)
    if a.turntable:                        # the turntable takes the GPU lock itself (render_into)
        if hook:
            hook.update(0.3, "clay turntable", force=True)
        seconds = a.frames / bl.TURNTABLE_FPS if a.frames is not None else 4.0
        data = bl.turntable_spec(glb, look, seconds, stills=stills, front=a.front, engine=a.engine)
        errors = bl.spec.validate(data, os.getcwd())
        if errors:
            raise bl.Failed("turntable: " + "; ".join(errors))
        os.makedirs(tt_out)
        import argparse
        ns = argparse.Namespace(cmd="turntable", asset=glb, out=tt_out, dry_run=False, preview=a.preview,
                                size=None, samples=a.samples, timeout=a.timeout)
        path, extra, ff, mp4 = bl._turntable_files(ns, data)
        tt = bl._turntable_render(ns, look, stills, path, data["engine"], extra, ff, mp4, name + "_clean", None)
    try:
        cV, cF, _ = mc.read_glb(glb)
    except mc.GlbError as e:
        raise bl.Failed(f"{glb}: {e}")
    cst = mc.mesh_stats(cV, cF)
    sil_raw, sil_clean = frame_masks(mc, [(V, F), (cV, cF)], bl.MESH_VIEW)
    bl.save_mask(sil_raw, os.path.join(a.out, "silhouette_raw.png"))
    bl.save_mask(sil_clean, os.path.join(a.out, "silhouette_clean.png"))
    rc_cmp = {"iou": round(mc.iou(sil_raw, sil_clean), 4)}
    cmp = {k: (mc.compare(concept, m) if concept is not None else None) for k, m in (("raw", sil_raw),
                                                                                    ("clean", sil_clean))}
    imp = (cj.get("stages") or {}).get("import") or {}
    isl = (cj.get("stages") or {}).get("islands") or {}
    dropped = (isl.get("removed_verts") or 0) / max(1, imp.get("verts") or raw["verts_in_file"] or 1)
    warns = []
    if dropped > 0.06:
        warns.append(f"dropped {dropped:.1%} of the vertices as loose parts (> 6 %): thin parts broke off "
                     "(check the compare sheet; lower --min-island to keep them)")
    if rc_cmp["iou"] < 0.98:
        warns.append(f"shape changed: silhouette IoU raw vs clean {rc_cmp['iou']:.3f} < 0.98")
    if cj.get("max_shift", 0) > max(a.merge_dist, 1e-9) * 1.01:
        warns.append(f"a kept vertex moved {cj['max_shift']:.3g} (> --merge-dist {a.merge_dist:g})")
    warns += [f"blender: {n}" for n in cj.get("notes") or []]
    warns += [f"clean vs concept: {w}" for w in mc.warnings(cst, cmp["clean"])
              if w.startswith(("silhouette IoU", "proportions"))]       # loose parts/holes: reported in the stats
    tiles = [("concept", a.concept)] if concept is not None else []
    diff = mc.mask_image(sil_clean)
    diff[sil_raw & ~sil_clean] = (240, 140, 40)
    diff[sil_clean & ~sil_raw] = (40, 200, 230)
    tiles += [("raw silhouette", sil_raw), (f"raw vs clean IoU {rc_cmp['iou']:.3f}", diff)]
    if cmp["clean"]:
        tiles.append((f"clean vs concept IoU {cmp['clean']['iou']:.3f}",
                      mc.overlay(concept, sil_clean, mirrored=cmp["clean"]["mirrored"])))
    tiles += [(f"clay {v}", os.path.join(tt_out, f"still_{v}.png")) for v in stills if tt]
    fin = (cj.get("stages") or {}).get("final") or {}
    mc.compare_sheet(os.path.join(a.out, "compare.png"), tiles,
                     title=f"{name}: raw {raw['tris']} tris -> clean {fin.get('tris', cst['tris'])} tris, "
                           f"{fin.get('non_manifold_edges', '?')} non-manifold edges left")
    tt_info = tt[0] if tt else None
    report = {
        "tool": "tools/blender/blender.py mesh-clean", "name": name,
        "raw": {"glb": os.path.abspath(a.glb), "glb_sha256": bl.sha256(a.glb), "glb_info": info, "stats": raw},
        "clean": {"glb": cj["files"]["glb"], "blend": cj["files"].get("blend"), "stats": cst, "blender": cj},
        "params": {"min_island": a.min_island, "merge_dist": a.merge_dist, "hole_sides": 0 if a.no_fill
                   else a.hole_sides, "view": bl.MESH_VIEW},
        "dropped_share": round(dropped, 5), "iou_raw_clean": rc_cmp["iou"],
        "concept": os.path.abspath(a.concept) if a.concept else None, "silhouette": cmp,
        "files": {"silhouette_raw": "silhouette_raw.png", "silhouette_clean": "silhouette_clean.png",
                  "sheet": "compare.png", "turntable": "turntable/" if tt else None},
        "turntable": ({"mp4": (tt_info.get("mp4") or {}).get("file"), "stills": [f"still_{v}.png" for v in stills],
                       "engine": tt_info.get("engine")} if tt_info else None),
        "warnings": warns,
        "next": "python tools/blender/blender.py mesh-regions <clean.glb> --out <dir> (then auto-rig)",
    }
    bl.write_json(os.path.join(a.out, "clean_report.json"), report)
    renders = list(tt[1]) if tt else []
    renders.append({"label": f"{name} compare", "image": os.path.join(a.out, "compare.png"), "engine": "blender"})
    bl.publish_glb_step(hook, f"{name}_clean", glb, {"verts": cst["verts"], "tris": cst["tris"]})
    return report, renders


# ------------------------------------------------------------------ mesh-regions
def region_colors(label, names):
    import numpy as np
    pal = np.array([BODY_GREY] + [PALETTE[(i - 1) % len(PALETTE)] for i in range(1, len(names))], np.uint8)
    return pal[np.asarray(label, np.int64)]


def region_sheet(mc, path, V_gl, F, label, names, title):
    """Front and side silhouettes coloured by region (body grey under, regions over) + a legend row."""
    import numpy as np
    from PIL import Image, ImageDraw
    cols = region_colors(label, names)
    tiles = []
    for view in ("front", "side"):
        P = mc.project(V_gl, view)
        lo, hi = P.min(0), P.max(0)
        span = float(max(hi - lo)) or 1.0
        s = 500 / span
        X, Y = (P[:, 0] - lo[0]) * s + 6, (hi[1] - P[:, 1]) * s + 6
        w, h = int((hi[0] - lo[0]) * s) + 13, int((hi[1] - lo[1]) * s) + 13
        img = Image.new("RGB", (w, h), (30, 30, 32))
        d = ImageDraw.Draw(img)
        fl = np.asarray(label)[F].max(1)
        for order in (False, True):                 # body first, the regions on top
            sel = np.nonzero((fl > 0) == order)[0]
            for t in sel:
                tri = F[t]
                c = tuple(int(x) for x in cols[tri[np.argmax(np.asarray(label)[tri])]])
                d.polygon([(float(X[k]), float(Y[k])) for k in tri], fill=c, outline=c)
        tiles.append((f"regions ({view})", img))
    legend = Image.new("RGB", (320, 26 * len(names) + 8), (30, 30, 32))
    d = ImageDraw.Draw(legend)
    for i, n in enumerate(names):
        c = BODY_GREY if i == 0 else PALETTE[(i - 1) % len(PALETTE)]
        d.rectangle([8, 8 + 26 * i, 28, 26 + 26 * i], fill=c)
        d.text((36, 10 + 26 * i), f"{i} {n} ({int((np.asarray(label) == i).sum())} verts)", fill=(230, 230, 230))
    tiles.append(("legend", legend))
    mc.compare_sheet(path, tiles, title=title)


def cmd_mesh_regions(a, bl):
    need_numpy(bl)
    P = phoi()
    import numpy as np
    mc = bl._load_meshcheck()
    if not os.path.isfile(a.glb):
        raise bl.Refused(f"no such file: {a.glb}")
    if a.radius <= 0 or a.thin <= 0:
        raise bl.Refused("--radius and --thin must be > 0")
    if a.max_clumps < 1:
        raise bl.Refused("--max-clumps must be >= 1")
    voxel = "auto" if str(a.voxel).strip().lower() == "auto" else None
    if voxel is None:
        try:
            voxel = float(a.voxel)
        except ValueError:
            voxel = -1.0
        if not voxel > 0:
            raise bl.Refused(f"--voxel {a.voxel!r}: auto or a size in the mesh's units (> 0)")
    spec = {"thin": a.thin, "zones": []}
    if a.zones:
        try:
            with open(a.zones, encoding="utf-8") as f:
                z = json.load(f)
            spec = P.parse_zones(dict(z, thin=z.get("thin", a.thin)))
        except OSError as e:
            raise bl.Refused(f"--zones {a.zones}: cannot read it ({e})")
        except ValueError as e:
            raise bl.Refused(f"--zones {a.zones}: {e}")
    concept = bl.concept_arg(mc, a.concept)
    try:
        V, F, info = P.load_mesh(a.glb)
    except mc.GlbError as e:
        raise bl.Refused(f"{a.glb}: {e}")
    vox = P.auto_voxel(V, a.radius) if voxel == "auto" else voxel
    pad = int(np.ceil(a.radius / vox)) + 3
    try:
        P.grid_for(V, vox, pad, a.max_voxels)
    except ValueError as e:
        raise bl.Refused(str(e))
    bl.check_out_dir(a.out)
    name = rig_name(a.glb)
    size = float(np.ptp(V, axis=0).max())
    spacing = a.spacing or size / 40.0
    if a.dry_run:
        print(f"mesh-regions {name}: {len(V)} verts, {len(F)} tris, size {size:.3g} · voxel {vox:.4g} (radius "
              f"{a.radius:g}, thin {spec['thin']:g}, {len(spec['zones'])} zone(s)) · clump spacing {spacing:.3g}")
        print(f"then: regions.npz, regions.json, regions_preview.glb, regions_sheet.png, landmarks_guess.json in "
              f"{a.out} (no Blender, no GPU)")
        return 0
    hook = bl.review_hook(a, kind="model", subject=name)
    with bl.claim_out(a.out):
        rep = bl.with_review(hook, f"mesh-regions {name}",
                             lambda: _regions_claimed(a, bl, P, mc, V, F, info, spec, voxel, spacing, name, concept,
                                                      hook))
    for r in rep["regions"]:
        print(f"region {r['id']} {r['name']}: {r['verts']} verts ({r['share']:.1%}), {r['clumps']} clump(s)")
    for n in rep["notes"]:
        print(f"WARNING: {n}")
    print(f"mesh-regions {name} -> {a.out} (regions.npz, regions.json, regions_preview.glb, regions_sheet.png, "
          f"landmarks_guess.json) in {rep['seconds']} s")
    return 0


def _regions_claimed(a, bl, P, mc, V, F, info, spec, voxel, spacing, name, concept, hook):
    import numpy as np
    t0 = time.time()
    if hook:
        hook.update(0.1, "distance to the core body", force=True)
    try:
        d, root, cinfo = P.core_distance(V, F, voxel=voxel, radius=a.radius, max_voxels=a.max_voxels)
    except ValueError as e:
        raise bl.Refused(str(e))
    label, names, chain = P.regions(V, d, spec)
    clump, counts = P.clumps(V, F, label, root, chain, spacing, a.max_clumps)
    lm = P.guess_landmarks(V, d, spec["thin"], names)
    np.savez_compressed(os.path.join(a.out, "regions.npz"), V=V.astype(np.float32), F=F.astype(np.int32),
                        d=d.astype(np.float32), label=label, clump=clump, root=root.astype(np.float32),
                        names=np.array(names), chain=np.array(chain), axes=np.array("blender_zup"))
    V_gl = P.to_gltf(V)
    mc.write_glb(os.path.join(a.out, "regions_preview.glb"), V_gl, F, colors=region_colors(label, names))
    region_sheet(mc, os.path.join(a.out, "regions_sheet.png"), V_gl, F, label, names,
                 f"{name}: {len(V)} verts · radius {a.radius:g} · thin {spec['thin']:g}")
    bl.write_json(os.path.join(a.out, "landmarks_guess.json"), lm)
    n = len(V)
    regs = [{"id": i, "name": nm, "chain": bool(chain[i]), "verts": int((label == i).sum()),
             "share": round(float((label == i).mean()), 5), "clumps": int(counts.get(i, 0))}
            for i, nm in enumerate(names)]
    rep = {"tool": "tools/blender/blender.py mesh-regions", "name": name, "glb": os.path.abspath(a.glb),
           "glb_sha256": bl.sha256(a.glb), "glb_info": info, "verts": n, "tris": int(len(F)), "axes": "blender_zup",
           "params": {"radius": a.radius, "voxel": cinfo["voxel"], "thin": spec["thin"], "zones": spec["zones"],
                      "max_clumps": a.max_clumps, "spacing": round(spacing, 6)},
           "core": cinfo, "regions": regs, "clumps": int(clump.max() + 1) if n else 0,
           "d": {"mean": round(float(d.mean()), 5), "p99": round(float(np.percentile(d, 99)), 5),
                 "max": round(float(d.max()), 5)},
           "concept": os.path.abspath(a.concept) if a.concept else None, "notes": list(cinfo["notes"]),
           "files": {"npz": "regions.npz", "preview": "regions_preview.glb", "sheet": "regions_sheet.png",
                     "landmarks": "landmarks_guess.json"},
           "next": "edit landmarks_guess.json into rig.json, then python tools/blender/blender.py auto-rig "
                   "<clean.blend> --regions regions.npz --landmarks rig.json --out <dir>",
           "seconds": round(time.time() - t0, 2)}
    bl.write_json(os.path.join(a.out, "regions.json"), rep)
    bl.publish_glb_step(hook, f"{name}_regions", os.path.join(a.out, "regions_preview.glb"),
                        {"verts": n, "tris": int(len(F))})
    return rep, [{"label": f"{name} regions", "image": os.path.join(a.out, "regions_sheet.png"), "engine": "numpy"}]


# ------------------------------------------------------------------ auto-rig
def load_regions(bl, path):
    import numpy as np
    if not os.path.isfile(path):
        raise bl.Refused(f"--regions {path}: no such file (python tools/blender/blender.py mesh-regions makes it)")
    try:
        z = np.load(path, allow_pickle=False)
        out = {k: z[k] for k in ("V", "F", "d", "label", "clump", "root", "names")}
    except (OSError, ValueError, KeyError) as e:
        raise bl.Refused(f"--regions {path}: not a regions.npz of mesh-regions ({type(e).__name__}: {e})")
    out["names"] = [str(x) for x in out["names"]]
    return out


def load_landmarks(bl, a):
    P = phoi()
    if bool(a.landmarks) == bool(a.landmarks_from):
        raise bl.Refused("give exactly one of --landmarks rig.json or --landmarks-from bones.json")
    path = a.landmarks or a.landmarks_from
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise bl.Refused(f"{path}: cannot read it ({type(e).__name__}: {e})")
    if a.landmarks_from:
        bones = data.get("bones") if isinstance(data, dict) else data
        try:
            return P.landmarks_from_bones(bones), path
        except (ValueError, KeyError, TypeError, IndexError) as e:
            raise bl.Refused(f"--landmarks-from {path}: {e}")
    return data, path


def cmd_auto_rig(a, bl):
    need_numpy(bl)
    P = phoi()
    import numpy as np
    if not os.path.isfile(a.src) or not a.src.lower().endswith((".blend", ".glb")):
        raise bl.Refused(f"{a.src}: give the clean mesh as an existing .blend or .glb (mesh-clean makes both)")
    if a.topk < 1 or a.topk > 8:
        raise bl.Refused("--topk must be 1..8")
    if a.chain_bones < 1 or a.chain_bones > 12:
        raise bl.Refused("--chain-bones must be 1..12")
    if a.frames < 8:
        raise bl.Refused("--frames must be at least 8")
    R = load_regions(bl, a.regions)
    V = R["V"].astype(np.float64)
    if a.src.lower().endswith(".glb"):
        mc = bl._load_meshcheck()
        try:
            gV, _, _ = P.load_mesh(a.src)
        except mc.GlbError as e:
            raise bl.Refused(f"{a.src}: {e}")
        if len(gV) != len(V) or np.abs(np.sort(gV, axis=0) - np.sort(V, axis=0)).max() > 1e-4 * (np.ptp(V) or 1):
            raise bl.Refused(f"--regions {a.regions} was made from another mesh than {a.src} ({len(V)} vs {len(gV)} "
                             "verts): run mesh-regions on this clean GLB")
    lm, lm_path = load_landmarks(bl, a)
    errs = P.validate_landmarks(lm, (V.min(0), V.max(0)))
    if errs:
        raise bl.Refused(f"{lm_path}: " + "; ".join(errs[:8]) + (f" (+{len(errs) - 8} more)" if len(errs) > 8 else ""))
    size = float(np.ptp(V, axis=0).max())
    seg = a.spine_seg or size / 28.0
    if not seg > 0:
        raise bl.Refused("--spine-seg must be > 0")
    plan = P.build_rig_plan(V, R["d"], R["label"], R["clump"], R["root"], R["names"], lm, spine_seg=seg,
                            chain_bones=a.chain_bones, topk=a.topk)
    errs = P.check_plan(plan, len(V), a.topk)
    if errs:
        raise bl.Refused("rig plan: " + "; ".join(errs))
    bl.check_out_dir(a.out)
    name = rig_name(a.src)
    blender = bl.blender_or_fail(a.dry_run)
    head = [blender, "-b", "--factory-startup"] + ([os.path.abspath(a.src)] if a.src.lower().endswith(".blend")
                                                   else [])
    out = os.path.abspath(a.out)
    cmd = head + ["--python-exit-code", "1", "-P", AUTORIG, "--", "--src", os.path.abspath(a.src),
                  "--plan", os.path.join(out, "rig_plan.npz"), "--plan-json", os.path.join(out, "rig_plan.json"),
                  "--out", out, "--name", name, "--frames", str(a.frames)] + (["--no-test-actions"]
                                                                              if a.no_test_actions else [])
    info = plan["info"]
    print(f"rig plan {name}: {info['bones']} bones ({info['spine_bones']} spine, {info['tail_bones']} tail, "
          f"{len(info['limbs'])} limbs, {info['chains']} chains / {info['chain_bones']} chain bones), "
          f"{info['weights_per_vertex']} weights per vertex on {info['verts']} verts")
    for w in plan["warnings"]:
        print(f"WARNING: {w}")
    if a.dry_run:
        print(show(cmd))
        print("dry-run: nothing written")
        return 0
    hook = bl.review_hook(a, kind="model", subject=name)
    with bl.claim_out(a.out):
        rep = bl.with_review(hook, f"auto-rig {name}",
                             lambda: _rig_claimed(a, bl, P, plan, V, cmd, name, lm, lm_path, hook))
    for act, v in (rep.get("actions") or {}).items():
        m = v["metrics"]
        print(f"{act} ({v['label_vi']}): slide {m['slide_mm']} mm · bend {m['max_bend_deg']}° · edge stretch "
              f"p99 {m['edge_stretch_p99']} max {m['edge_stretch_max']}")
    for w in rep.get("warnings") or []:
        print(f"WARNING: {w}")
    print(f"auto-rig {name} -> {a.out} ({rep['files']['blend']}, rig_report.json, rig_plan.json)")
    return 0


def _rig_claimed(a, bl, P, plan, V, cmd, name, lm, lm_path, hook):
    P.save_plan(os.path.join(a.out, "rig_plan.npz"), os.path.join(a.out, "rig_plan.json"), plan, V,
                extra={"landmarks": lm, "landmarks_file": os.path.abspath(lm_path),
                       "regions": os.path.abspath(a.regions), "src": os.path.abspath(a.src)})
    if hook:
        hook.update(0.1, "rig in Blender (CPU)", force=True)
    rc, _, tail = bl.run_blender(cmd, a.timeout)
    if rc != 0:
        raise bl.Failed(f"Blender exited with {rc}:\n" + "\n".join(tail[-15:]))
    try:
        with open(os.path.join(a.out, "rig_report.json"), encoding="utf-8") as f:
            rep = json.load(f)
        rep["files"]["blend"]
    except (OSError, ValueError, KeyError, TypeError):
        raise bl.Failed(f"Blender finished but wrote no readable {os.path.join(a.out, 'rig_report.json')}")
    return rep, []


# ------------------------------------------------------------------ parsers (blender.py CLI module contract)
def add_parsers(sp, common, review_arg, bl):
    q = sp.add_parser("mesh-clean", help="creature blank -> clean mesh without smoothing (debris, doubles, holes, "
                                         "normals), report + silhouette IoU; no remesh")
    q.add_argument("glb")
    q.add_argument("--out", required=True)
    q.add_argument("--min-island", type=float, default=0.002,
                   help="drop loose parts under this share of the vertices (default 0.002; 0 keeps all)")
    q.add_argument("--merge-dist", type=float, default=3e-5, help="merge doubles closer than this (default 3e-5)")
    q.add_argument("--keep-zone", default=None, help="zones.json: small loose parts centred in a zone are kept (#223)")
    q.add_argument("--keep-min-verts", type=int, default=30, help="--keep-zone: at least N vertices (default 30)")
    q.add_argument("--hole-sides", type=int, default=24, help="fill holes of at most N edges (default 24)")
    q.add_argument("--no-fill", action="store_true", help="fill no hole")
    q.add_argument("--concept", default=None, help="the concept image (silhouette IoU, sheet)")
    q.add_argument("--turntable", action="store_true", help="also a clay turntable of the clean mesh (GPU lock)")
    q.add_argument("--stills", default=CLEAN_STILLS, help=f"turntable stills (default {CLEAN_STILLS})")
    q.add_argument("--frames", type=int, default=None, help="turntable frames at 24 fps (default 96)")
    q.add_argument("--front", type=float, default=0.0, help="turntable: degrees that turn the front to the camera")
    q.add_argument("--samples", type=int, default=None)
    common(q)
    review_arg(q)
    q = sp.add_parser("mesh-regions", help="regions of a clean creature mesh by distance to the core body (hair, mane, "
                                           "beard, tufts), clumps, a first rig.json; numpy, no Blender")
    q.add_argument("glb")
    q.add_argument("--out", required=True)
    q.add_argument("--radius", type=float, default=0.075, help="opening radius of the core body (default 0.075)")
    q.add_argument("--voxel", default="auto", help="voxel size: auto (longest/400, at least radius/4) or a size")
    q.add_argument("--thin", type=float, default=0.035, help="farther than this from the core = thin (default 0.035)")
    q.add_argument("--zones", default=None, help="zones.json: split the thin vertices into named regions")
    q.add_argument("--max-clumps", type=int, default=80, help="clumps per region at most (default 80)")
    q.add_argument("--spacing", type=float, default=None, help="clump width (default longest side / 40)")
    q.add_argument("--max-voxels", type=float, default=80e6, help=argparse_suppress())
    q.add_argument("--concept", default=None, help="the concept image (recorded in regions.json)")
    q.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    review_arg(q)
    q = sp.add_parser("auto-rig", help="rig on the full-detail creature mesh: spine B-spline, IK limbs, spring chains, "
                                       "test actions + metrics (Blender, CPU, no render)")
    q.add_argument("src")
    q.add_argument("--regions", required=True, help="regions.npz of mesh-regions (same clean mesh)")
    q.add_argument("--landmarks", default=None, help="rig.json (edit landmarks_guess.json of mesh-regions)")
    q.add_argument("--landmarks-from", default=None,
                   help="bones.json of a skeleton (tools/geo3d/geo3d.py rig auto) turned into landmarks")
    q.add_argument("--out", required=True)
    q.add_argument("--spine-seg", type=float, default=None, help="spine bone length (default longest side / 28)")
    q.add_argument("--chain-bones", type=int, default=4, help="bones per spring chain at most (default 4)")
    q.add_argument("--topk", type=int, default=4, help="influences per vertex at most (default 4)")
    q.add_argument("--frames", type=int, default=48, help="frames of each test action (default 48 at 24 fps)")
    q.add_argument("--no-test-actions", action="store_true", help="rig only, no test actions")
    q.add_argument("--dry-run", action="store_true", help="build and check the plan, print the Blender command")
    q.add_argument("--timeout", type=float, default=None, help="kill Blender after S seconds")
    review_arg(q)
    def run(fn):
        def go(a):
            utf8_stdio()
            return fn(a, bl)
        return go

    return {"mesh-clean": run(cmd_mesh_clean), "mesh-regions": run(cmd_mesh_regions), "auto-rig": run(cmd_auto_rig)}


def argparse_suppress():
    import argparse
    return argparse.SUPPRESS
