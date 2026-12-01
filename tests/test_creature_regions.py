"""Phôi là chính (issue #97): regions of a creature blank by distance to the core body (tools/blender/phoi.py) and
blender.py mesh-regions end to end, on synthetic meshes (tests/creature_fixtures.py). numpy + scipy, no Blender."""
import json, os, unittest
from unittest import mock

import numpy as np

import helpers
import creature_fixtures as cf

P = helpers.load("blender/phoi.py", "film_phoi_regions")
mc = helpers.load("blender/meshcheck.py", "film_meshcheck_regions")
bl = helpers.load("blender/blender.py", "film_blender_cli_regions")


def rod_on_sphere():
    """A sphere-ish blob (a 0.6 m box) with a thin rod (0.02 m, 0.4 m long) standing on top."""
    return cf.join([cf.grid_box((-0.3, -0.3, 0.0), (0.3, 0.3, 0.6), 8),
                    cf.grid_box((-0.01, -0.01, 0.58), (0.01, 0.01, 1.0), 8)])


class TestTopology(unittest.TestCase):
    def test_axes_round_trip(self):
        V = np.array([[1.0, 2.0, 3.0]])
        np.testing.assert_allclose(P.from_gltf(V), [[1.0, -3.0, 2.0]])
        np.testing.assert_allclose(P.to_gltf(P.from_gltf(V)), V)

    def test_keep_islands(self):
        V, F = cf.quadruped(hair=False, tail=False, debris=True, n=2)
        keep, dropped, dverts = P.keep_islands(V, F, 0.06)
        self.assertEqual((dropped, dverts), (1, 8), "the debris box goes, legs (separate boxes) stay")
        keep0, d0, _ = P.keep_islands(V, F, 0.0)
        self.assertEqual(d0, 0)
        self.assertTrue(keep0.all())
        keep9, d9, _ = P.keep_islands(V, F, 0.45)
        self.assertGreater(d9, 0, "only the largest part is always kept")
        self.assertTrue(keep9.any())


class TestCoreDistance(unittest.TestCase):
    def test_rod_far_body_near_positions_untouched(self):
        V, F = rod_on_sphere()
        V0 = V.copy()
        d, root, info = P.core_distance(V, F, voxel=0.01, radius=0.05)
        np.testing.assert_array_equal(V, V0)
        body = V[:, 2] < 0.55
        tip = V[:, 2] > 0.9
        self.assertLess(float(d[body].max()), 0.04, "box corners: r * (sqrt(3) - 1) off the opened core")
        self.assertLess(float(np.median(d[body])), 0.005)
        self.assertGreater(float(d[tip].min()), 0.3)
        self.assertLess(float(np.abs(root[tip][:, 2] - 0.6).max()), 0.03, "the rod's root is on the body top")
        np.testing.assert_allclose(root[d == 0], V[d == 0])
        self.assertGreater(info["fill_ratio"], 2)
        self.assertEqual(info["notes"], [])

    def test_guards(self):
        V, F = rod_on_sphere()
        with self.assertRaisesRegex(ValueError, "M voxels"):
            P.core_distance(V, F, voxel=0.001, radius=0.05, max_voxels=1e6)
        with self.assertRaisesRegex(ValueError, "radius"):
            P.core_distance(V, F, radius=0)
        d, _, info = P.core_distance(V, F, voxel=0.2, radius=5.0)
        self.assertTrue(any("thicker than the whole body" in n for n in info["notes"]))
        self.assertLess(float(d.max()), 0.2 + 1e-9, "core = the whole solid: d only within one voxel")

    def test_auto_voxel(self):
        V, _ = rod_on_sphere()
        self.assertAlmostEqual(P.auto_voxel(V, 0.075), max(1.0 / 400, 0.075 / 4))


class TestRegionsAndClumps(unittest.TestCase):
    def setUp(self):
        self.V, self.F = cf.quadruped(n=6)
        self.d, self.root, _ = P.core_distance(self.V, self.F, voxel=0.01, radius=0.05)

    def test_default_spec_body_and_thin(self):
        label, names, chain = P.regions(self.V, self.d, {"thin": 0.04})
        self.assertEqual(names, ["body", "thin"])
        self.assertEqual(chain, [False, True])
        hair = (self.V[:, 2] > 1.2)
        self.assertTrue((label[hair] == 1).all(), "hair tips are thin")
        legs = (self.V[:, 2] < 0.3)
        self.assertTrue((label[legs] == 0).all(), "legs are thick enough to be body")

    def test_zones_box_and_near(self):
        spec = {"thin": 0.04, "zones": [{"name": "mane", "box": {"y": [-0.7, -0.1], "z": [0.9, 2]}},
                                        {"name": "tuft", "near": [0, 1.5, 0.8, 0.3], "chain": False}]}
        label, names, chain = P.regions(self.V, self.d, spec)
        self.assertEqual(names, ["body", "mane", "tuft", "thin"])
        self.assertEqual(chain, [False, True, False, True])
        self.assertTrue((label[self.V[:, 2] > 1.2] == 1).all())
        self.assertTrue((label[(self.V[:, 1] > 1.45) & (self.d > 0.04)] == 2).all())

    def test_zone_errors(self):
        for bad, want in (({"zones": [{"name": "x"}]}, "exactly one of box or near"),
                          ({"zones": [{"name": "body", "near": [0, 0, 0, 1]}]}, "not body or thin"),
                          ({"zones": [{"name": "a", "box": {"q": [0, 1]}}]}, "keys x, y, z"),
                          ({"zones": [{"name": "a", "box": {"x": [1, 0]}}]}, "lo < hi"),
                          ({"zones": [{"name": "a", "near": [0, 0, 0, -1]}]}, "radius > 0"),
                          ({"thin": 0}, "thin must be > 0"),
                          ({"zones": [{"name": "a", "near": [0, 0, 0, 1]}, {"name": "a", "near": [0, 0, 0, 1]}]},
                           "unique")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, want):
                P.parse_zones(bad)

    def test_clumps_one_per_rod_and_cap(self):
        label, names, chain = P.regions(self.V, self.d, {"thin": 0.04})
        clump, counts = P.clumps(self.V, self.F, label, self.root, chain, spacing=0.1)
        self.assertEqual(counts, {1: 10}, "9 hair rods + the tail")
        tips = np.nonzero(self.V[:, 2] > 1.3)[0]
        self.assertEqual(len(np.unique(clump[tips])), 9)
        self.assertTrue((clump[label == 0] == -1).all())
        clump3, counts3 = P.clumps(self.V, self.F, label, self.root, chain, spacing=0.1, max_clumps=3)
        self.assertEqual(counts3, {1: 3})
        merged = P.merge_clumps(clump, self.root, label == 1, 2)
        self.assertEqual(len(np.unique(merged[merged >= 0])), 2)

    def test_kmeans(self):
        X = np.concatenate([np.zeros((10, 3)), np.ones((10, 3)) * 5])
        c, lab = P.kmeans(X, 2)
        self.assertEqual(len(set(lab[:10])), 1)
        self.assertNotEqual(lab[0], lab[-1])

    def test_guess_landmarks_quadruped(self):
        label, names, _ = P.regions(self.V, self.d, {"thin": 0.04})
        lm = P.guess_landmarks(self.V, self.d, 0.04, names)
        self.assertEqual(P.validate_landmarks(lm, (self.V.min(0), self.V.max(0))), [])
        self.assertEqual(len(lm["limbs"]), 4)
        self.assertEqual(sorted(l["name"] for l in lm["limbs"]), ["leg_BL", "leg_BR", "leg_FL", "leg_FR"])
        sp = np.array(lm["spine"])
        self.assertGreater(np.ptp(sp[:, 1]), 1.2, "spine along the long (y) axis")
        self.assertLess(sp[0][1], sp[-1][1], "head end (front, -Y, higher) first")
        self.assertTrue(lm["guess"] and lm["head"]["guess"])
        self.assertEqual(lm["chains"]["regions"], ["thin"])
        for L in lm["limbs"]:
            self.assertAlmostEqual(L["joints"][-1][2], 0.0, places=6)


class TestWriteGlb(helpers.TmpDirCase, unittest.TestCase):
    def test_round_trip_colours_uv_texture(self):
        V, F = cf.grid_box((0, 0, 0), (1, 1, 1), 2)
        cols = np.tile([[1.0, 0.0, 0.0]], (len(V), 1))
        p = self.tmp / "c.glb"
        n = mc.write_glb(p, V, F, colors=cols)
        self.assertEqual(n, p.stat().st_size)
        V2, F2, info = mc.read_glb(p)
        np.testing.assert_allclose(V2, V, atol=1e-6)
        self.assertEqual(F2.tolist(), F.tolist())
        gltf, binary = mc.load_glb(p)
        prim = gltf["meshes"][0]["primitives"][0]
        c = mc.accessor(gltf, binary, prim["attributes"]["COLOR_0"])
        self.assertEqual(c[0].tolist(), [255, 0, 0, 255])
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), (10, 20, 30)).save(buf, "PNG")
        uv = np.zeros((len(V), 2))
        mc.write_glb(self.tmp / "t.glb", V, F, uv=uv, normals=np.tile([0, 0, 1.0], (len(V), 1)),
                     texture_png=buf.getvalue())
        gltf, binary = mc.load_glb(self.tmp / "t.glb")
        self.assertEqual(gltf["images"][0]["mimeType"], "image/png")
        self.assertEqual(gltf["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]["index"], 0)
        self.assertIn("TEXCOORD_0", gltf["meshes"][0]["primitives"][0]["attributes"])
        self.assertEqual(mc.read_glb(self.tmp / "t.glb")[2]["textures"], 1)
        for kw, want in (({"texture_png": buf.getvalue()}, "needs uv"), ({"colors": np.zeros((2, 3))}, "colors"),
                         ({"uv": np.zeros((2, 2)), "texture_png": b"nope"}, "uv: expected")):
            with self.subTest(kw=list(kw)), self.assertRaisesRegex(ValueError, want):
                mc.write_glb(self.tmp / "x.glb", V, F, **kw)
        with self.assertRaisesRegex(ValueError, "past the vertices"):
            mc.write_glb(self.tmp / "x.glb", V, F + 100)


class TestMeshRegionsCli(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        V, F = cf.quadruped(n=6)
        self.glb = str(self.tmp / "beast_v01_clean.glb")
        mc.write_glb(self.glb, P.to_gltf(V), F)
        self.V = V
        self.env = mock.patch.dict(os.environ, {"FILM_BLENDER": str(self.tmp / "no-blender"),
                                                "FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock")})
        self.env.start()
        os.environ.pop("FILM_REVIEW_BUILD", None)

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def cli(self, *argv):
        return helpers.run_main(bl.main, [str(a) for a in argv])

    def test_end_to_end_files(self):
        out = self.tmp / "regions_v01"
        zones = self.tmp / "zones.json"
        zones.write_text(json.dumps({"zones": [{"name": "mane", "box": {"y": [-0.7, -0.1], "z": [0.9, 2]}}]}))
        code, so, err = self.cli("mesh-regions", self.glb, "--out", out, "--voxel", "0.01", "--radius", "0.05",
                                 "--thin", "0.04", "--zones", zones, "--spacing", "0.1")
        self.assertEqual(code, 0, err)
        for f in ("regions.npz", "regions.json", "regions_preview.glb", "regions_sheet.png", "landmarks_guess.json"):
            self.assertTrue((out / f).is_file(), f)
        self.assertFalse((out / bl.CLAIM).exists())
        z = np.load(out / "regions.npz")
        self.assertEqual([str(x) for x in z["names"]], ["body", "mane", "thin"])
        self.assertEqual(str(z["axes"]), "blender_zup")
        self.assertEqual(len(z["V"]), len(self.V))
        np.testing.assert_allclose(np.sort(z["V"], axis=0), np.sort(self.V, axis=0), atol=1e-6)
        rep = json.loads((out / "regions.json").read_text(encoding="utf-8"))
        self.assertEqual([r["name"] for r in rep["regions"]], ["body", "mane", "thin"])
        self.assertEqual(rep["regions"][1]["clumps"], 9)
        self.assertEqual(rep["params"]["voxel"], 0.01)
        lm = json.loads((out / "landmarks_guess.json").read_text(encoding="utf-8"))
        self.assertEqual(len(lm["limbs"]), 4)
        pv, pf, _ = mc.read_glb(out / "regions_preview.glb")
        self.assertEqual(len(pf), len(z["F"]))
        self.assertIn("region 1 mane:", so)
        code, _, err = self.cli("mesh-regions", self.glb, "--out", out)
        self.assertEqual(code, 2)
        self.assertIn("is not empty", err)

    def test_dry_run_and_refusals(self):
        out = self.tmp / "r"
        code, so, err = self.cli("mesh-regions", self.glb, "--out", out, "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("no Blender, no GPU", so)
        self.assertFalse(out.exists())
        bad = self.tmp / "z.json"
        bad.write_text(json.dumps({"zones": [{"name": "x"}]}))
        for argv, want in (((self.tmp / "none.glb",), "no such file"), ((self.glb, "--voxel", "big"), "--voxel 'big'"),
                           ((self.glb, "--voxel", "0.0001"), "M voxels"), ((self.glb, "--radius", "0"), "must be > 0"),
                           ((self.glb, "--zones", bad), "exactly one of box or near"),
                           ((self.glb, "--zones", self.tmp / "nope.json"), "cannot read"),
                           ((self.glb, "--max-clumps", "0"), "--max-clumps")):
            with self.subTest(argv=argv):
                code, _, err = self.cli("mesh-regions", *argv, "--out", out)
                self.assertEqual(code, 2, err)
                self.assertIn(want, err)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
