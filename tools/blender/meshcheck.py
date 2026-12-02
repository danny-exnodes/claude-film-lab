"""Mesh checks of an image-to-3D blank, outside Blender (numpy + Pillow): read a .glb, count what makes it hard to rig,
draw its silhouette, compare it with the concept. Used by tools/blender/blender.py mesh-check and mesh-prep.

- read_glb(path) -> (V float64 (n,3), F int64 (m,3), info): every triangle primitive of the default scene, node
  transforms applied, glTF axes (Y up, the concept view looks down -Z from +Z).
- mesh_stats(V, F): vertices welded by exact position, then triangles, edges, boundary edges (one face: holes),
  over-shared edges (more than two faces), non-manifold = both (Blender's Select Non-Manifold edges), degenerate
  triangles, islands (loose parts) and the largest ones, bounding box. Watertight = no non-manifold edge.
- silhouette(V, F, view) -> bool mask: orthographic projection, every triangle filled (PIL), view front (from +Z, the
  concept's view for Hunyuan3D), side (from +X) or back; main_part() first drops the floating debris (loose parts
  under 1 % of the largest part's area), which would stretch the bounding box.
- compare(concept_mask, mesh_mask) -> IoU after both are cropped to their (speck-robust) bounding box and scaled by the
  longer side into the same square, centred; the mirrored silhouette is tried too (a mesh seen from behind). The IoU
  drops when the proportions drift (aspect_drift) or a limb is missing.
- concept_mask(image): pixels that are not near-white (alpha = background); compare_sheet(...): a labelled PNG.
- write_glb(path, V, F, colors=None, *, uv=None, normals=None, texture_png=None): the one GLB writer (issue #97).
"""
import json, math, os, struct

import numpy as np

COMPONENT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
VIEWS = ("front", "side", "back")


class GlbError(Exception):
    pass


# --- reading ----------------------------------------------------------------------------------------------------------
def load_glb(path):
    """(gltf JSON dict, BIN chunk bytes) of a binary glTF 2.0 file; GlbError when it is not one."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise GlbError(f"cannot read it ({e})")
    if len(data) < 20:
        raise GlbError("not a GLB (too short)")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF":
        raise GlbError("not a GLB (no glTF magic)")
    if version != 2:
        raise GlbError(f"glTF version {version}, only 2 is read")
    gltf, binary, off = None, b"", 12
    while off + 8 <= min(length, len(data)):
        clen, ctype = struct.unpack_from("<II", data, off)
        chunk = data[off + 8:off + 8 + clen]
        if ctype == 0x4E4F534A:
            try:
                gltf = json.loads(chunk.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as e:
                raise GlbError(f"bad JSON chunk ({e})")
        elif ctype == 0x004E4942 and not binary:
            binary = chunk
        off += 8 + clen + (-clen % 4)
    if not isinstance(gltf, dict):
        raise GlbError("no JSON chunk")
    return gltf, binary


def accessor(gltf, binary, idx):
    acc = gltf["accessors"][idx]
    if acc.get("sparse"):
        raise GlbError(f"accessor {idx}: sparse accessors are not read")
    dtype, width, count = COMPONENT[acc["componentType"]], WIDTH[acc["type"]], acc["count"]
    if "bufferView" not in acc:
        return np.zeros((count, width), dtype=dtype)
    bv = gltf["bufferViews"][acc["bufferView"]]
    if bv.get("buffer", 0) != 0:
        raise GlbError("only the GLB's own binary buffer is read (no external .bin)")
    start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    item = np.dtype(dtype).itemsize * width
    stride = bv.get("byteStride") or item
    need = start + stride * (count - 1) + item if count else start
    if need > len(binary):
        raise GlbError(f"accessor {idx} runs past the binary chunk")
    if stride == item:
        return np.frombuffer(binary, dtype=dtype, count=count * width, offset=start).reshape(count, width)
    rows = np.lib.stride_tricks.as_strided(np.frombuffer(binary, dtype=np.uint8, offset=start),
                                           shape=(count, item), strides=(stride, 1))
    return np.ascontiguousarray(rows).view(dtype).reshape(count, width)


def node_matrix(node):
    if "matrix" in node:
        return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T     # column-major in glTF
    t = np.eye(4)
    t[:3, 3] = node.get("translation", [0, 0, 0])
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    r = np.eye(4)
    r[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                 [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                 [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    s = np.diag(list(node.get("scale", [1, 1, 1])) + [1])
    return t @ r @ s


def read_glb(path):
    """-> (V (n,3) float64, F (m,3) int64, info dict). Triangle primitives only (others are counted and skipped)."""
    gltf, binary = load_glb(path)
    try:
        meshes, nodes, placed = _placed_meshes(gltf)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
        raise GlbError(f"malformed glTF scene/nodes ({type(e).__name__}: {e})")
    return _triangles(gltf, binary, meshes, placed)


def _placed_meshes(gltf):
    """(meshes, nodes, [(mesh index, world matrix)]) from the scene graph (all meshes when there are no nodes)."""
    meshes, nodes = gltf.get("meshes") or [], gltf.get("nodes") or []
    placed = []                                       # (mesh index, world matrix)
    if nodes:
        scenes = gltf.get("scenes") or []
        if scenes:
            roots = scenes[gltf.get("scene", 0)].get("nodes") or []
        else:
            children = {c for n in nodes for c in n.get("children") or []}
            roots = [i for i in range(len(nodes)) if i not in children]
        stack = [(i, np.eye(4)) for i in roots]
        seen = set()
        while stack:
            i, parent = stack.pop()
            if i in seen or i >= len(nodes):
                continue
            seen.add(i)
            m = parent @ node_matrix(nodes[i])
            if "mesh" in nodes[i]:
                placed.append((nodes[i]["mesh"], m))
            stack.extend((c, m) for c in nodes[i].get("children") or [])
    else:
        placed = [(i, np.eye(4)) for i in range(len(meshes))]
    return meshes, nodes, placed


def _triangles(gltf, binary, meshes, placed):
    Vs, Fs, base, skipped, prims = [], [], 0, 0, 0
    try:
        for mi, mat in placed:
            for prim in meshes[mi].get("primitives") or []:
                if prim.get("mode", 4) != 4 or "POSITION" not in (prim.get("attributes") or {}):
                    skipped += 1
                    continue
                v = accessor(gltf, binary, prim["attributes"]["POSITION"]).astype(np.float64)
                if "indices" in prim:
                    f = accessor(gltf, binary, prim["indices"]).astype(np.int64).reshape(-1)
                else:
                    f = np.arange(len(v), dtype=np.int64)
                f = f[:len(f) - len(f) % 3].reshape(-1, 3)
                if len(f) and (f.min() < 0 or f.max() >= len(v)):
                    raise GlbError(f"mesh {mi}: an index points past its vertices")
                v = v @ mat[:3, :3].T + mat[:3, 3]
                Vs.append(v)
                Fs.append(f + base)
                base += len(v)
                prims += 1
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
        raise GlbError(f"malformed glTF ({type(e).__name__}: {e})")
    if not Vs or not sum(len(f) for f in Fs):
        raise GlbError("no triangles")
    return np.concatenate(Vs), np.concatenate(Fs), {"primitives": prims, "skipped_primitives": skipped,
                                                    "materials": len(gltf.get("materials") or []),
                                                    "textures": len(gltf.get("textures") or [])}


# --- topology ---------------------------------------------------------------------------------------------------------
def components(n, edges):
    """Connected-component label (the smallest vertex id) of each of n vertices, from an (k,2) edge array: hooking
    roots to the smaller label + pointer jumping, vectorised."""
    lab = np.arange(n, dtype=np.int64)
    if not len(edges):
        return lab
    u, v = edges[:, 0], edges[:, 1]
    while True:
        lu, lv = lab[u], lab[v]
        diff = lu != lv
        if not diff.any():
            return lab
        lo, hi = np.minimum(lu[diff], lv[diff]), np.maximum(lu[diff], lv[diff])
        np.minimum.at(lab, hi, lo)                  # every label is a root here: lab[root] == root
        while True:
            nxt = lab[lab]
            if np.array_equal(nxt, lab):
                break
            lab = nxt


def weld(V, F):
    """Merge vertices at exactly the same position (glTF splits them at normal/UV seams). -> (V, F)."""
    Vu, inv = np.unique(V, axis=0, return_inverse=True)
    return Vu, inv.reshape(-1)[F]


def mesh_stats(V, F):
    raw_verts = len(V)
    V, F = weld(V, F)
    degenerate = (F[:, 0] == F[:, 1]) | (F[:, 1] == F[:, 2]) | (F[:, 0] == F[:, 2])
    F = F[~degenerate]
    n = len(V)
    E = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
    keys, counts = np.unique(E[:, 0] * n + E[:, 1], return_counts=True)
    edges = np.stack([keys // n, keys % n], axis=1)
    used = np.unique(F)
    lab = components(n, edges)[used]
    _, sizes = np.unique(lab, return_counts=True)
    sizes = np.sort(sizes)[::-1]
    boundary, over = int((counts == 1).sum()), int((counts > 2).sum())
    pts = V[used] if len(used) else V                   # every triangle degenerate: the bbox of the vertices
    lo, hi = (pts.min(0), pts.max(0)) if len(pts) else (np.zeros(3), np.zeros(3))
    return {"verts": int(len(used)), "verts_in_file": int(raw_verts), "tris": int(len(F)),
            "degenerate_tris": int(degenerate.sum()), "edges": int(len(keys)), "boundary_edges": boundary,
            "overshared_edges": over, "non_manifold_edges": boundary + over,
            "watertight": boundary + over == 0 and len(F) > 0,
            "islands": int(len(sizes)), "largest_islands": [int(s) for s in sizes[:5]],
            "small_islands": int((sizes < max(1, 0.01 * sizes[0])).sum()) if len(sizes) else 0,
            "bbox_min": [round(float(x), 4) for x in lo], "bbox_max": [round(float(x), 4) for x in hi],
            "dims": [round(float(x), 4) for x in hi - lo]}


def main_part(V, F, min_share=0.01):
    """(V, F) welded, without the loose parts whose surface area is under min_share of the largest part's: the
    floating debris of broken thin parts would otherwise stretch the silhouette's bounding box."""
    V, F = weld(V, F)
    if not len(F):
        return V, F
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]]])
    lab = components(len(V), E)[F[:, 0]]
    area = 0.5 * np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1)
    ids, inv = np.unique(lab, return_inverse=True)
    part_area = np.bincount(inv.reshape(-1), weights=area)
    keep = part_area >= min_share * part_area.max()
    return V, F[keep[inv.reshape(-1)]]


def warnings(stats, cmp=None):
    """Plain findings for the report (what the blank needs before rigging)."""
    out = []
    if not stats["tris"]:
        out.append(f"no usable triangle: all {stats['degenerate_tris']} are degenerate (zero area): export the mesh "
                   "again")
    elif not stats["watertight"]:
        out.append(f"not watertight: {stats['boundary_edges']} boundary edge(s) (holes), {stats['overshared_edges']} "
                   "edge(s) shared by more than two faces: voxel remesh before sculpting/rigging")
    if stats["islands"] > 1:
        out.append(f"{stats['islands']} loose parts ({stats['small_islands']} small): thin parts broke apart (fins, "
                   "hair, antlers?): delete the debris, rebuild thin parts by script")
    if cmp:
        if cmp["iou"] < 0.85:
            out.append(f"silhouette IoU {cmp['iou']:.2f} < 0.85: the mesh drifts from the concept (count limbs, "
                       "horns, proportions against CHARACTER.md)")
        if abs(cmp["aspect_drift"]) > 0.10:
            out.append(f"proportions drift {cmp['aspect_drift']:+.0%} (width/height of the silhouette vs the concept)")
    return out


# --- silhouettes ------------------------------------------------------------------------------------------------------
def project(V, view="front"):
    """(u, v) with v up, orthographic: front = from +Z (u = x), back = from -Z (u = -x), side = from +X (u = -z)."""
    if view == "front":
        return np.stack([V[:, 0], V[:, 1]], 1)
    if view == "back":
        return np.stack([-V[:, 0], V[:, 1]], 1)
    if view == "side":
        return np.stack([-V[:, 2], V[:, 1]], 1)
    raise ValueError(f"view {view!r} is not one of {', '.join(VIEWS)}")


def silhouette(V, F, view="front", size=512, pad=4, min_part=0.01):
    """Bool mask (rows down) of the projected mesh, its longer side `size` - 2*pad pixels. Every triangle is drawn
    filled with its outline, so sub-pixel triangles and thin parts still mark their pixels. Loose parts under
    `min_part` of the largest part's area are left out (main_part; 0 keeps all)."""
    from PIL import Image, ImageDraw
    if min_part > 0:
        V, F = main_part(np.asarray(V, dtype=np.float64), np.asarray(F), min_part)
    P = project(np.asarray(V, dtype=np.float64), view)
    F = np.asarray(F, dtype=np.int64).reshape(-1, 3)
    used = P[np.unique(F)] if len(F) else P
    if not len(used):
        return np.zeros((2 * pad + 1, 2 * pad + 1), dtype=bool)
    lo, hi = used.min(0), used.max(0)
    span = float(max(hi - lo)) or 1.0
    s = (size - 2 * pad) / span
    X = (P[:, 0] - lo[0]) * s + pad
    Y = (hi[1] - P[:, 1]) * s + pad
    w = int(math.ceil((hi[0] - lo[0]) * s)) + 2 * pad + 1
    h = int(math.ceil((hi[1] - lo[1]) * s)) + 2 * pad + 1
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    tri = np.stack([X[F], Y[F]], axis=-1).round(2).tolist()
    for t in tri:
        d.polygon([tuple(p) for p in t], fill=255, outline=255)
    return np.asarray(img) > 0


def concept_mask(path, white=235):
    """Bool mask of the subject of a concept image: alpha when the image has one, else pixels not near-white."""
    from PIL import Image, ImageOps
    with Image.open(path) as im0:
        im = ImageOps.exif_transpose(im0)
        a = np.asarray(im.convert("RGBA"))
    if (a[:, :, 3] < 255).any():                     # a cut-out: the alpha is the subject
        return a[:, :, 3] > 127
    return (a[:, :, :3] < white).any(axis=2)


def robust_bbox(mask, min_frac=0.004):
    """(x0, y0, x1, y1) of the mask, ignoring rows/columns with fewer than min_frac * longer side pixels (specks)."""
    h, w = mask.shape
    k = max(2, int(round(min_frac * max(h, w))))
    xs, ys = np.nonzero(mask.sum(0) >= k)[0], np.nonzero(mask.sum(1) >= k)[0]
    if not len(xs) or not len(ys):
        xs, ys = np.nonzero(mask.any(0))[0], np.nonzero(mask.any(1))[0]
    if not len(xs) or not len(ys):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def normalized(mask, size=256):
    """The mask cropped to its robust bbox and scaled (longer side = size) into a size x size square, centred.
    -> (square bool mask, aspect w/h of the bbox)."""
    from PIL import Image
    box = robust_bbox(mask)
    if box is None:
        return np.zeros((size, size), bool), 1.0
    x0, y0, x1, y1 = box
    crop = Image.fromarray((mask[y0:y1, x0:x1] * 255).astype(np.uint8))
    w, h = crop.size
    s = size / max(w, h)
    crop = crop.resize((max(1, round(w * s)), max(1, round(h * s))), Image.BILINEAR)
    out = Image.new("L", (size, size), 0)
    out.paste(crop, ((size - crop.size[0]) // 2, (size - crop.size[1]) // 2))
    return np.asarray(out) > 127, w / h


def iou(a, b):
    union = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / union) if union else 0.0


def compare(concept, mesh, size=256):
    """IoU of the concept mask and the mesh silhouette after bbox normalisation (and the mirrored silhouette)."""
    A, ac = normalized(concept, size)
    B, am = normalized(mesh, size)
    direct, mirrored = iou(A, B), iou(A, B[:, ::-1])
    return {"iou": round(max(direct, mirrored), 4), "iou_direct": round(direct, 4), "iou_mirrored": round(mirrored, 4),
            "mirrored": mirrored > direct, "aspect_concept": round(ac, 4), "aspect_mesh": round(am, 4),
            "aspect_drift": round(am / ac - 1.0, 4) if ac else 0.0, "size": size}


# --- sheet ------------------------------------------------------------------------------------------------------------
def _font(size):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                               # Pillow < 10.1
        return ImageFont.load_default()


def overlay(concept, mesh, size=256, mirrored=False):
    """RGB image: concept only = orange, mesh only = cyan, both = light grey, neither = dark."""
    A, _ = normalized(concept, size)
    B, _ = normalized(mesh, size)
    if mirrored:
        B = B[:, ::-1]
    img = np.full((size, size, 3), 30, np.uint8)
    img[A & ~B] = (240, 140, 40)
    img[B & ~A] = (40, 200, 230)
    img[A & B] = (215, 215, 215)
    return img


def mask_image(mask):
    return np.where(mask[..., None], np.uint8(230), np.uint8(30)).repeat(3, axis=2)


def compare_sheet(out, tiles, title="", tile=320):
    """Write a labelled PNG of tiles [(label, PIL image | numpy RGB/bool array | path | None)], 4 per row."""
    from PIL import Image, ImageDraw
    cols, lab_h, pad, title_h = 4, 26, 8, 34 if title else 0
    rows = max(1, math.ceil(len(tiles) / cols))
    sheet = Image.new("RGB", (cols * (tile + pad) + pad, title_h + rows * (tile + lab_h + pad) + pad), (24, 24, 26))
    d = ImageDraw.Draw(sheet)
    if title:
        d.text((pad, 8), title, fill=(240, 240, 240), font=_font(18))
    f = _font(14)
    for i, (label, src) in enumerate(tiles):
        r, c = divmod(i, cols)
        x, y = pad + c * (tile + pad), title_h + pad + r * (tile + lab_h + pad)
        d.text((x + 2, y + 5), str(label), fill=(235, 220, 160), font=f)
        cell = Image.new("RGB", (tile, tile), (48, 48, 50))
        im = None
        if isinstance(src, (str, os.PathLike)) and os.path.isfile(src):
            with Image.open(src) as im0:
                im = im0.convert("RGB")
        elif isinstance(src, np.ndarray):
            im = Image.fromarray(mask_image(src) if src.dtype == bool else src.astype(np.uint8))
        elif src is not None and hasattr(src, "convert"):
            im = src.convert("RGB")
        if im is not None:
            s = min(tile / im.width, tile / im.height)
            im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
            cell.paste(im, ((tile - im.width) // 2, (tile - im.height) // 2))
        sheet.paste(cell, (x, y + lab_h))
    tmp = out + ".part.png"
    sheet.save(tmp, "PNG")
    os.replace(tmp, out)
    return sheet.size


# --- writing ----------------------------------------------------------------------------------------------------------
def _png_bytes(texture_png):
    if isinstance(texture_png, (bytes, bytearray)):
        data = bytes(texture_png)
    else:
        with open(texture_png, "rb") as f:
            data = f.read()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("texture_png: not a PNG")
    return data


def _colors_u8(colors, n):
    c = np.asarray(colors)
    if c.shape not in ((n, 3), (n, 4)):
        raise ValueError(f"colors: expected ({n}, 3) or ({n}, 4), got {c.shape}")
    if c.dtype != np.uint8:
        c = np.clip(np.round(np.asarray(c, np.float64) * 255.0), 0, 255).astype(np.uint8)
    if c.shape[1] == 3:
        c = np.concatenate([c, np.full((n, 1), 255, np.uint8)], axis=1)
    return np.ascontiguousarray(c)


def write_glb(path, V, F, colors=None, *, uv=None, normals=None, texture_png=None):
    """Write one triangle mesh as a binary glTF 2.0 file (the lab's one GLB writer; read it back with read_glb).
    V (n,3) positions in glTF axes (Y up), F (m,3) vertex indices (uint32), colors (n,3|4) per vertex (0..1 floats or
    uint8) as COLOR_0 (normalised bytes), uv (n,2) float as TEXCOORD_0 (glTF: v down), normals (n,3) as NORMAL,
    texture_png (PNG bytes or a path; needs uv) embedded as the baseColor texture of the one material.
    Written to <path>.part then renamed. -> bytes written."""
    V = np.ascontiguousarray(np.asarray(V, np.float32).reshape(-1, 3))
    F = np.ascontiguousarray(np.asarray(F, np.int64).reshape(-1, 3))
    n = len(V)
    if not n or not len(F):
        raise ValueError("write_glb: no vertices or no triangles")
    if F.min() < 0 or F.max() >= n:
        raise ValueError("write_glb: a face index points past the vertices")
    if texture_png is not None and uv is None:
        raise ValueError("write_glb: texture_png needs uv")
    binary, views, accs = bytearray(), [], []

    def add_view(data, target=None):
        while len(binary) % 4:
            binary.append(0)
        view = {"buffer": 0, "byteOffset": len(binary), "byteLength": len(data)}
        if target:
            view["target"] = target
        views.append(view)
        binary.extend(data)
        return len(views) - 1

    def add_acc(arr, ctype, typ, target, normalized=False, minmax=False):
        acc = {"bufferView": add_view(arr.tobytes(), target), "componentType": ctype, "count": int(len(arr)),
               "type": typ}
        if normalized:
            acc["normalized"] = True
        if minmax:
            acc.update(min=[float(x) for x in arr.min(0)], max=[float(x) for x in arr.max(0)])
        accs.append(acc)
        return len(accs) - 1

    attrs = {"POSITION": add_acc(V, 5126, "VEC3", 34962, minmax=True)}
    if normals is not None:
        N = np.ascontiguousarray(np.asarray(normals, np.float32).reshape(-1, 3))
        if len(N) != n:
            raise ValueError(f"normals: expected {n} rows, got {len(N)}")
        attrs["NORMAL"] = add_acc(N, 5126, "VEC3", 34962)
    if uv is not None:
        T = np.ascontiguousarray(np.asarray(uv, np.float32).reshape(-1, 2))
        if len(T) != n:
            raise ValueError(f"uv: expected {n} rows, got {len(T)}")
        attrs["TEXCOORD_0"] = add_acc(T, 5126, "VEC2", 34962)
    if colors is not None:
        attrs["COLOR_0"] = add_acc(_colors_u8(colors, n), 5121, "VEC4", 34962, normalized=True)
    prim = {"attributes": attrs, "indices": add_acc(F.astype(np.uint32).reshape(-1), 5125, "SCALAR", 34963),
            "mode": 4}
    gltf = {"asset": {"version": "2.0", "generator": "film-lab meshcheck.write_glb"}, "scene": 0,
            "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}], "meshes": [{"primitives": [prim]}]}
    if texture_png is not None:
        gltf["images"] = [{"bufferView": add_view(_png_bytes(texture_png)), "mimeType": "image/png"}]
        gltf["samplers"] = [{"magFilter": 9729, "minFilter": 9987}]
        gltf["textures"] = [{"source": 0, "sampler": 0}]
        gltf["materials"] = [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicFactor": 0.0,
                                                       "roughnessFactor": 1.0}}]
        prim["material"] = 0
    while len(binary) % 4:
        binary.append(0)
    gltf["accessors"], gltf["bufferViews"] = accs, views
    gltf["buffers"] = [{"byteLength": len(binary)}]
    js = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    js += b" " * (-len(js) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(binary), 0x004E4942) + bytes(binary)
    data = struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body
    tmp = str(path) + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return len(data)


# --- perspective silhouette, yaw search, porosity (issue #167) ---------------------------------------------------------
def silhouette_persp(V, F, fov=40.0, yaw=0.0, size=512, pad=4, min_part=0.01, view="front"):
    """Bool mask of the mesh seen by a pinhole camera of vertical = horizontal field of view `fov` degrees, as the
    image-to-3D rigs frame their input (the concept image is a perspective picture: an orthographic silhouette of a
    deep model scored 0.57 where the perspective one scores 0.91). The mesh is turned by `yaw` degrees about the up
    axis (+Y) first; the camera looks along -Z (view front; back: +Z, side: -X) at the bounding sphere's centre from
    the distance where the sphere just fits (d = r / sin(fov / 2)). The mask is cropped to the projected mesh like
    silhouette(); compare() normalises both masks by their bounding box, so only the perspective itself matters."""
    from PIL import Image, ImageDraw
    if not 1.0 <= fov <= 120.0:
        raise ValueError("fov must be 1..120 degrees")
    if min_part > 0:
        V, F = main_part(np.asarray(V, dtype=np.float64), np.asarray(F), min_part)
    V = np.asarray(V, dtype=np.float64)
    F = np.asarray(F, dtype=np.int64).reshape(-1, 3)
    if not len(F):
        return np.zeros((2 * pad + 1, 2 * pad + 1), dtype=bool)
    turn = {"front": 0.0, "back": 180.0, "side": -90.0}
    if view not in turn:
        raise ValueError(f"view {view!r} is not one of {', '.join(VIEWS)}")
    a = math.radians(yaw + turn[view])
    used = V[np.unique(F)]
    c = (used.min(0) + used.max(0)) / 2
    Q = V - c
    x = Q[:, 0] * math.cos(a) + Q[:, 2] * math.sin(a)
    z = -Q[:, 0] * math.sin(a) + Q[:, 2] * math.cos(a)
    r = float(np.linalg.norm(used - c, axis=1).max()) or 1.0
    dist = r / math.sin(math.radians(fov) / 2)
    depth = np.maximum(dist - z, 1e-9 * dist)
    P = np.stack([x / depth, Q[:, 1] / depth], 1)
    pu = P[np.unique(F)]
    lo, hi = pu.min(0), pu.max(0)
    span = float(max(hi - lo)) or 1.0
    s = (size - 2 * pad) / span
    X = (P[:, 0] - lo[0]) * s + pad
    Y = (hi[1] - P[:, 1]) * s + pad
    w = int(math.ceil((hi[0] - lo[0]) * s)) + 2 * pad + 1
    h = int(math.ceil((hi[1] - lo[1]) * s)) + 2 * pad + 1
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    for t in np.stack([X[F], Y[F]], axis=-1).round(2).tolist():
        d.polygon([tuple(p) for p in t], fill=255, outline=255)
    return np.asarray(img) > 0


def yaw_list(search, step=None):
    """`search` degrees each way in `step` degree steps (default search / 4, at least 1): 0 first, then +-step ..."""
    search = abs(float(search))
    if search == 0:
        return [0.0]
    step = float(step) if step else max(1.0, search / 4.0)
    if step <= 0:
        raise ValueError("yaw step must be > 0")
    n = int(math.floor(search / step + 1e-9))
    return [0.0] + [s * k * step for k in range(1, n + 1) for s in (1, -1)]


def compare_persp(concept, V, F, fov, yaws=(0.0,), view="front", size=256, sil_size=512):
    """compare() of the concept mask with the perspective silhouette at every yaw; the best one (highest IoU; the
    first of equals, so yaw 0 wins a tie) -> its compare() dict + {"fov", "yaw", "view", "searched": [[yaw, iou],
    ...]} and the best mask."""
    best, best_mask, rows = None, None, []
    for yaw in yaws:
        mask = silhouette_persp(V, F, fov=fov, yaw=yaw, size=sil_size, view=view)
        c = compare(concept, mask, size)
        rows.append([round(float(yaw), 3), c["iou"]])
        if best is None or c["iou"] > best["iou"]:
            best, best_mask = dict(c, yaw=round(float(yaw), 3)), mask
    best.update(fov=float(fov), view=view, searched=rows)
    return best, best_mask


def _holes(mask):
    """Pixels of the background that the mask encloses (not reachable from the border, 4-connected)."""
    from PIL import Image, ImageDraw
    m = np.pad(np.asarray(mask, bool), 1)
    img = Image.fromarray(np.where(m, 255, 0).astype(np.uint8)).copy()      # fromarray may share a read-only buffer
    ImageDraw.floodfill(img, (0, 0), 128)
    return (np.asarray(img) == 0)[1:-1, 1:-1]


def porosity(V, F, masks=None, bands=5):
    """How holed a raw blank is (issue #167: a porous blank still scored IoU 0.90, the silhouette's outline hides the
    holes). -> {"open_edge_share": boundary edges / all edges, "open_edge_len_share": their length / all edge length,
    "bands": per slice along the longest axis {"lo", "hi", "open_edges", "open_len_share"} (where the holes are),
    "silhouette_holes": {view: enclosed background pixels / (mask + holes)} for the masks given (see-through holes
    only), "score": max(open_edge_len_share, worst silhouette share)}. 0 = closed; compare seeds by "score"."""
    V, F = weld(np.asarray(V, np.float64), np.asarray(F, np.int64).reshape(-1, 3))
    F = F[(F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])]
    n = len(V)
    out = {"open_edge_share": 0.0, "open_edge_len_share": 0.0, "bands": [], "silhouette_holes": {}, "score": 0.0}
    if len(F):
        E = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
        keys, counts = np.unique(E[:, 0] * n + E[:, 1], return_counts=True)
        e = np.stack([keys // n, keys % n], axis=1)
        length = np.linalg.norm(V[e[:, 0]] - V[e[:, 1]], axis=1)
        opened = counts == 1
        total = float(length.sum()) or 1.0
        out["open_edge_share"] = round(float(opened.mean()), 5)
        out["open_edge_len_share"] = round(float(length[opened].sum()) / total, 5)
        used = V[np.unique(F)]
        ax = int(np.argmax(np.ptp(used, axis=0)))
        lo, hi = float(used[:, ax].min()), float(used[:, ax].max())
        cuts = np.linspace(lo, hi, bands + 1)
        mid = (V[e[:, 0], ax] + V[e[:, 1], ax]) / 2
        b = np.clip(np.searchsorted(cuts, mid, side="right") - 1, 0, bands - 1)
        out["axis"] = "xyz"[ax]
        for k in range(bands):
            m = b == k
            tl = float(length[m].sum()) or 1.0
            out["bands"].append({"lo": round(float(cuts[k]), 4), "hi": round(float(cuts[k + 1]), 4),
                                 "open_edges": int((m & opened).sum()),
                                 "open_len_share": round(float(length[m & opened].sum()) / tl, 5)})
    for name, mask in (masks or {}).items():
        mask = np.asarray(mask, bool)
        holes = _holes(mask)
        den = int(mask.sum() + holes.sum())
        out["silhouette_holes"][name] = round(float(holes.sum()) / den, 5) if den else 0.0
    out["score"] = round(max([out["open_edge_len_share"]] + list(out["silhouette_holes"].values())), 5)
    return out


# --- vertex colours: sRGB encoded twice (issue #146) -------------------------------------------------------------------
# glTF COLOR_0 is LINEAR. TRELLIS.2 blanks were found with colours sRGB-encoded (and some encoded twice): the viewer
# then shows a washed-out, pale model, and a bake from them carries the error into the texture.
def srgb_to_linear(c):
    c = np.asarray(c, np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((np.maximum(c, 0.0) + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c):
    c = np.asarray(c, np.float64)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.maximum(c, 0.0) ** (1 / 2.4) - 0.055)


def _color_accessors(gltf):
    """Indices of every accessor used as COLOR_0 (in order, once each)."""
    out = []
    for mesh in gltf.get("meshes") or []:
        for prim in mesh.get("primitives") or []:
            i = (prim.get("attributes") or {}).get("COLOR_0")
            if isinstance(i, int) and i not in out:
                out.append(i)
    return out


def _as_unit(arr, acc):
    a = np.asarray(arr)
    if a.dtype == np.float32:
        return a.astype(np.float64)
    if a.dtype in (np.uint8, np.uint16) and acc.get("normalized"):
        return a.astype(np.float64) / float(np.iinfo(a.dtype).max)
    raise GlbError(f"COLOR_0 component type {acc.get('componentType')} (normalized={acc.get('normalized', False)}) "
                   "is not float, normalized ubyte or normalized ushort")


def read_vertex_colors(path):
    """-> (colors (n,3) floats 0..1 exactly as stored, or None when no primitive has COLOR_0; info {"accessors",
    "count", "has_base_color_texture"}). The numbers are returned as stored: glTF says they are linear."""
    gltf, binary = load_glb(path)
    try:
        idx = _color_accessors(gltf)
        cols = [_as_unit(accessor(gltf, binary, i), gltf["accessors"][i])[:, :3] for i in idx]
        tex = any(isinstance((m.get("pbrMetallicRoughness") or {}).get("baseColorTexture"), dict)
                  for m in gltf.get("materials") or [])
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
        raise GlbError(f"malformed glTF ({type(e).__name__}: {e})")
    info = {"accessors": idx, "count": int(sum(len(c) for c in cols)), "has_base_color_texture": bool(tex)}
    return (np.concatenate(cols) if cols else None), info


def vcol_encoding(colors, reference=None):
    """How many times the vertex colours are sRGB-ENCODED on top of linear: 0 (correct), 1 or 2.
    With `reference` (the same vertices' true LINEAR colours, e.g. the concept or a texture sampled at the vertices):
    the decode count k in 0..2 whose result is closest to it (median absolute error) -> verdict "linear", "srgb_once",
    "srgb_twice", method "reference": reliable when the reference is.
    Without one there is no proof (a pale creature looks like an encoded dark one), only a HEURISTIC on the value
    spread: every sRGB encoding lifts the darks (0.02 -> 0.15 -> 0.42), so natural linear albedo has many channel
    values under 0.05 and a twice-encoded set has none and a 1st percentile above 0.2. -> verdict "suspect_twice"
    (dark share < 0.1 % and p01 > 0.20), "suspect_once" (dark share < 0.1 % and p01 > 0.06), else "unknown";
    method "heuristic". A white or pastel model trips it: look before fixing.
    -> {"verdict", "method", "decode": times to decode (None when unknown), "dark_share", "p01", "median",
    "errors": [k=0, 1, 2] with a reference}."""
    c = np.clip(np.asarray(colors, np.float64).reshape(-1, 3), 0.0, 1.0)
    out = {"dark_share": round(float((c < 0.05).mean()), 5) if len(c) else 0.0,
           "p01": round(float(np.percentile(c, 1)), 4) if len(c) else 0.0,
           "median": round(float(np.median(c)), 4) if len(c) else 0.0}
    if reference is not None:
        ref = np.clip(np.asarray(reference, np.float64).reshape(-1, 3), 0.0, 1.0)
        if ref.shape != c.shape:
            raise ValueError(f"reference: expected {c.shape}, got {ref.shape}")
        errs, cur = [], c
        for _ in range(3):
            errs.append(float(np.median(np.abs(cur - ref))))
            cur = srgb_to_linear(cur)
        k = int(np.argmin(errs))
        out.update(verdict=("linear", "srgb_once", "srgb_twice")[k], method="reference", decode=k,
                   errors=[round(e, 5) for e in errs])
        return out
    out["method"] = "heuristic"
    if len(c) and out["dark_share"] < 0.001 and out["p01"] > 0.20:
        out.update(verdict="suspect_twice", decode=2)
    elif len(c) and out["dark_share"] < 0.001 and out["p01"] > 0.06:
        out.update(verdict="suspect_once", decode=1)
    else:
        out.update(verdict="unknown", decode=None)
    return out


def fix_vertex_colors(path, out_path, decode=1):
    """Write a copy of the GLB whose COLOR_0 values are sRGB-DECODED `decode` times (1 or 2): only the bytes of the
    COLOR_0 accessors change (alpha untouched, same component type, same layout, no re-bake); every other byte of
    the JSON and BIN chunks is kept, except the accessors' min/max when they have them. out_path must not exist.
    -> {"accessors", "vertices", "decode", "bytes"}."""
    if decode not in (1, 2):
        raise ValueError("decode must be 1 or 2")
    if os.path.exists(out_path):
        raise GlbError(f"{out_path} exists (nothing is overwritten)")
    with open(path, "rb") as f:
        data = f.read()
    gltf, binary = load_glb(path)
    idx = _color_accessors(gltf)
    if not idx:
        raise GlbError("no COLOR_0 in this GLB: nothing to fix")
    buf = bytearray(binary)
    total = 0
    try:
        for i in idx:
            acc = gltf["accessors"][i]
            arr = accessor(gltf, binary, i)
            unit = _as_unit(arr, acc)
            rgb = unit[:, :3]
            for _ in range(decode):
                rgb = srgb_to_linear(rgb)
            unit = np.concatenate([rgb, unit[:, 3:]], axis=1)
            if arr.dtype == np.float32:
                new = unit.astype(np.float32)
            else:
                new = np.clip(np.round(unit * float(np.iinfo(arr.dtype).max)), 0,
                              np.iinfo(arr.dtype).max).astype(arr.dtype)
            bv = gltf["bufferViews"][acc["bufferView"]]
            start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
            item = new.dtype.itemsize * new.shape[1]
            stride = bv.get("byteStride") or item
            raw = new.tobytes()
            for r in range(len(new)):
                buf[start + r * stride:start + r * stride + item] = raw[r * item:(r + 1) * item]
            if "min" in acc and "max" in acc:
                acc["min"], acc["max"] = [float(x) for x in new.min(0)], [float(x) for x in new.max(0)]
            total += len(new)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
        raise GlbError(f"malformed glTF ({type(e).__name__}: {e})")
    # rebuild the container: chunks in their order, the JSON re-serialised only when min/max changed
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    chunks, off, bin_done, changed_json = [], 12, False, any("min" in gltf["accessors"][i] for i in idx)
    while off + 8 <= min(length, len(data)):
        clen, ctype = struct.unpack_from("<II", data, off)
        chunk = data[off + 8:off + 8 + clen]
        if ctype == 0x4E4F534A and changed_json:
            chunk = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
            chunk += b" " * (-len(chunk) % 4)
        elif ctype == 0x004E4942 and not bin_done:
            chunk, bin_done = bytes(buf) + chunk[len(buf):], True
        chunks.append(struct.pack("<II", len(chunk), ctype) + chunk + b"\0" * (-len(chunk) % 4))
        off += 8 + clen + (-clen % 4)
    body = b"".join(chunks)
    out = struct.pack("<4sII", magic, version, 12 + len(body)) + body
    tmp = str(out_path) + ".part"
    with open(tmp, "wb") as f:
        f.write(out)
    os.replace(tmp, out_path)
    return {"accessors": idx, "vertices": int(total), "decode": int(decode), "bytes": len(out)}
