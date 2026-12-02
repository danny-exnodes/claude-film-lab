"""blender.py subcommands that turn a sealed creature mesh into a production body (V2-B1, issue #242), loaded by
tools/blender/blender.py as a CLI module (add_parsers). CPU only: nothing renders, the GPU lock is never taken.

  python tools/blender/blender.py retopo <high.glb|high.obj|file.blend> --out <dir> [--object NAME] [--faces 70000]
                                  [--adaptivity 1] [--from-obj REMESHED.obj] [--labels regions.npz --drop-labels a,b]
                                  [--bands 10] [--samples 40000] [--keep-ngons] [--remesher-timeout S] [--dry-run]
                                  [--timeout S]
        1. Blender (tools/blender/retopo_bpy.py export): the source joined and triangulated -> <out>/retopo_in.obj;
        2. the AutoRemesher CLI registered under `tools` in tools/comfy/comfy.lock.json (found in the lab-tools folder:
           FILM_LAB_TOOLS, else beside Comfy's shared models; NEVER downloaded from here - missing = refused with the
           folder it looked in): -i retopo_in.obj -o retopo_ar.obj --target-quads <faces> --adaptivity <a> (adaptive
           density: more quads where the curvature is, the head). --from-obj skips steps 1-2 and takes a remeshed OBJ
           (another remesher, or an earlier AutoRemesher run);
        3. Blender (retopo_bpy.py build): largest island, over-shared faces and --drop-labels regions removed, n-gons
           split, holes filled, normals out -> <name>_retopo.blend/.glb/.obj + retopo.json: manifold or not (boundary /
           over-shared edges, bow-tie vertices, islands), self-intersecting faces (all, per band, per label), irregular
           vertices, edge density per band along the longest side and per label, sampled Hausdorff vs the source.
        The source must be SEALED (one closed skin): a raw image-to-3D blank goes through a solid remesh first
        (blender-method.md §8). --labels: a regions.npz of blender.py mesh-regions (V, label, names) in the source's
        frame.
  python tools/blender/blender.py uv <body.blend> --out <dir> [--object NAME] [--regions uv_regions.json]
                                  [--thin-group part_thin] [--px-per-m 200] [--check-only] [--overlap-res 1024]
                                  [--slim-iterations 30] [--dry-run] [--timeout S]
        Blender (tools/blender/uv_bpy.py): seams (region rings, thin borders, thin sheets split by side, one belly cut
        per tube, one rear cut per limb, a cut graph only for charts with handles), SLIM unwrap (ABF, then smart
        project, for charts SLIM cannot solve), islands packed per group into UDIM tiles in FACE select mode (#212; the
        selected face count is checked), more tiles at a higher resolution for the head regions -> <name>_uv.blend +
        uv.json: charts, px/m per region (median, p05), stretch (p50/p95 area-weighted), SLIM-solved share, and the
        texels where two UV islands overlap, per tile (#220; tools/blender/uvcheck.py, pixel-centre raster). No texture
        is baked (that needs Cycles). --check-only measures the UV layer the mesh already has, changes nothing and
        writes only uv.json.
        uv_regions.json: {"regions": [{"name": "head", "box": {"y": [null, -17]}, "kind": "head", "res": 4096,
        "px_per_m": 200, "chart_m2": 25, "split": {"y": -23.5}}, {"name": "legs", "box": {"z": [null, 4.2]}, "kind":
        "limb"}, {"name": "tail", "box": {"y": [9, null]}, "kind": "tube"}, {"name": "trunk", "kind": "tube", "seg":
        12}]} - first match wins, a region without a box takes the rest; kind head|tube|limb|plain; "front": "-Y".
Exit codes as blender.py: 0 ok · 1 Blender / the remesher failed · 2 refused before anything was written.
"""
import importlib.util
import json
import os
import re
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
RETOPO_BPY = os.path.join(HERE, "retopo_bpy.py")
UV_BPY = os.path.join(HERE, "uv_bpy.py")
LOCK = os.path.join(os.path.dirname(HERE), "comfy", "comfy.lock.json")
REMESHER = "autoremesher"
SRC_EXT = (".glb", ".obj", ".blend")


def show(cmd):
    return " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd)


def utf8_stdio():
    """A Windows pipe (cp1252) must not garble or crash on the report lines (same block as creature.py)."""
    import sys
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass


def out_name(src):
    """'chuc-long_hero_v02.glb' -> 'chuc-long_v02' (files <name>_retopo.*): the stage words of the chain dropped."""
    stem = os.path.splitext(os.path.basename(str(src)))[0]
    return re.sub(r"_(raw|hero|high|sealed|clean|prep|retopo|uv|prod)(?=(_|$))", "", stem) or stem


# ------------------------------------------------------------------ the registered remesher
def lab_tools_dir():
    """FILM_LAB_TOOLS, else tools/comfy/comfy.py lab_tools_dir() (`lab-tools` beside Comfy's shared models folder)."""
    env = os.environ.get("FILM_LAB_TOOLS")
    if env:
        return env
    try:
        sp = importlib.util.spec_from_file_location("film_retopo_comfy", os.path.join(os.path.dirname(LOCK), "comfy.py"))
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        return mod.lab_tools_dir()
    except Exception:           # no Comfy install / comfy.py cannot load here: no folder
        return None


def find_remesher(bl, lock_path=None, name=REMESHER):
    """-> (exe path, lock entry). Refused when the lock has no such tool, it is planned only (no version), or its
    exe is not in the lab-tools folder. Nothing is ever downloaded."""
    lock_path = lock_path or LOCK
    try:
        with open(lock_path, encoding="utf-8") as f:
            tools = json.load(f).get("tools") or []
    except (OSError, ValueError) as e:
        raise bl.Refused(f"lock {lock_path}: cannot read it ({type(e).__name__}: {e})")
    entry = next((t for t in tools if isinstance(t, dict) and t.get("name") == name), None)
    if entry is None:
        raise bl.Refused(f"lock {lock_path}: no tool named {name!r} under 'tools'")
    if not entry.get("version") or not entry.get("exe"):
        raise bl.Refused(f"tool {name}: planned only in the lock (no version / exe chosen), not installed")
    rel = str(entry["exe"]).replace("\\", "/")
    if os.path.isabs(rel) or rel.startswith("/") or ":" in rel or ".." in rel.split("/"):
        raise bl.Refused(f"tool {name}: exe {entry['exe']!r} in the lock must be a path inside the tool's folder")
    base = lab_tools_dir()
    folder = os.path.join(base, f"{name}-{entry['version']}") if base else None
    exe = os.path.join(folder, *rel.split("/")) if folder else None
    if not exe or not os.path.isfile(exe):
        raise bl.Refused(f"tool {name} {entry['version']}: {entry['exe']} not found in {folder or 'no lab-tools folder'} "
                         "(set FILM_LAB_TOOLS; this command never downloads it: ask the lab owner, the lock entry has "
                         "the url, size and sha256; `python tools/comfy/comfy.py models --inventory` lists the tools)")
    want = entry.get("exe_sha256")
    if want:                                    # the binary that was checked when it was installed, nothing else
        import hashlib
        h = hashlib.sha256()
        with open(exe, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != str(want).lower():
            raise bl.Refused(f"tool {name} {entry['version']}: {exe} is not the binary of the lock (sha256 differs "
                             "from exe_sha256): not run")
    return exe, entry


def run_remesher(bl, cmd, timeout, log_path):
    """Run the external CLI (CPU), its output into log_path. -> seconds. Failed on a non-zero exit, TimedOut."""
    t = time.time()
    try:
        with open(log_path, "w", encoding="utf-8", errors="replace") as log:
            proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=timeout,
                                  cwd=os.path.dirname(cmd[0]) or None)
    except subprocess.TimeoutExpired:
        raise bl.TimedOut(f"{os.path.basename(cmd[0])} did not finish in {timeout:g} s (killed, --remesher-timeout)")
    except OSError as e:
        raise bl.Failed(f"cannot start {cmd[0]}: {e}")
    if proc.returncode != 0:
        tail = ""
        try:
            with open(log_path, encoding="utf-8", errors="replace") as f:
                tail = "".join(f.readlines()[-12:])
        except OSError:
            pass
        raise bl.Failed(f"{os.path.basename(cmd[0])} exited with {proc.returncode}:\n{tail}")
    return round(time.time() - t, 1)


# ------------------------------------------------------------------ retopo
def retopo_warnings(rep):
    t, si = rep["topo"], rep["self_intersections"]
    w = []
    if not t["manifold"]:
        w.append(f"NOT manifold: {t['boundary_edges']} boundary + {t['overshared_edges']} over-shared edges, "
                 f"{t['nonmanifold_verts']} bow-tie vertices (bone heat and bakes want a closed skin)")
    if t["islands"] > 1:
        w.append(f"{t['islands']} islands (largest {t['largest_island_share']:.0%})")
    if si["face_share"] > 0.01:
        w.append(f"{si['faces']} self-intersecting faces ({si['face_share']:.1%} > 1 %)")
    if rep["hausdorff"]["h95_pct_len"] > 0.5:
        w.append(f"shape drift: h95 {rep['hausdorff']['h95_pct_len']} % of the length (> 0.5 %)")
    return w + [f"blender: {n}" for n in rep.get("notes") or []]


def cmd_retopo(a, bl):
    if not os.path.isfile(a.src) or not a.src.lower().endswith(SRC_EXT):
        raise bl.Refused(f"{a.src}: give the sealed mesh as an existing .glb, .obj or .blend")
    if not 500 <= a.faces <= 2000000:
        raise bl.Refused("--faces must be 500..2000000 (target quads)")
    if not 0 <= a.adaptivity <= 1:
        raise bl.Refused("--adaptivity must be 0..1 (1 = density follows the curvature most)")
    if not 2 <= a.bands <= 100:
        raise bl.Refused("--bands must be 2..100")
    if not 1000 <= a.samples <= 1000000:
        raise bl.Refused("--samples must be 1000..1000000")
    if a.from_obj and not (os.path.isfile(a.from_obj) and a.from_obj.lower().endswith(".obj")):
        raise bl.Refused(f"--from-obj {a.from_obj}: not an existing .obj")
    if bool(a.drop_labels) and not a.labels:
        raise bl.Refused("--drop-labels needs --labels regions.npz")
    if a.labels and not os.path.isfile(a.labels):
        raise bl.Refused(f"--labels {a.labels}: no such file (python tools/blender/blender.py mesh-regions makes it)")
    if a.remesher_timeout is not None and a.remesher_timeout <= 0:
        raise bl.Refused("--remesher-timeout must be > 0 seconds")
    exe, entry = (None, None) if a.from_obj else find_remesher(bl)
    bl.check_out_dir(a.out)
    out, src, name = os.path.abspath(a.out), os.path.abspath(a.src), out_name(a.src)
    blender = bl.blender_or_fail(a.dry_run)
    head = [blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P", RETOPO_BPY, "--"]
    pick = ["--object", a.object] if a.object else []
    obj_in, obj_ar = os.path.join(out, "retopo_in.obj"), os.path.join(out, "retopo_ar.obj")
    export = head + ["--stage", "export", "--src", src] + pick + ["--obj", obj_in, "--json",
                                                                 os.path.join(out, "export.json")]
    remesh = None if a.from_obj else [exe, "-i", obj_in, "-o", obj_ar, "--report",
                                      os.path.join(out, "retopo_ar_report.txt"), "--target-quads", str(a.faces),
                                      "--adaptivity", f"{a.adaptivity:g}"]
    build = head + ["--stage", "build", "--src", src] + pick + [
        "--obj", os.path.abspath(a.from_obj) if a.from_obj else obj_ar, "--out", out, "--name", name,
        "--bands", str(a.bands), "--samples", str(a.samples)]
    if a.labels:
        build += ["--labels", os.path.abspath(a.labels)] + (["--drop-labels", a.drop_labels] if a.drop_labels else [])
    if a.keep_ngons:
        build.append("--keep-ngons")
    if a.dry_run:
        for c in ([] if a.from_obj else [export, remesh]) + [build]:
            print(show(c))
        print(f"then: {name}_retopo.blend/.glb/.obj + retopo.json in {a.out} (CPU, no GPU lock, nothing downloaded)")
        return 0
    with bl.claim_out(a.out):
        rep = _retopo_claimed(a, bl, export, remesh, build, entry)
    t, si, d = rep["topo"], rep["self_intersections"], rep["density"]
    print(f"retopo {name}: {t['faces']} faces ({t['quads']} quads, {t['triangles']} triangles), {t['verts']} verts, "
          + ("manifold" if t["manifold"] else "NOT manifold") + f", {t['islands']} island(s)")
    print(f"self-intersecting faces {si['faces']} ({si['face_share']:.2%}) · irregular vertices "
          f"{rep['valence']['irregular_vert_share']:.1%} · h95 {rep['hausdorff']['h95_pct_len']} % / max "
          f"{rep['hausdorff']['max_pct_len']} % of the length")
    print(f"edge median {d['edge_median']:g} · per band along {d['axis']}: "
          + " ".join("-" if b["edge_median"] is None else f"{b['edge_median']:.3g}" for b in d["bands"])
          + f" · densest band {d['densest_vs_median']} x the median")
    for k, v in (d.get("regions") or {}).items():
        print(f"region {k}: {v['faces']} faces ({v['face_share']:.1%}), edge median {v['edge_median']} "
              f"({v['vs_median']} x)")
    for w in rep["warnings"]:
        print(f"WARNING: {w}")
    print(f"retopo {name} -> {a.out} ({rep['files']['blend']}, {rep['files']['glb']}, {rep['files']['obj']}, "
          "retopo.json)")
    return 0


def _blender_step(a, bl, cmd, what):
    rc, _, tail = bl.run_blender(cmd, a.timeout)
    if rc != 0:
        raise bl.Failed(f"Blender ({what}) exited with {rc}:\n" + "\n".join(tail[-15:]))


def _retopo_claimed(a, bl, export, remesh, build, entry):
    out = os.path.abspath(a.out)
    seconds = {}
    if remesh:
        t = time.time()
        _blender_step(a, bl, export, "retopo export")
        seconds["export"] = round(time.time() - t, 1)
        print(f"remesher: {entry['name']} {entry['version']} --target-quads {a.faces} --adaptivity {a.adaptivity:g} "
              "(CPU, minutes on a 1 M face source)", flush=True)
        seconds["remesher"] = run_remesher(bl, remesh, a.remesher_timeout, os.path.join(out, "retopo_ar.log"))
        if not os.path.isfile(remesh[remesh.index("-o") + 1]):
            raise bl.Failed(f"{entry['name']} finished but wrote no {remesh[remesh.index('-o') + 1]} "
                            f"(see {os.path.join(out, 'retopo_ar.log')})")
    t = time.time()
    _blender_step(a, bl, build, "retopo build")
    seconds["build"] = round(time.time() - t, 1)
    path = os.path.join(out, "retopo.json")
    try:
        with open(path, encoding="utf-8") as f:
            rep = json.load(f)
        rep["topo"]["manifold"], rep["files"]["blend"]
    except (OSError, ValueError, KeyError, TypeError):
        raise bl.Failed(f"Blender finished but wrote no readable {path}")
    rep["tool"] = "tools/blender/blender.py retopo"
    rep["params"] = {"faces": a.faces, "adaptivity": a.adaptivity, "from_obj": os.path.abspath(a.from_obj)
                     if a.from_obj else None, "labels": os.path.abspath(a.labels) if a.labels else None,
                     "drop_labels": a.drop_labels, "bands": a.bands, "samples": a.samples, "keep_ngons": a.keep_ngons}
    rep["remesher"] = ({"name": entry["name"], "version": entry["version"], "license": entry.get("license"),
                        "command": [os.path.basename(remesh[0])] + remesh[1:]} if remesh else None)
    rep["seconds_steps"] = seconds
    rep["warnings"] = retopo_warnings(rep)
    rep["next"] = "python tools/blender/blender.py uv <name>_retopo.blend --out <dir> [--regions uv_regions.json]"
    os.remove(path)                     # the claim holds the folder: rewritten by this job only
    bl.write_json(path, rep)
    return rep


# ------------------------------------------------------------------ uv
def uv_warnings(rep):
    w = []
    ov = rep["uv"]["overlap"]
    if ov["overlap_px"]:
        bad = ", ".join(f"{t} ({v['overlap_px']} px)" for t, v in ov["tiles"].items() if v["overlap_px"])
        w.append(f"UV islands overlap: {ov['overlap_px']} texels at {ov['res']} px per tile, {ov['faces']} faces, "
                 f"tile {bad} (#220: a bake writes them twice, Deform Curves on Surface cannot bind there)")
    if ov.get("fold_px"):
        bad = ", ".join(f"{t} ({v['fold_px']} px)" for t, v in ov["tiles"].items() if v.get("fold_px"))
        w.append(f"charts fold over themselves: {ov['fold_px']} texels, {ov.get('fold_faces')} faces, tile {bad} "
                 "(same effect as an overlap inside one island: split or re-cut those charts)")
    for m in rep.get("select_mismatch") or []:
        w.append(f"selection mismatch while packing (#212): {m}")
    if rep.get("slim_solved_face_share_strict") is not None and rep["slim_solved_face_share_strict"] < 0.95:
        w.append(f"SLIM solved only {rep['slim_solved_face_share_strict']:.1%} of the faces (strict); the rest is "
                 f"ABF / smart project: {rep.get('fallback')}")
    return w


def cmd_uv(a, bl):
    if not os.path.isfile(a.blend) or not a.blend.lower().endswith(".blend"):
        raise bl.Refused(f"{a.blend}: give the body as an existing .blend (blender.py retopo writes "
                         "<name>_retopo.blend)")
    if a.regions:
        try:
            with open(a.regions, encoding="utf-8") as f:
                regs = json.load(f).get("regions")
        except (OSError, ValueError, AttributeError) as e:
            raise bl.Refused(f"--regions {a.regions}: cannot read it ({type(e).__name__}: {e})")
        if not isinstance(regs, list) or not regs:
            raise bl.Refused(f"--regions {a.regions}: needs a non-empty 'regions' list")
    if not 1 <= a.px_per_m <= 100000:
        raise bl.Refused("--px-per-m must be 1..100000")
    if not 64 <= a.overlap_res <= 8192:
        raise bl.Refused("--overlap-res must be 64..8192 (texels per tile side of the overlap check)")
    if not 1 <= a.slim_iterations <= 1000:
        raise bl.Refused("--slim-iterations must be 1..1000")
    bl.check_out_dir(a.out)
    out, name = os.path.abspath(a.out), out_name(a.blend)
    blender = bl.blender_or_fail(a.dry_run)
    cmd = [blender, "-b", "--factory-startup", os.path.abspath(a.blend), "--python-exit-code", "1", "-P", UV_BPY, "--",
           "--out", out, "--name", name, "--px-per-m", f"{a.px_per_m:g}", "--overlap-res", str(a.overlap_res),
           "--slim-iterations", str(a.slim_iterations), "--thin-group", a.thin_group]
    if a.object:
        cmd += ["--object", a.object]
    if a.regions:
        cmd += ["--regions", os.path.abspath(a.regions)]
    if a.check_only:
        cmd.append("--check-only")
    if a.dry_run:
        print(show(cmd))
        print("then: " + ("" if a.check_only else f"{name}_uv.blend + ") + f"uv.json in {a.out} (CPU, no GPU lock, "
              "no texture bake)")
        return 0
    with bl.claim_out(a.out):
        rc, _, tail = bl.run_blender(cmd, a.timeout)
        path = os.path.join(out, "uv.json")
        try:
            with open(path, encoding="utf-8") as f:
                rep = json.load(f)
            rep["uv"]["overlap"]["overlap_px"]
        except (OSError, ValueError, KeyError, TypeError):
            raise bl.Failed(f"Blender (uv) exited with {rc} and wrote no readable {path}:\n" + "\n".join(tail[-15:]))
        rep["tool"] = "tools/blender/blender.py uv"
        rep["warnings"] = uv_warnings(rep)
        rep["next"] = "bake the textures from the source (Cycles, GPU lock), then blender.py auto-rig"
        os.remove(path)
        bl.write_json(path, rep)
    u = rep["uv"]
    print(f"uv {name} ({rep['object']}): {rep['faces']} faces, {u['islands']} UV islands, {len(u['tiles'])} tile(s)"
          + ("" if a.check_only else f", SLIM solved {rep['slim_solved_face_share_strict']:.1%} of the faces (strict)"))
    for k, v in u["stats"].items():
        if "texel_px_m_median" in v:
            print(f"{k}: {v['texel_px_m_median']} px/m (p05 {v['texel_px_m_p05']}), stretch p50 {v['stretch_p50']} "
                  f"p95 {v['stretch_p95_areaw']} · {v['area_m2']} m2")
    for t, v in u["tiles"].items():
        o = u["overlap"]["tiles"].get(t, {})
        print(f"tile {t} {v.get('group', '')}: {v['res']} px, {v['texel_px_m_median']} px/m, fill "
              f"{o.get('fill')}, overlap {o.get('overlap_px')} px, fold {o.get('fold_px')} px")
    for w in rep["warnings"]:
        print(f"WARNING: {w}")
    print(f"uv {name} -> {a.out} (" + ("" if a.check_only else f"{rep['files']['blend']}, ") + "uv.json)")
    if rc != 0:
        raise bl.Failed(f"Blender (uv) exited with {rc}:\n" + "\n".join(tail[-15:]))
    return 0


# ------------------------------------------------------------------ parsers (blender.py CLI module contract)
def add_parsers(sp, common, review_arg, bl):
    q = sp.add_parser("retopo", help="sealed creature mesh -> adaptive quad body with the registered AutoRemesher CLI "
                                     "+ report (manifold, self-intersections, density by region); CPU")
    q.add_argument("src", help="sealed high mesh: .glb, .obj or .blend")
    q.add_argument("--out", required=True)
    q.add_argument("--object", default=None, help=".blend: the mesh object (default: the one with the most faces)")
    q.add_argument("--faces", type=int, default=70000, help="target quads of the remesher (default 70000)")
    q.add_argument("--adaptivity", type=float, default=1.0, help="0..1, density follows curvature (default 1)")
    q.add_argument("--from-obj", default=None, help="skip the remesher: clean and measure this remeshed .obj")
    q.add_argument("--labels", default=None, help="regions.npz (V, label, names) in the source's frame: density and "
                                                  "self-intersections per region, part_<name> vertex groups")
    q.add_argument("--drop-labels", default=None, help="comma list of --labels regions whose faces are removed "
                                                       "(hard parts rebuilt as their own objects)")
    q.add_argument("--bands", type=int, default=10, help="slices along the longest side for the density (default 10)")
    q.add_argument("--samples", type=int, default=40000, help="surface samples per side for Hausdorff (default 40000)")
    q.add_argument("--keep-ngons", action="store_true", help="do not split faces with more than 4 corners")
    q.add_argument("--remesher-timeout", type=float, default=1800.0, help="kill the remesher after S s (default 1800)")
    q.add_argument("--dry-run", action="store_true", help="print the commands, write nothing")
    q.add_argument("--timeout", type=float, default=None, help="kill each Blender step after S seconds")

    q = sp.add_parser("uv", help="creature body .blend -> seams, SLIM unwrap, UDIM tiles packed per group (FACE "
                                 "select mode), report px/m, stretch and overlapping UV islands; CPU, no bake")
    q.add_argument("blend", help="the body .blend (e.g. <name>_retopo.blend)")
    q.add_argument("--out", required=True)
    q.add_argument("--object", default=None, help="the mesh object (default: most faces outside collection 'source')")
    q.add_argument("--regions", default=None, help="uv_regions.json: boxes, kind head|tube|limb|plain, res, tiles")
    q.add_argument("--thin-group", default="part_thin",
                   help="vertex group of the double-sided sheets (default part_thin)")
    q.add_argument("--px-per-m", type=float, default=200.0,
                   help="texel density that sizes the head tiles (default 200)")
    q.add_argument("--check-only", action="store_true", help="measure the UV layer the mesh has; change nothing")
    q.add_argument("--overlap-res", type=int, default=1024,
                   help="texels per tile side of the overlap check (default 1024)")
    q.add_argument("--slim-iterations", type=int, default=30, help="SLIM iterations (default 30)")
    q.add_argument("--dry-run", action="store_true", help="print the Blender command, write nothing")
    q.add_argument("--timeout", type=float, default=None, help="kill Blender after S seconds")

    def run(fn):
        def go(a):
            utf8_stdio()
            return fn(a, bl)
        return go

    return {"retopo": run(cmd_retopo), "uv": run(cmd_uv)}
