"""Builds the synthetic scenes of tests/test_web_glb.py TestWebGlbBlender inside Blender (background, no render) and
saves them next to the given folder: heavy.blend (static: 1.3 M-tri mesh + 2K texture, 200 linked trees, terrain with
sentinel hole vertices and a tree on the hole) and anim.blend (armature + skinned mesh, 3 actions with label_vi, a
shape-key action, a hair curves object), plus anim_lod.blend-style LOD collection in lodcoll.blend.

    blender -b --factory-startup --python-exit-code 1 -P build_scenes.py -- <out folder>
"""
import os
import sys

import bpy
import bmesh

out = sys.argv[sys.argv.index("--") + 1]
os.makedirs(out, exist_ok=True)


def clear():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)


def textured_material(name, px):
    img = bpy.data.images.new(name + "_tex", px, px)
    img.generated_type = "COLOR_GRID"
    path = os.path.join(out, name + "_tex.png")
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    img2 = bpy.data.images.load(path)
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = img2
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    mat.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def heavy():
    clear()
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=9, radius=2.0, location=(0, 0, 3))
    big = bpy.context.active_object
    big.name = "peak"
    bpy.ops.object.shade_smooth()
    big.data.materials.append(textured_material("peak", 2048))
    bpy.ops.mesh.primitive_uv_sphere_add(segments=160, ring_count=160, radius=0.3, location=(0, 0, 0))
    tree = bpy.context.active_object
    tree.name = "tree"
    for i in range(1, 200):
        o = bpy.data.objects.new(f"tree.{i:03d}", tree.data)
        bpy.context.scene.collection.objects.link(o)
        o.location = ((i % 20) * 2.0 - 20, (i // 20) * 2.0 - 10, 0)
    # the last tree sits on the terrain hole
    bpy.data.objects["tree.199"].location = (5.0, 5.0, -50000.0)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=128, y_subdivisions=128, size=60, location=(0, 0, -0.5))
    ter = bpy.context.active_object
    ter.name = "terrain"
    for v in list(ter.data.vertices)[:8]:
        v.co.z = -50000.0
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "heavy.blend"))


def anim():
    clear()
    bpy.ops.object.armature_add(location=(0, 0, 0))
    arm = bpy.context.active_object
    arm.name = "rig"
    bpy.ops.object.mode_set(mode="EDIT")
    b1 = arm.data.edit_bones[0]
    b1.name = "root"
    b1.head, b1.tail = (0, 0, 0), (0, 0, 1)
    b2 = arm.data.edit_bones.new("wing_tip")
    b2.head, b2.tail, b2.parent = (0, 0, 1), (0, 0, 2), b1
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.mesh.primitive_cylinder_add(vertices=24, depth=2, radius=0.2, location=(0, 0, 1))
    body = bpy.context.active_object
    body.name = "body"
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.subdivide(number_cuts=8)
    bpy.ops.object.mode_set(mode="OBJECT")
    body.shape_key_add(name="Basis")
    blink = body.shape_key_add(name="blink")
    for v in blink.data[:10]:
        v.co.x += 0.1
    body.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    labels = {"flap": "Vỗ cánh bay", "fold": "Gập cánh đáp", "walk": "Bước đi"}
    arm.animation_data_create()
    for k, (name, label) in enumerate(labels.items()):
        act = bpy.data.actions.new(name)
        act["label_vi"] = label
        act.use_fake_user = True
        arm.animation_data.action = act
        pb = arm.pose.bones["wing_tip"]
        for f, ang in ((1, 0.0), (12, 0.6 + 0.2 * k), (24, 0.0)):
            pb.rotation_mode = "XYZ"
            pb.rotation_euler = (ang, 0, 0)
            pb.keyframe_insert("rotation_euler", frame=f)
    arm.animation_data.action = bpy.data.actions["flap"]
    sk = body.data.shape_keys
    sk.animation_data_create()
    sact = bpy.data.actions.new("blink_sk")
    sact["label_vi"] = "Chớp mắt"
    sk.animation_data.action = sact
    blink.value = 0.0
    blink.keyframe_insert("value", frame=1)
    blink.value = 1.0
    blink.keyframe_insert("value", frame=6)
    try:
        bpy.ops.object.curves_empty_hair_add()
        hair = bpy.context.active_object
        hair.name = "fur"
    except Exception as e:
        hair = bpy.data.objects.new("fur", bpy.data.hair_curves.new("fur"))
        bpy.context.scene.collection.objects.link(hair)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "anim.blend"))


def lodcoll():
    clear()
    main = bpy.data.collections.new("creature")
    lod = bpy.data.collections.new("creature_LOD1")
    bpy.context.scene.collection.children.link(main)
    bpy.context.scene.collection.children.link(lod)
    me = bpy.data.meshes.new("hi")
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=6, radius=1.0)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("creature_hi", me)
    main.objects.link(o)
    me2 = bpy.data.meshes.new("lo")
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0)
    bm.to_mesh(me2)
    bm.free()
    o2 = bpy.data.objects.new("creature_lo", me2)
    lod.objects.link(o2)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "lodcoll.blend"))


which = sys.argv[sys.argv.index("--") + 2:] or ["heavy", "anim", "lodcoll"]
for w in which:
    globals()[w]()
print("built", which)
