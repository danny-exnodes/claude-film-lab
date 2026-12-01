"""The asset kit of a project's sa ban (env.py kit add|lod|check|index): out/<project>/assets/kit/ (never committed).

Layout: <kit>/assets/<id>/<id>_lod0.glb, <id>_lod1.glb, <id>_impostor.png, asset.json (one record per asset);
<kit>/kit.json + <kit>/KIT-INDEX.md are written by `kit index` from the records.
kit.json v1: {"version": 1, "assets": [{"id", "kind", "lod": {"lod0", "lod1", "impostor"} (paths relative to the
kit, null when missing), "height_m", "footprint_m", "tris": {"lod0", "lod1"}, "source", "licence", "interior",
"tags"}]}
Which model makes which thing (blender-method.md): karst / big rock -> hunyuan3d (solid blank), house, architecture,
bamboo -> trellis2, tree -> modular-tree (Blender extension, by hand), small rock -> cc0 scan, rice field -> cc0 PBR,
water -> shader. Each kind wants 10-30 variants (fewer is a warning). A house the camera flies through needs an
interior (tag flythrough + --interior). Hunyuan-made assets carry the Tencent licence: ASSETS.md (CLAUDE.md).
GLBs are glTF Y-up metres: height = the bounding box's Y extent, footprint = the larger of its X and Z extents.
"""
import json
import os
import re
import shutil
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:                      # siblings (glb.py) when loaded by path
    sys.path.insert(0, _HERE)
import glb  # noqa: E402

KINDS = ("tree", "rock", "house", "bamboo", "shrub", "grass", "karst", "bridge", "boat", "fence", "prop")
SOURCES = ("modular-tree", "trellis2", "hunyuan3d", "procedural", "cc0", "scan", "hand")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,60}$")
LOD_FILES = {"lod0": "{id}_lod0.glb", "lod1": "{id}_lod1.glb", "impostor": "{id}_impostor.png"}
VARIANTS_MIN, VARIANTS_MAX = 10, 30
HEIGHT_TOL = 0.15


class KitError(Exception):
    """A refusal (exit 2)."""


def asset_dir(kit, aid):
    return os.path.join(kit, "assets", aid)


def records(kit):
    """Every asset.json of a kit, sorted by id."""
    root = os.path.join(kit, "assets")
    out = []
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        p = os.path.join(root, name, "asset.json")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                out.append(json.load(f))
    return out


def measure(path):
    """{"height_m", "footprint_m", "tris", "verts", "bbox"} of a GLB (glTF Y-up)."""
    parts = glb.read(path)
    lo, hi = glb.bbox(parts)
    ext = hi - lo
    c = glb.counts(parts)
    return {"height_m": round(float(ext[1]), 3), "footprint_m": round(float(max(ext[0], ext[2])), 3),
            "tris": c["tris"], "verts": c["verts"], "bbox": [lo.round(4).tolist(), hi.round(4).tolist()]}


def _write_json(path, data):
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def add(kit, aid, kind, lod0, height_m, source, licence, lod1=None, impostor=None, interior=False, tags=()):
    """Copy an asset into the kit (never overwrites) and write its record. -> record."""
    if not ID_RE.match(aid):
        raise KitError(f"--id {aid!r}: lower-case letters, digits and '-' (e.g. cay-thong-03)")
    if kind not in KINDS:
        raise KitError(f"--kind {kind!r}: one of {', '.join(KINDS)}")
    src_kind = source.split(":", 1)[0]
    if src_kind not in SOURCES:
        raise KitError(f"--source {source!r}: one of {', '.join(SOURCES)} (cc0:<site>:<id> names a CC0 asset)")
    if not licence or not licence.strip():
        raise KitError("--licence: the asset's licence (CC0, MIT (TRELLIS.2), Tencent Hunyuan 3D 2.1 Community, ...)")
    if not height_m or height_m <= 0:
        raise KitError("--height-m must be > 0 (the real height of the thing, metres)")
    files = {"lod0": lod0, "lod1": lod1, "impostor": impostor}
    for k, p in files.items():
        if p and not os.path.isfile(p):
            raise KitError(f"--{k} {p}: no such file")
        if p and k != "impostor" and not p.lower().endswith(".glb"):
            raise KitError(f"--{k} {p}: a .glb")
        if p and k == "impostor" and not p.lower().endswith(".png"):
            raise KitError(f"--impostor {p}: a .png")
    d = asset_dir(kit, aid)
    if os.path.exists(os.path.join(d, "asset.json")):
        raise KitError(f"{aid} is already in the kit ({d}): another variant needs another --id")
    try:
        m = measure(lod0)
    except glb.GlbError as e:
        raise KitError(str(e))
    os.makedirs(d, exist_ok=True)
    rec = {"id": aid, "kind": kind, "lod": {"lod0": None, "lod1": None, "impostor": None}, "height_m": float(height_m),
           "measured": m, "source": source, "licence": licence.strip(), "interior": bool(interior),
           "tags": sorted({t.strip() for t in tags if t and t.strip()})}
    for k, p in files.items():
        if p:
            dst = os.path.join(d, LOD_FILES[k].format(id=aid))
            if os.path.exists(dst):
                raise KitError(f"{dst} exists: not replaced")
            shutil.copyfile(p, dst)
            rec["lod"][k] = os.path.relpath(dst, kit).replace(os.sep, "/")
    if rec["lod"]["lod1"]:
        rec["measured_lod1"] = measure(os.path.join(kit, rec["lod"]["lod1"]))
    _write_json(os.path.join(d, "asset.json"), rec)
    return rec


def cluster(part, cell):
    """Vertex clustering of one part on a grid of `cell` metres. -> part (uv of each cluster's first vertex)."""
    V, F = part["V"], part["F"]
    q = np.floor((V - V.min(0)) / cell).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    inv = inv.reshape(-1)
    k = len(first)
    cnt = np.bincount(inv, minlength=k).astype(float)
    NV = np.stack([np.bincount(inv, weights=V[:, j], minlength=k) for j in range(3)], 1) / cnt[:, None]
    NF = inv[F]
    ok = (NF[:, 0] != NF[:, 1]) & (NF[:, 1] != NF[:, 2]) & (NF[:, 2] != NF[:, 0])
    NF = NF[ok]
    if len(NF):                                  # two faces on the same three clusters: keep one
        _, first_face = np.unique(np.sort(NF, axis=1), axis=0, return_index=True)
        NF = NF[np.sort(first_face)]
    out = {"V": NV, "F": NF.astype(np.int64), "uv": part["uv"][first] if part.get("uv") is not None else None,
           "N": None, "color": part["color"][first] if part.get("color") is not None else None,
           "texture": part.get("texture"), "mime": part.get("mime")}
    return out


def make_lod1(src, dst, ratio=0.15):
    """LOD1 of a GLB by vertex clustering: the cell size is searched so the triangles fall to about `ratio` of the
    source (textures and UVs kept). Written only when dst is missing. -> {"tris_lod0", "tris_lod1", "cell_m"}."""
    if os.path.exists(dst):
        raise KitError(f"{dst} exists: not replaced")
    parts = glb.read(src)
    lo, hi = glb.bbox(parts)
    diag = float(np.linalg.norm(hi - lo)) or 1.0
    want = max(4, int(glb.counts(parts)["tris"] * ratio))
    a, b, best = diag / 2000, diag / 2, None
    for _ in range(24):
        cell = (a * b) ** 0.5
        out = [cluster(p, cell) for p in parts]
        n = sum(len(p["F"]) for p in out)
        if best is None or abs(n - want) < abs(best[1] - want):
            best = (out, n, cell)
        if n > want:
            a = cell
        else:
            b = cell
        if abs(n - want) <= max(2, 0.05 * want):
            break
    out, n, cell = best
    out = [p for p in out if len(p["F"])]
    glb.write_parts(dst, out)
    return {"tris_lod0": glb.counts(parts)["tris"], "tris_lod1": int(n), "cell_m": round(float(cell), 5)}


def lod(kit, aid, ratio=0.15):
    d = asset_dir(kit, aid)
    p = os.path.join(d, "asset.json")
    if not os.path.isfile(p):
        raise KitError(f"no asset {aid} in {kit}")
    with open(p, encoding="utf-8") as f:
        rec = json.load(f)
    if rec["lod"].get("lod1"):
        raise KitError(f"{aid} already has a LOD1 ({rec['lod']['lod1']}): not replaced")
    dst = os.path.join(d, LOD_FILES["lod1"].format(id=aid))
    info = make_lod1(os.path.join(kit, rec["lod"]["lod0"]), dst, ratio)
    rec["lod"]["lod1"] = os.path.relpath(dst, kit).replace(os.sep, "/")
    rec["measured_lod1"] = measure(dst)
    rec["lod1_from"] = dict(info, ratio=ratio)
    _write_json(p, rec)
    return rec, info


def check(kit, recs=None):
    """-> (errors, warnings) of the kit."""
    recs = records(kit) if recs is None else recs
    err, warn = [], []
    if not recs:
        err.append(f"{kit}: no asset (env.py kit add)")
    by_kind = {}
    for r in recs:
        aid = r["id"]
        by_kind.setdefault(r["kind"], []).append(aid)
        for k in ("lod0", "lod1"):
            p = r["lod"].get(k)
            if not p:
                err.append(f"{aid}: no {k}" + (" (env.py kit lod)" if k == "lod1" else ""))
            elif not os.path.isfile(os.path.join(kit, p)):
                err.append(f"{aid}: {k} file missing ({p})")
        if not r["lod"].get("impostor"):
            warn.append(f"{aid}: no impostor (far LOD falls back to lod1; render one with blender.py turntable "
                        "--stills front)")
        m = r.get("measured") or {}
        if m.get("height_m"):
            dev = abs(m["height_m"] - r["height_m"]) / r["height_m"]
            if dev > HEIGHT_TOL:
                err.append(f"{aid}: the GLB is {m['height_m']:g} m tall, the record says {r['height_m']:g} m "
                           f"({dev:.0%} off): scale the model to metres (glTF Y-up) or fix --height-m")
        if r.get("measured_lod1") and m.get("tris") and r["measured_lod1"]["tris"] >= m["tris"]:
            err.append(f"{aid}: LOD1 has {r['measured_lod1']['tris']} triangles, not fewer than LOD0's {m['tris']}")
        if not r.get("source") or not r.get("licence"):
            err.append(f"{aid}: source and licence are required")
        if "flythrough" in r.get("tags", []) and not r.get("interior"):
            err.append(f"{aid}: tagged flythrough without an interior (the camera flies through it: --interior)")
        if str(r.get("source", "")).startswith("hunyuan3d"):
            warn.append(f"{aid}: made with Hunyuan3D: record it in ASSETS.md with the Tencent Hunyuan 3D 2.1 Community "
                        "License (not valid in the EU, UK, South Korea)")
    for kind, ids in sorted(by_kind.items()):
        if len(ids) < VARIANTS_MIN:
            warn.append(f"kind {kind}: {len(ids)} variant(s), {VARIANTS_MIN}-{VARIANTS_MAX} wanted (repetition shows)")
        elif len(ids) > VARIANTS_MAX:
            warn.append(f"kind {kind}: {len(ids)} variants, more than {VARIANTS_MAX} (memory)")
    return err, warn


def index(kit):
    """Write <kit>/kit.json and <kit>/KIT-INDEX.md from the records. -> kit dict."""
    recs = records(kit)
    assets = []
    for r in recs:
        m, m1 = r.get("measured") or {}, r.get("measured_lod1") or {}
        assets.append({"id": r["id"], "kind": r["kind"], "lod": r["lod"], "height_m": r["height_m"],
                       "footprint_m": m.get("footprint_m"), "tris": {"lod0": m.get("tris"), "lod1": m1.get("tris")},
                       "source": r["source"], "licence": r["licence"], "interior": r.get("interior", False),
                       "tags": r.get("tags", [])})
    data = {"version": 1, "assets": assets}
    _write_json(os.path.join(kit, "kit.json"), data)
    lines = ["# KIT-INDEX", "", f"Bộ asset của sa bàn: {len(assets)} asset. Viết bởi `tools/env/env.py kit index` "
             "(không sửa tay).", ""]
    for kind in sorted({a["kind"] for a in assets}):
        rows = [a for a in assets if a["kind"] == kind]
        lines += [f"## {kind} ({len(rows)} biến thể)", "",
                  "| id | cao (m) | nền (m) | tam giác LOD0/LOD1 | impostor | nội thất | nguồn | giấy phép |",
                  "|---|---|---|---|---|---|---|---|"]
        for a in rows:
            lines.append(f"| {a['id']} | {a['height_m']:g} | {a['footprint_m'] or '?'} | {a['tris']['lod0']}/"
                         f"{a['tris']['lod1'] or '-'} | {'có' if a['lod'].get('impostor') else '-'} | "
                         f"{'có' if a['interior'] else '-'} | {a['source']} | {a['licence']} |")
        lines.append("")
    with open(os.path.join(kit, "KIT-INDEX.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    return data


def load_kit(path):
    """kit.json -> (dict, base folder)."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("assets"), list):
        raise KitError(f"{path}: not a kit.json v1 (env.py kit index)")
    return data, os.path.dirname(os.path.abspath(path))
