#!/usr/bin/env python3
"""Per-agent headless Blender MCP session (#232): one background Blender per agent that keeps its scene in memory and
answers Blender MCP calls on its own port, so a modelling agent iterates in about 2 s per call instead of opening
the .blend again for every step. CLI module of tools/blender/blender.py (CLI_MODULES):

  python tools/blender/blender.py mcp-session start [FILE.blend] [--port N] [--agent A] [--allow-render] [--wait 90]
  python tools/blender/blender.py mcp-session call --code-file step.py [--timeout 120]     # the script sets result = {...}
  python tools/blender/blender.py mcp-session call --code "result = {'n': len(bpy.data.objects)}"
  python tools/blender/blender.py mcp-session call get_objects_summary ['{"json": "args"}' | @args.json]
  python tools/blender/blender.py mcp-session list [--json]
  python tools/blender/blender.py mcp-session stop [--port N | --all] [--force]

(`python tools/blender/mcp_session.py start ...` is the same.)

Ports: 9881-9889, one per agent; the agent is --agent, else FILM_AGENT, else "main". Port 9876 is the owner's Blender
GUI and is never used here. The port is locked by its state file (created exclusively) in the sessions folder:
FILM_MCP_DIR, else <main checkout>/out/_mcp/sessions (shared by every worktree, never on the system drive). An agent
holds one session; `start` picks the lowest free port unless --port names one.

start  runs `blender --background [FILE.blend] -P pathguard.py -P mcp_guard.py --online-mode --addons
       bl_ext.user_default.mcp --command blender_mcp --port N` detached, with its output in session_<port>.log.
       A background Blender buffers its stdout, so "ready" is a successful TCP connect to 127.0.0.1:N (--wait
       seconds, default 90). pathguard.py keeps its writes inside the lab; mcp_guard.py refuses renders.
call   one MCP tool through the stdio server `blender-mcp` (tools/blender/mcp_call.py) with BLENDER_MCP_PORT=N.
       --timeout is a wall-clock limit for the whole call (default 120 s, at most 300 s: the server's own limit).
       When it runs out Blender is still busy with the code and cannot be interrupted: the session is stopped
       (exit 124; --keep-on-timeout leaves it running). execute_blender_code returns only what the code puts in
       `result` (a dict); print output goes to the session log.
stop   kills the session's Blender and frees its port. A process is killed only when its command line shows that it
       is this session (`blender_mcp` and `--port N`); another agent's session needs --force.
list   the sessions, and ports of the range that listen without a state file (not started here: left alone).

Renders: a session never renders by default (scene, mesh, UV, rig, node work on the CPU). Calls that render or bake
(bpy.ops.render.render/opengl, bpy.ops.object.bake, the render_* and screenshot tools) are refused before they are
sent, and mcp_guard.py ends the session when a render starts another way. `start --allow-render` allows Workbench or
EEVEE previews of at most 960x540; Cycles, bakes and every final render go through blender.py under the GPU lock.

Orphans: every command drops the state of a session whose Blender is gone; `start` also stops sessions that were not
used for FILM_MCP_IDLE_MAX_H hours (default 6, 0 = never).

Exit codes: 0 ok · 1 failed (Blender did not listen, the tool or the code reported an error, the session died) · 2 refused (bad
port, the agent already has a session, no free port, a render call, another agent's session) · 124 --timeout ran out.
"""
import contextlib
import importlib.util
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
PORTS = tuple(range(9881, 9890))
OWNER_PORT = 9876
ADDON = "bl_ext.user_default.mcp"
COMMAND = "blender_mcp"
PATHGUARD = os.path.join(HERE, "pathguard.py")
GUARD = os.path.join(HERE, "mcp_guard.py")
CALL_TIMEOUT, CALL_TIMEOUT_MAX = 120.0, 300.0
CLAIM_GRACE = 300.0             # a state file without a pid older than this is a start that died
IDLE_MAX_H = 6.0
TIMEOUT_EXIT = 124
AGENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
# The checks on the code of a call are a guard against accidents, not a security boundary: Python can always reach
# an operator another way. They match the operator names without the `bpy.ops` prefix (an alias `o = bpy.ops` must
# not get through) and refuse code that touches the handlers the session's own guard (mcp_guard.py) lives in.
RENDER_CODE = re.compile(r"\brender\s*\.\s*(render|opengl)\b|\bobject\s*\.\s*bake(_image)?\b")
BAKE_CODE = re.compile(r"\bobject\s*\.\s*bake(_image)?\b|\bbake(_image)?\s*\(")
HANDLER_CODE = re.compile(r"\bhandlers\s*\.\s*(render_\w+|object_bake_\w+)")
CLI_TOOL_SUFFIX = "_for_cli"    # these tools start ANOTHER Blender (no pathguard, no render guard, no GPU lock)
WINDOW_TOOLS = ("get_screenshot_", "jump_to_")      # need a window: a background Blender has none


def _load(name, folder=HERE):
    path = os.path.join(folder, name + ".py")
    sp = importlib.util.spec_from_file_location("film_mcp_session_" + name, path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


_mods = {}


def _mod(name, folder=HERE):
    if name not in _mods:
        _mods[name] = _load(name, folder)
    return _mods[name]


# ------------------------------------------------------------------ state
def state_dir(env=None):
    env = os.environ if env is None else env
    d = (env.get("FILM_MCP_DIR") or "").strip()
    if not d:
        d = os.path.join(_mod("pathsafe", TOOLS).main_checkout(), "out", "_mcp", "sessions")
    return os.path.abspath(d)


def state_path(port, env=None):
    return os.path.join(state_dir(env), f"session_{int(port)}.json")


def log_path(port, env=None):
    return os.path.join(state_dir(env), f"session_{int(port)}.log")


def agent_name(arg=None, env=None):
    env = os.environ if env is None else env
    name = (arg or env.get("FILM_AGENT") or "main").strip()
    if not AGENT_RE.match(name):
        raise ValueError(f"agent name {name!r}: letters, digits, . _ - only (at most 48)")
    return name


def check_port(port):
    """None when an agent session may use the port, else the reason."""
    if int(port) == OWNER_PORT:
        return f"port {OWNER_PORT} is the owner's Blender GUI: agent sessions use {PORTS[0]}-{PORTS[-1]}"
    if int(port) not in PORTS:
        return f"port {port}: agent sessions use {PORTS[0]}-{PORTS[-1]}"
    return None


def read_state(port, env=None):
    try:
        with open(state_path(port, env), encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else None
    except (OSError, ValueError):
        return None


def write_state(st, env=None):
    path = state_path(st["port"], env)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, path)


def claim(port, agent, env=None, now=None):
    """Lock the port for the agent: the state file is created exclusively. False when it exists."""
    os.makedirs(state_dir(env), exist_ok=True)
    st = {"port": int(port), "agent": agent, "pid": None, "claimed": time.time() if now is None else now}
    try:
        with open(state_path(port, env), "x", encoding="utf-8") as f:
            json.dump(st, f, indent=1)
    except FileExistsError:
        return False
    return True


def release(port, env=None):
    with contextlib.suppress(OSError):
        os.remove(state_path(port, env))


def states(env=None):
    out = []
    for port in PORTS:
        st = read_state(port, env)
        if st is not None:
            st["port"] = port
            out.append(st)
    return out


# ------------------------------------------------------------------ processes
def port_open(port, timeout=0.5):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def pid_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        import ctypes                   # noqa: PLC0415
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))              # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259                    # STILL_ACTIVE
    try:
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8", errors="replace") as f:
            return f.read().rsplit(")", 1)[-1].split()[0] != "Z"   # a zombie is gone
    except OSError:
        pass
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def proc_cmdline(pid):
    """The command line of a process as one string, or None when it cannot be read."""
    if os.name == "nt":
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                f"(Get-CimInstance Win32_Process -Filter \"ProcessId={int(pid)}\").CommandLine"],
                               capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout.strip() or None
    try:
        with open(f"/proc/{int(pid)}/cmdline", "rb") as f:
            return f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip() or None
    except OSError:
        return None


def is_session_process(pid, port, cmdline=None):
    """True only when the process's command line shows this session: `blender_mcp` and `--port <port>`. A reused pid
    or a command line that cannot be read is never ours."""
    text = proc_cmdline(pid) if cmdline is None else cmdline
    if not text:
        return False
    return COMMAND in text and re.search(rf"--port[ =\"']+{int(port)}(?!\d)", text) is not None


def kill_pid(pid):
    """Kill the process and its children; never raises."""
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(pid))], capture_output=True, timeout=30,
                           stdin=subprocess.DEVNULL)
        return
    with contextlib.suppress(OSError):
        if os.getpgid(int(pid)) == int(pid):
            os.killpg(int(pid), signal.SIGKILL)
            return
    with contextlib.suppress(OSError):
        os.kill(int(pid), signal.SIGKILL)


def wait_gone(pid, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not pid_alive(pid):
            return True
        time.sleep(0.1)
    return not pid_alive(pid)


def spawn(cmd, log, cwd, env):
    """Start the session's Blender detached (it outlives this command), output appended to `log`."""
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x00000200 | 0x08000000           # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    with open(log, "ab") as f:
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, cwd=cwd, env=env,
                                **kw)


# hooks the tests patch
PORT_OPEN, PID_ALIVE, IS_SESSION, KILL, SPAWN = port_open, pid_alive, is_session_process, kill_pid, spawn


def log_tail(port, n=8, env=None):
    try:
        with open(log_path(port, env), encoding="utf-8", errors="replace") as f:
            return [ln.rstrip() for ln in f.readlines()[-n:]]
    except OSError:
        return []


def guard_line(port, env=None):
    """The last "film-...: refused" line of the session log (why a guard ended the session), or None."""
    for ln in reversed(log_tail(port, 40, env)):
        if "refused" in ln and ln.startswith("film-"):
            return ln
    return None


def alive(st):
    return bool(st.get("pid")) and PID_ALIVE(st["pid"])


def last_used(st):
    return max(float(st.get(k) or 0) for k in ("claimed", "started", "last_call"))


def sweep(env=None, now=None, say=None, idle_max_h=None):
    """Drop the state of sessions whose Blender is gone (or whose start died); with idle_max_h stop the sessions not
    used for that long. -> [(port, what happened)]."""
    now = time.time() if now is None else now
    done = []
    for st in states(env):
        port = st["port"]
        if not st.get("pid"):
            if now - float(st.get("claimed") or 0) > CLAIM_GRACE:
                release(port, env)
                done.append((port, "start never finished: lock dropped"))
            continue
        if not alive(st):
            why = guard_line(port, env)
            release(port, env)
            done.append((port, f"Blender (pid {st['pid']}) is gone: state dropped" + (f" [{why}]" if why else "")))
            continue
        if not PORT_OPEN(port) and now - float(st.get("started") or st.get("claimed") or 0) > CLAIM_GRACE \
                and not IS_SESSION(st["pid"], port):
            # the pid is alive, but nothing listens on the port and its command line is not this session: the
            # session's Blender died and the pid was reused. Nothing is killed; only the stale state goes.
            release(port, env)
            done.append((port, f"pid {st['pid']} is no longer this session and the port is closed: state dropped"))
            continue
        if idle_max_h and now - last_used(st) > idle_max_h * 3600:
            if IS_SESSION(st["pid"], port):
                KILL(st["pid"])
                wait_gone(st["pid"])
                release(port, env)
                done.append((port, f"idle for more than {idle_max_h:g} h (agent {st.get('agent')}): stopped"))
            else:
                done.append((port, f"idle, but pid {st['pid']} is not provably this session: left alone"))
    for port, what in done:
        if say:
            say(f"mcp-session: port {port}: {what}")
    return done


def idle_max(env=None):
    env = os.environ if env is None else env
    try:
        return max(0.0, float(env.get("FILM_MCP_IDLE_MAX_H") or IDLE_MAX_H))
    except ValueError:
        return IDLE_MAX_H


def find_session(agent, port=None, env=None):
    """The state of --port, else of the agent's session; None when there is none."""
    if port is not None:
        st = read_state(port, env)
        return dict(st, port=int(port)) if st is not None else None
    for st in states(env):
        if st.get("agent") == agent:
            return st
    return None


# ------------------------------------------------------------------ commands
def session_command(blender, port, blend=None, env=None):
    env = os.environ if env is None else env
    cmd = [blender, "--background"]
    if blend:
        cmd.append(os.path.abspath(blend))
    if (env.get("FILM_BLENDER_GUARD") or "1").strip().lower() not in ("0", "off", "no", "false") \
            and os.path.isfile(PATHGUARD):
        cmd += ["-P", PATHGUARD]
    cmd += ["-P", GUARD, "--online-mode", "--addons", ADDON, "--command", COMMAND, "--port", str(int(port))]
    return cmd


def render_call_refusal(tool, args, allow_render):
    """None when the call may be sent, else why it is refused (it would render, bake or need a window)."""
    if tool.startswith(WINDOW_TOOLS):
        return f"{tool} needs a Blender window: a session runs in the background (use the owner's GUI: mcp_call.py)"
    if tool.endswith(CLI_TOOL_SUFFIX):
        return (f"{tool} starts another Blender outside this session (no path guard, no render guard, no GPU lock): "
                "use the in-session tool (execute_blender_code) or a script through blender.py")
    if tool.startswith("render_") and not allow_render:
        return f"{tool} renders: this session was started without --allow-render (blender.py still under the GPU lock)"
    code = str((args or {}).get("code") or "")
    if HANDLER_CODE.search(code):
        return "the code touches bpy.app.handlers.render_* / object_bake_*: the session's render guard lives there"
    if BAKE_CODE.search(code):
        return "the code bakes (bpy.ops.object.bake): bake with a script under the GPU lock, never in an MCP session"
    if not allow_render and RENDER_CODE.search(code):
        return ("the code renders (bpy.ops.render.*): this session was started without --allow-render; final and "
                "Cycles renders always go through blender.py under the GPU lock")
    return None


PREVIEW_VRAM_GB = 2.0
PREVIEW_GPU_WAIT = 60.0


@contextlib.contextmanager
def preview_gpu_slot(st, agent, bl):
    """A session started with --allow-render can draw EEVEE/Workbench previews on the GPU: every call of such a session
    holds the lab's light GPU slot (tools/gpu_run.py), so it never renders beside a heavy job. Other sessions do not
    render and take no lock."""
    if not st.get("allow_render"):
        yield
        return
    gr = _mod("gpu_run", TOOLS)
    try:
        cm = gr.gpu_lock(f"mcp-session {agent}", wait=PREVIEW_GPU_WAIT, light=True, vram=PREVIEW_VRAM_GB, quiet=True)
        cm.__enter__()
    except gr.GpuBusy as e:
        raise bl.Refused(f"the GPU is busy ({e}): a session with --allow-render waits for the light GPU slot; call "
                         "again later, or use a session without --allow-render for mesh work")
    try:
        yield
    finally:
        cm.__exit__(None, None, None)


def code_failed(texts):
    """True when an answer of execute_blender_code is {"status": "error", ...} (the code raised)."""
    for t in texts:
        try:
            data = json.loads(t)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("status") == "error":
            return True
    return False


def cmd_start(a, bl):
    env = os.environ
    try:
        agent = agent_name(a.agent)
    except ValueError as e:
        raise bl.Refused(str(e))
    if a.port is not None and check_port(a.port):
        raise bl.Refused(check_port(a.port))
    if a.blend and (not a.blend.lower().endswith(".blend") or not os.path.isfile(a.blend)):
        raise bl.Refused(f"{a.blend}: not an existing .blend file")
    ps = _mod("pathsafe", TOOLS)
    why = ps.check_output(state_dir(), what="the sessions folder (FILM_MCP_DIR)")
    if why:
        raise bl.Refused(why)
    blender = bl.blender_or_fail(a.dry_run)
    if a.dry_run:
        cmd = session_command(blender, a.port or PORTS[0], a.blend)
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return 0
    if not _mod("mcp_setup").find_addon():
        raise bl.Refused(f"the Blender MCP add-on ({ADDON}) is not installed: blender.py mcp-status")
    sweep(say=print, idle_max_h=idle_max())
    if not agent_start_lock(agent):
        raise bl.Refused(f"another `mcp-session start` of agent {agent} is running: wait for it (a lock older than "
                         f"{CLAIM_GRACE:g} s is dropped by itself)")
    try:
        return _start_locked(a, bl, agent, blender, ps, env)
    finally:
        agent_start_unlock(agent)


def agent_lock_path(agent, env=None):
    return os.path.join(state_dir(env), f"agent_{agent}.lock")


def agent_start_lock(agent, env=None, now=None):
    """One `start` at a time per agent (two at once could each claim a port). A lock left by a start that died is
    dropped after CLAIM_GRACE."""
    now = time.time() if now is None else now
    path = agent_lock_path(agent, env)
    os.makedirs(state_dir(env), exist_ok=True)
    for _ in range(2):
        try:
            with open(path, "x", encoding="utf-8") as f:
                f.write(f"{os.getpid()}\n")
            return True
        except FileExistsError:
            try:
                if now - os.path.getmtime(path) <= CLAIM_GRACE:
                    return False
                os.remove(path)
            except OSError:
                return False
    return False


def agent_start_unlock(agent, env=None):
    with contextlib.suppress(OSError):
        os.remove(agent_lock_path(agent, env))


def _start_locked(a, bl, agent, blender, ps, env):
    mine = find_session(agent)
    if mine is not None:
        raise bl.Refused(f"agent {agent} already has a session on port {mine['port']} (pid {mine.get('pid')}): use it "
                         "(mcp-session call) or stop it first (mcp-session stop)")
    port = None
    for cand in ([a.port] if a.port is not None else PORTS):
        if read_state(cand) is not None:
            continue
        if PORT_OPEN(cand):                     # a listener without a state file: not started here, never touched
            continue
        if claim(cand, agent):
            port = cand
            break
    if port is None:
        if a.port is not None:
            raise bl.Refused(f"port {a.port} is taken (mcp-session list)")
        raise bl.Refused(f"no free port in {PORTS[0]}-{PORTS[-1]} (mcp-session list; stop a finished session)")
    cmd = session_command(blender, port, a.blend)
    log = log_path(port)
    senv = dict(env, FILM_MCP_RENDER="preview" if a.allow_render else "off", FILM_AGENT=agent)
    cwd = None
    with contextlib.suppress(OSError):
        cwd = ps.blender_cwd()
    try:
        proc = SPAWN(cmd, log, cwd, senv)
    except OSError as e:
        release(port)
        raise bl.Failed(f"cannot start Blender: {e}")
    st = {"port": port, "agent": agent, "pid": proc.pid, "claimed": time.time(), "started": time.time(),
          "blend": os.path.abspath(a.blend) if a.blend else None, "allow_render": bool(a.allow_render),
          "log": log, "checkout": os.path.dirname(TOOLS), "calls": 0, "last_call": None}
    write_state(st)
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < a.wait:
            if PORT_OPEN(port):
                print(f"mcp-session: port {port} ready in {time.monotonic() - t0:.1f} s (agent {agent}, pid "
                      f"{proc.pid}, render {'preview' if a.allow_render else 'off'}, log {log})", flush=True)
                return 0
            if proc.poll() is not None:
                break
            time.sleep(0.5)
    except BaseException:
        KILL(proc.pid)                           # our own child: stopped before the lock is dropped
        with contextlib.suppress(Exception):
            proc.wait(timeout=20)
        release(port)
        raise
    rc = proc.poll()
    KILL(proc.pid)
    with contextlib.suppress(Exception):
        proc.wait(timeout=20)
    release(port)
    for ln in log_tail(port):
        print(f"  | {ln}", file=sys.stderr)
    if rc is not None:
        raise bl.Failed(f"Blender exited with {rc} before the MCP add-on listened on port {port} (log {log})")
    raise bl.Failed(f"port {port} not listening after {a.wait:g} s: Blender stopped, port freed (log {log}; add-on "
                    "enabled? blender.py mcp-status)")


def _session_or_refuse(a, bl):
    try:
        agent = agent_name(a.agent)
    except ValueError as e:
        raise bl.Refused(str(e))
    if a.port is not None and check_port(a.port):
        raise bl.Refused(check_port(a.port))
    sweep(say=lambda m: print(m, file=sys.stderr))
    st = find_session(agent, a.port)
    if st is None or not st.get("pid"):
        where = f"on port {a.port}" if a.port is not None else f"of agent {agent}"
        raise bl.Refused(f"no running session {where}: mcp-session start (mcp-session list shows the others)")
    return agent, st


def stop_session(st, env=None):
    """Kill a session's Blender (only when it is provably that session) and free the port. -> (ok, message)."""
    port, pid = st["port"], st.get("pid")
    if pid and PID_ALIVE(pid):
        if not IS_SESSION(pid, port):
            if not PORT_OPEN(port):
                release(port, env)
                return True, (f"port {port}: pid {pid} is alive but is not this session and nothing listens on the "
                              "port (pid reused): nothing killed, stale state dropped")
            return False, (f"port {port}: pid {pid} is alive but its command line does not show this session "
                           "(pid reused?): nothing killed, state kept")
        KILL(pid)
        if not wait_gone(pid):
            return False, f"port {port}: pid {pid} did not exit"
    release(port, env)
    return True, f"port {port}: stopped (pid {pid}, agent {st.get('agent')})"


def cmd_call(a, bl):
    agent, st = _session_or_refuse(a, bl)
    port = st["port"]
    if st.get("agent") != agent and not a.force:
        raise bl.Refused(f"port {port} belongs to agent {st.get('agent')} (you are {agent}): --force to call it anyway")
    if not 0 < a.timeout <= CALL_TIMEOUT_MAX:
        raise bl.Refused(f"--timeout {a.timeout:g}: 1-{CALL_TIMEOUT_MAX:g} s (the MCP server waits at most "
                         f"{CALL_TIMEOUT_MAX:g} s; longer work runs as a script: blender.py)")
    mc = _mod("mcp_call")
    tool = a.tool or ("execute_blender_code" if (a.code or a.code_file) else None)
    if not tool:
        raise bl.Refused("give a tool name, --code or --code-file")
    try:
        args = mc.parse_args_json(a.args)
        if a.code_file:
            with open(a.code_file, encoding="utf-8") as f:
                args["code"] = f.read()
        elif a.code:
            args["code"] = a.code
    except mc.Refused as e:
        raise bl.Refused(str(e))
    except OSError as e:
        raise bl.Refused(f"--code-file {a.code_file}: {e.strerror or e}")
    why = render_call_refusal(tool, args, bool(st.get("allow_render")))
    if why:
        raise bl.Refused(why)
    if not PORT_OPEN(port):
        raise bl.Failed(f"port {port} does not answer although pid {st['pid']} is alive (log {log_path(port)}); "
                        "mcp-session stop, then start again")
    ns = types.SimpleNamespace(list=False, tool=tool, args=json.dumps(args), code_file=None, out=a.out,
                               server=a.server, port=port, timeout=a.timeout + 5.0)
    t0 = time.monotonic()
    try:
        texts = []

        def show(text):
            texts.append(str(text))
            print(text, flush=True)

        with preview_gpu_slot(st, agent, bl):
            t0 = time.monotonic()
            rc = mc.run(ns, out=show, deadline=t0 + a.timeout)
        if rc == 0 and code_failed(texts):
            rc = 1                              # the add-on answers {"status": "error", ...} without isError
    except mc.TimedOut:
        if a.keep_on_timeout:
            raise bl.TimedOut(f"the call did not finish in {a.timeout:g} s; the session on port {port} keeps running "
                              "and is busy until its code ends (--keep-on-timeout)")
        ok, msg = stop_session(st)
        raise bl.TimedOut(f"the call did not finish in {a.timeout:g} s: Blender cannot be interrupted, so the session "
                          f"was stopped ({msg}); its unsaved scene is lost. Start again, split the work, or run it "
                          "as a script (blender.py)")
    except mc.Refused as e:
        raise bl.Refused(str(e))
    except mc.Failed as e:
        if not PID_ALIVE(st["pid"]):
            why = guard_line(port)
            release(port)
            raise bl.Failed(f"the session on port {port} ended during the call" + (f": {why}" if why else f" ({e})"))
        raise bl.Failed(str(e))
    cur = read_state(port)
    if cur is not None and cur.get("pid") == st["pid"]:
        cur.update(port=port, calls=int(cur.get("calls") or 0) + 1, last_call=time.time(),
                   last_seconds=round(time.monotonic() - t0, 2))
        write_state(cur)
    return rc


def cmd_stop(a, bl):
    try:
        agent = agent_name(a.agent)
    except ValueError as e:
        raise bl.Refused(str(e))
    if a.port is not None and check_port(a.port):
        raise bl.Refused(check_port(a.port))
    sweep(say=print)
    if a.all:
        todo = states()
    else:
        st = find_session(agent, a.port)
        todo = [st] if st else []
    if not todo:
        print("mcp-session: nothing to stop")
        return 0
    code = 0
    for st in todo:
        if st.get("agent") != agent and not a.force:
            print(f"mcp-session: port {st['port']} belongs to agent {st.get('agent')}: left alone (--force)",
                  file=sys.stderr)
            code = 2
            continue
        ok, msg = stop_session(st)
        print(f"mcp-session: {msg}", file=sys.stdout if ok else sys.stderr)
        if not ok:
            code = code or 1
    return code


def cmd_list(a, bl):
    sweep(say=None if a.json else print)
    now = time.time()
    rows = []
    for st in states():
        rows.append({"port": st["port"], "agent": st.get("agent"), "pid": st.get("pid"),
                     "state": "running" if alive(st) else "starting",
                     "listening": PORT_OPEN(st["port"]), "blend": st.get("blend"),
                     "render": "preview" if st.get("allow_render") else "off", "calls": st.get("calls") or 0,
                     "idle_s": round(now - last_used(st)), "log": st.get("log")})
    known = {r["port"] for r in rows}
    for port in PORTS:
        if port not in known and PORT_OPEN(port):
            rows.append({"port": port, "agent": None, "pid": None, "state": "unmanaged", "listening": True})
    rows.sort(key=lambda r: r["port"])
    if a.json:
        print(json.dumps({"dir": state_dir(), "ports": [PORTS[0], PORTS[-1]], "sessions": rows}, indent=1))
        return 0
    if not rows:
        print(f"mcp-session: no session ({PORTS[0]}-{PORTS[-1]} free; state in {state_dir()})")
        return 0
    for r in rows:
        if r["state"] == "unmanaged":
            print(f"{r['port']}  unmanaged: something listens here without a state file (not started by "
                  "mcp-session: left alone)")
            continue
        print(f"{r['port']}  {r['state']:8s} agent {r['agent']}  pid {r['pid']}  render {r['render']}  calls "
              f"{r['calls']}  idle {r['idle_s']} s  {os.path.basename(r['blend']) if r['blend'] else '(no file)'}"
              + ("" if r["listening"] else "  NOT LISTENING"))
    return 0


# ------------------------------------------------------------------ parsers
def add_parsers(sp, common, review_arg, bl):
    q = sp.add_parser("mcp-session", help="per-agent headless Blender MCP session on ports 9881-9889 "
                                          "(start | call | stop | list)")
    ss = q.add_subparsers(dest="mcp_cmd", required=True)

    def who(s):
        s.add_argument("--port", type=int, default=None, help=f"{PORTS[0]}-{PORTS[-1]} (default: the agent's session)")
        s.add_argument("--agent", default=None, help="agent name (default FILM_AGENT, else main)")

    s = ss.add_parser("start", help="start the agent's background Blender and wait until its MCP port answers")
    s.add_argument("blend", nargs="?", default=None, help="a .blend to open (default: the startup scene)")
    who(s)
    s.add_argument("--allow-render", action="store_true",
                   help="allow Workbench/EEVEE previews of at most 960x540 (default: every render is refused)")
    s.add_argument("--wait", type=float, default=90.0, help="seconds to wait for the port (default 90)")
    s.add_argument("--dry-run", action="store_true", help="print the Blender command, start nothing")
    s = ss.add_parser("call", help="call one MCP tool in the session (execute_blender_code with --code/--code-file)")
    s.add_argument("tool", nargs="?", default=None, help="MCP tool (default execute_blender_code)")
    s.add_argument("args", nargs="?", default=None, help="JSON object or @file.json")
    s.add_argument("--code", default=None, help="python for execute_blender_code (sets `result`)")
    s.add_argument("--code-file", default=None, help="a script for execute_blender_code (sets `result`)")
    who(s)
    s.add_argument("--timeout", type=float, default=CALL_TIMEOUT,
                   help=f"wall-clock limit of the call in seconds (default {CALL_TIMEOUT:g}, at most "
                        f"{CALL_TIMEOUT_MAX:g})")
    s.add_argument("--keep-on-timeout", action="store_true", help="do not stop the session when --timeout runs out")
    s.add_argument("--out", default=None, help="save an image result here (must not exist)")
    s.add_argument("--server", default=None, help="MCP server command (default blender-mcp)")
    s.add_argument("--force", action="store_true", help="call another agent's session")
    s = ss.add_parser("stop", help="stop the agent's session (kills its Blender, frees the port)")
    who(s)
    s.add_argument("--all", action="store_true", help="every session (other agents' only with --force)")
    s.add_argument("--force", action="store_true", help="also stop another agent's session")
    s = ss.add_parser("list", help="sessions and their ports")
    s.add_argument("--json", action="store_true")

    fns = {"start": cmd_start, "call": cmd_call, "stop": cmd_stop, "list": cmd_list}
    return {"mcp-session": lambda a: fns[a.mcp_cmd](a, bl)}


def main(argv=None):
    """`python tools/blender/mcp_session.py start ...` = `blender.py mcp-session start ...`."""
    bl = _load("blender")
    return bl.main(["mcp-session", *(sys.argv[1:] if argv is None else argv)])


if __name__ == "__main__":
    sys.exit(main())
