"""Fast one-shot 3D pipeline (issue #108): frozen render presets (tools/blender/render_presets.json), blender.py render
--preset with verified / segmented / upscaled encode and the free-disk check, render --scene (blendscene.py),
playblast, bench (SSIM, flicker, pick rule), flicker. A fake Blender and a fake ffmpeg (tests/fastfakes.py): nothing
renders. Blender-gated part: every preset applies to a factory scene with nothing skipped (background, no render)."""
import collections, json, math, os, re, subprocess, sys, tempfile, textwrap, unittest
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
        f2 = rp.get("cycles-fast2")              # bench-v2 (#130): light tree on, 16 spp, OIDN on the GPU (#159)
        self.assertEqual((f2["samples"], f2["render_height"], f2["cycles"]["use_light_tree"],
                          f2["cycles"]["denoising_use_gpu"]), (16, 720, True, True))
        self.assertTrue(f2["measured"]["M"]["passed"] and f2["measured"]["L"]["passed"])
        self.assertFalse(rp.load()["presets"]["cycles-fast"]["measured"]["M"]["passed"], "cycles-fast stays frozen")
        cm = rp.get("cycles-fast-cmist")
        self.assertEqual((cm["mist"], cm["requires_bench"], cm["samples"]), ("compositor", True, 8), "base merged")
        self.assertNotIn("base", cm)

    def test_every_key_is_whitelisted_and_numbers_only(self):
        data = rp.load()
        for name, p in data["presets"].items():
            for sec, keys in rp.SECTIONS.items():
                for k in (p.get(sec) or {}):
                    self.assertIn(k, keys, f"{name}.{sec}.{k}")
            for k, v in (p.get("measured_v1_flycam") or {}).items():
                if k != "date":
                    self.assertTrue(isinstance(v, (int, float, list)), f"{name}.measured_v1_flycam.{k}")
            for load in rp.BENCH_LOADS:
                for k, v in ((p.get("measured") or {}).get(load) or {}).items():
                    self.assertTrue(isinstance(v, (int, float, list, bool)), f"{name}.measured.{load}.{k}")
        text = json.dumps(data).replace("measured_v1_flycam", "")
        self.assertNotRegex(text, r"[A-Za-z]:[\\/]|/projects/|/out/|son-hai|saban|flycam", "no paths or project names")

    def test_device_and_outputs_every_preset_gpu_png(self):
        # #130: every preset names a GPU backend and its beauty output; there is no CPU value
        data = rp.load()
        for name in rp.names(data):
            p = rp.get(name, data)
            self.assertIn(p["device"], ("optix", "cuda"), name)
            self.assertIn(p["outputs"]["beauty"], ("png8", "png16"), name)
        self.assertNotIn("cpu", rp.DEVICES)
        bad = json.loads(json.dumps(data))
        bad["presets"]["final"]["device"] = "cpu"
        bad["presets"]["eevee-fast"]["outputs"] = {"beauty": "exr16"}
        bad["presets"]["cycles-fast"]["outputs"] = {"beauty": "png8", "depth": "png16"}
        del bad["presets"]["playblast-wb"]["device"]
        errs = "\n".join(rp.validate(bad))
        for frag in ("final.device: 'cpu' is not one of optix, cuda", "eevee-fast.outputs.beauty: exr16 is the EXR "
                     "opt-in", "cycles-fast.outputs: an object", "playblast-wb: missing 'device'"):
            self.assertIn(frag, errs)
        self.assertEqual(rp.color_depth(rp.get("cycles-fast")), "8")
        self.assertEqual(rp.color_depth(dict(outputs={"beauty": "png16"})), "16")
        self.assertEqual(rp.color_depth(None), "8")

    def test_device_env(self):
        p = rp.get("cycles-fast")
        self.assertEqual(rp.device_env(p, {})["FILM_BLENDER_DEVICE"], "OPTIX")
        self.assertEqual(rp.device_env(dict(p, device="cuda"), {})["FILM_BLENDER_DEVICE"], "CUDA")
        self.assertEqual(rp.device_env(p, {"FILM_BLENDER_DEVICE": "CUDA"})["FILM_BLENDER_DEVICE"], "CUDA",
                         "the variable still wins (diagnosis run)")
        self.assertNotIn("FILM_BLENDER_DEVICE", rp.device_env(None, {}))

    def test_profile_sha256_ignores_notes_and_numbers(self):
        p = rp.get("cycles-fast")
        info = rp.profile(p)
        self.assertEqual(info["profile"], "cycles-fast")
        self.assertRegex(info["profile_sha256"], r"^[0-9a-f]{64}$")
        self.assertNotIn("profile_file", info)
        same = dict(p, note="other words", measured={"date": "2030-01-01"}, measured_v1_flycam=None)
        self.assertEqual(rp.profile_sha256(same), info["profile_sha256"])
        self.assertNotEqual(rp.profile_sha256(dict(p, samples=16)), info["profile_sha256"])
        self.assertEqual(rp.profile(None), {"profile": None, "profile_sha256": None})
        self.assertIn("profile_file", rp.profile(p, "/elsewhere/presets.json"))

    def test_measured_is_bench_v2_with_history(self):
        data = rp.load()
        cf = data["presets"]["cycles-fast"]
        self.assertEqual(cf["measured_v1_flycam"]["seconds_per_frame"], 2.56, "the 2026-11-30 numbers stay as history")
        for name in ("final", "cycles-fast", "eevee-fast"):
            m = data["presets"][name]["measured"]
            self.assertTrue(m["scene"].startswith("bench-v2"), name)
            self.assertIn("M", m, name)
            self.assertIn("RTX", m["machine"], name)
        bad = json.loads(json.dumps(data))
        bad["presets"]["final"]["measured"]["M"]["fps_ish"] = 1
        bad["presets"]["final"]["measured"]["X"] = {}
        bad["presets"]["eevee-fast"]["measured"].pop("date")
        bad["presets"]["cycles-fast"]["measured_v1_flycam"]["scene"] = "flycam2"
        errs = "\n".join(rp.validate(bad))
        for frag in ("final.measured.M.fps_ish: unknown key", "final.measured.X: unknown key",
                     "eevee-fast.measured: missing 'date'", "measured_v1_flycam.scene: unknown key"):
            self.assertIn(frag, errs)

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
                     "unknown key 'colour'", "base: 'nope'", "playblast-wb.mist", "measured.scene: numbers come from"):
            self.assertIn(frag, errs)
        with self.assertRaises(rp.PresetError):
            rp.get("nope")

    def test_workbench_auto_exposure(self):
        # #187: playblast-wb of a Cycles-lit .blend was nearly black; the preset probes one frame and lifts the exposure
        self.assertEqual(rp.get("playblast-wb")["auto_exposure"], {"target": 0.09, "max_stops": 3.0})
        for name in ("final", "cycles-fast", "cycles-fast2", "eevee-fast", "playblast-eevee"):
            self.assertIsNone(rp.get(name).get("auto_exposure"), name)
        self.assertEqual(rp.exposure_stops(0.0225, 0.09, 3.0), 2.0)
        self.assertEqual(rp.exposure_stops(0.001, 0.09, 3.0), 3.0, "capped")
        self.assertEqual(rp.exposure_stops(0.5, 0.09, 3.0), 0.0, "a bright frame is never darkened")
        self.assertEqual(rp.exposure_stops(None, 0.09, 3.0), 0.0)
        self.assertEqual(rp.exposure_stops(0.0, 0.09, 3.0), 0.0)
        # opaque pixels only; sRGB-encoded 0.5 is 0.214 linear
        self.assertAlmostEqual(rp.mean_luminance([0.5, 0.5, 0.5, 1.0, 1.0, 1.0, 1.0, 0.0]), 0.2140, places=3)
        self.assertIsNone(rp.mean_luminance([1.0, 1.0, 1.0, 0.0]))
        data = rp.load()
        for bad in ({"target": 0.09}, {"target": 2, "max_stops": 3.0}, {"target": 0.09, "max_stops": 9}, 2.0):
            doc = json.loads(json.dumps(data))
            doc["presets"]["playblast-wb"]["auto_exposure"] = bad
            self.assertTrue(any("playblast-wb.auto_exposure" in e for e in rp.validate(doc)), bad)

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


class TestCompositorMistFit(unittest.TestCase):
    """#183: compositor mist that replaces a volume follows that volume, not a fixed 8 km."""
    mist = helpers.load("blender/mist.py", "film_mist_t")

    def test_thin_volume_in_a_small_box_is_linear_to_the_box(self):
        # bench-v2: density 0.0007 x exp(-7/140) x noise 0.5 = 3.3e-4 /m, box corner 2.3 km away
        fit = self.mist.fit_compositor(0.000329, 2317.1)
        self.assertEqual((fit["start"], fit["depth"], fit["falloff"]), (0.0, 2317.1, "LINEAR"))
        self.assertAlmostEqual(fit["strength"], 1 - math.exp(-0.000329 * 2317.1), places=3)
        # what the old default did at 2 km: (2000 / 8000)^2 x 0.6 = 4 % mist, the volume hides 48 %
        d = self.mist.COMP_DEFAULT
        self.assertLess(((2000 - d["start"]) / d["depth"]) ** 2 * d["strength"], 0.04)
        self.assertAlmostEqual(2000 / fit["depth"] * fit["strength"], 1 - math.exp(-0.000329 * 2000), delta=0.05)

    def test_dense_volume_saturates_at_two_mean_free_paths(self):
        fit = self.mist.fit_compositor(0.002, 20000.0)
        self.assertEqual((fit["depth"], fit["falloff"]), (1000.0, "INVERSE_QUADRATIC"))
        self.assertAlmostEqual(fit["strength"], 1 - math.exp(-2), places=3)
        # Blender's INVERSE_QUADRATIC is sqrt(x): within 10 % of 1 - exp(-sigma d) here, LINEAR is off by up to 20 %
        for dist in (100.0, 300.0, 600.0, 1000.0):
            x = dist / fit["depth"]
            self.assertAlmostEqual(math.sqrt(x) * fit["strength"], 1 - math.exp(-0.002 * dist), delta=0.10)
        self.assertGreater(abs(0.3 * fit["strength"] - (1 - math.exp(-0.002 * 300.0))), 0.15)
        self.assertEqual(self.mist.fit_compositor(0.002, None)["depth"], 1000.0)

    def test_no_density_is_refused(self):
        for bad in (0, -1.0, None):
            with self.assertRaises(self.mist.MistError):
                self.mist.fit_compositor(bad, 1000.0)


class TestDefaultsWithoutBlender(unittest.TestCase):
    """scene.py / blendscene.py need bpy: their source is read (the real behaviour: test_blender_render on the lab PC)."""

    def src(self, name):
        return (helpers.TOOLS / "blender" / name).read_text(encoding="utf-8")

    def test_oidn_on_the_gpu_by_default_preset_wins(self):
        # #185 (owner 2026-12-01): every Cycles render denoises on the GPU, set before the preset is applied
        for name in ("scene.py", "blendscene.py"):
            self.assertRegex(self.src(name), r"(?m)^DENOISE_ON_GPU = True\b", name)
        s = self.src("blendscene.py")
        self.assertLess(s.index("sc.cycles.denoising_use_gpu = DENOISE_ON_GPU"), s.index("skipped = rp.apply(sc"))
        s = self.src("scene.py")
        self.assertLess(s.index("    denoise_default(sc)                   # the .blend"),
                        s.index("skipped = render_presets.apply(sc, preset, say)"))

    def test_encode_mp4_writes_no_stamp(self):
        # #180: the stamp date (©day) made every beauty.mp4 different bytes
        s = self.src("scene.py")
        body = s[s.index("def encode_mp4("):s.index("bpy.ops.render.render(animation=True")]
        self.assertIn('if name.startswith("use_stamp")', body)
        self.assertIn("setattr(enc.render, name, False)", body)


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

    def test_pick_subject_gate(self):
        # #164: a preset that passes on the whole frame but breaks the subject (black hair) is not picked
        res = {"eevee": {"minutes": 1, "ssim": 0.89, "flicker_ratio": 1.05, "subject_ssim": 0.55,
                         "subject_flicker_ratio": 1.1},
               "cyc": {"minutes": 5, "ssim": 0.95, "flicker_ratio": 1.2, "subject_ssim": 0.9,
                       "subject_flicker_ratio": 1.6}}
        picked, verdict, closest = fr.pick(res)
        self.assertIsNone(picked)
        self.assertIn(f"subject SSIM 0.55 < {fr.SUBJECT_SSIM_MIN}", verdict["eevee"]["why"])
        self.assertIn(f"subject flicker 1.60x > {fr.SUBJECT_FLICKER_MAX}x", verdict["cyc"]["why"])
        self.assertEqual(fr.pick(res, subject_ssim_min=None, subject_flicker_max=None)[0], "eevee", "gate off")
        res["eevee"]["subject_ssim"] = None             # no mask measured: the subject checks do not apply
        self.assertEqual(fr.pick(res)[0], "eevee")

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

    def test_subject_metrics(self):
        # #164: SSIM and flicker inside a subject mask see a local error the whole frame hides
        import numpy as np
        rng = np.random.default_rng(2)
        yy, xx = np.mgrid[0:360, 0:640]
        ref = (128 + 60 * np.sin(xx * 0.3) * np.cos(yy * 0.25)).astype("float32")
        mask = np.zeros(ref.shape, bool)
        mask[150:200, 280:360] = True                  # 1.7 % of the frame
        broken = ref.copy()
        broken[mask] = 0.0                             # the creature's hair rendered black
        self.assertGreater(bm.ssim(broken, ref), 0.95, "the whole frame barely notices")
        self.assertLess(bm.ssim(broken, ref, mask=mask), 0.2)
        self.assertIsNone(bm.ssim(ref, ref, mask=np.zeros(ref.shape, bool)))
        frames = [ref + rng.normal(0, 1, ref.shape) for _ in range(3)]
        noisy = [f.copy() for f in frames]
        for f in noisy:
            f[mask] += rng.normal(0, 25, int(mask.sum()))
        a = bm.flicker(frames, radius=2, masks=[mask] * 3)
        b = bm.flicker(noisy, radius=2, masks=[mask] * 3)
        self.assertGreater(b["subject"], 4 * a["subject"])
        self.assertLess(b["tex"], 1.5 * a["tex"], "the frame-wide median hides it")
        self.assertGreater(a["subject_share"], 0)
        self.assertNotIn("subject", bm.flicker(frames, radius=2))

    def test_mp4_frames_are_selected_by_number_at_any_fps(self):
        # R4 checklist 5: a 25/30 fps mp4 was seeked with 24 fps (start/24 s) -> wrong frames
        cmd = bm.mp4_cmd("ffmpeg", "c.mp4", 50, 25)
        vf = cmd[cmd.index("-vf") + 1]
        self.assertTrue(vf.startswith("select=gte(n\\,50),"), vf)
        self.assertNotIn("-ss", cmd)
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "25")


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

    @unittest.skipUnless(bm, "numpy / Pillow not installed")
    def test_still_with_render_height_preset_is_upscaled(self):
        # #155 (N6): still --preset cycles-fast --size 1920x1080 rendered 1280x720 and said nothing
        from PIL import Image
        self.no_ffmpeg()                                # Pillow path (the lab PC has no ffmpeg on PATH)
        png = self.tmp / "s_v01.png"
        code, so, err = self.run_cli("still", "--scene", self.blend, "--frame", "2", "--out", png, "--preset",
                                     "cycles-fast", "--size", "1920x1080")
        self.assertEqual(code, 0, err)
        with Image.open(png) as im:
            self.assertEqual(im.size, (1920, 1080))
        info = json.loads((self.tmp / "s_v01.render.json").read_text())
        self.assertEqual((info["size"], info["output_size"]), ([1280, 720], [1920, 1080]))
        self.assertIn("lanczos", info["upscale"])
        self.assertIn("1920x1080", so)
        self.assertFalse(list(self.tmp.glob(".*.up.png")), "no temp file left")
        # a shot3d still goes through blender.py cmd_still: same upscale
        self.spec_path.write_text(json.dumps(shot(size=[1920, 1080])), encoding="utf-8")
        png2 = self.tmp / "s_v02.png"
        code, so, err = self.run_cli("still", self.spec_path, "--frame", "1", "--out", png2, "--preset", "cycles-fast")
        self.assertEqual(code, 0, err)
        with Image.open(png2) as im:
            self.assertEqual(im.size, (1920, 1080))
        # a preset without render_height: nothing to do
        png3 = self.tmp / "s_v03.png"
        code, so, err = self.run_cli("still", "--scene", self.blend, "--frame", "2", "--out", png3, "--preset", "final",
                                     "--size", "320x180")
        self.assertEqual(code, 0, err)
        self.assertNotIn("output_size", json.loads((self.tmp / "s_v03.render.json").read_text()))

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


class TestResumeFast(FastCase):
    """#176: render --resume for .blend / preset renders (fastcli): journal.jsonl, only the missing and cut frames."""

    def setUp(self):
        super().setUp()
        self.blend = self.tmp / "set.blend"
        self.blend.write_bytes(b"BLENDER-fake")
        os.environ["FAKE_BLEND_RANGE"] = "1:12"
        self.out = self.tmp / "r"
        self.cmd = ["render", "--scene", self.blend, "--out", self.out, "--preset", "cycles-fast2"]

    def interrupt_after(self, k, cmd=None, first=1, last=12):
        """A full render, then what a kill during frame k leaves: no render.json / mp4, journal up to k-1 and a torn
        line, frame k cut, later frames missing, a stale claim."""
        code, so, err = self.run_cli(*(cmd or self.cmd))
        self.assertEqual(code, 0, so + err)
        j = (self.out / self.bl.JOURNAL).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(j), 1 + last - first + 1, "header + one line per frame")
        n = k - first
        (self.out / self.bl.JOURNAL).write_text("\n".join(j[:1 + n + 1]) + "\n" + j[1 + n + 1][:7], encoding="utf-8")
        (self.out / "render.json").unlink()
        (self.out / "beauty.mp4").unlink()
        for f in range(k + 1, last + 1):
            (self.out / "beauty" / f"{f:04d}.png").unlink()
        cut = self.out / "beauty" / f"{k:04d}.png"
        cut.write_bytes(cut.read_bytes()[:-12])
        (self.out / self.bl.CLAIM).write_text("999999999\n", encoding="utf-8")
        self.log.unlink()
        self.fflog.unlink()

    def test_journal_of_a_blend_preset_render(self):
        code, so, err = self.run_cli(*self.cmd)
        self.assertEqual(code, 0, so + err)
        head, *rows = [json.loads(l) for l in (self.out / self.bl.JOURNAL).read_text(encoding="utf-8").splitlines()]
        self.assertEqual((head["journal"], head["preset"], head["frames"]), (1, "cycles-fast2", list(range(1, 13))))
        self.assertEqual(head["profile_sha256"], rp.profile_sha256(rp.get("cycles-fast2")))
        self.assertEqual(head["source_sha256"], self.bl.sha256(str(self.blend)))
        self.assertEqual([r["frame"] for r in rows], list(range(1, 13)))

    def test_resume_blend_renders_the_cut_and_missing_frames_only(self):
        self.interrupt_after(6)
        kept = {f: (self.out / "beauty" / f"{f:04d}.png").read_bytes() for f in range(1, 6)}
        code, so, err = self.run_cli(*self.cmd, "--resume")
        self.assertEqual(code, 0, so + err)
        self.assertIn("5 frame(s) kept, 7 to render (6:12), 1 cut file(s) set aside", so)
        render_call = self.calls()[-1]
        self.assertEqual(Path(render_call[render_call.index("-P") + 1]).name, "blendscene.py")
        self.assertEqual(self.opt(render_call, "--frames"), "6:12")
        self.assertEqual(self.opt(render_call, "--preset"), "cycles-fast2")
        self.assertIsNone(self.opt(render_call, "--mp4"))
        self.assertTrue((self.out / "beauty" / "0006.png.partial").exists(), "the cut frame is set aside, not deleted")
        self.assertTrue(list(self.out.glob(self.bl.CLAIM + ".partial*")), "the stale claim is set aside")
        self.assertFalse((self.out / self.bl.CLAIM).exists())
        for f in range(1, 13):
            self.assertTrue(self.bl.png_complete(str(self.out / "beauty" / f"{f:04d}.png")), f)
        for f, b in kept.items():
            self.assertEqual((self.out / "beauty" / f"{f:04d}.png").read_bytes(), b, "kept frames untouched")
        info = self.render_json(self.out)
        self.assertEqual(info["frames"], [1, 12])
        self.assertEqual(info["frames_rendered"], list(range(6, 13)))
        self.assertEqual((info["resumed"]["reused_count"], info["resumed"]["rendered"]), (5, 7))
        self.assertEqual(info["resumed"]["set_aside"], ["beauty/0006.png.partial"])
        self.assertEqual(info["mp4"]["decoded_frames"], 12, "the mp4 is encoded over every frame")
        self.assertEqual(info["output_size"], [64, 36])
        code, so, err = self.run_cli(*self.cmd, "--resume")
        self.assertEqual(code, 2)
        self.assertIn("finished", err)

    def test_resume_twice_and_non_contiguous_rest(self):
        # a second interruption during the resume: the journal's frames add up; a hole renders as "A,B,C"
        self.interrupt_after(6)
        code, so, err = self.run_cli(*self.cmd, "--resume")
        self.assertEqual(code, 0, so + err)
        (self.out / "render.json").unlink()
        (self.out / "beauty.mp4").unlink()
        for f in (3, 9, 10):
            (self.out / "beauty" / f"{f:04d}.png").unlink()
        code, so, err = self.run_cli(*self.cmd, "--resume")
        self.assertEqual(code, 0, so + err)
        self.assertEqual(self.opt(self.calls()[-1], "--frames"), "3,9,10")
        self.assertEqual(self.render_json(self.out)["mp4"]["decoded_frames"], 12)

    def test_resume_refuses_another_camera_or_an_edited_camera_path(self):
        # frames of two cameras (or of two camera paths) must never share a folder and an mp4
        head = lambda: json.loads((self.out / self.bl.JOURNAL).read_text(encoding="utf-8").splitlines()[0])
        self.interrupt_after(6)
        self.assertEqual(head()["inputs"]["scene_sha256"], self.bl.sha256(str(self.blend)))
        self.assertIsNone(head()["inputs"]["scene_camera"])
        cmd = ["render", "--scene", f"{self.blend}#CamB", "--out", self.out, "--preset", "cycles-fast2", "--resume"]
        code, so, err = self.run_cli(*cmd)
        self.assertEqual(code, 2, so + err)
        self.assertIn("camera", err)
        self.assertFalse(list((self.out / "beauty").glob("*.partial")), "refused before anything is set aside")

    def test_resume_refusals_start_no_render(self):
        self.interrupt_after(4)
        n = len(self.calls())
        for cmd, frag in ((self.cmd[:-1] + ["cycles-fast", "--resume"], "preset 'cycles-fast2' in the journal"),
                          (self.cmd + ["--resume", "--mist", "hide"], "flags or frames differ"),
                          (self.cmd + ["--resume", "--frames", "1:8"], "flags or frames differ"),
                          (self.cmd + ["--resume", "--segment", "4"], "not with --segment"),
                          (self.cmd[:4] + [self.tmp / "none"] + self.cmd[5:] + ["--resume"], "not a folder of an earlier render")):
            code, so, err = self.run_cli(*cmd)
            self.assertEqual(code, 2, so + err)
            self.assertIn(frag, err)
        (self.out / self.bl.CLAIM).write_text(f"{os.getpid()}\n", encoding="utf-8")       # a live job holds it
        code, so, err = self.run_cli(*self.cmd, "--resume")
        self.assertEqual(code, 2, so + err)
        self.assertIn("still taken", err)
        os.remove(self.out / self.bl.CLAIM)
        self.blend.write_bytes(b"BLENDER-fake-edited")
        code, so, err = self.run_cli(*self.cmd, "--resume")
        self.assertEqual(code, 2, so + err)
        self.assertIn("changed since the render started", err)
        renders = [c for c in self.calls()[n:] if "-P" in c and c[c.index("-P") + 1].endswith("blendscene.py")]
        self.assertEqual(renders, [], "no render was started by a refused resume")
        self.assertTrue((self.out / "beauty" / "0004.png").exists(), "nothing was set aside either")

    def test_changed_preset_settings_are_refused(self):
        self.interrupt_after(4)
        real = rp.profile_sha256
        with mock.patch.object(fastcli(self.bl).rp, "profile_sha256", lambda p: "0" * 64):
            code, so, err = self.run_cli(*self.cmd, "--resume")
        self.assertEqual(code, 2, so + err)
        self.assertIn("profile_sha256", err)
        self.assertEqual(len(real(rp.get("cycles-fast2"))), 64)

    def test_resume_spec_with_preset(self):
        self.spec_path.write_text(json.dumps(shot(seconds=1, passes=["depth"])), encoding="utf-8")   # 12 frames
        cmd = ["render", self.spec_path, "--out", self.out, "--preset", "final"]
        self.interrupt_after(8, cmd)
        code, so, err = self.run_cli(*cmd, "--resume")
        self.assertEqual(code, 0, so + err)
        self.assertIn("7 frame(s) kept, 5 to render (8:12)", so)
        call = self.calls()[-1]
        self.assertEqual(Path(call[call.index("-P") + 1]).name, "scene.py")
        self.assertEqual(self.opt(call, "--frames"), "8:12")
        info = self.render_json(self.out)
        self.assertEqual((info["frames"], info["resumed"]["rendered"]), ([1, 12], 5))
        self.assertEqual(info["mp4"]["decoded_frames"], 12)

    def test_resume_dry_run_changes_nothing(self):
        self.interrupt_after(6)
        before = sorted(p.name for p in self.out.rglob("*"))
        code, so, err = self.run_cli(*self.cmd, "--resume", "--dry-run")
        self.assertEqual(code, 0, so + err)
        self.assertIn("--frames 6:12", so)
        self.assertEqual(sorted(p.name for p in self.out.rglob("*")), before)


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
                                         "--budget-min", "1", "--presets", "cycles-fast,eevee-fast")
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
        self.assertIn("bench 4 presets (final, cycles-fast, cycles-fast2, eevee-fast)", so)
        self.assertEqual(self.calls(), [])
        code, so, err = self.run_cli("bench", self.spec_path, "--out", self.tmp / "b", "--presets", "nope")
        self.assertEqual(code, 2)
        code, so, err = self.run_cli("bench", self.spec_path, "--out", self.tmp / "b", "--subject", "hero")
        self.assertEqual(code, 2)
        self.assertIn("needs --scene", err)

    @unittest.skipUnless(bm, "numpy / Pillow not installed")
    def test_bench_scene_subject_gate(self):
        # #164: eevee-fast passes on the whole frame but its subject (centre box) is black -> not picked
        blend = self.tmp / "bench.blend"
        blend.write_bytes(b"BLENDER-fake")
        os.environ.update(FAKE_BLEND_RANGE="1:24", FAKE_BLEND_SIZE="160x90",
                          FAKE_NOISE=json.dumps({"final": 1.0, "cycles-fast": 1.5, "eevee-fast": 1.0}),
                          FAKE_TIMES=json.dumps({"final": 9.0, "cycles-fast": 1.0, "eevee-fast": 0.5}),
                          FAKE_SUBJECT_BLACK=json.dumps(["eevee-fast"]))
        out = self.tmp / "bench"
        with mock.patch.object(fastcli(self.bl), "VRAM_QUERY", lambda: 1):
            code, so, err = self.run_cli("bench", "--scene", blend, "--out", out, "--spread", "6", "--run", "3",
                                         "--budget-min", "5", "--ssim-min", "0.5", "--presets", "cycles-fast,eevee-fast")
        self.assertEqual(code, 0, err + so)
        calls = self.calls()[1:]                       # [0] = scenetools info
        self.assertEqual(self.opt(calls[0], "--subject-mask"), "auto", "the reference renders the mask")
        self.assertIsNone(self.opt(calls[1], "--subject-mask"), "candidates do not")
        data = json.loads((out / "bench.json").read_text())
        self.assertTrue(data["subject"]["mask"])
        ev = data["presets"]["eevee-fast"]
        self.assertGreater(ev["ssim"], 0.5)
        self.assertLess(ev["subject_ssim"], fr.SUBJECT_SSIM_MIN)
        self.assertFalse(data["verdict"]["eevee-fast"]["pass"])
        self.assertTrue(any("subject SSIM" in w for w in data["verdict"]["eevee-fast"]["why"]))
        self.assertEqual(data["picked"], "cycles-fast")
        self.assertIn("subject SSIM", (out / "bench.txt").read_text())
        # no subject in the scene: no mask, the gate is off (eevee-fast is the fastest passing one)
        os.environ["FAKE_SUBJECT"] = "0"
        with mock.patch.object(fastcli(self.bl), "VRAM_QUERY", lambda: 1):
            code, so, err = self.run_cli("bench", "--scene", blend, "--out", self.tmp / "bench2", "--spread", "6",
                                         "--run", "3", "--budget-min", "5", "--ssim-min", "0.5", "--presets",
                                         "cycles-fast,eevee-fast")
        self.assertEqual(code, 0, err + so)
        data = json.loads((self.tmp / "bench2" / "bench.json").read_text())
        self.assertFalse(data["subject"]["mask"])
        self.assertEqual(data["picked"], "eevee-fast")

    def test_bench_presets_file(self):
        alt = json.loads((BL / "render_presets.json").read_text(encoding="utf-8"))
        alt["presets"]["cf-s16"] = {"base": "cycles-fast", "samples": 16, "note": "ablation"}
        pf = self.tmp / "alt.json"
        pf.write_text(json.dumps(alt), encoding="utf-8")
        with mock.patch.object(fastcli(self.bl), "VRAM_QUERY", lambda: 1):
            code, so, err = self.run_cli("bench", self.spec_path, "--out", self.tmp / "b", "--presets", "cf-s16",
                                         "--presets-file", pf, "--spread", "2", "--run", "2")
        self.assertEqual(code, 0, err + so)
        call = self.calls()[-1]
        self.assertEqual(self.opt(call, "--preset"), "cf-s16")
        self.assertEqual(Path(self.opt(call, "--presets-file")), pf.resolve())
        data = json.loads((self.tmp / "b" / "bench.json").read_text())
        self.assertEqual(data["presets_file"], str(pf.resolve()))
        info = json.loads((self.tmp / "b" / "cf-s16" / "render.json").read_text())
        self.assertEqual(info["profile"], "cf-s16")
        self.assertEqual(info["profile_file"], str(pf.resolve()))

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

    def _blend(self, tmp):
        """A tiny saved .blend (camera + cube, Cycles) for blendscene.py / scene.py --scene-mode."""
        blend = os.path.join(tmp, "t.blend")
        script = textwrap.dedent(f"""
            import bpy
            sc = bpy.context.scene
            sc.render.engine = "CYCLES"; sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
            sc.frame_start, sc.frame_end = 1, 4
            bpy.ops.wm.save_as_mainfile(filepath={blend!r})
            """)
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", script],
                           capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:])
        return blend

    def _run(self, blend, script, args):
        r = subprocess.run([BLENDER, "-b", "--factory-startup", blend, "--python-exit-code", "1", "-P", str(BL / script),
                            "--"] + args, capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace")
        return r

    def test_playblast_wb_of_a_dark_agx_scene_is_exposed(self):
        # #187 on a real Workbench render (through blender.py: it takes the GPU lock): a plane of albedo 0.008 under AgX
        # + a contrast look came out near black; now Standard + probed exposure. A bright scene gets 0 stops.
        from PIL import Image
        cli = str(BL / "blender.py")
        if SCRATCH:
            os.makedirs(os.path.join(SCRATCH, "tmp"), exist_ok=True)
        with tempfile.TemporaryDirectory(dir=os.path.join(SCRATCH, "tmp") if SCRATCH else None) as tmp:
            got = {}
            for tag, albedo in (("dark", 0.008), ("bright", 0.6)):
                blend = os.path.join(tmp, f"{tag}.blend")
                script = textwrap.dedent(f"""
                    import bpy
                    sc = bpy.context.scene
                    for o in list(bpy.data.objects): bpy.data.objects.remove(o)
                    bpy.ops.mesh.primitive_plane_add(size=50)
                    m = bpy.data.materials.new("m"); m.diffuse_color = ({albedo}, {albedo}, {albedo}, 1.0)
                    bpy.context.object.data.materials.append(m)
                    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); sc.collection.objects.link(cam)
                    cam.location = (0, 0, 5); sc.camera = cam
                    sc.world = bpy.data.worlds.new("w")
                    sc.render.engine = "CYCLES"; sc.render.resolution_x, sc.render.resolution_y = 160, 90
                    sc.view_settings.view_transform = "AgX"; sc.view_settings.look = "AgX - Medium High Contrast"
                    sc.frame_start, sc.frame_end = 1, 2
                    bpy.ops.wm.save_as_mainfile(filepath={blend!r})
                    """)
                r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr",
                                    script], capture_output=True, text=True, timeout=300, encoding="utf-8",
                                   errors="replace")
                self.assertEqual(r.returncode, 0, r.stdout[-2000:])
                out = os.path.join(tmp, tag)
                r = subprocess.run([sys.executable, cli, "render", "--scene", blend, "--preset", "playblast-wb",
                                    "--frames", "1", "--no-mp4", "--timeout", "600", "--out", out],
                                   capture_output=True, text=True, timeout=900, encoding="utf-8", errors="replace")
                self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
                info = json.loads(Path(out, "render.json").read_text())
                px = Image.open(os.path.join(out, "beauty", "0001.png")).convert("L").getpixel((80, 45))
                got[tag] = (info["workbench_view"], px)
            view, px = got["dark"]
            self.assertEqual((view["view_transform"], view["file_view"]["view_transform"]), ("Standard", "AgX"))
            self.assertGreater(view["exposure"], 1.0, view)     # (the studio light's specular adds to the albedo)
            self.assertLessEqual(view["exposure"], 3.0, view)
            self.assertTrue(view["sky_background"])
            self.assertGreater(px, 60, "the dark plane reads as mid grey, not black")
            view, px = got["bright"]
            self.assertEqual(view["exposure"], 0.0, view)
            self.assertGreater(px, 110)

    def test_compositor_mist_reads_the_volume_it_replaces(self):
        # #183 in a real Blender (CPU, nothing rendered): the density chain of build_volume() is read back, the Mist
        # pass gets the fitted depth / falloff, the volume is hidden; a volume with an unknown graph keeps 8 km
        script = textwrap.dedent(f"""
            import importlib.util, json
            import bpy
            sp = importlib.util.spec_from_file_location("mist", {str(BL / 'mist.py')!r})
            mist = importlib.util.module_from_spec(sp); sp.loader.exec_module(mist)
            sc = bpy.context.scene
            cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); sc.collection.objects.link(cam)
            cam.location = (0, 0, 7); sc.camera = cam
            bpy.context.view_layer.update()
            out = {{}}
            for recipe in ("final", "cheap"):
                ob = mist.build_volume(sc, dict(mist.DEFAULTS, recipe=recipe, density=0.0007, height=140.0),
                                       ([-1300.0, -200.0, -20.0], [1300.0, 1900.0, 520.0]))
                bpy.context.view_layer.update()
                out[recipe] = mist.volume_optics(sc, [ob])
                if recipe == "final":
                    r = mist.apply(sc, "compositor", say=lambda m: None)
                    ms = sc.world.mist_settings if sc.world else None
                    out["apply"] = {{"r": r, "hidden": ob.hide_render, "pass": sc.view_layers[0].use_pass_mist,
                                    "world": [ms.start, ms.depth, ms.falloff] if ms else None}}
                bpy.data.objects.remove(ob)
            ob = mist.build_volume(sc, dict(mist.DEFAULTS, recipe="cheap"), ([-10, -10, 0], [10, 10, 10]))
            nt = ob.data.materials[0].node_tree
            pv = next(n for n in nt.nodes if n.bl_idname == "ShaderNodeVolumePrincipled")
            ramp = nt.nodes.new("ShaderNodeValToRGB")
            nt.links.new(pv.inputs["Density"].links[0].from_socket, ramp.inputs[0])
            nt.links.new(ramp.outputs[0], pv.inputs["Density"])
            out["unknown"] = mist.volume_optics(sc, [ob])
            out["unknown_apply"] = mist.apply(sc, "compositor", say=lambda m: None)
            print("RESULT " + json.dumps(out))
            """)
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", script],
                           capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        res = json.loads(next(l for l in r.stdout.splitlines() if l.startswith("RESULT "))[7:])
        f, c = res["final"], res["cheap"]
        for d, noise in ((f, True), (c, False)):
            self.assertAlmostEqual(d["density"], 0.0007, places=8)       # (float32 socket)
            self.assertEqual((d["height"], d["noise"]), (140.0, noise))
        self.assertAlmostEqual(f["sigma"], 0.0007 * math.exp(-7 / 140) * 0.5, places=7)
        self.assertAlmostEqual(c["sigma"], 2 * f["sigma"], places=7)
        self.assertAlmostEqual(f["reach"], math.hypot(1300, 1900), delta=0.2)
        a = res["apply"]
        self.assertEqual((a["r"]["depth_source"], a["r"]["falloff"], a["r"]["hidden"]), ("volume", "LINEAR", ["film_mist"]))
        self.assertTrue(a["hidden"] and a["pass"])
        if a["world"]:
            self.assertEqual(a["world"][2], "LINEAR")
            self.assertAlmostEqual(a["world"][1], a["r"]["depth"], delta=0.5)
        self.assertLess(a["r"]["depth"], 2400)
        self.assertIsNone(res["unknown"])
        self.assertEqual((res["unknown_apply"]["depth_source"], res["unknown_apply"]["depth"]), ("default", 8000.0))

    def test_lod_default_profile_and_scene_mode_preset(self):
        # #155: no preset -> LOD off (the file's look is kept); with a preset -> auto. scene_mode applies --preset
        # (it was ignored). #130: render.json profile + profile_sha256. Nothing is rendered (--no-render).
        rp_ = helpers.load("blender/render_presets.py", "film_rp_inbl")
        if SCRATCH:
            os.makedirs(os.path.join(SCRATCH, "tmp"), exist_ok=True)
        with tempfile.TemporaryDirectory(dir=os.path.join(SCRATCH, "tmp") if SCRATCH else None) as tmp:
            blend = self._blend(tmp)
            r = self._run(blend, "blendscene.py", ["--out", os.path.join(tmp, "a"), "--no-render"])
            self.assertEqual(r.returncode, 0, r.stdout[-2000:])
            a = json.loads(Path(tmp, "a", "render.json").read_text())
            self.assertEqual(a["lod"]["mode"], "off")
            self.assertIsNone(a["profile"])
            r = self._run(blend, "blendscene.py", ["--out", os.path.join(tmp, "b"), "--no-render", "--preset",
                                                   "cycles-fast"])
            self.assertEqual(r.returncode, 0, r.stdout[-2000:])
            b = json.loads(Path(tmp, "b", "render.json").read_text())
            self.assertEqual(b["lod"]["mode"], "auto")
            self.assertEqual((b["profile"], b["size"]), ("cycles-fast", [1280, 720]))
            self.assertEqual(b["profile_sha256"], rp_.profile_sha256(rp_.get("cycles-fast")))
            self.assertRegex(b["device"], r"^(OPTIX|CUDA)")
            spec = Path(tmp, "s.json")
            spec.write_text(json.dumps({"version": 1, "size": [1920, 1080], "fps": 24, "seconds": 0.25, "seed": 1,
                                        "look": "grey-layout", "assets": [{"id": "hero", "src": "preset:giot"}],
                                        "camera": {"move": "push-in", "from": [0, -6, 1.5], "target": "hero"},
                                        "passes": []}))
            r = self._run(blend, "scene.py", ["--spec", str(spec), "--out", os.path.join(tmp, "c"), "--scene-mode",
                                              "--engine", "cycles", "--preset", "cycles-fast", "--no-render"])
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            c = json.loads(Path(tmp, "c", "render.json").read_text())
            self.assertEqual((c["preset"], c["size"], c["spec_size"], c["samples"]),
                             ("cycles-fast", [1280, 720], [1920, 1080], 8))
            self.assertEqual(c["preset_skipped"], [])
            self.assertEqual(c["lod"]["mode"], "auto")
            self.assertEqual(c["profile_sha256"], b["profile_sha256"])
            r = self._run(blend, "scene.py", ["--spec", str(spec), "--out", os.path.join(tmp, "d"), "--scene-mode",
                                              "--keep-engine", "--no-render"])
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            d = json.loads(Path(tmp, "d", "render.json").read_text())
            self.assertEqual((d["preset"], d["size"], d["lod"]["mode"]), (None, [1920, 1080], "off"))


if __name__ == "__main__":
    unittest.main()
