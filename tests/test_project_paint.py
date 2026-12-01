"""Multi-view texture paint of a creature (issue #97): tools/blender/projmath.py (cameras, projection, view weights,
blend, seams) and tools/comfy/project_paint.py steps with a fake Blender and a fake comfy.py (argv recorded); no GPU,
no ComfyUI, no network."""
import json, math, os, sys, unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

import helpers
import creature_fixtures as cf
from test_blender import make_exe

PM = helpers.load("blender/projmath.py", "film_projmath_test")
pp = helpers.load("comfy/project_paint.py", "film_project_paint_test")
mc = helpers.load("blender/meshcheck.py", "film_meshcheck_pp")
phoi = helpers.load("blender/phoi.py", "film_phoi_pp")

FAKE_PP_BLENDER = r'''
import json, os, sys
from PIL import Image, ImageDraw
argv = sys.argv[1:]
rest = argv[argv.index("--") + 1:]
opt, i = {}, 0
while i < len(rest):
    if i + 1 < len(rest) and not rest[i + 1].startswith("--"):
        opt[rest[i]] = rest[i + 1]; i += 2
    else:
        opt[rest[i]] = True; i += 1
with open(os.environ["FAKE_BLENDER_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "held": os.environ.get("FILM_GPU_HELD")}) + "\n")
if os.environ.get("FAKE_BLENDER_FAIL") == opt["--mode"]:
    print("Error: Python: Traceback ... cycles exploded", flush=True)
    sys.exit(1)
work = opt["--work"]
if opt["--mode"] == "uv":
    open(os.path.join(work, opt["--name"] + "_uv.blend"), "wb").write(b"BLENDER-fake")
    json.dump({"faces": 12}, open(os.path.join(work, "uv.json"), "w"))
elif opt["--mode"] == "clay":
    os.makedirs(os.path.join(work, "clay"), exist_ok=True)
    for v in opt["--only"].split(","):
        im = Image.new("RGBA", (200, 120), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse([50, 10, 150, 110], fill=(110, 105, 100, 255))
        im.save(os.path.join(work, "clay", v + ".png"))
        print("film-blender: clay " + v, flush=True)
elif opt["--mode"] == "bake":
    tex = os.path.join(work, "tex")
    os.makedirs(tex, exist_ok=True)
    Image.new("RGB", (64, 64), (200, 50, 50)).save(os.path.join(tex, "albedo_raw.png"))
    cov = Image.new("L", (64, 64), 0)
    ImageDraw.Draw(cov).rectangle([0, 0, 15, 63], fill=255)
    cov.save(os.path.join(tex, "coverage_raw.png"))
    isl = Image.new("L", (64, 64), 0)
    ImageDraw.Draw(isl).rectangle([0, 0, 47, 63], fill=255)
    isl.save(os.path.join(tex, "island.png"))
    json.dump({"views": opt["--use"].split(","), "seams": {}}, open(os.path.join(tex, "bake_report.json"), "w"))
'''

FAKE_COMFY = r'''
import json, os, sys
from PIL import Image, ImageDraw
argv = sys.argv[1:]
with open(os.environ["FAKE_COMFY_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": argv, "agent": os.environ.get("FILM_AGENT")}) + "\n")
if argv[0] == "run":
    out = argv[argv.index("--out") + 1]
    if os.environ.get("FAKE_COMFY_FAIL") and os.environ["FAKE_COMFY_FAIL"] in out:
        print("ComfyUI execution error", file=sys.stderr)
        sys.exit(int(os.environ.get("FAKE_COMFY_CODE", "1")))
    im = Image.new("RGB", (200, 120), (255, 255, 255))
    off = int(os.environ.get("FAKE_PAINT_OFFSET", "0")) if "a000" in out else 0
    ImageDraw.Draw(im).ellipse([50 + off, 10, 150 + off, 110], fill=(180, 40, 30))
    im.save(out)
'''


# ------------------------------------------------------------------ projmath
class TestProjmath(unittest.TestCase):
    def test_fit_keeps_every_point_inside_the_margin(self):
        V, _ = cf.quadruped(n=2)
        for az, el in ((0, 8), (90, 5), (135, 35), (0, 86), (180, -45)):
            d = PM.view_dir(az, el)
            c = 0.5 * (V.min(0) + V.max(0))
            dist = PM.fit_distance(V, c, d, 70, 36, (1664, 928), 0.07)
            view = {"matrix": PM.look_matrix(c, d, dist).tolist(), "lens": 70, "sensor": 36, "res": [1664, 928]}
            u, v, depth = PM.project(V, view)
            with self.subTest(az=az, el=el):
                self.assertTrue((depth > 0).all())
                self.assertGreaterEqual(u.min(), 0.035 - 1e-3)
                self.assertLessEqual(u.max(), 0.965 + 1e-3)
                self.assertTrue((v >= 0).all() and (v <= 1).all())
                self.assertGreater(max(1 - u.max(), u.min(), 1 - v.max(), v.min()), 0.03, "tight, not loose")

    def test_projection_of_known_points(self):
        view = {"matrix": PM.look_matrix([0, 0, 0], PM.view_dir(0, 0), 10).tolist(), "lens": 36, "sensor": 36,
                "res": [200, 100]}
        u, v, depth = PM.project(np.array([[0, 0, 0], [1, 0, 0], [0, 0, 1.0]]), view)
        np.testing.assert_allclose(depth, [10, 10, 10])
        np.testing.assert_allclose(u, [0.5, 0.6, 0.5])               # +X is to the right of a front view
        np.testing.assert_allclose(v, [0.5, 0.5, 0.7])               # v up, times the aspect
        self.assertEqual(PM.view_dir(0, 0).round(6).tolist(), [0, -1, 0])

    def test_facing_density_weights_blend_disagreement(self):
        view = {"matrix": PM.look_matrix([0, 0, 0], PM.view_dir(0, 0), 10).tolist(), "lens": 70, "sensor": 36,
                "res": [1664, 928]}
        P = np.zeros((3, 3))
        N = np.array([[0, -1, 0], [0, 1, 0], [1, 0, 0.0]])
        np.testing.assert_allclose(PM.facing(N, P, view), [1, -1, 0], atol=1e-9)
        dens = PM.density(np.array([10.0, 20.0]), view)
        self.assertAlmostEqual(dens[0] / dens[1], 2.0)
        w = PM.view_weights(np.array([1.0, 0.5, 1.0]), np.array([2.0, 2.0, 2.0]), np.array([1, 1, 0.5]),
                            np.array([True, True, False]), 2.0)
        np.testing.assert_allclose(w, [1.0, 0.6, 0.0])
        out, tot = PM.blend(np.array([[[1, 0, 0]], [[0, 0, 1.0]]]), np.array([[1.0], [1.0]]), 3)
        np.testing.assert_allclose(out, [[0.5, 0, 0.5]])
        dis, n = PM.disagreement(np.array([[[1, 1, 1.0]], [[0, 0, 0.0]]]), np.array([[1.0], [1.0]]))
        self.assertAlmostEqual(float(dis[0]), 0.5)
        self.assertEqual(int(n[0]), 2)

    def test_plan_views_presets_frames(self):
        V, _ = cf.quadruped(n=2)
        views = PM.plan_views(V, PM.PRESETS["default26"])
        self.assertEqual(len(views), 26)
        self.assertEqual(len(set(views)), 26)
        self.assertEqual({v["frame"] for v in views.values()}, {"all", "head", "legs"})
        head = [v for v in views.values() if v["frame"] == "head"][0]
        full = views["all_a000_e08"]
        self.assertLess(head["dist"], full["dist"], "a close-up is closer")
        self.assertEqual(len(PM.plan_views(V, PM.PRESETS["ring8"])), 8)
        with self.assertRaisesRegex(ValueError, "frame 'mane'"):
            PM.plan_views(V, [(0, 0, "mane")])
        masks = {"mane": V[:, 2] > 1.0}
        self.assertIn("mane_a000_e00", PM.plan_views(V, [(0, 0, "mane")], masks=masks))


# ------------------------------------------------------------------ project_paint steps
class PaintCase(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        bin_ = self.tmp / "bin"
        bin_.mkdir()
        self.blog, self.clog = self.tmp / "blender.log", self.tmp / "comfy.log"
        exe = make_exe(bin_, "blender", FAKE_PP_BLENDER)
        self.fake_comfy = bin_ / "fake_comfy.py"
        self.fake_comfy.write_text(FAKE_COMFY, encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"FILM_BLENDER": str(exe), "FAKE_BLENDER_LOG": str(self.blog),
                                                "FAKE_COMFY_LOG": str(self.clog),
                                                "FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock")})
        self.env.start()
        for k in ("FILM_AGENT", "FILM_LEDGER", "FILM_GPU_HELD", "FILM_GPU_QUEUE", "FILM_REVIEW_BUILD",
                  "FAKE_COMFY_FAIL", "FAKE_BLENDER_FAIL", "FAKE_PAINT_OFFSET"):
            os.environ.pop(k, None)
        self.comfy = mock.patch.object(pp, "COMFY", str(self.fake_comfy))
        self.comfy.start()
        V, F = cf.quadruped(n=2)
        self.glb = str(self.tmp / "beast_v01_clean.glb")
        mc.write_glb(self.glb, phoi.to_gltf(V), F)
        self.work = self.tmp / "paint_v01"
        self.ref = self.tmp / "concept.png"
        Image.new("RGB", (64, 64), (200, 30, 30)).save(self.ref)
        self.prompt = self.tmp / "p.txt"
        self.prompt.write_text("paint this exact sculpture as the creature of Picture 2", encoding="utf-8")
        self.ledger = str(self.tmp / "ledger.csv")

    def tearDown(self):
        self.comfy.stop()
        self.env.stop()
        super().tearDown()

    def pp(self, *argv):
        return helpers.run_main(pp.main, [str(a) for a in argv])

    def log(self, path):
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def ring(self):
        code, _, err = self.pp("plan", self.glb, "--work", self.work, "--views", "ring8")
        self.assertEqual(code, 0, err)
        return json.loads((self.work / "views.json").read_text(encoding="utf-8"))

    def to_paint(self):
        views = self.ring()
        for step in ("uv", "clay"):
            code, _, err = self.pp(step, self.glb, "--work", self.work)
            self.assertEqual(code, 0, err)
        return views


class TestPlanUvClay(PaintCase):
    def test_plan_views_json_and_refusals(self):
        views = self.ring()
        self.assertEqual(len(views), 8)
        v = views["all_a000_e10"]
        self.assertEqual((v["lens"], v["res"]), (70.0, [1664, 928]))
        self.assertEqual(len(v["matrix"]), 4)
        code, _, err = self.pp("plan", self.glb, "--work", self.work)
        self.assertEqual(code, 2)
        self.assertIn("exists", err)
        blend = self.tmp / "beast_v01_rig.blend"
        blend.write_bytes(b"x")
        code, _, err = self.pp("plan", blend, "--work", self.tmp / "w2")
        self.assertEqual(code, 2)
        self.assertIn("--mesh", err)
        code, so, err = self.pp("plan", blend, "--work", self.tmp / "w2", "--mesh", self.glb, "--views", "ring8")
        self.assertEqual(code, 0, err)
        own = self.tmp / "own.json"
        own.write_text(json.dumps([{"az": 10, "el": 5}, {"az": 30, "el": 5, "frame": "legs"}]))
        code, _, err = self.pp("plan", self.glb, "--work", self.tmp / "w3", "--views", own)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(json.loads((self.tmp / "w3" / "views.json").read_text())), 2)
        code, _, err = self.pp("plan", self.glb, "--work", self.tmp / "w4", "--views", "nope")
        self.assertEqual(code, 2)

    def test_uv_cpu_no_lock_clay_gpu_lock_cwd(self):
        self.ring()
        code, _, err = self.pp("uv", self.glb, "--work", self.work)
        self.assertEqual(code, 0, err)
        code, _, err = self.pp("clay", self.glb, "--work", self.work)
        self.assertEqual(code, 0, err)
        uv, clay = self.log(self.blog)
        self.assertIn("--model", uv["argv"])
        self.assertEqual(os.path.normcase(uv["cwd"]), os.path.normcase(str(self.work.resolve())))
        self.assertIsNone(uv["held"], "Smart UV is CPU only: no GPU lock")
        self.assertEqual(clay["held"], str(os.getpid()), "clay renders hold the GPU lock")
        self.assertIn(str(self.work / "beast_v01_uv.blend"), clay["argv"])
        self.assertEqual(len(list((self.work / "clay").glob("*.png"))), 8)
        code, so, _ = self.pp("clay", self.glb, "--work", self.work)
        self.assertIn("every view is rendered", so)
        self.assertEqual(len(self.log(self.blog)), 2)
        code, _, err = self.pp("uv", self.glb, "--work", self.work)
        self.assertEqual(code, 2)
        self.assertIn("exists", err)

    def test_blender_failure_is_exit_1(self):
        self.ring()
        os.environ["FAKE_BLENDER_FAIL"] = "uv"
        code, _, err = self.pp("uv", self.glb, "--work", self.work)
        self.assertEqual(code, 1)
        self.assertIn("cycles exploded", err)


class TestPaint(PaintCase):
    def paint(self, *extra):
        return self.pp("paint", self.glb, "--work", self.work, "--ref", self.ref, "--prompt-file", self.prompt,
                       "--ledger", self.ledger, *extra)

    def test_exact_comfy_argv_keep_models_lora_resume(self):
        views = self.to_paint()
        code, so, err = self.paint("--lora", "qwen-image-edit-2511-multiple-angles-lora.safetensors:0.7",
                                   "--seed", "7", "--review", "beast-paint")
        self.assertEqual(code, 0, err)
        calls = [c["argv"] for c in self.log(self.clog)]
        self.assertEqual(len(calls), 8)
        first = calls[0]
        self.assertEqual(first[:2], ["run", "qwen-edit"])
        for flag, val in (("--ref-mode", "vl"), ("--lightning", "8"), ("--seed", "7"), ("--ledger", self.ledger),
                          ("--lora", "qwen-image-edit-2511-multiple-angles-lora.safetensors:0.7"),
                          ("--review", "beast-paint"), ("--ref", str(self.ref.resolve()))):
            self.assertEqual(first[first.index(flag) + 1], val, flag)
        self.assertTrue(first[first.index("--image") + 1].endswith(os.path.join("clay_in", f"{list(views)[0]}.png")))
        self.assertTrue(all("--keep-models" in c for c in calls[:-1]))
        self.assertNotIn("--keep-models", calls[-1], "the last job frees the VRAM")
        with Image.open(self.work / "clay_in" / f"{list(views)[0]}.png") as im:
            self.assertEqual(im.mode, "RGB")
            self.assertEqual(im.getpixel((0, 0)), (255, 255, 255), "clay composited on white")
        code, so, _ = self.paint("--seed", "7")
        self.assertIn("8 of 8 views already painted, 0 to go", so)
        self.assertEqual(len(self.log(self.clog)), 8, "resumable: nothing painted twice")

    def test_stop_at_first_failure_and_free(self):
        views = self.to_paint()
        os.environ["FAKE_COMFY_FAIL"] = list(views)[2]
        code, _, err = self.paint()
        self.assertEqual(code, 1)
        self.assertIn("stopped here, nothing retried", err)
        argvs = [c["argv"] for c in self.log(self.clog)]
        self.assertEqual([a[0] for a in argvs], ["run", "run", "run", "free"])
        os.environ.pop("FAKE_COMFY_FAIL")
        code, so, err = self.paint()
        self.assertEqual(code, 0, err)
        self.assertIn("2 of 8 views already painted, 6 to go", so)

    def test_refusals(self):
        self.to_paint()
        os.environ["FILM_AGENT"] = "film-3d-artist"
        for argv, want in ((["--no-ledger"], "--no-ledger is for ad-hoc tests"),):
            code, _, err = self.pp("paint", self.glb, "--work", self.work, "--ref", self.ref, "--prompt-file",
                                   self.prompt, *argv)
            self.assertEqual(code, 2)
            self.assertIn(want, err)
        os.environ.pop("FILM_AGENT")
        for argv, want in ((["--prompt-file", self.prompt, "--ledger", self.ledger], "--ref"),
                           (["--ref", self.ref, "--ledger", self.ledger], "--prompt-file"),
                           (["--ref", self.ref, "--prompt-file", self.prompt], "needs --ledger"),
                           (["--ref", self.ref, "--prompt-file", self.tmp / "no.txt", "--ledger", self.ledger],
                            "no such prompt file")):
            with self.subTest(want=want):
                code, _, err = self.pp("paint", self.glb, "--work", self.work, *argv)
                self.assertEqual(code, 2, err)
                self.assertIn(want, err)
        self.assertEqual(self.log(self.clog), [])

    def test_dry_run_prints_and_runs_nothing(self):
        self.to_paint()
        code, so, err = self.paint("--dry-run")
        self.assertEqual(code, 0, err)
        self.assertEqual(so.count(" run qwen-edit "), 8)
        self.assertEqual(self.log(self.clog), [])
        self.assertFalse((self.work / "clay_in").exists())


class TestCheckBakeFill(PaintCase):
    def painted(self, offset="0"):
        views = self.to_paint()
        os.environ["FAKE_PAINT_OFFSET"] = offset
        code, _, err = self.pp("paint", self.glb, "--work", self.work, "--ref", self.ref, "--prompt-file",
                               self.prompt, "--ledger", self.ledger)
        self.assertEqual(code, 0, err)
        return views

    def test_check_iou_masks_low_views(self):
        views = self.painted(offset="45")
        code, so, err = self.pp("check", self.glb, "--work", self.work)
        self.assertEqual(code, 0, err)
        chk = json.loads((self.work / "check.json").read_text(encoding="utf-8"))
        self.assertEqual(len(chk["views"]), 8)
        good = chk["views"]["all_a045_e10"]
        self.assertGreater(good["iou"], 0.97)
        bad = chk["views"]["all_a000_e10"]
        self.assertLess(bad["iou"], 0.85)
        self.assertGreater(bad["extra"], 0.1)
        self.assertGreater(bad["missing"], 0.1)
        self.assertEqual(chk["low"], ["all_a000_e10"])
        self.assertNotIn("all_a000_e10", chk["use"])
        with Image.open(self.work / "masks" / "all_a045_e10.png") as im:
            m = np.asarray(im)
        self.assertEqual(m[60, 100], 255, "deep inside: full weight")
        self.assertEqual(m[60, 52], 0, "at the edge: no weight (erode)")
        self.assertTrue((self.work / "paint_sheet.png").is_file())
        self.assertIn("WARNING: 1 view(s) under IoU 0.85", so)
        code, _, err = self.pp("check", self.glb, "--work", self.work)
        self.assertEqual(code, 2)
        self.assertIn("exists", err)

    def test_bake_then_fill(self):
        self.painted()
        self.assertEqual(self.pp("check", self.glb, "--work", self.work)[0], 0)
        code, so, err = self.pp("bake", self.glb, "--work", self.work, "--reach", "8")
        self.assertEqual(code, 0, err)
        bake = self.log(self.blog)[-1]
        self.assertEqual(bake["held"], str(os.getpid()), "the bake holds the GPU lock")
        self.assertEqual(bake["argv"][bake["argv"].index("--use") + 1].count(",") + 1, 8)
        rep = json.loads((self.work / "tex" / "fill_report.json").read_text(encoding="utf-8"))
        self.assertAlmostEqual(rep["covered_pct"], 100 * 16 / 48, places=1)
        self.assertAlmostEqual(rep["filled_nearest_pct"], 100 * 8 / 48, places=1)
        self.assertAlmostEqual(rep["filled_island_mean_pct"], 100 * 24 / 48, places=1)
        with Image.open(self.work / "tex" / "albedo.png") as im:
            self.assertEqual(im.getpixel((40, 10)), (200, 50, 50), "island mean of the covered texels")
            self.assertEqual(im.getpixel((60, 10)), (200, 50, 50), "outside every island: left as baked")
        code, _, err = self.pp("bake", self.glb, "--work", self.work)
        self.assertEqual(code, 2)
        self.assertIn("albedo.png exists", err)

    def test_bake_no_cpu_flag_and_seed_mismatch(self):
        self.painted()
        self.assertEqual(self.pp("check", self.glb, "--work", self.work)[0], 0)
        code, _, err = self.pp("bake", self.glb, "--work", self.work, "--seed", "3")
        self.assertEqual(code, 2)
        self.assertIn("seed", err)
        code, _, err = self.pp("bake", self.glb, "--work", self.work, "--cpu", "--tex-size", "1024")
        self.assertEqual(code, 2)                           # #160: no CPU render, the flag is gone (paintproj refuses it)
        self.assertIn("--cpu", err)
        code, _, err = self.pp("bake", self.glb, "--work", self.work, "--tex-size", "1024")
        self.assertEqual(code, 0, err)
        bake = self.log(self.blog)[-1]
        self.assertEqual(bake["held"], str(os.getpid()))
        self.assertNotIn("--cpu", bake["argv"])
        self.assertEqual(bake["argv"][bake["argv"].index("--size") + 1], "1024")

    def test_fill_alone(self):
        tex = self.tmp / "tex"
        tex.mkdir()
        Image.new("RGB", (10, 10), (0, 0, 0)).save(tex / "albedo_raw.png")
        Image.new("L", (10, 10), 0).save(tex / "coverage_raw.png")
        Image.new("L", (10, 10), 255).save(tex / "island.png")
        rep = pp.fill(str(tex), 0.12, 4)
        self.assertEqual((rep["covered_pct"], rep["filled_island_mean_pct"]), (0.0, 100.0))


class TestRunAndStatus(PaintCase):
    def test_run_resumes_and_status(self):
        code, so, err = self.pp("run", self.glb, "--work", self.work, "--views", "ring8", "--ref", self.ref,
                                "--prompt-file", self.prompt, "--ledger", self.ledger)
        self.assertEqual(code, 0, err)
        self.assertTrue((self.work / "tex" / "albedo.png").is_file())
        modes = [c["argv"][c["argv"].index("--mode") + 1] for c in self.log(self.blog)]
        self.assertEqual(modes, ["uv", "clay", "bake"])
        code, so, err = self.pp("run", self.glb, "--work", self.work, "--ref", self.ref, "--prompt-file",
                                self.prompt, "--ledger", self.ledger)
        self.assertEqual(code, 0, err)
        for step in ("plan", "uv", "check", "bake"):
            self.assertIn(f"run: {step} done, skipped", so)
        self.assertEqual(len(self.log(self.blog)), 3, "nothing ran twice")
        code, so, _ = self.pp("status", self.glb, "--work", self.work)
        self.assertEqual(code, 0)
        self.assertNotIn("todo", so)


class TestScripts(unittest.TestCase):
    def test_paintproj_compiles_and_refuses_overwrites(self):
        src = (helpers.TOOLS / "blender" / "paintproj.py").read_text(encoding="utf-8")
        compile(src, "paintproj.py", "exec")
        for must in ("refusing:", "smart_project", 'bake(type="EMIT")', "pose_position", "disagreement"):
            self.assertIn(must, src)


if __name__ == "__main__":
    unittest.main()
