"""Build the bench-v2 benchmark scene inside Blender (issue #127). Started by `blender.py bench-scene`
(tools/blender/benchcli.py); CPU only, renders nothing:

  blender -b --factory-startup --python-exit-code 1 -P tools/blender/bench/scene_bpy.py -- --config CFG.json
          --out SCENE.blend --manifest SCENE.json

CFG.json = benchspec.make_config(...). Everything comes from code + what ships with the repo and Blender: terrain and
scatter points (bench/terrain.py), presets.py meshes (mountains, rocks, pines), the serpent rig of rigs/ with a baked
undulation, Blender's procedural hair node assets (datafiles/assets/nodes), a CC0 studio-light HDRI (datafiles/
studiolights/world, packed into the .blend), mist.py's volume box, lodpath.py's path-frozen LOD. The .blend is
authored as the `final` reference of `blender.py bench` (Cycles, cfg samples, adaptive 0.02, OIDN, AgX, motion blur,
DOF, final mist); the fast presets change it at render time. Lines starting with "film-blender:" are progress.
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import sys
import time

import bmesh
import bpy
import mathutils
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
BL = os.path.dirname(HERE)                       # tools/blender
RIGS = os.path.join(BL, "rigs")


def _load(name, path):
    if name in sys.modules:
        return sys.modules[name]
    sp = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(sp)
    sys.modules[name] = mod
    sp.loader.exec_module(mod)
    return mod


bs = _load("film_bench_benchspec", os.path.join(HERE, "benchspec.py"))
terrain = _load("film_bench_terrain", os.path.join(HERE, "terrain.py"))
presets = _load("film_blender_presets", os.path.join(BL, "presets.py"))
lodpath = _load("film_blender_lodpath", os.path.join(BL, "lodpath.py"))
mist = _load("film_blender_mist", os.path.join(BL, "mist.py"))

HAIR_ASSETS = ("Generate Hair Curves", "Set Hair Curve Profile", "Frizz Hair Curves")


def say(msg):
    print(f"film-blender: {msg}", flush=True)


def parse(argv):
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    p = argparse.ArgumentParser(prog="scene_bpy.py")
    p.add_argument("--config", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--manifest", required=True)
    return p.parse_args(argv)


# ------------------------------------------------------------------ helpers
def datafile(*parts):
    """A file of Blender's bundled datafiles (assets, studio lights) or None."""
    try:
        base = bpy.utils.system_resource("DATAFILES")
    except (TypeError, ValueError):
        base = ""
    cands = [os.path.join(base, *parts)] if base else []
    ver = "%d.%d" % bpy.app.version[:2]
    cands.append(os.path.join(os.path.dirname(bpy.app.binary_path), ver, "datafiles", *parts))
    return next((c for c in cands if os.path.isfile(c)), None)


def new_coll(name, scene=None):
    c = bpy.data.collections.new(name)
    if scene is not None:
        scene.collection.children.link(c)
    return c


def mesh_from_arrays(name, verts, faces, coll, mat_index=None, smooth=False):
    """A mesh object from numpy verts (n, 3) and quad/tri faces (list or (m, k) array) via foreach_set (fast)."""
    me = bpy.data.meshes.new(name)
    verts = np.asarray(verts, dtype=np.float32).reshape(-1, 3)
    if isinstance(faces, np.ndarray):
        sizes = np.full(len(faces), faces.shape[1], dtype=np.int32)
        flat = faces.astype(np.int32).ravel()
    else:
        sizes = np.array([len(f) for f in faces], dtype=np.int32)
        flat = np.array([i for f in faces for i in f], dtype=np.int32)
    me.vertices.add(len(verts))
    me.vertices.foreach_set("co", verts.ravel())
    me.loops.add(len(flat))
    me.loops.foreach_set("vertex_index", flat)
    me.polygons.add(len(sizes))
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(np.int32)
    me.polygons.foreach_set("loop_start", starts)
    if mat_index is not None:
        me.polygons.foreach_set("material_index", np.asarray(mat_index, dtype=np.int32))
    me.update(calc_edges=True)
    me.validate()
    if smooth:
        me.shade_smooth()
    ob = bpy.data.objects.new(name, me)
    if coll is not None:
        coll.objects.link(ob)
    return ob


def join_objects(objs, name, coll, role_index):
    """One mesh from preset objects (no parents, local coordinates), material index by their film_role."""
    verts, faces, mats = [], [], []
    for ob in objs:
        me = ob.data
        base = len(verts)
        verts += [tuple(v.co) for v in me.vertices]
        for p in me.polygons:
            faces.append([base + i for i in p.vertices])
            mats.append(role_index.get(ob.get("film_role"), 0))
    for ob in objs:
        me = ob.data
        bpy.data.objects.remove(ob, do_unlink=True)
        bpy.data.meshes.remove(me)
    return mesh_from_arrays(name, verts, faces, coll, mats, smooth=True)


def rgb(h):
    return mist.hex_rgb(h)


def material(name, color, rough=0.8, metallic=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*rgb(color), 1.0)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metallic
    m.diffuse_color = (*rgb(color), 1.0)
    return m, nt, bsdf


def tint_material(name, c0, c1, rough=0.8):
    """Principled whose colour varies per instance by the stable `tint_rand` attribute (type Instancer)."""
    m, nt, bsdf = material(name, c0, rough)
    at = nt.nodes.new("ShaderNodeAttribute")
    at.attribute_type = "INSTANCER"
    at.attribute_name = "tint_rand"
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    nt.links.new(at.outputs["Fac"], mix.inputs["Factor"])
    mix.inputs[6].default_value = (*rgb(c0), 1.0)
    mix.inputs[7].default_value = (*rgb(c1), 1.0)
    nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    return m


def terrain_material():
    m, nt, bsdf = material("bench_terrain", "#2c3a17", 0.9)
    N = nt.nodes
    geo = N.new("ShaderNodeNewGeometry")
    sep_n = N.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Normal"], sep_n.inputs[0])
    slope = N.new("ShaderNodeMapRange")
    slope.inputs["From Min"].default_value, slope.inputs["From Max"].default_value = 0.78, 0.92
    nt.links.new(sep_n.outputs["Z"], slope.inputs["Value"])
    sep_p = N.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sep_p.inputs[0])
    shore = N.new("ShaderNodeMapRange")
    shore.inputs["From Min"].default_value, shore.inputs["From Max"].default_value = 0.2, 1.4
    nt.links.new(sep_p.outputs["Z"], shore.inputs["Value"])
    noise = N.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 0.08
    noise.inputs["Detail"].default_value = 6.0
    grass = N.new("ShaderNodeMix")
    grass.data_type = "RGBA"
    nt.links.new(noise.outputs["Fac"], grass.inputs["Factor"])
    grass.inputs[6].default_value = (*rgb("#25331a"), 1.0)
    grass.inputs[7].default_value = (*rgb("#4a5226"), 1.0)
    rock = N.new("ShaderNodeMix")
    rock.data_type = "RGBA"
    nt.links.new(slope.outputs["Result"], rock.inputs["Factor"])
    rock.inputs[6].default_value = (*rgb("#5b554d"), 1.0)
    nt.links.new(grass.outputs[2], rock.inputs[7])
    sand = N.new("ShaderNodeMix")
    sand.data_type = "RGBA"
    nt.links.new(shore.outputs["Result"], sand.inputs["Factor"])
    sand.inputs[6].default_value = (*rgb("#6b6050"), 1.0)
    nt.links.new(rock.outputs[2], sand.inputs[7])
    nt.links.new(sand.outputs[2], bsdf.inputs["Base Color"])
    bump = N.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.3
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return m


def water_material():
    m, nt, bsdf = material("bench_water", "#0a1a1c", 0.04)
    bsdf.inputs["IOR"].default_value = 1.33
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 0.6
    noise.inputs["Detail"].default_value = 8.0
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.08
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return m


def emission_material(name, color, strength):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*rgb(color), 1.0)
    em.inputs["Strength"].default_value = strength
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    m.diffuse_color = (*rgb(color), 1.0)
    return m


def card_material():
    """A matte card: painted stripes with a ragged procedural alpha (premultiplied-alpha check, no image file)."""
    m, nt, bsdf = material("bench_card", "#c9b48a", 0.7)
    N = nt.nodes
    tc = N.new("ShaderNodeTexCoord")
    mp = N.new("ShaderNodeMapping")
    mp.inputs["Location"].default_value = (-1.0, -1.0, 0.0)
    mp.inputs["Scale"].default_value = (2.0, 2.0, 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
    grad = N.new("ShaderNodeTexGradient")
    grad.gradient_type = "SPHERICAL"
    nt.links.new(mp.outputs["Vector"], grad.inputs["Vector"])
    noise = N.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 4.0
    noise.inputs["Detail"].default_value = 6.0
    nt.links.new(tc.outputs["UV"], noise.inputs["Vector"])
    mul = N.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    nt.links.new(grad.outputs["Fac"], mul.inputs[0])
    nt.links.new(noise.outputs["Fac"], mul.inputs[1])
    ramp = N.new("ShaderNodeMapRange")
    ramp.inputs["From Min"].default_value, ramp.inputs["From Max"].default_value = 0.12, 0.2
    nt.links.new(mul.outputs[0], ramp.inputs["Value"])
    nt.links.new(ramp.outputs["Result"], bsdf.inputs["Alpha"])
    wave = N.new("ShaderNodeTexWave")
    wave.inputs["Scale"].default_value = 3.0
    nt.links.new(tc.outputs["UV"], wave.inputs["Vector"])
    mix = N.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    nt.links.new(wave.outputs["Fac"], mix.inputs["Factor"])
    mix.inputs[6].default_value = (*rgb("#8a3b2a"), 1.0)
    mix.inputs[7].default_value = (*rgb("#d9c79a"), 1.0)
    nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    return m


def link_material(ob, *mats):
    ob.data.materials.clear()
    for m in mats:
        ob.data.materials.append(m)


# ------------------------------------------------------------------ world, terrain, water, mountains, rocks
def build_world(sc, cfg):
    w = bpy.data.worlds.new("bench_world")
    sc.world = w
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 0.8
    path = datafile("studiolights", "world", f"{cfg['hdri']}.exr")
    if path:
        img = bpy.data.images.load(path, check_existing=True)
        img.name = f"bench_hdri_{cfg['hdri']}"
        img.pack()
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.image = img
        tc = nt.nodes.new("ShaderNodeTexCoord")
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(200.0))
        nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
        nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
        nt.links.new(env.outputs["Color"], bg.inputs["Color"])
    else:
        bg.inputs["Color"].default_value = (*rgb("#9fb3c8"), 1.0)
        say(f"HDRI {cfg['hdri']}.exr not found in Blender's datafiles: flat sky colour")
    nt.links.new(bg.outputs[0], out.inputs["Surface"])
    return {"hdri": cfg["hdri"], "packed": bool(path), "file": os.path.basename(path) if path else None}


def grid_faces(nx, ny):
    i = np.arange(nx * ny).reshape(ny, nx)
    return np.stack([i[:-1, :-1].ravel(), i[:-1, 1:].ravel(), i[1:, 1:].ravel(), i[1:, :-1].ravel()], axis=1)


def build_terrain(g, coll):
    xs, ys, Z = g
    X, Y = np.meshgrid(xs, ys)
    verts = np.stack([X.ravel(), Y.ravel(), Z.ravel()], axis=1)
    ob = mesh_from_arrays("bench_terrain", verts, grid_faces(len(xs), len(ys)), coll, smooth=True)
    link_material(ob, terrain_material())
    return ob


def build_water(coll):
    x0, x1 = bs.TERRAIN["x"]
    y0, y1 = bs.TERRAIN["y"]
    z = bs.TERRAIN["water_z"]
    ob = mesh_from_arrays("bench_water", [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)], [(0, 1, 2, 3)], coll)
    link_material(ob, water_material())
    return ob


def build_mountains(cfg, coll):
    mt = bs.MOUNTAINS
    p = {"width": mt["width"], "depth": mt["depth"], "height": mt["height"], "peaks": mt["peaks"],
         "res": cfg["mountain_res"], "detail": 0.6, "sharp": 0.9}
    obs = presets.mountains("bench_mountains", p, cfg["seed"] + 3, coll)
    m, _, _ = material("bench_mountain", "#5d6470", 0.85)
    for ob in obs:
        ob.location = mt["at"]
        link_material(ob, m)
    return obs


def build_rocks(cfg, coll, at):
    obs = presets.rocks("bench_rocks", {"count": 7, "spread": 7.0, "size": 1.8}, cfg["seed"] + 5, coll)
    m, _, _ = material("bench_rock", "#6e675e", 0.75)
    for ob in obs:
        ob.location = at
        link_material(ob, m)
    return obs


# ------------------------------------------------------------------ scatter library (hi / lo meshes)
def _blade(base, ang, h, w, segs, bend, rng):
    verts, faces = [], []
    d = mathutils.Vector((math.cos(ang), math.sin(ang), 0.0))
    side = mathutils.Vector((-d.y, d.x, 0.0))
    for s in range(segs + 1):
        k = s / segs
        c = mathutils.Vector(base) + d * (bend * h * k * k) + mathutils.Vector((0, 0, h * k))
        ww = w * (1.0 - k) + 0.002
        verts += [tuple(c - side * ww), tuple(c + side * ww)]
    for s in range(segs):
        a = 2 * s
        faces.append((a, a + 1, a + 3, a + 2))
    return verts, faces


def grass_mesh(name, coll, blades, segs, seed):
    rng = np.random.default_rng(seed)
    V, F = [], []
    for b in range(blades):
        ang = 2 * math.pi * b / blades + rng.uniform(-0.4, 0.4)
        r = rng.uniform(0.0, 0.07)
        base = (math.cos(ang) * r, math.sin(ang) * r, -0.02)
        v, f = _blade(base, ang, bs.SCATTER["grass"]["height"] * rng.uniform(0.6, 1.0), 0.018, segs,
                      rng.uniform(0.15, 0.45), rng)
        off = len(V)
        V += v
        F += [tuple(off + i for i in q) for q in f]
    return mesh_from_arrays(name, V, F, coll, smooth=True)


def pine_lo(name, coll, H):
    V, F = [], []
    seg = 8
    for ring, (r, z) in enumerate(((H * 0.02, 0.0), (H * 0.02, H * 0.36))):
        for k in range(seg):
            a = 2 * math.pi * k / seg
            V.append((r * math.cos(a), r * math.sin(a), z))
    for k in range(seg):
        F.append((k, (k + 1) % seg, seg + (k + 1) % seg, seg + k))
    mats = [0] * seg
    base = len(V)
    for k in range(seg):
        a = 2 * math.pi * k / seg
        V.append((H * 0.24 * math.cos(a), H * 0.24 * math.sin(a), H * 0.3))
    V.append((0.0, 0.0, H))
    for k in range(seg):
        F.append((base + k, base + (k + 1) % seg, base + seg))
        mats.append(1)
    return mesh_from_arrays(name, V, F, coll, mats, smooth=False)


def build_library(cfg, kinds):
    """Hidden collections bench_lib_<kind> (not in the scene) with <kind>_0_hi and <kind>_1_lo (Collection Info
    sorts children by name: index 0 = hi, 1 = lo)."""
    libs = {}
    seed = cfg["seed"]
    trunk, _, _ = material("bench_trunk", "#3a2e25", 0.9)
    if "pines" in kinds:
        c = bpy.data.collections.new("bench_lib_pines")
        foliage = tint_material("bench_foliage", "#1f3320", "#3a4a22", 0.85)
        tmp = presets._pine("tmp_pine", bs.SCATTER["pines"]["height"], np.random.default_rng(seed + 11), c, seed)
        hi = join_objects(tmp, "pines_0_hi", c, {"trunk": 0, "foliage": 1})
        lo = pine_lo("pines_1_lo", c, bs.SCATTER["pines"]["height"])
        for ob in (hi, lo):
            link_material(ob, trunk, foliage)
        libs["pines"] = c
    if "grass" in kinds:
        c = bpy.data.collections.new("bench_lib_grass")
        gm = tint_material("bench_grass", "#3b4f1c", "#7a7a32", 0.7)
        hi = grass_mesh("grass_0_hi", c, 7, 4, seed + 21)
        lo = grass_mesh("grass_1_lo", c, 3, 1, seed + 22)
        for ob in (hi, lo):
            link_material(ob, gm)
        libs["grass"] = c
    if "stones" in kinds:
        c = bpy.data.collections.new("bench_lib_stones")
        sm = tint_material("bench_stone", "#5f5a52", "#8a8378", 0.8)
        hi = presets.rocks("stones_0_hi", {"count": 1, "size": 1.0}, seed + 31, c)[0]
        hi.name = "stones_0_hi"
        v, f = presets._ico(0.8, 1)
        lo = mesh_from_arrays("stones_1_lo", [(x, y * 0.85, z * 0.6 + 0.3) for x, y, z in v], f, c)
        for ob in (hi, lo):
            link_material(ob, sm)
        libs["stones"] = c
    return libs


def scatter_group(kind, lib, cam, lod):
    """GN: Instance on Points of the library collection (pick hi/lo by camera distance), rot_z / scale per point.
    The LOD uses the camera's Object Info + one DISTANCE node (lodpath.find_camera_lod), frozen later along the path."""
    ng = bpy.data.node_groups.new(f"bench_scatter_{kind}", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    N, L = ng.nodes, ng.links
    gi, go = N.new("NodeGroupInput"), N.new("NodeGroupOutput")
    ci = N.new("GeometryNodeCollectionInfo")
    ci.inputs["Collection"].default_value = lib
    ci.inputs["Separate Children"].default_value = True
    ci.inputs["Reset Children"].default_value = True
    iop = N.new("GeometryNodeInstanceOnPoints")
    L.new(gi.outputs[0], iop.inputs["Points"])
    L.new(ci.outputs[0], iop.inputs["Instance"])
    iop.inputs["Pick Instance"].default_value = True
    if lod != "off":
        oi = N.new("GeometryNodeObjectInfo")
        oi.inputs["Object"].default_value = cam
        pos = N.new("GeometryNodeInputPosition")
        dist = N.new("ShaderNodeVectorMath")
        dist.operation = "DISTANCE"
        L.new(pos.outputs[0], dist.inputs[0])
        L.new(oi.outputs["Location"], dist.inputs[1])
        gt = N.new("ShaderNodeMath")
        gt.operation = "GREATER_THAN"
        gt.inputs[1].default_value = bs.SCATTER[kind]["lod_m"]
        L.new(dist.outputs["Value"], gt.inputs[0])
        L.new(gt.outputs[0], iop.inputs["Instance Index"])
    rz = N.new("GeometryNodeInputNamedAttribute")
    rz.data_type = "FLOAT"
    rz.inputs["Name"].default_value = "rot_z"
    comb = N.new("ShaderNodeCombineXYZ")
    L.new(rz.outputs["Attribute"], comb.inputs["Z"])
    e2r = N.new("FunctionNodeEulerToRotation")
    L.new(comb.outputs[0], e2r.inputs[0])
    L.new(e2r.outputs[0], iop.inputs["Rotation"])
    sc_ = N.new("GeometryNodeInputNamedAttribute")
    sc_.data_type = "FLOAT"
    sc_.inputs["Name"].default_value = "scale"
    L.new(sc_.outputs["Attribute"], iop.inputs["Scale"])
    L.new(iop.outputs[0], go.inputs[0])
    return ng


def build_scatter(kind, pts, lib, cam, lod, coll):
    n = len(pts["pos"])
    me = bpy.data.meshes.new(f"bench_{kind}_points")
    me.vertices.add(n)
    me.vertices.foreach_set("co", np.asarray(pts["pos"], dtype=np.float32).ravel())
    for key in ("rot_z", "scale", "tint_rand"):
        at = me.attributes.new(key, "FLOAT", "POINT")
        at.data.foreach_set("value", np.asarray(pts[key], dtype=np.float32))
    me.update()
    ob = bpy.data.objects.new(f"bench_{kind}", me)
    coll.objects.link(ob)
    md = ob.modifiers.new("scatter", "NODES")
    md.node_group = scatter_group(kind, lib, cam, lod)
    return ob


# ------------------------------------------------------------------ creature: serpent rig + action + hair
def tube_uv(me, seg, rings):
    """UVs of a rigs/build.tube mesh (ring-major, `seg` vertices a ring): u along the body, v around it, the seam
    face closed at v = 1, the two caps as small islands outside 0..1 (hair attaches by UV)."""
    uv = me.uv_layers.new(name="UVMap")
    data = []
    for p in me.polygons:
        vs = list(p.vertices)
        if len(vs) == seg:                              # a cap
            end = (vs[0] // seg) > 0
            for vi in vs:
                a = 2 * math.pi * (vi % seg) / seg
                data += [(1.2 if end else -0.2) + 0.08 * math.cos(a), 0.5 + 0.08 * math.sin(a)]
            continue
        ks = [vi % seg for vi in vs]
        wrap = (seg - 1) in ks and 0 in ks
        for vi in vs:
            k = vi % seg
            data += [(vi // seg) / float(rings - 1), (1.0 if (wrap and k == 0) else k / float(seg))]
    uv.data.foreach_set("uv", data)


def append_hair_groups():
    path = datafile("assets", "nodes", "procedural_hair_node_assets.blend")
    if not path:
        return {}
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        dst.node_groups = [n for n in src.node_groups if n in HAIR_ASSETS]
    return {ng.name: ng for ng in dst.node_groups if ng is not None}


def set_inputs(md, values):
    """Modifier inputs by their interface names."""
    ng = md.node_group
    for item in ng.interface.items_tree:
        if getattr(item, "in_out", None) == "INPUT" and item.name in values:
            props = getattr(md, "properties", None)          # Blender 5.3: modifier.properties.inputs.<id>.value
            if props is not None and hasattr(props.inputs, item.identifier):
                getattr(props.inputs, item.identifier).value = values[item.name]
            else:                                            # older Blender: ID properties on the modifier
                md[item.identifier] = values[item.name]


def build_hair(cfg, body, coll, groups):
    gen = groups.get("Generate Hair Curves")
    if gen is None:
        say("hair: Blender's procedural hair node assets not found: no hair")
        return None
    hm = bpy.data.materials.new("bench_hair")
    hm.use_nodes = True
    nt = hm.node_tree
    nt.nodes.clear()                                 # (removing single nodes invalidates kept node references)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    hb = nt.nodes.new("ShaderNodeBsdfHairPrincipled")
    for k, v in (("Melanin", 0.75), ("Roughness", 0.35), ("Radial Roughness", 0.4)):
        if k in hb.inputs:
            hb.inputs[k].default_value = v
    nt.links.new(hb.outputs[0], out.inputs["Surface"])
    out.target = "CYCLES"                            # EEVEE renders the hair BSDF black: a Principled twin for it
    oe = nt.nodes.new("ShaderNodeOutputMaterial")
    oe.target = "EEVEE"
    pb = nt.nodes.new("ShaderNodeBsdfPrincipled")
    # #184: the twin's colour is what the Cycles hair *looks like* (melanin 0.75 lit through the strands: a warm
    # mid brown, subject mean sRGB ~(55, 43, 31) at frame 104), not the pigment: EEVEE has no scattering between
    # strands and shadows them hard, #4a3221 came out near black. Measured on M, frames 60/104, subject SSIM vs
    # Cycles: 0.41/0.58 -> 0.47/0.67; translucent mixes turn orange. The gate (0.80) is not reached by colour alone.
    pb.inputs["Base Color"].default_value = (*rgb("#94663f"), 1.0)
    pb.inputs["Roughness"].default_value = 0.65
    nt.links.new(pb.outputs[0], oe.inputs["Surface"])
    data = bpy.data.hair_curves.new("bench_hair")
    data.surface = body
    data.surface_uv_map = "UVMap"
    data.materials.append(hm)
    ob = bpy.data.objects.new("bench_hair", data)
    coll.objects.link(ob)
    ob.parent = body
    md = ob.modifiers.new("Generate Hair Curves", "NODES")
    md.node_group = gen
    set_inputs(md, {"Hair Length": 0.12, "Hair Material": hm, "Control Points": 8,
                    "Density": float(cfg["hair_density"]), "Seed": int(cfg["seed"])})
    dn = bpy.data.node_groups.new("bench_hair_deform", "GeometryNodeTree")   # follow the skinned body
    dn.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    dn.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi, go = dn.nodes.new("NodeGroupInput"), dn.nodes.new("NodeGroupOutput")
    dc = dn.nodes.new("GeometryNodeDeformCurvesOnSurface")
    dn.links.new(gi.outputs[0], dc.inputs[0])
    dn.links.new(dc.outputs[0], go.inputs[0])
    ob.modifiers.new("Deform Curves on Surface", "NODES").node_group = dn
    fz = groups.get("Frizz Hair Curves")
    if fz is not None:
        m2 = ob.modifiers.new("Frizz Hair Curves", "NODES")
        m2.node_group = fz
        set_inputs(m2, {"Distance": 0.006, "Seed": int(cfg["seed"])})
    prof = groups.get("Set Hair Curve Profile")
    if prof is not None:
        m3 = ob.modifiers.new("Set Hair Curve Profile", "NODES")
        m3.node_group = prof
        set_inputs(m3, {"Radius": 0.0035})
    return ob


def build_creature(cfg, coll, ground_z, hair_on):
    if RIGS not in sys.path:
        sys.path.insert(0, RIGS)
    import serpent                                   # noqa: E402  (rigs/: serpent.py, build.py, core.py)
    import build as rigbuild                         # noqa: E402
    rig = serpent.build(coll)
    arm, body = rig["arm"], rig["meshes"][0]
    names = rig["bones"]
    n = len(names)
    cx, cy = bs.creature_anchor()
    s = bs.CREATURE["scale"]
    arm.scale = (s, s, s)
    arm.location = (cx, cy, ground_z)
    period = bs.CREATURE["period_s"]
    frames = list(range(1, bs.TIMELINE + 1))

    def pose(f):
        t = (f - 1) / float(bs.FPS)
        lat = rigbuild.core.wave_angles(n, t, amp_deg=20.0, wavelength_bones=12.0, period_s=period, envelope=(0.4, 1.0))
        ver = rigbuild.core.wave_angles(n, t, amp_deg=4.0, wavelength_bones=16.0, period_s=period,
                                        envelope=(0.2, 0.6), phase=1.1)
        return {nm: {"rot": (math.radians(ver[i]), 0.0, math.radians(lat[i]))} for i, nm in enumerate(names)}
    act = rigbuild.bake(arm, "bench_undulate", frames, pose, label_vi="Uốn mình (bench-v2)", fps=bs.FPS, store=False)
    for f, dy in ((1, 0.0), (bs.TIMELINE, -bs.CREATURE["glide_m"])):
        arm.location = (cx, cy + dy, ground_z)
        arm.keyframe_insert("location", frame=f)
    for fc in rigbuild.action_fcurves(act):
        if fc.data_path == "location":
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"
    m, nt, bsdf = material("bench_creature", "#1f3a36", 0.45)
    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.inputs["Scale"].default_value = 60.0
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.35
    nt.links.new(vor.outputs["Distance"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    link_material(body, m)
    me = body.data                                   # hair grows along the normals: they must point outward
    out = sum((p.center - mathutils.Vector((0.0, p.center.y, serpent.RADIUS))).dot(p.normal) for p in me.polygons)
    if out < 0:
        me.flip_normals()
        me.update()
    tube_uv(body.data, 12, serpent.N_BONES * 4 + 1)
    body.add_rest_position_attribute = True
    hair = build_hair(cfg, body, coll, append_hair_groups()) if hair_on else None
    head = arm.matrix_world @ mathutils.Vector((0.0, -serpent.LENGTH / 2.0, serpent.RADIUS))
    return {"arm": arm, "body": body, "hair": hair, "action": act, "head": tuple(head), "bones": n}


# ------------------------------------------------------------------ lights, FX, card, camera
def track(ob, target):
    d = mathutils.Vector(target) - ob.location
    ob.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def add_light(name, kind, coll, energy, color, loc, target=None, direction=None, group=None, **kw):
    ld = bpy.data.lights.new(name, kind)
    ld.energy = energy
    ld.color = rgb(color)
    for k, v in kw.items():
        setattr(ld, k, v)
    ob = bpy.data.objects.new(name, ld)
    coll.objects.link(ob)
    ob.location = loc
    if target is not None:
        track(ob, target)
    elif direction is not None:
        ob.rotation_euler = mathutils.Vector(direction).to_track_quat("-Z", "Y").to_euler()
    if group:
        ob.lightgroup = group
    return ob


def sun_dir(elev, azim):
    """Direction the light travels for a sun at elevation/azimuth (azimuth from +Y toward +X)."""
    e, a = math.radians(elev), math.radians(azim)
    return (-math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), -math.sin(e))


def build_camera(sc, cfg, coll):
    cd = bpy.data.cameras.new("bench_camera")
    cd.sensor_width = 36.0
    cd.clip_start, cd.clip_end = 0.1, 6000.0
    cam = bpy.data.objects.new("bench_camera", cd)
    coll.objects.link(cam)
    sc.camera = cam
    cd.dof.use_dof = cfg["components"]["dof"]
    cd.dof.aperture_fstop = bs.CAMERA["fstop"]
    last = min(cfg["frames"] + 1, bs.TIMELINE)        # one key past the end: motion blur of the last frame
    prev = None
    keys = bs.camera_keys(cfg, range(1, last + 1))
    for k in keys:
        f = k["frame"]
        cam.location = k["pos"]
        q = (mathutils.Vector(k["target"]) - mathutils.Vector(k["pos"])).to_track_quat("-Z", "Y")
        eul = q.to_euler("XYZ", prev) if prev is not None else q.to_euler("XYZ")
        cam.rotation_euler = prev = eul
        cd.lens = k["lens"]
        cd.dof.focus_distance = k["focus"]
        cam.keyframe_insert("location", frame=f)
        cam.keyframe_insert("rotation_euler", frame=f)
        cd.keyframe_insert("lens", frame=f)
        cd.dof.keyframe_insert("focus_distance", frame=f)
    return cam, keys


def lightgroups(sc, names):
    vl = sc.view_layers[0]
    made = []
    for nm in names:
        try:
            if nm not in [g.name for g in vl.lightgroups]:
                vl.lightgroups.add(name=nm)
            made.append(nm)
        except (AttributeError, TypeError, RuntimeError) as e:
            say(f"light group {nm}: not supported ({type(e).__name__})")
    return made


# ------------------------------------------------------------------ manifest
def _h(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(p if isinstance(p, bytes) else str(p).encode())
    return h.hexdigest()[:16]


def object_digest(ob):
    m = [round(x, 4) for row in ob.matrix_world for x in row]
    parts = [ob.name, ob.type, m]
    if ob.type == "MESH":
        me = ob.data
        co = np.zeros(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        parts.append(terrain.digest([co]))
        parts.append(len(me.polygons))
        for at in sorted(a.name for a in me.attributes if a.data_type == "FLOAT" and a.domain == "POINT"):
            vals = np.zeros(len(me.vertices), dtype=np.float32)
            me.attributes[at].data.foreach_get("value", vals)
            parts.append(at + terrain.digest([vals]))
    ad = getattr(ob, "animation_data", None)
    if ad and ad.action:
        for fc in lodpath.action_fcurves(ad.action):
            parts.append(fc.data_path + str(fc.array_index) +
                         str([round(v, 5) for kp in fc.keyframe_points for v in kp.co]))
    return _h(*parts)


def manifest(sc, cfg, info, t0):
    objs = sorted(sc.objects, key=lambda o: o.name)
    lib_objs = sorted((o for c in bpy.data.collections if c.name.startswith("bench_lib_") for o in c.objects),
                      key=lambda o: o.name)
    per = {o.name: object_digest(o) for o in objs + lib_objs}
    dg = bpy.context.evaluated_depsgraph_get()
    sc.frame_set(1)
    dg = bpy.context.evaluated_depsgraph_get()
    inst = {}
    for oi in dg.object_instances:
        if oi.is_instance and oi.parent is not None:
            inst[oi.parent.original.name] = inst.get(oi.parent.original.name, 0) + 1
    hair_curves = 0
    hob = sc.objects.get("bench_hair")
    if hob is not None:
        ev = hob.evaluated_get(dg)
        hair_curves = len(getattr(ev.data, "curves", []))
    return {
        "tool": "tools/blender/bench/scene_bpy.py", "name": bs.NAME, "version": bs.VERSION,
        "config": cfg, "config_fingerprint": bs.fingerprint(cfg), "blender": bpy.app.version_string,
        "digest": _h(*(f"{k}:{v}" for k, v in sorted(per.items()))), "objects": per,
        "instances_evaluated": inst, "instances_total": sum(inst.values()), "hair_curves": hair_curves,
        "build_seconds": round(time.perf_counter() - t0, 2), **info,
    }


# ------------------------------------------------------------------ main
def main():
    a = parse(sys.argv)
    t0 = time.perf_counter()
    with open(a.config, encoding="utf-8") as f:
        cfg = json.load(f)
    comp = cfg["components"]
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    for coll in list(bpy.data.collections):
        bpy.data.collections.remove(coll)
    sc = bpy.context.scene
    sc.name = bs.NAME
    sc.render.fps, sc.render.fps_base = bs.FPS, 1.0
    sc.frame_start, sc.frame_end = 1, cfg["frames"]
    sc.render.resolution_x, sc.render.resolution_y = cfg["size"]
    sc.render.resolution_percentage = 100
    info = {}
    info["world"] = build_world(sc, cfg)
    env = new_coll("bench_env", sc)
    fx = new_coll("bench_fx", sc)
    cam_coll = new_coll("bench_camera", sc)
    g = terrain.grid(cfg)
    if comp["terrain"]:
        build_terrain(g, env)
    if comp["mountains"]:
        build_mountains(cfg, env)
    if comp["water"]:
        build_water(env)
    cx, cy = bs.creature_anchor()
    gz = float(terrain.sample_grid(g, np.array([cx]), np.array([cy]))[0])
    if comp["rocks"]:
        build_rocks(cfg, env, (cx + 4.0, cy + 6.0, gz - 0.3))
    say(f"environment built ({time.perf_counter() - t0:.1f} s)")

    cam, keys = build_camera(sc, cfg, cam_coll)
    kinds = [k for k in ("pines", "grass", "stones") if cfg["counts"][k] > 0]
    libs = build_library(cfg, kinds)
    scatter_coll = new_coll("bench_scatter", sc)
    counts = {}
    for k in kinds:
        pts = terrain.scatter(cfg, k, g)
        build_scatter(k, pts, libs[k], cam, cfg["lod"], scatter_coll)
        counts[k] = len(pts["pos"])
    lod = {"mode": cfg["lod"], "hosts": [], "path_points": 0}
    if cfg["lod"] == "path" and kinds:
        pts = lodpath.densify([k["pos"] for k in keys[:cfg["frames"]]], 2)
        lp = lodpath.make_path_object(sc, pts)
        for k in kinds:
            ng = bpy.data.node_groups[f"bench_scatter_{k}"]
            if lodpath.add_path_lod(ng, lp):
                lod["hosts"].append(f"bench_{k}")
        lod["path_points"] = len(pts)
    info["scatter"] = counts
    info["lod"] = lod
    say(f"scatter built: {sum(counts.values())} points {counts} ({time.perf_counter() - t0:.1f} s)")

    crea = None
    if comp["creature"]:
        cc = new_coll("bench_creature", sc)
        crea = build_creature(cfg, cc, gz, comp["hair"])
        info["creature"] = {"rig": "rigs/serpent.py", "bones": crea["bones"], "action": crea["action"].name,
                            "hair": crea["hair"] is not None}
    head = crea["head"] if crea else (cx, cy - 6.0, gz + 1.0)
    centre = (cx, cy, gz + 1.0)

    lights = new_coll("bench_lights", sc)
    groups = []
    if comp["sun"]:
        add_light("bench_sun", "SUN", lights, 4.0, "#ffeedd", (0, 0, 50), direction=sun_dir(22.0, -60.0),
                  group="sun", angle=math.radians(1.5))
        groups.append("sun")
    if comp["fill"]:
        fl = add_light("bench_fill", "SUN", lights, 0.6, "#b8ccff", (0, 0, 50), direction=sun_dir(30.0, 150.0),
                       group="fill", angle=math.radians(20.0))
        fl.data.use_shadow = False
        groups.append("fill")
    if comp["rim"]:
        add_light("bench_rim", "AREA", lights, 8000.0, "#ffd9b0", (cx + 2.0, cy + 10.0, gz + 6.0), target=centre,
                  group="rim", size=4.0).visible_glossy = False      # no bright square mirrored in the river
        groups.append("rim")
    if comp["emissive"]:
        bm = bmesh.new()
        bmesh.ops.create_icosphere(bm, subdivisions=3, radius=0.35)
        me = bpy.data.meshes.new("bench_orb")
        bm.to_mesh(me)
        bm.free()
        orb = bpy.data.objects.new("bench_orb", me)
        fx.objects.link(orb)
        orb.location = (head[0] - 1.0, head[1] - 1.5, head[2] + 2.2)
        link_material(orb, emission_material("bench_orb", "#ff8c33", 30.0))
        orb.lightgroup = "fx"
        groups.append("fx")
    if comp["card"]:
        cy_ = bs.CARD["y"]
        cxx = bs.river_x(cy_) + bs.CARD["offset"]
        cz = float(terrain.sample_grid(g, np.array([cxx]), np.array([cy_]))[0])
        w, h = bs.CARD["size"]
        card = mesh_from_arrays("bench_card", [(-w / 2, 0, 0), (w / 2, 0, 0), (w / 2, 0, h), (-w / 2, 0, h)],
                                [(0, 1, 2, 3)], fx)
        uv = card.data.uv_layers.new(name="UVMap")
        uv.data.foreach_set("uv", [0, 0, 1, 0, 1, 1, 0, 1])
        card.location = (cxx, cy_, cz - 0.1)
        card.rotation_euler = (0.0, 0.0, math.radians(-15.0))
        link_material(card, card_material())
    sc.world.lightgroup = "sky"
    info["lightgroups"] = lightgroups(sc, groups + ["sky"])

    if cfg["mist"] in ("final", "cheap"):
        settings = dict(mist.DEFAULTS, recipe=cfg["mist"], density=0.0007, height=140.0)
        mist.build_volume(sc, settings, ([-1300.0, -200.0, -20.0], [1300.0, 1900.0, 520.0]))
        info["mist"] = {"volume": cfg["mist"], "density": settings["density"], "height": settings["height"]}
    elif cfg["mist"] == "compositor":
        info["mist"] = mist.compositor_mist(sc, depth=1800.0, strength=0.55)
    else:
        info["mist"] = None

    r, cy_s = sc.render, sc.cycles
    r.engine = "CYCLES"
    cy_s.samples = int(cfg["samples"])
    cy_s.use_adaptive_sampling = True
    cy_s.adaptive_threshold = 0.02
    cy_s.use_denoising = True
    cy_s.denoiser = "OPENIMAGEDENOISE"
    cy_s.seed = int(cfg["seed"])
    r.use_motion_blur = bool(comp["motion_blur"])
    r.motion_blur_shutter = bs.CAMERA["shutter"]
    r.use_persistent_data = True
    r.film_transparent = False
    try:
        sc.view_settings.view_transform = "AgX"
        sc.view_settings.look = "AgX - Medium High Contrast"
    except TypeError:
        pass
    im = r.image_settings
    im.file_format, im.color_mode, im.color_depth = "PNG", "RGB", "8"
    sc["film_bench"] = json.dumps(cfg, sort_keys=True)
    sc.frame_set(1)
    say(f"scene built: {cfg['size'][0]}x{cfg['size'][1]} {cfg['frames']} frames, "
        f"{time.perf_counter() - t0:.1f} s")
    data = manifest(sc, cfg, info, t0)
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=True)
    with open(out, "rb") as fh:
        data["blend_sha256"] = hashlib.sha256(fh.read()).hexdigest()
    data["blend_bytes"] = os.path.getsize(out)
    with open(a.manifest, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    say(f"saved {os.path.basename(out)}: {data['instances_total']} instances evaluated, hair {data['hair_curves']} "
        f"curves, digest {data['digest']} ({data['build_seconds']} s)")


if __name__ == "__main__":
    main()
