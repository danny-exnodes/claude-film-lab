"""tools/storage.py (#129): preflight on a fake disk, classes of the inventory, a clean-up plan that only prints, the
doctor line, and blender.py refusing a render that does not fit (before the GPU lock, no Blender started)."""
import ast
import hashlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import helpers

st = helpers.load("storage.py", "film_storage_test")
GB = 1024 ** 3


def tree_digest(root):
    h = hashlib.sha256()
    for d, _subs, files in sorted(os.walk(root)):
        for name in sorted(files):
            p = os.path.join(d, name)
            h.update(p.encode("utf-8"))
            h.update(Path(p).read_bytes())
    return h.hexdigest()


class TestEstimate(unittest.TestCase):
    def test_estimate_scales_with_frames_passes_and_preset(self):
        one = st.estimate(1, (1920, 1080), mp4=False)
        self.assertAlmostEqual(st.estimate(10, (1920, 1080), mp4=False), 10 * one, delta=10)
        self.assertGreater(st.estimate(10, (1920, 1080), passes=["depth", "normal"], mp4=False),
                           st.estimate(10, (1920, 1080), mp4=False))
        # cycles-fast renders 720p (render_presets.json): less than the default 1080p beauty
        self.assertLess(st.estimate(120, (1920, 1080), preset="cycles-fast", mp4=False),
                        st.estimate(120, (1920, 1080), mp4=False))
        # bench-v2: cycles-fast 120 frames at 720p wrote 332 MB of PNG; the estimate covers it with its margin
        cf = st.estimate(120, (1920, 1080), preset="cycles-fast", mp4=False)
        self.assertTrue(332e6 <= cf <= 3 * 332e6, cf)
        self.assertGreater(st.estimate(10, (1920, 1080), exr_mb=30, mp4=False), 10 * 30 * 1024 ** 2)

    def test_frame_count_and_size(self):
        self.assertEqual(st.frame_count("120"), 120)
        self.assertEqual(st.frame_count("1:120"), 120)
        self.assertEqual(st.frame_count("1,5,9"), 3)
        with self.assertRaises(st.Refused):
            st.size_arg("12x")


class TestPreflight(helpers.TmpDirCase, unittest.TestCase):
    def test_refused_on_a_full_fake_disk_ok_when_there_is_room(self):
        out = str(self.tmp / "r")
        with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "5.5", "FILM_STORAGE_MARGIN_GB": "5"}), \
                mock.patch.object(st, "on_system_drive", lambda p: False):
            r = st.preflight(out, 1000, (1920, 1080))
            self.assertFalse(r["ok"])
            self.assertIn("not enough disk", r["why"])
            self.assertTrue(st.preflight(out, 1, (64, 36))["ok"])
            code, so, err = helpers.run_main(st.main, ["preflight", "--out", out, "--frames", "1:1000",
                                                       "--size", "1920x1080"])
            self.assertEqual(code, 2, so + err)
            self.assertIn("refused", so)
        with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "500"}), \
                mock.patch.object(st, "on_system_drive", lambda p: False):
            code, so, err = helpers.run_main(st.main, ["preflight", "--out", out, "--frames", "120",
                                                       "--size", "1920x1080", "--json"])
            self.assertEqual(code, 0, so + err)
            self.assertTrue(json.loads(so)["ok"])
        self.assertFalse(os.path.exists(out), "preflight never creates the output")

    def test_long_output_on_the_system_drive_is_refused_even_with_room(self):
        with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "500"}), \
                mock.patch.object(st, "on_system_drive", lambda p: True):
            r = st.preflight(r"C:\Users\x\out\pb", 120, (960, 540))
            self.assertFalse(r["ok"])
            self.assertIn("system drive", r["why"])
            self.assertEqual(r["keep"], st.SYSTEM_KEEP_GB)
            self.assertTrue(st.preflight(r"C:\Users\x\one.png", 1, (64, 36))["ok"], "one small still is not long")
        with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "39"}), \
                mock.patch.object(st, "on_system_drive", lambda p: True):
            self.assertFalse(st.preflight(r"C:\Users\x\one.png", 1, (64, 36))["ok"], "C: keeps 40 GB free")

    def test_outputs_that_are_not_frames(self):
        # #235: comfy.py passed a GLB's 150 MB through exr_mb and counted PNG frames for a clip that is only an mp4
        size = (1280, 720)
        old = st.estimate(121, size)
        self.assertEqual(st.estimate(121, size, extra_bytes=0, png=True), old, "the old call is unchanged")
        mp4_only = st.estimate(121, size, png=False)
        self.assertLess(mp4_only, old / 10, "no PNG frames")
        self.assertEqual(mp4_only, st.estimate(121, size) - st.estimate(121, size, mp4=False))
        self.assertEqual(st.estimate(png=False, extra_bytes=150 * st.MB), int(150 * st.MB * st.SAFETY))
        self.assertEqual(st.estimate(1, None, png=False, mp4=True, extra_bytes=st.MB), int(st.MB * st.SAFETY))
        self.assertEqual(st.estimate(10, size, mp4=False, extra_bytes=st.MB) - st.estimate(10, size, mp4=False),
                         int(st.MB * st.SAFETY), "extra_bytes also adds to a render")
        self.assertEqual(st.estimate(10, size, passes=["depth"], png=False, mp4=False), 0, "passes are PNGs too")
        for bad in (dict(frames=10, size=None), dict(frames=10, size=None, png=False),
                    dict(frames=1, size=size, extra_bytes=-1)):
            with self.assertRaises(ValueError, msg=bad):
                st.estimate(**bad)
        glb = str(self.tmp / "m.glb")
        with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "5.1", "FILM_STORAGE_MARGIN_GB": "5"}), \
                mock.patch.object(st, "on_system_drive", lambda p: False):
            r = st.preflight(glb, extra_bytes=50 * st.MB, png=False)
            self.assertTrue(r["ok"], r)
            self.assertIn("for one file", r["line"])
            self.assertFalse(st.preflight(glb, extra_bytes=150 * st.MB, png=False)["ok"])
            self.assertIn("an mp4 of 121 frames", st.preflight(glb, 121, size, png=False)["line"])
            code, so, err = helpers.run_main(st.main, ["preflight", "--out", glb, "--no-png", "--extra-mb", "150"])
            self.assertEqual(code, 2, so + err)
            code, so, err = helpers.run_main(st.main, ["preflight", "--out", glb, "--no-png", "--extra-mb", "50",
                                                       "--json"])
            self.assertEqual((code, json.loads(so)["need"]), (0, int(50 * st.MB * st.SAFETY)))
            code, so, err = helpers.run_main(st.main, ["preflight", "--out", glb, "--no-png", "--frames", "121",
                                                       "--size", "1280x720", "--json"])
            self.assertEqual((code, json.loads(so)["need"]), (0, mp4_only))
            for argv in (["--extra-mb", "5"], ["--no-png", "--frames", "121"], ["--no-png", "--extra-mb", "-1"]):
                code, so, err = helpers.run_main(st.main, ["preflight", "--out", glb, *argv])
                self.assertEqual(code, 2, argv)
        with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "500"}), \
                mock.patch.object(st, "on_system_drive", lambda p: True):
            self.assertTrue(st.preflight(r"C:\x\m.glb", extra_bytes=150 * st.MB, png=False)["ok"], "a mesh under LONG_MB")
            self.assertFalse(st.preflight(r"C:\x\m.glb", extra_bytes=300 * st.MB, png=False)["ok"])
            self.assertFalse(st.preflight(r"C:\x\c.mp4", 121, size, png=False)["ok"], "a clip is a long output")

    def test_fake_free_per_drive(self):
        with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "C:=30,D:=2"}), \
                mock.patch.object(st, "drive_of", lambda p: "D:"):
            self.assertEqual(st.free_bytes("whatever"), 2 * GB)


class TestStatusAndDoctor(unittest.TestCase):
    def test_status_and_doctor_lines(self):
        with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "1"}):
            rows = st.status()
            self.assertTrue(rows)
            self.assertFalse(any(r["ok"] for r in rows))
            lines = st.doctor_lines()
            self.assertTrue(all(s == "WARN" and n.startswith("storage-") and " " not in n for s, n, _m in lines), lines)
            code, so, _ = helpers.run_main(st.main, ["status"])
            self.assertEqual(code, 1)
            code, so, _ = helpers.run_main(st.main, ["doctor"])
            self.assertEqual(code, 0)
            self.assertTrue(all(len(l.split("\t")) == 3 for l in so.strip().splitlines()), so)
        with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "999"}):
            self.assertTrue(all(s == "OK" for s, _n, _m in st.doctor_lines()))

    def test_doctor_sh_has_the_storage_line(self):
        src = (helpers.TOOLS / "doctor.sh").read_text(encoding="utf-8")
        self.assertIn('"$LAB/tools/storage.py" doctor', src)
        self.assertIn("never FAIL", src[src.index("Disk space (#129)"):][:300])


class TestInventoryAndPlan(helpers.TmpDirCase, unittest.TestCase):
    def build(self):
        r = self.tmp / "out"
        files = {
            "p/q01/style-frames/sf01.png": 3000,
            "p/characters/huy/huy_rig_v03.blend": 4000,
            "p/characters/huy/huy_raw_v01.glb": 2500,
            "p/characters/huy/huy_rig_v03.blend1": 1000,
            "p/renders3d/s01/beauty/0001.png": 2000,
            "p/renders3d/s01/beauty/0002.png": 2000,
            "p/renders3d/s01/beauty.mp4": 500,
            "p/renders3d/s02/beauty/0001.png": 2000,       # lifecycle keep
            "p/renders3d/s03/beauty/0001.png": 2000,       # purge-after-encode, mp4 verified
            "p/kept/beauty/0001.png": 1500,                # .film-keep marker wins
            "p/kept/beauty.mp4": 100,
            "_review/media/x.mp4": 1200,
            "_comfy/temp/t.png": 900,
            "mystery.bin": 700,
        }
        for rel, n in files.items():
            p = r / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(os.urandom(n))
        (r / "p/renders3d/s01/render.json").write_text(json.dumps({"frames": [1, 2]}), encoding="utf-8")
        (r / "p/renders3d/s02/render.json").write_text(json.dumps({"frames": [1], "outputs": {"lifecycle": "keep"}}),
                                                     encoding="utf-8")
        (r / "p/renders3d/s03/render.json").write_text(json.dumps(
            {"frames": [1], "lifecycle": "purge-after-encode", "mp4": {"decoded_frames": 1}}), encoding="utf-8")
        (r / "p/kept/render.json").write_text(json.dumps({"frames": [1]}), encoding="utf-8")
        (r / "p/kept/.film-keep").write_text("", encoding="utf-8")
        return r

    def classes(self, root):
        return {os.path.relpath(p, root).replace("\\", "/"): c for p, _s, c, _w, _r in st.scan([str(root)])}

    def test_classes(self):
        root = self.build()
        c = self.classes(root)
        self.assertEqual(c["p/q01/style-frames/sf01.png"], "approved")
        self.assertEqual(c["p/characters/huy/huy_rig_v03.blend"], "irreplaceable")
        self.assertEqual(c["p/characters/huy/huy_raw_v01.glb"], "irreplaceable")
        self.assertEqual(c["p/characters/huy/huy_rig_v03.blend1"], "intermediate")
        self.assertEqual(c["p/renders3d/s01/beauty/0001.png"], "regenerable")
        self.assertEqual(c["p/renders3d/s01/beauty.mp4"], "unknown", "the encoded mp4 is what stays")
        self.assertEqual(c["p/renders3d/s02/beauty/0001.png"], "irreplaceable")
        self.assertEqual(c["p/renders3d/s03/beauty/0001.png"], "regenerable")
        self.assertEqual(c["p/kept/beauty/0001.png"], "irreplaceable")
        self.assertEqual(c["_review/media/x.mp4"], "regenerable")
        self.assertEqual(c["_comfy/temp/t.png"], "intermediate")
        self.assertEqual(c["mystery.bin"], "unknown")
        inv = st.inventory([str(root)])
        self.assertEqual(sum(inv["classes"].values()), sum(f.stat().st_size for f in root.rglob("*") if f.is_file()))

    def test_plan_clean_only_prints_and_never_lists_kept_classes(self):
        root = self.build()
        before = tree_digest(root)
        code, so, err = helpers.run_main(st.main, ["plan-clean", str(root), "--min-mb", "0", "--shell", "sh"])
        self.assertEqual(code, 0, err)
        self.assertEqual(tree_digest(root), before, "plan-clean changed nothing on disk")
        cmds = [l for l in so.splitlines() if l and not l.startswith("#")]
        self.assertTrue(cmds)
        joined = "\n".join(cmds)
        for kept in ("style-frames", "huy_rig_v03.blend'", "huy_raw_v01.glb", "s02", "kept", "mystery.bin",
                     "beauty.mp4"):
            self.assertNotIn(kept, joined, kept)
        for gone in ("s01/beauty", "s03/beauty", "huy_rig_v03.blend1", "_review", "_comfy"):
            self.assertIn(gone, joined.replace("\\", "/"), gone)
        code, _so, err = helpers.run_main(st.main, ["plan-clean", str(root), "--category", "approved"])
        self.assertEqual(code, 2)
        self.assertIn("never", err)

    def test_no_code_path_deletes_moves_or_overwrites(self):
        tree = ast.parse((helpers.TOOLS / "storage.py").read_text(encoding="utf-8"))
        bad = {"remove", "unlink", "rmdir", "removedirs", "rmtree", "rename", "replace", "move", "truncate",
               "write_text", "write_bytes", "copy", "copyfile", "copytree", "makedirs", "mkdir"}
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in bad:
                if node.func.attr in ("replace", "copy") and not (
                        isinstance(node.func.value, ast.Name) and node.func.value.id in ("os", "shutil")):
                    continue                                # str.replace, dict.copy
                found.append((node.lineno, node.func.attr))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
                mode = node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else "r"
                if any(c in str(mode) for c in "wax+"):
                    found.append((node.lineno, f"open({mode})"))
        self.assertEqual(found, [], "storage.py must never write, move or delete")


class TestBlenderStorageGate(unittest.TestCase):
    """blender.py render/still/... refuse (exit 2) before the GPU lock when the render does not fit."""

    @classmethod
    def setUpClass(cls):
        import test_blender
        cls.T = test_blender

    def test_render_refused_on_a_full_disk_before_blender_or_the_lock(self):
        T = self.T

        class Case(T.FakeBlenderCase):
            def runTest(self):
                pass
        c = Case()
        c.setUp()
        try:
            with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "0.5"}):
                code, so, err = c.run_cli("render", c.spec_path, "--out", c.tmp / "r", "--no-mp4")
                self.assertEqual(code, 2, so + err)
                self.assertIn("not enough disk", err)
                self.assertFalse(c.log.exists(), "Blender never started")
                self.assertFalse((c.tmp / "gpu" / "gpu.owner").exists())
                code, so, err = c.run_cli("still", c.spec_path, "--frame", "1", "--out", c.tmp / "s.png")
                self.assertEqual(code, 2, so + err)
                code, so, err = c.run_cli("render", c.spec_path, "--out", c.tmp / "d", "--dry-run")
                self.assertEqual(code, 0, so + err)
                self.assertIn("would be refused", so)
            with mock.patch.dict(os.environ, {"FILM_STORAGE_FAKE_FREE_GB": "500"}):
                code, so, err = c.run_cli("render", c.spec_path, "--out", c.tmp / "ok", "--no-mp4")
                self.assertEqual(code, 0, so + err)
                self.assertIn("blender: storage: ~", so)
        finally:
            c.tearDown()


if __name__ == "__main__":
    unittest.main()
