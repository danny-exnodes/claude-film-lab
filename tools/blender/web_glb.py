#!/usr/bin/env python3
"""GLB for the web (review "Xem model"): triangle budget with instances, stray bounding box, light preview, mesh
diagnostics sidecar. Host CLI + pure functions; stdlib at import (numpy lazily), never imports bpy, so Blender's own
Python (tools/blender/bpy_web_glb.py) imports it too.

  python tools/blender/web_glb.py check <file.glb> [--warn-tris 5000000] [--max-tris 15000000] [--json]
  python tools/blender/web_glb.py report <file.glb> [--out <stem>_mesh.json] [--max-segments 4000]
  python tools/blender/web_glb.py export <file.blend|file.glb>[#Collection] --out <x.glb> [--preview]
         [--full-out <x_full.glb>] [--max-tris 300000] [--texture-size 1024] [--image-format webp|jpeg|auto]
         [--compress draco|meshopt|none] [--ktx2] [--animations auto|on|off] [--lod auto|off] [--hair drop|ribbons]
         [--hair-max 3000] [--proxy-from 64] [--proxy-tris 1500] [--gpu-instances auto|on|off]
         [--clamp-heightfield auto|off] [--motion <motion_check.json>] [--no-mesh-report] [--skip-if <fingerprint>]
         [--blender PATH] [--timeout 1800] [--review BUILD] [--label L] [--dry-run]
  python tools/blender/web_glb.py tools          # encoders available to the export (plan only, nothing fetched)

check   rendered triangles = every placement of a mesh x its EXT_mesh_gpu_instancing instance count (what the GPU
        draws each frame); WARN over --warn-tris, exit 1 over --max-tris; the bounding box against the robust box
        (1-99 % of sampled world vertices, one point set per instance): a ratio > 3 = stray points (terrain sentinel
        vertices, an instance on a hole) that would make a viewer frame a speck.
report  mesh diagnostics sidecar <stem>_mesh.json v1 (boundary / over-shared edges with their segments, degenerate
        triangles, islands, UV, watertight) of an uncompressed GLB (the full file: the phôi's real holes).
export  headless Blender (CPU, no render, no GPU lock: the same class of job as the review watcher's export) runs
        tools/blender/bpy_web_glb.py: --preview = light copy (<= --max-tris rendered triangles with instances counted,
        textures <= --texture-size px WebP q80, Draco, the <stem>_lod1.blend / <X>_LOD1 collection preferred, hair
        curves dropped and counted), actions exported with skins (glTF animations, `label_vi` custom property of each
        action in the sidecar), plus the sidecar and <out>.json (export stats, content fingerprint). --skip-if FP:
        Blender only fingerprints the file and writes nothing but <out>.json {"unchanged": true} when it is FP.
tools   Blender 5.3 has the Draco, meshopt and KTX2 encoders built in (no gltfpack needed); prints what is found.
Never overwrites (--out, --full-out, the sidecar). Exit: 0 ok · 1 Blender failed / over the --max-tris refuse
budget (check) · 2 refused (bad flags, input missing, output exists, no Blender, compressed file for report).
"""
import argparse
import importlib.util
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(os.path.dirname(HERE))
BPY_SCRIPT = os.path.join(HERE, "bpy_web_glb.py")
GLBSTEP = os.path.join(LAB, "tools", "review", "glbstep.py")
WARN_TRIS = 5_000_000
MAX_TRIS = 15_000_000
PREVIEW_TRIS = 300_000
STRAY_FACTOR = 3.0
MAX_SEGMENTS = 4000
REPORT_MAX_TRIS = 3_000_000          # report_glb on bigger files is slow and the sidecar would be huge
COMPRESSED = {"KHR_draco_mesh_compression": "draco", "EXT_meshopt_compression": "meshopt",
              "KHR_meshopt_compression": "meshopt"}
COMPONENT_SIZE = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}


class WebGlbError(Exception):
    """A file that cannot be read or a request that is refused (exit 2)."""


# --- names ------------------------------------------------------------------------------------------------------------
def _stem(path):
    base = os.path.basename(str(path))
    return os.path.splitext(base)[0]


def sidecar_name(glb):
    """'x.glb' / 'x_preview.glb' -> 'x_mesh.json' beside it (the sidecar always describes the full mesh)."""
    stem = _stem(glb)
    if stem.endswith("_preview"):
        stem = stem[:-len("_preview")]
    return os.path.join(os.path.dirname(str(glb)), stem + "_mesh.json")


def preview_name(glb):
    """'x.glb' -> 'x_preview.glb' beside it."""
    return os.path.join(os.path.dirname(str(glb)), _stem(glb) + "_preview.glb")


def motion_name(blend):
    """'<dir>/x.blend' -> '<dir>/x_motion.json' (blender.py motion-check --json writes it there by convention)."""
    return os.path.join(os.path.dirname(str(blend)), _stem(blend) + "_motion.json")


def find_lod(blend):
    """The light sibling of a .blend for the preview: <stem>_lod1.blend, else <slug>_lod1.blend (the stem without
    its _vNN), beside it; None when there is none."""
    folder, stem = os.path.dirname(os.path.abspath(str(blend))), _stem(blend)
    if stem.lower().endswith("_lod1"):
        return None
    names = [stem + "_lod1.blend"]
    base = stem
    for sep in ("_v",):
        i = stem.lower().rfind(sep)
        if i > 0 and stem[i + 2:].isdigit():
            base = stem[:i]
    if base != stem:
        names.append(base + "_lod1.blend")
    for n in names:
        p = os.path.join(folder, n)
        if os.path.isfile(p):
            return p
    return None


# --- GLB reading (stdlib) ---------------------------------------------------------------------------------------------
def read_chunks(path):
    """(gltf JSON dict, BIN chunk bytes or b'') of a binary glTF 2.0 file. WebGlbError when it is not one."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise WebGlbError(f"cannot read {path} ({e})")
    if len(data) < 20:
        raise WebGlbError("not a GLB (too short)")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF":
        raise WebGlbError("not a GLB (no glTF magic)")
    if version != 2:
        raise WebGlbError(f"glTF version {version}, only 2 is read")
    gltf, binary, off = None, b"", 12
    while off + 8 <= min(length, len(data)):
        clen, ctype = struct.unpack_from("<II", data, off)
        chunk = data[off + 8:off + 8 + clen]
        if ctype == 0x4E4F534A:
            try:
                gltf = json.loads(chunk.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as e:
                raise WebGlbError(f"bad JSON chunk ({e})")
        elif ctype == 0x004E4942 and not binary:
            binary = chunk
        off += 8 + clen + (-clen % 4)
    if not isinstance(gltf, dict):
        raise WebGlbError("no JSON chunk")
    return gltf, binary


def _mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _trs(t=(0, 0, 0), r=(0, 0, 0, 1), s=(1, 1, 1)):
    x, y, z, w = r
    m = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[m[0][0] * s[0], m[0][1] * s[1], m[0][2] * s[2], t[0]],
            [m[1][0] * s[0], m[1][1] * s[1], m[1][2] * s[2], t[1]],
            [m[2][0] * s[0], m[2][1] * s[1], m[2][2] * s[2], t[2]],
            [0.0, 0.0, 0.0, 1.0]]


def node_matrix(node):
    if "matrix" in node:
        m = [float(v) for v in node["matrix"]]
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]      # column-major in glTF
    return _trs(node.get("translation", (0, 0, 0)), node.get("rotation", (0, 0, 0, 1)), node.get("scale", (1, 1, 1)))


def _apply(m, p):
    return [m[0][0] * p[0] + m[0][1] * p[1] + m[0][2] * p[2] + m[0][3],
            m[1][0] * p[0] + m[1][1] * p[1] + m[1][2] * p[2] + m[1][3],
            m[2][0] * p[0] + m[2][1] * p[1] + m[2][2] * p[2] + m[2][3]]


def placements(gltf):
    """[(mesh index, world matrix (4x4 lists), node index)] of the default scene (every mesh once when no nodes)."""
    meshes, nodes = gltf.get("meshes") or [], gltf.get("nodes") or []
    if not nodes:
        return [(i, _trs(), None) for i in range(len(meshes))]
    scenes = gltf.get("scenes") or []
    if scenes:
        si = gltf.get("scene", 0)
        roots = (scenes[si] if isinstance(si, int) and 0 <= si < len(scenes) else scenes[0]).get("nodes") or []
    else:
        kids = {c for n in nodes for c in n.get("children") or []}
        roots = [i for i in range(len(nodes)) if i not in kids]
    out, seen = [], set()
    stack = [(i, _trs()) for i in reversed(roots)]
    while stack:
        i, parent = stack.pop()
        if not isinstance(i, int) or i in seen or not 0 <= i < len(nodes):
            continue
        seen.add(i)
        m = _mat_mul(parent, node_matrix(nodes[i]))
        if isinstance(nodes[i].get("mesh"), int) and 0 <= nodes[i]["mesh"] < len(meshes):
            out.append((nodes[i]["mesh"], m, i))
        stack.extend((c, m) for c in reversed(nodes[i].get("children") or []))
    return out


def instancing(node):
    """The EXT_mesh_gpu_instancing attributes of a node ({} when none)."""
    ext = (node or {}).get("extensions") or {}
    return ((ext.get("EXT_mesh_gpu_instancing") or {}).get("attributes")) or {}


def instance_count(gltf, node):
    attrs = instancing(node)
    acc = gltf.get("accessors") or []
    counts = [acc[i].get("count", 0) for i in attrs.values() if isinstance(i, int) and 0 <= i < len(acc)]
    return max(counts) if counts else 1


def mesh_tris(gltf, mesh):
    """Triangles of a glTF mesh (triangle primitives; strips/fans counted as n-2) from the accessor counts."""
    acc = gltf.get("accessors") or []
    total = 0
    for prim in mesh.get("primitives") or []:
        pos = (prim.get("attributes") or {}).get("POSITION")
        idx = prim.get("indices")
        n = acc[idx].get("count", 0) if isinstance(idx, int) and 0 <= idx < len(acc) else (
            acc[pos].get("count", 0) if isinstance(pos, int) and 0 <= pos < len(acc) else 0)
        mode = prim.get("mode", 4)
        if mode == 4:
            total += n // 3
        elif mode in (5, 6):
            total += max(0, n - 2)
    return total


def mesh_verts(gltf, mesh):
    acc = gltf.get("accessors") or []
    total = 0
    for prim in mesh.get("primitives") or []:
        pos = (prim.get("attributes") or {}).get("POSITION")
        if isinstance(pos, int) and 0 <= pos < len(acc):
            total += acc[pos].get("count", 0)
    return total


def _first(v):
    """The first number of an accessor min/max (a list; tolerant of a bare number or junk)."""
    if isinstance(v, list) and v:
        v = v[0]
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def _np():
    try:
        import numpy as np
        return np
    except ImportError:
        return None


def _meshcheck():
    """tools/blender/meshcheck.py (the one numpy GLB reader), loaded by path."""
    mod = sys.modules.get("film_meshcheck_for_web_glb")
    if mod is None:
        spec = importlib.util.spec_from_file_location("film_meshcheck_for_web_glb", os.path.join(HERE, "meshcheck.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules["film_meshcheck_for_web_glb"] = mod
    return mod


def _instance_matrices(gltf, binary, node, np):
    """(k, 4, 4) local matrices of a node's GPU instances, or None (no instancing / unreadable)."""
    attrs = instancing(node)
    if not attrs:
        return None
    mc = _meshcheck()
    n = instance_count(gltf, node)

    def read(name, width, default):
        if name not in attrs:
            return np.tile(np.array(default, np.float64), (n, 1))
        acc = gltf["accessors"][attrs[name]]
        a = mc.accessor(gltf, binary, attrs[name]).astype(np.float64)[:, :width]
        if acc.get("normalized") and acc.get("componentType") in (5120, 5122):
            a = np.maximum(a / (127.0 if acc["componentType"] == 5120 else 32767.0), -1.0)
        return a

    try:
        t, r, s = read("TRANSLATION", 3, (0, 0, 0)), read("ROTATION", 4, (0, 0, 0, 1)), read("SCALE", 3, (1, 1, 1))
    except Exception:
        return None
    x, y, z, w = r[:, 0], r[:, 1], r[:, 2], r[:, 3]
    M = np.zeros((n, 4, 4))
    M[:, 0, 0], M[:, 0, 1], M[:, 0, 2] = 1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)
    M[:, 1, 0], M[:, 1, 1], M[:, 1, 2] = 2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)
    M[:, 2, 0], M[:, 2, 1], M[:, 2, 2] = 2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)
    M[:, :3, :3] *= s[:, None, :]
    M[:, :3, 3] = t
    M[:, 3, 3] = 1
    return M


def _bounds_corners(gltf, mesh):
    """8 corners of the union of the POSITION accessor min/max of a mesh's primitives, or None."""
    acc = gltf.get("accessors") or []
    lo, hi = None, None
    for prim in mesh.get("primitives") or []:
        pos = (prim.get("attributes") or {}).get("POSITION")
        if not isinstance(pos, int) or not 0 <= pos < len(acc):
            continue
        a = acc[pos]
        if not (isinstance(a.get("min"), list) and isinstance(a.get("max"), list)
                and len(a["min"]) >= 3 and len(a["max"]) >= 3):
            continue
        mn, mx = [float(v) for v in a["min"][:3]], [float(v) for v in a["max"][:3]]
        lo = mn if lo is None else [min(p, q) for p, q in zip(lo, mn)]
        hi = mx if hi is None else [max(p, q) for p, q in zip(hi, mx)]
    if lo is None:
        return None
    return [[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]


# --- robust box, stray points, budget ---------------------------------------------------------------------------------
def _box(lo, hi):
    return {"min": [round(float(v), 4) for v in lo], "max": [round(float(v), 4) for v in hi]}


def box_diag(box):
    if not box:
        return 0.0
    return math.sqrt(sum((float(b) - float(a)) ** 2 for a, b in zip(box["min"], box["max"])))


def robust_box(points, lo=1.0, hi=99.0, pad=0.02, near=1.0):
    """{"min","max","pct"}: start from the per-axis percentile box lo..hi, then grow it to the bounding box of the
    points within `near` x its size until it stops growing (a dense small part does not hide a sparse wide terrain;
    sentinel vertices 50 km away stay out), padded by pad x its size. None when there are no finite points."""
    np = _np()
    if np is None:
        raise WebGlbError("numpy is needed for the robust box")
    P = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    P = P[np.isfinite(P).all(axis=1)]
    if not len(P):
        return None
    a, b = np.percentile(P, lo, axis=0), np.percentile(P, hi, axis=0)
    for _ in range(12):                      # grow while points lie within `near` x the current size
        size = max(float(np.max(b - a)), 1e-9)
        d = np.maximum(np.maximum(a - P, P - b), 0.0).max(axis=1)
        K = P[d <= near * size]
        if not len(K):
            break
        na, nb = K.min(0), K.max(0)
        if np.allclose(na, a) and np.allclose(nb, b):
            break
        a, b = na, nb
    span = b - a
    out = _box(a - pad * span, b + pad * span)
    out["pct"] = [lo, hi]
    return out


def clip_box(box, within):
    """box limited to `within` (the padding of the robust box never reaches past the full bounding box)."""
    if not box or not within:
        return box
    out = dict(box)
    out["min"] = [max(a, b) for a, b in zip(box["min"], within["min"])]
    out["max"] = [min(a, b) for a, b in zip(box["max"], within["max"])]
    return out


def stray_verdict(full, robust, factor=STRAY_FACTOR):
    """{"ratio": full diagonal / robust diagonal, "verdict": ratio > factor}."""
    rd, fd = box_diag(robust), box_diag(full)
    ratio = fd / rd if rd > 1e-12 else (1.0 if fd <= 1e-12 else float("inf"))
    ratio = round(ratio, 3) if math.isfinite(ratio) else 1e9
    return {"ratio": ratio, "verdict": bool(ratio > factor)}


def stray_mask(points, robust=None, k=20.0):
    """Bool array: points farther than k x the robust box size from the robust box (terrain hole vertices, a tree
    placed on a hole). robust defaults to robust_box(points)."""
    np = _np()
    P = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if not len(P):
        return np.zeros(0, bool)
    robust = robust or robust_box(P)
    lo, hi = np.array(robust["min"]), np.array(robust["max"])
    size = max(float(np.max(hi - lo)), 1e-9)
    d = np.maximum(np.maximum(lo - P, P - hi), 0.0).max(axis=1)
    return d > k * size


def budget_verdict(rendered, warn=WARN_TRIS, refuse=MAX_TRIS):
    rendered = int(rendered or 0)
    return "refuse" if refuse and rendered > refuse else "warn" if warn and rendered > warn else "ok"


def allocate(meshes, budget, min_tris=64, proxy_from=None, proxy_tris=1500):
    """Triangle target per mesh so that sum(target x instances) <= budget. meshes: [{"name", "tris", "instances"}].
    Meshes used >= proxy_from times are capped at proxy_tris first (trees and rocks are only instancing proxies);
    then one common scale s (binary search) shrinks every mesh to max(min_tris, s x tris), never above its tris.
    -> {name: target}; the floors are returned when even they exceed the budget (the caller warns)."""
    caps = {}
    for m in meshes:
        tris, inst = int(m.get("tris") or 0), max(1, int(m.get("instances") or 1))
        cap = tris
        if proxy_from and inst >= proxy_from:
            cap = min(tris, int(proxy_tris))
        caps[m["name"]] = (tris, cap, inst)

    def total(s):
        return sum(min(cap, max(min(min_tris, cap), int(s * cap))) * inst for _, cap, inst in caps.values())

    def targets(s):
        return {n: min(cap, max(min(min_tris, cap), int(s * cap))) for n, (_, cap, _i) in caps.items()}

    if total(1.0) <= budget:
        return targets(1.0)
    lo, hi = 0.0, 1.0
    for _ in range(50):
        mid = (lo + hi) / 2
        if total(mid) <= budget:
            lo = mid
        else:
            hi = mid
    return targets(lo)


# --- inspect -----------------------------------------------------------------------------------------------------------
def inspect(path, sample=200_000, warn=WARN_TRIS, refuse=MAX_TRIS):
    """Counts, budget and bounding boxes of a GLB. Without numpy the bounding boxes are left out (None)."""
    gltf, binary = read_chunks(path)
    try:
        return _inspect(gltf, binary, path, sample, warn, refuse)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
        raise WebGlbError(f"malformed glTF ({type(e).__name__}: {e})")


def _inspect(gltf, binary, path, sample, warn, refuse):
    meshes, nodes = gltf.get("meshes") or [], gltf.get("nodes") or []
    used = gltf.get("extensionsUsed") or []
    compressed = next((COMPRESSED[e] for e in used if e in COMPRESSED), None)
    placed = placements(gltf)
    per_mesh = [mesh_tris(gltf, m) for m in meshes]
    uses = {}
    rendered = instances = 0
    for mi, _m, ni in placed:
        k = instance_count(gltf, nodes[ni]) if ni is not None and instancing(nodes[ni]) else 1
        if ni is not None and instancing(nodes[ni]):
            instances += k
        uses[mi] = uses.get(mi, 0) + k
        rendered += per_mesh[mi] * k
    acc = gltf.get("accessors") or []
    anims = []
    for a in gltf.get("animations") or []:
        dur = 0.0
        for s in a.get("samplers") or []:
            i = s.get("input")
            if isinstance(i, int) and 0 <= i < len(acc):
                dur = max(dur, _first(acc[i].get("max")))
        anims.append({"name": a.get("name") or "", "duration": round(dur, 4), "channels": len(a.get("channels") or [])})
    morphs = sum(len(p.get("targets") or []) for m in meshes for p in m.get("primitives") or [])
    info = {"file": os.path.basename(str(path)), "glb_bytes": os.path.getsize(path) if os.path.isfile(path) else None,
            "meshes": len(meshes), "nodes": len(nodes), "placements": sum(uses.values()),
            "unique_tris": sum(per_mesh), "tris": sum(per_mesh), "rendered_tris": rendered, "instances": instances,
            "instanced_meshes": sum(1 for v in uses.values() if v > 1),
            "verts": sum(mesh_verts(gltf, m) for m in meshes),
            "materials": len(gltf.get("materials") or []), "textures": len(gltf.get("textures") or []),
            "images": len(gltf.get("images") or []), "animations": anims, "skins": len(gltf.get("skins") or []),
            "morph_targets": morphs, "extensions_used": list(used), "compressed": compressed,
            "budget": budget_verdict(rendered, warn, refuse), "bbox": None, "robust_bbox": None,
            "stray": None, "bbox_source": None}
    np = _np()
    if np is None or not placed:
        return info
    pts, corners = [], []
    vtotal = sum(mesh_verts(gltf, meshes[mi]) for mi, _m, _n in placed) or 1
    plain = compressed is None and binary
    mc = _meshcheck() if plain else None
    for mi, m, ni in placed:
        M = np.array(m, dtype=np.float64)
        node = nodes[ni] if ni is not None else None
        inst = _instance_matrices(gltf, binary, node, np) if node is not None and binary else None
        world = M[None] if inst is None else M[None] @ inst
        bc = _bounds_corners(gltf, meshes[mi])
        if bc is not None:
            C = np.array(bc, dtype=np.float64)
            for W in world:
                corners.append(C @ W[:3, :3].T + W[:3, 3])
        if plain and inst is None:
            for prim in meshes[mi].get("primitives") or []:
                pos = (prim.get("attributes") or {}).get("POSITION")
                if not isinstance(pos, int):
                    continue
                try:
                    V = mc.accessor(gltf, binary, pos).astype(np.float64)
                except Exception:
                    continue
                per_place = max(64, int(sample * mesh_verts(gltf, meshes[mi]) / vtotal))
                if len(V) > per_place:
                    V = V[np.linspace(0, len(V) - 1, per_place).astype(np.int64)]
                pts.append(V @ M[:3, :3].T + M[:3, 3])
        elif inst is None and bc is not None:
            pts.append(np.array(bc, dtype=np.float64) @ M[:3, :3].T + M[:3, 3])    # compressed: accessor corners
        elif inst is not None:
            pts.append(world[:, :3, 3])                         # one point per instance ...
            if bc is not None:
                C = np.array(bc, dtype=np.float64)
                step = max(1, len(world) // 2000)
                for W in world[::step]:                         # ... and the corners of (a sample of) them
                    pts.append(C @ W[:3, :3].T + W[:3, 3])
    if not pts and corners:
        pts = corners
    if not pts:
        return info
    P = np.concatenate(pts)
    allc = np.concatenate(corners + [P]) if corners else P
    allc = allc[np.isfinite(allc).all(axis=1)]
    if not len(allc):
        return info
    full = _box(allc.min(0), allc.max(0))
    rob = clip_box(robust_box(P), full)
    info.update(bbox=full, robust_bbox=rob, stray=stray_verdict(full, rob),
                bbox_source="vertices" if plain else "accessor-bounds")
    return info


def summary_lines(info, warn=WARN_TRIS, refuse=MAX_TRIS):
    """Human lines for check / publish-model (Vietnamese labels, numbers with thin grouping)."""
    def n(x):
        return f"{int(x):,}".replace(",", " ")

    lines = [f"tam giác render {n(info['rendered_tris'])} ({n(info['instances'])} instance) · tam giác riêng "
             f"{n(info['unique_tris'])} · mesh {info['meshes']} · vật liệu {info['materials']} · hoạt hình "
             f"{len(info['animations'])}" + (f" · nén {info['compressed']}" if info.get("compressed") else "")]
    if info["budget"] == "refuse":
        lines.append(f"REFUSE > {n(refuse)} tam giác render: quá nặng cho trình xem web (decimate, LOD, proxy "
                     f"instancing: web_glb.py export --preview)")
    elif info["budget"] == "warn":
        lines.append(f"WARN > {n(warn)} tam giác render: máy yếu/điện thoại sẽ lag (web_glb.py export --preview)")
    st = info.get("stray") or {}
    if st.get("verdict"):
        b, r = info["bbox"], info["robust_bbox"]
        dims = lambda bx: " × ".join(_human_len(float(hi) - float(lo)) for lo, hi in zip(bx["min"], bx["max"]))
        lines.append(f"WARN bbox {dims(b)} vs phần chính {dims(r)} (x{st['ratio']:g}): điểm lạc (stray points: đỉnh lính "
                     f"canh của heightfield, instance đặt trên lỗ)")
    return lines


def _human_len(m):
    m = abs(m)
    return f"{m / 1000:.3g} km" if m >= 1000 else f"{m:.3g} m" if m >= 1 else f"{m * 100:.3g} cm"


# --- mesh report (sidecar v1) ------------------------------------------------------------------------------------------
def _part_stats(np, mc, V, F):
    """Per part: welded topology numbers + boundary/over-shared segments (welded coordinates) + island labels."""
    V = np.asarray(V, dtype=np.float64).reshape(-1, 3)
    F = np.asarray(F, dtype=np.int64).reshape(-1, 3)
    if not len(F):
        return {"tris": 0, "verts": 0, "edges": 0, "boundary_edges": 0, "overshared_edges": 0,
                "non_manifold_edges": 0, "degenerate_tris": 0, "islands": 0, "small_islands": 0,
                "watertight": False}, np.zeros((0, 6)), np.zeros((0, 6)), V
    Vw, Fw = mc.weld(V, F)
    deg = (Fw[:, 0] == Fw[:, 1]) | (Fw[:, 1] == Fw[:, 2]) | (Fw[:, 0] == Fw[:, 2])
    Fg = Fw[~deg]
    n = len(Vw)
    E = np.sort(np.concatenate([Fg[:, [0, 1]], Fg[:, [1, 2]], Fg[:, [2, 0]]]), axis=1)
    keys, counts = np.unique(E[:, 0] * n + E[:, 1], return_counts=True)
    edges = np.stack([keys // n, keys % n], axis=1)
    bnd, over = edges[counts == 1], edges[counts > 2]
    used = np.unique(Fg) if len(Fg) else np.zeros(0, np.int64)
    if len(used):
        lab = mc.components(n, edges)[used]
        _, sizes = np.unique(lab, return_counts=True)
        sizes = np.sort(sizes)[::-1]
    else:
        sizes = np.zeros(0, np.int64)
    seg = lambda e: np.concatenate([Vw[e[:, 0]], Vw[e[:, 1]]], axis=1) if len(e) else np.zeros((0, 6))
    st = {"tris": int(len(F)), "verts": int(len(used)), "edges": int(len(keys)), "boundary_edges": int(len(bnd)),
          "overshared_edges": int(len(over)), "non_manifold_edges": int(len(bnd) + len(over)),
          "degenerate_tris": int(deg.sum()), "islands": int(len(sizes)),
          "small_islands": int((sizes < max(1, 0.01 * sizes[0])).sum()) if len(sizes) else 0,
          "watertight": bool(len(bnd) + len(over) == 0 and len(Fg) > 0)}
    return st, seg(bnd), seg(over), Vw[used] if len(used) else Vw


def mesh_report(parts, max_segments=MAX_SEGMENTS, *, source="glb", actions=None, dropped=None, motion=None,
                extra=None):
    """Mesh sidecar v1 from parts [{"name", "V" (n,3) world glTF, "F" (m,3), "has_uv", "instances"}]."""
    np = _np()
    if np is None:
        raise WebGlbError("numpy is needed for the mesh report")
    mc = _meshcheck()
    keys = ("boundary_edges", "overshared_edges", "non_manifold_edges", "degenerate_tris", "islands",
            "small_islands", "edges")
    totals = {"meshes": 0, "verts": 0, "tris": 0, "rendered_tris": 0, "instances": 0, **{k: 0 for k in keys},
              "watertight": True, "has_uv": True}
    rows, bsegs, osegs, pts = [], [], [], []
    for p in parts:
        st, b, o, used = _part_stats(np, mc, p["V"], p["F"])
        inst = max(1, int(p.get("instances") or 1))
        has_uv = bool(p.get("has_uv"))
        rows.append({"name": str(p.get("name") or f"mesh{len(rows)}")[:80], "tris": st["tris"], "verts": st["verts"],
                     "instances": inst, "boundary_edges": st["boundary_edges"],
                     "overshared_edges": st["overshared_edges"], "non_manifold_edges": st["non_manifold_edges"],
                     "degenerate_tris": st["degenerate_tris"], "islands": st["islands"],
                     "watertight": st["watertight"], "has_uv": has_uv})
        totals["meshes"] += 1
        totals["verts"] += st["verts"]
        totals["tris"] += st["tris"]
        totals["rendered_tris"] += st["tris"] * inst
        totals["instances"] += inst if inst > 1 else 0
        for k in keys:
            totals[k] += st[k]
        totals["watertight"] = totals["watertight"] and st["watertight"]
        totals["has_uv"] = totals["has_uv"] and has_uv
        bsegs.append(b)
        osegs.append(o)
        pts.append(used)
    if not rows:
        totals["watertight"] = totals["has_uv"] = False
    segs, truncated = {}, False
    for name, lst in (("boundary", bsegs), ("overshared", osegs)):
        S = np.concatenate(lst) if lst else np.zeros((0, 6))
        if len(S) > max_segments:
            truncated = True
            S = S[np.linspace(0, len(S) - 1, max_segments).astype(np.int64)]
        segs[name] = [round(float(v), 4) for v in S.reshape(-1)]
    segs.update(truncated=truncated, max=int(max_segments))
    P = np.concatenate(pts) if pts else np.zeros((0, 3))
    full = _box(P.min(0), P.max(0)) if len(P) else None
    rob = clip_box(robust_box(P), full) if len(P) else None
    out = {"version": 1, "source": source, "space": "gltf", "totals": totals, "meshes": rows, "segments": segs,
           "bbox": full, "robust_bbox": rob, "stray": stray_verdict(full, rob) if full else None,
           "actions": list(actions or []), "dropped": dict(dropped or {"hair_curves": 0, "objects": []}),
           "motion": dict(motion or {})}
    if extra:
        out.update(extra)
    out["warnings"] = report_warnings(out)
    return out


def report_warnings(rep):
    t, out = rep["totals"], []
    if t["tris"] and not t["watertight"]:
        out.append(f"not watertight: {t['boundary_edges']} boundary edge(s) (holes), {t['overshared_edges']} edge(s) "
                   "shared by more than two faces")
    if t["islands"] > t["meshes"]:
        out.append(f"{t['islands']} loose parts in {t['meshes']} mesh(es) ({t['small_islands']} small)")
    if t["degenerate_tris"]:
        out.append(f"{t['degenerate_tris']} degenerate triangle(s) (zero area)")
    if t["tris"] and not t["has_uv"]:
        out.append("a mesh has no UV: textures cannot be painted on it")
    if (rep.get("stray") or {}).get("verdict"):
        out.append(f"stray points: bbox {rep['stray']['ratio']:g} x the robust box")
    if (rep.get("dropped") or {}).get("hair_curves"):
        out.append(f"{rep['dropped']['hair_curves']} hair curves object(s) dropped (glTF has no curves)")
    return out


def glb_parts(path):
    """[{"name", "V", "F", "has_uv", "instances"}] per glTF mesh of an uncompressed GLB (world glTF coordinates of
    its first placement; instances = how often it is drawn)."""
    np = _np()
    if np is None:
        raise WebGlbError("numpy is needed to read the mesh")
    gltf, binary = read_chunks(path)
    used = gltf.get("extensionsUsed") or []
    comp = next((COMPRESSED[e] for e in used if e in COMPRESSED), None)
    if comp:
        raise WebGlbError(f"{os.path.basename(str(path))} is {comp}-compressed: report the uncompressed full GLB")
    mc = _meshcheck()
    nodes, meshes = gltf.get("nodes") or [], gltf.get("meshes") or []
    first, count = {}, {}
    try:
        for mi, m, ni in placements(gltf):
            k = instance_count(gltf, nodes[ni]) if ni is not None and instancing(nodes[ni]) else 1
            count[mi] = count.get(mi, 0) + k
            first.setdefault(mi, m)
        parts = []
        for mi, m in first.items():
            M = np.array(m, dtype=np.float64)
            Vs, Fs, base, uv = [], [], 0, True
            for prim in meshes[mi].get("primitives") or []:
                attrs = prim.get("attributes") or {}
                if prim.get("mode", 4) != 4 or "POSITION" not in attrs:
                    continue
                V = mc.accessor(gltf, binary, attrs["POSITION"]).astype(np.float64)
                F = (mc.accessor(gltf, binary, prim["indices"]).astype(np.int64).reshape(-1) if "indices" in prim
                     else np.arange(len(V), dtype=np.int64))
                F = F[:len(F) - len(F) % 3].reshape(-1, 3)
                if len(F) and (F.min() < 0 or F.max() >= len(V)):
                    raise WebGlbError(f"mesh {mi}: an index points past its vertices")
                uv = uv and "TEXCOORD_0" in attrs
                Vs.append(V @ M[:3, :3].T + M[:3, 3])
                Fs.append(F + base)
                base += len(V)
            if Vs:
                parts.append({"name": meshes[mi].get("name") or f"mesh{mi}", "V": np.concatenate(Vs),
                              "F": np.concatenate(Fs), "has_uv": uv, "instances": count[mi]})
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
        raise WebGlbError(f"malformed glTF ({type(e).__name__}: {e})")
    except mc.GlbError as e:
        raise WebGlbError(str(e))
    return parts


def report_glb(path, max_segments=MAX_SEGMENTS, motion=None):
    """Mesh sidecar v1 of an uncompressed GLB (WebGlbError for a compressed one). Animations are listed with the
    labels of the glTF extras (`label_vi`) when the exporter wrote them."""
    gltf, _ = read_chunks(path)
    acc = gltf.get("accessors") or []
    actions = []
    for a in gltf.get("animations") or []:
        dur = 0.0
        for s in a.get("samplers") or []:
            i = s.get("input")
            if isinstance(i, int) and 0 <= i < len(acc):
                dur = max(dur, _first(acc[i].get("max")))
        row = {"name": a.get("name") or "", "duration": round(dur, 4)}
        label = (a.get("extras") or {}).get("label_vi")
        if isinstance(label, str) and label.strip():
            row["label_vi"] = label.strip()[:80]
        actions.append(row)
    return mesh_report(glb_parts(path), max_segments, source="glb", actions=actions, motion=motion)


def load_motion(path, actions=None):
    """motion_check.json v1 (blender.py motion-check --json) -> the sidecar's `motion` field: {action: the
    actions[action] object, verbatim}; only the given action names when actions is a list. {} when unreadable."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    acts = d.get("actions") if isinstance(d, dict) else None
    if not isinstance(acts, dict):
        return {}
    keep = set(actions) if actions else None
    return {k: v for k, v in acts.items() if isinstance(v, dict) and (keep is None or k in keep)}


def write_new(path, data):
    """Write JSON to a path that must not exist yet (never overwrite)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    return path


# --- Blender ----------------------------------------------------------------------------------------------------------
def find_blender(explicit=None):
    """--blender, else tools/blender/blender.py find() (FILM_BLENDER, PATH, Program Files), else None."""
    if explicit:
        return explicit if os.path.isfile(explicit) or shutil.which(explicit) else None
    try:
        spec = importlib.util.spec_from_file_location("film_blender_for_web_glb", os.path.join(HERE, "blender.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        path, _ = mod.find()
        return path
    except Exception:
        return shutil.which("blender")


def split_src(text):
    """'file.blend#Collection' -> (abs path, collection or None)."""
    path, _, coll = str(text).partition("#")
    return os.path.abspath(path), (coll or None)


def bpy_args(a, src, coll, *, preview_out=None, full_out=None, sidecar=None, stats=None, glb_in=False):
    """The arguments after '--' for bpy_web_glb.py."""
    args = []
    if glb_in:
        args += ["--import-glb", src]
    if full_out:
        args += ["--full", os.path.abspath(full_out)]
    if preview_out:
        args += ["--preview", os.path.abspath(preview_out), "--max-tris", str(a.max_tris),
                 "--texture-size", str(a.texture_size), "--image-format", a.image_format, "--compress", a.compress,
                 "--proxy-tris", str(a.proxy_tris), "--gpu-instances", a.gpu_instances,
                 "--clamp-heightfield", a.clamp_heightfield, "--hair", a.hair, "--hair-max", str(a.hair_max),
                 "--lod", a.lod]
        if a.proxy_from:
            args += ["--proxy-from", str(a.proxy_from)]
        if a.ktx2:
            args.append("--ktx2")
    args += ["--animations", a.animations]
    if coll:
        args += ["--collection", coll]
    if sidecar:
        args += ["--mesh-report", os.path.abspath(sidecar)]
    if stats:
        args += ["--stats", os.path.abspath(stats)]
    if a.motion:
        args += ["--motion", os.path.abspath(a.motion)]
    if a.skip_if:
        args += ["--skip-if", a.skip_if]
    return args


def blender_cmd(blender, src, args, glb_in=False):
    head = [blender, "-b", "--factory-startup"]
    if not glb_in:
        head.append(src)
    return head + ["--python-exit-code", "1", "-P", BPY_SCRIPT, "--"] + args


def run_blender(cmd, cwd, timeout, runner=subprocess.run):
    """-> (ok, tail of the output). cwd = the output folder (never the caller's cwd)."""
    try:
        r = runner(cmd, cwd=cwd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}"
    out = (r.stdout or b"") + (r.stderr or b"")
    tail = out[-1500:].decode("utf-8", "replace") if isinstance(out, bytes) else str(out)[-1500:]
    return r.returncode == 0, tail


def _load_pathsafe():
    """tools/pathsafe.py (the lab's output path rules, #99), or None when this checkout has none."""
    path = os.path.join(LAB, "tools", "pathsafe.py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("film_pathsafe_webglb", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_glbstep():
    spec = importlib.util.spec_from_file_location("film_review_glbstep", GLBSTEP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cmd_export(a, runner=subprocess.run):
    src, coll = split_src(a.src)
    if not os.path.isfile(src):
        raise WebGlbError(f"no such file {src}")
    ext = os.path.splitext(src)[1].lower()
    if ext not in (".blend", ".glb"):
        raise WebGlbError(f"{src}: give a .blend or a .glb")
    glb_in = ext == ".glb"
    if glb_in and coll:
        raise WebGlbError("#Collection only applies to a .blend")
    if a.preview:
        for k, v in (("max_tris", PREVIEW_TRIS), ("texture_size", 1024), ("image_format", "webp"),
                     ("compress", "draco"), ("lod", "auto")):
            if getattr(a, k) is None:
                setattr(a, k, v)
    a.max_tris = a.max_tris if a.max_tris is not None else 0
    a.texture_size = a.texture_size if a.texture_size is not None else 0
    a.image_format = a.image_format or "auto"
    a.compress = a.compress or "none"
    a.lod = a.lod or "off"
    if a.max_tris and a.max_tris < 1000:
        raise WebGlbError("--max-tris must be >= 1000")
    ps = _load_pathsafe()
    for what, val in (("--out", a.out), ("--full-out", a.full_out)):
        why = ps.check_output(val, what=what) if ps and val else None
        if why:                 # #99: a relative --out from a folder on C: (or C:x, \x) would put the GLB on C:
            raise WebGlbError(why)
    out = os.path.abspath(a.out)
    if not out.lower().endswith(".glb"):
        raise WebGlbError("--out must end in .glb")
    full = os.path.abspath(a.full_out) if a.full_out else None
    budgeted = bool(a.preview or a.max_tris)
    sidecar = None if a.no_mesh_report else sidecar_name(full or out)
    stats = out + ".json"
    for p in [out, full, sidecar, stats]:
        if p and os.path.exists(p):
            raise WebGlbError(f"{p} exists (never overwritten): choose a new name (_v<NN>)")
    if a.motion and not os.path.isfile(a.motion):
        raise WebGlbError(f"--motion {a.motion}: no such file")
    if full and not budgeted:
        raise WebGlbError("--full-out goes with --preview (or --max-tris): --out is then the light copy")
    blender = find_blender(a.blender)
    lod = find_lod(src) if (budgeted and a.lod == "auto" and not glb_in) else None
    runs = []
    if lod:              # the light sibling .blend makes the preview; the original makes the full GLB + sidecar
        runs.append((lod, bpy_args(a, lod, coll, preview_out=out, stats=stats)))
        if full or sidecar:
            runs.append((src, bpy_args(a, src, coll, full_out=full, sidecar=sidecar,
                                       stats=(full + ".json") if full else None)))
    elif budgeted:
        runs.append((src, bpy_args(a, src, coll, preview_out=out, full_out=full, sidecar=sidecar, stats=stats,
                                   glb_in=glb_in)))
    else:
        runs.append((src, bpy_args(a, src, coll, full_out=out, sidecar=sidecar, stats=stats, glb_in=glb_in)))
    cmds = [blender_cmd(blender or "blender", s, args, glb_in) for s, args in runs]
    if a.dry_run:
        if lod:
            print(f"lod: {lod} (preview)")
        for c in cmds:
            print(" ".join(f'"{x}"' if " " in str(x) else str(x) for x in c))
        return 0
    if not blender:
        raise WebGlbError("no Blender found (FILM_BLENDER, --blender or C:\\Program Files\\Blender Foundation)")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    t0 = time.monotonic()
    for c in cmds:
        ok, tail = run_blender(c, os.path.dirname(out), a.timeout, runner)
        if not ok:
            print(f"web_glb: Blender failed:\n{tail}", file=sys.stderr)
            return 1
    st = {}
    try:
        with open(stats, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        pass
    if st.get("unchanged"):
        print(f"unchanged: fingerprint {st.get('fingerprint')} (nothing exported)")
        return 0
    if not os.path.isfile(out):
        print(f"web_glb: Blender wrote no {out}", file=sys.stderr)
        return 1
    info = inspect(out)
    print(f"exported {out} ({os.path.getsize(out) / 2 ** 20:.1f} MB, {time.monotonic() - t0:.0f} s)"
          + (f"; full {full} ({os.path.getsize(full) / 2 ** 20:.1f} MB)" if full and os.path.isfile(full) else ""))
    for line in summary_lines(info, a.warn_tris, a.refuse_tris):
        print(line)
    for w in st.get("warnings") or []:
        print(f"WARN {w}")
    if a.review:
        gs = _load_glbstep()
        client = gs.load_client()
        rv = client.Review(a.review, None, "model", append=True)
        ok = gs.publish_glb(rv, a.label or _stem(src), full if full and os.path.isfile(full) else out,
                            preview=out if budgeted else None,
                            sidecar=sidecar if sidecar and os.path.isfile(sidecar) else None,
                            extra_stats={k: st[k] for k in ("fingerprint", "decimate", "dropped", "lod") if k in st})
        print(f"review: {'published' if ok else 'not published'} -> build {a.review}")
    return 1 if info["budget"] == "refuse" else 0


def cmd_check(a):
    info = inspect(a.glb, warn=a.warn_tris, refuse=a.max_tris)
    if a.json:
        print(json.dumps(info, ensure_ascii=False, indent=1))
    else:
        print(f"{a.glb}: {(info['glb_bytes'] or 0) / 2 ** 20:.1f} MB")
        for line in summary_lines(info, a.warn_tris, a.max_tris):
            print(line)
        if info.get("robust_bbox"):
            r = info["robust_bbox"]
            print("kích thước phần chính " + " × ".join(_human_len(float(hi) - float(lo))
                                                        for lo, hi in zip(r["min"], r["max"])))
    return 1 if info["budget"] == "refuse" else 0


def cmd_report(a):
    out = a.out or sidecar_name(a.glb)
    if os.path.exists(out):
        raise WebGlbError(f"{out} exists (never overwritten)")
    rep = report_glb(a.glb, a.max_segments, motion=load_motion(a.motion) if a.motion else None)
    write_new(out, rep)
    t = rep["totals"]
    print(f"wrote {out}: {t['tris']} tris, {t['boundary_edges']} boundary, {t['overshared_edges']} over-shared, "
          f"{t['islands']} island(s), watertight {t['watertight']}, UV {t['has_uv']}")
    for w in rep["warnings"]:
        print(f"WARN {w}")
    return 0


def blender_libs(blender):
    """{encoder: bool} of the glTF encoders Blender ships (blender.shared/*.dll on Windows, lib/ elsewhere)."""
    found = {"draco": False, "meshopt": False, "ktx2": False}
    if not blender:
        return found
    root = os.path.dirname(os.path.realpath(blender))
    names = []
    for sub in ("blender.shared", "lib", "."):
        d = os.path.join(root, sub)
        try:
            names += [n.lower() for n in os.listdir(d)]
        except OSError:
            pass
    for n in names:
        if "draco" in n:
            found["draco"] = True
        if "meshopt" in n:
            found["meshopt"] = True
        if "ktx" in n:
            found["ktx2"] = True
    return found


def cmd_tools(a):
    blender = find_blender(a.blender)
    print(f"blender      {blender or 'not found (FILM_BLENDER / --blender)'}")
    libs = blender_libs(blender)
    for k, label in (("draco", "Draco (KHR_draco_mesh_compression)"), ("meshopt", "meshopt (EXT_meshopt_compression)"),
                     ("ktx2", "KTX2 / BasisU textures")):
        print(f"{k:<12} {'built into Blender' if libs[k] else 'not found'}: {label}")
    for exe, what in (("gltfpack", "gltfpack (meshoptimizer CLI, ~2 MB): not needed, Blender 5.3 encodes meshopt"),
                      ("toktx", "toktx (KTX-Software, ~20 MB): not needed, Blender 5.3 encodes KTX2")):
        print(f"{exe:<12} {shutil.which(exe) or 'not installed'}: {what}")
    print("plan: nothing is downloaded by this tool; the viewer decoders come from a local three 0.186.1 package "
          "(python tools/review/vendor_three.py --from <three package dir>)")
    return 0


def main(argv=None, runner=subprocess.run):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="web_glb.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sp = p.add_subparsers(dest="cmd", required=True)
    q = sp.add_parser("check", help="rendered triangles (instances counted), budget, stray bounding box")
    q.add_argument("glb")
    q.add_argument("--warn-tris", type=int, default=WARN_TRIS)
    q.add_argument("--max-tris", type=int, default=MAX_TRIS, help="exit 1 above this many rendered triangles")
    q.add_argument("--json", action="store_true", help="print the inspect result as JSON")
    q = sp.add_parser("report", help="mesh diagnostics sidecar <stem>_mesh.json of an uncompressed GLB")
    q.add_argument("glb")
    q.add_argument("--out", default=None, help="sidecar path (default <stem>_mesh.json beside the GLB; never overwritten)")
    q.add_argument("--max-segments", type=int, default=MAX_SEGMENTS)
    q.add_argument("--motion", default=None, help="motion_check.json v1 copied into the sidecar's motion field")
    q = sp.add_parser("export", help="headless Blender (CPU, no render): full and/or light preview GLB + sidecar")
    q.add_argument("src", help="file.blend[#Collection] or file.glb")
    q.add_argument("--out", required=True, help="the GLB to write (the light copy with --preview); never overwritten")
    q.add_argument("--preview", action="store_true",
                   help="preset: --max-tris 300000 --texture-size 1024 --image-format webp --compress draco --lod auto")
    q.add_argument("--full-out", default=None, help="also write the full GLB (with --preview)")
    q.add_argument("--max-tris", type=int, default=None, help="rendered-triangle budget of --out (instances counted)")
    q.add_argument("--texture-size", type=int, default=None, help="longest texture side in px (0 = as is)")
    q.add_argument("--image-format", choices=("webp", "jpeg", "auto"), default=None)
    q.add_argument("--compress", choices=("draco", "meshopt", "none"), default=None,
                   help="mesh compression of the light copy (Blender's built-in encoders)")
    q.add_argument("--draco", dest="compress", action="store_const", const="draco", help="= --compress draco")
    q.add_argument("--no-draco", dest="compress", action="store_const", const="none", help="= --compress none")
    q.add_argument("--ktx2", action="store_true", help="also KTX2 (BasisU) textures, PNG/WebP kept as fallback")
    q.add_argument("--animations", choices=("auto", "on", "off"), default="auto",
                   help="auto: actions + skins when the exported objects have any")
    q.add_argument("--lod", choices=("auto", "off"), default=None,
                   help="auto: <stem>_lod1.blend beside the file or the <X>_LOD1 collection makes the light copy")
    q.add_argument("--hair", choices=("drop", "ribbons"), default="drop", help="hair curves: dropped (counted) or ribbons")
    q.add_argument("--hair-max", type=int, default=3000, help="ribbons: at most this many strands")
    q.add_argument("--proxy-from", type=int, default=64, help="meshes used this often are capped at --proxy-tris first")
    q.add_argument("--proxy-tris", type=int, default=1500)
    q.add_argument("--gpu-instances", choices=("auto", "on", "off"), default="auto",
                   help="EXT_mesh_gpu_instancing for meshes used >= 16 times")
    q.add_argument("--clamp-heightfield", choices=("auto", "off"), default="auto",
                   help="clamp sentinel vertices (> 20 x the robust height range, <= 0.1 %% of a mesh)")
    q.add_argument("--motion", default=None, help="motion_check.json v1 (default <blend stem>_motion.json when present)")
    q.add_argument("--no-mesh-report", action="store_true", help="no <stem>_mesh.json sidecar")
    q.add_argument("--skip-if", default=None, metavar="FINGERPRINT", help="write nothing when the content fingerprint is this")
    q.add_argument("--warn-tris", type=int, default=WARN_TRIS)
    q.add_argument("--refuse-tris", type=int, default=MAX_TRIS)
    q.add_argument("--blender", default=None)
    q.add_argument("--timeout", type=float, default=1800)
    q.add_argument("--review", default=None, metavar="BUILD", help="publish the result to this review build (glbstep)")
    q.add_argument("--label", default=None)
    q.add_argument("--dry-run", action="store_true", help="print the Blender command lines, run nothing")
    q = sp.add_parser("tools", help="encoders available to the export (Blender's Draco/meshopt/KTX2); plan only")
    q.add_argument("--blender", default=None)
    a = p.parse_args(argv)
    try:
        if a.cmd == "check":
            return cmd_check(a)
        if a.cmd == "report":
            return cmd_report(a)
        if a.cmd == "export":
            if a.motion is None and a.src.lower().split("#")[0].endswith(".blend"):
                m = motion_name(split_src(a.src)[0])
                a.motion = m if os.path.isfile(m) else None
            return cmd_export(a, runner)
        return cmd_tools(a)
    except WebGlbError as e:
        print(f"web_glb: refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
