"""tools/blender/mcp_session.py (#232): per-agent headless Blender MCP sessions. A fake Blender (a TCP listener) and a
fake blender-mcp stdio server stand in for the real ones; the ports are a free range picked per test, never
9881-9889 (a real session of the lab may be running there)."""
import json
import os
import socket
import sys
import time
import unittest
from unittest import mock

import helpers

FIX = helpers.FIX / "mcp_session"
FAKE_BLENDER = str(FIX / "fake_blender.py")
FAKE_SERVER = str(FIX / "fake_mcp_server.py")


def free_range(n=9):
    """n consecutive ports nobody listens on."""
    for base in range(23000 + (os.getpid() * 13) % 9000, 60000, 17):
        socks = []
        try:
            for p in range(base, base + n):
                s = socket.socket()
                socks.append(s)
                s.bind(("127.0.0.1", p))
            return tuple(range(base, base + n))
        except OSError:
            continue
        finally:
            for s in socks:
                s.close()
    raise RuntimeError("no free port range")


class SessionCase(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bl = helpers.load("blender/blender.py", "film_blender_cli_mcp_session")
        self.ms = next(m for m in self.bl._cli_modules() if m.__name__.endswith("mcp_session"))
        self.ports = free_range()
        addon = self.tmp / "addon"
        addon.mkdir()
        (addon / "__init__.py").write_text("", encoding="utf-8")
        self.env = {"FILM_MCP_DIR": str(self.tmp / "sessions"), "FILM_BLENDER_MCP_ADDON": str(addon),
                    "FILM_BLENDER_MCP_CMD": f'"{sys.executable}" "{FAKE_SERVER}"', "FILM_AGENT": "alpha",
                    "FAKE_BLENDER_MODE": "ok", "FILM_MCP_IDLE_MAX_H": "6"}
        real = self.ms.session_command
        self.commands = []

        def fake_command(blender, port, blend=None, env=None):
            cmd = real(blender, port, blend, env)
            self.commands.append(cmd)
            return [sys.executable, FAKE_BLENDER] + cmd[1:]

        for p in (mock.patch.dict(os.environ, self.env),
                  mock.patch.object(self.ms, "PORTS", self.ports),
                  mock.patch.object(self.ms, "session_command", fake_command),
                  mock.patch.object(self.bl, "blender_or_fail", lambda dry: "blender"),
                  mock.patch.object(self.bl, "check_outputs", lambda a: None)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.kill_all)

    def kill_all(self):
        for st in self.ms.states():
            if st.get("pid"):
                self.ms.kill_pid(st["pid"])
                self.ms.wait_gone(st["pid"], 10)

    def run_cli(self, *argv, agent=None):
        with mock.patch.dict(os.environ, {"FILM_AGENT": agent} if agent else {}):
            return helpers.run_main(self.bl.main, ["mcp-session", *argv])

    def start(self, *argv, agent=None):
        rc, out, err = self.run_cli("start", "--wait", "20", *argv, agent=agent)
        self.assertEqual(rc, 0, out + err)
        return out


class TestPorts(SessionCase):
    def test_owner_port_and_ports_outside_the_range_are_refused(self):
        self.assertIn("owner's Blender GUI", self.ms.check_port(9876))
        self.assertIsNotNone(self.ms.check_port(self.ports[0] - 1))
        self.assertIsNone(self.ms.check_port(self.ports[0]))
        for cmd in ("start", "call", "stop"):
            rc, out, err = self.run_cli(cmd, "--port", "9876")
            self.assertEqual(rc, 2, cmd)
            self.assertIn("owner's Blender GUI", err)
        self.assertEqual(self.commands, [], "nothing was started")
        self.assertEqual(self.ms.states(), [])

    def test_the_real_range_never_holds_the_owner_port(self):
        real = helpers.load("blender/mcp_session.py", "film_mcp_session_real")
        self.assertEqual(real.PORTS, tuple(range(9881, 9890)))
        self.assertNotIn(real.OWNER_PORT, real.PORTS)
        self.assertEqual(real.OWNER_PORT, 9876)

    def test_the_claim_is_exclusive(self):
        self.assertTrue(self.ms.claim(self.ports[0], "alpha"))
        self.assertFalse(self.ms.claim(self.ports[0], "beta"))
        self.assertEqual(self.ms.read_state(self.ports[0])["agent"], "alpha")

    def test_agent_names(self):
        self.assertEqual(self.ms.agent_name(None, {"FILM_AGENT": "w4-infra"}), "w4-infra")
        self.assertEqual(self.ms.agent_name(None, {}), "main")
        self.assertEqual(self.ms.agent_name("x.1", {"FILM_AGENT": "y"}), "x.1")
        with self.assertRaises(ValueError):
            self.ms.agent_name("../evil", {})
        rc, _, err = self.run_cli("start", "--agent", "a b")
        self.assertEqual(rc, 2)

    def test_the_command_guards_before_the_mcp_command(self):
        real = helpers.load("blender/mcp_session.py", "film_mcp_session_cmd")
        cmd = real.session_command("blender", 9883, None, env={})
        self.assertEqual(cmd[:2], ["blender", "--background"])
        self.assertEqual(cmd[-3:], ["blender_mcp", "--port", "9883"])
        scripts = [os.path.basename(cmd[i + 1]) for i, t in enumerate(cmd) if t == "-P"]
        self.assertEqual(scripts, ["pathguard.py", "mcp_guard.py"])
        self.assertLess(cmd.index("-P"), cmd.index("--command"), "--command takes every later argument")
        self.assertIn("--online-mode", cmd)
        off = real.session_command("blender", 9883, "a.blend", env={"FILM_BLENDER_GUARD": "0"})
        self.assertTrue(off[2].endswith("a.blend"))
        self.assertEqual([os.path.basename(off[i + 1]) for i, t in enumerate(off) if t == "-P"], ["mcp_guard.py"])

    def test_dry_run_prints_the_command_and_starts_nothing(self):
        rc, out, _ = self.run_cli("start", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("--command blender_mcp --port", out)
        self.assertEqual(self.ms.states(), [])


class TestStart(SessionCase):
    def test_ready_is_a_tcp_connect_and_each_agent_gets_its_own_port(self):
        with mock.patch.dict(os.environ, {"FAKE_BLENDER_MODE": "slow"}):
            out = self.start()
        self.assertIn(f"port {self.ports[0]} ready", out)
        st = self.ms.read_state(self.ports[0])
        self.assertEqual(st["agent"], "alpha")
        self.assertTrue(self.ms.pid_alive(st["pid"]))
        self.assertTrue(self.ms.port_open(self.ports[0]))
        self.assertFalse(st["allow_render"])
        self.assertTrue(os.path.isfile(st["log"]))
        self.assertIn("render off", helpers.Path(st["log"]).read_text(encoding="utf-8"))

        rc, _, err = self.run_cli("start", "--wait", "20")
        self.assertEqual(rc, 2, "one session per agent")
        self.assertIn(f"already has a session on port {self.ports[0]}", err)

        blocker = socket.socket()                       # a listener nobody registered: port 2 of the range
        blocker.bind(("127.0.0.1", self.ports[1]))
        blocker.listen(64)                              # every probe stays in the backlog: room for all
        self.addCleanup(blocker.close)
        out = self.start("--allow-render", agent="beta")
        self.assertIn(f"port {self.ports[2]} ready", out, "the unmanaged listener's port is skipped")
        self.assertTrue(self.ms.read_state(self.ports[2])["allow_render"])

        rc, out, _ = self.run_cli("list", "--json")
        rows = {r["port"]: r for r in json.loads(out)["sessions"]}
        self.assertEqual(rows[self.ports[0]]["agent"], "alpha")
        self.assertEqual(rows[self.ports[1]]["state"], "unmanaged")
        self.assertEqual(rows[self.ports[2]]["render"], "preview")
        rc, out, _ = self.run_cli("list")
        self.assertIn("left alone", out)

        rc, _, err = self.run_cli("start", "--port", str(self.ports[1]), "--wait", "5", agent="gamma")
        self.assertEqual(rc, 2)
        self.assertIn("is taken", err)

    def test_blender_that_exits_frees_the_port(self):
        with mock.patch.dict(os.environ, {"FAKE_BLENDER_MODE": "exit"}):
            rc, _, err = self.run_cli("start", "--wait", "20")
        self.assertEqual(rc, 1)
        self.assertIn("exited with 3", err)
        self.assertIn("fake start failure", err, "the log tail is shown")
        self.assertEqual(self.ms.states(), [])

    def test_blender_that_never_listens_is_killed(self):
        seen = []
        real = self.ms.SPAWN

        def spawn(*a):
            proc = real(*a)
            seen.append(proc)
            return proc

        with mock.patch.dict(os.environ, {"FAKE_BLENDER_MODE": "silent"}), mock.patch.object(self.ms, "SPAWN", spawn):
            rc, _, err = self.run_cli("start", "--wait", "1.5")
        self.assertEqual(rc, 1)
        self.assertIn("not listening after 1.5 s", err)
        self.assertEqual(self.ms.states(), [])
        self.assertIsNotNone(seen[0].poll(), "the Blender that never listened was stopped")

    def test_no_free_port(self):
        for p in self.ports:
            self.ms.claim(p, f"agent{p}")
        rc, _, err = self.run_cli("start", agent="late")
        self.assertEqual(rc, 2)
        self.assertIn("no free port", err)

    def test_missing_addon_is_refused(self):
        with mock.patch.dict(os.environ, {"FILM_BLENDER_MCP_ADDON": str(self.tmp / "none")}):
            rc, _, err = self.run_cli("start")
        self.assertEqual(rc, 2)
        self.assertIn("add-on", err)


class TestCall(SessionCase):
    def test_call_reaches_the_agents_port(self):
        self.start()
        rc, out, err = self.run_cli("call", "--code", "result = {'n': 1}")
        self.assertEqual(rc, 0, err)
        body = json.loads(out)
        self.assertEqual(body["port"], str(self.ports[0]))
        self.assertEqual(body["tool"], "execute_blender_code")
        self.assertEqual(body["code"], "result = {'n': 1}")
        code = self.tmp / "step.py"
        code.write_text("x = 2\n", encoding="utf-8")
        rc, out, _ = self.run_cli("call", "--code-file", str(code))
        self.assertEqual(json.loads(out)["code"], "x = 2\n")
        rc, out, _ = self.run_cli("call", "get_objects_summary", '{"a": 1}')
        self.assertEqual(json.loads(out)["tool"], "get_objects_summary")
        st = self.ms.read_state(self.ports[0])
        self.assertEqual(st["calls"], 3)
        self.assertIsNotNone(st["last_call"])

    def test_code_that_raises_is_exit_1(self):
        self.start()
        rc, out, _ = self.run_cli("call", "--code", "RAISE")
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["status"], "error")

    def test_render_calls_are_refused_before_they_are_sent(self):
        self.start()
        for code in ("bpy.ops.render.render(write_still=True)", "bpy.ops.render.opengl()",
                     "bpy.ops.object.bake(type='DIFFUSE')", "import bpy\nbpy.ops . render . render()"):
            rc, out, err = self.run_cli("call", "--code", code)
            self.assertEqual(rc, 2, code)
            self.assertEqual(out, "", "nothing was sent")
        for tool in ("render_viewport_to_path", "get_screenshot_of_window_as_image"):
            rc, _, err = self.run_cli("call", tool)
            self.assertEqual(rc, 2, tool)
        rc, _, _ = self.run_cli("call", "--code", "scene.render.resolution_x = 960")
        self.assertEqual(rc, 0, "render settings are not a render")
        self.assertEqual(self.ms.read_state(self.ports[0])["calls"], 1)

    def test_cli_tools_aliases_and_guard_handlers_are_refused(self):
        f = self.ms.render_call_refusal
        # *_for_cli starts another Blender without any of the session's guards: never sent, whatever the session
        for allow in (False, True):
            self.assertIn("another Blender", f("execute_blender_code_for_cli", {"code": "print(1)"}, allow))
        # an alias of bpy.ops must not get a render or a bake through
        self.assertIn("renders", f("execute_blender_code", {"code": "o = bpy.ops; o.render.render()"}, False))
        self.assertIn("bakes", f("execute_blender_code", {"code": "o = bpy.ops\no.object.bake(type='DIFFUSE')"}, True))
        self.assertIn("handlers", f("execute_blender_code",
                                    {"code": "bpy.app.handlers.render_init.clear()"}, True))
        self.assertIsNone(f("execute_blender_code", {"code": "bpy.context.scene.render.resolution_x = 64"}, False))
        self.assertIsNone(f("execute_blender_code", {"code": "bpy.ops.mesh.primitive_cube_add()"}, False))

    def test_allow_render_still_refuses_bakes_and_window_tools(self):
        f = self.ms.render_call_refusal
        self.assertIsNone(f("execute_blender_code", {"code": "bpy.ops.render.render()"}, True))
        self.assertIsNone(f("render_viewport_to_path", {}, True))
        self.assertIn("bakes", f("execute_blender_code", {"code": "bpy.ops.object.bake()"}, True))
        self.assertIn("window", f("get_screenshot_of_window_as_json", {}, True))
        self.assertIn("--allow-render", f("execute_blender_code", {"code": "bpy.ops.render.render()"}, False))

    def test_timeout_stops_the_session(self):
        self.start()
        pid = self.ms.read_state(self.ports[0])["pid"]
        t0 = time.monotonic()
        rc, _, err = self.run_cli("call", "--timeout", "1.5", "--code", "SLEEP")
        self.assertEqual(rc, 124, err)
        self.assertLess(time.monotonic() - t0, 30)
        self.assertIn("session was stopped", err)
        self.assertTrue(self.ms.wait_gone(pid, 10))
        self.assertEqual(self.ms.states(), [])

    def test_keep_on_timeout_leaves_the_session(self):
        self.start()
        pid = self.ms.read_state(self.ports[0])["pid"]
        rc, _, err = self.run_cli("call", "--timeout", "1.5", "--keep-on-timeout", "--code", "SLEEP")
        self.assertEqual(rc, 124)
        self.assertTrue(self.ms.pid_alive(pid))
        self.assertEqual(len(self.ms.states()), 1)

    def test_timeout_limits(self):
        self.start()
        for bad in ("0", "301"):
            rc, _, err = self.run_cli("call", "--timeout", bad, "--code", "x")
            self.assertEqual(rc, 2, bad)

    def test_no_session_and_foreign_sessions(self):
        rc, _, err = self.run_cli("call", "--code", "x")
        self.assertEqual(rc, 2)
        self.assertIn("no running session", err)
        self.start()
        rc, _, err = self.run_cli("call", "--port", str(self.ports[0]), "--code", "x", agent="beta")
        self.assertEqual(rc, 2)
        self.assertIn("belongs to agent alpha", err)
        rc, out, _ = self.run_cli("call", "--port", str(self.ports[0]), "--force", "--code", "x", agent="beta")
        self.assertEqual(rc, 0)

    def test_session_that_died_is_reported_and_dropped(self):
        self.start()
        st = self.ms.read_state(self.ports[0])
        self.ms.kill_pid(st["pid"])
        self.ms.wait_gone(st["pid"], 10)
        with open(st["log"], "a", encoding="utf-8") as f:
            f.write("film-mcp-session: refused: this MCP session does not render\n")
        rc, _, err = self.run_cli("call", "--code", "x")
        self.assertEqual(rc, 2)
        self.assertIn("is gone", err)
        self.assertIn("does not render", err, "the guard's reason from the log")
        self.assertEqual(self.ms.states(), [])


class TestStopAndOrphans(SessionCase):
    def test_stop_kills_only_the_own_session(self):
        self.start()
        self.start(agent="beta")
        pa = self.ms.read_state(self.ports[0])["pid"]
        pb = self.ms.read_state(self.ports[1])["pid"]
        rc, _, err = self.run_cli("stop", "--port", str(self.ports[1]))
        self.assertEqual(rc, 2)
        self.assertIn("belongs to agent beta", err)
        self.assertTrue(self.ms.pid_alive(pb))
        rc, out, _ = self.run_cli("stop")
        self.assertEqual(rc, 0)
        self.assertTrue(self.ms.wait_gone(pa, 10))
        self.assertFalse(self.ms.port_open(self.ports[0]))
        self.assertTrue(self.ms.pid_alive(pb), "the other agent's Blender is untouched")
        self.assertEqual([s["port"] for s in self.ms.states()], [self.ports[1]])
        rc, out, _ = self.run_cli("stop")
        self.assertIn("nothing to stop", out)
        rc, out, _ = self.run_cli("stop", "--all")
        self.assertEqual(rc, 2, "--all without --force leaves other agents alone")
        rc, out, _ = self.run_cli("stop", "--all", "--force")
        self.assertEqual(rc, 0)
        self.assertTrue(self.ms.wait_gone(pb, 10))
        self.assertEqual(self.ms.states(), [])

    def test_a_reused_pid_is_never_killed(self):
        self.start()
        pid = self.ms.read_state(self.ports[0])["pid"]
        killed = []
        with mock.patch.object(self.ms, "IS_SESSION", lambda pid, port: False), \
                mock.patch.object(self.ms, "KILL", killed.append):
            rc, _, err = self.run_cli("stop")
        self.assertEqual(rc, 1)
        self.assertEqual(killed, [])
        self.assertIn("nothing killed", err)
        self.assertTrue(self.ms.pid_alive(pid))
        self.assertEqual(len(self.ms.states()), 1, "state kept")

    def test_the_process_proof_reads_the_command_line(self):
        f = self.ms.is_session_process
        line = '"C:\\B\\blender.exe" --background -P g.py --command blender_mcp --port 9883'
        self.assertTrue(f(1, 9883, cmdline=line))
        self.assertFalse(f(1, 9888, cmdline=line))
        self.assertFalse(f(1, 988, cmdline=line))
        self.assertFalse(f(1, 9883, cmdline="blender.exe -b scene.blend --port 9883"), "not an MCP session")
        self.assertFalse(f(1, 9883, cmdline=""))
        self.start()
        st = self.ms.read_state(self.ports[0])
        self.assertTrue(f(st["pid"], self.ports[0]), "the real command line of the fake session")
        self.assertFalse(f(os.getpid(), self.ports[0]), "this test process is not a session")

    def test_dead_sessions_and_dead_claims_are_dropped(self):
        self.start()
        st = self.ms.read_state(self.ports[0])
        self.ms.kill_pid(st["pid"])
        self.ms.wait_gone(st["pid"], 10)
        self.ms.claim(self.ports[3], "crashed", now=time.time() - self.ms.CLAIM_GRACE - 5)
        self.ms.claim(self.ports[4], "starting")
        rc, out, _ = self.run_cli("list")
        self.assertIn("is gone", out)
        self.assertIn("start never finished", out)
        self.assertEqual([s["port"] for s in self.ms.states()], [self.ports[4]], "a fresh claim is kept")

    def test_idle_sessions_are_stopped_by_the_next_start(self):
        self.start()
        st = self.ms.read_state(self.ports[0])
        for k in ("claimed", "started"):
            st[k] = time.time() - 7 * 3600
        self.ms.write_state(st)
        rc, out, _ = self.run_cli("list")
        self.assertEqual(len(self.ms.states()), 1, "list never stops a session")
        out = self.start(agent="beta")
        self.assertIn("idle for more than 6 h", out)
        self.assertTrue(self.ms.wait_gone(st["pid"], 10))
        self.assertEqual([s["agent"] for s in self.ms.states()], ["beta"])
        self.assertEqual(self.ms.states()[0]["port"], self.ports[0], "the freed port is reused")

    def test_idle_limit_can_be_turned_off(self):
        self.assertEqual(self.ms.idle_max({"FILM_MCP_IDLE_MAX_H": "0"}), 0.0)
        self.assertEqual(self.ms.idle_max({}), self.ms.IDLE_MAX_H)
        self.assertEqual(self.ms.idle_max({"FILM_MCP_IDLE_MAX_H": "x"}), self.ms.IDLE_MAX_H)


class TestGuardAndClient(unittest.TestCase):
    def test_render_policy(self):
        g = helpers.load("blender/mcp_guard.py", "film_mcp_guard_test")
        self.assertEqual(g.policy({}), "off")
        self.assertEqual(g.policy({"FILM_MCP_RENDER": "Preview"}), "preview")
        self.assertEqual(g.policy({"FILM_MCP_RENDER": "final"}), "off")
        self.assertIn("does not render", g.render_refusal("off", "BLENDER_WORKBENCH", 320, 180))
        self.assertIsNone(g.render_refusal("preview", "BLENDER_WORKBENCH", 960, 540))
        self.assertIsNone(g.render_refusal("preview", "BLENDER_EEVEE", 1920, 1080, 50))
        self.assertIn("Cycles", g.render_refusal("preview", "CYCLES", 320, 180))
        self.assertIn("960x540", g.render_refusal("preview", "BLENDER_EEVEE", 1920, 1080))
        self.assertIn("bake", g.render_refusal("preview", "CYCLES", 1, 1, bake=True))
        self.assertNotIn(g.EXIT, (4, 5), "pathguard and gpudevice have their own exit codes")

    def test_the_client_deadline_is_wall_clock(self):
        mc = helpers.load("blender/mcp_call.py", "film_mcp_call_deadline")
        c = mc.Client([sys.executable, FAKE_SERVER], dict(os.environ), timeout=60, deadline=time.monotonic() + 1.0)
        try:
            c.request("initialize", {})
            t0 = time.monotonic()
            with self.assertRaises(mc.TimedOut):
                c.request("tools/call", {"name": "execute_blender_code", "arguments": {"code": "SLEEP"}})
            self.assertLess(time.monotonic() - t0, 10)
        finally:
            c.kill()
        self.assertTrue(issubclass(mc.TimedOut, mc.Failed))


if __name__ == "__main__":
    unittest.main()
