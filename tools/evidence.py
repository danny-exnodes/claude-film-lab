#!/usr/bin/env python3
"""evidence.json: the measurements the lab's tools already wrote for one shot or one asset, gathered into one file
(issue #240, spec V2 section 7 "Visual Intelligence": evidence first, opinion after).

  python tools/evidence.py <shot or asset folder> [--kind auto|shot|asset] [--out evidence.json] [--ledger L.csv]
                           [--also FILE_OR_DIR ...] [--max-depth 6] [--strict]

Reads the folder (and --also paths, e.g. a `styleframes.py compare --json` output kept elsewhere) for the JSON /
JSON Lines / ledger files the tools write, recognises each by its `tool` key or its shape, and copies the measured
numbers with where they came from. NOTHING is measured again and nothing is rendered: no GPU, no Blender, no network,
standard library only. Without --out the document is printed; --out is never overwritten.

Rules (spec 7.1):
- every entry names its source file (relative to the folder, + sha256), the tool that wrote it and a time (from the
  file's content when the tool recorded one, else the file's mtime: `time_source`);
- an expected measurement that is not there is an entry with `"status": "missing"` and the command that would make
  it (`how`), never a guessed value;
- a tool's own pass/fail against its own limits is copied as `verdict` (what the tool printed, with its limits);
- there is NO overall score and no field for one: an LLM's opinion is not evidence and does not belong in this file.
  Opinions go to findings.json (the critic), which must cite entries of this file by `id`.

Exit: 0 written · 1 --strict and an expected measurement is missing · 2 refused (no folder, --out exists).
Schema: docs/CONVENTIONS.md "evidence.json" (version 1; later versions only add keys and kinds).
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import sys

SCHEMA, VERSION, TOOL = "film-lab/evidence", 1, "tools/evidence.py"
MAX_BYTES = 64 * 1024 * 1024          # a larger JSON is not a measurement sidecar: listed under skipped
MAX_UNRECOGNISED = 40                 # paths listed (the count is always exact)
SKIP_DIRS = {".git", "__pycache__", "node_modules", "cache", "tmp", "temp"}
B = "python tools/blender/blender.py"

# kind -> (what it is, command that makes it). EXPECTED: the kinds whose absence is recorded as "missing".
KINDS = {
    "render": ("render.json of blender.py render/still/turntable", f"{B} render <shot3d.json> --out <dir>"),
    "render-journal": ("journal.jsonl of a blender.py render (frames written)", f"{B} render <shot3d.json> --out <dir>"),
    "job-journal": ("journal.jsonl of tools/jobs/jobs.py (segments, encodes, checks)", "python tools/jobs/jobs.py check <job>"),
    "segment-encode": ("mp4/<seg>_v<NN>.mp4.json of jobs.py encode (decoded frames, luma)", "python tools/jobs/jobs.py encode <job>"),
    "concat": ("concat/<name>_v<NN>.mp4.json of jobs.py concat (decoded frames of the joined clip)", "python tools/jobs/jobs.py concat <job>"),
    "frames-compare": ("jobs.py compare: frames against a reference render", "python tools/jobs/jobs.py compare <job> <ref> --json compare.json"),
    "flicker": ("flicker index of a frame sequence", f"{B} flicker <frames|clip.mp4> --json flicker.json"),
    "lod-check": ("LOD swaps / random id changes between consecutive frames", f"{B} lod-check --scene <F.blend#Cam> --frames A,A+1 --json lodcheck.json"),
    "bench": ("bench.json: presets against the reference (seconds, SSIM, flicker)", f"{B} bench --scene <F.blend>"),
    "styleframes-compare": ("drift of frames against the approved style frame", "python tools/styleframes.py compare <khung chuẩn>.png <khung>.png --json > styleframes_compare.json"),
    "mesh-check": ("mesh report + silhouette IoU of a .glb", f"{B} mesh-check <mesh>.glb --concept <concept>.png --json <mesh>.meshcheck.json"),
    "mesh-prep": ("mesh_report.json of mesh-prep (raw and prepared mesh, IoU)", f"{B} mesh-prep <raw>.glb --out <dir>"),
    "prep": ("prep.json of meshprep.py inside Blender (stages, retopo method)", f"{B} mesh-prep <raw>.glb --out <dir>"),
    "mesh-sidecar": ("<stem>_mesh.json of the review GLB (open edges, islands, stray box)", "python tools/blender/web_glb.py report <file>.glb"),
    "motion-check": ("motion_check.json: slide, kink, pop, penetration, jerk, rotation steps", f"{B} motion-check <model>.blend --json motion_check.json"),
    "generation": ("sidecar of a local ComfyUI run (model, seed, input checks, GPU seconds)", "python tools/comfy/comfy.py run <workflow> ..."),
    "hybrid": ("hybrid.json of a hybrid shot (keys, edits, eye check)", "python tools/comfy/hybrid.py status <shots3d/s<NN>.json>"),
    "eye-check": ("hybrid_approved.json: the key frames the owner approved by eye (a person's decision, recorded by the tool)", "python tools/comfy/hybrid.py approve <shots3d/s<NN>.json> k1=...,k2=... (the owner only)"),
    "ledger": ("rows of the episode ledger whose output is in this folder", "--ledger <out/<project>/<id>/ledger.csv>"),
}
EXPECTED = {"shot": ("render", "flicker", "styleframes-compare", "ledger"),
            "asset": ("mesh-check", "mesh-sidecar", "motion-check", "ledger")}


OWN = object()


class Refused(Exception):
    pass


def _iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rel(path, root):
    try:
        r = os.path.relpath(path, root)
    except ValueError:                         # another drive
        return path.replace("\\", "/")
    return (path if r.startswith("..") else r).replace("\\", "/")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _scalar(v):
    return isinstance(v, (int, float, bool)) or v is None or (isinstance(v, str) and len(v) <= 200)


def pick(d, *keys):
    """The named keys of d that hold a number, bool, short string, or a short list of those."""
    out = {}
    for k in keys:
        v = (d or {}).get(k)
        if k in (d or {}) and (_scalar(v) or (isinstance(v, list) and len(v) <= 8 and all(_scalar(x) for x in v))):
            out[k] = v
    return out


def scalars(d):
    return pick(d, *list(d or {}))


def series(values):
    """n / min / max / mean of a tool's per-frame list (a summary of numbers the tool measured, nothing new)."""
    xs = [float(x) for x in values or [] if isinstance(x, (int, float)) and not isinstance(x, bool)]
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "min": round(min(xs), 4), "max": round(max(xs), 4), "mean": round(sum(xs) / len(xs), 4)}


# ------------------------------------------------------------------ recognisers: doc -> (kind, tool, body) or None
def _render(d, name):
    if not (isinstance(d.get("tool"), str) and d["tool"].endswith(("scene.py", "blendscene.py")) and "engine" in d):
        return None
    n = pick(d, "engine", "device", "look", "preset", "size", "render_size", "output_size", "fps", "frame_count",
             "frames", "samples", "seed", "preview", "passes", "masks", "mean_seconds_per_frame", "total_seconds",
             "blender", "rendered")
    if isinstance(d.get("mp4"), dict):
        n["mp4"] = pick(d["mp4"], "file", "encoder", "decoded_frames")
    for k in ("lod", "mist"):
        if isinstance(d.get(k), dict):
            n[k] = pick(d[k], "mode", "applied", "recipe", "path_points", "noise_removed")
    if isinstance(d.get("seconds_per_frame"), list):
        n["seconds_per_frame"] = series(d["seconds_per_frame"])
    refs = pick(d, "spec", "spec_sha256")
    if isinstance(d.get("scene"), dict):
        refs.update({f"scene_{k}": v for k, v in pick(d["scene"], "file", "sha256", "camera").items()})
    body = {"numbers": n, "refs": refs}
    ch = d.get("checks")
    if isinstance(ch, dict):
        body["verdict"] = {"rotation_findings": len(ch.get("rotation") or []),
                           "rotation_jumps_allowed": ch.get("rotation_jumps_allowed")}
    return "render", d["tool"], body


def _tool_doc(d, name):
    t = d.get("tool")
    if not isinstance(t, str):
        return None
    if t.endswith("blender.py mesh-check"):
        body = {"numbers": {"stats": scalars(d.get("stats")), "silhouette": scalars(d.get("silhouette")),
                            "view": d.get("view"), "glb_info": scalars(d.get("glb_info")),
                            **{k: scalars(d[k]) for k in ("perspective", "porosity", "vertex_colors")
                               if isinstance(d.get(k), dict)}},
                "refs": pick(d, "glb", "glb_sha256", "concept"),
                "verdict": {"warnings": list(d.get("warnings") or [])}}
        return "mesh-check", t, body
    if t.endswith("blender.py mesh-prep"):
        sil = d.get("silhouette") or {}
        body = {"numbers": {"raw": scalars((d.get("raw") or {}).get("stats")),
                            "prep": scalars((d.get("prep") or {}).get("stats")),
                            "silhouette_raw": scalars(sil.get("raw")), "silhouette_prep": scalars(sil.get("prep")),
                            "params": scalars(d.get("params"))},
                "refs": {**pick(d.get("raw") or {}, "glb", "glb_sha256"), **pick(d, "concept"),
                         **{f"file_{k}": v for k, v in scalars(d.get("files")).items()}},
                "verdict": {"warnings": list(d.get("warnings") or [])}}
        return "mesh-prep", t, body
    if t.endswith("meshprep.py"):
        body = {"numbers": {"retopo": scalars(d.get("retopo")), "seconds": scalars(d.get("seconds")),
                            "voxel_size": d.get("voxel_size"),
                            "stages": {k: scalars(v) for k, v in (d.get("stages") or {}).items() if isinstance(v, dict)}},
                "refs": pick(d, "glb", "name"), "verdict": {"notes": list(d.get("notes") or [])}}
        return "prep", t, body
    if t.endswith("blender.py motion-check"):
        acts = {}
        for an, a in (d.get("actions") or {}).items():
            m = a.get("metrics") if isinstance(a.get("metrics"), dict) else {k: v for k, v in a.items() if isinstance(v, dict) and "value" in v}
            acts[an] = {"metrics": {k: pick(v, "value", "limit", "ok") for k, v in m.items() if isinstance(v, dict)},
                        "ok": a.get("ok"), "warnings": list(a.get("warnings") or [])}
        body = {"numbers": {"thresholds": scalars(d.get("thresholds")), "actions": acts},
                "refs": pick(d, "src", "src_sha256", "collection"), "verdict": {"ok": d.get("ok")}}
        return "motion-check", t, body
    if t.endswith("blender.py flicker"):
        return "flicker", t, {"numbers": pick(d, "tex", "smooth", "ratio", "p95", "textured_share", "pairs", "start",
                                              "subject", "subject_share"), "refs": pick(d, "src")}
    if t.endswith("blender.py lod-check"):
        rows = [pick(r, "pairs", "swaps", "random_id_changed", "missing", "lod_mode", "file", "camera")
                for r in d.get("results") or [] if isinstance(r, dict)]
        return "lod-check", t, {"numbers": {"results": rows}}
    if t.endswith("blender.py bench"):
        presets = {k: scalars(v) for k, v in (d.get("presets") or {}).items() if isinstance(v, dict)}
        body = {"numbers": {"presets": presets, "frames_total": (d.get("frames") or {}).get("total"),
                            **pick(d, "size", "reference", "kind")},
                "refs": pick(d, "source"),
                "verdict": {"rule": scalars(d.get("rule")), "passed": d.get("passed"), "picked": d.get("picked"),
                            "closest": d.get("closest"),
                            "per_preset": {k: scalars(v) for k, v in (d.get("verdict") or {}).items() if isinstance(v, dict)}}}
        return "bench", t, body
    if t.endswith("comfy/comfy.py"):
        n = pick(d, "workflow", "model", "seed", "steps", "cfg", "denoise", "lightning", "ref_mode", "res", "width",
                 "height", "size", "frames", "fps", "seconds", "voxel_res", "faces", "texture_size", "bytes",
                 "gpu_seconds", "wall_seconds", "turbo")
        for k in ("mesh", "textures", "fov"):
            if isinstance(d.get(k), dict):
                n[k] = scalars(d[k])
        body = {"numbers": n, "refs": {**pick(d, "req", "prompt_id", "graph_sha256", "workflow_file_sha256", "licence"),
                                       **{f"input_{k}": v for k, v in pick(d.get("input") or {}, "path", "sha256").items()}}}
        v = {}
        if isinstance(d.get("plate"), dict):
            v["plate"] = {**pick(d["plate"], "status"), "reasons": list(d["plate"].get("reasons") or []),
                          "metrics": scalars(d["plate"].get("metrics"))}
        bg = (d.get("input") or {}).get("background") if isinstance(d.get("input"), dict) else None
        if isinstance(bg, dict):
            v["input_background"] = scalars(bg)
        if v:
            body["verdict"] = v
        return "generation", t, body
    if t.endswith("comfy/hybrid.py"):
        edits = d.get("edits") if isinstance(d.get("edits"), dict) else {}
        body = {"numbers": {**pick(d, "shot", "id", "fps", "frames", "size"), "keys": len(d.get("keys") or []),
                            "edits": {k: len(v) for k, v in edits.items() if isinstance(v, list)},
                            "edit_params": scalars(d.get("edit_params"))},
                "refs": pick(d, "spec", "spec_sha256", "assets_sha256"),
                "verdict": {"eye_check": scalars(d.get("approved")) if isinstance(d.get("approved"), dict) else d.get("approved"),
                            "check_sheet": pick(d.get("check_sheet") or {}, "file")}}
        return "hybrid", t, body
    return None


def _shape_doc(d, name):
    if {"reference", "numbers", "limits", "frames"} <= set(d) and isinstance(d["frames"], list):
        rows = [{"frame": r.get("frame"), "numbers": scalars(r.get("numbers")), "diff": scalars(r.get("diff")),
                 "drift": list(r.get("drift") or [])} for r in d["frames"] if isinstance(r, dict)]
        return "styleframes-compare", "tools/styleframes.py compare", {
            "numbers": {"reference": scalars(d.get("numbers")), "limits": scalars(d.get("limits")), "tol": d.get("tol"),
                        "frames": rows},
            "refs": pick(d, "reference", "board"),
            "verdict": {"drift_frames": sum(1 for r in rows if r["drift"])}}
    if {"byte_identical", "ssim_min", "ssim_mean"} <= set(d):
        return "frames-compare", "tools/jobs/jobs.py compare", {
            "numbers": pick(d, "frames", "byte_identical", "pixel_identical", "ssim_min", "ssim_mean", "ssim_threshold"),
            "verdict": {"ok": d.get("ok"), "missing_in_reference": len(d.get("missing_in_reference") or [])}}
    if {"seg", "decoded", "verified"} <= set(d) and name.endswith(".mp4.json"):
        n = pick(d, "seg", "version", "f0", "f1", "frames", "decoded", "size_bytes", "encoder", "crf", "scale", "fps",
                 "deleted_png")
        n["luma"] = series(d.get("luma"))
        return "segment-encode", "tools/jobs/jobs.py encode", {"numbers": n, "verdict": {"verified": d.get("verified")}}
    if {"segments", "decoded", "verified", "frames"} <= set(d) and name.endswith(".mp4.json"):
        return "concat", "tools/jobs/jobs.py concat", {
            "numbers": {**pick(d, "frames", "decoded", "size_bytes", "mode"), "segments": len(d.get("segments") or []),
                        "missing_segments": len(d.get("missing") or [])},
            "refs": pick(d, "file"), "verdict": {"verified": d.get("verified")}}
    if name == "hybrid_approved.json" and isinstance(d.get("keys"), dict):
        return "eye-check", "tools/comfy/hybrid.py approve", {
            "numbers": {"approved_keys": sorted(d["keys"]), "rejected_keys": list(d.get("rejected") or [])},
            "refs": {k: pick(v, "file", "sha256") for k, v in d["keys"].items() if isinstance(v, dict)},
            "_time": d.get("date") if re.match(r"^\d{4}-\d{2}-\d{2}$", str(d.get("date"))) else None}
    if name.endswith("_mesh.json") and d.get("version") == 1 and isinstance(d.get("totals"), dict):
        return "mesh-sidecar", "tools/blender/web_glb.py report", {
            "numbers": {"totals": scalars(d["totals"]), "stray": scalars(d.get("stray")) if isinstance(d.get("stray"), dict) else d.get("stray"),
                        "meshes": len(d.get("meshes") or []), "actions": len(d.get("actions") or [])},
            "refs": pick(d, "source"), "verdict": {"warnings": list(d.get("warnings") or [])}}
    return None


def _journal(lines, name):
    """journal.jsonl: a blender.py render (header + one line per frame) or a jobs.py job (events)."""
    if not lines or not isinstance(lines[0], dict):
        return None
    head = lines[0]
    if isinstance(head.get("tool"), str) and "blender.py" in head["tool"] and "frames" in head:
        done = [l.get("frame") for l in lines[1:] if isinstance(l, dict) and "frame" in l]
        fr = head.get("frames") if isinstance(head.get("frames"), list) and len(head["frames"]) == 2 else None
        planned = (fr[1] - fr[0] + 1) if fr and all(isinstance(x, int) for x in fr) else None
        return "render-journal", head["tool"], {
            "numbers": {**pick(head, "engine", "preset", "frames", "size", "fps", "journal"),
                        "frames_planned": planned, "frames_written": len(set(done)),
                        "last_frame": done[-1] if done else None},
            "refs": pick(head, "spec", "spec_sha256"), "_time": head.get("started")}
    if any(isinstance(l, dict) and "event" in l for l in lines):
        ev = {}
        for l in lines:
            if isinstance(l, dict) and "event" in l:
                ev[l["event"]] = ev.get(l["event"], 0) + 1
        checks = [l for l in lines if isinstance(l, dict) and l.get("event") == "check"]
        body = {"numbers": {"events": dict(sorted(ev.items()))}, "_time": next(
            (l.get("t") for l in reversed(lines) if isinstance(l, dict) and RE_ISO.match(str(l.get("t")))), None)}
        if checks:
            last = checks[-1]
            body["verdict"] = {"last_check": {**pick(last, "frames", "need", "t"),
                                             "problems": list(last.get("problems") or [])[:20]}}
        return "job-journal", "tools/jobs/jobs.py", body
    return None


RE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")


def recognise(path):
    """-> (kind, tool, body) | None (not a measurement the lab's tools write) | raises ValueError (unreadable)."""
    name = os.path.basename(path)
    with open(path, encoding="utf-8-sig", errors="strict") as f:
        text = f.read()
    if name.endswith(".jsonl"):
        lines = [json.loads(l) for l in text.splitlines() if l.strip()]
        return _journal(lines, name) if name == "journal.jsonl" else None
    d = json.loads(text)
    if isinstance(d, dict) and d.get("schema") == SCHEMA:
        return OWN                              # an earlier evidence.json: neither evidence nor an unknown file
    if not isinstance(d, dict):
        return None
    got = _render(d, name) or _tool_doc(d, name) or _shape_doc(d, name)
    if got and "_time" not in got[2]:
        got[2]["_time"] = next((d[k] for k in ("created", "date", "started") if RE_ISO.match(str(d.get(k)))), None)
    return got


# ------------------------------------------------------------------ ledger
def find_ledger(folder, given):
    if given:
        if not os.path.isfile(given):
            raise Refused(f"--ledger {given}: no such file")
        return os.path.abspath(given)
    d = folder
    for _ in range(5):
        p = os.path.join(d, "ledger.csv")
        if os.path.isfile(p):
            return p
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    return None


def _norm(p):
    return os.path.normcase(os.path.abspath(p)).replace("\\", "/").rstrip("/")


def ledger_rows(ledger, folder):
    base, rows = _norm(folder), []
    with open(ledger, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            out = (r.get("out") or "").strip()
            if not out:
                continue
            o = _norm(out if os.path.isabs(out) or re.match(r"^[A-Za-z]:[\\/]", out) else os.path.join(os.path.dirname(ledger), out))
            o2 = out.replace("\\", "/").lower().rstrip("/")
            if o == base or o.startswith(base + "/") or o2 == base.lower() or o2.startswith(base.lower() + "/"):
                rows.append({k: r.get(k) or None for k in ("ts", "kind", "model", "size", "seconds", "count", "status",
                                                           "task_id", "agent")} | {"out": os.path.basename(out)})
    return rows


def ledger_entry(ledger, folder):
    rows = ledger_rows(ledger, folder)
    by = {}
    for r in rows:
        k = f"{r['model']}:{r['status']}"
        by[k] = by.get(k, 0) + 1
    return {"numbers": {"rows": len(rows), "by_model_status": dict(sorted(by.items())), "lines": rows[:200]},
            "_time": max((r["ts"] for r in rows if r["ts"]), default=None)}


# ------------------------------------------------------------------ gather
def candidates(roots, max_depth):
    seen = []
    for root in roots:
        if os.path.isfile(root):
            seen.append(root)
            continue
        base = root.rstrip("\\/").count(os.sep)
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x.lower() not in SKIP_DIRS)
            if d.count(os.sep) - base >= max_depth:
                dirs[:] = []
            seen += [os.path.join(d, f) for f in sorted(files) if f.endswith((".json", ".jsonl"))]
    return list(dict.fromkeys(seen))


def guess_kind(folder, found):
    kinds = {e["kind"] for e in found}
    if re.match(r"^s\d{2,3}(_|$)", os.path.basename(folder)) or (kinds & {"render-journal", "job-journal", "segment-encode"}):
        return "shot"
    if kinds & {"mesh-check", "mesh-prep", "prep", "mesh-sidecar", "motion-check"}:
        return "asset"
    try:
        names = os.listdir(folder)
    except OSError:
        names = []
    if any(n.lower().endswith((".glb", ".gltf", ".blend")) for n in names) and "render" not in kinds:
        return "asset"
    return "shot" if "render" in kinds else "asset"


def gather(folder, kind="auto", ledger=None, also=(), max_depth=6, created=None):
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        raise Refused(f"{folder}: not a folder")
    entries, unknown, skipped = [], [], []
    for path in candidates([folder] + [os.path.abspath(p) for p in also], max_depth):
        rel = _rel(path, folder)
        try:
            if os.path.getsize(path) > MAX_BYTES:
                skipped.append({"source": rel, "why": f"larger than {MAX_BYTES // (1024 * 1024)} MB"})
                continue
            got = recognise(path)
        except (OSError, ValueError, UnicodeDecodeError) as e:
            skipped.append({"source": rel, "why": f"unreadable: {type(e).__name__}"})
            continue
        except (AttributeError, TypeError, KeyError) as e:      # a known tool's report with an unexpected shape
            skipped.append({"source": rel, "why": f"unexpected shape: {type(e).__name__}"})
            continue
        if got is OWN:
            continue
        if got is None:
            unknown.append(rel)
            continue
        k, tool, body = got
        t = body.pop("_time", None)
        e = {"kind": k, "status": "found", "tool": tool, "source": rel, "source_sha256": _sha(path),
             "time": t if t else _iso(os.path.getmtime(path)), "time_source": "content" if t else "mtime"}
        e.update(body)
        entries.append(e)
    led = find_ledger(folder, ledger)
    if led:
        body = ledger_entry(led, folder)
        t = body.pop("_time", None)
        entries.append({"kind": "ledger", "status": "found", "tool": "tools/ark.py ledger (ledger.csv)",
                        "source": _rel(led, folder), "source_sha256": _sha(led),
                        "time": t if t else _iso(os.path.getmtime(led)), "time_source": "content" if t else "mtime", **body})
    if kind == "auto":
        kind = guess_kind(folder, entries)
    have = {e["kind"] for e in entries}
    for k in EXPECTED[kind]:
        if k not in have:
            entries.append({"kind": k, "status": "missing", "what": KINDS[k][0], "how": KINDS[k][1]})
    order = list(KINDS)
    entries.sort(key=lambda e: (order.index(e["kind"]), e["status"] != "found", e.get("source", "")))
    for i, e in enumerate(entries, 1):
        e["id"] = f"E{i:03d}"
    found = {}
    for e in entries:
        if e["status"] == "found":
            found[e["kind"]] = found.get(e["kind"], 0) + 1
    return {"schema": SCHEMA, "version": VERSION, "tool": TOOL,
            "created": created or _iso(dt.datetime.now(dt.timezone.utc).timestamp()),
            "subject": {"kind": kind, "path": folder.replace("\\", "/"), "name": os.path.basename(folder)},
            "expected": list(EXPECTED[kind]),
            "summary": {"found": found, "missing": [e["kind"] for e in entries if e["status"] == "missing"]},
            "evidence": [{"id": e.pop("id"), **e} for e in entries],
            "unrecognised": {"count": len(unknown), "files": unknown[:MAX_UNRECOGNISED]},
            "skipped": skipped}


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="gather the measurements the lab's tools wrote for a shot or an asset",
                                 epilog="exit 0 written · 1 --strict and something expected is missing · 2 refused")
    ap.add_argument("folder", help="a shot folder (renders3d/s<NN>, a job folder) or an asset folder")
    ap.add_argument("--kind", choices=("auto", "shot", "asset"), default="auto")
    ap.add_argument("--out", default=None, help="write evidence.json here (must not exist); default: print")
    ap.add_argument("--ledger", default=None, help="the episode ledger.csv (default: ledger.csv in the folder or up to 4 parents)")
    ap.add_argument("--also", nargs="+", default=[], metavar="PATH", help="more files or folders to read (measurements kept elsewhere)")
    ap.add_argument("--max-depth", type=int, default=6, help="folder levels read below each root (default 6)")
    ap.add_argument("--strict", action="store_true", help="exit 1 when an expected measurement is missing")
    ap.add_argument("--created", default=None, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    try:
        if a.out and os.path.exists(a.out):
            raise Refused(f"{a.out} exists (nothing is overwritten: write evidence_v<NN>.json)")
        for p in a.also:
            if not os.path.exists(p):
                raise Refused(f"--also {p}: no such file or folder")
        doc = gather(a.folder, a.kind, a.ledger, a.also, a.max_depth, a.created)
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    text = json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "x", encoding="utf-8", newline="") as f:
            f.write(text)
        s = doc["summary"]
        print(f"evidence: {doc['subject']['kind']} {doc['subject']['name']}: "
              f"{sum(s['found'].values())} measurement file(s) in {len(s['found'])} kind(s), "
              f"missing: {', '.join(s['missing']) or 'none'}, {doc['unrecognised']['count']} unrecognised -> {a.out}")
    else:
        sys.stdout.write(text)
    return 1 if (a.strict and doc["summary"]["missing"]) else 0


if __name__ == "__main__":
    sys.exit(main())
