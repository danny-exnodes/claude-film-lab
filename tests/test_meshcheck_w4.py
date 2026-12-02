"""mesh-check additions of wave 4: perspective silhouette IoU with a yaw search and a porosity measure (#167),
vertex colours sRGB-encoded once/twice detected and fixed without a re-bake (#146). Tiny GLBs written by the test."""
import json, os, unittest

import numpy as np
from PIL import Image

import helpers

mc = helpers.load("blender/meshcheck.py", "film_meshcheck_w4")
bl = helpers.load("blender/blender.py", "film_blender_cli_mcw4")


def box(lo=(-0.5, -0.5, -0.5), hi=(0.5, 0.5, 0.5), n=1):
    """A closed box, each face n x n quads (two triangles each), glTF axes."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    V, F = [], []
    for ax in range(3):
        for side in (0, 1):
            u, v = [a for a in range(3) if a != ax]
            base = len(V)
            for i in range(n + 1):
                for j in range(n + 1):
                    p = np.zeros(3)
                    p[ax] = (lo, hi)[side][ax]
                    p[u] = lo[u] + (hi[u] - lo[u]) * i / n
                    p[v] = lo[v] + (hi[v] - lo[v]) * j / n
                    V.append(p)
            for i in range(n):
                for j in range(n):
                    a = base + i * (n + 1) + j
                    b, c, d = a + 1, a + n + 2, a + n + 1
                    F += [[a, b, c], [a, c, d]]
    return np.array(V), np.array(F)


def frustum_view_mask(V, F, fov, size=256):
    """A 'concept image' of the mesh: the perspective silhouette itself, saved as a picture (white background)."""
    return mc.silhouette_persp(V, F, fov=fov, size=size)


class TestPerspective(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        # a deep wedge: wide and tall at the back (z = -2), small at the front (z = +2). Orthographic from +Z shows
        # only the big back face; a 60 degree camera sees the near small face much larger than the far one.
        b = np.array([[-1, -1, -2], [1, -1, -2], [1, 1, -2], [-1, 1, -2]], float)
        f = np.array([[-0.25, -1, 2], [0.25, -1, 2], [0.25, -0.5, 2], [-0.25, -0.5, 2]], float)
        self.V = np.vstack([b, f])
        self.F = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                           [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
        self.glb = str(self.tmp / "wedge_raw_v01.glb")
        mc.write_glb(self.glb, self.V, self.F)

    def concept(self, mask, name="concept.png"):
        p = self.tmp / name
        Image.fromarray(np.where(mask, 40, 255).astype(np.uint8)).convert("RGB").save(p)
        return str(p)

    def test_perspective_matches_a_perspective_concept_where_orthographic_does_not(self):
        truth = mc.silhouette_persp(self.V, self.F, fov=60.0)
        ortho = mc.compare(truth, mc.silhouette(self.V, self.F, "front"))
        persp, mask = mc.compare_persp(truth, self.V, self.F, 60.0)
        self.assertGreater(persp["iou"], 0.98)
        self.assertLess(ortho["iou"], persp["iou"] - 0.03, "the orthographic silhouette is a different shape")
        self.assertEqual((persp["fov"], persp["yaw"], persp["view"]), (60.0, 0.0, "front"))
        self.assertEqual(mask.shape, truth.shape)
        far = mc.silhouette_persp(self.V, self.F, fov=2.0)       # a long lens tends to the orthographic view
        self.assertGreater(mc.compare(far, mc.silhouette(self.V, self.F, "front"))["iou"], 0.97)
        with self.assertRaises(ValueError):
            mc.silhouette_persp(self.V, self.F, fov=0.5)

    def test_yaw_search_finds_the_turn(self):
        V, F = box((-1, -0.5, -0.2), (1, 0.5, 0.2))             # a slab: its silhouette changes with the yaw
        truth = mc.silhouette_persp(V, F, fov=40.0, yaw=30.0)
        self.assertEqual(mc.yaw_list(40, 10), [0.0, 10.0, -10.0, 20.0, -20.0, 30.0, -30.0, 40.0, -40.0])
        self.assertEqual(mc.yaw_list(0), [0.0])
        best, _ = mc.compare_persp(truth, V, F, 40.0, mc.yaw_list(40, 10))
        self.assertEqual(abs(best["yaw"]), 30.0, "the slab is symmetric: +30 and -30 look alike (mirrored)")
        self.assertGreater(best["iou"], 0.98)
        self.assertEqual(len(best["searched"]), 9)
        zero, _ = mc.compare_persp(truth, V, F, 40.0, [0.0])
        self.assertLess(zero["iou"], best["iou"] - 0.05)

    def test_cli_fov_yaw_and_old_report_unchanged(self):
        truth = mc.silhouette_persp(self.V, self.F, fov=60.0)
        c = self.concept(truth)
        code, so, err = helpers.run_main(bl.main, ["mesh-check", self.glb, "--concept", c, "--json",
                                                   str(self.tmp / "old.json")])
        self.assertEqual(code, 0, err)
        old = json.loads((self.tmp / "old.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(old), ["concept", "glb", "glb_info", "glb_sha256", "silhouette", "stats", "tool",
                                       "view", "warnings"], "no new key without the new flags")
        code, so, err = helpers.run_main(bl.main, ["mesh-check", self.glb, "--concept", c, "--fov", "60",
                                                   "--yaw-search", "20:10", "--porosity", "--json",
                                                   str(self.tmp / "new.json"), "--sheet", str(self.tmp / "s.png")])
        self.assertEqual(code, 0, err)
        new = json.loads((self.tmp / "new.json").read_text(encoding="utf-8"))
        self.assertEqual({k: new[k] for k in old if k != "warnings"}, {k: old[k] for k in old if k != "warnings"})
        self.assertGreater(new["perspective"]["iou"], 0.97)
        self.assertEqual(len(new["perspective"]["searched"]), 5)
        self.assertEqual(new["porosity"]["score"], 0.0)
        self.assertIn("perspective fov 60", so)
        self.assertTrue((self.tmp / "s.png").is_file())
        for argv, text in ((["--fov", "60"], "--fov needs --concept"), (["--concept", c, "--yaw-search", "10"],
                                                                        "--yaw-search needs --fov"),
                           (["--concept", c, "--fov", "300"], "--fov must"),
                           (["--concept", c, "--fov", "40", "--yaw-search", "x"], "--yaw-search")):
            code, _, err = helpers.run_main(bl.main, ["mesh-check", self.glb, *argv])
            self.assertEqual(code, 2, argv)
            self.assertIn(text, err)


class TestPorosity(unittest.TestCase):
    def test_closed_box_is_zero_and_holes_count_where_they_are(self):
        V, F = box(n=6)
        closed = mc.porosity(V, F, {"front": mc.silhouette(V, F, "front")})
        self.assertEqual((closed["score"], closed["open_edge_share"], closed["silhouette_holes"]["front"]), (0.0, 0.0, 0.0))
        # punch a window through the +Z and -Z faces near the top (y > 0.2): a see-through hole in the front view
        cen = V[F].mean(1)
        hole = (np.abs(np.abs(cen[:, 2]) - 0.5) < 1e-9) & (cen[:, 1] > 0.2) & (np.abs(cen[:, 0]) < 0.2)
        Fh = F[~hole]
        por = mc.porosity(V, Fh, {"front": mc.silhouette(V, Fh, "front", min_part=0),
                                  "side": mc.silhouette(V, Fh, "side", min_part=0)})
        self.assertGreater(por["open_edge_share"], 0.0)
        self.assertGreater(por["silhouette_holes"]["front"], 0.02)
        self.assertEqual(por["silhouette_holes"]["side"], 0.0, "from the side the window does not show")
        self.assertEqual(por["score"], max(por["open_edge_len_share"], por["silhouette_holes"]["front"]))
        self.assertEqual(len(por["bands"]), 5)
        self.assertEqual(sum(b["open_edges"] for b in por["bands"]), int(round(por["open_edge_share"] * len(
            np.unique(np.sort(np.concatenate([mc.weld(V, Fh)[1][:, [0, 1]], mc.weld(V, Fh)[1][:, [1, 2]],
                                              mc.weld(V, Fh)[1][:, [2, 0]]]), axis=1), axis=0)))))
        a_hole = mc.porosity(V, F[~((np.abs(cen[:, 2] - 0.5) < 1e-9) & (cen[:, 1] > 0.2))])
        self.assertGreater(a_hole["score"], 0.0, "a hole on one side only: no see-through, the open edges still count")


class TestVertexColours(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.V, self.F = box(n=5)
        rng = np.random.default_rng(1)
        # a natural linear albedo: mostly dark-to-mid values, many under 0.05
        self.lin = np.clip(rng.beta(1.2, 4.0, (len(self.V), 3)), 0, 1)

    def glb(self, colors, name):
        p = str(self.tmp / name)
        mc.write_glb(p, self.V, self.F, colors=colors)
        return p

    def test_round_trip_of_the_transfer_functions(self):
        x = np.linspace(0, 1, 101)
        np.testing.assert_allclose(mc.srgb_to_linear(mc.linear_to_srgb(x)), x, atol=1e-9)
        self.assertAlmostEqual(float(mc.linear_to_srgb(0.02)), 0.1516, places=3)

    def test_detects_with_a_reference_and_suspects_without(self):
        once, twice = mc.linear_to_srgb(self.lin), mc.linear_to_srgb(mc.linear_to_srgb(self.lin))
        for cols, verdict, k in ((self.lin, "linear", 0), (once, "srgb_once", 1), (twice, "srgb_twice", 2)):
            got = mc.vcol_encoding(cols, reference=self.lin)
            self.assertEqual((got["verdict"], got["decode"], got["method"]), (verdict, k, "reference"))
        self.assertEqual(mc.vcol_encoding(self.lin)["verdict"], "unknown")
        blind = mc.vcol_encoding(twice)
        self.assertEqual((blind["verdict"], blind["decode"], blind["method"]), ("suspect_twice", 2, "heuristic"))
        self.assertIn(mc.vcol_encoding(once)["verdict"], ("suspect_once", "unknown"),
                      "one encoding is weaker evidence: never called twice")
        with self.assertRaises(ValueError):
            mc.vcol_encoding(self.lin, reference=self.lin[:-1])

    def test_fix_rewrites_only_the_colours(self):
        twice = mc.linear_to_srgb(mc.linear_to_srgb(self.lin))
        src = self.glb(twice, "beast_raw_v01.glb")
        cols, info = mc.read_vertex_colors(src)
        self.assertEqual((info["count"], info["has_base_color_texture"]), (len(self.V), False))
        np.testing.assert_allclose(cols, twice, atol=1 / 255)
        out = str(self.tmp / "beast_raw_v02.glb")
        rep = mc.fix_vertex_colors(src, out, 2)
        self.assertEqual((rep["vertices"], rep["decode"]), (len(self.V), 2))
        fixed, _ = mc.read_vertex_colors(out)
        np.testing.assert_allclose(fixed, self.lin, atol=0.012)    # 8-bit storage, decoded twice
        V0, F0, _ = mc.read_glb(src)
        V1, F1, _ = mc.read_glb(out)
        np.testing.assert_array_equal(V0, V1)
        np.testing.assert_array_equal(F0, F1)
        a, b = os.path.getsize(src), os.path.getsize(out)
        self.assertEqual(a, b)
        g0, bin0 = mc.load_glb(src)
        g1, bin1 = mc.load_glb(out)
        self.assertEqual(g0, g1, "the JSON chunk is untouched (no min/max on COLOR_0)")
        diff = np.nonzero(np.frombuffer(bin0, np.uint8) != np.frombuffer(bin1, np.uint8))[0]
        acc = g0["accessors"][g0["meshes"][0]["primitives"][0]["attributes"]["COLOR_0"]]
        bv = g0["bufferViews"][acc["bufferView"]]
        self.assertTrue(len(diff) and diff.min() >= bv["byteOffset"]
                        and diff.max() < bv["byteOffset"] + bv["byteLength"], "only COLOR_0 bytes changed")
        alpha = np.frombuffer(bin1, np.uint8, count=bv["byteLength"], offset=bv["byteOffset"]).reshape(-1, 4)[:, 3]
        self.assertTrue((alpha == 255).all())
        with self.assertRaises(mc.GlbError):
            mc.fix_vertex_colors(src, out, 1)                     # exists
        with self.assertRaises(ValueError):
            mc.fix_vertex_colors(src, str(self.tmp / "x.glb"), 3)
        plain = str(self.tmp / "plain.glb")
        mc.write_glb(plain, self.V, self.F)
        self.assertEqual(mc.read_vertex_colors(plain)[0], None)
        with self.assertRaises(mc.GlbError):
            mc.fix_vertex_colors(plain, str(self.tmp / "y.glb"), 1)

    def test_cli_reports_and_fixes(self):
        src = self.glb(mc.linear_to_srgb(mc.linear_to_srgb(self.lin)), "beast_raw_v01.glb")
        code, so, err = helpers.run_main(bl.main, ["mesh-check", src, "--vcol", "--json", str(self.tmp / "r.json")])
        self.assertEqual(code, 0, err)
        rep = json.loads((self.tmp / "r.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["vertex_colors"]["verdict"], "suspect_twice")
        self.assertTrue(any("sRGB-encoded 2x" in w for w in rep["warnings"]))
        self.assertIn("WARNING: vertex colours look sRGB-encoded 2x", so)
        out = self.tmp / "beast_raw_v02.glb"
        code, so, err = helpers.run_main(bl.main, ["mesh-check", src, "--fix-vcol", str(out)])
        self.assertEqual(code, 0, err)
        self.assertIn("decoded 2x", so)
        self.assertEqual(mc.vcol_encoding(mc.read_vertex_colors(str(out))[0])["verdict"], "unknown")
        code, _, err = helpers.run_main(bl.main, ["mesh-check", src, "--fix-vcol", str(out)])
        self.assertEqual(code, 2, "an existing file is never replaced")
        lin = self.glb(self.lin, "lin_raw_v01.glb")
        code, _, err = helpers.run_main(bl.main, ["mesh-check", lin, "--fix-vcol", str(self.tmp / "l2.glb")])
        self.assertEqual(code, 2)
        self.assertIn("do not look sRGB-encoded", err)
        code, so, err = helpers.run_main(bl.main, ["mesh-check", lin, "--fix-vcol", str(self.tmp / "l3.glb"),
                                                   "--vcol-decode", "1"])
        self.assertEqual(code, 0, err)
        plain = str(self.tmp / "plain.glb")
        mc.write_glb(plain, self.V, self.F)
        code, so, err = helpers.run_main(bl.main, ["mesh-check", plain, "--vcol"])
        self.assertEqual(code, 0, err)
        self.assertIn("vertex colours: none", so)


if __name__ == "__main__":
    unittest.main()
