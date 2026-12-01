"""Motion tests in the episode process (issue #86): the renders3d/motion-<asset>[_v<NN>]/ folder name
(tools/episode_id.py), check_episode.renders3d_index (a motion test is not a turntable) and motion_tests_index,
status.py G2 of a method blender episode (one `motion test <asset>` line per model that plays an action, only while
G2 is not dated), the SHOTS listing and bundle.py --with-turntables."""
import json, os, unittest

import helpers
import test_status as ts

eid = helpers.load("episode_id.py", "film_episode_id_m")
ce = ts.st.check_episode
bundle = helpers.load("bundle.py", "film_bundle_m")


def motion_json(folder, ok=True, actions=("walk",), bad=()):
    folder.mkdir(parents=True, exist_ok=True)
    acts = {a: {"ok": a not in bad, "clips": {"side": f"{a}_side.mp4"}} for a in actions}
    (folder / "motion.json").write_text(json.dumps({"version": 1, "asset": "x", "ok": ok and not bad,
                                                    "actions": acts}), encoding="utf-8")
    for a in actions:
        (folder / f"{a}_side.mp4").write_bytes(b"mp4")


class TestNames(unittest.TestCase):
    def test_regex(self):
        for n in ("motion-huy", "motion-huy_v02", "motion-phuong-hoang", "motion-ty_huu_v10"):
            m = eid.RE_RENDER3D_DIR.match(n)
            self.assertTrue(m, n)
            self.assertIsNone(m.group(1))
        self.assertEqual(eid.RE_MOTION_DIR.match("motion-huy_v02").groups(), ("huy", "02"))
        self.assertEqual(eid.RE_MOTION_DIR.match("motion-phuong-hoang").groups(), ("phuong-hoang", None))
        for n in ("motion-", "motion-Huy", "motion_huy", "motions-huy"):
            self.assertIsNone(eid.RE_RENDER3D_DIR.match(n), n)


class TestIndex(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.r3 = self.tmp / "renders3d"
        (self.r3 / "turntable-huy").mkdir(parents=True)
        (self.r3 / "turntable-huy" / "render.json").write_text("{}", encoding="utf-8")
        motion_json(self.r3 / "motion-huy")
        (self.r3 / "motion-huy" / "render.json").write_text("{}", encoding="utf-8")
        motion_json(self.r3 / "motion-huy_v02", bad=("walk",), actions=("walk", "fly"))
        (self.r3 / "motion-empty").mkdir()

    def test_motion_folders_are_not_turntables(self):
        shots, turn = ce.renders3d_index(str(self.tmp))
        self.assertEqual(turn, ["turntable-huy"])

    def test_motion_tests_index(self):
        idx = ce.motion_tests_index(str(self.tmp))
        self.assertEqual(list(idx), ["huy"], "a folder without motion.json does not count")
        self.assertEqual([t["folder"] for t in idx["huy"]], ["motion-huy_v02", "motion-huy"], "newest first")
        self.assertEqual(idx["huy"][0]["actions"], {"walk": False, "fly": True})
        self.assertFalse(idx["huy"][0]["ok"])
        self.assertEqual(ce.motion_tests_index(None), {})

    def test_bundle_with_turntables_takes_motion_tests(self):
        names = bundle.render3d_dirs(str(self.tmp), "s01", turntables=True)
        self.assertIn("motion-huy", names)
        self.assertIn("motion-huy_v02", names)
        self.assertNotIn("motion-huy", bundle.render3d_dirs(str(self.tmp), "s01", turntables=False))


SHOT3D = {"version": 1, "size": [64, 36], "fps": 12, "seconds": 1,
          "assets": [{"id": "huy", "src": "../../models/huy.blend#Huy", "anim": {"action": "walk"}},
                     {"id": "giot", "src": "preset:giot", "anim": {"action": "walk"}},
                     {"id": "rock", "src": "rock.glb"}],
          "camera": {"move": "static", "from": [0, -6, 1], "target": "huy"}}


class TestStatusG2(ts.StatusCase):
    def blender(self, g2=False):
        self.episode(stage=4, G1=True, G2=g2)
        md = self.ep / "EPISODE.md"
        md.write_text(md.read_text(encoding="utf-8").replace("stage: ", "method: blender\nstage: ", 1),
                      encoding="utf-8")
        d = self.ep / "shots3d"
        d.mkdir(exist_ok=True)
        (d / "s01.json").write_text(json.dumps(SHOT3D), encoding="utf-8")
        s2 = json.loads(json.dumps(SHOT3D))
        s2["assets"][0]["anim"]["action"] = "fly"
        s2["assets"].append({"id": "phuong", "src": "phuong.glb", "anim": {"action": "flap"}})
        (d / "s02.json").write_text(json.dumps(s2), encoding="utf-8")

    def lines(self, g):
        return [r for r in g["requirements"] if r["text"].startswith("motion test ")]

    def test_needs_from_shots3d(self):
        self.blender()
        self.assertEqual(ts.st.motion_needs(str(self.ep)), {"huy": ["fly", "walk"], "phuong": ["flap"]})

    def test_missing_failing_partial_and_ok(self):
        self.blender()
        code, g = self.gate("--gate", "G2")
        rows = self.lines(g)
        self.assertEqual(len(rows), 2, "one line per model with an action; presets and still models skipped")
        self.assertFalse(any(r["ok"] for r in rows))
        self.assertIn("motion test huy: fly, walk (renders3d/motion-huy/, motion-check ok; "
                      "tools/blender/blender.py motion-test) (no renders3d/motion-<asset>/ with motion.json)",
                      [r["text"] for r in rows])
        r3 = self.media / "renders3d"
        motion_json(r3 / "motion-huy", actions=("walk",))
        code, g = self.gate("--gate", "G2")
        self.assertIn("(motion-huy lacks fly)", self.lines(g)[0]["text"])
        motion_json(r3 / "motion-huy_v02", actions=("walk", "fly"), bad=("fly",))
        code, g = self.gate("--gate", "G2")
        self.assertIn("motion-huy_v02: motion-check FAIL on fly (fix the rig, not the clip)", self.lines(g)[0]["text"])
        motion_json(r3 / "motion-huy_v03", actions=("walk", "fly"))
        motion_json(r3 / "motion-phuong", actions=("flap",))
        code, g = self.gate("--gate", "G2")
        self.assertTrue(all(r["ok"] for r in self.lines(g)), self.lines(g))
        code, out = self.run_status()
        self.assertIn("motion tests (renders3d/): motion-huy_v03 OK, motion-phuong OK", out)

    def test_past_g2_keeps_passing(self):
        self.blender(g2=True)
        code, g = self.gate("--gate", "G3")
        self.assertEqual(self.lines(g), [])
        code, g = self.gate("--gate", "G2")
        self.assertEqual(self.lines(g), [], "an episode past G2 is not held back by the new rule")

    def test_other_methods_have_no_motion_lines(self):
        code, g = self.gate("--gate", "G2")
        self.assertEqual(self.lines(g), [])


if __name__ == "__main__":
    unittest.main()
