"""GPU guard (issue #115): Cycles renders run on the GPU only (tools/blender/gpudevice.py, blender.py's preflight
before the GPU lock, the "no GPU" line of Blender), and tools/gpu_run.py warns when a lock holder leaves the GPU
idle. No GPU needed: a fake Cycles preferences object, the fake Blender of test_blender, FILM_GPU_FAKE_* for
nvidia-smi. TestRealBlender runs the real Blender (Windows lab PC; skipped when none is found)."""
import contextlib, io, json, os, re, subprocess, sys, time, types, unittest
from unittest import mock

import helpers
import test_blender_render as tbr
from test_blender import FakeBlenderCase, bl
from test_gpu_run import GpuCase, gr

gd = helpers.load("blender/gpudevice.py", "film_blender_gpudevice_t")
BL = helpers.TOOLS / "blender"


class Dev:
    def __init__(self, kind, name):
        self.type, self.name, self.use = kind, name, True


class Prefs:
    """Cycles add-on preferences: compute_device_type raises TypeError for a backend this build lacks."""

    def __init__(self, devices, backends=("OPTIX", "CUDA")):
        self._all, self.backends, self.devices, self._type = devices, backends, [], "NONE"
        self.refreshed = 0

    @property
    def compute_device_type(self):
        return self._type

    @compute_device_type.setter
    def compute_device_type(self, v):
        if v not in self.backends:
            raise TypeError(f"enum {v!r} not found")
        self._type = v

    def refresh_devices(self):
        self.refreshed += 1
        self.devices = [d for d in self._all if d.type in (self._type, "CPU")]


def scene():
    return types.SimpleNamespace(cycles=types.SimpleNamespace(device="CPU"))


def rtx():
    return [Dev("OPTIX", "NVIDIA GeForce RTX 5070 Ti"), Dev("CUDA", "NVIDIA GeForce RTX 5070 Ti"),
            Dev("CPU", "AMD Ryzen")]


class TestGpuDevice(unittest.TestCase):
    def use(self, prefs, env=None):
        sc, out = scene(), io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                label = gd.use_gpu(sc, prefs=prefs, env=env or {})
                code = None
            except SystemExit as e:
                label, code = None, e.code
        return sc, label, code, out.getvalue()

    def test_wanted(self):
        self.assertEqual(gd.wanted({}), "OPTIX")
        self.assertEqual(gd.wanted({"FILM_BLENDER_DEVICE": " optix "}), "OPTIX")
        self.assertEqual(gd.wanted({"FILM_BLENDER_DEVICE": "CUDA"}), "CUDA")
        for bad in ("CPU", "cpu", "AUTO", "GPU", "HIP", "METAL", "ONEAPI"):
            with self.assertRaises(gd.DeviceError, msg=bad):
                gd.wanted({"FILM_BLENDER_DEVICE": bad})
        with self.assertRaisesRegex(gd.DeviceError, "CPU is refused"):
            gd.wanted({"FILM_BLENDER_DEVICE": "CPU"})

    def test_optix_explicit_and_the_cpu_device_off(self):
        p = Prefs(rtx())
        sc, label, code, out = self.use(p)
        self.assertIsNone(code)
        self.assertEqual(label, "OPTIX: NVIDIA GeForce RTX 5070 Ti")
        self.assertEqual((p.compute_device_type, sc.cycles.device), ("OPTIX", "GPU"))
        self.assertEqual({d.type: d.use for d in p.devices}, {"OPTIX": True, "CPU": False}, "no hybrid CPU+GPU")
        self.assertEqual(p.refreshed, 1)

    def test_cuda_only_when_asked(self):
        p = Prefs(rtx())
        sc, label, code, _ = self.use(p, {"FILM_BLENDER_DEVICE": "CUDA"})
        self.assertEqual((label, p.compute_device_type, sc.cycles.device),
                         ("CUDA: NVIDIA GeForce RTX 5070 Ti", "CUDA", "GPU"))

    def test_no_gpu_exits_and_never_sets_the_cpu(self):
        cases = {"no OPTIX device": (Prefs([Dev("CPU", "AMD Ryzen")]), {}),
                 "build without OptiX": (Prefs(rtx(), backends=("CUDA",)), {}),
                 "no CUDA fallback": (Prefs([Dev("CUDA", "x"), Dev("CPU", "y")]), {}),
                 "CPU asked for": (Prefs(rtx()), {"FILM_BLENDER_DEVICE": "CPU"}),
                 "fake no GPU": (Prefs(rtx()), {"FILM_BLENDER_FAKE_NO_GPU": "1"})}
        for why, (p, env) in cases.items():
            sc, label, code, out = self.use(p, env)
            self.assertEqual(code, gd.NO_GPU_EXIT, why)
            self.assertTrue(out.startswith(gd.MARK), (why, out))
            self.assertEqual(sc.cycles.device, "CPU", f"{why}: untouched (Blender exits, nothing renders)")

    def test_no_cpu_fallback_left_in_the_blender_scripts(self):
        """Every Cycles device choice goes through gpudevice.use_gpu; nothing sets the CPU or 'NONE' any more."""
        bad = re.compile(r"""(\.device\s*=\s*["']CPU["']|compute_device_type\s*=\s*["']NONE["']|CPU\s*=\s*"--cpu")""")
        for path in sorted(BL.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(bad.search(text), f"{path.name}: {bad.search(text) and bad.search(text).group(0)}")
        for name in ("scene.py", "blendscene.py", "paintproj.py"):
            self.assertIn("gpudevice.use_gpu(", (BL / name).read_text(encoding="utf-8"), name)
        self.assertNotIn("OptiX, CUDA, else CPU", (BL / "blender.py").read_text(encoding="utf-8"))


class TestBlenderPreflight(FakeBlenderCase):
    """blender.py refuses (exit 2) before the GPU lock when the device asked for is the CPU or nvidia-smi lists no
    GPU, and turns Blender's "no GPU" line into exit 2."""

    def setUp(self):
        super().setUp()
        for k in ("FILM_BLENDER_DEVICE", "FILM_BLENDER_FAKE_NO_GPU", "FAKE_BLENDER_DEVICE"):
            os.environ.pop(k, None)
        os.environ["FILM_GPU_FAKE_LIST"] = "Fake RTX"
        p = mock.patch.object(bl, "_GPUS_SEEN", None)
        p.start()
        self.addCleanup(p.stop)
        self.lockfile = self.tmp / "gpu" / "gpu.lock"

    def test_cpu_device_is_refused_before_the_lock(self):
        for dev in ("CPU", "hip"):
            os.environ["FILM_BLENDER_DEVICE"] = dev
            code, out, err = self.run_cli("render", self.spec_path, "--out", self.tmp / f"r_{dev}")
            self.assertEqual(code, 2, err)
            self.assertIn("FILM_BLENDER_DEVICE", err)
        self.assertEqual(self.calls(), [], "Blender never ran")
        self.assertFalse(self.lockfile.exists(), "no lock file, no ticket: refused before the GPU queue")

    def test_no_gpu_listed_is_refused_before_the_lock(self):
        os.environ["FILM_GPU_FAKE_LIST"] = "none"
        code, out, err = self.run_cli("still", self.spec_path, "--frame", "1", "--out", self.tmp / "s.png")
        self.assertEqual(code, 2, err)
        self.assertIn("nvidia-smi lists no GPU", err)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.lockfile.exists())

    def test_blender_no_gpu_line_is_refused_and_not_retried(self):
        os.environ["FAKE_BLENDER_FAIL"] = "nogpu"
        out_dir = self.tmp / "r"
        code, out, err = self.run_cli("render", self.spec_path, "--out", out_dir)
        self.assertEqual(code, 2, err)
        self.assertIn("Blender found no GPU", err)
        self.assertIn("never fall back to the CPU", err)
        self.assertEqual(len(self.calls()), 1, "no EEVEE -> Cycles retry after a no-GPU exit")
        self.assertFalse((out_dir / "render.json").exists())

    def test_cuda_and_default_render(self):
        for dev, name in (("CUDA", "c"), ("", "d"), ("OPTIX", "o")):
            os.environ["FILM_BLENDER_DEVICE"] = dev
            code, out, err = self.run_cli("render", self.spec_path, "--out", self.tmp / name)
            self.assertEqual(code, 0, err)

    def test_a_cpu_render_json_is_not_accepted(self):
        """After the render: a Cycles render.json naming the CPU (an old or broken script) fails the job (exit 1)."""
        os.environ["FAKE_BLENDER_DEVICE"] = "CPU"
        code, out, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r", "--engine", "cycles")
        self.assertEqual(code, 1, err)
        self.assertIn("not on the GPU (OptiX/CUDA, #115)", err)
        os.environ["FAKE_BLENDER_DEVICE"] = "CPU"                  # EEVEE names no Cycles device: accepted
        code, out, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "e", "--engine", "eevee")
        self.assertEqual(code, 0, err)

    def test_check_device(self):
        for dev in ("OPTIX: NVIDIA GeForce RTX 5070 Ti", "CUDA: x"):
            self.assertEqual(bl.check_device({"engine": "CYCLES", "device": dev})["device"], dev)
        for dev in ("CPU", "", None, "fake", "GPU", "OPTIXX"):
            with self.assertRaises(bl.Failed, msg=dev):
                bl.check_device({"engine": "CYCLES", "device": dev})
        bl.check_device({"engine": "BLENDER_EEVEE", "device": "GPU (EEVEE)"})

    def test_nvidia_smi_missing_leaves_it_to_blender(self):
        os.environ.pop("FILM_GPU_FAKE_LIST")
        with mock.patch.object(bl.gpu, "gpu_list", lambda: None):
            code, out, err = self.run_cli("render", self.spec_path, "--out", self.tmp / "r")
        self.assertEqual(code, 0, err)


class TestGpuList(unittest.TestCase):
    def test_fake_and_parse(self):
        with mock.patch.dict(os.environ, {"FILM_GPU_FAKE_LIST": "none"}):
            self.assertEqual(gr.gpu_list(), [])
        with mock.patch.dict(os.environ, {"FILM_GPU_FAKE_LIST": "A, B"}):
            self.assertEqual(gr.gpu_list(), ["A", "B"])
        text = "GPU 0: NVIDIA GeForce RTX 5070 Ti (UUID: GPU-73a2a295)\nGPU 1: Tesla T4 (UUID: GPU-1)\n"
        self.assertEqual([m.group(1).strip() for m in gr.GPU_LINE.finditer(text)],
                         ["NVIDIA GeForce RTX 5070 Ti", "Tesla T4"])
        with mock.patch.dict(os.environ, {"FILM_GPU_FAKE_UTIL": "37"}):
            self.assertEqual(gr.gpu_util(), 37.0)


class TestIdleWarning(GpuCase):
    def wait_for(self, cond, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_idle_holder_is_warned_shown_by_status_and_cleared(self):
        os.environ.update({"FILM_GPU_FAKE_UTIL": "0", "FILM_GPU_IDLE_WARN": "0.4"})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with gr.gpu_lock("blender render s99"):
                self.assertTrue(self.wait_for(lambda: "idle_s" in (gr.read_owner() or {})), err.getvalue())
                owner = gr.read_owner()
                st = self.cli("status")
                stj = json.loads(self.cli("status", "--json").stdout)
                os.environ["FILM_GPU_FAKE_UTIL"] = "88"          # the render starts: the warning goes away
                self.assertTrue(self.wait_for(lambda: "idle_s" not in (gr.read_owner() or {"idle_s": 1})))
                after = gr.read_owner()
        self.assertEqual((owner["label"], owner["util"]), ("blender render s99", 0.0))
        self.assertGreaterEqual(owner["idle_s"], 0)
        self.assertIn("WARNING: GPU idle (0.0 % < 5 %)", st.stdout)
        self.assertIn("blender render s99 holds it", st.stdout)
        self.assertIn("idle_s", stj["holder"])
        self.assertEqual(set(after), {"label", "pid", "since"})
        log = err.getvalue()
        self.assertEqual(log.count("gpu: WARNING the GPU is idle"), 1, log)
        self.assertIn("rendering on the CPU?", log)
        self.assertIn("the GPU works again (88 %)", log)
        self.assertFalse(os.path.exists(gr.owner_path()))

    def test_busy_gpu_no_warning(self):
        os.environ.update({"FILM_GPU_FAKE_UTIL": "60", "FILM_GPU_IDLE_WARN": "0.2"})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with gr.gpu_lock("busy job"):
                time.sleep(0.8)
                self.assertEqual(set(gr.read_owner()), {"label", "pid", "since"})
        self.assertNotIn("WARNING", err.getvalue())

    def test_off_and_no_nvidia_smi(self):
        os.environ["FILM_GPU_IDLE_WARN"] = "0"
        w = gr.IdleWatch(gr.owner_path(), "x").start()
        self.assertIsNone(w.thread, "FILM_GPU_IDLE_WARN=0: no watch")
        w.close()
        os.environ["FILM_GPU_IDLE_WARN"] = "0.2"
        with mock.patch.object(gr, "gpu_util", lambda: None):
            w = gr.IdleWatch(gr.owner_path(), "x").start()
            w.thread.join(timeout=5)
            self.assertFalse(w.thread.is_alive(), "no utilisation reading: the watch ends at once")
            w.close()

    def test_gpu_run_cli_logs_the_warning(self):
        env = self.child_env(FILM_GPU_FAKE_UTIL="1", FILM_GPU_IDLE_WARN="0.3")
        r = self.cli("--label", "cpu render", "--", sys.executable, "-c", "import time; time.sleep(1.5)", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("gpu: WARNING the GPU is idle (1 % < 5 %)", r.stderr)
        self.assertIn("'cpu render' holds it", r.stderr)


@unittest.skipUnless(bl.find()[0], "Blender not found")
class TestRealBlender(helpers.TmpDirCase, unittest.TestCase):
    """The real Blender's no-GPU path (FILM_BLENDER_FAKE_NO_GPU=1): scene.py exits 4 before building anything and
    blender.py exits 2 with nothing rendered. Takes the GPU lock for a moment (Windows lab PC)."""

    def test_no_gpu_exit_through_blender_py(self):
        sp = self.tmp / "s.json"
        sp.write_text(json.dumps(tbr.SHOT), encoding="utf-8")
        env = dict(os.environ, FILM_BLENDER_FAKE_NO_GPU="1", FILM_GPU_WAIT="3600")
        r = subprocess.run([sys.executable, str(BL / "blender.py"), "render", str(sp), "--out", str(self.tmp / "r"),
                            "--engine", "cycles"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, timeout=600)
        self.assertEqual(r.returncode, 2, r.stdout[-2000:] + r.stderr[-2000:])
        self.assertIn("Blender found no GPU", r.stdout + r.stderr)
        self.assertNotIn("scene built", r.stdout)
        self.assertFalse((self.tmp / "r" / "beauty").exists())


if __name__ == "__main__":
    unittest.main()
