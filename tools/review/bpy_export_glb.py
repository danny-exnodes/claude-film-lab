"""Export an open .blend as GLB for the review dashboard (runs inside Blender 5.x, CPU only: no render).

    blender -b --factory-startup <file.blend> --python-exit-code 1 -P tools/review/bpy_export_glb.py -- <out.glb>
            [--decimate R] [--preview <p.glb>] [--mesh-report <m.json>] [--max-tris 300000] [--draco|--no-draco]
            [--animations auto|on|off] [--skip-if FP] [--texture-size 1024] [--lod auto|off] [--motion F]

tools/review/watch.py runs this when a <slug>.blend has been saved and left alone for 20 s. A thin wrapper over
tools/blender/bpy_web_glb.py: <out.glb> is the full scene (modifiers applied, cameras/lights left out, actions with
skins and shape keys when the objects have any (--animations auto), else posed armatures baked); --decimate R (0..1)
adds a Decimate modifier (collapse) to every mesh first; --preview writes the light copy (<= --max-tris rendered
triangles, textures <= 1024 px WebP, Draco) and --mesh-report the mesh sidecar. --skip-if FP: nothing is exported when
the content fingerprint is still FP. The .blend is never saved. Writes <out.glb>.json: {"objects", "verts", "faces",
"tris", "decimate", "fingerprint", ...} (bpy_web_glb stats; {"unchanged": true, "fingerprint"} when skipped).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "blender"))
import bpy_web_glb  # noqa: E402

PASS = ("--preview", "--mesh-report", "--max-tris", "--animations", "--skip-if", "--texture-size", "--lod",
        "--motion", "--compress", "--image-format", "--hair", "--collection")


def translate(argv):
    """['out.glb', '--decimate', '0.5', '--draco', ...] -> bpy_web_glb arguments (old argv still works)."""
    if not argv or argv[0].startswith("--"):
        raise SystemExit("usage: ... -P bpy_export_glb.py -- <out.glb> [--decimate R] [--preview P] ...")
    out = os.path.abspath(argv[0])
    args = ["--full", out, "--stats", out + ".json"]
    rest = argv[1:]
    compress = "draco"
    i = 0
    while i < len(rest):
        k = rest[i]
        if k == "--decimate":
            args += ["--decimate", f"{max(0.01, min(1.0, float(rest[i + 1]))):g}"]
            i += 2
        elif k == "--draco":
            compress = "draco"
            i += 1
        elif k == "--no-draco":
            compress = "none"
            i += 1
        elif k in PASS and i + 1 < len(rest):
            args += [k, rest[i + 1]]
            i += 2
        else:
            raise SystemExit(f"bpy_export_glb: unknown argument {k!r}")
    if "--preview" in args and "--compress" not in args:
        args += ["--compress", compress]
    return args


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    try:
        args = translate(argv)
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 2
    os.makedirs(os.path.dirname(args[1]), exist_ok=True)
    return bpy_web_glb.main(args)


if __name__ == "__main__":
    sys.exit(main())
