"""Motion tools of method blender (issues #86, #111, the CLI side of #79): angle unwrap and the rotation-jump scan
(tools/blender/motion.py), every motion-check metric on synthetic samples, spec.heading_series and
spec.motion_camera, and the blender.py commands of tools/blender/motioncli.py (motion-check, motion-test, rig-demo,
check --deep, render|still|keyframes --no-dof / --allow-rotation-jumps) with a fake Blender that dispatches on its
-P script. No Blender, no GPU: the real runs are tests/test_blender_motion_real.py."""
import argparse, json, math, os, struct, sys, unittest, zlib
from pathlib import Path
from unittest import mock

import helpers

BL = helpers.TOOLS / "blender"
motion = helpers.load("blender/motion.py", "film_blender_motion_t")
spec = helpers.load("blender/spec.py", "film_blender_spec_mt")
bl = helpers.load("blender/blender.py", "film_blender_cli_mt")
mcli = next(m for m in bl._cli_modules() if m.__name__ == "film_blender_motioncli")


# ------------------------------------------------------------------ #111: unwrap and rotation jumps
class TestUnwrap(unittest.TestCase):
    def test_issue_numbers(self):
        a, b = motion.unwrap([-3.14156, 3.14081])
        self.assertAlmostEqual(math.degrees(abs(b - a)), 0.0467, 3, "the 0.05 degree step it really is")
        self.assertAlmostEqual(motion.unwrap_to(-3.14156, 3.14081), 3.14081 - 2 * math.pi, 9)
        self.assertEqual(motion.unwrap_to(None, 1.5), 1.5)

    def test_long_spins_keep_winding(self):
        raw = [math.atan2(math.sin(k * 0.3), math.cos(k * 0.3)) for k in range(100)]
        un = motion.unwrap(raw)
        self.assertAlmostEqual(un[-1], 99 * 0.3, 6)
        self.assertTrue(all(abs(b - a - 0.3) < 1e-9 for a, b in zip(un, un[1:])))

    def test_degrees(self):
        self.assertEqual(motion.unwrap([170, -170, -150], period=360), [170, 190, 210])


class TestRotationJumps(unittest.TestCase):
    def keys(self, values_deg, frames=None):
        frames = frames or list(range(1, len(values_deg) + 1))
        return [(f, math.radians(v)) for f, v in zip(frames, values_deg)]

    def test_wrap_is_an_error_with_the_frames(self):
        vals = [170 + 0.8 * k for k in range(20)]
        vals = [v if v <= 180 else v - 360 for v in vals]          # atan2: 179.6 -> -179.6
        found = motion.rotation_jumps(self.keys(vals, list(range(960, 980))))
        self.assertEqual(len(found), 1)
        f = found[0]
        self.assertEqual((f["level"], f["frame_a"], f["frame_b"]), ("error", 972, 973))
        self.assertAlmostEqual(f["step_deg"], 359.2, 3)
        self.assertIn("whole turn", f["why"])

    def test_constant_fast_spin_is_not_an_error(self):
        found = motion.rotation_jumps(self.keys([100.0 * k for k in range(30)]))
        self.assertTrue(found)
        self.assertTrue(all(f["level"] == "warn" for f in found), found)
        self.assertIn("fast spin", found[0]["why"])

    def test_sparse_keys_turning_a_full_circle_are_fine(self):
        self.assertEqual(motion.rotation_jumps(self.keys([0, 360], [1, 31])), [])
        self.assertEqual(motion.rotation_jumps(self.keys([0, 360, 720], [1, 25, 49])), [])

    def test_spike_in_slow_motion(self):
        vals = [k * 1.0 for k in range(10)] + [9 + 150] + [160 + k for k in range(10)]
        found = motion.rotation_jumps(self.keys(vals))
        self.assertEqual([f["level"] for f in found], ["error"], "> 90 deg/frame and > 10x the median step")
        vals = [k * 1.0 for k in range(10)] + [9 + 40] + [50 + k for k in range(10)]
        found = motion.rotation_jumps(self.keys(vals))
        self.assertEqual([f["level"] for f in found], ["warn"], "a 40 degree spike: a warning only")
        self.assertEqual(motion.rotation_jumps(self.keys([0, 0, 0, 0])), [])

    def test_whole_turn_over_two_frames_and_limit(self):
        found = motion.rotation_jumps(self.keys([0, 1, 2, 362, 363, 364]))
        self.assertEqual(found[0]["level"], "error")
        found = motion.rotation_jumps(self.keys([0, 1, 2, 362, 363]), max_step_deg=400)
        self.assertEqual(found[0]["level"], "warn", "under a raised limit the spike stays a warning")

    def test_quaternion_flips(self):
        q = [(1, 1, 0, 0, 0), (2, 0.9, 0.1, 0, 0), (3, -0.9, -0.12, 0, 0), (4, -0.88, -0.13, 0, 0)]
        found = motion.quaternion_flips(q)
        self.assertEqual([(f["frame_a"], f["frame_b"], f["level"]) for f in found], [(2, 3, "error")])

    def test_scan_and_text(self):
        ch = [{"label": "boat rotation_euler[2]", "kind": "euler", "keys": [(973, -3.14156), (974, 3.14081)]}]
        found = motion.scan_channels(ch)
        self.assertEqual(found[0]["channel"], "boat rotation_euler[2]")
        self.assertTrue(motion.finding_text(found[0]).startswith("ERROR boat rotation_euler[2] frames 973-974: "))
        self.assertEqual(motion.channel_label("rig", 'pose.bones["neck"].rotation_euler', 0),
                         'rig: pose.bones["neck"].rotation_euler[0]')


class TestHeadingSeries(unittest.TestCase):
    def circle(self):
        path = [[k * 0.25, [3 * math.cos(-math.pi / 2 + k * 0.25), 3 + 3 * math.sin(-math.pi / 2 + k * 0.25), 0]]
                for k in range(0, 33)]
        return {"id": "boat", "src": "prim:cube", "anim": {"path": path, "face_path": True, "ease": "linear"}}

    def test_unwrapped_where_the_raw_heading_jumps(self):
        a = self.circle()
        fps, n = 24, int(8 * 24)
        raw = [spec.path_heading(a, spec.frame_time(f, fps), 1 / fps) for f in range(1, n + 1)]
        series = spec.heading_series(a, fps, n)
        self.assertGreater(max(abs(y - x) for x, y in zip(raw, raw[1:])), 300, "atan2 wraps -180/+180")
        self.assertLess(max(abs(y - x) for x, y in zip(series, series[1:])), 10)
        self.assertGreater(series[-1] - series[0], 300, "the yaw keeps turning past 180")
        for f in (1, 50, 100, 150):
            self.assertAlmostEqual(math.cos(math.radians(series[f - 1])), math.cos(math.radians(raw[f - 1])), 9)

    def test_no_path(self):
        self.assertIsNone(spec.heading_series({"id": "x", "src": "prim:cube"}, 24, 10))


# ------------------------------------------------------------------ #86: metrics
def track(fn, frames):
    return [(f,) + tuple(fn(f)) for f in frames]


class TestMetrics(unittest.TestCase):
    FR = list(range(1, 49))

    def walk_feet(self, slide_m=0.0, in_place=False):
        """Two feet, stance half the cycle (24 frames), lift 0.1 m; slide_m of drift while planted."""
        def foot(off):
            def at(f):
                p = ((f - 1) / 24 + off) % 1.0
                cyc = math.floor((f - 1) / 24 + off)
                if p < 0.5:
                    x = cyc * 0.5 + slide_m * p / 0.5
                    z = 0.0
                else:
                    s = (p - 0.5) / 0.5
                    x = cyc * 0.5 + slide_m + (0.5 - slide_m) * (3 * s * s - 2 * s ** 3)
                    z = 0.1 * math.sin(math.pi * s) ** 2
                if in_place:
                    x -= 0.5 * (f - 1) / 24
                return (0.1 if off else -0.1, -x, z)
            return track(at, self.FR)
        return {"foot.L": foot(0.0), "foot.R": foot(0.5)}

    def test_slide(self):
        root = track(lambda f: (0, -0.5 * (f - 1) / 24, 1.0), self.FR)
        v, w = motion.slide_mm(self.walk_feet(0.0), 1.0, root)
        self.assertLess(v, 0.01)
        v, w = motion.slide_mm(self.walk_feet(0.02), 1.0, root)
        self.assertTrue(15.0 < v <= 20.0, v)      # 20 mm over the stance, the roll-on/roll-off samples left out
        self.assertRegex(w, r"^foot\.[LR] frames \d+-\d+$")
        still = track(lambda f: (0, 0, 1.0), self.FR)
        v, _ = motion.slide_mm(self.walk_feet(0.0, in_place=True), 1.0, still)
        self.assertLess(v, 0.5, "an in-place cycle walks on a treadmill (ground speed auto)")
        v, _ = motion.slide_mm(self.walk_feet(0.0, in_place=True), 1.0, still, ground=0)
        self.assertGreater(v, 100, "with --ground-speed 0 the treadmill is a slide")
        self.assertEqual(motion.slide_mm({}, 1.0)[0], None)
        flying = {"tip": track(lambda f: (0, 0, 1 + 0.2 * math.sin(f)), self.FR)}
        self.assertIsNone(motion.slide_mm(flying, 1.0)[0])

    def test_kink_and_pop(self):
        def arc(n=40, total=60.0):
            pts, ang, p = [[0, 0, 0]], 0.0, [0.0, 0.0]
            for i in range(n):
                ang += math.radians(total / n)
                p = [p[0] + math.cos(ang) * 0.1, p[1] + math.sin(ang) * 0.1]
                pts.append([p[0], p[1], 0])
            return pts

        def broken(n=40, joint_every=4, total=60.0):
            pts, ang, p = [[0, 0, 0]], 0.0, [0.0, 0.0]
            joints = n // joint_every
            for i in range(n):
                if i % joint_every == 0 and i:
                    ang += math.radians(total / joints)
                p = [p[0] + math.cos(ang) * 0.1, p[1] + math.sin(ang) * 0.1]
                pts.append([p[0], p[1], 0])
            return pts
        smooth = motion.kink_pop([(1, arc()), (2, arc())])
        self.assertLess(smooth[0], 0.5)
        self.assertLess(smooth[2], 0.01)
        kinked = motion.kink_pop([(1, broken())])
        self.assertGreater(kinked[0], 5.0)
        self.assertRegex(kinked[1], r"^frame 1 point \d+/41$")
        jump = motion.kink_pop([(1, arc(total=10)), (2, arc(total=10)), (3, arc(total=200))])
        self.assertGreater(jump[2], 3.0)
        self.assertRegex(jump[3], r"^frames 2-3 point")

    def test_linear_ratio_counts_sparse_curves_only(self):
        dense = {"label": "baked", "keys": [[f, 0.1 * f] for f in self.FR], "interp": {"LINEAR": 47}}
        sparse_bez = {"label": "a", "keys": [[1, 0], [12, 1], [24, 0]], "interp": {"BEZIER": 2}}
        sparse_lin = {"label": "b", "keys": [[1, 0], [12, 1], [24, 0]], "interp": {"LINEAR": 1, "BEZIER": 1}}
        v, w, counted, dense_n = motion.linear_ratio([dense, sparse_bez, sparse_lin])
        self.assertEqual((v, counted, dense_n), (0.25, 2, 1))
        self.assertEqual(w, "b (50% linear)")
        self.assertEqual(motion.linear_ratio([dense])[0], None)

    def test_jerk(self):
        sine = {"head": track(lambda f: (0, 0.3 * math.sin(2 * math.pi * f / 48), 1), self.FR)}
        v, w, a = motion.jerk_ratio(sine)
        self.assertLess(v, 4)
        lin = {"tip": track(lambda f: (0, 0.02 * f if f < 24 else 0.48 - 0.02 * (f - 24), 1), self.FR)}
        v, w, a = motion.jerk_ratio(lin)
        self.assertGreater(v, 50, "a velocity step (LINEAR keys) is a jerk spike")
        self.assertRegex(w, r"^tip frame 2[4-7]$")
        still = {"root": track(lambda f: (0, 0, 1), self.FR)}
        self.assertLessEqual(motion.jerk_ratio(still)[0], 1.0)

    def sample(self, **over):
        s = {"owner": "rig", "fps": 24, "frames": [1, 48], "height": 1.0, "label_vi": "Đi",
             "bones": {"feet": ["foot.L", "foot.R"], "spine": [], "main": ["root"]},
             "feet": {k: [list(p) for p in v] for k, v in self.walk_feet().items()},
             "root": [list(p) for p in track(lambda f: (0, -0.5 * (f - 1) / 24, 1.0), self.FR)],
             "main": {"root": [list(p) for p in track(lambda f: (0, -0.5 * (f - 1) / 24, 1.0), self.FR)]},
             "spine": {"bones": [], "why": "no chain of 6+ bones (film_spine, --spine)"},
             "penetration": {"rest": 2, "frames": [1, 13, 25], "counts": [2, 2, 2]},
             "fcurves": [{"label": "walk loc", "keys": [[f, 0] for f in self.FR], "interp": {"BEZIER": 47}}],
             "rotations": [{"label": "rig rotation_euler[2]", "kind": "euler",
                            "keys": [[f, 0.01 * f] for f in self.FR]}], "warnings": []}
        s.update(over)
        return s

    def test_action_metrics_and_report(self):
        a = motion.action_metrics(self.sample())
        self.assertTrue(a["ok"], a)
        self.assertEqual(set(a["metrics"]), set(motion.METRICS))
        self.assertEqual(a["metrics"]["penetration"]["value"], 0)
        self.assertIsNone(a["metrics"]["kink_deg"]["ok"])
        self.assertEqual(a["metrics"]["kink_deg"]["why"], "no chain of 6+ bones (film_spine, --spine)")
        bad = self.sample(penetration={"rest": 2, "frames": [1, 13, 25], "counts": [2, 5, 3]},
                          rotations=[{"label": "rig rotation_euler[2]", "kind": "euler",
                                      "keys": [[1, -3.14156], [2, 3.14081], [3, 3.1]]}])
        b = motion.action_metrics(bad)
        self.assertFalse(b["ok"])
        self.assertEqual((b["metrics"]["penetration"]["value"], b["metrics"]["penetration"]["where"]),
                         (3, "frame 13 (2 pairs at rest)"))
        self.assertFalse(b["metrics"]["rot_step_deg"]["ok"])
        self.assertIn("frames 1-2", b["metrics"]["rot_step_deg"]["where"])
        skipped = motion.action_metrics(self.sample(), skip=("penetration",))
        self.assertEqual(skipped["metrics"]["penetration"]["why"], "skipped (--no-penetration)")
        lim = motion.action_metrics(self.sample(feet={k: [list(p) for p in v] for k, v in
                                                      self.walk_feet(0.02).items()}), {"slide_mm": 30})
        self.assertTrue(lim["metrics"]["slide_mm"]["ok"])
        self.assertEqual(lim["metrics"]["slide_mm"]["limit"], 30)
        rep = motion.report({"collection": "Huy", "blender": "5.3.0", "actions": {"walk": self.sample(),
                                                                                    "bad": bad}}, "/nope.blend")
        self.assertEqual((rep["tool"], rep["version"], rep["ok"], rep["src_sha256"]),
                         ("tools/blender/blender.py motion-check", 1, False, None))
        self.assertEqual(rep["actions"]["walk"]["label_vi"], "Đi")
        for m in rep["actions"]["walk"]["metrics"].values():
            self.assertTrue({"value", "limit", "ok"} <= set(m))
            self.assertTrue(("where" in m or "why" in m) or m["value"] is not None)
        lines = motion.table(rep)
        self.assertIn("walk (rig, frames 1-48 @ 24 fps): OK", lines)
        self.assertTrue(any(l.startswith("  penetration ") and "FAIL" in l for l in lines))

    def test_labels_and_thresholds(self):
        self.assertEqual(set(motion.LABELS_VI), set(motion.THRESHOLDS))
        self.assertEqual(motion.LABELS_VI["slide_mm"], "Trượt chân (mm)")
        self.assertEqual(motion.THRESHOLDS["rot_step_deg"], 90.0)


class TestMotionCamera(unittest.TestCase):
    def test_box_fits_both_views(self):
        lo, hi = [-0.4, -1.2, 0.0], [0.4, 0.9, 1.6]
        for view in ("side", "front"):
            cam = spec.motion_camera(lo, hi, view, [640, 360])
            c = dict(cam, roll=0.0)
            f = [t - p for t, p in zip(c["target"], c["pos"])]
            n = math.sqrt(sum(x * x for x in f))
            f = [x / n for x in f]
            r = [f[1], -f[0], 0.0]
            rn = math.hypot(r[0], r[1])
            r = [x / rn for x in r]
            u = [r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0]]
            tan_v = spec.sensor_height([640, 360]) / (2 * cam["lens"])
            tan_h = tan_v * 640 / 360
            for x in (lo[0], hi[0]):
                for y in (lo[1], hi[1]):
                    for z in (lo[2], hi[2]):
                        v = [x - c["pos"][0], y - c["pos"][1], z - c["pos"][2]]
                        d = sum(a * b for a, b in zip(v, f))
                        self.assertGreater(d, 0)
                        self.assertLessEqual(abs(sum(a * b for a, b in zip(v, r))) / (d * tan_h), 1.0)
                        self.assertLessEqual(abs(sum(a * b for a, b in zip(v, u))) / (d * tan_v), 1.0)
        side = spec.motion_camera(lo, hi, "side", [640, 360])
        front = spec.motion_camera(lo, hi, "front", [640, 360])
        self.assertLess(side["pos"][0], lo[0])
        self.assertLess(front["pos"][1], lo[1], "front view from -Y: the asset's front")


# ------------------------------------------------------------------ the CLI with a fake Blender
FAKE = r'''
import json, os, shutil, struct, sys, zlib
argv = sys.argv[1:]
with open(os.environ["FAKE_BLENDER_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(argv) + "\n")
if argv == ["--version"]:
    print("Blender 5.3.0 (fake)"); sys.exit(0)
script = os.path.basename(argv[argv.index("-P") + 1])
rest = argv[argv.index("--") + 1:]
BOOL = {"preview", "no-dof", "allow-rotation-jumps", "pose-only", "no-penetration", "bbox"}
opt, i = {}, 0
while i < len(rest):
    k = rest[i][2:]
    if k in BOOL:
        opt[k] = True; i += 1
    elif k == "action":
        opt.setdefault("action", []).append(rest[i + 1]); i += 2
    else:
        opt[k] = rest[i + 1]; i += 2
def png(path, w=4, h=4):
    raw = b"".join(b"\x00" + b"\x80" * (w * 3) for _ in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
if script == "motion_probe.py":
    if os.environ.get("FAKE_PROBE_FAIL"):
        print("Traceback: probe crashed"); sys.exit(1)
    shutil.copy(os.environ["FAKE_SAMPLES"], opt["out"])
    print("film-blender: done", flush=True); sys.exit(0)
if script == "demo.py":
    os.makedirs(opt["out"], exist_ok=True)
    open(os.path.join(opt["out"], opt["kind"] + "_demo.blend"), "wb").write(b"BLENDER")
    json.dump({"kind": opt["kind"], "broken": opt.get("broken"), "blend": opt["kind"] + "_demo.blend",
               "collection": opt["kind"], "bones_count": 9, "actions": ["walk"]},
              open(os.path.join(opt["out"], "rig.json"), "w"))
    print("film-blender: rig demo", flush=True); sys.exit(0)
out = opt["out"]
os.makedirs(out, exist_ok=True)
if opt.get("pose-only"):
    shutil.copy(os.environ["FAKE_POSE"], os.path.join(out, "pose.json"))
    print("film-blender: scene built: pose only", flush=True); sys.exit(0)
print("film-blender: scene built: fake", flush=True)
spec = json.load(open(opt["spec"], encoding="utf-8"))
n = max(1, int(round(spec.get("seconds", 1) * spec.get("fps", 24))))
frames = [int(x) for x in opt["frames"].split(",")] if "frames" in opt and ":" not in opt["frames"] else list(range(1, n + 1))
for k, f in enumerate(frames, 1):
    png(os.path.join(out, "beauty", f"{f:04d}.png"))
    print(f"film-blender: frame {f} ({k}/{len(frames)}) 0.01 s", flush=True)
if "mp4" in opt:
    open(opt["mp4"], "wb").write(b"fake mp4")
json.dump({"engine": "BLENDER_EEVEE", "device": "fake", "look": opt.get("look", spec.get("look")), "size": [4, 4],
           "fps": spec.get("fps", 24), "frame_count": n, "frames": frames, "seconds_per_frame": [0.01] * len(frames),
           "mean_seconds_per_frame": 0.01, "blender": "5.3.0", "argv": rest,
           "env_gpu_held": os.environ.get("FILM_GPU_HELD")}, open(os.path.join(out, "render.json"), "w"))
'''


def make_exe(folder, name, source):
    py = folder / f"{name}.py"
    py.write_text(source, encoding="utf-8")
    if os.name == "nt":
        exe = folder / f"{name}.cmd"
        exe.write_text(f'@"{sys.executable}" "{py}" %*\r\n', encoding="utf-8")
    else:
        exe = folder / name
        exe.write_text(f"#!{sys.executable}\nexec(open({str(py)!r}, encoding='utf-8').read())\n", encoding="utf-8")
        exe.chmod(0o755)
    return exe


def samples(ok=True, actions=("walk",), bbox=True):
    feet = TestMetrics().walk_feet(0.0 if ok else 0.03)
    s = TestMetrics().sample(feet={k: [list(p) for p in v] for k, v in feet.items()})
    if bbox:
        s["bbox"] = [[-0.3, -1.2, 0.0], [0.3, 0.2, 1.2]]
    return {"tool": "tools/blender/motion_probe.py", "version": 1, "collection": "Huy", "blender": "5.3.0",
            "actions": {a: dict(s, label_vi="Đi") for a in actions}}


class FakeCase(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "argv.log"
        exe = make_exe(self.bin, "blender", FAKE)
        self.samples = self.tmp / "samples.json"
        self.pose = self.tmp / "pose.json"
        self.write_samples(samples())
        self.write_pose()
        self.env = mock.patch.dict(os.environ, {"FILM_BLENDER": str(exe), "FAKE_BLENDER_LOG": str(self.log),
                                                "FAKE_SAMPLES": str(self.samples), "FAKE_POSE": str(self.pose),
                                                "FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock")})
        self.env.start()
        for k in ("FILM_GPU_HELD", "FILM_GPU_QUEUE", "FILM_GPU_WAIT", "FILM_AGENT", "FILM_REVIEW_BUILD",
                  "FAKE_PROBE_FAIL"):
            os.environ.pop(k, None)
        self.noff = mock.patch.object(bl, "ffmpeg_path", lambda: None)
        self.noff.start()
        self.model = self.tmp / "models" / "huy.blend"
        self.model.parent.mkdir()
        self.model.write_bytes(b"BLENDER")

    def tearDown(self):
        self.noff.stop()
        self.env.stop()
        super().tearDown()

    def write_samples(self, doc):
        self.samples.write_text(json.dumps(doc), encoding="utf-8")

    def write_pose(self, rot=(), errors=(), frames=None):
        doc = {"version": 1, "fps": 12, "frames": frames or [
            {"frame": 1, "focus": {"distance_m": 6.1, "fstop": 2.0, "target": "hero", "behind": False}},
            {"frame": 2, "focus": {"distance_m": 6.0, "fstop": 2.0, "target": "hero", "behind": False}},
            {"frame": 3, "focus": {"distance_m": 5.9, "fstop": 2.0, "target": "hero", "behind": False}}],
               "checks": {"rotation": list(rot)}, "errors": list(errors), "objects": ["film_camera"],
               "camera": "film_camera", "world": "World", "scene": None}
        self.pose.write_text(json.dumps(doc), encoding="utf-8")

    def run_cli(self, *argv):
        return helpers.run_main(bl.main, [str(a) for a in argv])

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text(encoding="utf-8").splitlines() if l.strip()]

    def script_calls(self, name):
        return [c for c in self.calls() if "-P" in c and os.path.basename(c[c.index("-P") + 1]) == name]


class TestMotionCheckCli(FakeCase):
    def test_ok_table_and_json(self):
        out = self.tmp / "m" / "huy_motion.json"
        code, so, err = self.run_cli("motion-check", f"{self.model}#Huy", "--json", out)
        self.assertEqual(code, 0, so + err)
        self.assertIn("motion-check huy.blend#Huy: 1 action(s) -> OK", so)
        self.assertIn("walk (rig, frames 1-48 @ 24 fps): OK", so)
        rep = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual((rep["version"], rep["ok"], rep["collection"]), (1, True, "Huy"))
        self.assertEqual(rep["src"], str(self.model.resolve()) if os.name != "nt" else os.path.abspath(self.model))
        c = self.script_calls("motion_probe.py")[0]
        self.assertIn("--background", c) if "--background" in c else self.assertIn("-b", c)
        rest = c[c.index("--") + 1:]
        self.assertEqual(rest[rest.index("--src") + 1], os.path.abspath(self.model) + "#Huy")
        code, so, err = self.run_cli("motion-check", f"{self.model}#Huy", "--json", out)
        self.assertEqual(code, 2)
        self.assertIn("exists (nothing is overwritten", err)

    def test_failing_metric_is_exit_1(self):
        self.write_samples(samples(ok=False))
        code, so, err = self.run_cli("motion-check", self.model)
        self.assertEqual(code, 1, so + err)
        self.assertRegex(so, r"slide_mm\s+2\d(\.\d+)?\s+limit 5\s+FAIL")
        code, so, err = self.run_cli("motion-check", self.model, "--max-slide-mm", "50")
        self.assertEqual(code, 0, so + err)

    def test_flags_reach_the_probe(self):
        code, so, err = self.run_cli("motion-check", f"{self.model}#Huy", "--action", "walk", "run", "--feet",
                                     "toe.L,toe.R", "--spine", "spine", "--frames", "1:24", "--step", "2",
                                     "--no-penetration")
        self.assertEqual(code, 0, so + err)
        rest = self.script_calls("motion_probe.py")[0]
        rest = rest[rest.index("--") + 1:]
        for flag, val in (("--feet", "toe.L,toe.R"), ("--spine", "spine"), ("--frames", "1:24"), ("--step", "2")):
            self.assertEqual(rest[rest.index(flag) + 1], val)
        self.assertEqual([rest[i + 1] for i, x in enumerate(rest) if x == "--action"], ["walk", "run"])
        self.assertIn("--no-penetration", rest)

    def test_refusals(self):
        for argv, want in (((self.tmp / "nope.blend",), "no such file"),
                           ((self.tmp / "x.fbx",), "give <model>.blend[#Collection]"),
                           ((self.model, "--step", "0"), "--step must be at least 1"),
                           ((self.model, "--frames", "9:3"), "the first frame must come before the last"),
                           ((self.model, "--frames", "abc"), "--frames 'abc': A:B"),
                           ((self.model, "--ground-speed", "fast"), "--ground-speed 'fast'"),
                           ((self.model, "--max-kink-deg", "-1"), "--max-kink-deg must be >= 0")):
            code, so, err = self.run_cli("motion-check", *argv)
            self.assertEqual(code, 2, (argv, so, err))
            self.assertIn(want, err)
        self.assertEqual(self.calls(), [])
        self.write_samples({"refused": "action 'run' is not in huy.blend (walk)"})
        code, so, err = self.run_cli("motion-check", self.model, "--action", "run")
        self.assertEqual(code, 2)
        self.assertIn("action 'run' is not in huy.blend (walk)", err)
        os.environ["FAKE_PROBE_FAIL"] = "1"
        code, so, err = self.run_cli("motion-check", self.model)
        self.assertEqual(code, 1)
        self.assertIn("Blender exited with 1 (motion probe)", err)

    def test_dry_run(self):
        code, so, err = self.run_cli("motion-check", self.model, "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("motion_probe.py", so)
        self.assertEqual(self.calls(), [])

    def test_no_gpu_lock(self):
        held = []
        with mock.patch.object(bl.gpu, "gpu_lock", lambda *a, **k: held.append(a) or mock.MagicMock()):
            code, so, err = self.run_cli("motion-check", self.model)
        self.assertEqual((code, held), (0, []), "motion-check is CPU work: no GPU turn")


class FakeHook:
    def __init__(self):
        self.events = []
        self.rv = mock.MagicMock()

    def start(self, msg):
        self.events.append(("start", msg))

    def update(self, frac, msg, force=False):
        self.events.append(("update", msg))

    def finish(self, renders):
        self.events.append(("finish", renders))

    def failed(self, msg):
        self.events.append(("failed", msg))


class TestMotionTestCli(FakeCase):
    def out(self, name="motion-huy"):
        return self.tmp / "out" / "proj" / "q01t03" / "renders3d" / name

    def test_clips_specs_reports_and_review(self):
        self.write_samples(samples(actions=("walk", "fly")))
        out = self.out()
        hooks = []

        def fake_review(a, **tags):
            hooks.append(tags)
            h = FakeHook()
            hooks.append(h)
            return h
        held = []
        real = bl.gpu.gpu_lock

        def spy(*args, **kw):
            held.append(args[0])
            return real(*args, **kw)
        with mock.patch.object(bl, "review_hook", fake_review), mock.patch.object(bl.gpu, "gpu_lock", spy):
            code, so, err = self.run_cli("motion-test", f"{self.model}#Huy", "--out", out, "--size", "320x180",
                                         "--review", "shk-huy")
        self.assertEqual(code, 0, so + err)
        names = sorted(p.name for p in out.iterdir())
        self.assertEqual(names, ["fly_front.mp4", "fly_side.mp4", "motion.json", "motion_check.json", "specs",
                                 "walk_front.mp4", "walk_side.mp4"])
        self.assertEqual(sorted(p.name for p in (out / "specs").iterdir()),
                         ["fly_front.json", "fly_side.json", "walk_front.json", "walk_side.json"])
        sp = json.loads((out / "specs" / "walk_side.json").read_text(encoding="utf-8"))
        self.assertEqual(spec.validate(sp, str(out / "specs")), [])
        self.assertEqual((sp["size"], sp["look"], sp["assets"][0]["anim"]["action"]), ([320, 180], "clay", "walk"))
        self.assertEqual(sp["assets"][0]["src"], os.path.abspath(self.model) + "#Huy")
        self.assertTrue(any(a["id"] == "floor" for a in sp["assets"]))
        self.assertTrue(any(a["id"].startswith("tick-") for a in sp["assets"]), "tick marks show foot slide")
        m = json.loads((out / "motion.json").read_text(encoding="utf-8"))
        self.assertEqual((m["asset"], m["ok"], m["views"]), ("huy", True, ["side", "front"]))
        self.assertEqual(m["actions"]["walk"]["clips"], {"side": "walk_side.mp4", "front": "walk_front.mp4"})
        self.assertEqual(m["actions"]["walk"]["label_vi"], "Đi")
        self.assertTrue(json.loads((out / "motion_check.json").read_text(encoding="utf-8"))["ok"])
        self.assertEqual(hooks[0], {"kind": "motion", "subject": "huy"})
        ev = hooks[1].events
        renders = next(e[1] for e in ev if e[0] == "finish")
        self.assertEqual(sorted(r["label"] for r in renders),
                         ["huy fly front · OK", "huy fly side · OK", "huy walk front · OK", "huy walk side · OK"])
        self.assertTrue(all(r["video"].endswith(".mp4") or r.get("image") for r in renders), "render or video")
        self.assertEqual(len(self.script_calls("scene.py")), 4)
        self.assertTrue(held and all(h == held[0] for h in held), "one GPU turn (re-entrant) for every clip")
        self.assertFalse((out / bl.CLAIM).exists())

    def test_failing_metric_still_makes_clips_and_exits_1(self):
        self.write_samples(samples(ok=False))
        out = self.out("motion-huy_v02")
        code, so, err = self.run_cli("motion-test", f"{self.model}#Huy", "--out", out, "--views", "side")
        self.assertEqual(code, 1, so + err)
        self.assertTrue((out / "walk_side.mp4").is_file())
        m = json.loads((out / "motion.json").read_text(encoding="utf-8"))
        self.assertEqual((m["asset"], m["ok"], m["actions"]["walk"]["failed"]), ("huy", False, ["slide_mm"]))

    def test_refusals_and_dry_run(self):
        for argv, want in (((self.model, "--out", self.out()), "needs <model>.blend#<Collection>"),
                           ((f"{self.model}#Huy", "--out", self.out(), "--views", "top"), "--views: 'top'"),
                           ((f"{self.model}#Huy", "--out", self.out(), "--look", "nope"), "--look 'nope'"),
                           ((f"{self.model}#Huy", "--out", self.out(), "--size", "33x20"), "--size 33x20")):
            code, so, err = self.run_cli("motion-test", *argv)
            self.assertEqual(code, 2, (argv, err))
            self.assertIn(want, err)
        busy = self.out()
        busy.mkdir(parents=True)
        (busy / "x").write_text("x")
        code, so, err = self.run_cli("motion-test", f"{self.model}#Huy", "--out", busy)
        self.assertEqual(code, 2)
        self.assertIn("is not empty", err)
        code, so, err = self.run_cli("motion-test", f"{self.model}#Huy", "--out", self.out("motion-x"), "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("motion_probe.py", so)
        self.assertIn("then (one GPU turn)", so)
        self.assertEqual(self.calls(), [])

    def test_asset_name(self):
        self.assertEqual(mcli.asset_of("/x/renders3d/motion-phuong-hoang_v03", "/m/ph.blend"), "phuong-hoang")
        self.assertEqual(mcli.asset_of("/x/renders3d/motion-huy/", "/m/ph.blend"), "huy")
        self.assertEqual(mcli.asset_of("/x/test", "/m/Phuong Hoang.blend"), "phuong-hoang")


class TestRigDemoCli(FakeCase):
    def test_runs_demo_py(self):
        out = self.tmp / "demo"
        code, so, err = self.run_cli("rig-demo", "leg", "--out", out, "--broken", "slide", "--fps", "12",
                                     "--seconds", "1")
        self.assertEqual(code, 0, so + err)
        c = self.script_calls("demo.py")[0]
        rest = c[c.index("--") + 1:]
        self.assertEqual(rest, ["--kind", "leg", "--out", os.path.abspath(out), "--fps", "12", "--seconds", "1",
                                "--broken", "slide"])
        self.assertIn("rig-demo leg (slide): 9 bones, actions walk", so)

    def test_refusals(self):
        for argv, want in ((("wing", "--out", self.tmp / "a", "--broken", "slide"), "the wing rig has hinge"),
                           (("leg", "--out", self.tmp / "a", "--fps", "0"), "--fps must be 1..120"),
                           (("leg", "--out", self.tmp / "a", "--seconds", "100"), "--seconds must be")):
            code, so, err = self.run_cli("rig-demo", *argv)
            self.assertEqual(code, 2, err)
            self.assertIn(want, err)
        code, so, err = self.run_cli("rig-demo", "serpent", "--out", self.tmp / "b", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("demo.py", so)
        self.assertEqual(self.calls(), [])


def small_shot(**camera):
    cam = {"move": "static", "from": [0, -6, 1.5], "target": "hero"}
    cam.update(camera)
    return {"version": 1, "size": [64, 36], "fps": 12, "seconds": 0.25, "seed": 1, "look": "grey-layout",
            "assets": [{"id": "hero", "src": "preset:giot"}], "camera": cam, "passes": [], "depth_range": [0.5, 50]}


class TestDeepCheckAndRenderFlags(FakeCase):
    def setUp(self):
        super().setUp()
        self.spec_path = self.tmp / "s01.json"
        self.spec_path.write_text(json.dumps(small_shot(dof={"fstop": 2, "focus": "hero"})), encoding="utf-8")

    def test_plain_check_never_starts_blender(self):
        code, so, err = self.run_cli("check", self.spec_path)
        self.assertEqual(code, 0, err)
        self.assertIn("dof f/2 @ hero", so)
        self.assertEqual(self.calls(), [])

    def test_deep_runs_pose_only_without_the_gpu_lock(self):
        held = []
        with mock.patch.object(bl.gpu, "gpu_lock", lambda *a, **k: held.append(a) or mock.MagicMock()):
            code, so, err = self.run_cli("check", self.spec_path, "--deep")
        self.assertEqual(code, 0, so + err)
        self.assertEqual(held, [])
        c = self.script_calls("scene.py")[0]
        self.assertIn("--pose-only", c)
        self.assertIn("focus t=0s frame 1: hero at 6.1 m, f/2", so)
        self.assertIn("deep check: 3 frames posed, 0 error(s), 0 warning(s)", so)

    def test_deep_errors_and_warnings(self):
        err_rot = {"frame_a": 973, "frame_b": 974, "step_deg": 359.96, "deg_per_frame": 359.96, "level": "error",
                   "why": "359.96° in 1 frame(s): a whole turn", "channel": "boat rotation_euler[2] (sail)"}
        self.write_pose(rot=[err_rot])
        code, so, err = self.run_cli("check", self.spec_path, "--deep")
        self.assertEqual(code, 2, so + err)
        self.assertIn("ERROR boat rotation_euler[2] (sail) frames 973-974", so)
        self.write_pose(errors=["camera.dof.focus: bone or object 'jaw' not in asset 'hero' (body, hipL)"])
        code, so, err = self.run_cli("check", self.spec_path, "--deep")
        self.assertEqual(code, 2)
        self.assertIn("ERROR camera.dof.focus: bone or object 'jaw' not in asset 'hero'", so)
        self.write_pose(rot=[dict(err_rot, level="warn", why="fast spin")])
        code, so, err = self.run_cli("check", self.spec_path, "--deep")
        self.assertEqual(code, 0)
        code, so, err = self.run_cli("check", self.spec_path, "--deep", "--strict")
        self.assertEqual(code, 1, "warnings with --strict")

    def test_render_still_keyframes_pass_the_flags(self):
        code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r", "--no-dof",
                                     "--allow-rotation-jumps", "--no-mp4")
        self.assertEqual(code, 0, so + err)
        code, so, err = self.run_cli("still", self.spec_path, "--frame", "1", "--out", self.tmp / "s.png", "--no-dof")
        self.assertEqual(code, 0, so + err)
        code, so, err = self.run_cli("keyframes", self.spec_path, "--out", self.tmp / "k", "--size", "64x36",
                                     "--allow-rotation-jumps")
        self.assertEqual(code, 0, so + err)
        calls = self.script_calls("scene.py")
        self.assertEqual(len(calls), 3)
        self.assertTrue({"--no-dof", "--allow-rotation-jumps"} <= set(calls[0]))
        self.assertIn("--no-dof", calls[1])
        self.assertNotIn("--allow-rotation-jumps", calls[1])
        self.assertIn("--allow-rotation-jumps", calls[2])
        code, so, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r2", "--no-mp4")
        self.assertNotIn("--no-dof", self.script_calls("scene.py")[-1])

    def test_turntable_has_no_dof_flag(self):
        with self.assertRaises(SystemExit):
            with mock.patch("sys.stderr"):
                bl.main(["turntable", "preset:giot", "--out", str(self.tmp / "t"), "--no-dof"])

    def test_gpu_label_of_new_commands(self):
        a = argparse.Namespace(cmd="motion-test", src=str(self.tmp / "m" / "huy.blend") + "#Huy")
        self.assertEqual(bl.gpu_label(a), "blender motion-test huy")
        a = argparse.Namespace(cmd="mesh-prep", glb=str(self.tmp / "raw_v01.glb"))
        self.assertEqual(bl.gpu_label(a), "blender mesh-prep raw_v01")


class TestModuleProtocol(unittest.TestCase):
    def test_motioncli_is_loaded_and_registers(self):
        self.assertIn("motioncli", bl.CLI_MODULES)
        names = [m.__name__ for m in bl._cli_modules()]
        self.assertIn("film_blender_motioncli", names)
        for fn in ("add_parsers", "render_flags", "render_args", "deep_check"):
            self.assertTrue(hasattr(mcli, fn), fn)

    def test_deep_check_without_spec_is_zero(self):
        self.assertEqual(mcli.deep_check(argparse.Namespace(), None, bl._Host()), 0)

    def test_render_args(self):
        a = argparse.Namespace(no_dof=True, allow_rotation_jumps=False)
        self.assertEqual(mcli.render_args(a, None, bl._Host()), ["--no-dof"])
        self.assertEqual(mcli.render_args(argparse.Namespace(), None, bl._Host()), [])


if __name__ == "__main__":
    unittest.main()
