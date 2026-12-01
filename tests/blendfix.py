"""Tiny .blend fixtures for the Blender-gated fast-pipeline tests (issues #109, #110), built in a background Blender
(no render): a scatter with game-style LOD by camera distance and Object Info > Random leaf colours (the bad case),
a scatter that stores tint_rand per (variant, LOD) point object with no camera LOD (the good case, like scene3d's
`blender.py scatter`), and a large noisy mist volume. Run: blender -b --factory-startup --python-expr SCRIPT."""
import os, subprocess

import helpers

BL = helpers.TOOLS / "blender"

BUILD = r'''
import bpy, math, sys
OUT = sys.argv[sys.argv.index("--") + 1]
KIND = sys.argv[sys.argv.index("--") + 2]
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
sc = bpy.context.scene
sc.frame_start, sc.frame_end = 1, 10
col = sc.collection

def mesh_obj(name, verts, faces):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    ob = bpy.data.objects.new(name, me)
    col.objects.link(ob)
    return ob

def cube(name, s):
    v = [(x * s, y * s, z * s) for x in (-1, 1) for y in (-1, 1) for z in (0, 2)]
    return mesh_obj(name, v, [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])

def leaf_mat(name, random_tint):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    if random_tint:
        oi = nt.nodes.new("ShaderNodeObjectInfo")
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        nt.links.new(oi.outputs["Random"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        at = nt.nodes.new("ShaderNodeAttribute")
        at.attribute_type = "INSTANCER"
        at.attribute_name = "tint_rand"
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        nt.links.new(at.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    return m

ground = mesh_obj("ground", [(-20, -20, 0), (20, -20, 0), (20, 20, 0), (-20, 20, 0)], [(0, 1, 2, 3)])
lod0, lod1 = cube("tree_lod0", 0.3), cube("tree_lod1", 0.3)
for ob in (lod0, lod1):
    ob.data.materials.append(leaf_mat(ob.name + "_mat", KIND == "bad"))
    ob.location.z = -100
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
col.objects.link(cam)
sc.camera = cam
cam.location = (-18, 0, 2)
cam.rotation_euler = (math.radians(85), 0, math.radians(-90))
cam.keyframe_insert("location", frame=1)
cam.location = (18, 0, 2)
cam.keyframe_insert("location", frame=10)

md = ground.modifiers.new("scatter", "NODES")
ng = bpy.data.node_groups.new("film_test_scatter", "GeometryNodeTree")
ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
md.node_group = ng
N = ng.nodes
gi, go = N.new("NodeGroupInput"), N.new("NodeGroupOutput")
dist = N.new("GeometryNodeDistributePointsOnFaces")
dist.inputs["Density"].default_value = 0.5
ng.links.new(gi.outputs[0], dist.inputs["Mesh"])
def info(ob):
    n = N.new("GeometryNodeObjectInfo")
    n.inputs["Object"].default_value = ob
    return n
if KIND == "bad":
    ci = info(cam)
    pos = N.new("GeometryNodeInputPosition")
    vd = N.new("ShaderNodeVectorMath"); vd.operation = "DISTANCE"
    ng.links.new(pos.outputs["Position"], vd.inputs[0])
    ng.links.new(ci.outputs["Location"], vd.inputs[1])
    lt = N.new("ShaderNodeMath"); lt.operation = "LESS_THAN"; lt.inputs[1].default_value = 8.0
    ng.links.new(vd.outputs["Value"], lt.inputs[0])
    nt_ = N.new("FunctionNodeBooleanMath"); nt_.operation = "NOT"
    ng.links.new(lt.outputs[0], nt_.inputs[0])
    joins = []
    for ob, sel in ((lod0, lt.outputs[0]), (lod1, nt_.outputs[0])):
        iop = N.new("GeometryNodeInstanceOnPoints")
        ng.links.new(dist.outputs["Points"], iop.inputs["Points"])
        ng.links.new(info(ob).outputs["Geometry"], iop.inputs["Instance"])
        ng.links.new(sel, iop.inputs["Selection"])
        joins.append(iop)
    j = N.new("GeometryNodeJoinGeometry")
    for iop in joins:
        ng.links.new(iop.outputs["Instances"], j.inputs[0])
    ng.links.new(j.outputs[0], go.inputs[0])
else:
    pts = N.new("GeometryNodeInputPosition")
    hv = N.new("FunctionNodeHashValue"); hv.data_type = "VECTOR"
    ng.links.new(pts.outputs["Position"], hv.inputs[0])
    rv = N.new("FunctionNodeRandomValue"); rv.data_type = "FLOAT"
    ng.links.new(hv.outputs["Hash"], rv.inputs["ID"])
    iop = N.new("GeometryNodeInstanceOnPoints")
    ng.links.new(dist.outputs["Points"], iop.inputs["Points"])
    ng.links.new(info(lod1).outputs["Geometry"], iop.inputs["Instance"])
    st = N.new("GeometryNodeStoreNamedAttribute")
    st.data_type = "FLOAT"; st.domain = "INSTANCE"
    st.inputs["Name"].default_value = "tint_rand"
    ng.links.new(iop.outputs["Instances"], st.inputs["Geometry"])
    ng.links.new([s for s in rv.outputs if s.enabled and s.type == "VALUE"][0], [s for s in st.inputs if s.name == "Value" and s.enabled][0])
    ng.links.new(st.outputs["Geometry"], go.inputs[0])

if KIND in ("bad", "mist"):
    me = bpy.data.meshes.new("mist_big")
    v = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
    me.from_pydata(v, [], [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    mo = bpy.data.objects.new("mist_big", me)
    col.objects.link(mo)
    mo.scale = (90000, 90000, 600)
    mm = bpy.data.materials.new("mist_mat")
    mm.use_nodes = True
    nt = mm.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    pv = nt.nodes.new("ShaderNodeVolumePrincipled")
    nz = nt.nodes.new("ShaderNodeTexNoise")
    nt.links.new(nz.outputs["Fac"], pv.inputs["Density"])
    nt.links.new(pv.outputs["Volume"], out.inputs["Volume"])
    mm.cycles.volume_sampling = "DISTANCE" if KIND == "bad" else "MULTIPLE_IMPORTANCE"
    me.materials.append(mm)
bpy.ops.wm.save_as_mainfile(filepath=OUT)
print("BUILT", OUT)
'''


def build(blender, out, kind, env=None):
    r = subprocess.run([blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", BUILD, "--",
                        str(out), kind], capture_output=True, text=True, timeout=300, encoding="utf-8",
                       errors="replace", env=env)
    if r.returncode != 0 or not os.path.isfile(out):
        raise RuntimeError(r.stdout[-3000:] + r.stderr[-3000:])
    return out


def scratch_env():
    env = dict(os.environ)
    scratch = os.environ.get("FILM_TEST_SCRATCH") or (
        "D:/Projects/Danny/claude-film-lab-wt/r4-scratch/blender-speed" if os.name == "nt" else None)
    if scratch:
        os.makedirs(os.path.join(scratch, "tmp"), exist_ok=True)
        env["TMP"] = env["TEMP"] = os.path.join(scratch, "tmp")
    return env, scratch
