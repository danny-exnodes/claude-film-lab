"""Phôi là chính (issue #97): rig maths and the rig plan of tools/blender/phoi.py (B-spline spine weights, limb/chain
weights, Weights.finalize, spring lag, edge stretch, landmarks) and blender.py auto-rig with a fake Blender."""
import json, os, unittest

import numpy as np

import helpers
import creature_fixtures as cf
from creature_fake import CreatureCliMixin

P = helpers.load("blender/phoi.py", "film_phoi_rig")
mc = helpers.load("blender/meshcheck.py", "film_meshcheck_rig")
bl = helpers.load("blender/blender.py", "film_blender_cli_rig")


class TestKernels(unittest.TestCase):
    def test_b3_partition_of_unity(self):
        x = np.linspace(-3, 3, 601)
        tot = sum(P.b3(x - k) for k in range(-6, 7))
        np.testing.assert_allclose(tot, 1.0, atol=1e-12)
        self.assertEqual(float(P.b3(np.array([2.0]))[0]), 0.0)

    def test_spine_weights_sum_and_smooth(self):
        u = np.linspace(0, 8, 2001)
        terms = P.spine_weights(u, 8)
        dense = np.zeros((len(u), 8))
        for k, w in terms:
            np.add.at(dense, (np.arange(len(u)), k), w)
        np.testing.assert_allclose(dense.sum(1), 1.0, atol=1e-9)
        self.assertLessEqual(int((dense > 1e-4).sum(1).max()), 5)
        self.assertLess(float(np.abs(np.diff(dense, axis=0)).max()), 0.01, "no jump along the spine")
        self.assertEqual(int(dense[0].argmax()), 0)
        self.assertEqual(int(dense[-1].argmax()), 7)

    def test_catmull_resample_seg_param(self):
        pts = np.array([[0, 0, 0], [1, 0, 0], [2, 1, 0], [3, 1, 0.0]])
        C = P.catmull(pts, 20)
        np.testing.assert_allclose(C[0], pts[0])
        np.testing.assert_allclose(C[-1], pts[-1])
        R = P.resample(C, 0.25)
        seg = np.linalg.norm(np.diff(R, axis=0), axis=1)
        self.assertLess(float(np.ptp(seg)), 0.01, "equal arc length (chords of a curve differ slightly)")
        u, dist = P.seg_param(np.array([[0.5, 0.2, 0.0], [2.0, 5.0, 0.0]]), pts[:-1], pts[1:])
        self.assertAlmostEqual(u[0], 0.5)
        self.assertAlmostEqual(dist[0], 0.2)
        self.assertGreater(dist[1], 3.9)

    def test_smoothstep_monotone(self):
        x = np.linspace(-1, 2, 200)
        self.assertTrue((np.diff(P.ss(0, 1, x)) >= 0).all())
        self.assertTrue((np.diff(P.ss(1, 0, x)) <= 0).all())


class TestWeights(unittest.TestCase):
    def test_finalize_topk_normalised_fallback(self):
        W = P.Weights(4)
        W.add(np.array([0, 0, 0, 0, 0]), np.array([0, 1, 2, 3, 4]), np.array([0.5, 0.4, 0.3, 0.2, 0.1]))
        W.add(np.array([1, 1]), np.array([2, 2]), np.array([0.25, 0.25]))     # same bone twice: summed
        W.add(np.array([2]), 1, 0.00001)                                         # below the floor: dropped
        vi, bi, w = W.finalize(6, topk=3, fallback=np.array([5, 5, 5, 5]))
        self.assertEqual(vi.tolist(), [0, 0, 0, 1, 2, 3])
        self.assertEqual(bi[:3].tolist(), [0, 1, 2])
        np.testing.assert_allclose(w[:3], [0.5 / 1.2, 0.4 / 1.2, 0.3 / 1.2], rtol=1e-6)
        self.assertEqual((bi[3], float(w[3])), (2, 1.0))
        self.assertEqual(bi[4:].tolist(), [5, 5], "unweighted vertices go to the fallback bone")

    def test_spring_follow_lags_and_settles(self):
        T = 120
        theta = np.where(np.arange(T) >= 10, 0.5, 0.0)
        psi = P.spring_follow(theta, 0.13, 0.82, 3)
        self.assertEqual(psi.shape, (T, 3))
        self.assertEqual(float(psi[9].max()), 0.0)
        self.assertLess(psi[12, 2], psi[12, 0], "outer links lag behind")
        np.testing.assert_allclose(psi[-1], 0.5, atol=0.02)

    def test_edge_stretch_and_bend(self):
        rest = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0.0]])
        E = np.array([[0, 1], [1, 2]])
        p99, mx = P.edge_stretch(rest, rest * np.array([2, 1, 1]), E)
        self.assertAlmostEqual(mx, 2.0)
        self.assertEqual(P.edge_stretch(rest, rest, E), (1.0, 1.0))
        np.testing.assert_allclose(P.bend_angles(np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0.0]])), [90.0])


class QuadrupedCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.V, cls.F = cf.quadruped(n=6)
        cls.d, cls.root, _ = P.core_distance(cls.V, cls.F, voxel=0.01, radius=0.05)
        cls.label, cls.names, cls.chain = P.regions(cls.V, cls.d, {"thin": 0.04})
        cls.clump, _ = P.clumps(cls.V, cls.F, cls.label, cls.root, cls.chain, spacing=0.1)
        cls.lm = P.guess_landmarks(cls.V, cls.d, 0.04, cls.names)

    def plan(self, lm=None, **kw):
        return P.build_rig_plan(self.V, self.d, self.label, self.clump, self.root, self.names, lm or self.lm,
                                spine_seg=0.3, **kw)


class TestRigPlan(QuadrupedCase):
    def test_bones_parents_ik_chains(self):
        plan = self.plan()
        self.assertEqual(P.check_plan(plan, len(self.V), 4), [])
        bones = {b["name"]: b for b in plan["bones"]}
        spine = [n for n in bones if n.startswith("spine_")]
        self.assertGreaterEqual(len(spine), 5)
        self.assertIsNone(bones["spine_00"]["parent"])
        self.assertEqual(bones["spine_01"]["parent"], "spine_00")
        self.assertEqual(bones["head"]["parent"], "spine_00")
        for L in ("leg_FL", "leg_FR", "leg_BL", "leg_BR"):
            self.assertEqual(bones[f"{L}_foot"]["ik"], {"target": f"IK_{L}", "pole": f"POLE_{L}", "chain_count": 3})
            self.assertFalse(bones[f"IK_{L}"]["deform"])
            self.assertTrue(bones[f"{L}_upper"]["parent"].startswith("spine_"))
        self.assertEqual(len(plan["chains"]), 10)
        for c in plan["chains"]:
            self.assertEqual(c["region"], "thin")
            self.assertEqual(bones[c["bones"][0]]["kind"], "chain")
            self.assertIsNotNone(bones[c["bones"][0]]["spring"])
        self.assertEqual(plan["info"]["deform_bones"], sum(1 for b in plan["bones"] if b["deform"]))

    def test_weights_partition_and_locality(self):
        lm = json.loads(json.dumps(self.lm))
        lm["head"] = {"pivot": [0, -0.95, 1.0], "tip": [0, -1.35, 1.0]}       # the artist's fix of the guess
        plan = self.plan(lm, topk=4)
        vi, bi, w = plan["weights"]
        tot = np.bincount(vi, weights=w, minlength=len(self.V))
        np.testing.assert_allclose(tot, 1.0, atol=1e-5)
        self.assertLessEqual(int(np.bincount(vi).max()), 4)
        names = [b["name"] for b in plan["bones"]]
        best = np.zeros(len(self.V), int)
        order = np.lexsort((-w, vi))
        first = order[np.searchsorted(vi[order], np.arange(len(self.V)))]
        best = bi[first]
        foot = np.nonzero(self.V[:, 2] < 0.05)[0]
        self.assertTrue(all(names[best[i]].startswith("leg_") for i in foot), "feet follow their leg")
        tip = np.nonzero(self.V[:, 2] > 1.3)[0]
        self.assertTrue(all(names[best[i]].startswith("chain_") for i in tip), "hair tips follow their chain")
        head = np.nonzero(self.V[:, 1] < -1.3)[0]
        self.assertTrue(all(names[best[i]] == "head" for i in head))

    def test_tail_jaw_toes_and_spine_continuity(self):
        lm = json.loads(json.dumps(self.lm))
        lm["tail"] = [[0, 1.2, 0.8], [0, 1.5, 0.8]]
        lm["jaw"] = {"hinge": [0, -1.0, 0.95], "tip": [0, -1.35, 0.9]}
        lm["toes"] = [{"limb": "leg_FL", "joints": [lm["limbs"][0]["joints"][-1], [0.2, -0.95, 0.0]]}]
        lm["chains"] = {"regions": ["thin"], "max_per_region": 4}
        plan = self.plan(lm)
        self.assertEqual(P.check_plan(plan, len(self.V), 4), [])
        names = [b["name"] for b in plan["bones"]]
        self.assertIn("jaw", names)
        self.assertTrue(any(n.startswith("tail_") for n in names))
        self.assertTrue(any(n.startswith("toe00_") for n in names))
        self.assertEqual(len(plan["chains"]), 4, "max_per_region merges the clumps")
        bones = {b["name"]: b for b in plan["bones"]}
        self.assertTrue(bones["tail_00"]["parent"].startswith("spine_"))

    def test_unknown_chain_region_warns(self):
        lm = dict(self.lm, chains={"regions": ["mane"], "max_per_region": 20})
        plan = self.plan(lm)
        self.assertTrue(any("mane" in w for w in plan["warnings"]))
        self.assertEqual(plan["chains"], [])

    def test_check_plan_catches(self):
        plan = self.plan()
        vi, bi, w = plan["weights"]
        bad = dict(plan, weights=(vi[1:], bi[1:], w[1:]))
        self.assertTrue(any("no weight" in e or "sum to 1" in e for e in P.check_plan(bad, len(self.V), 4)))
        self.assertTrue(any("influences" in e for e in P.check_plan(plan, len(self.V), 1)))
        bones = json.loads(json.dumps(plan["bones"]))
        bones[1]["tail"] = bones[1]["head"]
        self.assertTrue(any("zero length" in e for e in P.check_plan(dict(plan, bones=bones), len(self.V), 4)))

    def test_validate_landmarks(self):
        box = (self.V.min(0), self.V.max(0))
        self.assertEqual(P.validate_landmarks(self.lm, box), [])
        for change, want in ((lambda l: l.update(spine=[[0, 0, 0]]), "spine"),
                             (lambda l: l["head"].update(tip=l["head"]["pivot"]), "same point"),
                             (lambda l: l["limbs"][0].update(joints=[[0, 0, 0], [0, 0, 0], [0, 0, 1]]), "zero-length"),
                             (lambda l: l["limbs"][1].update(name=l["limbs"][0]["name"]), "unique"),
                             (lambda l: l["head"].update(pivot=[50, 0, 0]), "outside the mesh"),
                             (lambda l: l.update(version=7), "version"),
                             (lambda l: l.update(toes=[{"limb": "nope", "joints": [[0, 0, 0], [1, 0, 0]]}]), "toes")):
            lm = json.loads(json.dumps(self.lm))
            change(lm)
            with self.subTest(want=want):
                self.assertTrue(any(want in e for e in P.validate_landmarks(lm, box)), P.validate_landmarks(lm, box))

    def test_landmarks_from_bones(self):
        bones = [{"name": "hips", "parent": None, "head": [0, 0.6, 0.9], "tail": [0, 0.0, 0.95]},
                 {"name": "chest", "parent": "hips", "head": [0, 0.0, 0.95], "tail": [0, -0.8, 1.0]},
                 {"name": "neck", "parent": "chest", "head": [0, -0.8, 1.0], "tail": [0, -1.1, 1.15]}]
        for side, x in (("L", 0.17), ("R", -0.17)):
            for end, y, par in (("F", -0.75, "chest"), ("B", 0.75, "hips")):
                bones += [{"name": f"up{end}{side}", "parent": par, "head": [x, y, 0.75], "tail": [x, y, 0.4]},
                          {"name": f"lo{end}{side}", "parent": f"up{end}{side}", "head": [x, y, 0.4],
                           "tail": [x, y, 0.1]},
                          {"name": f"ft{end}{side}", "parent": f"lo{end}{side}", "head": [x, y, 0.1],
                           "tail": [x, y - 0.1, 0.0]}]
        lm = P.landmarks_from_bones(bones)
        self.assertEqual(len(lm["limbs"]), 4)
        self.assertEqual(lm["source"], "bones")
        self.assertGreater(lm["spine"][0][2], lm["spine"][-1][2], "head end (higher) first")
        self.assertEqual(P.validate_landmarks(lm), [])
        with self.assertRaises(ValueError):
            P.landmarks_from_bones([{"name": "a", "parent": None, "head": [0, 0, 0], "tail": [0, 0, 0.01]}],
                                   height=10)


class TestAutoRigCli(CreatureCliMixin, helpers.TmpDirCase, QuadrupedCase):
    def setUp(self):
        super().setUp()
        self.glb = str(self.tmp / "beast_v01_clean.glb")
        mc.write_glb(self.glb, P.to_gltf(self.V), self.F)
        self.blend = self.tmp / "beast_v01_clean.blend"
        self.blend.write_bytes(b"BLENDER-fake")
        self.npz = self.tmp / "regions.npz"
        np.savez(self.npz, V=self.V.astype(np.float32), F=self.F, d=self.d, label=self.label, clump=self.clump,
                 root=self.root, names=np.array(self.names))
        self.rig = self.tmp / "rig.json"
        self.rig.write_text(json.dumps(self.lm), encoding="utf-8")
        self.out = self.tmp / "rig_v01"

    def cli(self, *argv):
        return helpers.run_main(bl.main, [str(a) for a in argv])

    def test_happy_path_blend(self):
        code, so, err = self.cli("auto-rig", self.blend, "--regions", self.npz, "--landmarks", self.rig, "--out",
                                 self.out, "--spine-seg", "0.3", "--frames", "24")
        self.assertEqual(code, 0, err)
        (call,) = self.calls()
        self.assertEqual(call[call.index("--factory-startup") + 1], str(self.blend.resolve()), "the .blend is opened")
        self.assertTrue(call[call.index("-P") + 1].endswith("autorig.py"))
        rest = call[call.index("--") + 1:]
        self.assertEqual(rest[rest.index("--name") + 1], "beast_v01")
        self.assertEqual(rest[rest.index("--frames") + 1], "24")
        for f in ("rig_plan.npz", "rig_plan.json", "rig_report.json", "beast_v01_rig.blend"):
            self.assertTrue((self.out / f).is_file(), f)
        self.assertFalse((self.out / bl.CLAIM).exists())
        pj = json.loads((self.out / "rig_plan.json").read_text(encoding="utf-8"))
        self.assertEqual(pj["landmarks"]["limbs"][0]["name"], self.lm["limbs"][0]["name"])
        z = np.load(self.out / "rig_plan.npz")
        self.assertEqual(len(z["V"]), len(self.V))
        self.assertIn("test_walk_cycle (Đi thử): slide 0.0 mm", so)
        self.assertIn("rig plan beast_v01:", so)
        self.assertIsNone(json.loads((self.out / "rig_report.json").read_text(encoding="utf-8"))["env_gpu_held"],
                          "auto-rig takes no GPU lock (CPU only)")
        code, _, err = self.cli("auto-rig", self.blend, "--regions", self.npz, "--landmarks", self.rig, "--out",
                                self.out)
        self.assertEqual(code, 2)
        self.assertIn("is not empty", err)

    def test_glb_source_dry_run_and_no_test_actions(self):
        code, so, err = self.cli("auto-rig", self.glb, "--regions", self.npz, "--landmarks", self.rig, "--out",
                                 self.out, "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("autorig.py -- --src", so)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.out.exists())
        code, so, err = self.cli("auto-rig", self.glb, "--regions", self.npz, "--landmarks", self.rig, "--out",
                                 self.out, "--no-test-actions")
        self.assertEqual(code, 0, err)
        (call,) = self.calls()
        self.assertIn("--no-test-actions", call)
        self.assertNotIn("--factory-startup" + str(self.glb), call)

    def test_refusals_before_blender(self):
        other = self.tmp / "other.glb"
        V, F = cf.grid_box((0, 0, 0), (1, 1, 1), 2)
        mc.write_glb(other, V, F)
        badlm = self.tmp / "bad.json"
        badlm.write_text(json.dumps(dict(self.lm, head={"pivot": [99, 0, 0], "tip": [98, 0, 0]})))
        junk = self.tmp / "junk.npz"
        np.savez(junk, x=np.zeros(3))
        for argv, want in (((other, "--regions", self.npz, "--landmarks", self.rig), "another mesh"),
                           ((self.blend, "--regions", self.npz, "--landmarks", badlm), "outside the mesh"),
                           ((self.blend, "--regions", self.tmp / "none.npz", "--landmarks", self.rig), "no such file"),
                           ((self.blend, "--regions", junk, "--landmarks", self.rig), "not a regions.npz"),
                           ((self.blend, "--regions", self.npz), "exactly one of --landmarks"),
                           ((self.tmp / "x.obj", "--regions", self.npz, "--landmarks", self.rig), ".blend or .glb"),
                           ((self.blend, "--regions", self.npz, "--landmarks", self.rig, "--topk", "0"), "--topk"),
                           ((self.blend, "--regions", self.npz, "--landmarks", self.rig, "--frames", "2"), "--frames")):
            with self.subTest(want=want):
                code, _, err = self.cli("auto-rig", *argv, "--out", self.out)
                self.assertEqual(code, 2, err)
                self.assertIn(want, err)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.out.exists())

    def test_landmarks_from_bones_and_blender_failure(self):
        bones = self.tmp / "bones.json"
        sp = self.lm["spine"]
        bl_ = [{"name": f"s{i}", "parent": f"s{i - 1}" if i else None, "head": sp[i], "tail": sp[i + 1]}
               for i in range(len(sp) - 1)]
        for k, L in enumerate(self.lm["limbs"]):
            J = L["joints"]
            par = f"s{min(len(sp) - 2, 2 if J[0][1] < 0 else len(sp) - 3)}"
            for j in range(3):
                bl_.append({"name": f"l{k}{j}", "parent": par if j == 0 else f"l{k}{j - 1}", "head": J[j],
                            "tail": J[j + 1]})
        bones.write_text(json.dumps({"bones": bl_}), encoding="utf-8")
        code, so, err = self.cli("auto-rig", self.blend, "--regions", self.npz, "--landmarks-from", bones, "--out",
                                 self.out, "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("4 limbs", so)
        os.environ["FAKE_BLENDER_FAIL"] = "early"
        code, _, err = self.cli("auto-rig", self.blend, "--regions", self.npz, "--landmarks", self.rig, "--out",
                                self.out)
        self.assertEqual(code, 1)
        self.assertIn("bmesh exploded", err)
        self.assertFalse((self.out / bl.CLAIM).exists())


class TestRound4Dedupe(helpers.TmpDirCase, unittest.TestCase):
    """Issue #157 (this agent's part): one reader of layered actions, GLB steps through glbstep.publish_glb."""

    def test_no_private_copy_of_action_fcurves(self):
        for name in ("autorig.py", "lodpath.py"):
            src = (helpers.TOOLS / "blender" / name).read_text(encoding="utf-8")
            self.assertNotIn("r4-dedupe", src, name)
            self.assertEqual(src.count("def action_fcurves("), 1, name)
            self.assertIn("return _motion_bpy().action_fcurves(action)", src, name)
            self.assertNotIn("\"channelbags\"", src, f"{name}: the layered-action walk lives in motion_bpy.py only")
            compile(src, name, "exec")

    def test_glb_steps_go_through_glbstep(self):
        for name in ("blender.py", "creature.py"):
            src = (helpers.TOOLS / "blender" / name).read_text(encoding="utf-8")
            direct = [l for l in src.splitlines() if "rv.step(" in l and "glb=" in l]
            self.assertEqual(len(direct), 1 if name == "blender.py" else 0, direct)
        self.assertIn("gs.publish_glb(hook.rv, label, glb, extra_stats=stats)",
                      (helpers.TOOLS / "blender" / "blender.py").read_text(encoding="utf-8"))

    def test_publish_glb_step_sends_once_with_stats_and_never_raises(self):
        V = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
        F = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
        glb = str(self.tmp / "t_clean.glb")
        mc.write_glb(glb, V, F)

        class RV:
            def __init__(self):
                self.steps = []

            def step(self, label, glb=None, stats=None, **kw):
                self.steps.append((label, glb, dict(stats or {})))
                return True

        class Hook:
            rv = RV()

        self.assertFalse(bl.publish_glb_step(None, "x", glb))
        self.assertTrue(bl.publish_glb_step(Hook, "t_clean", glb, {"verts": 4, "tris": 4, "note": "w4"}))
        self.assertTrue(bl.publish_glb_step(Hook, "t_clean", glb, {"verts": 4, "tris": 4}), "same bytes: not sent twice")
        (label, sent, stats), = Hook.rv.steps
        self.assertEqual((label, sent), ("t_clean", glb))
        self.assertEqual((stats["tris"], stats["note"]), (4, "w4"))
        self.assertIn("glb_bytes", stats, "glbstep adds the model's own stats")

        class Broken:
            class rv:
                @staticmethod
                def step(*a, **k):
                    raise RuntimeError("server gone")

        self.assertFalse(bl.publish_glb_step(Broken, "t2", str(self.tmp / "missing.glb")))
        self.assertFalse(bl.publish_glb_step(Broken, "t2", glb))


class TestScriptsCompile(unittest.TestCase):
    def test_blender_scripts_compile_and_never_overwrite(self):
        for name, must in (("autorig.py", ("refusing:", "label_vi", "return _motion_bpy().action_fcurves(action)",
                                           "use_deform_preserve_volume", "slide_mm")),
                           ("meshclean.py", ("refusing:", "remove_doubles", "holes_fill", "recalc_face_normals"))):
            src = (helpers.TOOLS / "blender" / name).read_text(encoding="utf-8")
            compile(src, name, "exec")
            for m in must:
                self.assertIn(m, src, f"{name}: {m}")
            for banned in ("voxel_remesh", "quadriflow", "Smooth", "DECIMATE"):
                self.assertNotIn(banned, src if name == "meshclean.py" else "", f"{name} must not reshape the mesh")


if __name__ == "__main__":
    unittest.main()
