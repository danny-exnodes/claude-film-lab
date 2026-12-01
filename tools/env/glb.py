"""GLB read/write for tools/env (numpy only): what ComfyUI's SaveGLB writes (MoGe, TRELLIS.2) and what env.py writes
back (cut meshes, filled meshes, terrain grids, LOD1 of the asset kit).

read(path) -> list of parts, one per triangle primitive, already placed by the node transforms:
    {"V": (n,3) float64, "F": (m,3) int64, "uv": (n,2) | None, "N": (n,3) | None, "color": (n,4) | None,
     "texture": PNG/JPEG bytes | None, "mime": str | None}
merge(parts) -> one part (textures dropped when they differ: callers keep parts apart when they need them)
write_glb(path, V, F, colors=None, *, uv=None, normals=None, texture_png=None) -> one textured primitive
write_parts(path, parts) -> one primitive (and one material) per part
The reader goes through tools/blender/meshcheck.py (load_glb, accessor, node_matrix), loaded by path. The writer is
a private copy until creature3d's meshcheck.write_glb (same signature) is merged.
"""
import importlib.util
import json
import os
import struct

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MESHCHECK = os.path.join(os.path.dirname(HERE), "blender", "meshcheck.py")
_MC = None


def meshcheck():
    """tools/blender/meshcheck.py (the lab's one GLB reader), loaded once by path."""
    global _MC
    if _MC is None:
        sp = importlib.util.spec_from_file_location("film_env_meshcheck", MESHCHECK)
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        _MC = mod
    return _MC


class GlbError(Exception):
    pass


# glTF "normalized" integer accessors (COLOR_0 as uint8/uint16, TEXCOORD_0 as uint16 ...) mean value / max: 0..1
_NORM = {5121: 255.0, 5123: 65535.0, 5120: 127.0, 5122: 32767.0}


def _floats(mc, gltf, binary, idx):
    """An accessor as float64, normalized integers mapped to 0..1 (-1..1 when signed) like a glTF viewer does.
    Without this a uint8 vertex colour of 0.5 reads as 128 (a white splat, a white sa ban texture)."""
    a = np.asarray(mc.accessor(gltf, binary, idx), float)
    acc = gltf["accessors"][idx]
    div = _NORM.get(acc.get("componentType")) if acc.get("normalized") else None
    return np.maximum(a / div, -1.0) if div else a


def _image_bytes(gltf, binary, tex_index):
    try:
        img = gltf["images"][gltf["textures"][tex_index]["source"]]
    except (KeyError, IndexError, TypeError):
        return None, None
    bv = img.get("bufferView")
    if bv is None:
        return None, None
    v = gltf["bufferViews"][bv]
    off = v.get("byteOffset", 0)
    return bytes(binary[off:off + v["byteLength"]]), img.get("mimeType")


def read(path):
    mc = meshcheck()
    try:
        gltf, binary = mc.load_glb(path)
    except Exception as e:                  # meshcheck.GlbError
        raise GlbError(f"{path}: {e}")
    parts = []
    meshes, nodes, placed = mc._placed_meshes(gltf)
    for mi, M in placed:
        M = np.asarray(M, float)
        for prim in (meshes[mi].get("primitives") or []):
            if prim.get("mode", 4) != 4:
                continue
            at = prim.get("attributes") or {}
            if "POSITION" not in at:
                continue
            V = np.asarray(mc.accessor(gltf, binary, at["POSITION"]), float).reshape(-1, 3)
            V = (np.c_[V, np.ones(len(V))] @ M.T)[:, :3]
            if prim.get("indices") is not None:
                F = np.asarray(mc.accessor(gltf, binary, prim["indices"]), np.int64).reshape(-1, 3)
            else:
                F = np.arange(len(V), dtype=np.int64).reshape(-1, 3)
            uv = _floats(mc, gltf, binary, at["TEXCOORD_0"]).reshape(-1, 2) if "TEXCOORD_0" in at else None
            N = None
            if "NORMAL" in at:
                N = np.asarray(mc.accessor(gltf, binary, at["NORMAL"]), float).reshape(-1, 3) @ M[:3, :3].T
            col = None
            if "COLOR_0" in at:
                col = _floats(mc, gltf, binary, at["COLOR_0"]).reshape(len(V), -1)
            tex, mime = None, None
            mat = prim.get("material")
            if mat is not None:
                pbr = (gltf.get("materials") or [{}])[mat].get("pbrMetallicRoughness") or {}
                if "baseColorTexture" in pbr:
                    tex, mime = _image_bytes(gltf, binary, pbr["baseColorTexture"].get("index", 0))
            parts.append({"V": V, "F": F, "uv": uv, "N": N, "color": col, "texture": tex, "mime": mime})
    if not parts:
        raise GlbError(f"{path}: no triangle mesh")
    return parts


def merge(parts):
    """All parts as one (V, F, uv when every part has one); the texture of the first part when all share it."""
    V, F, uv, off = [], [], [], 0
    for p in parts:
        V.append(p["V"])
        F.append(p["F"] + off)
        uv.append(p.get("uv"))
        off += len(p["V"])
    tex = parts[0].get("texture") if all(p.get("texture") == parts[0].get("texture") for p in parts) else None
    return {"V": np.concatenate(V), "F": np.concatenate(F),
            "uv": np.concatenate(uv) if all(u is not None for u in uv) else None, "N": None, "color": None,
            "texture": tex, "mime": parts[0].get("mime") if tex else None}


def texture_image(part):
    """The part's base colour texture as a float RGB array (H, W, 3) 0..1, or None."""
    if not part.get("texture"):
        return None
    import io
    from PIL import Image
    with Image.open(io.BytesIO(part["texture"])) as im:
        return np.asarray(im.convert("RGB"), np.float32) / 255.0


def vertex_colors(part):
    """(n,3) colours per vertex from the texture at the vertex UV (glTF: v down), else grey."""
    tex = texture_image(part)
    n = len(part["V"])
    if tex is None or part.get("uv") is None:
        if part.get("color") is not None:
            return np.asarray(part["color"])[:, :3].astype(np.float32)
        return np.full((n, 3), 0.6, np.float32)
    h, w = tex.shape[:2]
    u = np.clip((part["uv"][:, 0] % 1.0) * (w - 1), 0, w - 1).round().astype(int)
    v = np.clip((part["uv"][:, 1] % 1.0) * (h - 1), 0, h - 1).round().astype(int)
    return tex[v, u]


# --- writer -------------------------------------------------------------------------------------------------------
def _pad(b, fill=b"\0"):
    return b + fill * (-len(b) % 4)


def _write_parts_private(path, parts):  # r4-dedupe: creature3d meshcheck.write_glb
    """One primitive + material per part {V, F, uv?, N?, color?, texture?}; atomic, never replaces a file."""
    if os.path.exists(path) and os.path.getsize(path) > 0:
        raise FileExistsError(path)
    blob, views, accs, meshes_prims, mats, texs, imgs = bytearray(), [], [], [], [], [], []

    def add_view(data, target=None):
        nonlocal blob
        off = len(blob)
        blob += _pad(data)
        v = {"buffer": 0, "byteOffset": off, "byteLength": len(data)}
        if target:
            v["target"] = target
        views.append(v)
        return len(views) - 1

    def add_acc(arr, ctype, typ, target, minmax=False):
        a = np.ascontiguousarray(arr)
        vi = add_view(a.tobytes(), target)
        acc = {"bufferView": vi, "componentType": ctype, "count": int(len(a)), "type": typ}
        if minmax:
            acc["min"] = [float(x) for x in a.min(0)]
            acc["max"] = [float(x) for x in a.max(0)]
        accs.append(acc)
        return len(accs) - 1

    for p in parts:
        V = np.asarray(p["V"], np.float32).reshape(-1, 3)
        F = np.asarray(p["F"], np.uint32).reshape(-1)
        if not len(V) or not len(F):
            continue
        at = {"POSITION": add_acc(V, 5126, "VEC3", 34962, True)}
        if p.get("N") is not None:
            at["NORMAL"] = add_acc(np.asarray(p["N"], np.float32).reshape(-1, 3), 5126, "VEC3", 34962)
        if p.get("uv") is not None:
            at["TEXCOORD_0"] = add_acc(np.asarray(p["uv"], np.float32).reshape(-1, 2), 5126, "VEC2", 34962)
        if p.get("color") is not None:
            c = np.asarray(p["color"], np.float32)
            c = np.c_[c, np.ones(len(c), np.float32)] if c.shape[1] == 3 else c
            at["COLOR_0"] = add_acc(c, 5126, "VEC4", 34962)
        prim = {"attributes": at, "indices": add_acc(F, 5125, "SCALAR", 34963), "mode": 4}
        mat = {"pbrMetallicRoughness": {"metallicFactor": 0.0, "roughnessFactor": 1.0}, "doubleSided": True}
        tex = p.get("texture")
        if tex is not None:
            if isinstance(tex, str):
                with open(tex, "rb") as f:
                    tex = f.read()
            mime = p.get("mime") or ("image/jpeg" if tex[:3] == b"\xff\xd8\xff" else "image/png")
            imgs.append({"bufferView": add_view(tex), "mimeType": mime})
            texs.append({"source": len(imgs) - 1})
            mat["pbrMetallicRoughness"]["baseColorTexture"] = {"index": len(texs) - 1}
        mats.append(mat)
        prim["material"] = len(mats) - 1
        meshes_prims.append(prim)
    gltf = {"asset": {"version": "2.0", "generator": "AI Film Lab tools/env/glb.py"}, "scene": 0,
            "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}], "meshes": [{"primitives": meshes_prims}],
            "materials": mats, "accessors": accs, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    if texs:
        gltf["textures"], gltf["images"] = texs, imgs
    js = _pad(json.dumps(gltf, separators=(",", ":")).encode(), b" ")
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(blob), 0x004E4942) + bytes(blob)
    data = struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.part"
    with open(tmp, "wb") as f:
        f.write(data)
    try:
        os.link(tmp, path)
        os.remove(tmp)
    except FileExistsError:
        os.remove(tmp)
        raise
    except OSError:
        if os.path.exists(path):
            os.remove(tmp)
            raise FileExistsError(path)
        os.replace(tmp, path)
    return path


def write_parts(path, parts):
    return _write_parts_private(path, parts)


def write_glb(path, V, F, colors=None, *, uv=None, normals=None, texture_png=None):
    """One primitive; meshcheck.write_glb when creature3d's version (same signature) is in this checkout."""
    mc = meshcheck()
    fn = getattr(mc, "write_glb", None)
    if fn is not None:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            raise FileExistsError(path)
        return fn(path, V, F, colors, uv=uv, normals=normals, texture_png=texture_png)
    return _write_parts_private(path, [{"V": V, "F": F, "color": colors, "uv": uv, "N": normals,
                                        "texture": texture_png}])


def counts(parts):
    return {"verts": int(sum(len(p["V"]) for p in parts)), "tris": int(sum(len(p["F"]) for p in parts))}


def bbox(parts):
    V = np.concatenate([p["V"] for p in parts])
    return V.min(0), V.max(0)
