"""Rig maths of tools/blender/rigs/core.py (issue #86): B-spline skin weights, travelling waves, the wing beat, the
foot cycle (no slide in stance, C1 at contact), the damped spring (lag, bounded overshoot, stable at 12/24/60 fps),
two-bone IK and minimum jerk. Pure Python; the Blender side of the rigs (build.py, the four sample rigs, demo.py)
compiles here and runs in tests/test_blender_motion_real.py."""
import math, py_compile, unittest

import helpers

RIGS = helpers.TOOLS / "blender" / "rigs"
core = helpers.load("blender/rigs/core.py", "film_rigs_core_t")


def deriv(f, x, h=1e-5):
    return (f(x + h) - f(x - h)) / (2 * h)


class TestSkinWeights(unittest.TestCase):
    def test_partition_of_unity_and_at_most_four(self):
        for n in (1, 2, 3, 6, 24, 96):
            for k in range(0, 201):
                w = core.bspline_weights(k / 200, n)
                self.assertAlmostEqual(sum(x for _, x in w), 1.0, 9)
                self.assertLessEqual(len(w), 4)
                self.assertTrue(all(0 <= i < n and x > 0 for i, x in w))

    def test_smooth_along_the_chain(self):
        n = 12
        prev = None
        for k in range(0, 1001):
            w = dict(core.bspline_weights(k / 1000, n))
            row = [w.get(i, 0.0) for i in range(n)]
            if prev:
                self.assertLess(max(abs(a - b) for a, b in zip(row, prev)), 0.02, "no jump in any weight")
            prev = row

    def test_spreads_over_three_to_four_bones_in_the_middle(self):
        w = core.bspline_weights(0.5, 24)
        self.assertGreaterEqual(len(w), 3)
        self.assertLess(max(x for _, x in w), 0.75)
        self.assertEqual(core.rigid_weights(0.5, 24), [(12, 1.0)])
        self.assertEqual(core.rigid_weights(1.0, 24), [(23, 1.0)])

    def test_clamped_ends(self):
        self.assertEqual(core.bspline_weights(-1, 5), core.bspline_weights(0, 5))
        self.assertEqual(core.bspline_weights(2, 5), core.bspline_weights(1, 5))
        self.assertEqual(max(core.bspline_weights(0, 5), key=lambda x: x[1])[0], 0)
        with self.assertRaises(ValueError):
            core.bspline_weights(0.5, 0)


class TestWaves(unittest.TestCase):
    def test_travels_head_to_tail_with_envelope(self):
        a0 = core.wave_angles(24, 0.0, amp_deg=20, wavelength_bones=12, period_s=2, envelope=(0.4, 1.0))
        a1 = core.wave_angles(24, 2.0 / 12, amp_deg=20, wavelength_bones=12, period_s=2, envelope=(0.4, 1.0))
        # after period/wavelength seconds the pattern moved one bone toward the tail (envelope aside)
        for i in range(1, 23):
            env_i = 0.4 + 0.6 * (0.5 - 0.5 * math.cos(math.pi * i / 23))
            env_p = 0.4 + 0.6 * (0.5 - 0.5 * math.cos(math.pi * (i - 1) / 23))
            self.assertAlmostEqual(a1[i] / env_i, a0[i - 1] / env_p, 6)
        peak = [max(abs(core.wave_angles(24, t / 50, 20, 12, 2)[i]) for t in range(100)) for i in (0, 23)]
        self.assertLess(peak[0], peak[1], "the tail swings more than the head")

    def test_smooth_in_time(self):
        f = lambda t: core.wave_angles(10, t)[5]
        for t in (0.1, 0.7, 1.3):
            self.assertLess(abs(deriv(f, t) - deriv(f, t + 1e-4)), 0.05)


class TestWing(unittest.TestCase):
    def test_periodic_and_c1_at_the_seam(self):
        a, b = core.wing_pose(0.0), core.wing_pose(1.0)
        for k in ("shoulder", "elbow", "wrist", "primaries", "secondaries"):
            for i in range(3):
                self.assertAlmostEqual(a[k][i], b[k][i], 9)
                d0 = deriv(lambda p: core.wing_pose(p)[k][i], 0.0)
                d1 = deriv(lambda p: core.wing_pose(p)[k][i], 1.0)
                self.assertAlmostEqual(d0, d1, 4)

    def test_downstroke_shorter_than_upstroke(self):
        ph = [k / 1000 for k in range(1000)]
        sh = [core.wing_pose(p)["shoulder"][0] for p in ph]
        lowest = ph[sh.index(min(sh))]
        self.assertAlmostEqual(lowest, core.WING["down"], 2)
        self.assertLess(lowest, 0.5)
        self.assertAlmostEqual(core.stroke_phase(core.WING["down"]), 0.5, 9)
        with self.assertRaises(ValueError):
            core.stroke_phase(0.2, down=0.1)

    def test_elbow_wrist_feathers_lag_the_shoulder(self):
        ph = [k / 2000 for k in range(2000)]

        def peak(joint):
            v = [core.wing_pose(p)[joint][0] for p in ph]
            return ph[v.index(min(v))]
        order = [peak(j) for j in ("shoulder", "elbow", "wrist", "primaries")]
        self.assertEqual(order, sorted(order), "overlapping action: each joint bottoms out after the one before")
        self.assertGreater(order[-1] - order[0], 0.1)

    def test_folds_on_the_upstroke_and_body_bobs_against_the_wing(self):
        down = [core.wing_pose(p / 100) for p in range(0, 40)]
        up = [core.wing_pose(p / 100) for p in range(55, 95)]
        self.assertEqual(max(abs(x["elbow"][2]) for x in down[8:20]), 0.0, "no fold on the downstroke")
        self.assertGreater(max(abs(x["elbow"][2]) for x in up), 20.0)
        top, bottom = core.wing_pose(0.0), core.wing_pose(core.WING["down"])
        self.assertLess(top["body_z"], 0, "wing up: body down")
        self.assertGreater(bottom["body_z"], 0, "wing down: body up")
        corr = sum(core.wing_pose(p / 200)["body_z"] * (core.wing_pose(p / 200)["shoulder"][0] - core.WING["offset"])
                   for p in range(200))
        self.assertLess(corr, 0, "the body bobs against the wing")


class TestFoot(unittest.TestCase):
    def test_stance_is_planted_and_swing_is_c1(self):
        duty, stride, lift = 0.6, 0.5, 0.1
        for k in range(0, 60):
            x, z, c = core.foot_cycle(k / 100, duty, stride, lift)
            self.assertEqual((x, z, c), (0.0, 0.0, True), "no slide while planted")
        x = lambda p: core.foot_cycle(p, duty, stride, lift)[0]
        z = lambda p: core.foot_cycle(p, duty, stride, lift)[1]
        self.assertAlmostEqual(deriv(x, duty + 1e-4, 1e-5), 0.0, 2, "lift-off without a jerk")
        self.assertAlmostEqual(deriv(x, 1 - 1e-4, 1e-5), 0.0, 2, "touch-down without a jerk")
        self.assertAlmostEqual(deriv(z, duty + 1e-4, 1e-5), 0.0, 2)
        self.assertAlmostEqual(max(z(duty + (1 - duty) * k / 100) for k in range(101)), lift, 3)
        self.assertAlmostEqual(core.foot_cycle(0.9999999, duty, stride, lift)[0], stride, 4)

    def test_foot_world_advances_a_stride_per_cycle(self):
        self.assertAlmostEqual(core.foot_world(2.3, 0.6, 0.5)[0], 1.0, 9)
        self.assertTrue(core.foot_world(2.3, 0.6, 0.5)[2])

    def test_pelvis_and_toes(self):
        z0, x0 = core.pelvis(0.0)
        z1, _ = core.pelvis(0.5)
        self.assertAlmostEqual(z0, z1, 9, "dips twice per cycle")
        self.assertEqual(core.toe_curl(0.3), 0.0)
        self.assertGreater(core.toe_curl(0.8), 20)
        self.assertAlmostEqual(core.toe_curl(0.6 + 1e-9), 0.0, 6)


class TestSpring(unittest.TestCase):
    def step_drive(self, fps, seconds=3.0):
        n = int(seconds * fps)
        return [0.0 if i < fps * 0.5 else 10.0 for i in range(n)]

    def test_lag_overshoot_and_settle_at_any_fps(self):
        for fps in (12, 24, 60):
            d = self.step_drive(fps)
            out = core.spring_follow(d, fps, freq_hz=2.0, damping=0.45)
            i = int(fps * 0.5)
            self.assertLess(out[i], 10.0, "lags behind the drive")
            self.assertGreater(max(out), 10.0, "overshoots a little")
            self.assertLess(max(out), 13.0, "bounded overshoot")
            self.assertAlmostEqual(out[-1], 10.0, 0, "settles")
            self.assertTrue(all(math.isfinite(v) for v in out))
        self.assertEqual(core.spring_follow([], 24), [])

    def test_same_motion_at_12_and_24_fps(self):
        a = core.spring_follow(self.step_drive(24), 24)
        b = core.spring_follow(self.step_drive(12), 12)
        self.assertAlmostEqual(a[47], b[23], 0)

    def test_chain_lag_grows_toward_the_tip(self):
        fps = 24
        d = [10 * math.sin(2 * math.pi * i / fps) for i in range(fps * 3)]
        chain = core.spring_chain(d, 4, fps)

        def lag(seq):
            tail = seq[fps:]
            src = d[fps:]
            best = max(range(fps), key=lambda s: sum(a * b for a, b in zip(src, tail[s:])))
            return best
        lags = [lag(c) for c in chain]
        self.assertEqual(lags, sorted(lags))
        self.assertGreater(lags[-1], lags[0])


class TestIkAndEase(unittest.TestCase):
    def test_two_bone_ik(self):
        j, ok = core.two_bone_ik([0, 0, 1], [0, -0.6, 0.2], 0.5, 0.5, [0, -1, 0.8])
        self.assertTrue(ok)
        self.assertAlmostEqual(math.dist(j, [0, 0, 1]), 0.5, 6)
        self.assertAlmostEqual(math.dist(j, [0, -0.6, 0.2]), 0.5, 6)
        self.assertLess(j[1], -0.3, "bends toward the pole")
        j, ok = core.two_bone_ik([0, 0, 0], [0, 0, 3], 1, 1, [0, -1, 0])
        self.assertFalse(ok)
        self.assertAlmostEqual(j[2], 1.0, 6, "out of reach: straight at the target")

    def test_min_jerk(self):
        self.assertEqual((core.min_jerk(0), core.min_jerk(1)), (0.0, 1.0))
        self.assertAlmostEqual(core.min_jerk(0.5), 0.5, 9)
        self.assertAlmostEqual(deriv(core.min_jerk, 1e-3), 0.0, 3)


class TestRigFilesCompile(unittest.TestCase):
    def test_compile(self):
        for name in ("core.py", "build.py", "wing.py", "leg.py", "serpent.py", "spring.py", "demo.py"):
            py_compile.compile(str(RIGS / name), doraise=True)

    def test_core_is_stdlib_only(self):
        src = (RIGS / "core.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"(?m)^\s*(import|from)\s+(bpy|mathutils|numpy)")

    def test_demo_actions_have_vietnamese_labels(self):
        for name, label in (("wing.py", "Vỗ cánh"), ("leg.py", "Đi"), ("serpent.py", "Uốn mình"),
                            ("spring.py", "Rung theo")):
            self.assertIn(f'label_vi="{label}"', (RIGS / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
