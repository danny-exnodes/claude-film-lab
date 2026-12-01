"""Blender MCP (server `blender-mcp`, add-on `bl_ext.user_default.mcp`, TCP 127.0.0.1:9876) on the lab PC (issue #112):
find the installed server package and add-on, report the Windows stdin patch, plan or apply it. Stdlib only; used by
`blender.py mcp-status` / `blender.py mcp-patch` and tools/doctor.sh (line blender-mcp). Reads files and makes at most
one localhost connect (the port check, nothing sent).

The Windows bug: every `*_for_cli` tool hangs until its 120 s timeout because the background Blender inherits the MCP
stdio pipe as stdin; `stdin=subprocess.DEVNULL` in blmcp/tools_helpers/blender_cli.py fixes it (3.5 s). A reinstall of
the server drops the patch: `blender.py mcp-patch` (plan) then `blender.py mcp-patch --yes` (writes it, keeps a .orig).

Overrides: FILM_BLENDER_MCP_PKG (the blmcp folder), FILM_BLENDER_MCP_ADDON (the add-on folder).
Exit codes of status: 0 installed + patched + add-on present, 1 not installed (n/a), 4 installed but unpatched or the
add-on missing.
"""
import glob
import os
import re
import socket
import sys
import time

PORT = 9876
CLI_REL = os.path.join("tools_helpers", "blender_cli.py")
PATCH_LINE = "stdin=subprocess.DEVNULL"
PATCH_NOTE = "# lab patch: do not inherit the MCP stdio pipe (hangs on Windows)"
CALL_RE = re.compile(r"subprocess\.(run|Popen|call|check_call|check_output)\(")
NOT_INSTALLED, NEEDS_FIX = 1, 4


def _home(env):
    return env.get("USERPROFILE") or env.get("HOME") or os.path.expanduser("~")


def package_candidates(env=None):
    env = os.environ if env is None else env
    out = []
    if env.get("FILM_BLENDER_MCP_PKG"):
        out.append(env["FILM_BLENDER_MCP_PKG"])
    appdata = env.get("APPDATA")
    if appdata:
        out.append(os.path.join(appdata, "uv", "tools", "blender-mcp", "Lib", "site-packages", "blmcp"))
    home = _home(env)
    out += sorted(glob.glob(os.path.join(home, ".local", "share", "uv", "tools", "blender-mcp", "lib", "python3*",
                                         "site-packages", "blmcp")), reverse=True)
    out += sorted(glob.glob(os.path.join(home, ".local", "pipx", "venvs", "blender-mcp", "*", "*", "site-packages",
                                         "blmcp")), reverse=True)
    out += sorted(glob.glob(os.path.join(home, ".local", "pipx", "venvs", "blender-mcp", "Lib", "site-packages",
                                         "blmcp")), reverse=True)
    return out


def find_package(env=None):
    """The blmcp folder of the installed server (with tools_helpers/blender_cli.py), or None."""
    for p in package_candidates(env):
        if os.path.isfile(os.path.join(p, CLI_REL)):
            return os.path.abspath(p)
    return None


def _ver(path):
    """(5, 3) of .../Blender/5.3/extensions/... (newest config first)."""
    m = re.search(r"[\\/](\d+(?:\.\d+)+)[\\/]extensions[\\/]", path)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def find_addon(env=None):
    """The MCP add-on folder of the newest Blender user config (extensions/user_default/mcp), or None."""
    env = os.environ if env is None else env
    if env.get("FILM_BLENDER_MCP_ADDON"):
        p = env["FILM_BLENDER_MCP_ADDON"]
        return os.path.abspath(p) if os.path.isfile(os.path.join(p, "__init__.py")) else None
    roots = []
    if env.get("APPDATA"):
        roots.append(os.path.join(env["APPDATA"], "Blender Foundation", "Blender"))
    roots.append(os.path.join(_home(env), ".config", "blender"))
    found = []
    for r in roots:
        found += glob.glob(os.path.join(r, "*", "extensions", "user_default", "mcp", "__init__.py"))
    found.sort(key=_ver, reverse=True)
    return os.path.dirname(found[0]) if found else None


def find_launcher(env=None, which=None):
    import shutil
    env = os.environ if env is None else env
    if env.get("FILM_BLENDER_MCP_CMD"):
        return env["FILM_BLENDER_MCP_CMD"]
    w = (which or shutil.which)("blender-mcp")
    if w:
        return w
    for name in ("blender-mcp.exe", "blender-mcp"):
        p = os.path.join(_home(env), ".local", "bin", name)
        if os.path.isfile(p):
            return p
    return None


def _call_span(src, start):
    """(index of '(' , index of the matching ')') of a call starting at CALL_RE match `start`."""
    i = src.index("(", start)
    depth, j, quote = 0, i, None
    while j < len(src):
        c = src[j]
        if quote:
            if c == "\\":
                j += 2
                continue
            if src.startswith(quote, j):
                j += len(quote)
                quote = None
                continue
        elif c in "\"'":
            quote = src[j:j + 3] if src[j:j + 3] in ('"""', "'''") else c
            j += len(quote)
            continue
        elif c == "#":
            j = src.find("\n", j)
            if j < 0:
                break
            continue
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i, j
        j += 1
    raise ValueError("unbalanced call")


def calls(src):
    """[(line number, has stdin=)] of every subprocess call in the source."""
    out = []
    for m in CALL_RE.finditer(src):
        a, b = _call_span(src, m.start())
        out.append((src.count("\n", 0, m.start()) + 1, re.search(r"\bstdin\s*=", src[a:b]) is not None, (a, b)))
    return out


def patch_source(src):
    """The source with stdin=subprocess.DEVNULL added to every subprocess call that has no stdin=. -> (new, n)."""
    todo = [span for _, has, span in calls(src) if not has]
    for a, b in sorted(todo, reverse=True):
        body = src[a + 1:b]
        if "\n" in body:
            close_line = src.rfind("\n", 0, b) + 1
            prev_end = close_line - 1
            prev_start = src.rfind("\n", 0, prev_end) + 1
            prev = src[prev_start:prev_end]
            indent = re.match(r"\s*", prev).group(0)
            code = re.sub(r"\s+#.*$", "", prev).rstrip()
            ins = f"{indent}{PATCH_LINE},  {PATCH_NOTE}\n"
            if code and not code.endswith((",", "(")):
                comment = prev[len(re.sub(r"\s+#.*$", "", prev).rstrip()):]
                src = src[:prev_start] + code + "," + comment + "\n" + ins + src[close_line:]
            else:
                src = src[:close_line] + ins + src[close_line:]
        else:
            inner = body.rstrip()
            sep = "" if inner.endswith(",") or not inner.strip() else ", "
            src = src[:a + 1] + inner + sep + PATCH_LINE + src[b:]
    return src, len(todo)


def listening(port=PORT, host="127.0.0.1", timeout=0.5):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def status(env=None, port=PORT, connect=listening):
    pkg = find_package(env)
    st = {"installed": bool(pkg), "package": pkg, "cli_file": None, "calls": 0, "unpatched_calls": None,
          "patched": None, "addon": find_addon(env), "launcher": find_launcher(env), "port": port,
          "listening": bool(connect(port)), "platform": sys.platform}
    if pkg:
        f = os.path.join(pkg, CLI_REL)
        st["cli_file"] = f
        try:
            with open(f, encoding="utf-8") as fh:
                src = fh.read()
            cs = calls(src)
            st["calls"] = len(cs)
            st["unpatched_calls"] = sum(1 for _, has, _ in cs if not has)
            st["patched"] = st["unpatched_calls"] == 0
        except (OSError, ValueError) as e:
            st["error"] = f"{type(e).__name__}: {e}"
    if not st["installed"]:
        st["code"] = NOT_INSTALLED
    elif not st["patched"] or not st["addon"]:
        st["code"] = NEEDS_FIX
    else:
        st["code"] = 0
    return st


def summary(st):
    """One line for doctor.sh / mcp-status."""
    if not st["installed"]:
        return "not installed (Blender MCP is optional; owner's PC only)"
    parts = ["installed", "stdin patched" if st["patched"] else
             f"stdin NOT patched ({st['unpatched_calls']} call(s)): python tools/blender/blender.py mcp-patch --yes",
             "add-on installed" if st["addon"] else "add-on missing (Blender: Get Extensions > MCP)"]
    if st["listening"]:
        parts.append(f"listening on {st['port']}")
    return ", ".join(parts)


def lines(st):
    out = [f"blender-mcp: {summary(st)}"]
    for k in ("package", "cli_file", "addon", "launcher"):
        if st.get(k):
            out.append(f"  {k}: {st[k]}")
    out.append(f"  port 127.0.0.1:{st['port']}: {'listening' if st['listening'] else 'closed (no GUI with the add-on: blender.py gui <file.blend>)'}")
    if st.get("error"):
        out.append(f"  error: {st['error']}")
    return out


def patch_cli(yes=False, env=None, out=print):
    """mcp-patch: plan (default) or write the patch (yes). -> exit code 0 done/nothing to do, 1 not installed,
    2 refused (the patched file would not compile, or the backup exists)."""
    pkg = find_package(env)
    if not pkg:
        out("blender-mcp: not installed (nothing to patch)")
        return NOT_INSTALLED
    f = os.path.join(pkg, CLI_REL)
    with open(f, encoding="utf-8") as fh:
        src = fh.read()
    new, n = patch_source(src)
    if not n:
        out(f"blender-mcp: {f} is already patched (every subprocess call has stdin=)")
        return 0
    try:
        compile(new, f, "exec")
    except SyntaxError as e:
        out(f"blender-mcp: refused: the patched file would not compile ({e}); patch it by hand (docs/RUNBOOK.md)")
        return 2
    out(f"blender-mcp: {n} subprocess call(s) in {f} lack {PATCH_LINE}:")
    for line in [ln for ln in new.splitlines() if PATCH_LINE in ln and ln not in src.splitlines()]:
        out(f"  + {line.strip()}")
    if not yes:
        out("plan only: run again with --yes to write it (a .orig copy is kept)")
        return 0
    backup = f + ".orig"
    if os.path.exists(backup):
        backup = f + time.strftime(".orig-%Y%m%d-%H%M%S")
    with open(backup, "w", encoding="utf-8", newline="") as fh:
        fh.write(src)
    tmp = f + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(new)
    os.replace(tmp, f)
    out(f"blender-mcp: patched {f} (backup {os.path.basename(backup)}); restart the MCP server (new Claude session)")
    return 0
