"""blender.py CLI module of the bench-v2 benchmark scene (issue #127, V2 spec 8.0), loaded by tools/blender/blender.py
(CLI_MODULES):

  python tools/blender/blender.py bench-scene --out <dir> [--size ci|lab] [--load S|M|L] [--seed N]
         [--without a,b | --only a,b] [--mist final|cheap|compositor|none] [--lod path|camera|off] [--samples N]
         [--hdri sunrise] [--dry-run] [--timeout S]
      builds the deterministic benchmark scene from code + assets that ship with the repo and Blender (nothing is
      downloaded): <dir>/<stem>.blend + <stem>.json (manifest: config, scatter counts, evaluated instances, hair
      curves, per-object digest) + camera_path.json (lodpath keyframes) + config.json. CPU only, renders nothing, no
      GPU lock. The .blend is authored as the `final` reference; measure it with the existing commands:
        blender.py bench --scene <dir>/<stem>.blend --presets cycles-fast,eevee-fast --out <bench dir>
        blender.py render --scene <dir>/<stem>.blend --preset cycles-fast --out <render dir>
        blender.py playblast --scene <dir>/<stem>.blend --out <dir>
      Components (each on by default): tools/blender/bench/benchspec.py COMPONENTS (`scatter` = pines,grass,stones;
      `lights` = sun,fill,rim). Same arguments -> same config bytes and the same scene digest.
"""
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.join(HERE, "bench")
SCENE_BPY = os.path.join(BENCH, "scene_bpy.py")


def _bench_spec():
    name = "film_bench_benchspec"
    if name not in sys.modules:
        sp = importlib.util.spec_from_file_location(name, os.path.join(BENCH, "benchspec.py"))
        mod = importlib.util.module_from_spec(sp)
        sys.modules[name] = mod
        sp.loader.exec_module(mod)
    return sys.modules[name]


bs = _bench_spec()


def _list(text):
    return [x.strip() for x in (text or "").split(",") if x.strip()]


def config_of(a, bl):
    if a.without and a.only:
        raise bl.Refused("--without and --only: give one of them")
    try:
        return bs.make_config(size=a.size, load=a.load, seed=a.seed, without=_list(a.without), only=_list(a.only),
                              mist=a.mist, lod=a.lod, samples=a.samples, hdri=a.hdri)
    except bs.ConfigError as e:
        raise bl.Refused(str(e))


def scene_command(blender, cfg_path, blend, manifest):
    return [blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P", SCENE_BPY, "--",
            "--config", os.path.abspath(cfg_path), "--out", os.path.abspath(blend), "--manifest", os.path.abspath(manifest)]


def cmd_bench_scene(a, bl):
    cfg = config_of(a, bl)
    stem = bs.stem(cfg)
    out = os.path.abspath(a.out)
    blend = os.path.join(out, stem + ".blend")
    manifest = os.path.join(out, stem + ".json")
    cfg_path = os.path.join(out, "config.json")
    bl.check_out_dir(a.out)
    print(bs.plan_text(cfg))
    if a.dry_run:
        print(" ".join(f'"{c}"' if " " in c else c for c in scene_command(bl.blender_or_fail(True), cfg_path, blend,
                                                                          manifest)))
        print(f"config fingerprint {bs.fingerprint(cfg)} -> {blend}")
        return 0
    blender = bl.blender_or_fail(False)
    with bl.claim_out(a.out):
        with open(cfg_path, "wb") as f:
            f.write(bs.cfg_json(cfg))
        bl.write_json(os.path.join(out, "camera_path.json"), bs.camera_path_json(cfg))
        rc, _, tail = bl.run_blender(scene_command(blender, cfg_path, blend, manifest), a.timeout)
        if rc != 0 or not os.path.isfile(blend) or not os.path.isfile(manifest):
            raise bl.Failed(f"Blender exited with {rc}" + ("" if os.path.isfile(blend) else " and wrote no .blend")
                            + ":\n" + "\n".join(tail[-15:]))
    with open(manifest, encoding="utf-8") as f:
        info = json.load(f)
    want = bs.instance_total(cfg)
    if info.get("instances_total") != want:
        raise bl.Failed(f"{manifest}: {info.get('instances_total')} instances evaluated, {want} expected")
    print(f"bench-scene: {info['instances_total']} instances, {info.get('hair_curves', 0)} hair curves, digest "
          f"{info['digest']} ({info.get('build_seconds')} s) -> {blend}")
    print(f"next: python tools/blender/blender.py bench --scene {blend} --presets cycles-fast,eevee-fast --out <dir>")
    return 0


def add_parsers(sp, common, review_arg, bl):
    q = sp.add_parser("bench-scene", help="build the bench-v2 benchmark scene (.blend, deterministic, CPU, renders nothing)")
    q.add_argument("--out", required=True, help="folder for the .blend + manifest (must not exist or be empty)")
    q.add_argument("--size", choices=tuple(bs.SIZES), default=bs.DEFAULTS["size"],
                   help="ci = 64x36, 3 frames (tests); lab = 1920x1080, 120 frames (default)")
    q.add_argument("--load", choices=tuple(bs.LOADS), default=bs.DEFAULTS["load"],
                   help="scatter instances: S ~10k, M ~100k (default), L ~300k")
    q.add_argument("--seed", type=int, default=bs.DEFAULTS["seed"], help=f"default {bs.DEFAULTS['seed']}")
    q.add_argument("--without", default="", metavar="A,B",
                   help="components off (ablation): " + ",".join(bs.COMPONENTS) + " (+ scatter, lights)")
    q.add_argument("--only", default="", metavar="A,B", help="only these components on")
    q.add_argument("--mist", choices=bs.MISTS, default=bs.DEFAULTS["mist"],
                   help="volume box recipe of mist.py (final, cheap), compositor Mist pass, or none (default final)")
    q.add_argument("--lod", choices=bs.LODS, default=bs.DEFAULTS["lod"],
                   help="scatter LOD: path = frozen along the camera path (default), camera = per frame, off = all high")
    q.add_argument("--samples", type=int, default=bs.DEFAULTS["samples"],
                   help=f"Cycles samples of the authored `final` reference (default {bs.DEFAULTS['samples']})")
    q.add_argument("--hdri", choices=bs.HDRIS, default=bs.DEFAULTS["hdri"], help="Blender's bundled CC0 studio-light HDRI")
    q.add_argument("--dry-run", action="store_true", help="print the plan and the Blender command, build nothing")
    q.add_argument("--timeout", type=float, default=None, help="kill Blender after S seconds")
    return {"bench-scene": lambda a: cmd_bench_scene(a, bl)}


if __name__ == "__main__":
    sys.exit("tools/blender/benchcli.py is loaded by tools/blender/blender.py (blender.py bench-scene ...)")
