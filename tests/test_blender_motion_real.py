"""Real Blender runs of the motion tools (issues #79, #86, #111), CPU only, nothing rendered: every sample rig of
tools/blender/rigs/ (rig-demo) passes motion-check and every deliberately broken variant fails on the metric it
breaks ("cảnh thử cố ý làm sai": slide -> slide_mm, kink -> kink_deg, hinge/linear -> linear_ratio + jerk_ratio,
penetrate -> penetration, wrap -> rot_step_deg); check --deep on the rack-focus demo (pose only: the focus per frame
matches spec.focus_at), a missing focus bone and a wrapped rotation key (exit 2); scene.py refuses to render a shot
whose asset action wraps -pi -> +pi before any frame. Skipped when no Blender is found (WSL, cloud).
Run on the Windows PC with TMP/TEMP on D: (outputs stay off C:):
    cd tests && python -m unittest test_blender_motion_real -v
GPU checks (motion-test clips, a rack focus render) only with FILM_TEST_GPU=1."""
import json, os, subprocess, sys, unittest
from pathlib import Path

import helpers

bl = helpers.load("blender/blender.py", "film_blender_cli_mr")
spec = helpers.load("blender/spec.py", "film_blender_spec_mr")
BLENDER, _WHY = bl.find()
CLI = str(helpers.TOOLS / "blender" / "blender.py")
GPU = os.environ.get("FILM_TEST_GPU") == "1"


def cli(*args, timeout=600):
    return subprocess.run([sys.executable, CLI, *map(str, args)], capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")


@unittest.skipUnless(BLENDER, f"Blender not found ({_WHY})")
class TestRigsAndMotionCheck(helpers.TmpDirCase, unittest.TestCase):
    def demo(self, kind, broken=None):
        out = self.tmp / f"{kind}-{broken or 'ok'}"
        r = cli("rig-demo", kind, "--out", out, *(["--broken", broken] if broken else []))
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        rig = json.loads((out / "rig.json").read_text(encoding="utf-8"))
        return f"{out / rig['blend']}#{rig['collection']}", rig, out

    def check(self, src, out):
        js = out / "motion.json"
        r = cli("motion-check", src, "--json", js)
        self.assertIn(r.returncode, (0, 1), r.stdout[-2000:] + r.stderr[-2000:])
        return r.returncode, json.loads(js.read_text(encoding="utf-8"))

    def metrics(self, rep):
        (action,) = rep["actions"].values()
        return {k: v["ok"] for k, v in action["metrics"].items()}, action

    def test_correct_rigs_pass(self):
        for kind, label in (("wing", "Vỗ cánh"), ("leg", "Đi"), ("serpent", "Uốn mình"), ("spring", "Rung theo")):
            src, rig, out = self.demo(kind)
            code, rep = self.check(src, out)
            ok, action = self.metrics(rep)
            self.assertEqual(code, 0, (kind, action["metrics"]))
            self.assertEqual(action["label_vi"], label)
            self.assertEqual(rig["label_vi"], label)
            if kind == "leg":
                self.assertTrue(ok["slide_mm"], "the foot lock holds")
            if kind in ("serpent", "spring"):
                self.assertTrue(ok["kink_deg"], "B-spline weights bend the body smoothly")

    def test_broken_variants_fail_on_their_metric(self):
        for kind, broken, metrics in (("leg", "slide", ("slide_mm",)), ("serpent", "kink", ("kink_deg",)),
                                      ("wing", "hinge", ("linear_ratio", "jerk_ratio")),
                                      ("wing", "penetrate", ("penetration",)), ("spring", "linear", ("linear_ratio",)),
                                      ("serpent", "wrap", ("rot_step_deg",))):
            src, rig, out = self.demo(kind, broken)
            code, rep = self.check(src, out)
            ok, action = self.metrics(rep)
            self.assertEqual(code, 1, (kind, broken))
            for metric in metrics:
                self.assertIs(ok[metric], False, (kind, broken, metric, action["metrics"][metric]))

    def test_motion_test_dry_run_prints_the_probe(self):
        src, rig, out = self.demo("leg")
        r = cli("motion-test", src, "--out", self.tmp / "renders3d" / "motion-leg", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("motion_probe.py", r.stdout)
        self.assertIn("--bbox", r.stdout)

    @unittest.skipUnless(GPU, "GPU render: set FILM_TEST_GPU=1 on the lab PC")
    def test_motion_test_clips(self):
        src, rig, out = self.demo("leg")
        mt = self.tmp / "renders3d" / "motion-leg"
        r = cli("motion-test", src, "--out", mt, "--size", "320x180", timeout=1800)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        self.assertTrue((mt / "walk_side.mp4").is_file() and (mt / "walk_front.mp4").is_file())
        self.assertTrue(json.loads((mt / "motion.json").read_text(encoding="utf-8"))["ok"])


@unittest.skipUnless(BLENDER, f"Blender not found ({_WHY})")
class TestPoseOnlyAndRotation(helpers.TmpDirCase, unittest.TestCase):
    def run_scene(self, spec_path, *extra, timeout=300):
        cmd = [BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P",
               str(helpers.TOOLS / "blender" / "scene.py"), "--", "--spec", str(spec_path), "--out",
               str(self.tmp / "out"), *extra]
        env = {k: v for k, v in os.environ.items() if k != "FILM_BLENDER_DEVICE"}   # pose only: no device set up
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                              errors="replace", env=env)

    def test_rack_focus_demo_pose_only_matches_focus_at(self):
        p = helpers.TOOLS / "blender" / "demo" / "rack-focus.json"
        r = self.run_scene(p, "--pose-only")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        pose = json.loads((self.tmp / "out" / "pose.json").read_text(encoding="utf-8"))
        self.assertEqual(pose["version"], 1)
        self.assertEqual(pose["errors"], [])
        for k in ("objects", "camera", "world", "scene", "checks"):
            self.assertIn(k, pose)
        self.assertEqual(len(pose["frames"]), 96)
        shot = spec.normalize(spec.load(str(p))[0])
        last = pose["frames"][-1]["focus"]
        want = spec.focus_at(shot, spec.frame_time(96, 24), 24)
        self.assertEqual(last["target"], "hills")
        self.assertLess(abs(last["distance_m"] - want["distance"]) / want["distance"], 0.25,
                        "the far mountains: Blender's bounding-box centre vs the spec's aim point")
        first = pose["frames"][0]["focus"]
        self.assertEqual(first["target"], "giot.body")
        self.assertLess(first["distance_m"], 8.0)
        self.assertGreater(last["distance_m"], 50.0)
        r = cli("check", p, "--deep")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        self.assertIn("focus t=3s frame 73: hills", r.stdout)

    def wrap_shot(self, focus="snake.spine.010"):
        out = self.tmp / "demo"
        r = cli("rig-demo", "serpent", "--out", out, "--broken", "wrap")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = {"version": 1, "size": [64, 36], "fps": 24, "seconds": 1,
             "assets": [{"id": "snake", "src": str(out / "serpent_demo.blend") + "#serpent",
                         "anim": {"action": "undulate"}}],
             "camera": {"move": "static", "from": [0, -8, 2], "target": "snake",
                        "dof": {"fstop": 2, "focus": focus}}, "passes": []}
        p = self.tmp / "wrap.json"
        p.write_text(json.dumps(d), encoding="utf-8")
        return p

    def test_wrapped_rotation_fails_check_deep_and_the_render(self):
        p = self.wrap_shot()
        r = cli("check", p, "--deep")
        self.assertEqual(r.returncode, 2, r.stdout[-2000:] + r.stderr[-2000:])
        self.assertIn("ERROR serpent_rig rotation_euler[2] (undulate) frames 24-25", r.stdout)
        r = self.run_scene(p, "--engine", "cycles", "--passes", "none")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rotation jump: ERROR", r.stdout + r.stderr)
        self.assertFalse((self.tmp / "out" / "beauty" / "0001.png").exists(), "nothing rendered")

    def test_missing_focus_bone_lists_the_bones(self):
        p = self.wrap_shot(focus="snake.jaw")
        r = cli("check", p, "--deep")
        self.assertEqual(r.returncode, 2)
        self.assertIn("ERROR camera.dof.focus: bone or object 'jaw' not in asset 'snake' (spine.000", r.stdout)


if __name__ == "__main__":
    unittest.main()
