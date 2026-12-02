"""tools/gpu_run.py: the lab-wide GPU lock (one GPU job at a time). Real processes on a temporary lock file
(FILM_GPU_LOCK); no GPU needed."""
import json, os, re, subprocess, sys, time, unittest
from pathlib import Path
from unittest import mock

import helpers

gr = helpers.load("gpu_run.py", "film_gpu_run")
CLI = str(helpers.TOOLS / "gpu_run.py")


class GpuCase(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.lock = str(self.tmp / "gpu" / "gpu.lock")
        env = {k: v for k, v in os.environ.items() if not k.startswith("FILM_GPU")}
        env["FILM_GPU_LOCK"] = self.lock
        self._env = mock.patch.dict(os.environ, env, clear=True)
        self._env.start()
        self.addCleanup(self._env.stop)

    def child_env(self, **over):
        env = {k: v for k, v in os.environ.items() if k != "FILM_GPU_HELD"}   # a separate job, not our child
        env.update(over)
        return env

    def cli(self, *args, env=None, timeout=60):
        return subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              env=env or self.child_env())

    def py(self, code):
        return [sys.executable, "-c", code]


class TestPlaces(GpuCase):
    def test_lock_and_owner_paths(self):
        self.assertEqual(gr.lock_path(), os.path.abspath(self.lock))
        self.assertEqual(gr.owner_path(), str(self.tmp / "gpu" / "gpu.owner"))
        with mock.patch.dict(os.environ, {"FILM_GPU_LOCK": ""}):
            default = gr.lock_path()
        self.assertTrue(default.replace("\\", "/").endswith("out/_gpu/gpu.lock"), default)
        main = gr.main_checkout()
        self.assertTrue(default.startswith(main))
        # every worktree resolves to the main checkout: it holds the .git folder (or, outside git, this repo)
        self.assertTrue(os.path.isdir(os.path.join(main, ".git")) or main == gr.REPO, main)

    def test_label_is_safe_for_a_public_page(self):
        for raw in ("C:\\Users\\me\\scene.blend; rm -rf /", "blender render s21 --spec D:/x/y.json", "x" * 200,
                    "phượng hoàng <b>", "", None):
            s = gr.clean_label(raw)
            self.assertRegex(s, r"^[A-Za-z0-9 _.:/-]{1,60}$")
            self.assertNotIn("\\", s)
        self.assertEqual(gr.clean_label("blender render s21"), "blender render s21")
        self.assertEqual(gr.clean_label(None), "gpu-job")


class TestLock(GpuCase):
    def test_owner_file_while_held_and_gone_after(self):
        with gr.gpu_lock("blender turntable phoenix") as owner:
            data = json.loads(Path(gr.owner_path()).read_text(encoding="utf-8"))
            self.assertEqual(set(data), {"label", "pid", "since"})
            self.assertEqual(data["label"], "blender turntable phoenix")
            self.assertEqual(data["pid"], os.getpid())
            self.assertRegex(data["since"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertEqual(owner, data)
            self.assertEqual(os.environ["FILM_GPU_HELD"], str(os.getpid()))
            with gr.gpu_lock("nested") as inner:          # same process: no deadlock, no second owner
                self.assertIsNone(inner)
            self.assertEqual(json.loads(Path(gr.owner_path()).read_text())["label"], "blender turntable phoenix")
        self.assertFalse(os.path.exists(gr.owner_path()))
        self.assertNotIn("FILM_GPU_HELD", os.environ)

    def test_two_jobs_run_one_after_the_other(self):
        log = self.tmp / "times.log"
        job = ("import sys, time; f = open(sys.argv[1], 'a'); f.write(f'start {sys.argv[2]} {time.time()}\\n'); "
               "f.flush(); time.sleep(0.8); f.write(f'end {sys.argv[2]} {time.time()}\\n'); f.close()")
        procs = [subprocess.Popen([sys.executable, CLI, "--label", f"job {n}", "--", sys.executable, "-c", job,
                                   str(log), str(n)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                  env=self.child_env()) for n in (1, 2)]
        outs = [p.communicate(timeout=60) for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0], outs)
        ev = [l.split() for l in log.read_text().splitlines()]
        self.assertEqual(len(ev), 4)
        spans = {}
        for kind, n, t in ev:
            spans.setdefault(n, {})[kind] = float(t)
        a, b = sorted(spans.values(), key=lambda s: s["start"])
        self.assertLessEqual(a["end"], b["start"], f"the jobs overlapped: {ev}")
        waited = "".join(err for _, err in outs)
        self.assertRegex(waited, r"waiting for the GPU \(held by: job [12] · pid \d+ · since ")
        self.assertFalse(os.path.exists(gr.owner_path()))

    def test_exit_code_is_the_commands(self):
        r = self.cli("--label", "x", "--", *self.py("import sys; sys.exit(7)"))
        self.assertEqual(r.returncode, 7, r.stderr)
        r = self.cli("--", *self.py("print('ran')"))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ran"))

    def test_wait_timeout_runs_nothing(self):
        marker = self.tmp / "ran"
        with gr.gpu_lock("comfy run qwen-t2i"):
            t0 = time.monotonic()
            r = self.cli("--label", "late", "--wait", "0.5", "--", *self.py(f"open({str(marker)!r}, 'w')"))
            self.assertLess(time.monotonic() - t0, 20)
        self.assertEqual(r.returncode, gr.BUSY_EXIT, r.stderr)
        self.assertFalse(marker.exists())
        self.assertIn("held by: comfy run qwen-t2i", r.stderr)
        self.assertIn("was not run", r.stderr)
        with gr.gpu_lock("holder"):            # in-process: GpuBusy carries the holder
            env = self.child_env()
            code = ("import sys; sys.path.insert(0, sys.argv[1]); import gpu_run\n"
                    "try:\n  with gpu_run.gpu_lock('b', wait=0.2): print('got it')\n"
                    "except gpu_run.GpuBusy as e: print('busy', e.holder['label'])")
            r = subprocess.run([sys.executable, "-c", code, str(helpers.TOOLS)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env=env, timeout=60)
        self.assertEqual(r.stdout.strip(), "busy holder", r.stderr)

    def test_status(self):
        self.assertEqual(self.cli("status").stdout.strip(), "free")
        with gr.gpu_lock("blender render s21"):
            out = self.cli("status").stdout.strip()
        self.assertRegex(out, rf"^blender render s21 · pid {os.getpid()} · since \S+Z$")
        self.assertEqual(self.cli("status").stdout.strip(), "free")
        # a job killed hard leaves its owner file behind: the lock is free, status says so and cleans it
        os.makedirs(os.path.dirname(gr.owner_path()), exist_ok=True)
        Path(gr.owner_path()).write_text(json.dumps({"label": "dead", "pid": 1, "since": "x"}), encoding="utf-8")
        self.assertEqual(self.cli("status").stdout.strip(), "free")
        self.assertFalse(os.path.exists(gr.owner_path()))

    def test_queue_off(self):
        marker = self.tmp / "ran"
        with gr.gpu_lock("holder"):
            r = self.cli("--wait", "0.2", "--", *self.py(f"open({str(marker)!r}, 'w')"),
                         env=self.child_env(FILM_GPU_QUEUE="0"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(marker.exists())
            self.assertIn("without the GPU lock", r.stderr)
            self.assertIn("off", self.cli("status", env=self.child_env(FILM_GPU_QUEUE="0")).stdout)
        with mock.patch.dict(os.environ, {"FILM_GPU_QUEUE": "0"}):
            with gr.gpu_lock("x") as owner:
                self.assertIsNone(owner)
                self.assertFalse(os.path.exists(gr.owner_path()))

    def test_child_of_the_holder_does_not_deadlock(self):
        inner = [sys.executable, CLI, "--label", "inner", "--wait", "3", "--", *self.py("print('inner ran')")]
        r = self.cli("--label", "outer", "--", *inner)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "inner ran")
        self.assertNotIn("waiting", r.stderr)
        # a FILM_GPU_HELD that is not the holder's pid (left over, copied) does not skip the lock
        with gr.gpu_lock("real holder"):
            r = self.cli("--wait", "0.3", "--", *self.py("print('ran')"), env=self.child_env(FILM_GPU_HELD="1"))
        self.assertEqual(r.returncode, gr.BUSY_EXIT, r.stdout + r.stderr)

    def test_bad_arguments(self):
        self.assertEqual(self.cli().returncode, 2)
        self.assertEqual(self.cli("--wait", "soon", "--", "x").returncode, 2)
        self.assertEqual(self.cli("--bogus", "--", "x").returncode, 2)
        r = self.cli("--wait", "0", "--", sys.executable, "-c", "print(1)")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "1"))

    def test_default_wait_from_env(self):
        self.assertIsNone(gr.default_wait())
        with mock.patch.dict(os.environ, {"FILM_GPU_WAIT": "90"}):
            self.assertEqual(gr.default_wait(), 90.0)
        with mock.patch.dict(os.environ, {"FILM_GPU_WAIT": "soon"}):
            self.assertIsNone(gr.default_wait())


class TestStop(GpuCase):
    """Stopping gpu_run stops its command first: the GPU lock is never free while the command still runs."""

    def wait_for(self, path, timeout=30):
        deadline = time.monotonic() + timeout
        while not (path.exists() and path.read_text().strip()):
            self.assertLess(time.monotonic(), deadline, f"{path.name} never appeared")
            time.sleep(0.05)

    @unittest.skipUnless(os.name == "posix", "SIGTERM can be caught on POSIX only")
    def test_sigterm_stops_the_command_before_the_gpu_is_released(self):
        import signal
        log, ready = self.tmp / "events.log", self.tmp / "ready"
        job = ("import signal, sys, time\n"
               "def bye(*a):\n"
               "    time.sleep(0.5)\n"                       # a command that needs a moment to stop cleanly
               "    open(sys.argv[1], 'a').write(f'cmd-exit {time.time()}\\n'); sys.exit(0)\n"
               "signal.signal(signal.SIGTERM, bye)\n"
               "open(sys.argv[2], 'w').write('up')\n"
               "time.sleep(60)\n")
        first = subprocess.Popen([sys.executable, CLI, "--label", "render", "--", sys.executable, "-c", job,
                                  str(log), str(ready)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                 env=self.child_env())
        self.addCleanup(lambda: (first.poll() is None and first.kill(), first.wait()))
        self.wait_for(ready)
        nxt = subprocess.Popen([sys.executable, CLI, "--label", "next", "--", *self.py(
            f"import time; open({str(log)!r}, 'a').write(f'next-start {{time.time()}}\\n')")],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=self.child_env())
        self.addCleanup(lambda: (nxt.poll() is None and nxt.kill(), nxt.wait()))
        time.sleep(0.5)                                         # the next job is waiting for the GPU
        first.send_signal(signal.SIGTERM)
        out, err = first.communicate(timeout=60)
        self.assertEqual(first.returncode, 128 + signal.SIGTERM, err)
        self.assertIn("stopping the command before the GPU is released", err)
        nxt.communicate(timeout=60)
        ev = dict(l.split() for l in log.read_text().splitlines())
        self.assertLessEqual(float(ev["cmd-exit"]), float(ev["next-start"]), "the GPU went free only after the "
                                                                              "command had stopped")
        self.assertEqual(self.cli("status").stdout.strip(), "free")

    @unittest.skipUnless(os.name == "posix", "SIGTERM can be ignored on POSIX only")
    def test_stop_child_kills_a_command_that_ignores_terminate(self):
        p = subprocess.Popen(self.py("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                                     "print('up', flush=True); time.sleep(60)"), stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait(), p.stdout.close()))
        self.assertEqual(p.stdout.readline().strip(), "up")
        t0 = time.monotonic()
        gr.stop_child(p, grace=0.3)
        self.assertIsNotNone(p.poll())
        self.assertLess(time.monotonic() - t0, 20)

    @unittest.skipUnless(os.name == "nt", "Ctrl+Break is the Windows stop signal")
    def test_ctrl_break_stops_the_command_and_frees_the_gpu(self):
        import signal
        ready = self.tmp / "ready"
        job = f"import time; open({str(ready)!r}, 'w').write('up'); time.sleep(60)"
        p = subprocess.Popen([sys.executable, CLI, "--label", "render", "--", *self.py(job)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=self.child_env(),
                             creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        self.wait_for(ready)
        try:
            os.kill(p.pid, signal.CTRL_BREAK_EVENT)
        except OSError as e:
            self.skipTest(f"no console to send Ctrl+Break to ({e})")
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 128 + signal.SIGBREAK, err)
        self.assertEqual(self.cli("status").stdout.strip(), "free")



class QueueCase(GpuCase):
    """FIFO tickets (#90): real waiter processes on a temporary lock while the test process holds the GPU."""

    def tickets(self):
        q = Path(gr.queue_dir())
        return sorted(q.glob("*.ticket")) if q.is_dir() else []

    def wait_tickets(self, n, timeout=30):
        deadline = time.monotonic() + timeout
        while len(self.tickets()) < n:
            self.assertLess(time.monotonic(), deadline, f"{n} tickets never appeared: {self.tickets()}")
            time.sleep(0.02)

    def waiter(self, n, log, *opts, env=None):
        job = ("import sys, time; open(sys.argv[1], 'a').write(sys.argv[2] + '\\n'); time.sleep(0.2)")
        p = subprocess.Popen([sys.executable, CLI, "--label", f"w{n}", *opts, "--", sys.executable, "-c", job,
                              str(log), str(n)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                             env=env or self.child_env())
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        return p


class TestQueue(QueueCase):
    def test_waiters_get_the_gpu_in_arrival_order(self):
        log = self.tmp / "order.log"
        procs = []
        with gr.gpu_lock("blender render s21"):
            for n in (1, 2, 3):
                procs.append(self.waiter(n, log))
                self.wait_tickets(n)            # the next one starts only once this one waits in the queue
            time.sleep(0.3)
            r = self.cli("status")
        outs = [p.communicate(timeout=60) for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0, 0], outs)
        self.assertEqual(log.read_text().split(), ["1", "2", "3"])
        self.assertEqual(self.tickets(), [], "every ticket is removed once its job got the GPU")
        lines = r.stdout.splitlines()
        self.assertRegex(lines[0], r"^blender render s21 · pid \d+ · since \S+Z$", r.stdout)   # unchanged first line
        self.assertEqual(lines[1], "queue (3):")
        for n, line in enumerate(lines[2:], 1):
            self.assertRegex(line, rf"^  {n}\. w{n} · pid \d+ · waiting \d+ s$")
        self.assertRegex(outs[2][1], r"waiting for the GPU \(held by: blender render s21 · pid \d+ · since \S+; "
                                     r"place 3 of 3\)")

    def test_a_killed_waiter_leaves_the_queue(self):
        log = self.tmp / "order.log"
        with gr.gpu_lock("holder"):
            dead = self.waiter(1, log)
            self.wait_tickets(1)
            live = self.waiter(2, log)
            self.wait_tickets(2)
            dead.kill()                                      # SIGKILL / TerminateProcess: no cleanup runs
            dead.wait()
            time.sleep(gr.TICKET_GRACE + 0.2)
            out = self.cli("status").stdout
            self.assertIn("queue (1):", out)
            self.assertIn("1. w2 ", out)
            self.assertEqual(len(self.tickets()), 1, "status removed the dead ticket")
        live.communicate(timeout=60)
        self.assertEqual(live.returncode, 0)
        self.assertEqual(log.read_text().split(), ["2"])

    def test_high_priority_goes_first_but_not_past_an_aged_ticket(self):
        for cap, pause, want in (("1200", 0.0, ["2", "1"]), ("0.5", 1.0, ["1", "2"])):
            with self.subTest(cap=cap):
                log = self.tmp / f"prio-{cap}.log"
                env = self.child_env(FILM_GPU_PRIORITY_CAP=cap)
                with gr.gpu_lock("holder"):
                    normal = self.waiter(1, log, env=env)
                    self.wait_tickets(1)
                    time.sleep(pause)
                    high = self.waiter(2, log, "--priority", "high", env=env)
                    self.wait_tickets(2)
                    if cap == "1200":
                        data = json.loads(self.cli("status", "--json", env=env).stdout)
                        self.assertEqual([(t["label"], t["priority"]) for t in data["queue"]],
                                         [("w2", "high"), ("w1", "normal")])
                for p in (normal, high):
                    p.communicate(timeout=60)
                self.assertEqual(log.read_text().split(), want)

    def test_status_json_and_wait_with_a_queue(self):
        self.assertEqual(json.loads(self.cli("status", "--json").stdout), {"holder": None, "free": True, "queue": [], "slot2": None})
        log = self.tmp / "order.log"
        with gr.gpu_lock("comfy run h3-i2v", eta=2700) as owner:
            self.assertEqual(owner["eta"], 2700.0)
            w = self.waiter(1, log)
            self.wait_tickets(1)
            data = json.loads(self.cli("status", "--json").stdout)
            self.assertFalse(data["free"])
            self.assertEqual(data["holder"]["label"], "comfy run h3-i2v")
            self.assertEqual(data["holder"]["eta"], 2700.0)
            self.assertEqual(len(data["queue"]), 1)
            self.assertEqual(set(data["queue"][0]), {"label", "pid", "since", "waited_s", "priority", "light"})
            self.assertIn("estimate: ~45 min", self.cli("status").stdout)
            marker = self.tmp / "ran"
            r = self.cli("--label", "late", "--wait", "0.5", "--", *self.py(f"open({str(marker)!r}, 'w')"))
            self.assertEqual(r.returncode, gr.BUSY_EXIT, r.stderr)
            self.assertIn("place 2 of 2", r.stderr)
            self.assertFalse(marker.exists())
            self.assertEqual(len(self.tickets()), 1, "the late job's ticket is gone, w1 still waits")
        w.communicate(timeout=60)
        self.assertEqual(self.tickets(), [])
        self.assertEqual(self.cli("status", "--bogus").returncode, 2)

    def test_in_process_queue_order_and_cleanup(self):
        self.assertEqual(gr.queue_list(), [])
        t = gr.Ticket(gr.lock_path(), "C:\\path\\job; rm", "high")
        try:
            q = gr.queue_list()
            self.assertEqual(len(q), 1)
            self.assertEqual(q[0]["priority"], "high")
            self.assertRegex(q[0]["label"], r"^[A-Za-z0-9 _.:/-]+$")
            # another file name in the folder is ignored; a dead ticket (nobody holds its byte) is removed
            Path(gr.queue_dir(), "notes.txt").write_text("x")
            dead = Path(gr.queue_dir(), f"{time.time_ns() - 10**10:020d}-1-abcdef.ticket")
            dead.write_text(json.dumps({"label": "dead"}))
            self.assertEqual([x["label"] for x in gr.queue_list()], [q[0]["label"]])
            self.assertFalse(dead.exists())
        finally:
            t.close()
        self.assertEqual(gr.queue_list(), [])

    def test_arrival_order_survives_a_clock_step_back(self):
        # #234 ("place 1 of 2" for the job that came second): the stamp in the ticket's name orders the queue, and
        # it came from the wall clock alone; a step back (WSL2 time sync) put the later job first
        first = gr.Ticket(gr.lock_path(), "first")
        self.addCleanup(first.close)
        with mock.patch.object(gr.time, "time_ns", lambda: first.t_ns - 3 * 10**9):
            late = gr.Ticket(gr.lock_path(), "late")
            self.addCleanup(late.close)
            self.assertGreater(late.t_ns, first.t_ns)
            self.assertEqual([t["label"] for t in gr._scan_queue(gr.lock_path(), own=late.path)], ["first", "late"])
        self.assertEqual([t["label"] for t in gr.queue_list()], ["first", "late"])

    def test_a_ticket_ahead_of_the_clock_gets_no_grace(self):
        qdir = Path(gr.queue_dir())
        qdir.mkdir(parents=True)
        dead = qdir / f"{time.time_ns() + 3600 * 10**9:020d}-1-abcdef.ticket"
        dead.write_text(json.dumps({"label": "dead"}))
        self.assertEqual(gr.queue_list(), [], "nobody holds its byte: it must not wait for the clock to catch up")
        self.assertFalse(dead.exists())
        live = gr.Ticket(gr.lock_path(), "live", t_ns=time.time_ns() + 3600 * 10**9)
        self.addCleanup(live.close)
        self.assertEqual([t["label"] for t in gr.queue_list()], ["live"], "a held one stays")

    def test_a_waiter_whose_ticket_vanished_keeps_its_place(self):
        log = self.tmp / "order.log"
        with gr.gpu_lock("holder"):
            w1 = self.waiter(1, log)
            self.wait_tickets(1)
            w2 = self.waiter(2, log)
            self.wait_tickets(2)
            first = self.tickets()[0]
            stamp = first.name.split("-")[0]
            if os.name == "nt":
                self.skipTest("an open ticket cannot be removed on Windows")
            first.unlink()                          # what a scanner does to a ticket it takes for dead
            deadline = time.monotonic() + 30
            while not (len(self.tickets()) == 2 and first not in self.tickets()):
                self.assertLess(time.monotonic(), deadline, "w1 never took a new ticket")
                time.sleep(0.05)
            self.assertEqual(self.tickets()[0].name.split("-")[0], stamp, "the new ticket carries the old stamp")
        for w in (w1, w2):
            w.communicate(timeout=60)
        self.assertEqual(log.read_text().split(), ["1", "2"])

    def test_bridge_shaped_calls(self):
        """D:/Projects/Danny/.gpu_run.py loads this module by path and calls exactly these."""
        self.assertFalse(gr.held_by_parent())
        out = self.tmp / "bridge"
        code = gr.main(["--label", "bridge job", "--", *self.py(f"open({str(out)!r}, 'w').write('ok')")])
        self.assertEqual(code, 0)
        self.assertEqual(out.read_text(), "ok")

    def test_pid_file_while_it_runs(self):
        pid_file = self.tmp / "pids" / "job.pid"
        r = self.cli("--pid-file", str(pid_file), "--", *self.py(
            f"import os; print(open({str(pid_file)!r}).read().strip(), os.getppid())"))
        self.assertEqual(r.returncode, 0, r.stderr)
        got, parent = r.stdout.split()
        self.assertEqual(got, parent)
        self.assertFalse(pid_file.exists(), "removed at the end")
        r = self.cli("--pid-file", str(pid_file), "--", *self.py("import sys; sys.exit(3)"))
        self.assertEqual(r.returncode, 3)
        self.assertFalse(pid_file.exists())

    def test_new_options_parse(self):
        self.assertEqual(self.cli("--priority", "urgent", "--", "x").returncode, 2)
        self.assertEqual(self.cli("--cwd", str(self.tmp / "nowhere"), "--", "x").returncode, 2)
        self.assertEqual(self.cli("--pid-file").returncode, 2)
        r = self.cli("--cwd", str(self.tmp), "--priority=high", "--", *self.py("import os; print(os.getcwd())"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.path.realpath(r.stdout.strip()), os.path.realpath(str(self.tmp)))


class TestResolve(unittest.TestCase):
    """#107: on Windows `bash x.sh` from a Windows Python starts WSL's System32\\bash.exe, which cannot see D:/."""
    GIT = r"C:\Program Files\Git\cmd\git.exe"
    BASH = r"C:\Program Files\Git\bin\bash.exe"

    def resolve(self, cmd, files=(), which=None, env=None):
        said = []
        norm = lambda p: os.path.normpath(p.replace("\\", "/")).lower()
        have = {norm(f) for f in files}
        which = which or {"git": self.GIT, "bash": r"C:\Windows\System32\bash.exe"}
        out = gr.resolve_command(cmd, nt=True, which=lambda n: which.get(n), isfile=lambda p: norm(p) in have,
                                 env=env or {}, say=said.append)
        return out, said

    def test_bare_bash_and_sh_become_git_bash(self):
        for exe in ("bash", "bash.exe", "sh", "BASH"):
            with self.subTest(exe=exe):
                out, said = self.resolve([exe, "x.sh", "a"], files=[self.BASH])
                self.assertEqual(out[1:], ["x.sh", "a"])
                self.assertEqual(out[0].lower(), self.BASH.lower())
                self.assertIn("Git Bash; WSL bash cannot see D:/", said[0])

    def test_film_git_bash_wins(self):
        mine = r"D:\tools\Git\bin\bash.exe"
        out, _ = self.resolve(["bash", "x.sh"], files=[self.BASH, mine], env={"FILM_GIT_BASH": mine})
        self.assertEqual(out[0], mine)

    def test_wsl_is_refused(self):
        for cmd in ([r"C:\Windows\System32\bash.exe", "x.sh"], ["C:/Windows/system32/bash.exe", "x.sh"],
                    ["wsl.exe", "bash", "x.sh"], ["wsl", "-e", "x"],
                    [r"C:\Users\me\AppData\Local\Microsoft\WindowsApps\bash.exe"]):
            with self.subTest(cmd=cmd), self.assertRaises(gr.Refused) as cm:
                self.resolve(cmd, files=[self.BASH])
            self.assertIn("Program Files/Git/bin/bash.exe", str(cm.exception))
        with self.assertRaises(gr.Refused):                  # bare bash, no Git Bash anywhere: only WSL's
            self.resolve(["bash", "x.sh"], which={"bash": r"C:\Windows\System32\bash.exe"})

    def test_other_commands_and_posix_unchanged(self):
        self.assertEqual(self.resolve(["python", "x.py"], files=[self.BASH])[0], ["python", "x.py"])
        self.assertEqual(self.resolve([self.BASH, "x.sh"])[0], [self.BASH, "x.sh"])
        self.assertEqual(gr.resolve_command(["bash", "x.sh"], nt=False), ["bash", "x.sh"])
        # no Git Bash but a non-WSL bash on PATH (MSYS2): used as found
        out, _ = self.resolve(["bash", "x.sh"], which={"bash": r"C:\msys64\usr\bin\bash.exe"})
        self.assertEqual(out[0], r"C:\msys64\usr\bin\bash.exe")


class TestBlenderPlan(helpers.TmpDirCase, unittest.TestCase):
    """#99: a Blender child never writes to the root of C: through relative paths."""
    ps = helpers.load("pathsafe.py", "film_pathsafe_gpu")
    BL = r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"

    def setUp(self):
        super().setUp()
        self.cwd_dir = str(self.tmp / "blcwd")
        p = mock.patch.dict(os.environ, {"FILM_BLENDER_CWD": self.cwd_dir})
        p.start()
        self.addCleanup(p.stop)
        guard = self.tmp / "pathguard.py"               # tools/blender/pathguard.py (#99) may not exist yet
        guard.write_text("# guard\n", encoding="utf-8")
        g = mock.patch.object(gr, "PATHGUARD", str(guard))
        g.start()
        self.addCleanup(g.stop)

    def test_missing_guard_is_not_injected_and_warned(self):
        with mock.patch.object(gr, "PATHGUARD", str(self.tmp / "nope" / "pathguard.py")):
            (cmd, _), said = self.plan([self.BL, "-b", "-P", r"D:\x.py"])
            self.assertEqual(cmd, [self.BL, "-b", "-P", r"D:\x.py"], "a missing -P file is never handed to Blender")
            self.assertTrue(any("pathguard.py is missing (#99)" in m for m in said), said)
            (cmd, _), said = self.plan([self.BL, r"D:\gui.blend"])
            self.assertEqual(said, [], "not background: no guard, no warning")

    def plan(self, cmd, cwd=None, here=r"C:\Users\ADMIN", env=None):
        said = []
        out = gr.plan_command(cmd, cwd, nt=True, getcwd=lambda: here, sysdrive="C:", ps=self.ps, env=env or {},
                              which=lambda n: None, isfile=lambda p: False, say=said.append)
        return out, said

    def test_relative_args_from_c_are_refused(self):
        for cmd in ([self.BL, "-b", "scene.blend", "-P", r"D:\lab\x.py"], [self.BL, "-b", "-P", "tmp/run.py"],
                    ["blender", "-b", "-o", r"\out\frame_####"]):
            with self.subTest(cmd=cmd), self.assertRaises(gr.Refused) as cm:
                self.plan(cmd)
            self.assertIn("absolute paths on D:", str(cm.exception))
        with self.assertRaises(gr.Refused):                  # --cwd on C: does not help
            self.plan([self.BL, "-b", "scene.blend"], cwd=r"C:\Temp")

    def test_absolute_args_from_c_run_in_the_blender_cwd_with_the_guard(self):
        (cmd, cwd), _ = self.plan([self.BL, "-b", r"D:\lab\s.blend", "-P", r"D:\lab\x.py", "--", "--out", r"D:\o"])
        self.assertEqual(cwd, self.cwd_dir)
        self.assertEqual(cmd, [self.BL, "-b", r"D:\lab\s.blend", "-P", gr.PATHGUARD, "-P", r"D:\lab\x.py", "--",
                               "--out", r"D:\o"])
        (cmd, _), _ = self.plan([self.BL, "--background", "--factory-startup", "-P", r"D:\x.py"])
        self.assertEqual(cmd[:4], [self.BL, "--background", "-P", gr.PATHGUARD])
        (cmd, _), _ = self.plan([self.BL, r"D:\gui.blend"])                 # not background: no guard
        self.assertNotIn(gr.PATHGUARD, cmd)
        (cmd, _), _ = self.plan([self.BL, "-b", "-P", r"D:\x.py"], env={"FILM_BLENDER_GUARD": "0"})
        self.assertNotIn(gr.PATHGUARD, cmd)
        (cmd, _), _ = self.plan([self.BL, "-b", "-P", r"D:\x.py", "--", "-b"])    # a script's own -b is not Blender's
        self.assertEqual(cmd.count(gr.PATHGUARD), 1)
        self.assertEqual(cmd.index(gr.PATHGUARD), 3)

    def test_cwd_on_d_is_honoured_and_relative_args_allowed_there(self):
        (cmd, cwd), _ = self.plan([self.BL, "-b", "scene.blend"], cwd=r"D:\lab\work")
        self.assertEqual(cwd, r"D:\lab\work")
        (cmd, cwd), _ = self.plan([self.BL, "-b", "scene.blend"], here=r"D:\lab")
        self.assertIsNone(cwd, "from D: Blender runs where it was started")

    def test_other_commands_only_warn(self):
        (cmd, cwd), said = self.plan(["python", "tools/x.py", "--out", "renders/a.png"])
        self.assertEqual((cmd, cwd), (["python", "tools/x.py", "--out", "renders/a.png"], None))
        self.assertIn("WARNING: relative paths tools/x.py, renders/a.png", said[0])
        _, said = self.plan(["python", r"D:\x.py"])
        self.assertEqual(said, [])

    def test_main_refuses_before_any_ticket_or_lock(self):
        lock = self.tmp / "gpu" / "gpu.lock"
        real = gr.plan_command
        with mock.patch.dict(os.environ, {"FILM_GPU_LOCK": str(lock)}), \
                mock.patch.object(gr, "plan_command", lambda cmd, cwd=None: real(
                    cmd, cwd, nt=True, getcwd=lambda: r"C:\Users\x", sysdrive="C:", ps=self.ps, env={},
                    which=lambda n: None, isfile=lambda p: False)):
            for cmd in ([r"C:\Windows\System32\bash.exe", "x.sh"], [self.BL, "-b", "rel.blend"]):
                code, out, err = helpers.run_main(gr.main, ["--label", "x", "--", *cmd])
                self.assertEqual(code, 2, err)
                self.assertIn("refused", err)
                self.assertIn("nothing was run", err)
        self.assertFalse(lock.exists(), "no lock file")
        self.assertFalse((self.tmp / "gpu" / "queue").exists(), "no ticket")

    def test_cuda_env_refusal_runs_nothing(self):
        lock = self.tmp / "gpu" / "gpu.lock"
        fake = mock.MagicMock()
        fake.Refused = type("Refused", (Exception,), {})
        fake.require.side_effect = fake.Refused("spconv-cu126 is built for CUDA 12.6; sm_120 needs 12.8")
        marker = self.tmp / "ran"
        with mock.patch.dict(os.environ, {"FILM_GPU_LOCK": str(lock)}), \
                mock.patch.object(gr, "_load_sibling", lambda name: fake if name == "cuda_check" else None):
            code, _, err = helpers.run_main(gr.main, ["--cuda-env", "/venv/python", "--", sys.executable, "-c",
                                                      f"open({str(marker)!r}, 'w')"])
        self.assertEqual(code, 2, err)
        self.assertIn("spconv-cu126", err)
        self.assertFalse(marker.exists())
        self.assertFalse(lock.exists())
        fake.require.assert_called_once_with("/venv/python")

if __name__ == "__main__":
    unittest.main()


class TestLightQueue(QueueCase):
    """Light slot + FIFO queue (merged 2026-12-01): a light job never jumps a heavy job waiting in the queue."""

    def test_light_does_not_jump_a_waiting_heavy_job(self):
        smi = {"FILM_GPU_FAKE_SMI": "12000,16303,40"}
        log = self.tmp / "order.log"
        with mock.patch.dict(os.environ, smi):
            with gr.gpu_lock("clip a", light=True, vram=4):
                heavy = self.waiter(1, log, "--wait", "30", env=self.child_env(**smi))
                self.wait_tickets(1)
                r = self.cli("--label", "clip b", "--light", "--vram", "4", "--wait", "1", "--",
                             *self.py("print('ran')"), env=self.child_env(**smi))
                self.assertEqual(r.returncode, gr.BUSY_EXIT, r.stdout + r.stderr)
                q = gr.queue_list()
                self.assertEqual([(t["label"], t["light"]) for t in q], [("w1", False)])
        out = heavy.communicate(timeout=60)
        self.assertEqual(heavy.returncode, 0, out)
        self.assertEqual(log.read_text().split(), ["1"])

    def test_light_behind_light_may_share(self):
        smi = {"FILM_GPU_FAKE_SMI": "12000,16303,40"}
        log = self.tmp / "order.log"
        with mock.patch.dict(os.environ, smi):
            with gr.gpu_lock("clip a", light=True, vram=4):
                first = self.waiter(1, log, "--light", "--vram", "4", "--wait", "30", env=self.child_env(**smi))
                out = first.communicate(timeout=60)
                self.assertEqual(first.returncode, 0, out)
                self.assertIn("slot 2", out[1])


class TestSlot2Only(GpuCase):
    """Review fixes (2026-12-01): slot 2 busy while slot 1 is free."""

    def hold_slot2(self):
        f2 = gr._open(gr.lock2_path())
        self.assertTrue(gr._try_lock(f2))
        gr._write_owner(gr.lock_path(), "clip b", True, 6.0, path=gr.owner2_path())
        self.addCleanup(lambda: (gr._remove_owner(None, gr.owner2_path()), gr._unlock(f2), f2.close()))

    def test_light_checks_room_before_taking_slot1_next_to_slot2(self):
        self.hold_slot2()
        r = self.cli("--light", "--vram", "6", "--wait", "1", "--", *self.py("print('ran')"),
                     env=self.child_env(FILM_GPU_FAKE_SMI="7000,16303,40"))
        self.assertEqual(r.returncode, gr.BUSY_EXIT, r.stdout + r.stderr)          # 6.8 GB free < 6 + 3
        r = self.cli("--light", "--vram", "4", "--wait", "5", "--", *self.py("print('ran')"),
                     env=self.child_env(FILM_GPU_FAKE_SMI="12000,16303,40"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_heavy_giving_up_on_slot2_leaves_no_owner(self):
        self.hold_slot2()
        with self.assertRaises(gr.GpuBusy):
            with gr.gpu_lock("heavy", wait=0.3, quiet=True):
                pass
        self.assertIsNone(gr.read_owner())
        self.assertTrue(gr.status()[1], "slot 1 is free again")

    def test_status_is_not_free_while_slot2_runs(self):
        self.hold_slot2()
        data = json.loads(self.cli("status", "--json").stdout)
        self.assertFalse(data["free"])
        self.assertEqual(data["slot2"]["label"], "clip b")
        out = self.cli("status").stdout.splitlines()
        self.assertEqual(out[0], "free slot 1 (a light job runs in slot 2)")
        self.assertTrue(out[1].startswith("slot 2: clip b"))


class TestLightSlot(GpuCase):
    """Second slot for light jobs (2026-11-30): gated by holder kind, free VRAM, temperature and declared size."""

    def test_light_shares_with_light_when_gates_pass(self):
        with mock.patch.dict(os.environ, {"FILM_GPU_FAKE_SMI": "12000,16303,40"}):
            with gr.gpu_lock("clip a", light=True, vram=4) as a:
                self.assertTrue(gr.read_owner()["light"])
                ok, why = gr.light_gate(4)
                self.assertTrue(ok, why)
                r = self.cli("--label", "clip b", "--light", "--vram", "4", "--wait", "5", "--",
                             *self.py("print('ran')"), env=self.child_env(FILM_GPU_FAKE_SMI="12000,16303,40"))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("ran", r.stdout)
                self.assertIn("slot 2", r.stderr)

    def test_heavy_holder_blocks_light(self):
        with mock.patch.dict(os.environ, {"FILM_GPU_FAKE_SMI": "12000,16303,40"}):
            with gr.gpu_lock("cycles film"):
                ok, why = gr.light_gate(4)
                self.assertFalse(ok)
                self.assertIn("heavy", why)
                r = self.cli("--light", "--vram", "4", "--wait", "1", "--", *self.py("print('ran')"),
                             env=self.child_env(FILM_GPU_FAKE_SMI="12000,16303,40"))
                self.assertEqual(r.returncode, gr.BUSY_EXIT)

    def test_gates_vram_temp_size(self):
        with gr.gpu_lock("clip a", light=True, vram=4):
            with mock.patch.dict(os.environ, {"FILM_GPU_FAKE_SMI": "6000,16303,40"}):
                self.assertIn("free VRAM", gr.light_gate(4)[1])          # 5.9 GB < 4 + 3
            with mock.patch.dict(os.environ, {"FILM_GPU_FAKE_SMI": "12000,16303,85"}):
                self.assertIn("C >=", gr.light_gate(4)[1])
            self.assertIn("not a light job", gr.light_gate(12)[1])
            with mock.patch.dict(os.environ, {"FILM_GPU_FAKE_SMI": "garbage"}):
                self.assertIn("unreadable", gr.light_gate(4)[1])

    def test_heavy_waits_for_slot2(self):
        with mock.patch.dict(os.environ, {"FILM_GPU_FAKE_SMI": "12000,16303,40"}):
            with gr.gpu_lock("clip a", light=True, vram=4):
                env = self.child_env(FILM_GPU_FAKE_SMI="12000,16303,40")
                code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import gpu_run\n"
                        "with gpu_run.gpu_lock('clip b', light=True, vram=4) as o: print('slot', o.get('slot')); time.sleep(3)")
                p = subprocess.Popen([sys.executable, "-c", code, str(helpers.TOOLS)], stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=env)
                time.sleep(1.5)
            # slot 1 is free now but slot 2 is busy: a heavy job must wait for it
            r = self.cli("--wait", "0.8", "--", *self.py("print('heavy ran')"), env=self.child_env())
            self.assertEqual(r.returncode, gr.BUSY_EXIT, r.stdout + r.stderr)
            out, _ = p.communicate(timeout=30)
            self.assertIn("slot 2", out)
