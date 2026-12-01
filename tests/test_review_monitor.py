"""tools/review/monitor.py and the machine/ComfyUI side of tools/review/server.py: the tqdm log parser, the /proc
readers, the allow list of job names (nothing but labels may reach the public page), offline behaviour, metrics/comfy
validation, the 10 min ring + 24 h downsampled history, the SSE throttle, the API, and the web app's route guard.
Standard library only; servers on 127.0.0.1 port 0; no Docker, no GPU, no ComfyUI."""
import http.client, json, os, shutil, socket, subprocess, sys, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import helpers
from helpers import REPO, TmpDirCase, load, run_main

sys.path.insert(0, str(REPO / "tools" / "review"))
monitor = load("review/monitor.py", "film_review_monitor")
server = load("review/server.py", "film_review_server_m")
review = load("review/review.py", "film_review_cli_m")

BAR = "\u2588" * 3 + "\u258c"
H3_LINES = [f"{round(100 * i / 20):3d}%|{BAR}      | {i}/20 [{i * 34 // 60:02d}:{i * 34 % 60:02d}<{(20 - i) * 34 // 60:02d}:"
            f"{(20 - i) * 34 % 60:02d}, 34.10s/it]" for i in range(1, 21)]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ------------------------------------------------------------------ tqdm parser
class TestTqdmParser(unittest.TestCase):
    def test_lines(self):
        p = monitor.parse_tqdm("  5%|\u258c         | 1/20 [00:37<11:48, 37.30s/it]")
        self.assertEqual((p["step"], p["total"], p["pct"], p["elapsed"], p["eta"], p["s_per_step"]),
                         (1, 20, 5.0, 37.0, 708.0, 37.3))
        p = monitor.parse_tqdm("100%|\u2588\u2588\u2588\u2588\u2588\u2588\u2588\u2588\u2588\u2588| 20/20 [11:03<00:00, 33.20s/it]")
        self.assertEqual((p["step"], p["pct"], p["elapsed"], p["eta"]), (20, 100.0, 663.0, 0.0))
        p = monitor.parse_tqdm(" 50%|#####     | 4/8 [00:02<00:02,  2.00it/s]")          # it/s -> s/step
        self.assertEqual(p["s_per_step"], 0.5)
        p = monitor.parse_tqdm("  0%|          | 0/20 [00:00<?, ?it/s]")
        self.assertEqual((p["step"], p["eta"], p["s_per_step"]), (0, None, None))
        p = monitor.parse_tqdm(" 10%|#         | 2/20 [1:02:03<?, 5.00s/it]")
        self.assertEqual((p["elapsed"], p["eta"]), (3723.0, 90.0))                  # eta from the rate when '?'

    def test_malformed(self):
        for line in ("", "got prompt", "  5%|\u258c   | 1/20 [00:37<11:4", "| 3/2 [00:01<00:00, 1.0s/it]",
                     " 5%|x| 21/20 [00:01<00:00, 1.00s/it]", " 5%|x| 1/0 [00:01<00:00, 1.00s/it]",
                     "Loading 1/20 models", "  5%|x| a/20 [00:01<00:00, 1.00s/it]"):
            self.assertIsNone(monitor.parse_tqdm(line), line)
        self.assertIsNone(monitor.hms("?"))
        self.assertEqual(monitor.hms("00:11:52"), 712.0)


class TestComfyLog(unittest.TestCase):
    def test_carriage_returns_and_partial_lines(self):
        log = monitor.ComfyLog()
        text = "got prompt\n" + "".join("\r" + x for x in H3_LINES[:5])
        # split mid-line: the newest update arrives in pieces and has no line end yet (tqdm writes '\r' first)
        log.feed(text[:-9], 100.0)
        cur = log.current(100.0)
        self.assertEqual((cur["step"], cur["total"]), (4, 20))                    # the cut 5th line is not used yet
        log.feed(text[-9:], 102.0)
        cur = log.current(102.0)
        self.assertEqual((cur["step"], cur["pct"], cur["s_per_step"], cur["bar"]), (5, 25.0, 34.1, 1))
        self.assertAlmostEqual(cur["eta"], 15 * 34 // 60 * 60 + 15 * 34 % 60)
        self.assertGreaterEqual(cur["job_elapsed"], cur["elapsed"])             # started = first seen - tqdm elapsed
        self.assertEqual(list(log.history), [])

    def test_job_finishes_with_100_percent_and_both_executed_formats(self):
        log = monitor.ComfyLog()
        log.feed("".join("\r" + x for x in H3_LINES) + "\r" + H3_LINES[-1] + "\n", 10.0)   # tqdm repeats 100 %
        self.assertEqual(log.current(10.0)["step"], 20)
        self.assertEqual(len(log.job["bars"]), 1, "the repeated 100 % line is the same bar")
        log.feed("\x1b[32m[INFO]\x1b[0m \x1b[32mPrompt executed in 00:11:52\x1b[0m\n", 11.0)
        self.assertIsNone(log.current(11.0))
        h = log.history[-1]
        self.assertEqual((h["duration"], h["steps"], h["s_per_step"], h["bars"], h["status"], h["t"]),
                         (712.0, 20, 34.1, 1, "ok", 11.0))
        log.feed("[INFO] Prompt executed in 138.35 seconds\n", 12.0)            # no bars (all cached): still a job
        self.assertEqual((log.history[-1]["duration"], log.history[-1]["steps"]), (138.3, None))

    def test_several_bars_one_job_and_history_cap(self):
        log = monitor.ComfyLog()
        a = [f"{p}%|x| {i}/8 [00:{i * 7:02d}<00:{(8 - i) * 7:02d}, 6.90s/it]" for i, p in ((1, 12), (4, 50), (8, 100))]
        b = [f"{p}%|x| {i}/3 [00:{i * 30:02d}<00:00, 38.20s/it]" for i, p in ((1, 33), (3, 100))]
        log.feed("\r".join([""] + a + b) + "\r", 5.0)
        self.assertEqual(log.current(5.0)["bar"], 2)
        log.feed("\nPrompt executed in 325.20 seconds\n", 6.0)
        h = log.history[-1]
        self.assertEqual((h["bars"], h["steps"], h["s_per_step"]), (2, 3, 38.2))   # the longest bar is the main one
        for i in range(12):
            log.feed(f"Prompt executed in {i}.5 seconds\n", 7.0 + i)
        self.assertEqual(len(log.history), 10)
        self.assertEqual(log.history[-1]["duration"], 11.5)

    def test_failure_interrupt_backlog_and_expiry(self):
        log = monitor.ComfyLog()
        log.feed("\r" + H3_LINES[0] + "\n!!! Exception during processing !!! CUDA out of memory\n"
                 "Prompt executed in 40.00 seconds\n", 1.0, backlog=True)
        self.assertEqual((log.history[-1]["status"], log.history[-1]["t"]), ("failed", None))  # old log: no time
        log.feed("\r" + H3_LINES[0] + "\nProcessing interrupted\nPrompt executed in 3.00 seconds\n", 2.0)
        self.assertEqual(log.history[-1]["status"], "interrupted")
        log.feed("\r" + H3_LINES[2] + "\n", 100.0)
        log.expire(150.0, active=False)
        self.assertIsNotNone(log.job, "not stale yet")
        log.expire(150.0 + monitor.STALE_JOB, active=True)
        self.assertIsNotNone(log.job, "a running prompt keeps it")
        log.expire(161.0 + monitor.STALE_JOB, active=False)
        self.assertIsNone(log.job)


class TestLogTail(TmpDirCase, unittest.TestCase):
    def test_growth_truncation_missing_and_split_utf8(self):
        path = self.tmp / "server.log"
        tail = monitor.LogTail(str(path), backlog=8)
        self.assertIsNone(tail.read())
        path.write_bytes(b"0123456789abcdef")
        self.assertEqual(tail.read(), "89abcdef")                               # only the backlog of an old file
        self.assertEqual(tail.read(), "")
        bar = "\u2588".encode("utf-8")
        with open(path, "ab") as f:
            f.write(b"x" + bar[:2])
        self.assertEqual(tail.read(), "x")                                     # half a character waits
        with open(path, "ab") as f:
            f.write(bar[2:] + b"y")
        self.assertEqual(tail.read(), "\u2588y")
        path.write_bytes(b"new")                                                # rotated: read from the start
        self.assertEqual(tail.read(), "new")
        path.unlink()
        self.assertIsNone(tail.read())


# ------------------------------------------------------------------ readers
class TestReaders(TmpDirCase, unittest.TestCase):
    def fake_proc(self):
        proc = self.tmp / "proc"
        proc.mkdir()
        (proc / "stat").write_text("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 2 3 4\n", encoding="ascii")
        (proc / "meminfo").write_text("MemTotal:       16000000 kB\nMemFree:  1000000 kB\n"
                                      "MemAvailable:    4000000 kB\n", encoding="ascii")
        procs = {101: ("blender", b"/opt/blender/blender\0-b\0/home/alice/secret-film/shot.blend\0"),
                 102: ("python3", b"python3\0/home/alice/ComfyUI/main.py\0--listen\0"),
                 103: ("python3", b"python3\0/home/alice/private/train.py\0--token=abc\0"),
                 104: ("bash", b"bash\0")}
        for pid, (comm, cmd) in procs.items():
            (proc / str(pid)).mkdir()
            (proc / str(pid) / "comm").write_text(comm + "\n", encoding="utf-8")
            (proc / str(pid) / "cmdline").write_bytes(cmd)
        (proc / "self").mkdir()
        return proc

    def test_proc_readers(self):
        proc = self.fake_proc()
        self.assertEqual(monitor.proc_cpu_times(str(proc)), (800, 1000))
        self.assertEqual(monitor.proc_meminfo(str(proc)), (12000000 * 1024, 16000000 * 1024))
        (proc / "meminfo").write_text("MemTotal: 1000 kB\nMemFree: 100 kB\nBuffers: 50 kB\nCached: 50 kB\n")
        self.assertEqual(monitor.proc_meminfo(str(proc)), (800 * 1024, 1000 * 1024))   # no MemAvailable
        self.assertIsNone(monitor.proc_cpu_times(str(self.tmp / "none")))
        self.assertIsNone(monitor.proc_meminfo(str(self.tmp / "none")))
        self.assertEqual(monitor.cpu_percent((800, 1000), (850, 1100)), 50.0)
        self.assertIsNone(monitor.cpu_percent(None, (1, 2)))
        self.assertIsNone(monitor.cpu_percent((5, 10), (5, 10)))

    def test_proc_processes_only_labels_leave(self):
        plist, comfy = monitor.proc_processes(str(self.fake_proc()))
        self.assertEqual(comfy, {102})
        jobs = monitor.heavy_jobs(plist, comfy)
        self.assertEqual(jobs, [{"name": "ComfyUI (python)", "count": 1}, {"name": "blender", "count": 1}])
        blob = json.dumps(jobs)
        for secret in ("alice", "secret", "home", "main.py", "token", "train", "/", "bash"):
            self.assertNotIn(secret, blob)

    def test_allow_list_never_passes_paths_or_command_lines(self):
        procs = [(1, r"C:\Users\bob\Apps\Blender.EXE"), (2, "blender.exe"), (3, "chrome.exe"), (4, "python.exe"),
                 (5, "python.exe"), (6, "ffmpeg.exe -i C:\\Users\\bob\\x.mp4"), (7, "KeePass.exe"),
                 (8, "pythonw.exe"), (9, "ComfyUI.exe")]
        jobs = monitor.heavy_jobs(procs, comfy_pids={5, 8, 3})
        self.assertEqual(jobs, [{"name": "ComfyUI (python)", "count": 2}, {"name": "ComfyUI Desktop", "count": 1},
                                {"name": "blender", "count": 2}])
        self.assertEqual(set(monitor.HEAVY.values()) | {monitor.COMFY_PY}, set(server.PROC_LABELS),
                         "the server accepts exactly the monitor's labels")
        blob = " ".join(j["name"] for j in jobs)
        for bad in ("bob", "Users", "\\", ":", "chrome", "KeePass", "-i", ".exe"):
            self.assertNotIn(bad, blob)

    def test_whole_metrics_payload_has_no_private_text(self):
        mon = monitor.Monitor("off", "http://127.0.0.1:9", None)
        procs = [(10, r"C:\Users\bob\blender.exe"), (11, "python.exe")]
        with mock.patch.object(monitor, "IS_WIN", False), \
                mock.patch.object(monitor, "proc_processes", return_value=(procs, {11})), \
                mock.patch.object(monitor, "proc_cpu_times", return_value=(1, 2)), \
                mock.patch.object(monitor, "proc_meminfo", return_value=(1, 2)), \
                mock.patch.object(monitor, "find_nvidia_smi", return_value=None), \
                mock.patch.dict(os.environ, {"USERNAME": "bob", "USER": "bob"}):
            ev = mon.metrics()
        blob = json.dumps(ev)
        self.assertNotIn("bob", blob)
        self.assertNotIn("\\", blob)
        self.assertEqual(ev["procs"], [{"name": "ComfyUI (python)", "count": 1}, {"name": "blender", "count": 1}])
        self.assertEqual(ev["gpus"], [])                                         # no nvidia-smi: no GPU, no error
        server.validate_sys(ev)

    def test_nvidia_smi_tasklist_and_tcp_table(self):
        g = monitor.parse_nvidia_smi("98, 7306, 16303, 50, 111.19, NVIDIA GeForce RTX 5070 Ti\n"
                                     "[N/A], 10, 20, [Not Supported], [N/A], Tesla, T4\nbroken line\n")
        self.assertEqual(g[0], {"name": "NVIDIA GeForce RTX 5070 Ti", "util": 98.0, "mem_used": 7306 * 2 ** 20,
                                "mem_total": 16303 * 2 ** 20, "temp": 50.0, "power": 111.19})
        self.assertEqual((g[1]["util"], g[1]["temp"], g[1]["name"]), (None, None, "TeslaT4"))
        self.assertEqual(len(g), 2)
        self.assertEqual(monitor.parse_tasklist('"blender.exe","4242","Console","1","1,234 K"\r\nINFO: x\r\n'),
                         [(4242, "blender.exe")])
        import struct
        row = lambda port, pid: struct.pack("<6I", 2, 0x0100007F, ((port & 0xFF) << 8) | (port >> 8), 0, 0, pid)  # noqa
        raw = struct.pack("<I", 3) + row(8188, 77) + row(8790, 5) + row(8188, 78)
        self.assertEqual(monitor.listen_pids_from_table(raw, 8188), {77, 78})
        self.assertEqual(monitor.comfy_port("http://127.0.0.1:8000"), 8000)


# ------------------------------------------------------------------ offline behaviour
class TestCollectorOffline(TmpDirCase, unittest.TestCase):
    def test_no_server_backs_off_and_never_raises(self):
        mon = monitor.Monitor(f"http://127.0.0.1:{free_port()}", f"http://127.0.0.1:{free_port()}",
                              str(self.tmp / "missing.log"), interval=2)
        t0 = time.monotonic()
        with mock.patch("sys.stdout"):
            m, c, ok = mon.tick()
        self.assertFalse(ok)
        self.assertLess(time.monotonic() - t0, 6)
        self.assertEqual((c["up"], c["running"], c["log"], c["current"]), (False, None, False, None))
        self.assertEqual(mon.backoff, 2)
        with mock.patch.object(mon, "post", side_effect=AssertionError("backing off: must not post")):
            self.assertFalse(mon.tick()[2])
        mon.next_post = 0
        with mock.patch("sys.stdout"):
            mon.tick()
        self.assertEqual(mon.backoff, 4)
        mon.backoff = 50
        mon.next_post = 0
        with mock.patch("sys.stdout"):
            mon.tick()
        self.assertEqual(mon.backoff, monitor.MAX_BACKOFF)

    def test_a_broken_reader_gives_null_and_the_rest_still_runs(self):
        mon = monitor.Monitor("off", None, None)
        with mock.patch.object(mon, "cpu", side_effect=RuntimeError("boom")), \
                mock.patch.object(monitor, "disks", side_effect=OSError("gone")):
            ev = mon.metrics()
        self.assertIsNone(ev["cpu"])
        self.assertEqual(ev["disks"], [])
        server.validate_sys(ev)

    def test_once_print_sends_nothing(self):
        with mock.patch.object(monitor.Monitor, "post", side_effect=AssertionError("must not send")):
            code, out, err = run_main(monitor.main, ["--once", "--print", "--comfy-log", "off",
                                                     "--comfy-url", f"http://127.0.0.1:{free_port()}"])
        self.assertEqual(code, 0, err)
        self.assertIn('"type": "metrics"', out)
        self.assertIn('"type": "comfy"', out)

    def test_comfy_queue_and_log_against_fakes(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        pid = "1b4e28ba-2fa1-11d2-883f-0016d3cca427"

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body = json.dumps({"queue_running": [[3, pid, {}, {"client_id": "x"}, []]],
                                   "queue_pending": [[4, "p2", {}, {}, []], [5, "p3", {}, {}, []]]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        log = self.tmp / "server.log"
        log.write_text("got prompt\n" + "".join("\r" + x for x in H3_LINES[:3]), encoding="utf-8")
        mon = monitor.Monitor("off", f"http://127.0.0.1:{httpd.server_address[1]}", str(log))
        c = mon.comfy()
        self.assertEqual((c["up"], c["running"], c["pending"], c["prompt_id"], c["log"]), (True, 1, 2, pid, True))
        self.assertEqual((c["current"]["step"], c["current"]["total"]), (3, 20))
        with open(log, "a", encoding="utf-8") as f:
            f.write("".join("\r" + x for x in H3_LINES[3:]) + "\nPrompt executed in 00:11:22\n")
        c = mon.comfy()
        self.assertIsNone(c["current"])
        self.assertEqual((c["history"][-1]["prompt_id"], c["history"][-1]["steps"]), (pid, 20))
        server.validate_sys(c)
        os.utime(log, (time.time() - 600, time.time() - 600))          # an old log while ComfyUI runs: not current
        log.write_text(log.read_text(encoding="utf-8") + "\r" + H3_LINES[0], encoding="utf-8")
        os.utime(log, (time.time() - 600, time.time() - 600))
        self.assertIsNone(mon.comfy()["current"])


# ------------------------------------------------------------------ server: validation, history, throttle, API
GOOD = {"type": "metrics", "t": 1.0, "cpu": 12.5, "ram_used": 10 * 2 ** 30, "ram_total": 127 * 2 ** 30,
        "gpus": [{"name": "NVIDIA GeForce RTX 5070 Ti", "util": 98, "mem_used": 7 * 2 ** 30, "mem_total": 16 * 2 ** 30,
                  "temp": 50, "power": 111.2}],
        "disks": [{"name": "C:", "free": 16 * 2 ** 30, "total": 465 * 2 ** 30}],
        "procs": [{"name": "blender", "count": 2}, {"name": "ComfyUI (python)", "count": 1}]}


class TestValidation(unittest.TestCase):
    def bad(self, ev, word):
        with self.assertRaises(server.BadEvent) as cm:
            server.validate_sys(ev)
        self.assertIn(word, str(cm.exception))

    def test_metrics(self):
        kind, out = server.validate_sys(GOOD)
        self.assertEqual((kind, out["procs"][0], out["gpus"][0]["util"]), ("metrics", {"name": "blender", "count": 2}, 98))
        self.assertEqual(server.validate_sys({"type": "metrics"})[1]["gpus"], [])
        for name in (r"C:\Users\bob\blender.exe", "/usr/bin/blender", "python main.py --listen", "a=b", "bob@host",
                     "x" * 41, "", "blender\n", "Blender", "chrome", 7, None):
            self.bad(dict(GOOD, procs=[{"name": name, "count": 1}]), "procs[0].name")
        self.bad(dict(GOOD, procs=[{"name": "blender", "count": 1, "cmdline": "x"}]), "unknown field")
        self.bad(dict(GOOD, user="bob"), "unknown field")
        self.bad(dict(GOOD, cpu=101), "cpu")
        self.bad(dict(GOOD, cpu=True), "cpu")
        self.bad(dict(GOOD, cpu=float("nan")), "cpu")
        self.bad(dict(GOOD, disks=[{"name": "C:\\Users", "free": 1, "total": 2}]), "drive letter")
        self.bad(dict(GOOD, disks=[{"name": "/home/bob", "free": 1, "total": 2}]), "drive letter")
        self.bad(dict(GOOD, gpus=[{"name": "GPU; rm -rf /", "util": 1}]), "gpus[0].name")
        self.bad(dict(GOOD, gpus=[{"util": 1}] * 9), "at most 8")
        self.bad(dict(GOOD, procs=[{"name": "blender", "count": 0}]), "count")

    def test_comfy(self):
        ev = {"type": "comfy", "up": True, "running": 1, "pending": 0, "prompt_id": "ab-12", "log": True,
              "current": {"step": 5, "total": 20, "pct": 25, "s_per_step": 34.1, "elapsed": 170, "eta": 511,
                          "bar": 1, "job_elapsed": 200},
              "history": [{"t": None, "duration": 712, "steps": 20, "s_per_step": 34.1, "bars": 1, "status": "ok",
                           "prompt_id": None}]}
        kind, out = server.validate_sys(ev)
        self.assertEqual((kind, out["current"]["step"], out["history"][0]["duration"]), ("comfy", 5, 712))
        self.bad(dict(ev, up=None), "up")
        self.bad(dict(ev, prompt_id="../../etc"), "prompt_id")
        self.bad(dict(ev, current={"step": 1}), "step and total")
        self.bad(dict(ev, current=dict(ev["current"], line="C:\\x")), "unknown field")
        self.bad(dict(ev, history=[{"status": "weird"}]), "status")
        self.bad(dict(ev, history=[{}] * 11), "at most 10")
        self.bad(dict(ev, message="hello"), "unknown field")


class TestHistory(TmpDirCase, unittest.TestCase):
    def test_downsample(self):
        rows = [{"t": 60.0 + i * 2, "cpu": 10.0 + i, "gpu_temp": 50 + i, "vram_used": 100 * i, "disks": [{"n": i}]}
                for i in range(30)] + [{"t": 120.0, "cpu": None}]
        out = server.downsample(rows)
        self.assertEqual([(r["t"], r["n"]) for r in out], [(60, 30), (120, 1)])
        self.assertEqual((out[0]["cpu"], out[0]["gpu_temp_max"], out[0]["vram_max"], out[0]["disks"]),
                         (24.5, 79, 2900, [{"n": 29}]))
        self.assertIsNone(out[1]["cpu"])

    def test_ring_minutes_and_pruning(self):
        store = server.Store(str(self.tmp / "db" / "r.db"))
        self.addCleanup(store.close)
        clock = [1_000_000.0]
        mach = server.Machine(store, clock=lambda: clock[0])
        _, clean = server.validate_sys(GOOD)
        start = clock[0]
        for i in range(400):                         # 800 s of 2 s samples
            clock[0] = start + 2 * i
            mach.add_metrics(dict(clean, cpu=float(i % 100)))
        self.assertEqual(len(mach.ring), server.METRICS_RING)
        w10 = mach.window("10m")
        self.assertEqual(w10["interval"], 2)
        self.assertTrue(all(r["t"] >= clock[0] - 600 for r in w10["samples"]))
        self.assertIn("gpu_util", w10["samples"][-1])
        w24 = mach.window("24h")
        self.assertEqual(w24["interval"], 60)
        ts = [r["t"] for r in w24["samples"]]
        self.assertEqual(ts, sorted(ts))
        self.assertTrue(all(t % 60 == 0 for t in ts))
        self.assertEqual(ts[-1], int(clock[0] // 60 * 60), "the minute in progress is included")
        self.assertGreaterEqual(len(ts), 13)
        self.assertNotIn("disks", w24["samples"][0])
        # a day later: rows older than 24 h are pruned when the next minute is written
        old = len(store.minutes(0))
        self.assertGreater(old, 10)
        clock[0] += server.KEEP_HISTORY + 120
        mach.add_metrics(clean)
        clock[0] += 60
        mach.add_metrics(clean)
        self.assertEqual(len(store.minutes(0)), 1)
        self.assertEqual(len(mach.window("10m")["samples"]), 2)


class TestThrottle(unittest.TestCase):
    def test_at_most_one_per_interval_and_newest_wins(self):
        got = []
        th = server.Throttle(lambda p: got.append((time.monotonic(), p)), every=0.3)
        self.addCleanup(th.close)
        for i in range(10):
            th.offer(i)
            time.sleep(0.02)
        time.sleep(0.5)
        self.assertEqual([p for _, p in got], [0, 9])
        self.assertGreaterEqual(got[1][0] - got[0][0], 0.29)
        th.offer(10)                                   # quiet for a while: goes out at once
        self.assertEqual(got[-1][1], 10)
        th.close()
        self.assertFalse(th.offer(11))


class ApiCase(TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.app = server.App(str(self.tmp / "db" / "review.db"), str(self.tmp), None, host="127.0.0.1",
                              public_port=0, ingest_port=0, quiet=True).start()
        self.addCleanup(self.app.stop)

    def request(self, method, path, body=None, port=None):
        c = http.client.HTTPConnection("127.0.0.1", port or self.app.public_port, timeout=5)
        try:
            data = json.dumps(body).encode() if body is not None else None
            c.request(method, path, body=data,
                      headers={"Content-Type": "application/json", "X-Film-Review": "1"} if data else {})
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        finally:
            c.close()

    def post(self, ev):
        return self.request("POST", "/ingest/event", ev, port=self.app.ingest_port)


class TestApi(ApiCase):
    def test_metrics_and_comfy_endpoints(self):
        code, body = self.request("GET", "/api/metrics")
        self.assertEqual((code, body["samples"], body["latest"], body["online"]), (200, [], None, False))
        self.assertEqual(self.post(GOOD)[0], 200)
        code, body = self.request("GET", "/api/metrics?window=10m")
        self.assertEqual((code, len(body["samples"]), body["online"]), (200, 1, True))
        self.assertEqual(body["latest"]["procs"], GOOD["procs"])
        self.assertEqual(body["samples"][0]["gpu_util"], 98)
        code, body = self.request("GET", "/api/metrics?window=24h")
        self.assertEqual((code, body["interval"], len(body["samples"])), (200, 60, 1))
        self.assertEqual(self.request("GET", "/api/metrics?window=7d")[0], 400)
        code, body = self.post(dict(GOOD, procs=[{"name": "C:\\Users\\bob\\x.exe", "count": 1}]))
        self.assertEqual(code, 400)
        self.assertEqual(self.request("POST", "/api/metrics", {})[0], 405)       # the public port stays read-only
        self.assertTrue(self.request("GET", "/api/health")[1]["monitor"])

    def test_comfy_prompt_is_linked_to_its_build(self):
        pid = "0f8e7d6c-1111-2222-3333-444455556666"
        self.assertEqual(self.post({"type": "build", "build": "ep01-s03", "title": "H3 s03", "kind": "clip"})[0], 200)
        self.assertEqual(self.post({"type": "job", "build": "ep01-s03", "tool": "comfy", "status": "running",
                                    "job": "comfy-" + pid})[0], 200)
        ev = {"type": "comfy", "up": True, "running": 1, "pending": 0, "prompt_id": pid, "log": True,
              "current": {"step": 2, "total": 20, "pct": 10}, "history": [
                  {"duration": 700, "steps": 20, "status": "ok", "prompt_id": pid},
                  {"duration": 9, "status": "ok", "prompt_id": "abc"}]}
        self.assertEqual(self.post(ev)[0], 200)
        body = self.request("GET", "/api/comfy")[1]
        self.assertTrue(body["online"])
        self.assertEqual({k: body["comfy"]["build"][k] for k in ("id", "title", "kind")},
                         {"id": "ep01-s03", "title": "H3 s03", "kind": "clip"})
        self.assertEqual(body["comfy"]["history"][0]["build"]["id"], "ep01-s03")
        self.assertIsNone(body["comfy"]["history"][1]["build"])
        self.assertEqual(self.post({"type": "comfy", "up": "yes"})[0], 400)
        self.assertEqual(self.post({"type": "comfy", "up": True, "build": "x"})[0], 400)


class TestStreamThrottle(ApiCase):
    def test_sse_metrics_are_throttled_and_not_replayed(self):
        with mock.patch.object(server, "PUSH_EVERY", 0.6):
            app = server.App(":memory:", str(self.tmp), None, host="127.0.0.1", public_port=0, ingest_port=0,
                             quiet=True).start()
        self.addCleanup(app.stop)
        c = http.client.HTTPConnection("127.0.0.1", app.public_port, timeout=5)
        self.addCleanup(c.close)
        c.request("GET", "/api/stream")
        r = c.getresponse()
        events, lock = [], threading.Lock()

        def reader():
            name = None
            try:
                for raw in r.fp:
                    line = raw.decode("utf-8").rstrip("\n")
                    if line.startswith("event: "):
                        name = line[7:]
                    elif line.startswith("data: ") and name in ("metrics", "comfy"):
                        with lock:
                            events.append((time.monotonic(), name, json.loads(line[6:])))
            except Exception:
                pass

        threading.Thread(target=reader, daemon=True).start()
        time.sleep(0.2)
        port = app.ingest_port
        for i in range(8):                                  # a monitor gone wild: 8 samples in ~0.4 s
            code, _ = self.request("POST", "/ingest/event", dict(GOOD, cpu=float(i)), port=port)
            self.assertEqual(code, 200)
            time.sleep(0.05)
        time.sleep(1.0)
        with lock:
            got = [e for e in events if e[1] == "metrics"]
        self.assertEqual(len(got), 2, "the first at once, then the newest held one after the interval")
        self.assertEqual((got[0][2]["sample"]["cpu"], got[1][2]["sample"]["cpu"]), (0.0, 7.0))
        self.assertGreaterEqual(got[1][0] - got[0][0], 0.55)
        self.assertFalse([it for it in app.hub.recent if it[1] == "metrics"], "machine events are not replayed")


# ------------------------------------------------------------------ review.py and the web app's route guard
class TestReviewCliMonitor(TmpDirCase, unittest.TestCase):
    def test_dry_runs(self):
        code, out, err = run_main(review.main, ["up", "--no-ngrok", "--dry-run", "--comfy-log", "x.log"])
        self.assertEqual(code, 0, err)
        self.assertRegex(out.replace("\\", "/"), r"tools/review/monitor\.py --comfy-log x\.log")
        code, out, _ = run_main(review.main, ["up", "--no-ngrok", "--no-monitor", "--dry-run"])
        self.assertNotIn("monitor.py", out)
        code, out, _ = run_main(review.main, ["monitor", "--dry-run", "--interval", "5"])
        self.assertEqual(code, 0)
        self.assertIn("--interval 5", out)

    def fake_procs(self):
        """A fake process table for review.process_info, the pid files in tmp."""
        self.table = {}
        self.mpid, self.npid = self.tmp / "monitor.pid", self.tmp / "ngrok.pid"
        for p in (mock.patch.object(review, "process_info", lambda pid: self.table.get(int(pid)) if pid else None),
                  mock.patch.object(review, "pid_alive", lambda pid: int(pid) in self.table),
                  mock.patch.object(review, "MONITOR_PID", str(self.mpid)),
                  mock.patch.object(review, "NGROK_PID", str(self.npid)),
                  mock.patch.object(review, "CLOUDFLARED_PID", str(self.tmp / "cloudflared.pid")),
                  mock.patch.object(review, "TUNNEL_STATE", str(self.tmp / "tunnel.json")),
                  mock.patch.object(review, "STATE", str(self.tmp)),
                  mock.patch.object(review, "MONITOR_LOG", str(self.tmp / "monitor.log"))):
            p.start()
            self.addCleanup(p.stop)

    MON = {"name": "python.exe", "cmdline": "C:\\Python314\\python.exe D:\\lab\\tools\\review\\monitor.py"}
    OTHER_PY = {"name": "python.exe", "cmdline": "python.exe C:\\uv\\Scripts\\serena.exe start-mcp-server"}
    NGROK = {"name": "ngrok.exe", "cmdline": "ngrok http 127.0.0.1:8790 --log stdout"}
    CHROME = {"name": "chrome.exe", "cmdline": "chrome.exe --type=renderer"}

    def test_monitor_pid_is_checked_before_use(self):
        self.fake_procs()
        self.assertIsNone(review.monitor_pid())
        self.mpid.write_text("not a pid")
        with mock.patch("sys.stdout"):
            self.assertIsNone(review.monitor_pid())
        self.assertFalse(self.mpid.exists(), "a broken pid file is stale")
        self.table[100] = self.MON
        self.mpid.write_text("100")
        self.assertEqual(review.monitor_pid(), 100)
        self.table[100] = dict(self.MON, name="/usr/bin/python3.12", cmdline="python3 /lab/tools/review/monitor.py")
        self.assertEqual(review.monitor_pid(), 100)
        for stale in (self.OTHER_PY, self.CHROME, {"name": "python.exe", "cmdline": None}, "dead"):
            self.table.pop(100, None)
            if stale != "dead":
                self.table[100] = stale
            self.mpid.write_text("100")
            with mock.patch("sys.stdout"):
                self.assertIsNone(review.monitor_pid(), stale)
            self.assertFalse(self.mpid.exists(), stale)
        self.table[100] = None                   # alive, but the process query failed: unknown, the file stays
        self.mpid.write_text("100")
        with mock.patch("sys.stdout"):
            self.assertIsNone(review.monitor_pid())
        self.assertTrue(self.mpid.exists(), "an unverifiable pid file is kept")

    def test_ngrok_pid_and_down_kill_only_verified_processes(self):
        self.fake_procs()
        self.table.update({100: self.OTHER_PY, 200: self.CHROME})
        self.mpid.write_text("100")
        self.npid.write_text("200")
        with mock.patch.object(review.shutil, "which", return_value=None), \
                mock.patch.object(review.subprocess, "run") as run, mock.patch.object(review.os, "kill") as kill:
            run_main(review.main, ["down"])
        run.assert_not_called()
        kill.assert_not_called()
        self.assertFalse(self.mpid.exists() or self.npid.exists(), "stale pid files are removed")
        self.table.update({100: self.MON, 200: self.NGROK})
        self.mpid.write_text("100")
        self.npid.write_text("200")
        self.assertEqual(review.ngrok_pid(), 200)
        with mock.patch.object(review.shutil, "which", return_value=None), \
                mock.patch.object(review.subprocess, "run") as run, mock.patch.object(review.os, "kill") as kill, \
                mock.patch.object(review.os, "getpgid", create=True, side_effect=lambda pid: pid), \
                mock.patch.object(review.os, "killpg", create=True) as killpg:
            code, out, _ = run_main(review.main, ["down"])
        killed = ({int(c.args[0][2]) for c in run.call_args_list} | {c.args[0] for c in kill.call_args_list}
                  | {c.args[0] for c in killpg.call_args_list})
        self.assertEqual(killed, {100, 200})
        self.assertIn("stopped ngrok (pid 200)", out)

    def test_up_starts_the_monitor_over_a_stale_pid(self):
        self.fake_procs()
        self.table[100] = self.OTHER_PY
        self.mpid.write_text("100")
        with mock.patch.object(review.subprocess, "Popen") as popen, mock.patch("sys.stdout"):
            popen.return_value.pid = 4242
            self.assertEqual(review.start_monitor(review.argparse.Namespace(interval=None, comfy_log=None)), 0)
        popen.assert_called_once()
        self.assertEqual(self.mpid.read_text(), "4242")
        self.table[4242] = self.MON
        with mock.patch.object(review.subprocess, "Popen") as popen, mock.patch("sys.stdout"):
            review.start_monitor(review.argparse.Namespace(interval=None, comfy_log=None))
        popen.assert_not_called()

    def test_process_info_reads_this_process(self):
        if os.name == "nt":
            self.skipTest("PowerShell query: exercised on the lab machine")
        info = review.process_info(os.getpid())
        self.assertIsNotNone(info)
        self.assertIn("python", (info["name"] + " " + (info["cmdline"] or "")).lower())
        self.assertIsNone(review.process_info(0))
        self.assertIsNone(review.process_info("x"))


NODE = shutil.which("node")
ROUTE_TEST = r"""
import { makeRouter } from '%s';
const log = [];
const view = { kids: [], replaceChildren(...k) { this.kids = k; } };
const box = () => ({ id: Math.random(), kids: [], append(x) { this.kids.push(x); }, replaceChildren(...k) { this.kids = k; } });
let release;
const slow = new Promise((r) => { release = r; });
const viewOf = (name, wait) => async () => ({ default: async (root, args, live, alive) => {
  if (wait) await wait;
  root.append(name);                                   // a late view writes into its own (now detached) box
  log.push(`${name} alive=${alive()}`);
  return { destroy() { log.push(`${name} destroyed`); } };
} });
const r = makeRouter(view, box, (e) => log.push('error ' + e.message));
const a = r.go(viewOf('dai-ngac', slow), ['dai-ngac'], null);   // still loading its 12 MB GLB ...
await new Promise((res) => setTimeout(res, 0));
const b = await r.go(viewOf('chuc-long'), ['chuc-long'], null);  // ... when the user opens another build
release();
await a;
const shown = view.kids.flatMap((k) => k.kids);
console.log(JSON.stringify({ log, shown, current: r.current === b }));
"""


@unittest.skipIf(NODE is None, "node is missing")
class TestRouteGuard(unittest.TestCase):
    def test_a_stale_view_is_destroyed_and_never_shown(self):
        route = (REPO / "tools" / "review" / "web" / "route.js").resolve().as_uri()
        r = subprocess.run([NODE, "--input-type=module", "-e", ROUTE_TEST % route], capture_output=True, text=True,
                           timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["shown"], ["chuc-long"])
        self.assertTrue(out["current"])
        self.assertIn("dai-ngac alive=false", out["log"])
        self.assertIn("dai-ngac destroyed", out["log"])
        self.assertNotIn("chuc-long destroyed", out["log"])


class TestWebFiles(unittest.TestCase):
    def test_views_check_alive_after_their_loads(self):
        web = REPO / "tools" / "review" / "web"
        app = (web / "app.js").read_text(encoding="utf-8")
        self.assertIn("makeRouter", app)
        self.assertNotIn("mod.default(view", app, "views never render straight into #view")
        for name in ("blueprint.js", "viewer.js"):
            src = (web / name).read_text(encoding="utf-8")
            self.assertIn("if (!alive()) return {};", src, name)
            self.assertRegex(src, r"if \(destroyed \|\| !alive\(\) \|\| my !== \w+Token\) return;", name)
        lib = (web / "lib.js").read_text(encoding="utf-8")
        self.assertIn("'metrics', 'comfy'", lib)
        sysjs = (web / "sys.js").read_text(encoding="utf-8")
        for needle in ("metrics?window=", "api('comfy')", "drawChart", "LOW_DISK", "limit: 90", "limit: 83"):
            self.assertIn(needle, sysjs)


# ------------------------------------------------------------------ review fixes of PR #48
class RefusingIngest:
    """An ingest port that answers `code` for metrics events with a non-empty gpus list, 200 otherwise."""

    def __init__(self, code=400):
        self.events, self.headers, self.code = [], [], code
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                ev = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                fake.events.append(ev)
                fake.headers.append(dict(self.headers))
                bad = ev.get("type") == "metrics" and ev.get("gpus")
                body = json.dumps({"error": "metrics: gpus[0].name must match ..."} if bad else {"ok": True}).encode()
                self.send_response(fake.code if bad else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


WILD = {"type": "metrics", "t": 1.0, "cpu": 140.0, "ram_used": -5, "ram_total": 2 ** 34,
        "gpus": [{"name": "RTX 5070 Ti", "util": 250, "mem_used": 3.5, "mem_total": 1e20, "temp": 400,
                  "power": float("nan")}] * 9,
        "disks": [{"name": "C:", "free": 10, "total": 20}, {"name": "\\\\server\\share", "free": 1, "total": 2}],
        "procs": [{"name": "blender", "count": 0}, {"name": "C:\\x\\evil.exe", "count": 1}]}


class TestMonitorRefusals(TmpDirCase, unittest.TestCase):
    def test_values_are_clamped_to_the_server_ranges(self):
        ev = monitor.clamp_event(WILD)
        kind, clean = server.validate_sys(ev)                      # the server takes it as is
        self.assertEqual((clean["cpu"], clean["ram_used"], len(clean["gpus"])), (100, 0, 8))
        g = clean["gpus"][0]
        self.assertEqual((g["util"], g["mem_used"], g["mem_total"], g["temp"], g["power"]), (100, 3, 1e16, 200, None))
        self.assertEqual([d["name"] for d in clean["disks"]], ["C:"])
        self.assertEqual(clean["procs"], [{"name": "blender", "count": 1}])
        c = monitor.clamp_event({"type": "comfy", "t": 1, "up": True, "running": -1, "pending": 1e9, "prompt_id": "x y",
                                 "current": {"step": 5, "total": 0, "pct": 140, "eta": -3},
                                 "history": [{"duration": -1, "steps": 2.5, "status": "weird", "prompt_id": "ok-1"}] * 12})
        _, cc = server.validate_sys(c)
        self.assertEqual((cc["running"], cc["pending"], cc["prompt_id"]), (0, 100000, None))
        self.assertEqual((cc["current"]["total"], cc["current"]["pct"], cc["current"]["eta"]), (1, 100, 0))
        self.assertEqual((len(cc["history"]), cc["history"][0]["status"], cc["history"][0]["steps"]), (10, "ok", 2))

    def test_a_4xx_is_logged_and_the_reduced_event_goes_without_back_off(self):
        fake = RefusingIngest(400)
        self.addCleanup(fake.stop)
        mon = monitor.Monitor(fake.url, f"http://127.0.0.1:{free_port()}", None, interval=2)
        with mock.patch.object(mon, "metrics", return_value=dict(WILD)), mock.patch("sys.stdout") as out:
            m, c, ok = mon.tick()
            self.assertTrue(ok)
            self.assertEqual((mon.backoff, mon.next_post, mon.online), (0.0, 0.0, True))
            self.assertEqual(mon.tick()[2], True, "the next tick posts again at once")
        kinds = [(e["type"], bool(e.get("gpus"))) for e in fake.events]
        self.assertEqual(kinds[:3], [("metrics", True), ("metrics", False), ("comfy", False)])
        self.assertEqual(fake.events[0]["gpus"][0]["util"], 100, "clamped before sending")
        self.assertEqual(set(fake.events[1]), {"type", "t", "cpu", "ram_used", "ram_total"})
        logged = "".join(str(a.args[0]) for a in out.write.call_args_list if a.args)
        self.assertEqual(logged.count("review server refused metrics: HTTP 400: metrics: gpus[0].name"), 1,
                         "logged once per distinct refusal")
        self.assertTrue(all(h.get("X-Film-Review") == "1" for h in fake.headers))

    def test_a_5xx_backs_off(self):
        fake = RefusingIngest(503)
        self.addCleanup(fake.stop)
        mon = monitor.Monitor(fake.url, f"http://127.0.0.1:{free_port()}", None, interval=2)
        with mock.patch.object(mon, "metrics", return_value=dict(WILD)), mock.patch("sys.stdout"):
            self.assertFalse(mon.tick()[2])
        self.assertEqual(mon.backoff, 2)
        self.assertGreater(mon.next_post, 0)


WEB_TEST = r"""
import { parseRoute } from '%s';
import { mergeBuilds } from '%s';
const names = ['', 'build', 'model', 'timeline'];
const out = {
  ok: parseRoute('#/build/giot%%20demo', names),
  bad: parseRoute('#/build/%%E0%%A4%%A', names),
  lone: parseRoute('#/model/50%%', names),
  unknown: parseRoute('#/nope/x', names),
  home: parseRoute('', names),
};
const m = new Map();
mergeBuilds(m, [{ id: 'a', updated: 5, v: 'sse' }]);                       // an SSE update arrives first ...
mergeBuilds(m, [{ id: 'a', updated: 3, v: 'snap' }, { id: 'b', updated: 1, v: 'snap' }]);   // ... then the snapshot
out.merged = [...m.values()].map((b) => b.v);
mergeBuilds(m, [{ id: 'a', updated: 9, v: 'new' }, { id: 'b', updated: 1, v: 'same' }]);
out.newer = [...m.values()].map((b) => b.v);
console.log(JSON.stringify(out));
"""


@unittest.skipIf(NODE is None, "node is missing")
class TestWebFixes(unittest.TestCase):
    def test_bad_hash_and_snapshot_merge(self):
        web = REPO / "tools" / "review" / "web"
        src = WEB_TEST % ((web / "route.js").resolve().as_uri(), (web / "lib.js").resolve().as_uri())
        r = subprocess.run([NODE, "--input-type=module", "-e", src], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["ok"], {"key": "build", "args": ["giot demo"], "error": None, "query": ""})
        for k in ("bad", "lone"):
            self.assertEqual((out[k]["key"], out[k]["args"]), ("", []), k)
            self.assertIn("không hợp lệ", out[k]["error"])
        self.assertEqual((out["unknown"]["key"], out["home"]["key"]), ("", ""))
        self.assertEqual(out["merged"], ["sse", "snap"], "the older snapshot row never replaces a newer SSE row")
        self.assertEqual(out["newer"], ["new", "same"])
        app = (web / "app.js").read_text(encoding="utf-8")
        self.assertIn("parseRoute(location.hash", app)
        self.assertIn("mergeBuilds(builds, d.builds)", app)
        self.assertNotIn("map(decodeURIComponent)", app)
        self.assertNotIn("builds = new Map(d.builds", app)



# ------------------------------------------------------------------ #90 GPU queue, #91 dated ComfyUI log (infra)
class TestGpuQueueAndComfyLog(TmpDirCase, unittest.TestCase):
    def ticket(self, qdir, t_ns, pid, label, priority="normal"):
        qdir.mkdir(parents=True, exist_ok=True)
        (qdir / f"{t_ns:020d}-{pid}-abc123.ticket").write_text(
            json.dumps({"label": label, "pid": pid, "since": "x", "priority": priority}), encoding="utf-8")

    def test_read_gpu_queue_order_labels_and_dead_pids(self):
        q = self.tmp / "gpu" / "queue"
        now = 1_800_000_000.0
        base = int(now * 1e9)
        self.ticket(q, base - 30 * 10**9, 11, "film-animator: comfy run h3-i2v")
        self.ticket(q, base - 20 * 10**9, 12, r"blender render C:\Users\bob\scene.blend")
        self.ticket(q, base - 10 * 10**9, 13, "showreel gui_cap", "high")
        self.ticket(q, base - 5 * 10**9, 99, "dead job")
        (q / "notes.txt").write_text("x")
        got = monitor.read_gpu_queue(str(q), alive=lambda pid: pid != 99, now=now)
        self.assertEqual([g["label"] for g in got], ["showreel gui_cap", "film-animator: comfy run h3-i2v",
                                                     "blender render scene.blend"])
        self.assertEqual(got[1]["since"], round((base - 30 * 10**9) / 1e9, 1))
        for g in got:
            server.GPU_OWNER.fullmatch(g["label"])
        with mock.patch.dict(os.environ, {"FILM_GPU_PRIORITY_CAP": "15"}):        # aged normals rank as high
            got = monitor.read_gpu_queue(str(q), alive=lambda pid: True, now=now)
        self.assertEqual([g["label"] for g in got][:2], ["film-animator: comfy run h3-i2v",
                                                         "blender render scene.blend"])
        for n in range(15):
            self.ticket(q, base + n, 1000 + n, f"job {n}")
        self.assertEqual(len(monitor.read_gpu_queue(str(q), alive=lambda pid: True, now=now)), monitor.QUEUE_MAX)
        self.assertEqual(monitor.read_gpu_queue(str(self.tmp / "none")), [])
        with mock.patch.dict(os.environ, {"FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock")}):
            self.assertEqual(monitor.gpu_queue_dir(), str(q))

    def test_clamp_and_server_validation(self):
        ev = dict(GOOD, gpu_queue=[{"label": "comfy run h3-i2v", "since": 1.0}, {"label": "<>!", "since": 2},
                                   {"label": "x" * 200, "since": -5}, "junk"] + [{"label": "j", "since": 1}] * 20)
        out = monitor.clamp_event(ev)
        self.assertEqual(len(out["gpu_queue"]), monitor.QUEUE_MAX - 2)       # "<>!" and "junk" dropped, capped
        self.assertEqual(out["gpu_queue"][0], {"label": "comfy run h3-i2v", "since": 1.0})
        self.assertEqual(len(out["gpu_queue"][1]["label"]), 60)
        self.assertEqual(out["gpu_queue"][1]["since"], 0)
        kind, clean = server.validate_sys(out)
        self.assertEqual(clean["gpu_queue"][0], {"label": "comfy run h3-i2v", "since": 1.0})
        self.assertEqual(server.validate_sys(GOOD)[1]["gpu_queue"], [])
        for bad, word in (([{"label": "C:\\x", "since": 1}], "gpu_queue[0].label"),
                          ([{"label": "a", "cmd": "rm"}], "unknown field"),
                          ([{"label": "a"}] * 11, "at most 10")):
            with self.assertRaises(server.BadEvent) as cm:
                server.validate_sys(dict(GOOD, gpu_queue=bad))
            self.assertIn(word, str(cm.exception))

    def test_metrics_carry_the_queue_and_an_old_server_still_gets_the_rest(self):
        q = self.tmp / "gpu" / "queue"
        self.ticket(q, time.time_ns(), os.getpid(), "film-3d-artist: blender turntable phoenix")
        mon = monitor.Monitor("http://127.0.0.1:9/ingest", "http://127.0.0.1:9", None)
        with mock.patch.dict(os.environ, {"FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock")}), \
                mock.patch.object(monitor, "find_nvidia_smi", return_value=None):
            ev = mon.metrics()
            self.assertEqual([g["label"] for g in ev["gpu_queue"]], ["film-3d-artist: blender turntable phoenix"])
            server.validate_sys(ev)
            sent = []

            def post(e):                                   # a review server from before #90
                sent.append(e)
                if "gpu_queue" in e:
                    import urllib.error
                    raise urllib.error.HTTPError("u", 400, "Bad", {}, None)
            with mock.patch.object(mon, "post", post), mock.patch("sys.stdout"):
                self.assertTrue(mon.deliver(ev))
            self.assertEqual(len(sent), 2)
            self.assertNotIn("gpu_queue", sent[1])
            self.assertEqual(sent[1]["procs"], monitor.clamp_event(ev)["procs"], "the rest of the sample is kept")
            self.assertTrue(mon.queue_off)
            self.assertNotIn("gpu_queue", mon.metrics())

    def test_comfy_log_discovery_follows_the_dated_log(self):
        work = self.tmp / "work"
        work.mkdir()
        old = work / "server.log"
        old.write_text("old")
        os.utime(old, (time.time() - 900, time.time() - 900))
        dated = work / "server-2026-11-29.log"
        dated.write_text("a")
        os.utime(dated, (time.time() - 600, time.time() - 600))
        named = work / "server-2026-11-30.log"
        env = {"FILM_COMFY_WORK": str(work), "FILM_COMFY_LOG": ""}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(monitor.default_comfy_log(), str(dated))          # newest of the existing ones
            named.write_text("b")
            (work / "server.json").write_text(json.dumps({"pid": 1, "log": str(named)}))
            cands = monitor.comfy_log_candidates()
            self.assertEqual(cands[0], str(named))
            self.assertEqual(monitor.default_comfy_log(), str(named))
            old.write_text("a server started by the old comfy.py still writes here")
            self.assertEqual(monitor.default_comfy_log(), str(old))            # mtime: the log being written
        with mock.patch.dict(os.environ, dict(env, FILM_COMFY_LOG=str(self.tmp / "x.log"))):
            self.assertEqual(monitor.default_comfy_log(), str(self.tmp / "x.log"))
        empty = self.tmp / "empty"
        empty.mkdir()
        with mock.patch.dict(os.environ, {"FILM_COMFY_WORK": str(empty), "FILM_COMFY_LOG": ""}):
            self.assertEqual(monitor.default_comfy_log(), str(empty / "server.log"))

    def test_monitor_switches_to_a_new_log(self):
        a, b = self.tmp / "a.log", self.tmp / "b.log"
        a.write_text("")
        which = {"p": str(a)}
        clock = {"t": 1000.0}
        mon = monitor.Monitor("off", "http://127.0.0.1:9", str(a), clock=lambda: clock["t"],
                              follow=lambda: which["p"])
        mon.comfy()
        self.assertEqual(mon.tail.path, str(a))
        which["p"] = str(b)
        clock["t"] += 5
        mon.comfy()
        self.assertEqual(mon.tail.path, str(a), "looked up again only every LOG_FOLLOW s")
        clock["t"] += monitor.LOG_FOLLOW
        mon.comfy()
        self.assertEqual(mon.tail.path, str(b))

    def test_say_machine_names_the_queue(self):
        m = {"online": True, "age": 1, "latest": dict(GOOD, gpu_owner={"label": "comfy run h3-i2v"},
                                                       gpu_queue=[{"label": "blender render s21"},
                                                                  {"label": "gui_cap"}])}
        with mock.patch.object(review, "say") as say:
            review.say_machine(m, {})
        self.assertIn("GPU lock: comfy run h3-i2v · queue: blender render s21, gui_cap", say.call_args.args[0])
        with mock.patch.object(review, "say") as say:
            review.say_machine({"latest": GOOD}, {})
        self.assertNotIn("queue:", say.call_args.args[0])

    def test_sys_js_paints_the_queue_without_command_lines(self):
        js = (REPO / "tools" / "review" / "web" / "sys.js").read_text(encoding="utf-8")
        body = js[js.index("function paintOwner()"):js.index("function paintCharts()")]
        self.assertIn("Chờ GPU:", body)
        self.assertIn("latest.gpu_queue", body)
        self.assertIn("q.label", body)
        self.assertNotIn("cmd", body)

if __name__ == "__main__":
    unittest.main()
