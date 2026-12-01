"""Output guard that runs INSIDE a background Blender, before the lab's own script (#99, #151).

    blender -b [file.blend] -P tools/blender/pathguard.py -P <script.py> -- ...

tools/gpu_run.py injects it into every background Blender it starts on Windows, and tools/blender/blender.py
(run_blender) does the same for its own runs (FILM_BLENDER_GUARD=0 turns both off). It stops Blender from writing
outside the lab, above all onto the small system drive (C:\\out\\..., C:\\tmp\\..., C:\\Users\\...):

  1. working folder: when Blender's current folder is on the system drive (or outside the lab), it moves to
     tools/pathsafe.py blender_cwd() (<lab>/out/_blender/cwd on D:), so a relative path lands on D:.
  2. temp: Blender's temporary folder (bpy.app.tempdir, Preferences > File Paths > Temporary Files), Python's
     tempfile and the TEMP/TMP of child processes move to <lab>/out/_blender/tmp (FILM_BLENDER_TMP overrides).
  3. render output: at render_init the scene's render.filepath (the factory default is "/tmp/", which is
     C:\\tmp\\ on Windows) and every enabled compositor File Output node must pass pathsafe.check_output: a lab root
     (this checkout, the main checkout, FILM_OUT_ROOTS), never a drive-relative path, never the system drive outside
     the lab. Otherwise Blender prints "film-pathguard: refused ..." and exits with EXIT (5) before the render.
  4. .blend saves: save_pre checks the target the same way (exit EXIT before the file is written).
  5. Python writes (open() for writing, os.mkdir, os.rename/replace targets: a sys.addaudithook) must be in a lab root,
     the guard's temp folder, the system temp folder (small results of lab tools, e.g. scenetools.py's result.json)
     or Blender's own user folder; otherwise the write raises PermissionError("film-pathguard: ...").

Not covered (C-level writes that skip both the handlers and Python's audit hooks): Image.save()/save_render() to an
explicit path, bake output, simulation caches, and add-ons writing from C. Give them absolute paths on D:.
blender.py turns the "film-pathguard: refused" line into exit 2 (refused, nothing rendered).

The decision functions (refusal, python_write_refusal) need no bpy, so tests run them anywhere.
"""
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
EXIT = 5                        # Blender's exit code when the guard stops it (gpudevice.py uses 4)
MARK = "film-pathguard: refused"
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


def _load_pathsafe():
    sp = importlib.util.spec_from_file_location("film_pathguard_pathsafe", os.path.join(TOOLS, "pathsafe.py"))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


ps = _load_pathsafe()


def guard_tmp(env=None):
    """The guard's temp folder: FILM_BLENDER_TMP, else <checkout>/out/_blender/tmp (not created here)."""
    env = os.environ if env is None else env
    path = (env.get("FILM_BLENDER_TMP") or "").strip() or os.path.join(ps.REPO, "out", "_blender", "tmp")
    return os.path.abspath(path)


def refusal(path, what, cwd=None, env=None, nt=None):
    """None when Blender may write `path` (render output, .blend save), else the reason (pathsafe rules)."""
    return ps.check_output(path, cwd=cwd or os.getcwd(), what=what, env=env, nt=nt)


def _is_write(mode, flags):
    if isinstance(mode, str) and any(c in mode for c in "wax+"):
        return True
    return isinstance(flags, int) and bool(flags & WRITE_FLAGS)


def python_write_refusal(path, extra_roots=(), cwd=None, env=None, nt=None):
    """None when a Python-level write to `path` is allowed: pathsafe allows it, or it lies in one of extra_roots
    (the guard's temp folder, the system temp folder, Blender's user folder). Else the reason."""
    if path is None or isinstance(path, int) or str(path) == "":
        return None
    p = os.fsdecode(path) if isinstance(path, bytes) else str(path)
    why = ps.check_output(p, cwd=cwd or os.getcwd(), what="write", env=env, nt=nt)
    if why is None:
        return None
    nt_ = ps._is_nt(nt)
    m = ps._mod(nt_)
    full = p if m.isabs(p) else m.join(cwd or os.getcwd(), p)
    if not ps.drive_relative(p, nt_) and ps.inside(m.normpath(full), [r for r in extra_roots if r], nt_):
        return None
    return why


def _say(msg):
    print(msg, flush=True)
    with_err = getattr(sys, "__stderr__", None)
    if with_err is not None:
        try:
            with_err.flush()
        except (OSError, ValueError):
            pass


def _stop(why):
    """Refuse: one line Blender's caller can read, then exit at once (no frame, no file written)."""
    _say(f"{MARK}: {why} (#99: absolute paths on D:, or FILM_OUT_ROOTS)")
    os._exit(EXIT)


def _file_output_paths(scene):
    """(node name, folder) of every enabled File Output node of the scene's compositor (Blender 4.x and 5.x)."""
    trees = []
    for attr in ("compositing_node_group", "node_tree"):
        try:
            t = getattr(scene, attr, None)
        except Exception:               # noqa: BLE001 - a removed/deprecated attribute
            t = None
        if t is not None and t not in trees:
            trees.append(t)
    out = []
    for tree in trees:
        for node in getattr(tree, "nodes", ()):
            if getattr(node, "bl_idname", "") != "CompositorNodeOutputFile" or getattr(node, "mute", False):
                continue
            folder = getattr(node, "directory", None) or getattr(node, "base_path", None)
            if folder:
                out.append((node.name, folder))
    return out


def install():
    """Inside Blender: cwd, temp folders, handlers and the audit hook. Idempotent (a second -P is a no-op)."""
    import bpy                          # noqa: PLC0415 - only inside Blender

    if getattr(sys, "_film_pathguard", False):
        return
    sys._film_pathguard = True
    nt = os.name == "nt"
    roots = ps.lab_roots()
    sd = ps.system_drive(nt=nt)
    cwd = os.getcwd()
    if (nt and sd and os.path.splitdrive(cwd)[0].upper() == sd) or not ps.inside(cwd, roots):
        os.chdir(ps.blender_cwd())
    tmp = guard_tmp()
    sys_tmp = os.path.abspath(tempfile.gettempdir())            # before it moves: small results of lab tools
    try:
        os.makedirs(tmp, exist_ok=True)
        bpy.context.preferences.filepaths.temporary_directory = tmp
        tempfile.tempdir = tmp
        for k in ("TEMP", "TMP", "TMPDIR"):
            os.environ[k] = tmp
    except (OSError, AttributeError, TypeError) as e:
        _say(f"film-pathguard: WARNING temp folder {tmp} not set ({e})")
    allowed = [tmp, sys_tmp]
    try:
        allowed.append(bpy.utils.resource_path("USER"))
    except Exception:                   # noqa: BLE001
        pass
    try:
        allowed.append(bpy.app.tempdir)
    except Exception:                   # noqa: BLE001
        pass

    persistent = bpy.app.handlers.persistent          # handlers survive the load of a .blend given after -P

    @persistent
    def on_render_init(scene, *_):
        target = bpy.path.abspath(scene.render.filepath)
        why = refusal(target, "render output (scene.render.filepath)")
        if why:
            _stop(why)
        for name, folder in _file_output_paths(scene):
            why = refusal(bpy.path.abspath(folder), f"File Output node {name!r}")
            if why:
                _stop(why)

    @persistent
    def on_save_pre(filepath=None, *_):
        if isinstance(filepath, str) and filepath:
            why = refusal(filepath, ".blend save")
            if why:
                _stop(why)

    bpy.app.handlers.render_init.append(on_render_init)
    bpy.app.handlers.save_pre.append(on_save_pre)

    def audit(event, args):
        if event == "open":
            path, mode, flags = (tuple(args) + (None, None, None))[:3]
            if not _is_write(mode, flags):
                return
        elif event == "os.mkdir":
            path = args[0] if args else None
        elif event in ("os.rename", "os.replace"):
            path = args[1] if len(args) > 1 else None
        else:
            return
        why = python_write_refusal(path, allowed)
        if why:
            raise PermissionError(f"film-pathguard: {why}")

    sys.addaudithook(audit)
    _say(f"film-pathguard: on (cwd {os.getcwd()}, temp {tmp})")


if __name__ == "__main__":
    try:
        import bpy  # noqa: F401
    except ImportError:
        print("pathguard.py runs inside Blender: blender -b -P tools/blender/pathguard.py -P <script.py>",
              file=sys.stderr)
        sys.exit(2)
    install()
