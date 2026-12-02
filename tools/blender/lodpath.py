"""Scatter LOD frozen along the whole flight path + stable per-instance random (issue #109).

Per-frame LOD by camera distance (game style) reorders the instances every frame: `Object Info > Random` of each
instance changes (leaf colours flicker), Cycles warns "Topology differs" (no motion blur, persistent data rebuilt).
Offline rule: instances are static within a shot. The LOD of each point is chosen ONCE from its distance to the nearest
camera position of the whole path (Geometry Proximity to a vertex-only mesh `film_lodpath`), and every random variation
is a stored attribute from a stable hash (`tint_rand`, also `scale_rand`, `hue_rand`) read in shaders by an Attribute
node of type Instancer, never by Object Info > Random.

Pure part (stdlib, any Python): load_path(file) for four formats, densify(), path_camera_matrix(), path_moves().
bpy part (inside Blender, bpy imported lazily): make_path_object(), find_camera_lod(), add_path_lod(),
add_stable_random(), instancer_attribute(), apply_scene(), sample_camera().
"""
import json
import math
import os
import sys

FORMATS = "keyframes ({\"keyframes\": [{f, x, y, z, yaw_deg, pitch_deg, roll_deg, lens_mm}]}), points " \
          "({\"points\": [[x, y, z], ...]}), samples ({\"fps\", \"samples\": [[t, x, y, z, yaw, pitch, fov_x], ...]}) " \
          "or a shot3d.json"
PATH_OBJECT = "film_lodpath"
SENSOR_W = 36.0


class PathError(ValueError):
    """A camera path file that cannot be read (blender.py: refused)."""


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _xyz(v, where):
    if not (isinstance(v, (list, tuple)) and len(v) == 3 and all(_num(x) for x in v)):
        raise PathError(f"{where}: must be [x, y, z] numbers")
    return [float(x) for x in v]


def fov_to_lens(fov_x_deg, sensor_w=SENSOR_W):
    return sensor_w / 2.0 / math.tan(math.radians(float(fov_x_deg)) / 2.0)


def load_path(path, spec_mod=None):
    """-> {"fps", "format", "points": [[x, y, z], ...], "cams": [{"pos", "yaw", "pitch", "roll", "lens"} or
    {"pos", "target", "lens", "roll"}]}. PathError on anything else."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        raise PathError(f"{path}: cannot read ({e.strerror or e})")
    except ValueError as e:
        raise PathError(f"{path}: not valid JSON ({e})")
    if not isinstance(data, dict):
        raise PathError(f"{path}: must be a JSON object ({FORMATS})")
    fps = data.get("fps", 24)
    if not (_num(fps) and fps > 0):
        raise PathError(f"{path}: fps must be a positive number")
    if "keyframes" in data:
        kf = data["keyframes"]
        if not (isinstance(kf, list) and kf):
            raise PathError(f"{path}: keyframes must be a non-empty list")
        pts, cams = [], []
        for i, k in enumerate(kf):
            if not isinstance(k, dict):
                raise PathError(f"{path}: keyframes[{i}] must be an object")
            p = _xyz([k.get("x"), k.get("y"), k.get("z")], f"{path}: keyframes[{i}] x/y/z")
            pts.append(p)
            cam = {"pos": p, "lens": float(k.get("lens_mm", 35.0))}
            if all(_num(k.get(n)) for n in ("yaw_deg", "pitch_deg")):
                cam.update(yaw=float(k["yaw_deg"]), pitch=float(k["pitch_deg"]), roll=float(k.get("roll_deg", 0.0)))
            cams.append(cam)
        return {"fps": float(fps), "format": "keyframes", "points": pts, "cams": cams}
    if "samples" in data:
        sm = data["samples"]
        if not (isinstance(sm, list) and sm):
            raise PathError(f"{path}: samples must be a non-empty list")
        pts, cams = [], []
        for i, s in enumerate(sm):
            if not (isinstance(s, (list, tuple)) and len(s) >= 7 and all(_num(x) for x in s[:7])):
                raise PathError(f"{path}: samples[{i}] must be [t, x, y, z, yaw_deg, pitch_deg, fov_x_deg]")
            p = [float(x) for x in s[1:4]]
            pts.append(p)
            cams.append({"pos": p, "yaw": float(s[4]), "pitch": float(s[5]), "roll": 0.0, "lens": fov_to_lens(s[6])})
        return {"fps": float(fps), "format": "samples", "points": pts, "cams": cams}
    if "points" in data:
        pl = data["points"]
        if not (isinstance(pl, list) and pl):
            raise PathError(f"{path}: points must be a non-empty list")
        pts = [_xyz(p, f"{path}: points[{i}]") for i, p in enumerate(pl)]
        return {"fps": float(fps), "format": "points", "points": pts, "cams": [{"pos": p} for p in pts]}
    if "camera" in data and "assets" in data and spec_mod is not None:
        d, errors = spec_mod.load(path)
        if errors:
            raise PathError(f"{path}: {len(errors)} shot3d error(s): {errors[0]}")
        shot = spec_mod.normalize(d)
        _, _, fps, n = spec_mod.timeline(shot, False)
        cams = []
        for f in range(1, n + 1):
            c = spec_mod.camera_at(shot, spec_mod.frame_time(f, fps), fps)
            cams.append({"pos": [float(x) for x in c["pos"]], "target": [float(x) for x in c["target"]],
                         "lens": float(c["lens"]), "roll": float(c["roll"])})
        return {"fps": float(fps), "format": "shot3d", "points": [c["pos"] for c in cams], "cams": cams}
    raise PathError(f"{path}: not a camera path ({FORMATS})")


def densify(points, sub=2):
    """Insert sub-1 points between neighbours (a sub-frame path for the proximity test)."""
    pts = [list(map(float, p)) for p in points]
    if sub <= 1 or len(pts) < 2:
        return pts
    out = []
    for a, b in zip(pts, pts[1:]):
        for j in range(sub):
            k = j / float(sub)
            out.append([a[i] + (b[i] - a[i]) * k for i in range(3)])
    out.append(pts[-1])
    return out


def path_moves(points, eps=1e-3):
    """True when the camera position changes by more than eps metres over the path (auto -> path LOD)."""
    if len(points) < 2:
        return False
    p0 = points[0]
    return any(math.dist(p0, p) > eps for p in points[1:])


def forward(yaw_deg, pitch_deg):
    """The flycam path convention: yaw from +Y toward +X (compass), pitch up from the horizon."""
    y, p = math.radians(yaw_deg), math.radians(pitch_deg)
    return [math.cos(p) * math.sin(y), math.cos(p) * math.cos(y), math.sin(p)]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def path_camera_matrix(yaw_deg, pitch_deg, roll_deg=0.0):
    """3x3 rotation (rows) of a Blender camera looking along forward(yaw, pitch), rolled by roll_deg: columns are the
    camera's right, up and -forward axes (Blender cameras look down -Z)."""
    f = forward(yaw_deg, pitch_deg)
    r0 = _norm(_cross(f, [0.0, 0.0, 1.0])) if abs(f[2]) < 0.9999 else [1.0, 0.0, 0.0]
    u0 = _cross(r0, f)
    rl = math.radians(roll_deg)
    r = [r0[i] * math.cos(rl) - u0[i] * math.sin(rl) for i in range(3)]
    u = [u0[i] * math.cos(rl) + r0[i] * math.sin(rl) for i in range(3)]
    return [[r[i], u[i], -f[i]] for i in range(3)]


def cam_forward(cam):
    """Unit forward vector of a cam entry (yaw/pitch or target), or None."""
    if "yaw" in cam:
        return forward(cam["yaw"], cam.get("pitch", 0.0))
    if "target" in cam:
        return _norm([cam["target"][i] - cam["pos"][i] for i in range(3)])
    return None


def resolve_mode(mode, moves, hosts):
    """--lod-mode auto|path|camera|off -> what is done: 'path' only when there is a camera-LOD host and (path asked
    or auto with a moving camera)."""
    if not hosts or mode in ("off", "camera"):
        return "none" if not hosts else mode
    if mode == "path" or (mode == "auto" and moves):
        return "path"
    return "camera"


# ------------------------------------------------------------------ inside Blender
def _bpy():
    import bpy
    return bpy


HERE = os.path.dirname(os.path.abspath(__file__))


def _motion_bpy():
    """tools/blender/motion_bpy.py, loaded once by path under the module key its other users share (scene.py,
    motion_probe.py, bpy_web_glb.py: film_blender_motion_bpy)."""
    key = "film_blender_motion_bpy"
    mod = sys.modules.get(key)
    if mod is None:
        import importlib.util
        sp = importlib.util.spec_from_file_location(key, os.path.join(HERE, "motion_bpy.py"))
        mod = importlib.util.module_from_spec(sp)
        sys.modules[key] = mod
        try:
            sp.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(key, None)
            raise
    return mod


def action_fcurves(action):
    """Every F-curve of an action: motion_bpy.action_fcurves, the lab's one reader of Blender 5 layered actions
    (layers > strips > channelbags) and of the legacy action.fcurves (#157; no private copy here)."""
    return _motion_bpy().action_fcurves(action)


def camera_animated(cam):
    """True when the camera (or its data) has location/rotation/lens keys, or a constraint/parent that may move it."""
    if cam is None:
        return False
    for idb in (cam, cam.data):
        ad = getattr(idb, "animation_data", None)
        if ad and ad.action and any(fc.data_path in ("location", "rotation_euler", "rotation_quaternion", "lens")
                                    for fc in action_fcurves(ad.action)):
            return True
    return bool(cam.constraints) or cam.parent is not None


def make_path_object(scene, points, name=PATH_OBJECT):
    """A hidden vertex-only mesh with one vertex per path point (replaces an existing one of the same name)."""
    bpy = _bpy()
    old = bpy.data.objects.get(name)
    if old is not None:
        bpy.data.objects.remove(old, do_unlink=True)
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(points))
    flat = [c for p in points for c in p]
    me.vertices.foreach_set("co", flat)
    me.update()
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    ob.hide_render = True
    ob.hide_viewport = True
    return ob


def gn_hosts(scene=None):
    """[(object, modifier, node_group)] of every geometry-nodes modifier on objects of the scene (or all objects)."""
    bpy = _bpy()
    objs = scene.objects if scene is not None else bpy.data.objects
    out = []
    for ob in objs:
        for md in getattr(ob, "modifiers", []):
            if md.type == "NODES" and md.node_group:
                out.append((ob, md, md.node_group))
    return out


def find_camera_lod(ng):
    """(camera Object Info nodes, the single Vector Math DISTANCE node) when the group picks LOD by distance to a
    camera object, else None. Nested groups are not searched (the host's own tree only)."""
    cams = [n for n in ng.nodes if n.bl_idname == "GeometryNodeObjectInfo"
            and getattr(n.inputs["Object"].default_value, "type", None) == "CAMERA"]
    dist = [n for n in ng.nodes if n.bl_idname == "ShaderNodeVectorMath" and n.operation == "DISTANCE"]
    if not cams or len(dist) != 1:
        return None
    return cams, dist[0]


def instancing(ng):
    return [n for n in ng.nodes if n.bl_idname == "GeometryNodeInstanceOnPoints"]


def add_path_lod(ng, lodpath_obj, scale=1.0):
    """Replace the camera DISTANCE of a camera-LOD group by Geometry Proximity to the path points. -> True if changed.
    scale multiplies the second input of plain Math nodes (the LOD thresholds), 1.0 = unchanged."""
    found = find_camera_lod(ng)
    if not found:
        return False
    cams, dist = found
    outs = [l.to_socket for l in dist.outputs["Value"].links]
    pi = ng.nodes.new("GeometryNodeObjectInfo")
    pi.name = "film_lodpath_info"
    # RELATIVE: the path points (world coordinates in an identity-transform object) are brought into the host's
    # space, where the scatter positions are. ORIGINAL left them in world space: a moved/scaled host (every asset
    # placed by scene.py with pos/scale) measured LOD distances from a shifted path (#122 review, checked in 5.3).
    pi.transform_space = "RELATIVE"
    pi.inputs["Object"].default_value = lodpath_obj
    if "As Instance" in pi.inputs:
        pi.inputs["As Instance"].default_value = False
    px = ng.nodes.new("GeometryNodeProximity")
    px.name = "film_lodpath_proximity"
    px.target_element = "POINTS"
    ng.links.new(pi.outputs["Geometry"], px.inputs[0])
    for so in outs:
        ng.links.new(px.outputs["Distance"], so)
    for n in cams:
        if not any(l.to_node not in (dist,) for o in n.outputs for l in o.links):
            ng.nodes.remove(n)
    ng.nodes.remove(dist)
    if scale != 1.0:
        for n in ng.nodes:
            if n.bl_idname == "ShaderNodeMath" and len(n.inputs) > 1 and not n.inputs[1].is_linked:
                n.inputs[1].default_value = n.inputs[1].default_value * scale
    return True


def _out(node, kind):
    """The first output socket of a node of the given socket type ('FLOAT', 'INT', 'VECTOR', ...)."""
    for s in node.outputs:
        if s.enabled and s.type == kind:
            return s
    return node.outputs[0]


def _in(node, name, kind=None):
    for s in node.inputs:
        if s.name == name and s.enabled and (kind is None or s.type == kind):
            return s
    raise KeyError(name)


def add_stable_random(ng, name="tint_rand", seed=0):
    """Before the Points input of every Instance on Points: Set ID = hash(quantised position) -> Random Value
    (FLOAT, by ID) -> Store Named Attribute (Point, FLOAT, `name`). The id also keeps instance identity (motion blur,
    persistent data) stable when points are added or removed. -> number of Instance on Points nodes changed."""
    n = 0
    for iop in instancing(ng):
        sock = iop.inputs["Points"]
        if not sock.is_linked:
            continue
        src = sock.links[0].from_socket
        prev = sock.links[0].from_node
        if prev.bl_idname == "GeometryNodeStoreNamedAttribute" and prev.inputs["Name"].default_value == name:
            continue
        pos = ng.nodes.new("GeometryNodeInputPosition")
        snap = ng.nodes.new("ShaderNodeVectorMath")
        snap.operation = "SNAP"
        snap.inputs[1].default_value = (0.001, 0.001, 0.001)
        ng.links.new(pos.outputs["Position"], snap.inputs[0])
        hv = ng.nodes.new("FunctionNodeHashValue")
        hv.data_type = "VECTOR"
        ng.links.new(snap.outputs["Vector"], _in(hv, "Value", "VECTOR"))
        _in(hv, "Seed").default_value = int(seed)
        sid = ng.nodes.new("GeometryNodeSetID")
        ng.links.new(src, sid.inputs["Geometry"])
        ng.links.new(hv.outputs["Hash"], sid.inputs["ID"])
        rid = ng.nodes.new("GeometryNodeInputID")
        rv = ng.nodes.new("FunctionNodeRandomValue")
        rv.data_type = "FLOAT"
        ng.links.new(rid.outputs["ID"], _in(rv, "ID"))
        _in(rv, "Seed").default_value = int(seed) + 7
        st = ng.nodes.new("GeometryNodeStoreNamedAttribute")
        st.data_type = "FLOAT"
        st.domain = "POINT"
        st.inputs["Name"].default_value = name
        ng.links.new(sid.outputs["Geometry"], st.inputs["Geometry"])
        ng.links.new(_out(rv, "VALUE"), _in(st, "Value", "VALUE"))
        ng.links.new(st.outputs["Geometry"], sock)
        for node in (pos, snap, hv, sid, rid, rv, st):
            node.label = f"film {name}"
        n += 1
    return n


def instancer_attribute(material, name="tint_rand"):
    """Every link from an Object Info node's Random output -> Attribute node (type Instancer, `name`).Fac.
    -> number of links replaced."""
    nt = material.node_tree if material else None
    if nt is None:
        return 0
    n = 0
    for node in list(nt.nodes):
        if node.bl_idname != "ShaderNodeObjectInfo":
            continue
        links = list(node.outputs["Random"].links)
        if not links:
            continue
        at = nt.nodes.new("ShaderNodeAttribute")
        at.attribute_type = "INSTANCER"
        at.attribute_name = name
        at.location = node.location
        for l in links:
            nt.links.new(at.outputs["Fac"], l.to_socket)
            n += 1
    return n


def random_users(material):
    """True when the material reads Object Info > Random."""
    nt = material.node_tree if material else None
    return bool(nt) and any(n.bl_idname == "ShaderNodeObjectInfo" and n.outputs["Random"].is_linked
                            for n in nt.nodes)


def instanced_objects(ng):
    """Objects a group instances: Object Info objects (not cameras) and Collection Info collections' objects."""
    out = []
    for n in ng.nodes:
        if n.bl_idname == "GeometryNodeObjectInfo":
            ob = n.inputs["Object"].default_value
            if ob is not None and ob.type != "CAMERA" and ob.name != PATH_OBJECT:
                out.append(ob)
        elif n.bl_idname == "GeometryNodeCollectionInfo":
            c = n.inputs["Collection"].default_value
            if c is not None:
                out += list(c.all_objects)
    return list(dict.fromkeys(out))


def instance_materials(ng):
    mats = []
    for ob in instanced_objects(ng):
        for slot in getattr(ob, "material_slots", []):
            if slot.material:
                mats.append(slot.material)
    return list(dict.fromkeys(mats))


def sample_camera(scene, cam, frames=None):
    """Camera positions over the scene's frames, read with frame_set while every geometry-nodes modifier is muted
    (cheap even with hundreds of thousands of instances); modifiers are restored."""
    frames = list(frames or range(scene.frame_start, scene.frame_end + 1))
    muted = []
    for ob, md, _ in gn_hosts(scene):
        muted.append((md, md.show_viewport, md.show_render))
        md.show_viewport = md.show_render = False
    keep = scene.frame_current
    pts = []
    try:
        for f in frames:
            scene.frame_set(f)
            pts.append(list(cam.matrix_world.translation))
    finally:
        for md, v, r in muted:
            md.show_viewport, md.show_render = v, r
        scene.frame_set(keep)
    return pts


def apply_scene(scene, points, mode="auto", sub=2, scale=1.0, say=print, hosts=None):
    """Render-time LOD (--lod-mode): convert the camera-LOD hosts to path LOD when resolve_mode says so.
    -> render.json `lod` dict {"mode", "hosts", "path_points"}."""
    hosts = hosts if hosts is not None else [(ob, md, ng) for ob, md, ng in gn_hosts(scene) if find_camera_lod(ng)]
    names = sorted({ob.name for ob, _, _ in hosts})
    moves = path_moves(points or [])
    what = resolve_mode(mode, moves, names)
    info = {"mode": mode, "applied": what, "hosts": names, "path_points": 0}
    if what != "path":
        if names:
            say(f"LOD: {len(names)} camera-distance host(s) kept per frame ({what}): {', '.join(names[:6])}")
        return info
    pts = densify(points, sub)
    lp = make_path_object(scene, pts)
    done = set()
    for ob, md, ng in hosts:
        if ng.name in done:
            continue
        if add_path_lod(ng, lp, scale):
            done.add(ng.name)
    info["path_points"] = len(pts)
    say(f"LOD frozen along the path: {len(pts)} points, {len(names)} host(s): {', '.join(names[:6])}"
        + (" ..." if len(names) > 6 else ""))
    return info


def file_points(path, spec_mod=None):
    """Points of a --camera-path file (PathError on a bad file)."""
    if not os.path.isfile(path):
        raise PathError(f"--camera-path {path}: no such file")
    return load_path(path, spec_mod)
