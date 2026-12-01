"""tools/jobs/jobs.py (issue #120): plan / run / STOP / STOP-DISK / crash + resume / redo / check / encode / concat /
compare, against the real tools/blender/blender.py driving a fake Blender (blendscene.py, scenetools.py info,
tools/jobs/bpy_video.py) and a fake ffmpeg (tests/fastfakes.py). No GPU, nothing rendered, nothing paid."""
import json, os, struct, sys, unittest, zlib
from pathlib import Path
from unittest import mock

import helpers
from fastfakes import FAKE_FFMPEG, make_exe

JOBS = helpers.TOOLS / "jobs" / "jobs.py"

FAKE_BLENDER = r'''
import json, math, os, struct, sys, zlib
argv = sys.argv[1:]
with open(os.environ["FAKE_BLENDER_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(argv) + "\n")
if argv == ["--version"]:
    print("Blender 5.3.0 (fake)"); sys.exit(0)
script = os.path.basename(argv[argv.index("-P") + 1]) if "-P" in argv else ""
rest = argv[argv.index("--") + 1:] if "--" in argv else []
pos, opt, i = [], {}, 0
while i < len(rest):
    if rest[i].startswith("--"):
        k, vals, i = rest[i][2:], [], i + 1
        while i < len(rest) and not rest[i].startswith("--"):
            vals.append(rest[i]); i += 1
        opt[k] = vals if k == "in" else (vals[0] if vals else True)
    else:
        pos.append(rest[i]); i += 1
W, H = 32, 18

def png_bytes(f, gain):
    lum = 100 + 3 * math.sin(f * 0.3) + gain
    rows = b"".join(b"\x00" + bytes(max(0, min(255, int(lum + (x % 4)))) for x in range(W) for _ in range(3))
                    for y in range(H))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))

def once(var):
    """'<frame>@<marker>' -> frame the first time (the marker is created), else None."""
    v = os.environ.get(var, "")
    if not v:
        return None
    frame, marker = v.split("@", 1)
    if os.path.exists(marker):
        return None
    return int(frame), marker

def frames_in(path):
    for line in open(path, encoding="utf-8"):
        if line.startswith("frames="):
            return int(line.split("=")[1])
    return 0

if script == "scenetools.py":
    a, b = map(int, os.environ.get("FAKE_BLEND_RANGE", "1:12").split(":"))
    json.dump({"task": "info", "frame_start": a, "frame_end": b, "fps": 24.0, "size": [W, H], "engine": "CYCLES",
               "camera": "Camera", "cameras": ["Camera"]}, open(opt["result"], "w"))
    print("film-blender: info done", flush=True); sys.exit(0)
if script == "bpy_video.py":
    task, res = pos[0], opt["result"]
    if task == "info":
        a, b = map(int, os.environ.get("FAKE_BLEND_RANGE", "1:12").split(":"))
        r = {"task": "info", "frame_start": a, "frame_end": b, "fps": 24.0, "size": [W, H]}
    elif task == "encode":
        n = 0
        for f in range(int(opt["first"]), int(opt["last"]) + 1):
            if os.path.isfile(os.path.join(opt["frames-dir"], f"{f:04d}.png")):
                n += 1
        open(opt["out"], "w").write(f"frames={n}\nblender\n")
        r = {"task": "encode", "ok": True, "frames": n, "encoder": "blender", "quality": "HIGH"}
    elif task == "probe":
        n = frames_in(opt["in"][0])
        if os.path.basename(opt["in"][0]) == os.environ.get("FAKE_PROBE_BAD"):
            n -= 1
        r = {"task": "probe", "duration": n, "decoded": n, "luma": [100.0] * n, "decoder": "blender"}
    else:
        n = sum(frames_in(p) for p in opt["in"])
        open(opt["out"], "w").write(f"frames={n}\nblender concat\n")
        r = {"task": "concat", "ok": True, "frames": n}
    json.dump(r, open(res, "w")); sys.exit(0)
assert script == "blendscene.py", script
a, b = map(int, os.environ.get("FAKE_BLEND_RANGE", "1:12").split(":"))
f0, f1 = (map(int, opt["frames"].split(":")) if "frames" in opt else (a, b))
frames = list(range(f0, f1 + 1))
g0, g1, g = (os.environ.get("FAKE_GAIN") or "0:0:0").split(":")
die, touch = once("FAKE_DIE"), once("FAKE_TOUCH")
out = opt["out"]
os.makedirs(os.path.join(out, "beauty"), exist_ok=True)
print(f"film-blender: scene built: {W}x{H} 24 fps, {len(frames)} frames", flush=True)
for k, f in enumerate(frames, 1):
    data = png_bytes(f, float(g) if int(g0) <= f <= int(g1) else 0.0)
    p = os.path.join(out, "beauty", f"{f:04d}.png")
    if die and f == die[0]:
        open(die[1], "w").close()
        open(p, "wb").write(data[: len(data) // 2])            # a half-written frame, then the process dies
        print("film-blender: killed", flush=True); os._exit(1)
    open(p, "wb").write(data)
    print(f"film-blender: frame {f} ({k}/{len(frames)}) 0.01 s", flush=True)
    if touch and f == touch[0]:
        open(touch[1], "w").close()
json.dump({"tool": "fake blendscene", "engine": "CYCLES", "device": os.environ.get("FAKE_DEVICE", "OPTIX: fake"),
           "size": [W, H], "spec_size": [W, H], "fps": 24.0, "frames": [frames[0], frames[-1]],
           "seconds_per_frame": [0.01] * len(frames), "mean_seconds_per_frame": 0.01, "mp4": None},
          open(os.path.join(out, "render.json"), "w"))
print("film-blender: done", flush=True)
'''

FAKE_BLENDER_PY = r'''
import sys
if sys.argv[1] == "find":
    sys.exit(1)
print("blender: refused: the GPU stayed busy for 0 s (FILM_GPU_WAIT); nothing rendered", file=sys.stderr)
sys.exit(2)
'''


class JobsCase(helpers.TmpDirCase, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.jobs = helpers.load("jobs/jobs.py", "film_jobs_cli")

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "argv.log"
        self.exe = make_exe(self.bin, "blender", FAKE_BLENDER)
        self.ff = make_exe(self.bin, "ffmpeg", FAKE_FFMPEG)
        self.blend = self.tmp / "scene.blend"
        self.blend.write_bytes(b"BLENDER-fake")
        self.env = mock.patch.dict(os.environ, {
            "FILM_BLENDER": str(self.exe), "FAKE_BLENDER_LOG": str(self.log), "FAKE_FFMPEG_LOG": str(self.tmp / "ff.log"),
            "FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock"), "FAKE_BLEND_RANGE": "1:12"})
        self.env.start()
        for k in ("FILM_GPU_HELD", "FILM_GPU_QUEUE", "FILM_GPU_WAIT", "FILM_AGENT", "FILM_REVIEW_BUILD", "FILM_FFMPEG",
                  "FILM_BLENDER_DEVICE", "FILM_JOBS_BLENDER_PY", "FAKE_DIE", "FAKE_TOUCH", "FAKE_GAIN", "FAKE_DEVICE",
                  "FAKE_FF_BAD", "FAKE_PROBE_BAD"):
            os.environ.pop(k, None)
        self.job = self.tmp / "job"

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def cli(self, *argv):
        return helpers.run_main(self.jobs.main, [str(a) for a in argv])

    def plan(self, *extra, every=3):
        rc, out, err = self.cli("plan", self.job, "--scene", self.blend, "--every", every, "--min-free-gb", 0, *extra)
        self.assertEqual(rc, 0, out + err)
        return json.loads((self.job / "job.json").read_text(encoding="utf-8"))

    def renders(self):
        if not self.log.exists():
            return []
        calls = [json.loads(l) for l in self.log.read_text(encoding="utf-8").splitlines() if l.strip()]
        return [c for c in calls if "-P" in c and os.path.basename(c[c.index("-P") + 1]) == "blendscene.py"]

    def journal(self):
        p = self.job / "journal.jsonl"
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def events(self, name):
        return [r for r in self.journal() if r["event"] == name]


class TestPlan(JobsCase):
    def test_every_and_cuts(self):
        job = self.plan(every=5)
        self.assertEqual([(s["id"], s["f0"], s["f1"]) for s in job["segments"]],
                         [("s01", 1, 5), ("s02", 6, 10), ("s03", 11, 12)])
        self.assertEqual(job["frames"], [1, 12])
        self.assertEqual(job["source"]["scene_file_sha256"], self.jobs.sha256(str(self.blend)))
        rc, out, err = self.cli("plan", self.tmp / "j2", "--scene", self.blend, "--cuts", "4,9", "--frames", "2:11",
                                "--", "--preset", "cycles-fast")
        self.assertEqual(rc, 0, err)
        j2 = json.loads((self.tmp / "j2" / "job.json").read_text(encoding="utf-8"))
        self.assertEqual([(s["f0"], s["f1"]) for s in j2["segments"]], [(2, 3), (4, 8), (9, 11)])
        self.assertEqual(j2["render_args"], ["--preset", "cycles-fast"])

    def test_refusals(self):
        self.plan()
        rc, _, err = self.cli("plan", self.job, "--scene", self.blend, "--every", 3)
        self.assertEqual(rc, 2)
        self.assertIn("already has a job.json", err)
        for argv, why in ((["--every", 3, "--cuts", "5"], "exactly one"), (["--cuts", "1,13"], "--cuts"),
                          (["--every", 3, "--", "--frames", "1:3"], "sets it itself"),
                          (["--every", 3, "--", "--preview"], "frame numbering")):
            rc, _, err = self.cli("plan", self.tmp / "x", "--scene", self.blend, *argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn(why, err)
        rc, _, err = self.cli("plan", self.tmp / "y", "--every", 3)
        self.assertEqual(rc, 2)

    def test_spec_range(self):
        spec = self.tmp / "shot.json"
        spec.write_text(json.dumps({"version": 1, "size": [64, 36], "fps": 12, "seconds": 2, "seed": 3,
                                    "look": "grey-layout", "assets": [{"id": "hero", "src": "preset:giot"}],
                                    "camera": {"move": "push-in", "from": [0, -6, 1.5], "target": "hero"},
                                    "passes": []}), encoding="utf-8")
        rc, out, err = self.cli("plan", self.job, "--spec", spec, "--every", 10)
        self.assertEqual(rc, 0, err)
        job = json.loads((self.job / "job.json").read_text(encoding="utf-8"))
        self.assertEqual(job["frames"], [1, 24])
        self.assertEqual(job["size"], [64, 36])
        self.assertEqual(len(job["segments"]), 3)


class TestRun(JobsCase):
    def test_run_then_skip(self):
        self.plan()
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(self.renders()), 4)
        for sid in ("s01", "s02", "s03", "s04"):
            self.assertTrue((self.job / "seg" / f"{sid}_v01" / "render.json").is_file())
        self.assertEqual([r["seg"] for r in self.events("seg-done")], ["s01", "s02", "s03", "s04"])
        self.assertIn("--frames", self.renders()[1])
        self.assertEqual(self.renders()[1][self.renders()[1].index("--frames") + 1], "4:6")
        rc, out, _ = self.cli("run", self.job)
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.renders()), 4, "valid segments are skipped")
        self.assertIn("skip, v01 is valid", out)
        rc, out, _ = self.cli("check", self.job)
        self.assertEqual(rc, 0, out)
        self.assertIn("frames 12/12", out)

    def test_stop_file_mid_segment(self):
        self.plan()
        os.environ["FAKE_TOUCH"] = f"5@{self.job / 'STOP'}"           # STOP appears while s02 renders
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 3, out + err)
        self.assertEqual(len(self.renders()), 2, "s02 finishes, s03 never starts")
        self.assertTrue((self.job / "seg" / "s02_v01" / "render.json").is_file())
        self.assertEqual(self.events("stop")[0]["before"], "s03")
        rc, out, _ = self.cli("run", self.job)
        self.assertEqual(rc, 3, "STOP stays until removed")
        os.remove(self.job / "STOP")
        os.environ.pop("FAKE_TOUCH")
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(self.renders()), 4)
        self.assertFalse((self.job / "seg" / "s02_v02").exists())

    def test_crash_mid_segment_resumes_in_new_version(self):
        self.plan()
        os.environ["FAKE_DIE"] = f"5@{self.tmp / 'died'}"            # s02 dies at frame 5 (half-written PNG)
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(self.events("seg-fail")[0]["seg"], "s02")
        self.assertEqual(len(self.renders()), 4, "the queue goes on after a failed segment (not retried)")
        ok, why, _ = self.jobs.Job(self.job).validate("s02", 1)
        self.assertFalse(ok)
        self.assertIn("render.json", why)
        rc, out, _ = self.cli("check", self.job)
        self.assertEqual(rc, 1)
        self.assertIn("s02: MISSING", out)
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(self.renders()), 5, "only s02 again")
        self.assertTrue((self.job / "seg" / "s02_v01").is_dir(), "the broken version is kept")
        self.assertEqual(self.jobs.Job(self.job).current("s02")[0], 2)
        rc, out, _ = self.cli("check", self.job)
        self.assertEqual(rc, 0, out)

    def test_killed_run_is_journaled_as_abandoned(self):
        self.plan()
        j = self.jobs.Job(self.job)
        (self.job / "seg" / "s01_v01" / "beauty").mkdir(parents=True)          # what a killed run leaves
        (self.job / "seg" / "s01_v01" / "beauty" / "0001.png").write_bytes(make_png(32, 18, 9)[:40])
        j.log("seg-start", seg="s01", v=1, frames=[1, 3])
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 0, out + err)
        ab = self.events("seg-abandoned")
        self.assertEqual((ab[0]["seg"], ab[0]["v"]), ("s01", 1))
        self.assertEqual(self.jobs.Job(self.job).current("s01")[0], 2)
        rc, out, _ = self.cli("run", self.job, "--dry-run")
        self.assertEqual(len(self.events("seg-abandoned")), 1)
        self.assertEqual(self.events("run-start")[-1]["pid"], self.events("run-start")[0]["pid"],
                         "a dry run writes no journal")
        self.assertEqual(len(self.events("run-start")), 1)

    def test_corrupt_png_invalidates_version(self):
        self.plan()
        self.cli("run", self.job)
        p = self.job / "seg" / "s03_v01" / "beauty" / "0008.png"
        data = p.read_bytes()
        p.write_bytes(data[:-20] + bytes(20))
        self.assertIsNone(self.jobs.Job(self.job).current("s03")[0])
        rc, out, _ = self.cli("run", self.job)
        self.assertEqual(rc, 0)
        self.assertTrue((self.job / "seg" / "s03_v02" / "render.json").is_file())

    def test_cpu_render_is_not_valid(self):
        self.plan()
        os.environ["FAKE_DEVICE"] = "CPU"
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 1, out + err)                # blender.py itself fails a Cycles CPU render (#115)
        self.assertEqual(self.jobs.Job(self.job).current("s01")[0], None)

    def test_stop_disk(self):
        self.plan()
        job = json.loads((self.job / "job.json").read_text(encoding="utf-8"))
        job["min_free_gb"] = 1e9
        (self.job / "job.json").write_text(json.dumps(job), encoding="utf-8")
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 3, out + err)
        self.assertTrue((self.job / "STOP-DISK").is_file())
        self.assertEqual(self.renders(), [])
        self.assertEqual(len(self.events("stop-disk")), 1)
        job["min_free_gb"] = 0
        (self.job / "job.json").write_text(json.dumps(job), encoding="utf-8")
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 0, out + err)
        self.assertFalse((self.job / "STOP-DISK").exists())
        self.assertEqual(len(self.renders()), 4)

    def test_redo(self):
        self.plan()
        self.cli("run", self.job)
        rc, out, err = self.cli("redo", self.job, "s02")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(self.renders()), 5)
        j = self.jobs.Job(self.job)
        self.assertEqual(j.current("s02")[0], 2)
        self.assertEqual(j.current("s01")[0], 1)
        self.assertTrue((self.job / "seg" / "s02_v01" / "render.json").is_file())
        rc, _, err = self.cli("redo", self.job, "s09")
        self.assertEqual(rc, 2)

    def test_source_changed(self):
        self.plan()
        self.blend.write_bytes(b"BLENDER-fake-2")
        rc, _, err = self.cli("run", self.job)
        self.assertEqual(rc, 2)
        self.assertIn("changed since `plan`", err)

    def test_gpu_wait_timeout_stops(self):
        self.plan()
        fake = self.tmp / "fake_blender_py.py"
        fake.write_text(FAKE_BLENDER_PY, encoding="utf-8")
        os.environ["FILM_JOBS_BLENDER_PY"] = str(fake)
        rc, out, err = self.cli("run", self.job)
        self.assertEqual(rc, 3, out + err)
        self.assertEqual(self.events("wait-timeout")[0]["seg"], "s01")

    def test_one_run_at_a_time(self):
        self.plan()
        j = self.jobs.Job(self.job)
        with j_lock(self.jobs, j):
            with open(self.job / "run.lock", encoding="utf-8") as f:     # the pid stays readable (Windows too)
                self.assertEqual(f.readline().strip(), str(os.getpid()))
            rc, _, err = self.cli("run", self.job)
        self.assertEqual(rc, 2)
        self.assertIn("another jobs.py run", err)

    def test_dry_run(self):
        self.plan()
        rc, out, err = self.cli("run", self.job, "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.renders(), [])
        self.assertIn("--frames 10:12", out)
        self.assertFalse((self.job / "seg").exists())


def j_lock(jobs, job):
    return jobs.file_lock(job.p("run.lock"))


class TestCheck(JobsCase):
    def test_luma_jump_at_boundary(self):
        self.plan()
        os.environ["FAKE_GAIN"] = "7:9:40"                     # s03 much brighter: jumps at 7 and 10
        self.cli("run", self.job)
        rc, out, _ = self.cli("check", self.job, "--json", self.tmp / "check.json")
        self.assertEqual(rc, 1, out)
        rep = json.loads((self.tmp / "check.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(j["frame"] for j in rep["jumps"] if j["boundary"]), [7, 10])
        self.assertIn("luma jump at a segment boundary", out)

    def test_smooth_has_no_jump(self):
        self.plan()
        self.cli("run", self.job)
        rc, out, _ = self.cli("check", self.job)
        self.assertEqual(rc, 0, out)
        self.assertIn("jumps []", out)


class TestEncodeConcat(JobsCase):
    def test_ffmpeg_encode_concat(self):
        os.environ["FILM_FFMPEG"] = str(self.ff)
        self.plan()
        rc, out, err = self.cli("run", self.job, "--encode")
        self.assertEqual(rc, 0, out + err)
        for sid in ("s01", "s02", "s03", "s04"):
            js = json.loads((self.job / "mp4" / f"{sid}_v01.mp4.json").read_text(encoding="utf-8"))
            self.assertEqual((js["decoded"], js["encoder"], js["verified"]), (3, "ffmpeg", True))
            self.assertEqual(len(js["luma"]), 3)
        rc, out, err = self.cli("concat", self.job)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("CONCAT OK", out)
        self.assertIn("decoded 12 / expected 12", out)
        cj = json.loads((self.job / "concat" / "scene_v01.mp4.json").read_text(encoding="utf-8"))
        self.assertEqual([s["seg"] for s in cj["segments"]], ["s01", "s02", "s03", "s04"])
        rc, out, _ = self.cli("concat", self.job)
        self.assertEqual(rc, 0)
        self.assertTrue((self.job / "concat" / "scene_v02.mp4").is_file(), "never overwritten")

    def test_encode_count_mismatch_not_accepted(self):
        os.environ["FILM_FFMPEG"] = str(self.ff)
        self.plan()
        self.cli("run", self.job)
        os.environ["FAKE_FF_BAD"] = "s02_v01.part.mp4"
        rc, out, _ = self.cli("encode", self.job)
        self.assertEqual(rc, 1, out)
        self.assertFalse((self.job / "mp4" / "s02_v01.mp4").exists())
        self.assertTrue((self.job / "mp4" / "s01_v01.mp4").exists())
        rc, out, _ = self.cli("concat", self.job)
        self.assertEqual(rc, 1)
        self.assertIn("s02 (not encoded)", out)
        rc, out, _ = self.cli("concat", self.job, "--partial")
        self.assertEqual(rc, 1)
        self.assertIn("decoded 9 / expected 9", out)

    def test_blender_encoder_and_delete_png(self):
        self.plan()
        self.cli("run", self.job)
        rc, out, err = self.cli("encode", self.job, "--encoder", "blender", "--delete-png")
        self.assertEqual(rc, 0, out + err)
        js = json.loads((self.job / "mp4" / "s02_v01.mp4.json").read_text(encoding="utf-8"))
        self.assertEqual((js["encoder"], js["decoded"], js["deleted_png"]), ("blender", 3, True))
        self.assertEqual(sorted(os.listdir(self.job / "seg" / "s02_v01" / "beauty")), ["0004.png"])
        rc, out, _ = self.cli("run", self.job)
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.renders()), 4, "an encoded segment without PNGs stays valid")
        rc, out, _ = self.cli("check", self.job)
        self.assertEqual(rc, 0, out)
        rc, out, err = self.cli("concat", self.job)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("Blender VSE", out)

    def test_lut_needs_ffmpeg(self):
        self.plan()
        self.cli("run", self.job)
        lut = self.tmp / "g.cube"
        lut.write_text("LUT_3D_SIZE 2\n", encoding="utf-8")
        rc, _, err = self.cli("encode", self.job, "--encoder", "blender", "--lut", lut)
        self.assertEqual(rc, 2)
        os.environ["FILM_FFMPEG"] = str(self.ff)
        rc, out, err = self.cli("encode", self.job, "--lut", lut, "--scale", "64x36")
        self.assertEqual(rc, 0, out + err)
        js = json.loads((self.job / "mp4" / "s01_v01.mp4.json").read_text(encoding="utf-8"))
        self.assertEqual(js["scale"], [64, 36])
        self.assertTrue((self.job / "tmp" / "grade.cube").is_file())

    def test_mixed_encoders_refused(self):
        self.plan()
        self.cli("run", self.job)
        self.cli("encode", self.job, "--encoder", "blender", "--seg", "s01", "s02")
        os.environ["FILM_FFMPEG"] = str(self.ff)
        self.cli("encode", self.job, "--seg", "s03", "s04")
        rc, _, err = self.cli("concat", self.job)
        self.assertEqual(rc, 2)
        self.assertIn("different settings", err)


class TestCompare(JobsCase):
    def test_compare_with_reference(self):
        self.plan()
        self.cli("run", self.job)
        ref = self.tmp / "ref" / "beauty"
        ref.mkdir(parents=True)
        j = self.jobs.Job(self.job)
        for seg in j.segments:
            for f in j.frames(seg):
                (ref / f"{f:04d}.png").write_bytes((self.job / "seg" / f"{seg['id']}_v01" / "beauty"
                                                    / f"{f:04d}.png").read_bytes())
        rc, out, err = self.cli("compare", self.job, self.tmp / "ref")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(json.loads(out)["byte_identical"], 12)
        (ref / "0005.png").write_bytes(make_png(32, 18, 30))        # a different frame: SSIM below 0.999
        rc, out, _ = self.cli("compare", self.job, self.tmp / "ref")
        self.assertEqual(rc, 1)
        rep = json.loads(out)
        self.assertEqual(rep["worst"][0]["frame"], 5)
        self.assertLess(rep["ssim_min"], 0.999)


def make_png(w, h, value):
    rows = b"".join(b"\x00" + bytes((value,)) * (3 * w) for _ in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class TestPngCheck(helpers.TmpDirCase, unittest.TestCase):
    def test_png_check(self):
        jobs = helpers.load("jobs/jobs.py", "film_jobs_pngcheck")
        good = self.tmp / "a.png"
        good.write_bytes(make_png(8, 4, 90))
        self.assertEqual(jobs.png_check(str(good))[:2], (True, (8, 4)))
        data = good.read_bytes()
        cases = {"half": data[: len(data) // 2], "empty": b"", "crc": data[:-5] + b"\x00" + data[-4:],
                 "junk": b"not a png at all"}
        for name, blob in cases.items():
            p = self.tmp / f"{name}.png"
            p.write_bytes(blob)
            self.assertFalse(jobs.png_check(str(p))[0], name)
        short = self.tmp / "short.png"                        # valid chunks, too little image data
        rows = zlib.compress(b"\x00" + bytes(24))
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
        short.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 4, 8, 2, 0, 0, 0))
                          + chunk(b"IDAT", rows) + chunk(b"IEND", b""))
        ok, _, why = jobs.png_check(str(short))
        self.assertFalse(ok)
        self.assertIn("expected", why)

    def test_luma_jumps_rule(self):
        jobs = helpers.load("jobs/jobs.py", "film_jobs_luma")
        series = [(f, 100 + 0.1 * (f % 3)) for f in range(1, 31)]
        series = [(f, v + (50 if f >= 16 else 0)) for f, v in series]
        stats, jumps = jobs.luma_jumps(series, {16}, 6.0)
        self.assertEqual([(f, b) for f, _, b in jumps], [(16, True)])


if __name__ == "__main__":
    unittest.main()
