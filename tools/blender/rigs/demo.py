"""blender.py rig-demo: build one sample rig of tools/blender/rigs/ with its action and save it as a new .blend.

  blender -b --factory-startup --python-exit-code 1 -P tools/blender/rigs/demo.py -- --kind wing|leg|serpent|spring
          --out DIR [--broken hinge|penetrate|slide|kink|linear|wrap] [--fps 24] [--seconds 2]

Writes DIR/<kind>_demo.blend (collection <kind>: the armature, its meshes; the action `flap|walk|undulate|follow`
stored on a muted NLA track with custom properties label_vi and film_fps) and DIR/rig.json. CPU only, no render.
"""
import argparse
import json
import os
import sys

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import build  # noqa: E402

KINDS = {"wing": ("wing", "bake_flap", ("hinge", "penetrate", "wrap")),
         "leg": ("leg", "bake_walk", ("slide", "wrap")),
         "serpent": ("serpent", "bake_undulate", ("kink", "wrap")),
         "spring": ("spring", "bake_follow", ("linear", "wrap"))}


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(prog="rigs/demo.py")
    p.add_argument("--kind", required=True, choices=sorted(KINDS))
    p.add_argument("--out", required=True)
    p.add_argument("--broken", default=None)
    p.add_argument("--fps", type=int, default=24)
    p.add_argument("--seconds", type=float, default=2.0)
    a = p.parse_args(argv)
    modname, bake_name, variants = KINDS[a.kind]
    if a.broken and a.broken not in variants:
        raise SystemExit(f"--broken {a.broken}: the {a.kind} rig has {', '.join(variants)}")
    mod = __import__(modname)
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    sc = bpy.context.scene
    sc.render.fps, sc.render.fps_base = a.fps, 1.0
    coll = bpy.data.collections.new(a.kind)
    sc.collection.children.link(coll)
    rig = mod.build(coll, broken=a.broken)
    act = getattr(mod, bake_name)(rig, fps=a.fps, seconds=a.seconds, broken=a.broken)
    start, end = (int(x) for x in act.frame_range)
    sc.frame_start, sc.frame_end = start, end
    arm = rig["arm"]
    arm["film_rig"] = a.kind + (f" ({a.broken})" if a.broken else "")
    os.makedirs(a.out, exist_ok=True)
    blend = f"{a.kind}_demo.blend"
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(os.path.abspath(a.out), blend), compress=True)
    info = {"tool": "tools/blender/blender.py rig-demo", "kind": a.kind, "broken": a.broken, "blend": blend,
            "collection": a.kind, "armature": arm.name, "bones_count": len(arm.data.bones),
            "bones": [b.name for b in arm.data.bones], "actions": [act.name], "label_vi": act.get("label_vi"),
            "fps": a.fps, "frames": [start, end], "meshes": [m.name for m in rig["meshes"]],
            "film_feet": arm.get("film_feet"), "film_spine": arm.get("film_spine"), "film_main": arm.get("film_main"),
            "blender": bpy.app.version_string}
    with open(os.path.join(a.out, "rig.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2, ensure_ascii=False)
    print(f"film-blender: rig demo {a.kind}{' (' + a.broken + ')' if a.broken else ''}: {info['bones_count']} bones, "
          f"action {act.name} frames {start}-{end} -> {blend}", flush=True)


if __name__ == "__main__":
    main()
