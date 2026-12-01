"""Phôi là chính (issue #97): blender.py mesh-clean with a fake Blender (report, warnings, GPU lock only with
--turntable) and mesh-prep --kind creature|prop|auto (a creature keeps the blank: no voxel remesh, no QuadriFlow)."""
import json, os, unittest

import numpy as np

import helpers
import creature_fixtures as cf
from creature_fake import CreatureCliMixin
from test_blender_mesh import MESH_FAKE, concept_png, tetra
from test_blender import FAKE, make_exe

P = helpers.load("blender/phoi.py", "film_phoi_clean")
mc = helpers.load("blender/meshcheck.py", "film_meshcheck_clean")
bl = helpers.load("blender/blender.py", "film_blender_cli_clean")


class CleanCase(CreatureCliMixin, helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.noff = __import__("unittest.mock", fromlist=["patch"]).patch.object(bl, "ffmpeg_path", lambda: None)
        self.noff.start()
        V, F = cf.quadruped(hair=False, tail=False, n=2)
        tV, tF = tetra(at=(3, 0, 0), s=0.05)
        allV, allF = cf.join([(P.to_gltf(V), F), (tV, tF)])
        self.raw = str(self.tmp / "beast_raw_v01.glb")
        mc.write_glb(self.raw, allV, allF)
        self.cleanglb = str(self.tmp / "clean_in.glb")
        mc.write_glb(self.cleanglb, P.to_gltf(V), F)
        self.concept = concept_png(self.tmp / "concept.png")
        self.out = self.tmp / "clean_v01"

    def tearDown(self):
        self.noff.stop()
        super().tearDown()

    def cli(self, *argv):
        return helpers.run_main(bl.main, [str(a) for a in argv])


class TestMeshClean(CleanCase):
    def test_happy_path_report_no_gpu_lock(self):
        os.environ["FAKE_CLEAN_GLB"] = self.cleanglb
        os.environ["FAKE_REMOVED"] = "4"
        code, so, err = self.cli("mesh-clean", self.raw, "--out", self.out, "--concept", self.concept)
        self.assertEqual(code, 0, err)
        (call,) = self.calls()
        self.assertTrue(call[call.index("-P") + 1].endswith("meshclean.py"))
        rest = call[call.index("--") + 1:]
        self.assertEqual([rest[rest.index(k) + 1] for k in ("--name", "--min-island", "--merge-dist", "--hole-sides")],
                         ["beast_v01", "0.002", "3e-05", "24"])
        for f in ("clean_report.json", "clean.json", "beast_v01_clean.glb", "beast_v01_clean.blend", "compare.png",
                  "silhouette_raw.png", "silhouette_clean.png"):
            self.assertTrue((self.out / f).is_file(), f)
        self.assertFalse((self.out / bl.CLAIM).exists())
        self.assertFalse((self.out / "turntable").exists())
        rep = json.loads((self.out / "clean_report.json").read_text(encoding="utf-8"))
        self.assertIsNone(rep["clean"]["blender"]["env_gpu_held"], "no GPU lock without --turntable")
        self.assertEqual(rep["dropped_share"], 0.04)
        self.assertGreater(rep["iou_raw_clean"], 0.98, "the debris is far off: raw and clean match pixel for pixel")
        self.assertTrue(0 < rep["silhouette"]["clean"]["iou"] <= 1, "IoU against --concept")
        self.assertFalse([w for w in rep["warnings"] if not w.startswith("clean vs concept:")], rep["warnings"])
        self.assertIn("raw vs clean: silhouette IoU", so)
        self.assertIn("mesh-clean beast_v01 ->", so)
        code, _, err = self.cli("mesh-clean", self.raw, "--out", self.out)
        self.assertEqual(code, 2)
        self.assertIn("is not empty", err)

    def test_warnings_dropped_share_shape_and_shift(self):
        V, F = cf.quadruped(hair=False, tail=False, n=2)
        body_only = str(self.tmp / "body.glb")
        mc.write_glb(body_only, P.to_gltf(V[:]), F[:len(F) // 3])
        os.environ.update(FAKE_CLEAN_GLB=body_only, FAKE_REMOVED="30", FAKE_SHIFT="0.5")
        code, so, err = self.cli("mesh-clean", self.raw, "--out", self.out, "--no-fill", "--merge-dist", "1e-4")
        self.assertEqual(code, 0, err)
        rep = json.loads((self.out / "clean_report.json").read_text(encoding="utf-8"))
        text = " | ".join(rep["warnings"])
        self.assertIn("dropped 30.0% of the vertices", text)
        self.assertIn("shape changed", text)
        self.assertIn("a kept vertex moved 0.5", text)
        self.assertIn("WARNING: shape changed", so)
        rest = self.calls()[0]
        self.assertEqual(rest[rest.index("--hole-sides") + 1], "0", "--no-fill")

    def test_only_the_turntable_takes_the_gpu_lock(self):
        os.environ["FAKE_CLEAN_GLB"] = self.cleanglb
        code, so, err = self.cli("mesh-clean", self.raw, "--out", self.out, "--turntable", "--frames", "3")
        self.assertEqual(code, 0, err)
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1][calls[1].index("-P") + 1].endswith("scene.py"))
        rep = json.loads((self.out / "clean_report.json").read_text(encoding="utf-8"))
        self.assertIsNone(rep["clean"]["blender"]["env_gpu_held"], "meshclean.py is CPU work: no GPU lock (#115)")
        tt_info = json.loads((self.out / "turntable" / "render.json").read_text(encoding="utf-8"))
        self.assertEqual(tt_info["env_gpu_held"], str(os.getpid()), "the turntable render holds the GPU lock")
        self.assertTrue((self.out / "turntable" / "still_front.png").is_file())
        self.assertEqual(rep["files"]["turntable"], "turntable/")

    def test_dry_run_refusals_failure(self):
        code, so, err = self.cli("mesh-clean", self.raw, "--out", self.out, "--dry-run", "--turntable")
        self.assertEqual(code, 0, err)
        self.assertIn("meshclean.py -- --glb", so)
        self.assertIn("then (GPU lock): turntable", so)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.out.exists())
        for extra, want in ((["--min-island", "0.7"], "--min-island"), (["--hole-sides", "-1"], "--hole-sides"),
                            (["--merge-dist", "5"], "--merge-dist"), (["--frames", "1"], "--frames"),
                            (["--stills", "top"], "--stills"), (["--concept", self.tmp / "no.png"], "--concept")):
            with self.subTest(extra=extra):
                code, _, err = self.cli("mesh-clean", self.raw, "--out", self.out, *extra)
                self.assertEqual(code, 2, err)
                self.assertIn(want, err)
        os.environ["FAKE_BLENDER_FAIL"] = "early"
        code, _, err = self.cli("mesh-clean", self.raw, "--out", self.out)
        self.assertEqual(code, 1)
        self.assertIn("bmesh exploded", err)
        self.assertFalse((self.out / "clean_report.json").exists())

    def test_gpu_label_names_the_glb(self):
        import argparse
        for cmd, kw in (("mesh-clean", {"glb": "a/than_v01.glb"}), ("auto-rig", {"src": "x/than_v01_clean.blend"})):
            self.assertIn("than_v01", bl.gpu_label(argparse.Namespace(cmd=cmd, **kw)))


class TestMeshPrepKind(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "argv.log"
        exe = make_exe(self.bin, "blender", MESH_FAKE + FAKE)
        self.env = __import__("unittest.mock", fromlist=["patch"]).patch.dict(
            os.environ, {"FILM_BLENDER": str(exe), "FAKE_BLENDER_LOG": str(self.log),
                         "FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock")})
        self.env.start()
        V, F = cf.grid_box((0, 0, 0), (1, 1, 1), 2)
        (self.tmp / "characters" / "loc").mkdir(parents=True)
        self.creature = str(self.tmp / "characters" / "loc" / "loc_raw_v01.glb")
        self.prop = str(self.tmp / "props" / "cup_raw_v01.glb")
        os.makedirs(os.path.dirname(self.prop))
        for p in (self.creature, self.prop):
            mc.write_glb(p, V, F)

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def dry(self, glb, *extra):
        code, so, err = helpers.run_main(bl.main, ["mesh-prep", glb, "--out", str(self.tmp / "o"), "--dry-run",
                                                   *extra])
        self.assertEqual(code, 0, err)
        return so

    def test_auto_creature_prop_and_explicit_flags(self):
        so = self.dry(self.creature)
        self.assertIn("kind creature (path has characters/)", so)
        self.assertIn("--voxel 0 --quad-faces 0", so)
        so = self.dry(self.prop)
        self.assertIn("kind prop (auto)", so)
        self.assertIn("--voxel auto --quad-faces 20000", so)
        so = self.dry(self.prop, "--kind", "creature")
        self.assertIn("kind creature (--kind)", so)
        self.assertIn("--voxel 0 --quad-faces 0", so)
        so = self.dry(self.creature, "--kind", "prop")
        self.assertIn("--voxel auto --quad-faces 20000", so)
        so = self.dry(self.creature, "--voxel", "0.01", "--quad-faces", "5000")
        self.assertIn("--voxel 0.01 --quad-faces 5000", so, "explicit flags win over the kind")
        so = self.dry(self.creature, "--decimate", "8000")
        self.assertIn("--voxel 0 --quad-faces 0 --min-island 0.002 --decimate 8000", so)
        self.assertEqual(self.log.exists(), False)

    def test_creature_report_next(self):
        out = self.tmp / "prep_v01"
        code, so, err = helpers.run_main(bl.main, ["mesh-prep", self.creature, "--out", str(out), "--no-turntable"])
        self.assertEqual(code, 0, err)
        rep = json.loads((out / "mesh_report.json").read_text(encoding="utf-8"))
        self.assertEqual((rep["params"]["kind"], rep["params"]["voxel"], rep["params"]["quad_faces"]),
                         ("creature", "0", 0))
        self.assertIn("mesh-clean", rep["next"])
        self.assertIn("project_paint.py", rep["next"])

if __name__ == "__main__":
    unittest.main()
