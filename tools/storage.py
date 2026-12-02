#!/usr/bin/env python3
"""Storage guard of the lab (#129, spec V2 §4.3): inventory, preflight, a printed clean-up plan. NEVER deletes.

  python tools/storage.py status [--json]
        free space of the system drive (keep >= FILM_STORAGE_SYSTEM_KEEP_GB, default 40 GB) and of the lab's data
        drive (margin FILM_STORAGE_MARGIN_GB, default 5 GB). Exit 0 ok · 1 under a limit (tools/doctor.sh: WARN).
  python tools/storage.py doctor
        the same as tab-separated "OK|WARN<TAB>storage-<drive><TAB>message" lines (tools/doctor.sh; never FAIL).
  python tools/storage.py preflight --out DIR --frames N|A:B --size WxH [--preset P] [--passes depth,normal]
                                    [--masks M] [--exr-mb MB] [--no-mp4] [--margin-gb G] [--json]
  python tools/storage.py preflight --out FILE --no-png [--extra-mb MB] [--frames N --size WxH] [--no-mp4]
        estimate what a render writes (MB/frame of the preset, measured on bench-v2, x frames x passes, + mp4,
        x 1.15) and compare it with the free space of --out's disk minus the safety margin. Exit 0 ok, 2 refused:
        not enough room, or a long output (more than one frame, or > LONG_MB) on the system drive.
        --no-png (#235): the output is not a frame sequence (a GLB, a clip that exists only as mp4): no PNG frames
        or passes are counted, only the mp4 (when --frames > 1 and --size are given) and --extra-mb, the size of
        everything else the job writes (a mesh, a model's working files). --extra-mb also adds to a render.
  python tools/storage.py inventory [ROOT ...] [--depth 2] [--top 25] [--json]
        sizes by class (default ROOT: <main checkout>/out): approved · irreplaceable · intermediate · regenerable ·
        unknown (rules: classify(); marker files .film-approved / .film-keep in a folder win over every rule).
  python tools/storage.py plan-clean [ROOT ...] [--category intermediate,regenerable] [--min-mb 50] [--shell ps|sh]
        PRINTS a plan: the folders/files of the asked classes (never approved, irreplaceable or unknown), their size,
        and the commands the lab owner may run BY HAND after a backup. This tool has no code path that deletes,
        moves or overwrites anything (tests/test_storage.py checks the source).

Lifecycle (spec V2 §9 `outputs.lifecycle` in a shot3d.json / render.json: keep | purge-after-encode | archive):
`keep` makes a render folder irreplaceable; `purge-after-encode` puts the beauty PNGs of a folder whose mp4 decoded in
full (render.json mp4.decoded_frames == frames) into regenerable; `archive` lists the folder under "archive" in the
plan (copy to a backup first). Deleting is always the owner's own command.

In Python (tools/blender/blender.py calls it before the GPU lock):
    import storage; r = storage.preflight(out, frames=120, size=(1920, 1080), preset="cycles-fast")
    r["ok"], r["why"], r["line"]
    storage.preflight(out_glb, extra_bytes=150 * storage.MB, png=False)             # a mesh: no frames at all
    storage.preflight(out_mp4, frames=121, size=(1280, 720), png=False)             # a clip written as mp4 only

Env: FILM_STORAGE_MARGIN_GB (data drive margin, default 5), FILM_STORAGE_SYSTEM_KEEP_GB (system drive, default 40),
FILM_STORAGE_FAKE_FREE_GB (tests: free space of every disk, "C:=30,D:=2" or one number).
"""
import argparse
import importlib.util
import json
import ntpath
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
GB = 1024 ** 3
MB = 1024 ** 2
MARGIN_GB = 5.0                 # data drive: free space that must stay after the estimated render
SYSTEM_KEEP_GB = 40.0           # system drive: the owner's rule (keep >= 40 GB free on C:)
LONG_MB = 200.0                 # an output bigger than this (or more than one frame) is "long": never on C:
SAFETY = 1.15                   # x the estimate (fastrender.MARGIN)
# Beauty PNG MB per 1080p-equivalent frame, measured on bench-v2 (docs/knowledge/bench-v2.md, 2026-12-01): final
# 2.36-2.48 (PNG compression 15), cycles-fast 2.77 at 720p, eevee-fast 6.23 at 1080p (compression 1). Bytes/pixel:
PRESET_BPP = {"final": 1.25, "cycles-fast": 3.0, "eevee-fast": 3.0, "playblast-wb": 1.5, "playblast-eevee": 3.0}
CLASSES = ("approved", "irreplaceable", "intermediate", "regenerable", "unknown")
CLEANABLE = ("intermediate", "regenerable")
MARK_APPROVED, MARK_KEEP = ".film-approved", ".film-keep"


def _load(name, rel):
    path = os.path.join(HERE, rel)
    if not os.path.isfile(path):
        return None
    sp = importlib.util.spec_from_file_location("film_storage_" + name, path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


fr = _load("fastrender", os.path.join("blender", "fastrender.py"))
rp = _load("render_presets", os.path.join("blender", "render_presets.py"))
ps = _load("pathsafe", "pathsafe.py")


class Refused(ValueError):
    """Exit 2."""


# ------------------------------------------------------------------ disks
def _env_float(name, default):
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def margin_gb():
    return _env_float("FILM_STORAGE_MARGIN_GB", MARGIN_GB)


def system_keep_gb():
    return _env_float("FILM_STORAGE_SYSTEM_KEEP_GB", SYSTEM_KEEP_GB)


def nearest_existing(path):
    p = os.path.abspath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def drive_of(path):
    """'C:' / 'D:' on Windows, the mount-less '/' elsewhere (one disk as far as these rules go)."""
    d = ntpath.splitdrive(os.path.abspath(path))[0]
    return d.upper() if d else "/"


def free_bytes(path):
    """Free bytes on the disk of path (its nearest existing parent). FILM_STORAGE_FAKE_FREE_GB overrides (tests)."""
    fake = (os.environ.get("FILM_STORAGE_FAKE_FREE_GB") or "").strip()
    if fake:
        table = {}
        for part in fake.split(","):
            k, _, v = part.rpartition("=")
            table[k.strip().upper() or "*"] = float(v)
        gb = table.get(drive_of(path), table.get("*"))
        if gb is not None:
            return int(gb * GB)
    return shutil.disk_usage(nearest_existing(path)).free


def system_drive():
    return ps.system_drive() if ps else ("C:" if os.name == "nt" else None)


def on_system_drive(path):
    sd = system_drive()
    return bool(sd) and drive_of(path) == sd


# ------------------------------------------------------------------ preflight
def frame_count(text):
    """'120' -> 120 · '1:120' -> 120 · '1,5,9' -> 3."""
    s = str(text).strip()
    if s.isdigit():
        return int(s)
    n = 0
    for part in s.split(","):
        if ":" in part:
            a, b = (int(x) for x in part.split(":"))
            n += abs(b - a) + 1
        elif part.strip():
            int(part)
            n += 1
    if n <= 0:
        raise Refused(f"--frames {text}: N, A:B or A,B,C")
    return n


def size_arg(text):
    try:
        w, h = (int(x) for x in str(text).lower().split("x"))
    except ValueError:
        raise Refused(f"--size {text}: WxH") from None
    if w <= 0 or h <= 0:
        raise Refused(f"--size {text}: WxH")
    return w, h


def render_size(preset, size):
    """The size Blender renders at: the preset's render_height (cycles-fast: 720p) when it has one."""
    if preset and rp:
        try:
            return tuple(rp.render_size(rp.get(preset), tuple(size)))
        except (ValueError, KeyError, TypeError):
            return tuple(size)
    return tuple(size)


def estimate(frames=1, size=None, *, preset=None, passes=(), masks=0, exr_mb=None, mp4=True, extra_bytes=0,
             png=True):
    """Bytes a job writes (x SAFETY): beauty PNGs at the preset's MB/frame, the PNG passes (fastrender's
    bytes/pixel), EXR (exr_mb per frame, opt-in), the mp4 at the output size, plus extra_bytes (everything that is
    not a frame: a GLB, working files). png=False (#235): the output is not a frame sequence, so no PNG frames or
    passes are counted, only the mp4 (frames > 1 and a size), the EXR and extra_bytes; size may then be None."""
    n = max(0, int(frames or 0))
    extra = float(extra_bytes or 0)
    if extra < 0:
        raise ValueError("extra_bytes must be >= 0")
    if size is None and png:
        raise ValueError("size is needed for PNG frames (png=False for an output that is not a frame sequence)")
    if size is None and mp4 and n > 1:
        raise ValueError("size is needed for the mp4 estimate (mp4=False, or frames=1, for a single file)")
    total = extra
    if png:
        rw, rh = render_size(preset, size)
        px = rw * rh
        bpp = PRESET_BPP.get(preset or "", (fr.BYTES_PER_PIXEL["beauty"] if fr else 4.2))
        total += n * px * bpp
        table = fr.BYTES_PER_PIXEL if fr else {"depth": 2.1, "normal": 6.2, "line": 0.3, "mask": 0.3}
        for p in passes or ():
            if p == "mask":
                total += n * px * table["mask"] * max(1, int(masks))
            elif p in table and p != "beauty":
                total += n * px * table[p]
    if exr_mb:
        total += n * float(exr_mb) * MB
    if mp4 and n > 1:
        per_px = fr.MP4_BYTES_PER_PIXEL if fr else 0.15e6 / (1920 * 1080)
        total += n * size[0] * size[1] * per_px
    return int(total * SAFETY)


def preflight(out, frames=1, size=None, *, preset=None, passes=(), masks=0, exr_mb=None, mp4=True, margin=None,
              extra_bytes=0, png=True):
    """-> {"ok", "why", "line", "need", "free", "keep", "drive"}. Refused when (a) the output is long (> 1 frame or
    > LONG_MB) and on the system drive, (b) free - need < the margin (system drive: SYSTEM_KEEP_GB).
    extra_bytes / png=False: see estimate() (an output that is not a frame sequence, #235)."""
    frames = max(0, int(frames or 0))
    need = estimate(frames, size, preset=preset, passes=passes, masks=masks, exr_mb=exr_mb, mp4=mp4,
                    extra_bytes=extra_bytes, png=png)
    drive = drive_of(out)
    sysd = on_system_drive(out)
    keep = system_keep_gb() if sysd else (margin_gb() if margin is None else float(margin))
    free = free_bytes(out)
    what = f"{frames} frame(s)" if png else (f"an mp4 of {frames} frames" if frames > 1 else "one file")
    line = f"~{need / GB:.2f} GB for {what}, {free / GB:.1f} GB free on {drive} (keep {keep:g} GB)"
    why = None
    if sysd and (int(frames) > 1 or need > LONG_MB * MB):
        why = (f"{out}: a long output ({int(frames)} frames, ~{need / GB:.2f} GB) on the system drive {drive}: the "
               "owner's C: takes no outputs; write to the data drive (D:)")
    elif free - need < keep * GB:
        why = (f"not enough disk for {out}: the job writes ~{need / GB:.2f} GB, {free / GB:.1f} GB free on {drive}, "
               f"and {keep:g} GB must stay free: free space by hand (python tools/storage.py plan-clean), or "
               "fewer frames / passes, or another --out disk")
    return {"ok": why is None, "why": why, "line": line, "need": need, "free": free, "keep": keep, "drive": drive}


def status():
    """[{drive, free_gb, keep_gb, ok, what}] for the system drive and the lab's data drive."""
    rows = []
    sd = system_drive()
    lab = ps.main_checkout() if ps else REPO
    seen = set()
    for path, what in (((sd + "\\") if sd else None, "system"), (lab, "lab")):
        if not path:
            continue
        d = drive_of(path)
        if d in seen:
            continue
        seen.add(d)
        keep = system_keep_gb() if (sd and d == sd) else margin_gb()
        try:
            free = free_bytes(path) / GB
        except OSError:
            continue
        rows.append({"drive": d, "what": what if not (sd and d == sd and what == "lab") else "system+lab",
                     "free_gb": round(free, 1), "keep_gb": keep, "ok": free >= keep})
    return rows


# ------------------------------------------------------------------ classes
INTERMEDIATE_DIRS = {"tmp", "temp", "_tmp", "cache", "_cache", "__pycache__", "segments", "_blender", "_comfy",
                     "_gpu", "_crash", ".work"}
REGENERABLE_DIRS = {"_review", "_review_views", ".preview", "_previews", "assets"}
APPROVED_DIRS = {"style-frames", "_showreel", "05_thanhpham", "approved", "_daduyet"}
SCENE_EXT = (".blend",)
MODEL_EXT = (".glb", ".gltf", ".fbx", ".obj", ".ply", ".usd", ".usdc", ".abc")
TEXT_EXT = (".md", ".csv", ".json", ".jsonl", ".yaml", ".yml", ".txt", ".py", ".srt")
MEDIA_EXT = (".png", ".jpg", ".jpeg", ".exr", ".webp", ".tif", ".tiff", ".mp4", ".mov", ".mkv", ".wav", ".mp3",
             ".flac", ".npz", ".npy")


def _parts(rel):
    return [p.lower() for p in rel.replace("\\", "/").split("/") if p]


def _render_info(folder, cache):
    """render.json of a folder (cached), or None."""
    if folder not in cache:
        data = None
        try:
            with open(os.path.join(folder, "render.json"), encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = None
        except (OSError, ValueError):
            data = None
        cache[folder] = data
    return cache[folder]


def lifecycle_of(info):
    """outputs.lifecycle of a render.json (or of the shot it names): keep | purge-after-encode | archive | None."""
    if not info:
        return None
    lc = ((info.get("outputs") or {}).get("lifecycle") if isinstance(info.get("outputs"), dict) else None) \
        or info.get("lifecycle")
    return lc if lc in ("keep", "purge-after-encode", "archive") else None


def _mp4_verified(info):
    mp4 = info.get("mp4") if info else None
    frames = info.get("frames") if info else None
    return isinstance(mp4, dict) and isinstance(frames, list) and mp4.get("decoded_frames") == len(frames) > 0


def classify(path, root, markers, cache):
    """(class, reason) of one file. markers: {folder: "approved"|"irreplaceable"} of .film-approved/.film-keep."""
    rel = os.path.relpath(path, root)
    parts = _parts(rel)
    dirs, name = parts[:-1], parts[-1] if parts else ""
    ext = os.path.splitext(name)[1]
    folder = os.path.dirname(path)
    d = folder
    while True:                                         # marker files win over every rule
        if d in markers:
            return markers[d], "marker"
        if os.path.normcase(d) == os.path.normcase(root) or os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    if any(p in APPROVED_DIRS for p in dirs) or "approved" in name:
        return "approved", "approved folder/name"
    if any(p.endswith("_keys") for p in dirs) and "renders3d" in dirs:
        return "approved", "renders3d/*_keys"
    if ext == ".blend1" or ext == ".tmp" or name == ".film-claim" or any(
            p in INTERMEDIATE_DIRS or p.startswith((".work", ".blender-still-")) for p in dirs):
        return "intermediate", "temp/work/backup"
    for k in range(len(dirs), 0, -1):                   # render folders: lifecycle + PNGs next to a verified mp4
        rdir = os.path.join(root, *rel.replace("\\", "/").split("/")[:k])
        info = _render_info(rdir, cache)
        if info is None:
            continue
        lc = lifecycle_of(info)
        if lc == "keep":
            return "irreplaceable", "lifecycle keep"
        if lc == "archive":
            return "irreplaceable", "lifecycle archive"
        sub = dirs[k:k + 1]
        if ext == ".png" and sub in (["beauty"], ["depth"], ["normal"], ["line"], ["mask"]):
            if lc == "purge-after-encode" and _mp4_verified(info):
                return "regenerable", "purge-after-encode, mp4 verified"
            if os.path.isfile(os.path.join(rdir, "beauty.mp4")):
                return "regenerable", "frames next to beauty.mp4 (re-render from render.json)"
            src = info.get("spec") or ((info.get("scene") or {}).get("file") if isinstance(info.get("scene"), dict)
                                       else None)
            if isinstance(src, str) and os.path.isfile(src):
                return "regenerable", "render frames, source spec/.blend still on disk (re-render)"
        break
    if any(p in REGENERABLE_DIRS for p in dirs):
        return "regenerable", "review copy / CC0 asset"
    if ext in SCENE_EXT or (ext in MODEL_EXT and ("characters" in dirs or "rig" in name or "_prep" in name)):
        return "irreplaceable", "hand-made scene/model"
    if ext in TEXT_EXT or name in ("ledger.csv",):
        return "irreplaceable", "text"
    return "unknown", "no rule (kept)"


def _markers(root):
    out = {}
    for d, _subs, files in os.walk(root):
        if MARK_APPROVED in files:
            out[d] = "approved"
        elif MARK_KEEP in files:
            out[d] = "irreplaceable"
    return out


def scan(roots):
    """[(path, bytes, class, reason, root)] for every file under roots (symlinks not followed)."""
    rows = []
    for root in roots:
        root = os.path.abspath(root)
        if not os.path.isdir(root):
            continue
        markers, cache = _markers(root), {}
        for d, subs, files in os.walk(root):
            subs[:] = [s for s in subs if not os.path.islink(os.path.join(d, s))]
            for name in files:
                p = os.path.join(d, name)
                try:
                    if os.path.islink(p):
                        continue
                    size = os.path.getsize(p)
                except OSError:
                    continue
                cls, why = classify(p, root, markers, cache)
                rows.append((p, size, cls, why, root))
    return rows


def default_roots():
    return [os.path.join(ps.main_checkout() if ps else REPO, "out")]


def inventory(roots, depth=2):
    """{"classes": {class: bytes}, "folders": [{path, bytes, classes: {class: bytes}}], "files": n}."""
    rows = scan(roots)
    classes = {c: 0 for c in CLASSES}
    folders = {}
    for p, size, cls, _why, root in rows:
        classes[cls] += size
        rel = os.path.relpath(p, root).replace("\\", "/").split("/")
        key = os.path.join(root, *rel[:min(depth, len(rel) - 1)]) if len(rel) > 1 else root
        f = folders.setdefault(key, {"path": key, "bytes": 0, "classes": {}})
        f["bytes"] += size
        f["classes"][cls] = f["classes"].get(cls, 0) + size
    return {"classes": classes, "folders": sorted(folders.values(), key=lambda x: -x["bytes"]), "files": len(rows)}


def clean_plan(roots, categories=CLEANABLE, min_mb=50.0):
    """[{path, bytes, class, kind: dir|file, reason}]: the biggest folders whose files are ALL of one asked class
    (else the single files), at least min_mb each. Approved, irreplaceable and unknown are never in it."""
    cats = [c for c in categories if c in CLEANABLE]
    rows = scan(roots)
    by_dir = {}
    for p, size, cls, why, root in rows:
        d = os.path.dirname(p)
        while True:
            e = by_dir.setdefault(d, {"bytes": 0, "classes": set(), "why": set(), "root": root})
            e["bytes"] += size
            e["classes"].add(cls)
            e["why"].add(why)
            if os.path.normcase(d) == os.path.normcase(root) or os.path.dirname(d) == d:
                break
            d = os.path.dirname(d)
    pure = {d: next(iter(e["classes"])) for d, e in by_dir.items()
            if len(e["classes"]) == 1 and next(iter(e["classes"])) in cats
            and os.path.normcase(d) != os.path.normcase(e["root"])}
    plan, covered = [], set()
    for d in sorted(pure, key=len):
        parent = os.path.dirname(d)
        if parent in pure or any(d.startswith(c + os.sep) for c in covered):
            continue
        covered.add(d)
        e = by_dir[d]
        plan.append({"path": d, "bytes": e["bytes"], "class": pure[d], "kind": "dir", "reason": "; ".join(sorted(e["why"]))})
    for p, size, cls, why, _root in rows:
        if cls in cats and not any(p.startswith(c + os.sep) for c in covered):
            plan.append({"path": p, "bytes": size, "class": cls, "kind": "file", "reason": why})
    plan = [x for x in plan if x["bytes"] >= min_mb * MB]
    return sorted(plan, key=lambda x: -x["bytes"])


def archive_list(roots):
    """Render folders whose render.json says lifecycle archive: copy them to a backup (listed, never moved)."""
    out = []
    for root in roots:
        for d, _subs, files in os.walk(os.path.abspath(root)):
            if "render.json" in files and lifecycle_of(_render_info(d, {})) == "archive":
                out.append(d)
    return out


def remove_command(item, shell):
    p = item["path"]
    if shell == "sh":
        q = "'" + p.replace("'", "'\\''") + "'"
        return f"rm -r -- {q}" if item["kind"] == "dir" else f"rm -- {q}"
    q = "'" + p.replace("'", "''") + "'"
    return f"Remove-Item -LiteralPath {q}" + (" -Recurse" if item["kind"] == "dir" else "")


# ------------------------------------------------------------------ CLI
def _gb(b):
    return f"{b / GB:.2f} GB"


def cmd_status(a):
    rows = status()
    if a.json:
        print(json.dumps(rows))
    else:
        for r in rows:
            print(f"{r['drive']} ({r['what']}): {r['free_gb']} GB free, keep >= {r['keep_gb']:g} GB"
                  + ("" if r["ok"] else "  ** UNDER THE LIMIT **"))
    return 0 if all(r["ok"] for r in rows) else 1


def doctor_lines():
    """[(OK|WARN, "storage-<drive letter>", message)] for tools/doctor.sh (its own `disk` line checks out/ only)."""
    out = []
    for r in status():
        msg = f"{r['free_gb']} GB free ({r['what']}), keep >= {r['keep_gb']:g} GB"
        if not r["ok"]:
            msg += ": renders are refused; python tools/storage.py plan-clean (prints a plan, deletes nothing)"
        out.append(("OK" if r["ok"] else "WARN", f"storage-{r['drive'].rstrip(':/') or 'root'}", msg))
    return out


def cmd_doctor(a):
    for st, name, msg in doctor_lines():
        print(f"{st}	{name}	{msg}")
    return 0


def cmd_preflight(a):
    png = not a.no_png
    if png and (a.frames is None or a.size is None):
        raise Refused("--frames and --size are needed for a frame sequence (--no-png: a GLB or an mp4-only clip)")
    frames = frame_count(a.frames) if a.frames is not None else 1
    size = size_arg(a.size) if a.size is not None else None
    if a.extra_mb < 0:
        raise Refused("--extra-mb must be >= 0")
    if not png and frames > 1 and size is None and not a.no_mp4:
        raise Refused("--no-png with --frames > 1 is an mp4: give --size WxH (or --no-mp4)")
    passes = [p for p in (a.passes or "").replace(" ", ",").split(",") if p and p != "none"]
    r = preflight(a.out, frames, size, preset=a.preset, passes=passes, masks=a.masks, exr_mb=a.exr_mb,
                  mp4=not a.no_mp4, margin=a.margin_gb, extra_bytes=a.extra_mb * MB, png=png)
    if a.json:
        print(json.dumps(r))
    else:
        print(f"storage: {r['line']}" + ("" if r["ok"] else f"\nstorage: refused: {r['why']}"))
    return 0 if r["ok"] else 2


def cmd_inventory(a):
    roots = a.roots or default_roots()
    inv = inventory(roots, a.depth)
    if a.json:
        print(json.dumps(inv))
        return 0
    total = sum(inv["classes"].values())
    print(f"inventory of {', '.join(roots)}: {inv['files']} files, {_gb(total)}")
    for c in CLASSES:
        print(f"  {c:<14} {_gb(inv['classes'][c]):>10}")
    print(f"biggest folders (depth {a.depth}):")
    for f in inv["folders"][:a.top]:
        parts = ", ".join(f"{c} {_gb(b)}" for c, b in sorted(f["classes"].items(), key=lambda x: -x[1]))
        print(f"  {_gb(f['bytes']):>10}  {f['path']}  ({parts})")
    return 0


def cmd_plan_clean(a):
    roots = a.roots or default_roots()
    cats = [c.strip() for c in a.category.split(",") if c.strip()]
    bad = [c for c in cats if c not in CLEANABLE]
    if bad:
        raise Refused(f"--category {bad[0]}: only {', '.join(CLEANABLE)} can be in a clean-up plan "
                      "(approved, irreplaceable and unknown never are)")
    plan = clean_plan(roots, cats, a.min_mb)
    total = sum(x["bytes"] for x in plan)
    print(f"# clean-up PLAN for {', '.join(roots)} ({', '.join(cats)}; items >= {a.min_mb:g} MB): "
          f"{len(plan)} items, {_gb(total)}")
    print("# storage.py deletes nothing. Read every line, back up what you are unsure of, then run the commands "
          "yourself (lab owner only).")
    for x in plan:
        print(f"# {_gb(x['bytes'])} · {x['class']} · {x['reason']}")
        print(remove_command(x, a.shell))
    arch = archive_list(roots)
    if arch:
        print(f"# archive (lifecycle archive: copy to a backup disk, then decide): {len(arch)} folder(s)")
        for d in arch:
            print(f"#   {d}")
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="storage.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sp = p.add_subparsers(dest="cmd", required=True)
    q = sp.add_parser("status", help="free space of the system and lab drives")
    q.add_argument("--json", action="store_true")
    sp.add_parser("doctor", help="status as tab-separated lines for tools/doctor.sh")
    q = sp.add_parser("preflight", help="will a render fit? (exit 2: refused)")
    q.add_argument("--out", required=True)
    q.add_argument("--frames", default=None, help="N, A:B or A,B,C (needed unless --no-png)")
    q.add_argument("--size", default=None, help="WxH of the shot (needed unless --no-png)")
    q.add_argument("--no-png", action="store_true",
                   help="not a frame sequence (a GLB, an mp4-only clip): count only the mp4 and --extra-mb")
    q.add_argument("--extra-mb", type=float, default=0.0, help="MB the job writes besides frames (a mesh, work files)")
    q.add_argument("--preset", default=None)
    q.add_argument("--passes", default="", help="depth,normal,line,mask")
    q.add_argument("--masks", type=int, default=0)
    q.add_argument("--exr-mb", type=float, default=None, help="EXR MB per frame (opt-in, e.g. 30)")
    q.add_argument("--no-mp4", action="store_true")
    q.add_argument("--margin-gb", type=float, default=None, help=f"data drive margin (default {MARGIN_GB:g})")
    q.add_argument("--json", action="store_true")
    q = sp.add_parser("inventory", help="sizes by class")
    q.add_argument("roots", nargs="*")
    q.add_argument("--depth", type=int, default=2)
    q.add_argument("--top", type=int, default=25)
    q.add_argument("--json", action="store_true")
    q = sp.add_parser("plan-clean", help="print a clean-up plan (never deletes)")
    q.add_argument("roots", nargs="*")
    q.add_argument("--category", default="intermediate,regenerable")
    q.add_argument("--min-mb", type=float, default=50.0)
    q.add_argument("--shell", choices=("ps", "sh"), default="ps" if os.name == "nt" else "sh")
    a = p.parse_args(argv)
    try:
        return {"status": cmd_status, "doctor": cmd_doctor, "preflight": cmd_preflight, "inventory": cmd_inventory,
                "plan-clean": cmd_plan_clean}[a.cmd](a)
    except Refused as e:
        print(f"storage: refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
