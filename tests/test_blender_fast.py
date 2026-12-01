"""Fast one-shot 3D pipeline (issue #108): frozen render presets (tools/blender/render_presets.json), blender.py render
--preset with verified / segmented / upscaled encode and the free-disk check, render --scene (blendscene.py),
playblast, bench (SSIM, flicker, pick rule), flicker. A fake Blender and a fake ffmpeg (tests/fastfakes.py): nothing
renders. Blender-gated part: every preset applies to a factory scene with nothing skipped (background, no render)."""
import collections, json, os, re, subprocess, tempfile, textwrap, unittest
from pathlib import Path
from unittest import mock

import helpers
from fastfakes import BL, FastCase, fastcli, shot

rp = helpers.load("blender/render_presets.py", "film_rp_t")
fr = helpers.load("blender/fastrender.py", "film_fr_t")
try:
    bm = helpers.load("blender/benchmetrics.py", "film_bm_t")
except ImportError:            # numpy / Pillow missing
    bm = None


class TestPresets(unittest.TestCase):
    def test_json_is_valid_and_frozen_names_exist(self):
        data = rp.load()
        self.assertEqual(rp.validate(data), [])
        for name in ("final", "cycles-fast", "eevee-fast", "playblast-wb", "playblast-eevee", "cycles-fast-cmist"):
            self.assertIn(name, rp.names(data))
        f4 = rp.get("cycles-fast")
        self.assertEqual((f4["engine"], f4["render_height"], f4["samples"], f4["adaptive_threshold"]),
                         ("cycles", 720, 8, 0.06))
        self.assertEqual(f4["cycles"]["transparent_max_bounces"], 6)
        self.assertFalse(f4["cycles"]["use_light_tree"])
        self.assertEqual(f4["mist"], "cheap")
        cm = rp.get("cycles-fast-cmist")
        self.assertEqual((cm["mist"], cm["requires_bench"], cm["samples"]), ("compositor", True, 8), "base merged")
        self.assertNotIn("base", cm)

    def test_every_key_is_whitelisted_and_numbers_only(self):
        data = rp.load()
        for name, p in data["presets"].items():
            for sec, keys in rp.SECTIONS.items():
                for k in (p.get(sec) or {}):
                    self.assertIn(k, keys, f"{name}.{sec}.{k}")
            for k, v in (p.get("measured") or {}).items():
                if k != "date":
                    self.assertTrue(isinstance(v, (int, float, list)), f"{name}.measured.{k}")
        text = json.dumps(data)
        self.assertNotRegex(text, r"[A-Za-z]:[\\/]|/projects/|/out/|son-hai|saban|flycam", "no paths or project names")

    def test_validate_catches_mistakes(self):
        good = rp.load()
        bad = json.loads(json.dumps(good))
        bad["presets"]["cycles-fast"]["cycles"]["max_bounce"] = 4
        bad["presets"]["cycles-fast"]["samples"] = 0
        bad["presets"]["eevee-fast"]["eevee"]["use_raytracing"] = "yes"
        bad["presets"]["final"]["colour"] = 1
        bad["presets"]["cycles-fast-cmist"]["base"] = "nope"
        bad["presets"]["playblast-wb"]["mist"] = "fog"
        bad["presets"]["final"]["measured"]["scene"] = "my project"
        errs = "\n".join(rp.validate(bad))
        for frag in ("cycles.max_bounce: not a whitelisted", "cycles-fast.samples", "use_raytracing: must be bool",
                     "unknown key 'colour'", "base: 'nope'", "playblast-wb.mist", "measured.scene"):
            self.assertIn(frag, errs)
        with self.assertRaises(rp.PresetError):
            rp.get("nope")

    def test_render_size(self):
        p = rp.get("cycles-fast")
        self.assertEqual(rp.render_size(p, (1920, 1080)), (1280, 720))
        self.assertEqual(rp.render_size(p, (1280, 720)), (1280, 720), "never larger than the spec")
        self.assertEqual(rp.render_size(p, (64, 36)), (64, 36))
        w, h = rp.render_size(p, (1080, 1920))
        self.assertEqual((w % 2, h), (0, 720))
        self.assertEqual(rp.render_size(rp.get("final"), (1920, 1080)), (1920, 1080))
        self.assertTrue(rp.needs_upscale(p, (1920, 1080), (1280, 720)))
        self.assertFalse(rp.needs_upscale(p, (1280, 720), (1280, 720)))
        self.assertFalse(rp.needs_upscale(rp.get("eevee-fast"), (1920, 1080), (1280, 720)))


class TestFastRender(helpers.TmpDirCase, unittest.TestCase):
    def test_disk_need(self):
        n = fr.disk_need(1008, (1920, 1080))
        self.assertAlmostEqual(n / 1e9, 1008 * 1920 * 1080 * (4.2 + fr.MP4_BYTES_PER_PIXEL) * 1.15 / 1e9, places=3)
        self.assertGreater(n, 9e9, "1008 1080p PNGs need ~9.6 GB with the margin")
        seg = fr.disk_need(1008, (1920, 1080), segment=200, delete=True)
        self.assertLess(seg, n / 2)
        self.assertGreater(fr.disk_need(10, (64, 36), ["depth", "normal", "mask"], masks=3), fr.disk_need(10, (64, 36)))
        self.assertIsNone(fr.disk_message(1 * fr.GB, 10 * fr.GB, "D:\\x", 2))
        msg = fr.disk_message(9 * fr.GB, 10 * fr.GB, "D:\\x", 2)
        self.assertIn("--segment N --delete-frames", msg)
        self.assertIn("9.0 GB", msg)

    def test_free_bytes_walks_up_to_an_existing_parent(self):
        Usage = collections.namedtuple("U", "total used free")
        seen = []
        free, where = fr.free_bytes(self.tmp / "a" / "b" / "c", usage=lambda p: seen.append(p) or Usage(1, 1, 123))
        self.assertEqual((free, Path(where)), (123, self.tmp))

    def test_segment_plan_and_filters(self):
        self.assertEqual(fr.segment_plan(list(range(1, 8)), 3), [[1, 2, 3], [4, 5, 6], [7]])
        self.assertEqual(fr.upscale_filter((1920, 1080)), "scale=1920:1080:flags=lanczos,unsharp=5:5:0.6")
        cmd = fr.encode_cmd("ff", "/x", 5, 10, 24, "o.mp4", "scale=2:2")
        self.assertEqual(cmd[cmd.index("-start_number") + 1], "5")
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "10")
        self.assertEqual(cmd[cmd.index("-vf") + 1], "scale=2:2")
        self.assertIn("libx264", cmd)

    def test_count_frames_reads_progress(self):
        R = collections.namedtuple("R", "returncode stdout stderr")
        self.assertEqual(fr.count_frames("ff", "x", run=lambda *a, **k: R(0, "frame=10\nframe=1008\nprogress=end\n", "")), 1008)
        self.assertIsNone(fr.count_frames("ff", "x", run=lambda *a, **k: R(1, "", "bad")))

    def test_bench_frames(self):
        sp, run = fr.bench_frames(1, 1008)
        self.assertEqual(len(sp), 24)
        self.assertEqual((sp[0], sp[-1]), (1, 1008))
        self.assertEqual(run, [503, 504, 505, 506])
        sp, run = fr.bench_frames(1, 10, spread=24, run=4, run_at=9)
        self.assertEqual(sp, list(range(1, 11)))
        self.assertEqual(run, [7, 8, 9, 10], "clamped to the end")
        self.assertEqual(fr.steady([5.0, 1.0, 2.0]), 1.5)
        self.assertEqual(fr.project_minutes(2.56, 1008), 43.0)

    def test_pick_rule_reproduces_the_owner_choice(self):
        res = {"cycles-fast": {"minutes": 43.5, "ssim": 0.887, "flicker_ratio": 1.28},
               "eevee-fast": {"minutes": 30.4, "ssim": 0.80, "flicker_ratio": 1.9},
               "slow-good": {"minutes": 72.0, "ssim": 0.93, "flicker_ratio": 1.0}}
        picked, verdict, closest = fr.pick(res)
        self.assertEqual(picked, "cycles-fast")
        self.assertFalse(verdict["eevee-fast"]["pass"])
        self.assertIn("SSIM", verdict["eevee-fast"]["why"][0])
        self.assertIn("min", verdict["slow-good"]["why"][0])
        res["cycles-fast"]["minutes"] = 60
        picked, verdict, closest = fr.pick(res)
        self.assertIsNone(picked)
        self.assertIn(closest, res)
        res["fast2"] = {"minutes": 20, "ssim": 0.9, "flicker_ratio": 1.1}
        self.assertEqual(fr.pick(res)[0], "fast2", "the fastest passing preset")

    def test_vram_poller(self):
        vals = iter([7000, 9100, 8000] + [None] * 1000)
        with fr.VramPoller(query=lambda: next(vals), every=0.01) as vp:
            import time
            time.sleep(0.15)
        self.assertEqual(vp.peak, 9100)
        with fr.VramPoller(query=lambda: None, every=0.01) as vp:
            pass
        self.assertIsNone(vp.peak)


@unittest.skipUnless(bm, "numpy / Pillow not installed")
class TestMetrics(unittest.TestCase):
    def test_ssim(self):
        import numpy as np
        rng = np.random.default_rng(1)
        a = rng.uniform(0, 255, (90, 160)).astype("float32")
        self.assertAlmostEqual(bm.ssim(a, a), 1.0, places=6)
        noisy = np.clip(a + rng.normal(0, 25, a.shape), 0, 255)
        self.assertLess(bm.ssim(a, noisy), 0.95)
        with self.assertRaises(ValueError):
            bm.ssim(a, a[:10])

    def test_flicker_rises_with_noise_not_with_motion(self):
        import numpy as np
        yy, xx = np.mgrid[0:180, 0:320]

        def frame(k, noise, seed):
            base = 128 + 60 * np.sin((xx + 2 * k) * 0.3) * np.cos(yy * 0.25)
            return (base + np.random.default_rng(seed + k).normal(0, noise, base.shape)).astype("float32")
        moving = bm.flicker([frame(k, 0.0, 0) for k in range(4)], radius=4)
        noisy = bm.flicker([frame(k, 12.0, 0) for k in range(4)], radius=4)
        self.assertEqual(moving["pairs"], 3)
        self.assertLess(moving["tex"], 0.5, "pure motion is compensated")
        self.assertGreater(noisy["tex"], 3 * max(moving["tex"], 0.1))
        with self.assertRaises(ValueError):
            bm.flicker([frame(0, 0, 0)])


class TestRenderPreset(FastCase):
    def test_preset_render_upscales_and_verifies(self):
        self.spec_path.write_text(json.dumps(shot(size=[1920, 1080], seconds=0.25)), encoding="utf-8")
        out = self.tmp / "r"
        with mock.patch.object(fastcli(self.bl).fr, "free_bytes", lambda p: (500 * fr.GB, str(p))):
            code, so, err = self.run_cli("render", self.spec_path, "--out", out, "--preset", "cycles-fast")
        self.assertEqual(code, 0, err + so)
        (call,) = self.calls()
        self.assertEqual(self.opt(call, "--preset"), "cycles-fast")
        self.assertEqual(self.opt(call, "--engine"), "cycles", "the preset's engine")
        self.assertNotIn("--mp4", call, "ffmpeg encodes")
        info = self.render_json(out)
        self.assertEqual(info["size"], [1280, 720])
        self.assertEqual(info["output_size"], [1920, 1080])
        self.assertEqual(info["upscale"], "scale=1920:1080:flags=lanczos,unsharp=5:5:0.6")
        self.assertEqual(info["mp4"]["decoded_frames"], 3)
        enc = [c for c in self.ffcalls() if "-vf" in c]
        self.assertEqual(len(enc), 1)
        self.assertIn("lanczos", enc[0][enc[0].index("-vf") + 1])
        self.assertTrue(any("null" in c for c in self.ffcalls()), "the mp4 is decoded and counted")
        self.assertIn("-> 1920x1080", so)

    def test_refusals_never_start_blender(self):
        bench = self.tmp / "bench.json"
        bench.write_text(json.dumps({"passed": ["cycles-fast"], "source": str(self.spec_path.resolve())}))
        cases = [(["--preset", "nope"], "is not one of"),
                 (["--preset", "cycles-fast", "--samples", "4"], "frozen"),
                 (["--preset", "cycles-fast", "--preview"], "frozen"),
                 (["--preset", "cycles-fast", "--engine", "eevee"], "contradicts"),
                 (["--preset", "cycles-fast-cmist"], "run `blender.py bench`"),
                 (["--preset", "cycles-fast-cmist", "--bench", bench], "did not pass"),
                 (["--delete-frames"], "--delete-frames needs --segment"),
                 (["--segment", "1"], "at least 2"),
                 (["--preset", "final", "--camera-path", bench], "--camera-path is for --scene")]
        for i, (extra, frag) in enumerate(cases):
            code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / f"o{i}", *extra)
            self.assertEqual(code, 2, f"{extra}: {err}")
            self.assertIn(frag, err, extra)
        self.assertEqual(self.calls(), [])

    def test_requires_bench_passes_with_a_bench_that_listed_it(self):
        bench = self.tmp / "bench.json"
        bench.write_text(json.dumps({"passed": ["cycles-fast-cmist"], "source": str(self.spec_path.resolve())}))
        code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r", "--preset",
                                     "cycles-fast-cmist", "--bench", bench)
        self.assertEqual(code, 0, err)
        other = self.tmp / "other.json"
        other.write_text(json.dumps({"passed": ["cycles-fast-cmist"], "source": str(self.tmp / "x.json")}))
        code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r2", "--preset",
                                     "cycles-fast-cmist", "--bench", other)
        self.assertEqual(code, 2)
        self.assertIn("measured on x.json", err)

    def test_no_ffmpeg(self):
        self.no_ffmpeg()
        self.spec_path.write_text(json.dumps(shot(size=[1920, 1080], seconds=0.25)), encoding="utf-8")
        code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "a", "--preset", "cycles-fast")
        self.assertEqual(code, 2)
        self.assertIn("upscales with ffmpeg", err)
        code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "b", "--segment", "2")
        self.assertEqual(code, 2)
        self.assertIn("--segment needs ffmpeg", err)
        self.assertEqual(self.calls(), [])
        code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "c", "--preset", "eevee-fast")
        self.assertEqual(code, 0, err)
        self.assertIn("--mp4", self.calls()[0], "no upscale: Blender's encoder, unverified")
        self.assertEqual(self.render_json(self.tmp / "c")["mp4"]["encoder"], "blender")

    def test_decoded_count_mismatch_fails_and_keeps_frames(self):
        os.environ["FAKE_FF_BAD"] = "all"
        out = self.tmp / "r"
        code, so, err = self.run_cli("render", self.spec_path, "--out", out, "--preset", "final")
        self.assertEqual(code, 1)
        self.assertIn("decodes to 5 frames, expected 6", err)
        self.assertEqual(len(list((out / "beauty").iterdir())), 6)

    def test_disk_check_refuses(self):
        Usage = collections.namedtuple("U", "total used free")
        self.spec_path.write_text(json.dumps(shot(size=[1920, 1080], seconds=40, fps=24)), encoding="utf-8")
        with mock.patch.object(fastcli(self.bl).fr.shutil, "disk_usage", lambda p: Usage(100 * fr.GB, 0, 5 * fr.GB)):
            code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r", "--preset", "final")
            self.assertEqual(code, 2)
            self.assertIn("--segment N --delete-frames", err)
            code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r", "--preset", "final",
                                         "--dry-run")
            self.assertEqual(code, 0)
            self.assertIn("would be refused", so)
            code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r", "--preset", "final",
                                         "--segment", "100", "--delete-frames", "--dry-run")
            self.assertNotIn("would be refused", so)
            self.assertIn("ffmpeg every 100 frames", so)
        self.assertEqual(self.calls(), [])

    def test_segmented_encode_during_render(self):
        os.environ["FAKE_SLOW"] = "0.3"
        out = self.tmp / "s"
        code, so, err = self.run_cli("render", self.spec_path, "--out", out, "--segment", "2")
        self.assertEqual(code, 0, err + so)
        info = self.render_json(out)
        self.assertEqual(info["mp4"], {"file": "beauty.mp4", "encoder": "ffmpeg", "segments": 3, "decoded_frames": 6,
                                       "deleted_frames": 0})
        self.assertEqual(sorted(p.name for p in (out / "segments").glob("*.mp4")),
                         ["seg_0001.mp4", "seg_0002.mp4", "seg_0003.mp4"])
        self.assertIn("frames=6", (out / "beauty.mp4").read_text())
        done = [json.loads(l)[1] for l in self.log.read_text().splitlines() if l.startswith('["DONE"')][0]
        first_seg = min(c[0] for c in self.ffcalls() if c[-1].endswith("seg_0001.mp4"))
        self.assertLess(first_seg, done, "segment 1 was encoded while Blender still rendered")
        self.assertEqual(len(list((out / "beauty").iterdir())), 6)

    def test_delete_frames_only_after_verification(self):
        out = self.tmp / "d"
        code, so, err = self.run_cli("render", self.spec_path, "--out", out, "--segment", "2", "--delete-frames")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(p.name for p in (out / "beauty").iterdir()), ["0001.png", "0003.png", "0005.png"])
        self.assertEqual(self.render_json(out)["mp4"]["deleted_frames"], 3)
        os.environ["FAKE_FF_BAD"] = "seg_0002.mp4"
        out = self.tmp / "e"
        code, so, err = self.run_cli("render", self.spec_path, "--out", out, "--segment", "2", "--delete-frames")
        self.assertEqual(code, 1)
        self.assertIn("segment 2 decodes to 1 frames, expected 2", err)
        kept = sorted(p.name for p in (out / "beauty").iterdir())
        self.assertIn("0003.png", kept)
        self.assertIn("0006.png", kept, "nothing after the failed segment is deleted")
        self.assertIn("0004.png", kept)

    def test_review_gets_the_mp4(self):
        events = []

        class Hook:
            def start(self, m): events.append(("start", m))
            def update(self, *a, **k): events.append(("update",))
            def failed(self, m): events.append(("failed", m))
            def finish(self, renders): events.append(("finish", renders))
        with mock.patch.object(self.bl, "review_hook", lambda a, **k: Hook()):
            code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r", "--preset", "final",
                                         "--review", "b1")
        self.assertEqual(code, 0, err)
        (renders,) = [e[1] for e in events if e[0] == "finish"]
        self.assertTrue(str(renders[0]["video"]).endswith("beauty.mp4"))
        self.assertTrue(str(renders[0]["image"]).endswith("0001.png"))


class TestScene(FastCase):
    def setUp(self):
        super().setUp()
        self.blend = self.tmp / "set.blend"
        self.blend.write_bytes(b"BLENDER-fake")

    def test_render_scene_as_is(self):
        out = self.tmp / "r"
        code, so, err = self.run_cli("render", "--scene", f"{self.blend}#CamB", "--out", out, "--preset", "eevee-fast",
                                     "--frames", "2:5")
        self.assertEqual(code, 0, err + so)
        info_call, render_call = self.calls()
        self.assertEqual(self.opt(info_call, "--task"), "info")
        self.assertEqual(Path(render_call[2]), self.blend.resolve(), "the .blend is opened before the script")
        self.assertEqual(Path(render_call[render_call.index("-P") + 1]).name, "blendscene.py")
        self.assertEqual(self.opt(render_call, "--camera"), "CamB")
        self.assertEqual(self.opt(render_call, "--preset"), "eevee-fast")
        self.assertEqual(self.opt(render_call, "--frames"), "2:5")
        self.assertEqual(sorted(p.name for p in (out / "beauty").iterdir()), ["0002.png", "0003.png", "0004.png",
                                                                              "0005.png"])
        self.assertEqual(self.render_json(out)["mp4"]["decoded_frames"], 4)

    def test_scene_refusals(self):
        for extra, frag in ((["--scene", self.tmp / "missing.blend"], "not an existing .blend"),
                            (["--scene", self.blend, "--frames", "1:99"], "the .blend's frames are 1..6"),
                            (["--scene", self.blend, "--look", "clay"], "--look is for shot3d.json"),
                            (["--scene", self.blend, "--passes", "depth"], "beauty only"),
                            ([], "give a shot3d.json")):
            code, so, err = self.run_cli("render", "--out", self.tmp / "o", *extra)
            self.assertEqual(code, 2, f"{extra} {err}")
            self.assertIn(frag, err)

    def test_camera_path_is_checked_and_passed(self):
        bad = self.tmp / "bad.json"
        bad.write_text("{}")
        code, so, err = self.run_cli("render", "--scene", self.blend, "--out", self.tmp / "o", "--camera-path", bad)
        self.assertEqual(code, 2)
        self.assertIn("not a camera path", err)
        path = self.tmp / "path.json"
        path.write_text(json.dumps({"fps": 24, "points": [[0, 0, 1], [1, 0, 1], [2, 0, 1]]}))
        os.environ["FAKE_BLEND_RANGE"] = "1:3"
        code, so, err = self.run_cli("render", "--scene", self.blend, "--out", self.tmp / "p", "--camera-path", path)
        self.assertEqual(code, 0, err)
        self.assertEqual(Path(self.opt(self.calls()[-1], "--camera-path")), path.resolve())

    def test_still_scene(self):
        png = self.tmp / "look_v01.png"
        code, so, err = self.run_cli("still", "--scene", self.blend, "--frame", "3", "--out", png, "--preset", "final")
        self.assertEqual(code, 0, err)
        self.assertTrue(png.is_file())
        self.assertTrue((self.tmp / "look_v01.render.json").is_file())
        self.assertEqual(self.opt(self.calls()[-1], "--frames"), "3")

    def test_check_scene_inspects(self):
        os.environ["FAKE_INSPECT"] = json.dumps({"warnings": ["host grass: LOD by camera distance per frame"],
                                                 "info": ["mist fog: shown solid"], "hosts": [{}], "mist": [{}]})
        code, so, err = self.run_cli("check", "--scene", self.blend)
        self.assertEqual(code, 0, err)
        self.assertIn("WARNING: set.blend: host grass", so)
        self.assertIn("INFO: set.blend: mist fog", so)
        code, so, err = self.run_cli("check", "--scene", self.blend, "--strict")
        self.assertEqual(code, 1)
        self.assertEqual(self.opt(self.calls()[-1], "--task"), "inspect")

    def test_check_deep_inspects_blend_assets_only(self):
        # only fastcli's deep_check here: motioncli's (scene.py --pose-only) has its own tests (r4 integration)
        only = mock.patch.object(self.bl, "CLI_MODULES", ("fastcli",))
        fresh = mock.patch.object(self.bl, "_CLI", None)
        only.start(), fresh.start()
        self.addCleanup(only.stop)
        self.addCleanup(fresh.stop)
        spec = self.tmp / "s.json"
        spec.write_text(json.dumps(shot(assets=[{"id": "set", "src": "set.blend"}, {"id": "hero", "src": "preset:giot"}])))
        code, so, err = self.run_cli("check", spec)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls(), [], "plain check never starts Blender")
        code, so, err = self.run_cli("check", spec, "--deep")
        self.assertEqual(code, 0, err)
        (call,) = self.calls()
        self.assertEqual(Path(call[2]), self.blend.resolve())
        code, so, err = self.run_cli("check")
        self.assertEqual(code, 2)


class TestPlayblastBench(FastCase):
    def test_playblast_spec(self):
        out = self.tmp / "pb"
        code, so, err = self.run_cli("playblast", self.spec_path, "--out", out)
        self.assertEqual(code, 0, err + so)
        (call,) = self.calls()
        self.assertEqual(self.opt(call, "--preset"), "playblast-wb")
        self.assertEqual(self.opt(call, "--size"), "960x540")
        self.assertEqual(self.opt(call, "--passes"), "none")
        self.assertTrue((out / "beauty.mp4").is_file())
        self.assertEqual(self.render_json(out)["size"], [960, 540])
        code, so, err = self.run_cli("playblast", self.spec_path, "--out", self.tmp / "pe", "--eevee", "--size", "640x360")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.opt(self.calls()[-1], "--preset"), "playblast-eevee")
        self.assertEqual(self.render_json(self.tmp / "pe")["size"], [640, 360])

    def test_playblast_scene_and_refusals(self):
        blend = self.tmp / "s.blend"
        blend.write_bytes(b"x")
        code, so, err = self.run_cli("playblast", "--scene", blend, "--out", self.tmp / "pb")
        self.assertEqual(code, 0, err)
        self.assertEqual(Path(self.calls()[-1][self.calls()[-1].index("-P") + 1]).name, "blendscene.py")
        code, so, err = self.run_cli("playblast", self.spec_path, "--scene", blend, "--out", self.tmp / "x")
        self.assertEqual(code, 2)
        code, so, err = self.run_cli("playblast", "--out", self.tmp / "x")
        self.assertEqual(code, 2)

    @unittest.skipUnless(bm, "numpy / Pillow not installed")
    def test_bench_end_to_end(self):
        self.spec_path.write_text(json.dumps(shot(seconds=2.0)), encoding="utf-8")     # 24 frames at 12 fps
        os.environ["FAKE_NOISE"] = json.dumps({"final": 1.0, "cycles-fast": 2.0, "eevee-fast": 40.0})
        os.environ["FAKE_TIMES"] = json.dumps({"final": 9.0, "cycles-fast": 1.0, "eevee-fast": 0.5})
        locks = []
        real = self.bl.gpu.gpu_lock

        def spy(*a, **k):
            locks.append(a[0])
            return real(*a, **k)
        fc = fastcli(self.bl)
        out = self.tmp / "bench"
        with mock.patch.object(self.bl.gpu, "gpu_lock", spy), mock.patch.object(fc, "VRAM_QUERY", lambda: 9000):
            code, so, err = self.run_cli("bench", self.spec_path, "--out", out, "--spread", "6", "--run", "3",
                                         "--budget-min", "1")
        self.assertEqual(code, 0, err + so)
        self.assertEqual(len(locks), 1, "one GPU turn for every preset")
        calls = self.calls()
        self.assertEqual([self.opt(c, "--preset") for c in calls], ["final", "cycles-fast", "eevee-fast"])
        self.assertEqual(self.opt(calls[1], "--engine"), "cycles")
        data = json.loads((out / "bench.json").read_text())
        self.assertEqual(data["picked"], "cycles-fast")
        self.assertEqual(data["passed"], ["cycles-fast"])
        self.assertEqual(data["presets"]["cycles-fast"]["minutes"], 0.4)
        self.assertEqual(data["presets"]["cycles-fast"]["vram_peak_mib"], 9000)
        self.assertLess(data["presets"]["eevee-fast"]["ssim"], data["presets"]["cycles-fast"]["ssim"])
        self.assertGreater(data["presets"]["eevee-fast"]["flicker_ratio"], 1.35)
        self.assertEqual(data["source"], str(self.spec_path.resolve()))
        self.assertTrue((out / "sheet.png").is_file())
        self.assertIn("picked: cycles-fast", (out / "bench.txt").read_text())
        frames = self.opt(calls[0], "--frames").split(",")
        self.assertEqual(len(frames), len(set(data["frames"]["spread"]) | set(data["frames"]["run"])))
        # the bench.json lets a requires_bench preset through only when it passed there
        code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r", "--preset", "cycles-fast-cmist",
                                     "--bench", out / "bench.json")
        self.assertEqual(code, 2)
        self.assertIn("did not pass", err)

    def test_bench_dry_run_and_refusals(self):
        code, so, err = self.run_cli("bench", self.spec_path, "--out", self.tmp / "b", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("bench 3 presets (final, cycles-fast, eevee-fast)", so)
        self.assertEqual(self.calls(), [])
        code, so, err = self.run_cli("bench", self.spec_path, "--out", self.tmp / "b", "--presets", "nope")
        self.assertEqual(code, 2)

    @unittest.skipUnless(bm, "numpy / Pillow not installed")
    def test_flicker_cli(self):
        os.environ["FAKE_NOISE"] = json.dumps({"none": 6.0})
        out = self.tmp / "r"
        code, so, err = self.run_cli("render", self.spec_path, "--out", out, "--no-mp4")
        self.assertEqual(code, 0, err)
        js = self.tmp / "f.json"
        code, so, err = self.run_cli("flicker", out / "beauty", "--json", js)
        self.assertEqual(code, 0, err)
        self.assertIn("flicker beauty: 5 pairs", so)
        data = json.loads(js.read_text())
        self.assertEqual(data["pairs"], 5)
        code, so, err = self.run_cli("flicker", out / "beauty", "--json", js)
        self.assertEqual(code, 2, "never overwrites")
        code, so, err = self.run_cli("flicker", self.tmp / "nothing")
        self.assertEqual(code, 2)


class TestGpuLabel(FastCase):
    def test_label_names_the_scene_not_its_path(self):
        import argparse
        a = argparse.Namespace(cmd="render", spec=None, scene=str(self.tmp / "deep" / "set_v07.blend#Cam"))
        self.assertEqual(self.bl.gpu_label(a), "blender render set_v07")
        a = argparse.Namespace(cmd="lod-fix", src=str(self.tmp / "x.blend"))
        self.assertEqual(self.bl.gpu_label(a), "blender lod-fix x")


class TestMcpCommand(unittest.TestCase):
    def test_server_command_strips_windows_quotes(self):
        mc = helpers.load("blender/mcp_call.py", "film_mcp_call_test")
        env = {"FILM_BLENDER_MCP_CMD": '"C:\\Program Files\\bm\\blender-mcp.exe" --port 9876'}
        self.assertEqual(mc.server_command(env=env, nt=True), ["C:\\Program Files\\bm\\blender-mcp.exe", "--port", "9876"])
        self.assertEqual(mc.server_command(env={"FILM_BLENDER_MCP_CMD": "C:\\tools\\bm.exe --x"}, nt=True),
                         ["C:\\tools\\bm.exe", "--x"], "backslashes kept")
        self.assertEqual(mc.server_command(env={"FILM_BLENDER_MCP_CMD": "uvx 'blender mcp'"}, nt=False),
                         ["uvx", "blender mcp"])


def _blender():
    bl = helpers.load("blender/blender.py", "film_blender_cli_fast_probe")
    return bl.find()[0]


BLENDER = _blender()
SCRATCH = os.environ.get("FILM_TEST_SCRATCH") or (
    "D:/Projects/Danny/claude-film-lab-wt/r4-scratch/blender-speed" if os.name == "nt" else None)


@unittest.skipUnless(BLENDER, "Blender not found (presets are applied in a real Blender on the Windows PC)")
class TestPresetsInBlender(unittest.TestCase):
    def test_every_preset_applies_with_nothing_skipped(self):
        script = textwrap.dedent(f"""
            import importlib.util, json, sys
            import bpy
            sp = importlib.util.spec_from_file_location("rp", {str(BL / 'render_presets.py')!r})
            rp = importlib.util.module_from_spec(sp); sp.loader.exec_module(rp)
            out = {{}}
            for n in rp.names():
                out[n] = [bpy.context.scene.render.engine] + rp.apply(bpy.context.scene, rp.get(n), say=lambda m: None)
                out[n][0] = bpy.context.scene.render.engine
            print("RESULT " + json.dumps(out))
            """)
        env = dict(os.environ)
        if SCRATCH:
            os.makedirs(os.path.join(SCRATCH, "tmp"), exist_ok=True)
            env["TMP"] = env["TEMP"] = os.path.join(SCRATCH, "tmp")
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", script],
                           capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace", env=env)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        res = json.loads(next(l for l in r.stdout.splitlines() if l.startswith("RESULT "))[7:])
        for name, (engine, *skipped) in res.items():
            self.assertEqual(skipped, [], name)
        self.assertEqual(res["cycles-fast"][0], "CYCLES")
        self.assertEqual(res["playblast-wb"][0], "BLENDER_WORKBENCH")
        self.assertEqual(res["eevee-fast"][0], "BLENDER_EEVEE")

    def test_path_lod_on_a_moved_host(self):
        # #122 review: the path points must be measured in the host's space; with transform_space ORIGINAL a host at
        # x=100 saw the path point on top of its scatter point 100 m away and picked the far LOD
        script = textwrap.dedent(f"""
            import importlib.util, json
            import bpy
            sp = importlib.util.spec_from_file_location("lp", {str(BL / 'lodpath.py')!r})
            lp = importlib.util.module_from_spec(sp); sp.loader.exec_module(lp)
            for o in list(bpy.data.objects): bpy.data.objects.remove(o)
            col = bpy.context.scene.collection
            def obj(name, verts, data=None):
                me = data or bpy.data.meshes.new(name)
                if data is None: me.from_pydata(verts, [], [])
                o = bpy.data.objects.new(name, me); col.objects.link(o); return o
            bpy.ops.mesh.primitive_cube_add(size=0.3); near = bpy.context.object; near.name = "lod_near"
            cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); col.objects.link(cam)
            cam.location = (0, 0, 500)
            host = obj("host", [(0, 0, 0)]); host.location = (100, 0, 0)
            path = obj("film_lodpath", [(100, 0, 0)])
            ng = bpy.data.node_groups.new("scatter", "GeometryNodeTree")
            ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
            ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
            N, L = ng.nodes, ng.links
            gi, go = N.new("NodeGroupInput"), N.new("NodeGroupOutput")
            m2p = N.new("GeometryNodeMeshToPoints"); L.new(gi.outputs[0], m2p.inputs["Mesh"])
            ci = N.new("GeometryNodeObjectInfo"); ci.inputs["Object"].default_value = cam
            pos = N.new("GeometryNodeInputPosition")
            vd = N.new("ShaderNodeVectorMath"); vd.operation = "DISTANCE"
            L.new(pos.outputs["Position"], vd.inputs[0]); L.new(ci.outputs["Location"], vd.inputs[1])
            lt = N.new("ShaderNodeMath"); lt.operation = "LESS_THAN"; lt.inputs[1].default_value = 8.0
            L.new(vd.outputs["Value"], lt.inputs[0])
            ni = N.new("GeometryNodeObjectInfo"); ni.inputs["Object"].default_value = near
            iop = N.new("GeometryNodeInstanceOnPoints")
            L.new(m2p.outputs["Points"], iop.inputs["Points"]); L.new(ni.outputs["Geometry"], iop.inputs["Instance"])
            L.new(lt.outputs[0], iop.inputs["Selection"])
            ri = N.new("GeometryNodeRealizeInstances"); L.new(iop.outputs["Instances"], ri.inputs[0])
            L.new(ri.outputs[0], go.inputs[0])
            host.modifiers.new("gn", "NODES").node_group = ng
            changed = lp.add_path_lod(ng, path)
            dg = bpy.context.evaluated_depsgraph_get(); dg.update()
            print("RESULT " + json.dumps({{"changed": changed, "near_verts": len(host.evaluated_get(dg).data.vertices)}}))
            """)
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", script],
                           capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        res = json.loads(next(l for l in r.stdout.splitlines() if l.startswith("RESULT "))[7:])
        self.assertTrue(res["changed"])
        self.assertEqual(res["near_verts"], 8, "the scatter point on the path gets the near LOD (a cube, 8 vertices)")


if __name__ == "__main__":
    unittest.main()
