"""blender.py CLI module of the scene3d tools (DECISIONS 2.1, loaded by tools/blender/blender.py from CLI_MODULES):

  `--scene FILE.blend[#Camera]` with a spec (render, still, keyframes): scene.py --scene-mode keeps the .blend's look,
      so --look is refused, and the .blend's engine and samples are kept unless --engine / --samples are given.
  python tools/blender/blender.py scatter <S.npz> --kit <kit.json> --terrain <terrain.npz> --out <dir>/saban_v<NN>.blend
                     [--water] [--dry-run] [--timeout S]
      the rule-based scatter of tools/env/env.py scatter (one point object per variant and LOD with a Geometry Nodes
      Instance on Points modifier, `yaw`/`scl` per point, `tint_rand` on the instance domain) + the terrain mesh (+
      the water plane) built in Blender in the background (tools/blender/scatter_bpy.py): CPU only, renders nothing,
      writes the .blend + <out>.json. No GPU lock (nothing is rendered).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCATTER_BPY = os.path.join(HERE, "scatter_bpy.py")


def render_args(a, shot, bl):
    """Extra scene.py args: --keep-engine for a .blend opened with --scene (its own engine) when no --engine is given."""
    if not getattr(a, "scene", None):
        return []
    if getattr(a, "look", None):
        raise bl.Refused("--look with --scene: the look is the .blend's (its world, sun, materials); drop --look")
    return [] if getattr(a, "engine", None) else ["--keep-engine"]


# ------------------------------------------------------------------------------------------------ scatter
def scatter_command(blender, a):
    return [blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P", SCATTER_BPY, "--",
            "--scatter", os.path.abspath(a.src), "--kit", os.path.abspath(a.kit), "--terrain",
            os.path.abspath(a.terrain), "--out", os.path.abspath(a.out)] + (["--water"] if a.water else [])


def cmd_scatter(a, bl):
    for flag, path in (("scatter", a.src), ("--kit", a.kit), ("--terrain", a.terrain)):
        if not os.path.isfile(path):
            raise bl.Refused(f"{flag} {path}: no such file")
    if not a.src.lower().endswith(".npz"):
        raise bl.Refused(f"{a.src}: the scatter of tools/env/env.py scatter (S_v<NN>.npz)")
    if not a.out.lower().endswith(".blend"):
        raise bl.Refused(f"--out {a.out}: a .blend (saban_v<NN>.blend)")
    side = a.out + ".json"
    for p in (a.out, side):
        if os.path.exists(p):
            raise bl.Refused(f"{p} exists (nothing is overwritten; use the next _v<NN>)")
    try:
        with open(a.kit, encoding="utf-8") as f:
            kit = json.load(f)
        assets = kit["assets"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise bl.Refused(f"--kit {a.kit}: not a kit.json v1 ({type(e).__name__})")
    base = os.path.dirname(os.path.abspath(a.kit))
    missing = [p for x in assets for p in (x.get("lod") or {}).values()
               if p and p.lower().endswith((".glb", ".gltf")) and not os.path.isfile(os.path.join(base, p))]
    if missing:
        raise bl.Refused(f"kit files missing: {', '.join(missing[:5])}")
    blender = bl.blender_or_fail(a.dry_run)
    cmd = scatter_command(blender, a)
    if a.dry_run:
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    rc, built, tail = bl.run_blender(cmd, a.timeout)
    if rc != 0 or not os.path.isfile(a.out):
        raise bl.Failed(f"Blender exited with {rc}" + ("" if os.path.isfile(a.out) else " and wrote no .blend") + ":\n"
                        + "\n".join(tail[-15:]))
    try:
        with open(side, encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        info = {}
    print(f"scatter: {info.get('instances', '?')} instances in {info.get('point_objects', '?')} point objects -> "
          f"{a.out} (+ {os.path.basename(side)})")
    return 0


def add_parsers(sp, common, review_arg, bl):
    q = sp.add_parser("scatter", help="build a rule-based scatter (tools/env/env.py scatter) into a .blend: GN "
                                      "instancing, terrain, water; CPU, renders nothing")
    q.add_argument("src", help="S_v<NN>.npz of tools/env/env.py scatter")
    q.add_argument("--kit", required=True, help="kit.json of the asset kit (tools/env/env.py kit index)")
    q.add_argument("--terrain", required=True, help="terrain.npz (tools/env/env.py saban)")
    q.add_argument("--out", required=True, help="<dir>/saban_v<NN>.blend (must not exist)")
    q.add_argument("--water", action="store_true", help="also a water plane at the terrain's water_level")
    q.add_argument("--dry-run", action="store_true", help="print the Blender command, build nothing")
    q.add_argument("--timeout", type=float, default=None, help="kill Blender after S seconds")
    return {"scatter": lambda a: cmd_scatter(a, bl)}


if __name__ == "__main__":
    sys.exit("tools/blender/scenecli.py is loaded by tools/blender/blender.py (blender.py scatter ...)")
