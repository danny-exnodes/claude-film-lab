"""#91 / #100: comfy.py run against a fake ComfyUI that dies mid-job (server-down detection, ledger reason, log tail,
job file, --resume), the H3 estimate and the automatic --timeout, `start` refusing a cross restart, `free` taking the
GPU lock, the events journal. Nothing reaches a real server, a GPU or the network."""
import io, json, os, re, socket, subprocess, sys, threading, time, unittest
from pathlib import Path
from unittest import mock

import test_comfy
from helpers import REPO
from test_comfy import ComfyCase, FakeComfy, I2V, QWEN

comfy = test_comfy.comfy
ark = comfy.ark


def die_after(f, polls=2):
    """Stop the fake server (its port then refuses) once /history was polled `polls` times."""
    def watch():
        deadline = time.monotonic() + 30
        while sum(f.polls.values()) < polls and time.monotonic() < deadline:
            time.sleep(0.005)
        f.stop()
    t = threading.Thread(target=watch, daemon=True)
    t.start()
    return t


def norm_graph(graph):
    """The graph with the per-run upload names replaced (what the plan sha covers)."""
    return json.loads(re.sub(r'"film-lab_[0-9a-f]{12}_(\w+)(\.\w+)?"', r'"<\1>"', json.dumps(graph, sort_keys=True)))


class JobCase(ComfyCase):
    def setUp(self):
        super().setUp()
        self.work = self.tmp / "comfy-work"                  # = FILM_COMFY_WORK (ComfyCase): server.json, events
        self.work.mkdir(parents=True, exist_ok=True)
        p = mock.patch.object(comfy, "gpu_health_events", lambda since: [])     # never the host's event log
        p.start()
        self.addCleanup(p.stop)

    def oom_log(self):
        log = self.work / "server-2026-11-27.log"
        log.write_text("Prompt executed in 12.0 seconds\nloading MiniMax H3...\n"
                       "torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB\n", encoding="utf-8")
        return log

    def job(self, out=None):
        return Path((out or self.out) + ".job.json")

    def events(self):
        p = self.work / "events.jsonl"
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def holder(self, label):
        """Another process holding the GPU lock under `label` (released at cleanup)."""
        hold = ("import sys, time; sys.path.insert(0, sys.argv[1]); import gpu_run\n"
                f"with gpu_run.gpu_lock({label!r}):\n"
                "    print('held', flush=True); time.sleep(30)\n")
        env = {k: v for k, v in os.environ.items() if k != "FILM_GPU_HELD"}
        p = subprocess.Popen([sys.executable, "-c", hold, str(REPO / "tools")], stdout=subprocess.PIPE, text=True,
                             env=env)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        self.assertEqual(p.stdout.readline().strip(), "held")
        return p


class TestEstimateAndTimeout(JobCase):
    def test_h3_estimate_anchors(self):
        """#231: every anchor is a measurement of docs/knowledge/benchmarks-v1.md."""
        self.assertEqual(comfy.H3_ANCHORS, {"768p": [(124, 713.0), (192, 1601.5)], "480p": [(124, 235.0), (192, 420.0)]})
        bench = (REPO / "docs" / "knowledge" / "benchmarks-v1.md").read_text(encoding="utf-8")
        self.assertIn("1601,5 s GPU", bench)                                   # 768p 192 frames, 2026-11-29
        self.assertIn("420 GPU s", bench)                                      # 480p 8 s, 2026-11-27
        self.assertEqual(comfy.h3_estimate("768p", 124, 20), 713.0)
        self.assertEqual(comfy.h3_estimate("768p", 192, 20), 1601.5)           # was the 2700 s placeholder
        self.assertEqual(comfy.h3_estimate("480p", 124, 20), 235.0)
        self.assertEqual(comfy.h3_estimate("480p", 192, 20), 420.0)
        self.assertEqual(comfy.h3_estimate("768p", 124, 10), 356.5)            # linear in the steps
        mid = comfy.h3_estimate("768p", 158, 20)
        self.assertTrue(713 < mid < 1601.5, mid)
        self.assertTrue(235 < comfy.h3_estimate("480p", 158, 20) < 420)
        self.assertLess(comfy.h3_estimate("768p", 73, 20), 713)                # extrapolated down
        self.assertGreater(comfy.h3_estimate("768p", 362, 20), 1601.5 * 3)     # the model's longest clip, 768p slope
        self.assertGreater(comfy.h3_estimate("480p", 362, 20), 420 * 3)        # 480p beyond its anchors: 768p's slope

    def test_auto_timeout_for_768p_8s_and_an_explicit_timeout_wins(self):
        code, out, err = self.run_clip(I2V, "--seconds", "8", "--res", "768p", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("192 frames", out)
        m = re.search(r"timeout: auto (\d+) s", out)
        self.assertTrue(m, out)
        self.assertEqual(int(m.group(1)), 4804)                                # 3 x 1601.5 s (measured), was 8100
        code, out, err = self.run_clip(I2V, "--seconds", "8", "--timeout", "600", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertNotIn("timeout: auto", out)
        code, out, _ = self.run_still("--dry-run")
        self.assertIn("timeout: auto 2400 s", out)                             # the floor

    def test_the_estimate_reaches_the_gpu_owner_file(self):
        f = self.server()
        seen = []
        real = comfy.gpu_run.gpu_lock

        def spy(label, wait=None, **kw):
            seen.append((label, kw.get("eta")))
            return real(label, wait, **kw)
        with mock.patch.object(comfy.gpu_run, "gpu_lock", spy):
            code, out, err = self.run_clip(I2V, "--seconds", "8")
        self.assertEqual(code, 0, err)
        self.assertEqual(seen[0][0], "film-animator: comfy run h3-i2v")       # the label format is unchanged
        self.assertEqual(seen[0][1], 1601.5)                                  # #231: the measured 768p 8 s
        self.assertIn("long job (~27 min): the GPU is held for the whole run", out)

    def test_main_keeps_a_numeric_timeout_for_every_workflow(self):
        seen = {}
        with mock.patch.object(comfy, "run", lambda a: seen.setdefault("t", (a.timeout, a.timeout_explicit)) and 0):
            self.run_comfy("run", "any-module-workflow", "--out", str(self.tmp / "x.glb"), "--no-ledger")
        self.assertEqual(seen["t"], (comfy.TIMEOUT_FLOOR, False))


class TestServerDown(JobCase):
    def test_server_dies_mid_job(self):
        f = self.server()
        f.mode = "never"
        log = self.oom_log()
        die_after(f)
        code, out, err = self.run_clip()
        self.assertEqual(code, 1, err)
        rows = self.rows()
        self.assertEqual([r["status"] for r in rows], ["pending", "failed"])
        note = rows[-1]["note"]
        self.assertIn("reason=server-down", note)
        self.assertRegex(rows[-1]["usage"], r"^gpu_s=[\d.]+$")
        self.assertIn("log: torch.OutOfMemoryError: CUDA out of memory", note)
        resume = f"python tools/comfy/comfy.py run --resume {self.out}.job.json"
        self.assertIn(f"resume: {resume}", note)
        self.assertIn(f"resume: {resume}", err)
        self.assertIn(f"last 30 lines of {log}", err)
        self.assertIn("CUDA out of memory", err)
        job = json.loads(self.job().read_text(encoding="utf-8"))
        self.assertEqual((job["status"], job["reason"], job["seed"]), ("failed", "server-down", 7))
        self.assertGreaterEqual(job["gpu_s"], 0)
        self.assertEqual(job["argv"][-2:], ["--seed", "7"])
        self.assertNotIn("--dry-run", job["argv"])
        self.assertEqual(job["inputs"], {self.start: comfy.sha256_file(self.start)})
        self.assertEqual(job["prompt_id"], f.prompts[0]["prompt_id"])
        self.assertEqual(job["req"], rows[0]["note"].split("req=")[1].split(";")[0])
        self.assertFalse(os.path.exists(self.out))
        ev = [e["cmd"] for e in self.events()]
        self.assertEqual(ev, ["run-start", "run-end"])
        self.assertEqual(self.events()[-1]["reason"], "server-down")

    def test_unresponsive_and_restarted_categories(self):
        """Classification alone: the port open but silent; a server.json written by another start during the job."""
        with mock.patch.object(comfy, "system_stats", lambda: None), mock.patch.object(comfy, "port_open",
                                                                                         lambda timeout=2.0: True):
            cat, note = comfy.lost_server("p1", comfy.ComfyError("timed out"), time.monotonic())
        self.assertEqual(cat, "server-unresponsive")
        srv0 = {"pid": 11, "started": "2026-11-27T03:00:00Z"}
        (self.work / "server.json").write_text(json.dumps({"pid": 12, "started": "2026-11-27T03:49:50Z",
                                                           "by": "film-3d-artist"}))
        with open(self.work / "events.jsonl", "a", encoding="utf-8") as f:    # another agent's start, mid-job
            f.write(json.dumps({"t": ark.utc_now(), "cmd": "start", "agent": "film-3d-artist", "pid": 4242}) + "\n")
        with mock.patch.object(comfy, "system_stats", lambda: {"system": {}}), \
                mock.patch.object(comfy.sys, "stderr", io.StringIO()):
            cat, note = comfy.lost_server("p1", None, time.monotonic() - 5, None, srv0)
        self.assertEqual(cat, "server-restarted")
        self.assertIn("events: start by film-3d-artist", note)
        with mock.patch.object(comfy, "gpu_health_events",
                               lambda since: [{"kind": "reset", "code": 141, "time": "2026-11-27T10:49:02"}]), \
                mock.patch.object(comfy, "system_stats", lambda: None), \
                mock.patch.object(comfy, "port_open", lambda timeout=2.0: False):
            cat, note = comfy.lost_server("p1", comfy.ComfyError("refused"), time.monotonic())
        self.assertEqual(cat, "server-down")
        self.assertIn("reason=server-down (GPU reset 141 at 10:49)", note)

    def test_image_workflow_server_down(self):
        f = self.server()
        f.mode, f.ws = "never", False
        die_after(f)
        code, _, err = self.run_still()
        self.assertEqual(code, 1, err)
        self.assertIn("reason=server-down", self.rows()[-1]["note"])
        self.assertEqual(json.loads(self.job(self.png).read_text())["status"], "failed")

    def test_prompt_lost_by_a_restarted_server(self):
        """The server answers but forgot our prompt (not queued, not running, no history): lost after LOST_PROMPT."""
        f = self.server()
        f.mode, f.queue_gone_after = "never", 1
        with mock.patch.object(comfy, "LOST_PROMPT", 0.05):
            code, _, err = self.run_clip()
        self.assertEqual(code, 1, err)
        self.assertIn("reason=prompt-lost", self.rows()[-1]["note"])
        self.assertIn("is no longer known to ComfyUI", err)

    def test_success_removes_the_job_file(self):
        self.server()
        code, _, err = self.run_clip()
        self.assertEqual(code, 0, err)
        self.assertFalse(self.job().exists())
        self.assertTrue(os.path.exists(self.out + ".json"))
        self.assertEqual([e["cmd"] for e in self.events()], ["run-start", "run-end"])
        self.assertEqual(self.events()[-1]["status"], "done")


class TestModuleInterface(JobCase):
    """scene3d/creature3d modules get comfy.py as `c` (_Helpers) and call these by name."""

    def args(self, **kw):
        import argparse
        d = dict(workflow="moge", out=str(self.tmp / "geo" / "x_v01.npz"), ledger=None, timeout=2400.0,
                 timeout_explicit=False, run_argv=["moge", "--out", "x"], resume_job=None, resume_of=None)
        d.update(kw)
        return argparse.Namespace(**d)

    def test_queue_and_wait_through_the_helpers(self):
        f = self.server()
        c = comfy._Helpers()
        for name in ("queue_and_wait", "job_done", "auto_timeout", "h3_estimate", "resume_tag", "resume_check"):
            self.assertTrue(callable(getattr(c, name)), name)
        a = self.args()
        os.makedirs(os.path.dirname(a.out))
        self.assertEqual(c.auto_timeout(a, 1000), 3000.0)
        self.assertEqual(a.timeout, 3000.0)
        calls = []
        got = c.queue_and_wait(a, {"1": {"class_type": "SaveImage", "inputs": {}}}, pid="p-mod", client_id="cid",
                               rid="r" * 32, final=lambda *x, **k: calls.append((x, k)), est=10,
                               job={"seed": 3, "inputs": {}, "plan_sha256": "ab" * 32})
        self.assertIsNotNone(got)
        entry, wall = got
        self.assertEqual(entry["status"]["status_str"], "success")
        self.assertEqual(calls, [], "final() is the caller's on success")
        job = json.loads(Path(a.out + ".job.json").read_text())
        self.assertEqual((job["workflow"], job["status"], job["argv"][-2:]), ("moge", "running", ["--seed", "3"]))
        c.job_done(a)
        self.assertFalse(Path(a.out + ".job.json").exists())
        f.mode = "error"
        got = c.queue_and_wait(a, {"1": {"class_type": "SaveImage", "inputs": {}}}, pid="p-err", client_id="cid",
                               rid="r" * 32, final=lambda *x, **k: calls.append((x, k)), est=10,
                               job={"seed": 3, "inputs": {}, "plan_sha256": "ab" * 32})
        self.assertIsNone(got)
        (status, note, usage), kw = calls[-1]
        self.assertEqual((status, kw["cat"]), ("failed", "execution error"))
        self.assertIn("resume: python tools/comfy/comfy.py run --resume", note)
        self.assertEqual(json.loads(Path(a.out + ".job.json").read_text())["status"], "failed")

    def test_mesh_workflow_server_down(self):
        import test_comfy_mesh
        case = test_comfy_mesh.MeshCase("run")                 # its fixtures (white concept, GLB fake) in this tmp
        case.tmp, case.ledger = self.tmp, self.ledger
        case.concept = case.subject("concept.png")
        case.glb = str(self.tmp / "characters" / "ho-giao" / "ho-giao_raw_v01.glb")
        f = case.server()
        self.addCleanup(f.stop)
        f.mode = "never"
        die_after(f)
        code, _, err = case.run_mesh()
        self.assertEqual(code, 1, err)
        self.assertIn("reason=server-down", self.rows()[-1]["note"])
        self.assertIn("octree=", self.rows()[-1]["note"])
        self.assertEqual(json.loads(Path(case.glb + ".job.json").read_text())["status"], "failed")


class TestResume(JobCase):
    def fail_once(self):
        f = self.server()
        f.mode = "never"
        die_after(f)
        code, _, err = self.run_clip()
        self.assertEqual(code, 1, err)
        return f, json.loads(self.job().read_text(encoding="utf-8"))

    def test_resume_sends_the_same_graph_and_seed(self):
        dead, job = self.fail_once()
        first = norm_graph(dead.prompts[0]["prompt"])
        live = self.server()
        code, out, err = self.run_comfy("run", "--resume", str(self.job()))
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"resuming {self.job()}", out)
        self.assertEqual(norm_graph(live.prompts[0]["prompt"]), first)
        rows = self.rows()
        self.assertEqual([r["status"] for r in rows], ["pending", "failed", "pending", "ok"])
        self.assertIn(f"resume-of={job['req']}", rows[2]["note"])
        self.assertIn(f"resume-of={job['req']}", rows[3]["note"])
        self.assertFalse(self.job().exists(), "removed once the clip is saved")
        self.assertEqual(json.loads(Path(self.out + ".json").read_text())["seed"], 7)

    def test_resume_by_output_path_dry_run_and_allowed_flags(self):
        self.fail_once()
        self.server()
        code, out, err = self.run_comfy("run", "--resume", self.out, "--dry-run", "--timeout", "99")
        self.assertEqual(code, 0, err)
        self.assertIn("dry-run: nothing uploaded or queued", out)
        self.assertNotIn("timeout: auto", out)
        self.assertTrue(self.job().exists())
        code, _, err = self.run_comfy("run", "--resume", self.out, "--seed", "8")
        self.assertEqual(code, 2)
        self.assertIn("only --dry-run, --review and --timeout may be added", err)

    def test_resume_refusals(self):
        self.fail_once()
        self.server()
        Path(self.start).write_bytes(Path(self.start).read_bytes() + b"x")      # the start frame changed
        code, _, err = self.run_comfy("run", "--resume", str(self.job()))
        self.assertEqual(code, 2, err)
        self.assertIn("changed since the job", err)
        self.assertEqual(len(self.rows()), 2, "nothing sent, no ledger row")
        code, _, err = self.run_comfy("run", "--resume", str(self.tmp / "nothing.mp4"))
        self.assertEqual(code, 2)
        self.assertIn("no readable job file", err)

    def test_resume_refuses_a_changed_plan_and_a_live_run(self):
        _, job = self.fail_once()
        job["plan_sha256"] = "0" * 64
        self.job().write_text(json.dumps(job))
        self.server()
        code, _, err = self.run_comfy("run", "--resume", str(self.job()))
        self.assertEqual(code, 2, err)
        self.assertIn("the graph differs from the recorded job", err)
        job.update(status="running", run_pid=os.getppid())                    # its run still alive
        self.job().write_text(json.dumps(job))
        code, _, err = self.run_comfy("run", "--resume", str(self.job()))
        self.assertEqual(code, 2)
        self.assertIn("is still running", err)
        job["run_pid"] = 2 ** 22 + 12345                                     # a dead run counts as failed
        job["plan_sha256"] = None
        self.job().write_text(json.dumps(job))
        code, _, err = self.run_comfy("run", "--resume", str(self.job()), "--dry-run")
        self.assertEqual(code, 0, err)


class TestStartAndFree(JobCase):
    def desktop(self):
        return test_comfy.TestOtherCommands.desktop(self, models=False)

    def test_start_refuses_while_a_comfy_run_holds_the_gpu(self):
        self.holder("film-animator: comfy run h3-i2v")
        code, _, err = self.run_comfy("start", "--dry-run")
        self.assertEqual(code, 2, err)
        self.assertIn("comfy run h3-i2v", err)
        self.assertIn("may be waiting for its server", err)
        self.assertIn("ComfyUI tắt giữa job", err)

    def test_start_allowed_while_a_blender_job_holds_the_gpu(self):
        self.desktop()
        self.holder("blender render s21")
        code, out, err = self.run_comfy("start", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("log: " + str(self.work / "server-"), out)

    def test_start_refuses_a_silent_port_and_a_live_server_json(self):
        with socket.socket() as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(5)                                    # accepts connections, never answers HTTP
            os.environ["FILM_COMFY_URL"] = f"http://127.0.0.1:{srv.getsockname()[1]}"
            with mock.patch.object(comfy, "system_stats", lambda: None):
                code, _, err = self.run_comfy("start", "--dry-run")
        self.assertEqual(code, 2, err)
        self.assertIn("busy (a long job) or hung, not down", err)
        os.environ["FILM_COMFY_URL"] = "http://127.0.0.1:9"
        (self.work / "server.json").write_text(json.dumps({"pid": os.getpid(), "started": "2026-11-27T03:00:00Z",
                                                           "by": "film-animator"}))
        code, _, err = self.run_comfy("start", "--dry-run")
        self.assertEqual(code, 2, err)
        self.assertIn(f"names ComfyUI pid {os.getpid()}", err)
        (self.work / "server.json").write_text(json.dumps({"pid": 2 ** 22 + 12345}))     # gone: start goes on
        self.desktop()
        self.assertEqual(self.run_comfy("start", "--dry-run")[0], 0)

    def test_free_refuses_while_another_job_holds_the_gpu(self):
        f = self.server()
        h = self.holder("film-3d-artist: comfy run qwen-edit")
        code, _, err = self.run_comfy("free")
        self.assertEqual(code, 2, err)
        self.assertIn("/free would unload the models under film-3d-artist: comfy run qwen-edit", err)
        self.assertEqual(f.frees, [])
        h.kill()
        h.wait()
        code, out, err = self.run_comfy("free")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(f.frees), 1)
        self.assertEqual(self.events()[-1]["cmd"], "free")


if __name__ == "__main__":
    unittest.main()
