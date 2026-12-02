#!/usr/bin/env python3
"""Call one Blender MCP tool from a script or a running session (issue #112). A Claude Code session loads the
mcp__blender__* tools only when it starts; mid-session (the GUI was opened later, the server was patched) this
minimal client spawns the same stdio server and calls one tool. Stdlib only (newline-delimited JSON-RPC 2.0: initialize,
notifications/initialized, tools/list, tools/call), no `mcp` package.

  python tools/blender/mcp_call.py --list
  python tools/blender/mcp_call.py get_objects_summary
  python tools/blender/mcp_call.py get_object_detail_summary '{"object_name": "cam"}'
  python tools/blender/mcp_call.py execute_blender_code --code-file look.py      # the script sets `result = {...}`
  python tools/blender/mcp_call.py get_screenshot_of_window_as_image --out shot_v01.png
  python tools/blender/mcp_call.py <tool> @args.json [--server CMD] [--port 9876] [--timeout 330]

Server: --server, else $FILM_BLENDER_MCP_CMD, else `blender-mcp` on PATH, else ~/.local/bin/blender-mcp(.exe);
BLENDER_PATH is set from `blender.py find`, BLENDER_MCP_PORT from --port. Text content is printed; an image is saved
to --out (never overwritten). Limits of the server: execute_blender_code waits at most 300 s and returns only what
the code puts in `result` (print output does not come back); *_for_cli tools 120 s (Windows: needs the stdin patch,
`blender.py mcp-status`). Long renders never go through MCP: blender.py render under the GPU lock.

Exit codes: 0 ok · 1 the tool reported an error, the server failed or timed out (killed) · 2 refused before calling
(no server found, bad arguments, --out exists, an image came back without --out).
"""
import argparse
import base64
import importlib.util
import json
import os
import queue
import shlex
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROTOCOL = "2025-06-18"


class Refused(Exception):
    """Exit 2."""


class Failed(Exception):
    """Exit 1."""


class TimedOut(Failed):
    """The wall-clock deadline of the whole call ran out (mcp_session.py: exit 124)."""


def server_command(arg=None, env=None, which=shutil.which, nt=None):
    env = os.environ if env is None else env
    nt = os.name == "nt" if nt is None else nt
    text = arg or env.get("FILM_BLENDER_MCP_CMD") or ""
    if text:
        if os.path.isfile(text):
            return [text]
        if not nt:
            return shlex.split(text)
        # Windows: posix=False keeps the backslashes but also the quotes (a quoted "C:\Program Files\x.exe" stayed
        # quoted and Popen could not start it): one pair of surrounding quotes is dropped per token
        return [t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'" else t
                for t in shlex.split(text, posix=False)]
    w = which("blender-mcp")
    if w:
        return [w]
    home = env.get("USERPROFILE") or env.get("HOME") or os.path.expanduser("~")
    for name in ("blender-mcp.exe", "blender-mcp"):
        p = os.path.join(home, ".local", "bin", name)
        if os.path.isfile(p):
            return [p]
    return None


def blender_path():
    """BLENDER_PATH for the server's *_for_cli tools (blender.py find), or None."""
    try:
        sp = importlib.util.spec_from_file_location("film_blender_cli_mcp", os.path.join(HERE, "blender.py"))
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        return mod.find()[0]
    except Exception:           # noqa: BLE001 - the server has its own default
        return None


class Client:
    """One stdio MCP server process: request(method, params) -> result; notify(method)."""

    def __init__(self, cmd, env, timeout, deadline=None):
        self.timeout = timeout
        self.deadline = deadline                # time.monotonic() value: one wall-clock limit for the whole call
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         env=env, text=True, encoding="utf-8", errors="replace", bufsize=1)
        except OSError as e:
            raise Refused(f"cannot start the MCP server {cmd[0]}: {e}")
        self.lines, self.err, self.next_id = queue.Queue(), [], 1
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _drain(self):
        for line in self.proc.stderr:
            self.err = (self.err + [line.rstrip()])[-20:]

    def send(self, obj):
        try:
            self.proc.stdin.write(json.dumps(obj) + "\n")
            self.proc.stdin.flush()
        except OSError as e:
            raise Failed(f"the MCP server closed its input ({e}); stderr: {' | '.join(self.err[-3:])}")

    def notify(self, method, params=None):
        self.send({"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})})

    def request(self, method, params):
        rid = self.next_id
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            wait = self.timeout
            if self.deadline is not None:
                left = self.deadline - time.monotonic()
                if left <= 0:
                    raise TimedOut(f"{method}: the wall-clock limit of the call ran out (server killed)")
                wait = min(wait, left)
            try:
                line = self.lines.get(timeout=wait)
            except queue.Empty:
                if self.deadline is not None and time.monotonic() >= self.deadline:
                    raise TimedOut(f"{method}: the wall-clock limit of the call ran out (server killed)")
                raise Failed(f"no answer to {method} within {self.timeout:g} s (server killed)")
            if line is None:
                raise Failed(f"the MCP server exited ({self.proc.poll()}); stderr: {' | '.join(self.err[-3:])}")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue                        # a log line on stdout
            if msg.get("id") != rid:
                continue                        # notifications, other ids
            if "error" in msg:
                e = msg["error"]
                raise Failed(f"{method}: error {e.get('code')}: {e.get('message')}")
            return msg.get("result") or {}

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()

    def kill(self):
        if os.name == "nt":             # blender-mcp.exe is a launcher: its python children must go with it
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True, timeout=30,
                               stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                pass
        try:
            self.proc.kill()
            self.proc.wait()
        except OSError:
            pass


def parse_args_json(text):
    if text is None:
        return {}
    if text.startswith("@"):
        try:
            with open(text[1:], encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            raise Refused(f"{text}: cannot read ({e.strerror or e})")
    try:
        data = json.loads(text)
    except ValueError as e:
        raise Refused(f"arguments are not JSON ({e})")
    if not isinstance(data, dict):
        raise Refused("arguments must be a JSON object")
    return data


def run(a, out=print, deadline=None):
    """deadline: a time.monotonic() value for the whole call (start of the server included), None = only a.timeout
    per answer."""
    if not a.list and not a.tool:
        raise Refused("give a tool name (or --list)")
    if a.out and os.path.exists(a.out):
        raise Refused(f"{a.out} exists (nothing is overwritten; use a new name, e.g. _v02)")
    args = parse_args_json(a.args)
    if a.code_file:
        try:
            with open(a.code_file, encoding="utf-8") as f:
                args["code"] = f.read()
        except OSError as e:
            raise Refused(f"--code-file {a.code_file}: {e.strerror or e}")
    cmd = server_command(a.server)
    if not cmd:
        raise Refused("no blender-mcp server found (--server, FILM_BLENDER_MCP_CMD, PATH, ~/.local/bin); "
                      "blender.py mcp-status")
    env = dict(os.environ)
    bp = env.get("BLENDER_PATH") or blender_path()
    if bp:
        env["BLENDER_PATH"] = bp
    if a.port:
        env["BLENDER_MCP_PORT"] = str(a.port)
    c = Client(cmd, env, a.timeout, deadline)
    try:
        c.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                 "clientInfo": {"name": "film-lab-mcp-call", "version": "1"}})
        c.notify("notifications/initialized")
        if a.list:
            res = c.request("tools/list", {})
            for t in res.get("tools") or []:
                out(f"{t.get('name')} :: {(t.get('description') or '').strip().splitlines()[0][:120] if t.get('description') else ''}")
            c.close()
            return 0
        res = c.request("tools/call", {"name": a.tool, "arguments": args})
    except BaseException:
        c.kill()
        raise
    c.close()
    code, image_lost = 0, False
    for item in res.get("content") or []:
        kind = item.get("type")
        if kind == "text":
            out(item.get("text", ""))
        elif kind == "image":
            if not a.out:
                image_lost = True
                out(f"(image {item.get('mimeType', '')} not saved: give --out FILE.png)")
                continue
            if os.path.exists(a.out):
                raise Failed(f"{a.out} appeared meanwhile: not overwritten")
            os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
            with open(a.out, "xb") as f:
                f.write(base64.b64decode(item.get("data", "")))
            out(f"image -> {a.out}")
        else:
            out(json.dumps(item)[:2000])
    if res.get("isError"):
        code = 1
    elif image_lost:
        code = 2
    return code


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):        # a Windows pipe (cp1252) must not crash on Vietnamese text
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="mcp_call.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("tool", nargs="?", help="MCP tool name (e.g. get_objects_summary)")
    p.add_argument("args", nargs="?", default=None, help="JSON object or @file.json")
    p.add_argument("--list", action="store_true", help="list the server's tools")
    p.add_argument("--code-file", default=None, help="execute_blender_code: the script (sets `result`)")
    p.add_argument("--out", default=None, help="save an image result here (must not exist)")
    p.add_argument("--server", default=None, help="server command (default: blender-mcp)")
    p.add_argument("--port", type=int, default=None, help="BLENDER_MCP_PORT for the server (default 9876)")
    p.add_argument("--timeout", type=float, default=330.0, help="seconds to wait for each answer (default 330)")
    a = p.parse_args(argv)
    try:
        return run(a)
    except Refused as e:
        print(f"mcp_call: refused: {e}", file=sys.stderr)
        return 2
    except Failed as e:
        print(f"mcp_call: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
