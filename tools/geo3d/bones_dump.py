"""Blender (background, no render): the skeleton of a rigged FBX/GLB -> bones.json, the input of
`blender.py creature ... --landmarks-from` (tools/blender/phoi.py landmarks_from_bones) and of `geo3d.py omni gen
--skeleton`. Started by `geo3d.py rig auto` after UniRig only:
  blender -b --factory-startup --python-exit-code 1 -P tools/geo3d/bones_dump.py -- --in X.fbx --out bones.json
bones.json = {"source": X, "armature": name, "bones": [{name, parent, head, tail, length, children}]} in world
coordinates, Blender axes (Z up), metres; the first armature of the file. Exit 1 when the file has no armature.
Rewritten 2026-12-01 (#153: the round-4 file was lost) from the lab owner's .ai3d/scripts/bl_skel.py (the lab's own
code), without its preview renders.
"""
import argparse
import json
import os
import sys


def bone_rows(arm):
    """[{name, parent, head, tail, length, children}] of an armature object, world space, rounded to 0.1 mm."""
    rows = []
    for b in arm.data.bones:
        h = arm.matrix_world @ b.head_local
        t = arm.matrix_world @ b.tail_local
        rows.append({"name": b.name, "parent": b.parent.name if b.parent else None,
                     "head": [round(float(x), 4) for x in h], "tail": [round(float(x), 4) for x in t],
                     "length": round(float((t - h).length), 4), "children": len(b.children)})
    return rows


def main(argv):
    ap = argparse.ArgumentParser(prog="bones_dump.py")
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    import bpy
    bpy.ops.wm.read_factory_settings(use_empty=True)
    low = a.inp.lower()
    if low.endswith(".fbx"):
        bpy.ops.import_scene.fbx(filepath=os.path.abspath(a.inp))
    elif low.endswith((".glb", ".gltf")):
        bpy.ops.import_scene.gltf(filepath=os.path.abspath(a.inp))
    else:
        print(f"bones_dump: {a.inp}: .fbx, .glb or .gltf expected", file=sys.stderr)
        return 1
    arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    if not arms:
        print(f"bones_dump: no armature in {a.inp}", file=sys.stderr)
        return 1
    arm = arms[0]
    data = {"source": os.path.abspath(a.inp), "armature": arm.name, "bones": bone_rows(arm)}
    tmp = a.out + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, a.out)
    print(f"BONES_DONE {len(data['bones'])} -> {a.out}")
    return 0


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    sys.exit(main(args))
