"""Shared helpers for the unittest suites (python3 -m unittest discover -s tests -v)."""
import contextlib, importlib.util, io, os, shutil, sys, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
FIX = Path(__file__).resolve().parent / "fixtures"
EPISODE_FIX = FIX / "projects" / "test-series" / "ep01-test-ep"
STYLE_FIX = FIX / "styles" / "test-style"

# Safety net: nothing in the tests may reach the real Ark API. ark.call is always mocked, and the
# base URL points at a closed local port in case a mock is ever missing.
os.environ["ARK_BASE"] = "http://127.0.0.1:9/never-call-the-real-api"
# Nor may a test free the models of a real local ComfyUI (tools/gpu_run.py reclaim_vram, #162): tests that check it
# turn it back on against their own fake server.
os.environ.setdefault("FILM_GPU_RECLAIM", "0")
# Windows (the lab PC): the tests' temporary files live on the lab's data drive, never on the small C: (#99, #129;
# blender.py refuses outputs on C: outside the lab, and so do the storage guard and tools/blender/pathguard.py).
SYSTEM_TMP = tempfile.gettempdir()      # the system temp folder: "a folder outside the lab" for path-rule tests
if os.name == "nt" and not os.environ.get("FILM_TEST_TMP_ON_C"):
    _tmp = os.path.join(str(REPO), "out", "_tests", "tmp")
    os.makedirs(_tmp, exist_ok=True)
    tempfile.tempdir = _tmp
    for _k in ("TEMP", "TMP"):
        os.environ[_k] = _tmp


def exists(path, kind="exists"):
    """Path.exists() / is_file() / is_dir() (kind) that answers False instead of raising: as a non-root user
    a path under /root raises PermissionError, which would break a skip decorator at import time."""
    try:
        return bool(getattr(Path(path), kind)())
    except (OSError, ValueError):
        return False


def cinecode_dir():
    """The installed cinecode skill: $CINECODE_DIR, else ~/.claude/skills/cinecode (/root/... in the cloud)."""
    env = os.environ.get("CINECODE_DIR", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".claude" / "skills" / "cinecode"


CINECODE = cinecode_dir()


def load(rel, name=None):
    """Import a tool script by path (its __main__ block does not run)."""
    path = TOOLS / rel
    name = name or "film_" + path.stem
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_main(main, argv):
    """Run a tool's main(argv); returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = main(argv)
            code = rc if isinstance(rc, int) else 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            if isinstance(e.code, str):
                err.write(e.code)
    return code, out.getvalue(), err.getvalue()


class TmpDirCase:
    """Mixin: self.tmp is a fresh temporary directory (Path)."""

    def setUp(self):
        super().setUp()
        self._td = tempfile.mkdtemp(prefix="film-test-")
        self.tmp = Path(self._td)

    def tearDown(self):
        shutil.rmtree(self._td, ignore_errors=True)
        super().tearDown()
