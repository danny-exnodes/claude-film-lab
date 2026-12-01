"""Cheap volumetric mist + compositor mist (issue #110).

A large volume box (90 km x 600 m, Principled Volume + noise) took ~68 % of a Cycles frame (12.9 -> 4.1 s without it);
volume_step_rate alone changed nothing. Measured on one frame, Cycles 1080p 28 spp (COST_TABLE): the cheap recipe
(DISTANCE sampling, no noise, box fitted to what the camera sees, step rate 4 / 128 steps) gave 8.3 s at SSIM 0.986.
DISTANCE together with noise is refused: without MIS a noisy volume took 232 s/frame.

Recipes: `cheap` (default for fast presets) and `final` (MIS, noise, step 1 / 1024). Compositor mist (Mist pass mixed
over the image) is the cheapest option but changes the look: only after `blender.py bench` compared its SSIM.

Pure part (stdlib): RECIPES, check_recipe(), frustum_box(), path_box(), box_volume(), spec_mist() (the
shot3d.json value world.mist_volume is validated by spec.py).
bpy part: build_volume(), find_mist(), describe(), cheapen(), hide(), viewport_bounds(), compositor_mist(), apply().
"""
import math

RECIPES = {
    "cheap": {"sampling": "DISTANCE", "noise": False, "step_rate": 4.0, "max_steps": 128},
    "final": {"sampling": "MULTIPLE_IMPORTANCE", "noise": True, "step_rate": 1.0, "max_steps": 1024},
}
MODES = ("keep", "cheap", "final", "compositor", "hide")
DEFAULTS = {"recipe": "cheap", "density": 0.0008, "height": 150.0, "color": "#c8d2dc", "far": 20000.0}
KEYS = set(DEFAULTS)
NAME = "film_mist"
PROP = "film_mist"
NAME_HINTS = ("mist", "fog", "suong", "haze")
# The ablation of issue #110 (one frame, Cycles 1080p 28 spp, RTX 5070 Ti): (variant, s/frame, SSIM vs original)
COST_TABLE = (
    ("original 90 km box, MIS + noise", 12.9, 1.0),
    ("box 90 -> 20 km", 11.6, 0.994),
    ("cheap: DISTANCE + 20 km box + no noise + step 4/128", 8.3, 0.986),
    ("DISTANCE + no noise + step 2/256", 8.5, 0.987),
    ("constant density (no marching)", 5.8, 0.938),
    ("DISTANCE with noise (no MIS)", 232.0, None),
    ("no mist", 4.1, None),
)


class MistError(ValueError):
    """A mist recipe that must not be used (blender.py: refused / Blender: error)."""


def check_recipe(recipe):
    """recipe dict -> itself; MistError for DISTANCE sampling together with noise (measured 232 s/frame)."""
    if recipe.get("sampling") == "DISTANCE" and recipe.get("noise"):
        raise MistError("mist: DISTANCE sampling with a noise texture is ~30x slower than MIS (232 s/frame "
                        "measured): drop the noise (recipe cheap) or use MULTIPLE_IMPORTANCE (recipe final)")
    return recipe


def spec_mist(value):
    """world.mist_volume of a shot3d.json ("cheap" | "final" | object) -> full settings dict."""
    if isinstance(value, str):
        return dict(DEFAULTS, recipe=value)
    return dict(DEFAULTS, **value)


def _add(a, b):
    return [a[i] + b[i] for i in range(3)]


def _mul(a, s):
    return [x * s for x in a]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def frustum_corners(pos, fwd, far, fov_h_deg, fov_v_deg, up=(0.0, 0.0, 1.0)):
    """The 4 far corners of a camera frustum (pos, unit forward, horizontal/vertical field of view)."""
    f = _norm(fwd)
    r = _cross(f, list(up))
    if math.sqrt(sum(x * x for x in r)) < 1e-6:
        r = [1.0, 0.0, 0.0]
    r = _norm(r)
    u = _cross(r, f)
    th, tv = math.tan(math.radians(fov_h_deg) / 2), math.tan(math.radians(fov_v_deg) / 2)
    c = _add(pos, _mul(f, far))
    return [_add(c, _add(_mul(r, sx * th * far), _mul(u, sy * tv * far))) for sx in (-1, 1) for sy in (-1, 1)]


def frustum_box(cams, far, fov_h_deg, fov_v_deg, z_lo=None, z_hi=None, margin=0.05):
    """Axis-aligned box [lo, hi] around every camera frustum of the path out to `far` metres, clipped to z_lo..z_hi,
    grown by `margin` of its size. cams: [{"pos": [x, y, z], "forward": [fx, fy, fz]}]."""
    pts = []
    for c in cams:
        pts.append(list(c["pos"]))
        pts += frustum_corners(c["pos"], c["forward"], far, fov_h_deg, fov_v_deg)
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    pad = [(hi[i] - lo[i]) * margin for i in range(3)]
    lo = [lo[i] - pad[i] for i in range(3)]
    hi = [hi[i] + pad[i] for i in range(3)]
    if z_lo is not None:
        lo[2] = max(lo[2], z_lo)
    if z_hi is not None:
        hi[2] = min(hi[2], z_hi)
    if hi[2] <= lo[2]:
        hi[2] = lo[2] + 1.0
    return lo, hi


def path_box(points, reach, z_lo=None, z_hi=None):
    """Fallback without orientations: the points' box grown by `reach` metres in x/y, clipped in z."""
    lo = [min(p[i] for p in points) for i in range(3)]
    hi = [max(p[i] for p in points) for i in range(3)]
    lo[0] -= reach
    lo[1] -= reach
    hi[0] += reach
    hi[1] += reach
    if z_lo is not None:
        lo[2] = min(lo[2], z_lo)
    if z_hi is not None:
        hi[2] = max(hi[2], z_hi)
    return lo, hi


def box_volume(box):
    lo, hi = box
    return max(0.0, hi[0] - lo[0]) * max(0.0, hi[1] - lo[1]) * max(0.0, hi[2] - lo[2])


def intersect(a, b):
    """Intersection of two boxes (x/y only; z of a kept). None when they do not overlap."""
    lo = [max(a[0][0], b[0][0]), max(a[0][1], b[0][1]), a[0][2]]
    hi = [min(a[1][0], b[1][0]), min(a[1][1], b[1][1]), a[1][2]]
    if hi[0] <= lo[0] or hi[1] <= lo[1]:
        return None
    return lo, hi


def hex_rgb(h):
    h = h.lstrip("#")
    srgb = [int(h[i:i + 2], 16) / 255.0 for i in range(0, 6, 2)]
    return [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in srgb]


# ------------------------------------------------------------------ inside Blender
def _bpy():
    import bpy
    return bpy


def _volume_only(mat):
    nt = mat.node_tree if mat else None
    if nt is None:
        return False
    outs = [n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    return any(o.inputs["Volume"].is_linked for o in outs) and not any(o.inputs["Surface"].is_linked for o in outs)


def find_mist(scene):
    """Mist volumes of the scene: objects with the custom property film_mist, else objects named mist*/fog*/suong*/
    haze* whose material renders only a volume."""
    tagged = [o for o in scene.objects if o.get(PROP)]
    if tagged:
        return tagged
    out = []
    for o in scene.objects:
        if o.type == "MESH" and o.name.lower().startswith(NAME_HINTS):
            if any(_volume_only(s.material) for s in o.material_slots if s.material):
                out.append(o)
    return out


def _mats(ob):
    return [s.material for s in ob.material_slots if s.material and s.material.node_tree]


def world_box(ob):
    import mathutils
    pts = [ob.matrix_world @ mathutils.Vector(c) for c in ob.bound_box]
    return [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]


def describe(ob):
    mats = _mats(ob)
    noise = sum(1 for m in mats for n in m.node_tree.nodes if n.bl_idname.startswith("ShaderNodeTex"))
    sampling = sorted({getattr(getattr(m, "cycles", None), "volume_sampling", "?") for m in mats})
    lo, hi = world_box(ob)
    return {"name": ob.name, "sampling": sampling, "noise_nodes": noise, "display_type": ob.display_type,
            "size_m": [round(hi[i] - lo[i], 1) for i in range(3)], "box": [lo, hi]}


def findings(scene, path_box_=None):
    """inspect: ([warnings], [info]) about the scene's mist volumes."""
    warns, info = [], []
    for ob in find_mist(scene):
        d = describe(ob)
        if "DISTANCE" in d["sampling"] and d["noise_nodes"]:
            warns.append(f"mist {ob.name}: DISTANCE sampling with {d['noise_nodes']} texture node(s): ~30x slower "
                         "(232 s/frame measured); use --mist cheap (no noise) or MULTIPLE_IMPORTANCE")
        if ob.display_type not in ("BOUNDS", "WIRE"):
            info.append(f"mist {ob.name}: shown {ob.display_type.lower()} in the viewport (grey screen in the GUI): "
                        "display as bounds (blender.py gui --hide-mist does it per session)")
        if path_box_ is not None:
            vb, vp = box_volume(d["box"]), box_volume(path_box_)
            if vp > 0 and vb > 2.0 * vp:
                info.append(f"mist {ob.name}: box {d['size_m'][0]:.0f} x {d['size_m'][1]:.0f} m is {vb / vp:.1f}x "
                            "what the camera path sees: --mist cheap fits it to the path frustum")
    return warns, info


def _recipe_on(scene, mats, recipe):
    for m in mats:
        try:
            m.cycles.volume_sampling = recipe["sampling"]
        except (AttributeError, TypeError):
            pass
    for k, attr in (("step_rate", "volume_step_rate"), ("max_steps", "volume_max_steps")):
        try:
            setattr(scene.cycles, attr, recipe[k])
        except (AttributeError, TypeError):
            pass


def _noise_to_constant(nt, value=0.5):
    n = 0
    for node in list(nt.nodes):
        if node.bl_idname == "ShaderNodeTexNoise":
            outs = [l.to_socket for o in node.outputs for l in o.links]
            v = nt.nodes.new("ShaderNodeValue")
            v.outputs[0].default_value = value
            v.location = node.location
            for so in outs:
                nt.links.new(v.outputs[0], so)
            nt.nodes.remove(node)
            n += 1
    return n


def fit_to(ob, box):
    """Move/scale a box-shaped object so its world bounds become `box` (rotation reset)."""
    lo, hi = box
    ob.rotation_euler = (0.0, 0.0, 0.0)
    ob.scale = (1.0, 1.0, 1.0)
    ob.location = (0.0, 0.0, 0.0)
    _bpy().context.view_layer.update()
    blo, bhi = world_box(ob)
    sx = [(hi[i] - lo[i]) / max(bhi[i] - blo[i], 1e-9) for i in range(3)]
    ob.scale = sx
    _bpy().context.view_layer.update()
    blo, bhi = world_box(ob)
    ob.location = [(lo[i] + hi[i]) / 2 - (blo[i] + bhi[i]) / 2 for i in range(3)]


def cheapen(scene, objs, box=None):
    """The cheap recipe on existing mist volumes: noise -> constant, DISTANCE sampling, step 4 / 128, bounds display,
    box shrunk to `box` (x/y) when given. -> {"objects", "noise_removed", "shrunk": [...]}."""
    recipe = RECIPES["cheap"]
    out = {"recipe": "cheap", "objects": [], "noise_removed": 0, "shrunk": []}
    for ob in objs:
        mats = _mats(ob)
        for m in mats:
            out["noise_removed"] += _noise_to_constant(m.node_tree)
        _recipe_on(scene, mats, recipe)
        ob.display_type = "BOUNDS"
        if box is not None:
            cur = world_box(ob)
            new = intersect(cur, box)
            if new is not None and box_volume(new) < 0.98 * box_volume(cur):
                fit_to(ob, new)
                out["shrunk"].append({"object": ob.name, "from_m": [round(cur[1][i] - cur[0][i]) for i in range(3)],
                                      "to_m": [round(new[1][i] - new[0][i]) for i in range(3)]})
        out["objects"].append(ob.name)
    return out


def hide(objs):
    for ob in objs:
        ob.hide_render = True
        ob.hide_viewport = True
    return {"hidden": [o.name for o in objs]}


def viewport_bounds(objs):
    for ob in objs:
        ob.display_type = "BOUNDS"
        try:
            ob.hide_set(True)
        except RuntimeError:            # not in the view layer
            pass
    return [o.name for o in objs]


def build_volume(scene, settings, box):
    """A box volume `film_mist` over `box` with Principled Volume density = density x exp(-z / height) (noise only in
    `final`), the recipe's sampling and steps, bounds display. -> the object."""
    bpy = _bpy()
    recipe = check_recipe(dict(RECIPES[settings["recipe"]]))
    me = bpy.data.meshes.new(NAME)
    v = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
    me.from_pydata(v, [], [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    ob = bpy.data.objects.new(NAME, me)
    scene.collection.objects.link(ob)
    ob[PROP] = True
    lo, hi = box
    ob.location = [(lo[i] + hi[i]) / 2 for i in range(3)]
    ob.scale = [hi[i] - lo[i] for i in range(3)]
    ob.display_type = "BOUNDS"
    mat = bpy.data.materials.new(NAME)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    pv = nt.nodes.new("ShaderNodeVolumePrincipled")
    pv.inputs["Color"].default_value = (*hex_rgb(settings["color"]), 1.0)
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sep.inputs[0])
    m1 = nt.nodes.new("ShaderNodeMath")
    m1.operation = "DIVIDE"
    nt.links.new(sep.outputs["Z"], m1.inputs[0])
    m1.inputs[1].default_value = -float(settings["height"])
    ex = nt.nodes.new("ShaderNodeMath")
    ex.operation = "EXPONENT"
    nt.links.new(m1.outputs[0], ex.inputs[0])
    dens = nt.nodes.new("ShaderNodeMath")
    dens.operation = "MULTIPLY"
    nt.links.new(ex.outputs[0], dens.inputs[0])
    dens.inputs[1].default_value = float(settings["density"])
    last = dens.outputs[0]
    if recipe["noise"]:
        nz = nt.nodes.new("ShaderNodeTexNoise")
        nz.inputs["Scale"].default_value = 0.0004
        nz.inputs["Detail"].default_value = 2.0
        nt.links.new(geo.outputs["Position"], nz.inputs["Vector"])
        mn = nt.nodes.new("ShaderNodeMath")
        mn.operation = "MULTIPLY"
        nt.links.new(last, mn.inputs[0])
        nt.links.new(nz.outputs["Fac"], mn.inputs[1])
        last = mn.outputs[0]
    nt.links.new(last, pv.inputs["Density"])
    nt.links.new(pv.outputs["Volume"], out.inputs["Volume"])
    me.materials.append(mat)
    _recipe_on(scene, [mat], recipe)
    return ob


def socket(sockets, identifier, index):
    """A Mix node socket by identifier (A_Color / B_Color / Result_Color; 5.3: inputs 6/7, output 2, checked
    2026-12-01), the index only when this Blender has no such identifier."""
    for s in sockets:
        if getattr(s, "identifier", None) == identifier:
            return s
    return sockets[index]


def compositor_mist(scene, color="#c8d2dc", start=50.0, depth=8000.0, strength=0.6, hide_volumes=True):
    """Mist pass mixed over the image after Render Layers (creates the compositor group when the scene has none);
    the volume mist is hidden. -> {"start", "depth", "strength", "hidden": [...]}."""
    bpy = _bpy()
    vl = scene.view_layers[0]
    vl.use_pass_mist = True
    if scene.world:
        ms = scene.world.mist_settings
        ms.start, ms.depth, ms.falloff = float(start), float(depth), "QUADRATIC"
    scene.render.use_compositing = True
    ng = getattr(scene, "compositing_node_group", None)
    if ng is None:
        ng = bpy.data.node_groups.new("film_comp_mist", "CompositorNodeTree")
        ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        scene.compositing_node_group = ng
    rl = next((n for n in ng.nodes if n.bl_idname == "CompositorNodeRLayers"), None) or \
        ng.nodes.new("CompositorNodeRLayers")
    go = next((n for n in ng.nodes if n.bl_idname == "NodeGroupOutput"), None) or ng.nodes.new("NodeGroupOutput")
    src = go.inputs[0].links[0].from_socket if go.inputs[0].is_linked else rl.outputs["Image"]
    fac = ng.nodes.new("ShaderNodeMath")
    fac.operation = "MULTIPLY"
    ng.links.new(rl.outputs["Mist"], fac.inputs[0])
    fac.inputs[1].default_value = float(strength)
    mix = ng.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.clamp_factor = True
    ng.links.new(fac.outputs[0], mix.inputs["Factor"])
    ng.links.new(src, socket(mix.inputs, "A_Color", 6))
    socket(mix.inputs, "B_Color", 7).default_value = (*hex_rgb(color), 1.0)
    ng.links.new(socket(mix.outputs, "Result_Color", 2), go.inputs[0])
    hidden = hide(find_mist(scene))["hidden"] if hide_volumes else []
    return {"start": start, "depth": depth, "strength": strength, "hidden": hidden}


def apply(scene, mode, box=None, color="#c8d2dc", far=None, say=print):
    """--mist / preset mist on the scene's existing volumes: keep | cheap | final | compositor | hide.
    -> render.json `mist` dict (None for keep)."""
    if mode in (None, "keep"):
        return None
    objs = find_mist(scene)
    if mode == "hide":
        r = hide(objs)
    elif mode == "cheap":
        r = cheapen(scene, objs, box)
    elif mode == "final":
        r = {"recipe": "final", "objects": [o.name for o in objs]}
        for ob in objs:
            mats = _mats(ob)
            _recipe_on(scene, mats, RECIPES["final"])
    elif mode == "compositor":
        r = compositor_mist(scene, color=color, depth=float(far or 8000.0))
    else:
        raise MistError(f"--mist {mode!r} is not one of {', '.join(MODES)}")
    r["mode"] = mode
    say(f"mist {mode}: {', '.join(r.get('objects') or r.get('hidden') or []) or 'no mist volume found'}")
    return r
