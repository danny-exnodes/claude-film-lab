"""bench-v2 benchmark scene (issue #127): the pure config and camera path (tools/blender/bench/benchspec.py), the
terrain and scatter points (bench/terrain.py, numpy), the `blender.py bench-scene` CLI (tools/blender/benchcli.py) with
a fake Blender, and, when a real Blender is installed (Windows lab machine), a real ci build: same seed -> same scene
digest and instance counts, another seed -> another digest. Nothing renders, no GPU."""
import json, math, os, sys, unittest
from pathlib import Path
from unittest import mock

import helpers

BL = helpers.TOOLS / "blender"
bs = helpers.load("blender/bench/benchspec.py", "film_bench_benchspec")
sys.modules["film_bench_benchspec"] = bs
lodpath = helpers.load("blender/lodpath.py", "film_bench_lodpath_t")
try:
    terrain = helpers.load("blender/bench/terrain.py", "film_bench_terrain_t")
except ImportError:            # numpy missing
    terrain = None
bl = helpers.load("blender/blender.py", "film_blender_cli_bench_t")


class TestConfig(unittest.TestCase):
    def test_defaults_and_loads(self):
        c = bs.make_config()
        self.assertEqual((c["size"], c["frames"], c["fps"], c["load"], c["seed"]), ([1920, 1080], 120, 24, "M", 7))
        self.assertEqual(c["frames"], int(bs.FPS * bs.SECONDS))
        self.assertTrue(all(c["components"].values()))
        totals = {ld: bs.instance_total(bs.make_config(load=ld)) for ld in bs.LOADS}
        self.assertEqual(totals, {"S": 10000, "M": 100000, "L": 300000})
        ci = bs.make_config(size="ci", load="s")
        self.assertEqual((ci["size"], ci["frames"], ci["load"]), ([64, 36], 3, "S"))

    def test_components_ablation(self):
        c = bs.make_config(without=["scatter", "hair", "rim"])
        self.assertEqual(c["counts"], {"pines": 0, "grass": 0, "stones": 0})
        self.assertFalse(c["components"]["hair"] or c["components"]["rim"])
        self.assertTrue(c["components"]["sun"] and c["components"]["creature"])
        self.assertFalse(bs.make_config(without=["creature"])["components"]["hair"], "no creature -> no hair")
        only = bs.make_config(only=["terrain", "lights"])
        self.assertEqual(sorted(k for k, v in only["components"].items() if v), ["fill", "rim", "sun", "terrain"])
        self.assertIn("_no-", bs.stem(c))
        self.assertEqual(bs.stem(bs.make_config()), "bench-v2_M_lab_s7")
        self.assertEqual(bs.stem(bs.make_config(load="L", seed=3, mist="cheap")), "bench-v2_L_lab_s3_mist-cheap")

    def test_refusals(self):
        for kw, frag in (({"size": "big"}, "--size"), ({"load": "XL"}, "--load"), ({"mist": "fog"}, "--mist"),
                         ({"lod": "near"}, "--lod"), ({"seed": -1}, "--seed"), ({"seed": True}, "--seed"),
                         ({"samples": 0}, "--samples"), ({"hdri": "x"}, "--hdri"), ({"without": ["nope"]}, "nope")):
            with self.assertRaises(bs.ConfigError) as cm:
                bs.make_config(**kw)
            self.assertIn(frag, str(cm.exception))

    def test_same_arguments_same_bytes(self):
        a = bs.cfg_json(bs.make_config(load="L", seed=11, without=["card"]))
        b = bs.cfg_json(bs.make_config(load="L", seed=11, without=["card"]))
        self.assertEqual(a, b)
        self.assertNotEqual(bs.fingerprint(bs.make_config(seed=1)), bs.fingerprint(bs.make_config(seed=2)))
        self.assertTrue(a.endswith(b"\n") and b"\r" not in a)

    def test_camera_path(self):
        keys = bs.camera_keys(bs.make_config())
        self.assertEqual([k["frame"] for k in keys], list(range(1, 121)))
        self.assertEqual(len(bs.camera_keys(bs.make_config(size="ci"))), 3)
        self.assertEqual(keys[0]["pos"][1], bs.CAMERA["y"][0])
        self.assertAlmostEqual(keys[-1]["pos"][1], bs.CAMERA["y"][1], places=4)
        self.assertEqual((keys[0]["lens"], keys[-1]["lens"]), tuple(bs.CAMERA["lens"]))
        steps = [math.dist(a["pos"], b["pos"]) for a, b in zip(keys, keys[1:])]
        self.assertLess(max(steps), 1.2, "smooth flight, no jumps")
        self.assertLess(steps[0], steps[60], "eased start")
        self.assertTrue(all(k["focus"] > 5 for k in keys))
        cx, cy = bs.creature_anchor()
        self.assertTrue(all(abs(k["target"][0] - cx) < 1e-6 for k in keys), "always aims at the serpent")

    def test_camera_path_reads_as_lodpath_keyframes(self):
        cfg = bs.make_config()
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "camera_path.json"
            f.write_text(json.dumps(bs.camera_path_json(cfg)), encoding="utf-8")
            path = lodpath.load_path(str(f))
        self.assertEqual((path["format"], len(path["points"]), path["fps"]), ("keyframes", 120, 24.0))
        k = bs.camera_keys(cfg)[40]
        fwd = lodpath.cam_forward(path["cams"][40])
        want = [t - q for t, q in zip(k["target"], k["pos"])]
        n = math.sqrt(sum(x * x for x in want))
        for a, b in zip(fwd, want):
            self.assertAlmostEqual(a, b / n, places=5)


@unittest.skipIf(terrain is None, "numpy missing")
class TestTerrainScatter(unittest.TestCase):
    def test_exact_counts_in_band_above_water(self):
        cfg = bs.make_config(load="S")
        g = terrain.grid(cfg)
        for kind, n in cfg["counts"].items():
            p = terrain.scatter(cfg, kind, g)
            self.assertEqual(p["pos"].shape, (n, 3), kind)
            d = terrain.bank_distance(p["pos"][:, 0], p["pos"][:, 1])
            d0, d1 = bs.SCATTER[kind]["d"]
            self.assertTrue(((d >= d0 - 1e-6) & (d <= d1 + 1e-6)).all(), kind)
            self.assertGreater(p["pos"][:, 2].min(), bs.TERRAIN["water_z"], kind)
            s0, s1 = bs.SCATTER[kind]["scale"]
            self.assertTrue(((p["scale"] >= s0) & (p["scale"] <= s1)).all())
            self.assertTrue(((p["tint_rand"] >= 0) & (p["tint_rand"] < 1)).all())

    def test_same_seed_same_points_other_seed_other(self):
        a = bs.make_config(load="S", seed=5)
        b = bs.make_config(load="S", seed=5)
        c = bs.make_config(load="S", seed=6)
        pa, pb, pc = (terrain.scatter(x, "grass") for x in (a, b, c))
        self.assertEqual(terrain.digest([pa["pos"], pa["rot_z"]]), terrain.digest([pb["pos"], pb["rot_z"]]))
        self.assertNotEqual(terrain.digest([pa["pos"]]), terrain.digest([pc["pos"]]))
        self.assertNotEqual(terrain.digest([terrain.grid(a)[2]]), terrain.digest([terrain.grid(c)[2]]))

    def test_hash_is_counter_based(self):
        import numpy as np
        u1 = terrain.uniform(7, 1, np.arange(10, dtype=np.uint64), 0)
        u2 = terrain.uniform(7, 1, np.arange(5, 10, dtype=np.uint64), 0)
        self.assertTrue((u1[5:] == u2).all(), "a point depends on its index only")
        self.assertTrue(((u1 >= 0) & (u1 < 1)).all())

    def test_camera_flies_above_ground_and_creature_on_dry_bank(self):
        import numpy as np
        cfg = bs.make_config()
        g = terrain.grid(cfg)
        keys = bs.camera_keys(cfg)
        pos = np.array([k["pos"] for k in keys])
        ground = terrain.sample_grid(g, pos[:, 0], pos[:, 1])
        self.assertGreater(float((pos[:, 2] - np.maximum(ground, 0.0)).min()), 3.0)
        cx, cy = bs.creature_anchor()
        self.assertGreater(float(terrain.sample_grid(g, np.array([cx]), np.array([cy]))[0]), 0.3)


# ------------------------------------------------------------------ CLI with a fake Blender
FAKE = r'''
import json, os, sys
argv = sys.argv[1:]
open(os.environ["FAKE_BLENDER_LOG"], "a", encoding="utf-8").write(json.dumps(argv) + "\n")
if argv == ["--version"]:
    print("Blender 5.3.0 (fake)"); sys.exit(0)
rest = argv[argv.index("--") + 1:]
opt = dict(zip(rest[::2], rest[1::2]))
cfg = json.load(open(opt["--config"], encoding="utf-8"))
open(opt["--out"], "wb").write(b"BLENDER-fake")
n = sum(cfg["counts"].values()) - int(os.environ.get("FAKE_BENCH_SHORT", "0"))
json.dump({"digest": "d" * 16, "instances_total": n, "hair_curves": 5, "build_seconds": 0.1},
          open(opt["--manifest"], "w", encoding="utf-8"))
print("film-blender: scene built (fake)", flush=True)
'''


class TestCli(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from test_blender import make_exe
        self.log = self.tmp / "argv.log"
        exe = make_exe(self.tmp, "blender", FAKE)
        self.env = mock.patch.dict(os.environ, {"FILM_BLENDER": str(exe), "FAKE_BLENDER_LOG": str(self.log)})
        self.env.start()
        os.environ.pop("FAKE_BENCH_SHORT", None)

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def run_cli(self, *argv):
        return helpers.run_main(bl.main, [str(a) for a in argv])

    def test_registered(self):
        self.assertIn("benchcli", bl.CLI_MODULES)

    def test_build_writes_config_path_and_blend(self):
        out = self.tmp / "scene"
        rc, so, se = self.run_cli("bench-scene", "--out", out, "--size", "ci", "--load", "S", "--without", "hair")
        self.assertEqual(rc, 0, se)
        stem = "bench-v2_S_ci_s7_no-hair"
        self.assertTrue((out / f"{stem}.blend").is_file())
        self.assertEqual((out / "config.json").read_bytes(),
                         bs.cfg_json(bs.make_config(size="ci", load="S", without=["hair"])))
        cp = json.loads((out / "camera_path.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cp["keyframes"]), 3)
        self.assertIn("10000 instances", so)
        argv = [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]
        call = next(a for a in argv if "-P" in a)
        self.assertEqual(os.path.basename(call[call.index("-P") + 1]), "scene_bpy.py")
        self.assertIn("--factory-startup", call)
        self.assertFalse(any(n.startswith(".film-claim") for n in os.listdir(out)), "claim removed")

    def test_refusals_and_dry_run(self):
        rc, _, se = self.run_cli("bench-scene", "--out", self.tmp / "a", "--without", "nope")
        self.assertEqual(rc, 2)
        self.assertIn("nope", se)
        rc, _, se = self.run_cli("bench-scene", "--out", self.tmp / "a", "--without", "hair", "--only", "terrain")
        self.assertEqual(rc, 2)
        full = self.tmp / "full"
        full.mkdir()
        (full / "x").write_text("x")
        rc, _, se = self.run_cli("bench-scene", "--out", full)
        self.assertEqual(rc, 2)
        self.assertIn("not empty", se)
        rc, so, _ = self.run_cli("bench-scene", "--out", self.tmp / "dry", "--load", "L", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("300000 instances", so)
        self.assertFalse((self.tmp / "dry").exists())

    def test_instance_count_mismatch_fails(self):
        os.environ["FAKE_BENCH_SHORT"] = "3"
        rc, _, se = self.run_cli("bench-scene", "--out", self.tmp / "s", "--size", "ci", "--load", "S")
        self.assertEqual(rc, 1)
        self.assertIn("9997 instances evaluated", se)


# ------------------------------------------------------------------ real Blender (Windows lab machine)
REAL, _ = bl.find()


@unittest.skipUnless(REAL and not str(REAL).endswith((".cmd", ".py")), "no Blender installed")
class TestRealBuild(helpers.TmpDirCase, unittest.TestCase):
    def build(self, name, *extra):
        out = self.tmp / name
        with mock.patch.dict(os.environ, {"FILM_BLENDER": str(REAL)}):
            rc, so, se = helpers.run_main(bl.main, ["bench-scene", "--out", str(out), "--size", "ci", "--load", "S",
                                                    *extra])
        self.assertEqual(rc, 0, so + se)
        man = json.loads(next(p for p in out.glob("bench-v2_*.json")).read_text(encoding="utf-8"))
        return out, man

    def test_same_seed_same_scene(self):
        _, a = self.build("a")
        _, b = self.build("b")
        self.assertEqual(a["digest"], b["digest"])
        self.assertEqual(a["objects"], b["objects"])
        self.assertEqual(a["instances_evaluated"], {"bench_grass": 8400, "bench_pines": 1200, "bench_stones": 400})
        self.assertGreater(a["hair_curves"], 0)
        self.assertEqual(sorted(a["lightgroups"]), ["fill", "fx", "rim", "sky", "sun"])
        self.assertEqual(a["lod"]["mode"], "path")
        self.assertEqual(len(a["lod"]["hosts"]), 3)
        self.assertTrue(a["world"]["packed"], "HDRI packed into the .blend")
        _, c = self.build("c", "--seed", "8")
        self.assertNotEqual(a["digest"], c["digest"])

    def test_ablation_drops_objects(self):
        _, m = self.build("abl", "--without", "scatter,creature,card,emissive", "--mist", "none")
        names = set(m["objects"])
        for gone in ("bench_grass", "bench_pines", "serpent_body", "bench_hair", "bench_card", "bench_orb", "film_mist"):
            self.assertNotIn(gone, names)
        self.assertIn("bench_terrain", names)
        self.assertEqual(m["instances_total"], 0)


if __name__ == "__main__":
    unittest.main()
