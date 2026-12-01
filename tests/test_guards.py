"""#99/#151/#154/#162: blender.py output paths, Blender's working folder, the path guard inside Blender, the wall-clock
--timeout that kills a silent Blender with its children, and gpu_run freeing an idle ComfyUI's VRAM for a heavy job.
The real-Blender test runs on Windows only (the lab PC) and is skipped elsewhere."""
import http.server
import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers

bl = helpers.load("blender/blender.py", "film_blender_guards")
gr = helpers.load("gpu_run.py", "film_gpu_run_guards")
pg = helpers.load("blender/pathguard.py", "film_pathguard_test")

HANG = r'''
import os, subprocess, sys, time
pidfile = sys.argv[1]
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])     # inherits stdout: holds the pipe
with open(pidfile, "w") as f:
    f.write(f"{os.getpid()} {child.pid}")
print("film-blender: scene built (fake, then silent)", flush=True)
time.sleep(120)
'''


def alive(pid):
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                            # a zombie is not running
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(") ", 1)[1][:1] != "Z"
    except OSError:
        return True


class TestTimeoutWatchdog(helpers.TmpDirCase, unittest.TestCase):
    def test_silent_blender_and_its_child_are_killed_at_the_deadline(self):
        script = self.tmp / "hang.py"
        script.write_text(HANG, encoding="utf-8")
        pidfile = self.tmp / "pids"
        t0 = time.monotonic()
        with self.assertRaises(bl.TimedOut) as cm, mock.patch.object(sys, "stdout", new=io.StringIO()), \
                mock.patch.object(sys, "stderr", new=io.StringIO()):
            bl.run_blender([sys.executable, str(script), str(pidfile)], timeout=3)
        took = time.monotonic() - t0
        self.assertLess(took, 30, "the deadline does not wait for output")
        self.assertIn("did not finish in 3 s", str(cm.exception))
        parent, child = (int(x) for x in pidfile.read_text().split())
        deadline = time.monotonic() + 10
        while (alive(parent) or alive(child)) and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertFalse(alive(parent), "Blender killed")
        self.assertFalse(alive(child), "and the process it started")

    def test_no_timeout_and_a_quick_blender_are_unchanged(self):
        rc, built, tail = bl.run_blender([sys.executable, "-c", "print('film-blender: scene built x')"], timeout=30)
        self.assertEqual((rc, built), (0, True))

    def test_cli_exit_code_and_review_category(self):
        self.assertEqual(bl.failure_category(bl.TimedOut("Blender did not finish in 3 s (killed)")), "timeout")
        self.assertEqual(bl.TIMEOUT_EXIT, 124)


class TestBlenderCwdAndGuard(helpers.TmpDirCase, unittest.TestCase):
    def test_blender_runs_in_the_lab_cwd(self):
        here = self.tmp / "blcwd"
        with mock.patch.dict(os.environ, {"FILM_BLENDER_CWD": str(here)}), \
                mock.patch.object(sys, "stdout", new=io.StringIO()):
            rc, _b, tail = bl.run_blender([sys.executable, "-c", "import os; print(os.getcwd())"])
        self.assertEqual(rc, 0)
        self.assertEqual(os.path.normcase(tail[-1]), os.path.normcase(str(here)))

    def test_guard_is_injected_for_a_real_windows_blender_only(self):
        exe = r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"
        cmd = [exe, "-b", "--factory-startup", r"D:\lab\s.blend", "--python-exit-code", "1", "-P", r"D:\x.py"]
        g = bl.guarded(cmd, nt=True)
        self.assertEqual(g[:4], [exe, "-b", "-P", gr.PATHGUARD])
        self.assertTrue(os.path.isfile(gr.PATHGUARD), "tools/blender/pathguard.py exists (#151)")
        self.assertEqual(bl.guarded(cmd, nt=False), cmd)
        self.assertEqual(bl.guarded([sys.executable, "-b"], nt=True), [sys.executable, "-b"], "fakes run as given")
        with mock.patch.dict(os.environ, {"FILM_BLENDER_GUARD": "0"}):
            self.assertEqual(bl.guarded(cmd, nt=True), cmd)

    def test_guard_refusal_line_becomes_refused(self):
        code = f"print({bl.PATHGUARD_MARK + ': render output /tmp: drive-relative'!r}); import sys; sys.exit(5)"
        with self.assertRaises(bl.Refused) as cm, mock.patch.object(sys, "stdout", new=io.StringIO()):
            bl.run_blender([sys.executable, "-c", code])
        self.assertIn("path guard", str(cm.exception))

    def test_relative_out_from_outside_the_lab_is_refused(self):
        cwd = os.getcwd()
        outside = os.path.expanduser("~") if os.name == "nt" else str(self.tmp)     # outside every lab root
        os.chdir(outside)
        self.addCleanup(os.chdir, cwd)
        spec = self.tmp / "s.json"
        spec.write_text("{}", encoding="utf-8")
        for argv in (["render", str(spec), "--out", "out/pb"], ["playblast", str(spec), "--out", "out/pb"],
                     ["mesh-check", str(spec), "--json", "rel/r.json"]):
            with self.subTest(argv=argv):
                code, so, err = helpers.run_main(bl.main, argv)
                self.assertEqual(code, 2, so + err)
                self.assertIn("relative path", err)
        self.assertFalse((Path(outside) / "out" / "pb").exists())


class TestPathguardRules(unittest.TestCase):
    """The decision functions of tools/blender/pathguard.py (no bpy)."""

    def test_render_and_save_targets(self):
        env = {"SystemDrive": "C:"}
        self.assertIsNotNone(pg.refusal("/tmp\\", "render output", cwd=r"D:\lab", env=env, nt=True))
        self.assertIsNotNone(pg.refusal(r"C:\out\f_####.png", "render output", cwd=r"D:\lab", env=env, nt=True))
        self.assertIsNone(pg.refusal(r"D:\work\f_####.png", "render output", cwd=r"D:\lab", env=env, nt=True))

    def test_python_writes(self):
        env = {"SystemDrive": "C:"}
        temp = r"C:\Users\ADMIN\AppData\Local\Temp"
        self.assertIsNotNone(pg.python_write_refusal(r"C:\x.txt", [temp], cwd=r"D:\lab", env=env, nt=True))
        self.assertIsNone(pg.python_write_refusal(temp + r"\film-x\result.json", [temp], cwd=r"D:\lab", env=env,
                                                  nt=True))
        self.assertIsNone(pg.python_write_refusal(r"D:\any\x.txt", [temp], cwd=r"D:\lab", env=env, nt=True))
        self.assertIsNotNone(pg.python_write_refusal(r"\x.txt", [temp], cwd=r"D:\lab", env=env, nt=True))
        self.assertIsNone(pg.python_write_refusal(3, [temp], env=env, nt=True), "a file descriptor")


class TestResume(unittest.TestCase):
    """render <spec> --resume: journal checks, only missing/cut frames rendered again, nothing deleted."""

    @classmethod
    def setUpClass(cls):
        import test_blender
        cls.T = test_blender

    def setUp(self):
        T = self.T

        class Case(T.FakeBlenderCase):
            def runTest(self):
                pass
        self.c = Case()
        self.c.setUp()
        self.addCleanup(self.c.tearDown)
        self.c.spec_path.write_text(json.dumps(T.shot(seconds=1)), encoding="utf-8")       # 12 frames
        self.out = self.c.tmp / "r"

    def interrupt_after(self, k):
        """A full render, then the state a kill after frame k leaves: no render.json, journal up to k, frame k cut."""
        code, so, err = self.c.run_cli("render", self.c.spec_path, "--out", self.out, "--no-mp4")
        self.assertEqual(code, 0, so + err)
        j = (self.out / bl.JOURNAL).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(j), 13, "header + one line per frame")
        (self.out / bl.JOURNAL).write_text("\n".join(j[:1 + k]) + "\n" + j[1 + k][:7], encoding="utf-8")   # torn line
        (self.out / "render.json").unlink()
        for f in range(k + 1, 13):
            for p in bl.frame_files(str(self.out), f, ["depth", "mask"], ["hero", "box"]):
                os.remove(p)
        cut = self.out / "beauty" / f"{k:04d}.png"
        cut.write_bytes(cut.read_bytes()[:-12])
        (self.out / bl.CLAIM).write_text("999999999\n", encoding="utf-8")             # left by the killed job
        self.c.log.unlink()

    def test_resume_renders_the_cut_and_missing_frames_only(self):
        self.interrupt_after(6)
        kept = {f: (self.out / "beauty" / f"{f:04d}.png").read_bytes() for f in range(1, 6)}
        code, so, err = self.c.run_cli("render", self.c.spec_path, "--out", self.out, "--no-mp4", "--resume")
        self.assertEqual(code, 0, so + err)
        self.assertIn("5 frame(s) kept, 7 to render", so)
        argv = json.loads(self.c.log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(argv[argv.index("--frames") + 1], "6,7,8,9,10,11,12")
        self.assertTrue((self.out / "beauty" / "0006.png.partial").exists(), "the cut frame is set aside, not deleted")
        self.assertTrue(list(self.out.glob(bl.CLAIM + ".partial*")), "the stale claim is set aside")
        for f in range(1, 13):
            self.assertTrue(all(bl.png_complete(p) for p in bl.frame_files(str(self.out), f, ["depth", "mask"],
                                                                             ["hero", "box"])), f)
        for f, b in kept.items():
            self.assertEqual((self.out / "beauty" / f"{f:04d}.png").read_bytes(), b, "kept frames untouched")
        info = json.loads((self.out / "render.json").read_text(encoding="utf-8"))
        self.assertEqual(info["frames"], list(range(1, 13)))
        self.assertEqual(info["resumed"]["rendered"], 7)
        code, so, err = self.c.run_cli("render", self.c.spec_path, "--out", self.out, "--no-mp4", "--resume")
        self.assertEqual(code, 2)
        self.assertIn("finished", err)

    def test_resume_refusals(self):
        self.interrupt_after(4)
        code, so, err = self.c.run_cli("render", self.c.spec_path, "--out", self.out, "--no-mp4", "--resume",
                                       "--passes", "none")
        self.assertEqual(code, 2, so + err)
        self.assertIn("flags or frames differ", err)
        (self.out / bl.CLAIM).write_text(f"{os.getpid()}\n", encoding="utf-8")         # a live job holds it
        code, so, err = self.c.run_cli("render", self.c.spec_path, "--out", self.out, "--no-mp4", "--resume")
        self.assertEqual(code, 2, so + err)
        self.assertIn("still taken", err)
        os.remove(self.out / bl.CLAIM)
        self.c.spec_path.write_text(json.dumps(self.T.shot(seconds=1, seed=2)), encoding="utf-8")
        code, so, err = self.c.run_cli("render", self.c.spec_path, "--out", self.out, "--no-mp4", "--resume")
        self.assertEqual(code, 2, so + err)
        self.assertIn("spec_sha256", err)
        code, so, err = self.c.run_cli("render", self.c.spec_path, "--out", self.c.tmp / "none", "--resume")
        self.assertEqual(code, 2, so + err)
        self.assertFalse(self.c.log.exists(), "no Blender was started by a refused resume")


class TestPathsafeDisguises(unittest.TestCase):
    """REVIEW-R4 N11: \\\\?\\C:\\ and \\\\localhost\\c$ must not slip past the system-drive rule."""
    ps = helpers.load("pathsafe.py", "film_pathsafe_guards")

    def test_device_and_admin_share_paths_are_the_system_drive(self):
        env = {"SystemDrive": "C:"}
        for p in ("\\\\?\\C:\\out\\x", "\\\\.\\C:\\out\\x", "\\\\localhost\\c$\\out\\x", "\\\\127.0.0.1\\C$\\x",
                  "\\\\?\\UNC\\localhost\\c$\\x", "//localhost/c$/x"):
            with self.subTest(p=p):
                self.assertIsNotNone(self.ps.check_output(p, cwd=r"D:\lab", nt=True, env=env, roots=[r"D:\lab"]))
        self.assertIsNone(self.ps.check_output("\\\\?\\D:\\lab\\x", cwd=r"D:\lab", nt=True, env=env, roots=[r"D:\lab"]))
        self.assertIsNone(self.ps.check_output("\\\\nas\\share\\x", cwd=r"D:\lab", nt=True, env=env, roots=[r"D:\lab"]))
        self.assertEqual(self.ps.plain_nt("\\\\localhost\\c$"), "C:\\")


@unittest.skipUnless(os.name == "nt" and bl.find()[0], "needs Windows + Blender (the lab PC)")
class TestPathguardInBlender(helpers.TmpDirCase, unittest.TestCase):
    """Checklist §3 of REVIEW-R4: from C:\\Users\\<me> a background Blender with the guard writes nothing on C:."""

    def run_bl(self, code, cwd):
        script = self.tmp / "probe.py"
        script.write_text(code, encoding="utf-8")
        cmd = [bl.find()[0], "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(script)]
        return bl.guarded(cmd, nt=True), cwd

    def test_writes_on_c_are_stopped(self):
        home = os.path.expanduser("~")
        target = Path(os.environ.get("SystemDrive", "C:") + "\\") / f"film_guard_test_{os.getpid()}.txt"
        code = (f"import bpy\n"
                f"try:\n    open({str(target)!r}, 'w').write('x'); print('PROBE wrote')\n"
                f"except PermissionError as e:\n    print('PROBE blocked', e)\n"
                f"print('PROBE cwd', __import__('os').getcwd())\n"
                f"bpy.context.scene.render.engine = 'BLENDER_WORKBENCH'\n"
                f"bpy.context.scene.render.resolution_x = bpy.context.scene.render.resolution_y = 16\n"
                f"bpy.ops.render.render(write_still=True)\nprint('PROBE rendered')\n")
        cmd, _ = self.run_bl(code, home)
        r = subprocess.run(cmd, cwd=home, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=300)
        out = r.stdout + r.stderr
        self.assertIn("PROBE blocked", out)
        self.assertFalse(target.exists())
        self.assertNotIn("could not be opened", out)
        self.assertIn(pg.MARK, out, "the default /tmp/ render output is refused")
        self.assertNotIn("PROBE rendered", out)
        self.assertEqual(r.returncode, pg.EXIT)
        cwd_line = next(l for l in out.splitlines() if l.startswith("PROBE cwd"))
        self.assertFalse(cwd_line.split(" ", 2)[2].upper().startswith(os.environ.get("SystemDrive", "C:").upper()))


class _Comfy(http.server.BaseHTTPRequestHandler):
    busy = False
    freed = []

    def do_GET(self):
        body = json.dumps({"queue_running": [["x"]] if self.busy else [], "queue_pending": []}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        type(self).freed.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


class TestReclaimVram(helpers.TmpDirCase, unittest.TestCase):
    """#162: a heavy job that gets the GPU frees an idle ComfyUI's models (POST /free), logs it, warns when short."""

    def setUp(self):
        super().setUp()
        _Comfy.busy, _Comfy.freed = False, []
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Comfy)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.env = mock.patch.dict(os.environ, {"FILM_COMFY_URL": f"http://127.0.0.1:{self.srv.server_port}",
                                                "FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock"),
                                                "FILM_GPU_RECLAIM": "1", "FILM_GPU_IDLE_WARN": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        for k in ("FILM_GPU_HELD", "FILM_GPU_QUEUE", "FILM_GPU_LIGHT"):
            os.environ.pop(k, None)
        (self.tmp / "gpu").mkdir()

    def smi(self, *frees):
        seq = list(frees)
        return lambda: ((seq.pop(0) if len(seq) > 1 else seq[0]), 16.0, 50.0)

    def test_idle_comfy_is_freed_and_logged(self):
        said = []
        rec = gr.reclaim_vram("blender bench", query=self.smi(1.6, 1.6, 12.0), wait=5, say=said.append)
        self.assertEqual(rec["action"], "free")
        self.assertEqual(rec["comfy"], "idle")
        self.assertEqual(_Comfy.freed, [("/free", {"unload_models": True, "free_memory": True})])
        self.assertEqual(rec["free_after_gb"], 12.0)
        self.assertTrue(any("POST /free" in m for m in said), said)
        self.assertFalse(any("WARNING" in m for m in said))
        log = (self.tmp / "gpu" / "vram.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(log[-1])["action"], "free")

    def test_busy_comfy_is_left_alone_and_warned(self):
        _Comfy.busy = True
        said = []
        rec = gr.reclaim_vram("blender bench", query=self.smi(1.6), wait=0, say=said.append)
        self.assertEqual((rec["comfy"], rec["action"]), ("busy", "none"))
        self.assertEqual(_Comfy.freed, [])
        self.assertTrue(any("WARNING" in m and "outside the GPU lock" in m for m in said), said)

    def test_enough_vram_or_no_smi_does_nothing(self):
        self.assertIsNone(gr.reclaim_vram("x", query=self.smi(12.0)))
        self.assertIsNone(gr.reclaim_vram("x", query=lambda: None))
        self.assertEqual(_Comfy.freed, [])

    def test_remote_comfy_url_is_never_contacted(self):
        self.assertIsNone(gr.comfy_url({"FILM_COMFY_URL": "http://10.0.0.5:8188"}))
        self.assertEqual(gr.comfy_url({}), gr.COMFY_URL)

    def test_gpu_lock_heavy_reclaims_light_and_comfy_jobs_do_not(self):
        with mock.patch.object(gr, "gpu_query", self.smi(1.0)), mock.patch.object(gr, "RECLAIM_WAIT", 0.1), \
                mock.patch.object(sys, "stderr", new=io.StringIO()):
            with gr.gpu_lock("blender render s1", quiet=True):
                pass
            self.assertEqual(len(_Comfy.freed), 1, "heavy job: /free")
            with gr.gpu_lock("comfy run h3-i2v", quiet=True):
                pass
            with gr.gpu_lock("agent: comfy run qwen-edit", quiet=True):
                pass
            with gr.gpu_lock("clip", quiet=True, light=True, vram=4):
                pass
            with gr.gpu_lock("blender render s2", quiet=True, reclaim=False):
                pass
            self.assertEqual(len(_Comfy.freed), 1, "comfy's own, light and reclaim=False jobs leave ComfyUI alone")
            with mock.patch.dict(os.environ, {"FILM_GPU_RECLAIM": "0"}):
                with gr.gpu_lock("blender render s3", quiet=True):
                    pass
            self.assertEqual(len(_Comfy.freed), 1)


if __name__ == "__main__":
    unittest.main()
