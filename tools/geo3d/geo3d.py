#!/usr/bin/env python3
"""Local 3D models outside ComfyUI (issue #98): Hunyuan3D-Part (P3-SAM part segmentation, X-Part completion), UniRig
(skeleton + skin proposal), Hunyuan3D-Omni (image-to-3D under a skeleton / bbox / point control). Free, owner's PC
only (Windows, RTX); each model runs in its own venv from its own checkout (tools/geo3d/README.md).

  python tools/geo3d/geo3d.py env [--model parts|unirig|omni|all] [--probe]
        paths found (checkout, venv python, weights of geo3d.lock.json: present / size); --probe runs
        runners/probe.py in the venv (torch, CUDA, GPU, extensions; it creates a CUDA context: GPU lock)
  python tools/geo3d/geo3d.py models [--migrate [--yes]] [--from DIR] [--to DIR]
        the weights folder in use and the lock files present; --migrate prints the plan that moves the old store
        %LOCALAPPDATA%/film-lab-models into the shared Comfy models folder (<FILM_COMFY_MODELS or
        %LOCALAPPDATA%/Comfy-Desktop/ComfyUI-Shared/models>/geo3d, #143, spec V2-B1 5.1): same drive only, one rename
        per <org>__<repo> folder, nothing copied, nothing deleted; --yes (after the owner approved the plan) renames,
        then checks every moved folder (files, bytes) and the lock sizes (sha256 where pinned). The plan also lists
        the lock files that still live outside the shared folder (#172: UniRig's opt-350m config under
        <main checkout>/../.ai3d/hf, or FILM_GEO3D_OPT350M): a small folder (<= EXTRA_COPY_MAX) is COPIED there
        (another drive is fine: the source stays), checked against the lock (size, sha256)
  python tools/geo3d/geo3d.py parts segment <mesh.glb> --out <dir> (--ledger L | --no-ledger) [--point-num 100000]
                              [--prompt-num 400] [--threshold 0.95] [--seed 42] [--device cuda|cpu]
        P3-SAM -> <stem>_parts_all.glb (face colours), parts/<stem>_pNN_<name>.glb, parts.json, aabb.npy, face_ids.npy
  python tools/geo3d/geo3d.py parts complete <mesh.glb> --aabb <dir>/aabb.npy --out <dir> (--ledger L | ...)
                              [--keep 0,1,2] [--steps 50] [--octree 512] [--seed 2026] [--dtype fp16|bf16|fp32]
        X-Part -> xpart_parts.glb, xpart_explode.glb, xpart_parts_bbox.glb, xpart_input_bbox.glb
  python tools/geo3d/geo3d.py rig auto <mesh.glb> --out <dir> (--ledger L | ...) [--skin] [--seed 12345]
                              [--faces 50000]
        UniRig -> <stem>_skeleton.fbx (+ <stem>_rigged.glb with --skin), then Blender (background, no render,
        tools/geo3d/bones_dump.py) -> bones.json, the input of blender.py auto-rig --landmarks-from
  python tools/geo3d/geo3d.py omni gen --image <concept on white>.png (--skeleton bones.json | --bbox W,H,D |
                              --points pts.npy) --out <c>_omni_v<NN>.glb (--ledger L | ...) [--steps 50]
                              [--octree 512] [--guidance 4.5] [--seed N] [--flashvdm]
        Hunyuan3D-Omni (+ DINOv2-large) -> one GLB (skeleton -> the N x 6 bone segments of skeleton_to_omni())
Every model run also takes --dry-run (print the plan, run nothing), --timeout S (default 1800), --smoke-only,
--watched, --review BUILD.

Safety (issues #98, #102: P3-SAM with spconv-cu126 crashed the RTX 5070 Ti (sm_120) twice): before every GPU run
tools/cuda_check.py (infra) checks the venv: `cuda_check.require(python, exts=..., smoke=True)` refuses (exit 2) an
architecture mismatch, two CUDA runtimes in one process, or an environment whose smoke test has not passed; the smoke
test itself is `--smoke-only --watched` (cuda_check.smoke: runners/smoke.py in the model's venv with the child env
below, first run with someone watching the machine, never with FILM_AGENT, never with Blender running). The check
reads every compiled file of the venv, the model's checkout and the shims (#152). No tools/cuda_check.py = every GPU
run refused. --device cpu (P3-SAM only) skips the CUDA checks and the GPU lock.
Child env: PYTHONIOENCODING=utf-8 (auto_mask.py prints Chinese: cp1252 crashed), HF_HUB_OFFLINE=1, HF_HOME, TORCH_HOME,
NUMBA_CACHE_DIR, TMP/TEMP under FILM_GEO3D_CACHE (refused on C:), the lab's pure-torch shims first on PYTHONPATH.
Outputs never go to C: (except under the weights folder) and never overwrite: --out must be a new or empty folder
(omni gen: a file that does not exist). GPU runs hold the lab GPU lock (tools/gpu_run.py, FILM_GPU_WAIT); Ctrl+C or
--timeout kill the child before the lock is released.
Ledger: a pending row before the child starts and a final row after (tools/ark.py): kind image, count 1, model
local:p3sam | local:xpart | local:unirig | local:omni, usage gpu_s=<wall>, note req=<hex>; seed=<n>; cost 0, no cap.
Env: FILM_GEO3D_SRC (checkouts, default <main checkout>/../.ai3d/src), FILM_GEO3D_VENVS (default <main
checkout>/../.venvs: hy3dpart, unirig, omni), FILM_GEO3D_PYTHON_PARTS|_UNIRIG|_OMNI, FILM_GEO3D_MODELS (weights,
default <FILM_COMFY_MODELS or %LOCALAPPDATA%/Comfy-Desktop/ComfyUI-Shared/models>/geo3d; the old store
%LOCALAPPDATA%/film-lab-models is still read, with a warning, while the new folder does not exist), FILM_GEO3D_CACHE
(default <main checkout>/../.cache), FILM_GEO3D_SHIMS (default tools/geo3d/shims), FILM_LEDGER, FILM_AGENT,
FILM_REVIEW_BUILD.
Exit codes: 0 ok · 2 refused locally, nothing ran, no ledger row · 1 the model ran and failed (see its ledger row).
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
import shutil
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
RUNNERS = os.path.join(HERE, "runners")
BONES_DUMP = os.path.join(HERE, "bones_dump.py")
LOCK_FILE = os.path.join(HERE, "geo3d.lock.json")
CUDA_CHECK = os.path.join(TOOLS, "cuda_check.py")
REVIEW_CLIENT = os.path.join(TOOLS, "review", "client.py")
FAILED, REFUSED = 1, 2
SMOKE_TIMEOUT = 300

MODELS = {
    "parts": {"venv": "hy3dpart", "src": "Hunyuan3D-Part", "sets": ("hunyuan3d-part",),
              "exts": ("spconv", "cumm", "torch_scatter", "torch_cluster", "flash_attn"), "env": "PARTS"},
    "unirig": {"venv": "unirig", "src": "UniRig", "sets": ("unirig",),
               "exts": ("spconv", "cumm", "torch_scatter", "torch_cluster", "flash_attn"), "env": "UNIRIG"},
    "omni": {"venv": "omni", "src": "Hunyuan3D-Omni", "sets": ("hunyuan3d-omni", "dinov2-large"),
             "exts": ("flash_attn",), "env": "OMNI"},
}
JOBS = {   # (group, action) -> model, ledger model, runner
    ("parts", "segment"): ("parts", "local:p3sam", "p3sam_run.py"),
    ("parts", "complete"): ("parts", "local:xpart", "xpart_run.py"),
    ("rig", "auto"): ("unirig", "local:unirig", "unirig_run.py"),
    ("omni", "gen"): ("omni", "local:omni", "omni_run.py"),
}


class Refused(Exception):
    """Exit 2: nothing ran, no ledger row."""


class Failed(Exception):
    """Exit 1."""


def _load(name, path):
    sp = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


_ARK = _GPU = None


def ark():
    global _ARK
    if _ARK is None:
        _ARK = _load("film_geo3d_ark", os.path.join(TOOLS, "ark.py"))
    return _ARK


def gpu():
    global _GPU
    if _GPU is None:
        _GPU = _load("film_geo3d_gpu", os.path.join(TOOLS, "gpu_run.py"))
    return _GPU


_PS = _GLBSTEP = None


def pathsafe():
    global _PS
    if _PS is None:
        _PS = _load("film_geo3d_pathsafe", os.path.join(TOOLS, "pathsafe.py"))
    return _PS


def glbstep():
    """tools/review/glbstep.py: the one way a GLB becomes a review step (preview stats, sidecar, dedupe; #157)."""
    global _GLBSTEP
    if _GLBSTEP is None:
        _GLBSTEP = _load("film_geo3d_glbstep", os.path.join(TOOLS, "review", "glbstep.py"))
    return _GLBSTEP


def cuda_check():
    """tools/cuda_check.py (infra, #102) loaded by path, or None when this checkout has none."""
    if not os.path.isfile(CUDA_CHECK):
        return None
    return _load("film_geo3d_cuda_check", CUDA_CHECK)


# ------------------------------------------------------------------ places
def lab_parent():
    return os.path.dirname(gpu().main_checkout())


def comfy_models_dir(env=None):
    """The shared Comfy models folder, as tools/comfy/comfy.py models_dir() finds it: FILM_COMFY_MODELS, else
    %LOCALAPPDATA%/Comfy-Desktop/ComfyUI-Shared/models (not imported: tools/comfy is not ours to load here)."""
    env = os.environ if env is None else env
    v = (env.get("FILM_COMFY_MODELS") or "").strip()
    if v:
        return os.path.abspath(v)
    la = (env.get("LOCALAPPDATA") or "").strip()
    return os.path.join(la, "Comfy-Desktop", "ComfyUI-Shared", "models") if la else None


def new_models_root(env=None):
    """Where the geo3d weights belong (#143, spec V2-B1 5.1): <shared Comfy models>/geo3d."""
    root = comfy_models_dir(env)
    return os.path.join(root, "geo3d") if root else None


def old_models_root(env=None):
    """The store used before #143: %LOCALAPPDATA%/film-lab-models (read while it is not migrated)."""
    env = os.environ if env is None else env
    la = (env.get("LOCALAPPDATA") or "").strip()
    return os.path.join(la, "film-lab-models") if la else None


_WARNED = set()


def _has_models(path):
    try:
        return any(os.path.isdir(os.path.join(path, n)) for n in os.listdir(path))
    except OSError:
        return False


def models_root(env=None, warn=True):
    """The weights folder: FILM_GEO3D_MODELS, else <shared Comfy models>/geo3d; while that holds no model folder and
    the old store %LOCALAPPDATA%/film-lab-models does, the old store (with a warning: run models --migrate)."""
    env = os.environ if env is None else env
    v = (env.get("FILM_GEO3D_MODELS") or "").strip()
    if v:
        return os.path.abspath(v)
    new, old = new_models_root(env), old_models_root(env)
    if new and _has_models(new):
        return new
    if old and _has_models(old):
        if warn and old not in _WARNED:
            _WARNED.add(old)
            print(f"geo3d: WARNING: weights read from the old store {old}; their place is {new} (#143): "
                  "python tools/geo3d/geo3d.py models --migrate (plan), then --yes after approval", file=sys.stderr)
        return old
    return new


def venv_python(venv):
    return os.path.join(venv, "Scripts", "python.exe") if os.name == "nt" else os.path.join(venv, "bin", "python")


def resolve(model, env=None):
    """Where a model's checkout, venv python, weights and caches are. -> dict (paths may not exist)."""
    env = os.environ if env is None else env
    m = MODELS[model]
    base = None

    def default(sub):
        nonlocal base
        base = base or lab_parent()
        return os.path.join(base, sub)

    src_root = (env.get("FILM_GEO3D_SRC") or "").strip() or default(os.path.join(".ai3d", "src"))
    venvs = (env.get("FILM_GEO3D_VENVS") or "").strip() or default(".venvs")
    py = (env.get(f"FILM_GEO3D_PYTHON_{m['env']}") or "").strip() or venv_python(os.path.join(venvs, m["venv"]))
    cache = (env.get("FILM_GEO3D_CACHE") or "").strip() or default(".cache")
    shims = (env.get("FILM_GEO3D_SHIMS") or "").strip() or os.path.join(HERE, "shims")
    return {"model": model, "src": os.path.abspath(os.path.join(src_root, m["src"])), "python": os.path.abspath(py),
            "weights": models_root(env), "cache": os.path.abspath(cache), "shims": os.path.abspath(shims)}


def c_drive_problem(path, what, allowed=(), nt=None):
    """Why `path` may not be written (None = fine): the lab's one output rule, tools/pathsafe.py check_output (#99,
    #157): nothing on the system drive outside the lab roots (the owner's C: is nearly full), no drive-relative
    path, no relative path from a folder outside the lab. The `allowed` folders (the weights folder) count as
    roots."""
    ps = pathsafe()
    roots = list(ps.lab_roots()) + [a for a in allowed if a]      # absolute already (models_root)
    return ps.check_output(path, what=what, nt=nt, roots=roots)


# ------------------------------------------------------------------ lock
def load_lock(path=None):
    path = path or LOCK_FILE
    with open(path, encoding="utf-8") as f:
        lock = json.load(f)
    if not isinstance(lock.get("models"), list) or not isinstance(lock.get("sets"), dict):
        raise ValueError(f"{path}: expected sets {{}} and models []")
    return lock


def weight_path(root, m):
    parts = [root, m["dir"]] + ([] if m["folder"] == "." else m["folder"].split("/")) + [m["file"]]
    return os.path.join(*parts)


def weight_rows(model, root, lock=None):
    """[(entry, path, state, ok)] of the lock files a model needs. An entry with "optional": true (#172: a file that
    still lives outside the shared folder and that the runner can do without) is ok while it is missing."""
    lock = lock or load_lock()
    rows = []
    for m in lock["models"]:
        if m["set"] not in MODELS[model]["sets"]:
            continue
        p = weight_path(root, m) if root else None
        if not p or not os.path.isfile(p):
            if m.get("optional"):
                rows.append((m, p, "not in the shared folder yet (models --migrate)", True))
            else:
                rows.append((m, p, "missing", False))
            continue
        size = os.path.getsize(p)
        ok = m.get("size") is None or size == m["size"]
        rows.append((m, p, "ok" if ok else f"size {size} != {m['size']}", ok))
    return rows


def skeleton_to_omni(bones, target=0.95):
    """bones [{head, tail}] in Blender axes (Z up) -> (N, 6) bone segments (head xyz, tail xyz) in Hunyuan3D-Omni's
    pose frame: Y up, centred on the bounding box, the largest coordinate = target (the demo poses fit in [-1, 1])."""
    import numpy as np
    H = np.array([b["head"] for b in bones], np.float64)
    T = np.array([b["tail"] for b in bones], np.float64)
    if not len(H):
        raise ValueError("no bones")
    yup = lambda P: np.stack([P[:, 0], P[:, 2], -P[:, 1]], 1)
    H, T = yup(H), yup(T)
    allp = np.vstack([H, T])
    c = 0.5 * (allp.min(0) + allp.max(0))
    s = target / max(float(np.abs(allp - c).max()), 1e-9)
    return np.hstack([(H - c) * s, (T - c) * s])


def bbox_arg(text):
    try:
        v = [float(x) for x in str(text).split(",")]
    except ValueError:
        v = []
    if len(v) != 3 or min(v) <= 0:
        raise Refused(f"--bbox {text!r}: W,H,D (three sizes > 0, any unit; normalised so the largest is 1)")
    mx = max(v)
    return [round(x / mx, 6) for x in v]


# ------------------------------------------------------------------ helpers
def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def show(cmd):
    return " ".join(f'"{c}"' if " " in c else c for c in cmd)


def check_out(a, file_out, allowed):
    bad = c_drive_problem(a.out, "--out", allowed)
    if bad:
        raise Refused(bad)
    if file_out:
        if os.path.exists(a.out):
            raise Refused(f"--out {a.out} exists (versions only go up: _v<NN>)")
        if not a.out.lower().endswith(".glb"):
            raise Refused(f"--out {a.out}: omni gen writes one GLB (<c>_omni_v<NN>.glb)")
    elif os.path.isfile(a.out) or (os.path.isdir(a.out) and os.listdir(a.out)):
        raise Refused(f"--out {a.out} is not a new or empty folder (nothing is overwritten; pick _v02)")


def ledger_args(a):
    a.ledger = a.ledger or os.environ.get("FILM_LEDGER") or None
    a.budget = None
    agent = (os.environ.get("FILM_AGENT") or "").strip()
    if a.no_ledger and agent:
        raise Refused(f"--no-ledger is for ad-hoc tests in the main session; FILM_AGENT={agent} is set")
    if a.no_ledger and a.ledger:
        raise Refused("--no-ledger and --ledger together: pick one")
    if not a.ledger and not a.no_ledger:
        raise Refused("model runs need --ledger (or FILM_LEDGER): every local run is logged (cost 0)")
    if a.ledger:
        try:
            ark().check_ledger_header(a.ledger)
        except SystemExit as e:
            raise Refused(str(e))


def child_env(r, device):
    env = dict(os.environ)
    cache = r["cache"]
    env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               HF_HOME=os.path.join(cache, "hf"), TORCH_HOME=os.path.join(cache, "torch"),
               NUMBA_CACHE_DIR=os.path.join(cache, "numba"), TMP=os.path.join(cache, "tmp"),
               TEMP=os.path.join(cache, "tmp"), FILM_GEO3D_SRC_DIR=r["src"], FILM_GEO3D_WEIGHTS=r["weights"] or "",
               FILM_GEO3D_SHIMS_DIR=r["shims"])
    env["PYTHONPATH"] = os.pathsep.join([r["shims"], RUNNERS] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    if device == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
    return env


def kill_tree(proc):
    """Kill a child and every process it started (#152: a grandchild must not keep the GPU after the lock is released):
    taskkill /T on Windows, the child's own process group elsewhere."""
    if proc.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            import signal
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def run_child(cmd, env, cwd, timeout):
    """-> (return code, seconds); kills the child and its children on timeout (Failed) and on Ctrl+C/SIGTERM
    (re-raised)."""
    t0 = time.monotonic()
    kw = {"creationflags": 0x00000200} if os.name == "nt" else {"start_new_session": True}
    try:
        proc = subprocess.Popen(cmd, env=env, cwd=cwd, **kw)
    except OSError as e:
        raise Failed(f"cannot start {cmd[0]}: {e}")
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        raise Failed(f"timeout after {timeout:g} s (killed with its children)")
    except BaseException:
        kill_tree(proc)
        raise
    return rc, time.monotonic() - t0


@contextlib.contextmanager
def gpu_turn(label, needed=True):
    if not needed:
        yield
        return
    g = gpu()
    try:
        with g.gpu_lock(label, g.default_wait()):
            yield
    except g.GpuBusy as e:
        raise Refused(f"{e} (FILM_GPU_WAIT); nothing ran")


def review_hook(a, stem):
    bid = (getattr(a, "review", None) or os.environ.get("FILM_REVIEW_BUILD") or "").strip()
    if not bid or getattr(a, "dry_run", False):
        return None
    try:
        mod = _load("film_geo3d_review", REVIEW_CLIENT)
        return mod.job_hook(bid, "geo3d", "model", tags={"engine": "geo3d", "kind": "model", "subject": stem})
    except Exception as e:
        print(f"geo3d: review publishing off ({type(e).__name__}: {e})", file=sys.stderr)
        return None


def label_of(model, stem):
    agent = (os.environ.get("FILM_AGENT") or "").strip()
    return gpu().clean_label(f"{agent + ': ' if agent else ''}geo3d {model} {stem}")


# ------------------------------------------------------------------ model jobs
def job_inputs(a, key):
    """Validate the inputs of a job; -> (stem, runner args, expected outputs relative to the output folder)."""
    group, action = key
    if group == "omni":
        if not a.image or not os.path.isfile(a.image):
            raise Refused(f"--image {a.image}: the approved concept on white is required")
        controls = [x for x in (a.skeleton, a.bbox, a.points) if x]
        if len(controls) != 1:
            raise Refused("give exactly one control: --skeleton bones.json | --bbox W,H,D | --points pts.npy")
        stem = os.path.splitext(os.path.basename(a.out))[0]
        args = ["--image", os.path.abspath(a.image), "--steps", str(a.steps), "--octree", str(a.octree),
                "--guidance", f"{a.guidance:g}", "--seed", str(a.seed)] + (["--flashvdm"] if a.flashvdm else [])
        return stem, args, []
    if not os.path.isfile(a.mesh) or not a.mesh.lower().endswith((".glb", ".obj", ".ply", ".fbx")):
        raise Refused(f"{a.mesh}: an existing mesh (.glb, .obj, .ply, .fbx)")
    stem = os.path.splitext(os.path.basename(a.mesh))[0]
    m = os.path.abspath(a.mesh)
    if key == ("parts", "segment"):
        if not (1000 <= a.point_num <= 1000000 and 1 <= a.prompt_num <= 5000 and 0 < a.threshold <= 1):
            raise Refused("--point-num 1000..1000000, --prompt-num 1..5000, --threshold 0..1")
        return stem, ["--mesh", m, "--point-num", str(a.point_num), "--prompt-num", str(a.prompt_num),
                      "--threshold", f"{a.threshold:g}", "--seed", str(a.seed), "--device", a.device,
                      "--stem", stem], [f"{stem}_parts_all.glb", "parts.json", "aabb.npy", "face_ids.npy"]
    if key == ("parts", "complete"):
        if not a.aabb or not os.path.isfile(a.aabb):
            raise Refused(f"--aabb {a.aabb}: the aabb.npy of parts segment is required")
        keep = []
        if a.keep:
            try:
                keep = [int(x) for x in a.keep.split(",")]
            except ValueError:
                raise Refused(f"--keep {a.keep!r}: part numbers, e.g. 0,1,2")
        return stem, ["--mesh", m, "--aabb", os.path.abspath(a.aabb), "--steps", str(a.steps), "--octree",
                      str(a.octree), "--seed", str(a.seed), "--dtype", a.dtype] + (["--keep", a.keep] if keep else []), \
            ["xpart_parts.glb", "xpart_explode.glb", "xpart_parts_bbox.glb", "xpart_input_bbox.glb"]
    if not 1000 <= a.faces <= 500000:
        raise Refused("--faces must be 1000..500000")
    outs = [f"{stem}_skeleton.fbx"] + ([f"{stem}_rigged.glb"] if a.skin else [])
    return stem, ["--mesh", m, "--seed", str(a.seed), "--faces", str(a.faces), "--stem", stem] + \
        (["--skin"] if a.skin else []), outs


def omni_control(a, work):
    """Write the control input of omni gen into the output's work folder -> runner args."""
    import numpy as np
    if a.skeleton:
        try:
            with open(a.skeleton, encoding="utf-8") as f:
                data = json.load(f)
            bones = data.get("bones") if isinstance(data, dict) else data
            seg = skeleton_to_omni(bones)
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Refused(f"--skeleton {a.skeleton}: bones.json of geo3d.py rig auto expected ({e})")
        p = os.path.join(work, "pose_bones.txt")
        np.savetxt(p, seg, fmt="%.6f")
        return ["--pose", p]
    if a.bbox:
        return ["--bbox", ",".join(f"{x:g}" for x in bbox_arg(a.bbox))]
    try:
        pts = np.load(a.points)
        if pts.ndim != 2 or pts.shape[1] < 3:
            raise ValueError("expected (N, 3+)")
    except (OSError, ValueError) as e:
        raise Refused(f"--points {a.points}: a .npy of points (N, 3) ({e})")
    return ["--points", os.path.abspath(a.points)]


def run_job(a, key):
    model, ledger_model, runner = JOBS[key]
    if a.device == "cpu" and key != ("parts", "segment"):
        raise Refused(f"--device cpu: only parts segment (P3-SAM) has a CPU path")
    r = resolve(model)
    file_out = key == ("omni", "gen")
    stem, rargs, outs = job_inputs(a, key)
    check_out(a, file_out, [r["weights"]])
    bad = c_drive_problem(r["cache"], "the cache folder")
    if bad:
        raise Refused(f"{bad} (set FILM_GEO3D_CACHE)")
    problems = []
    if not os.path.isdir(r["src"]):
        problems.append(f"checkout {r['src']} not found (FILM_GEO3D_SRC)")
    if not os.path.isfile(r["python"]):
        problems.append(f"venv python {r['python']} not found (FILM_GEO3D_VENVS / FILM_GEO3D_PYTHON_{MODELS[model]['env']})")
    rows = weight_rows(model, r["weights"])
    miss = [m["file"] for m, _, state, ok in rows if not ok]
    if not r["weights"]:
        problems.append("no weights folder (FILM_GEO3D_MODELS)")
    elif miss:
        problems.append(f"weights missing or wrong size under {r['weights']}: {', '.join(miss[:4])} (plan the "
                        f"download: python tools/comfy/comfy.py models --fetch {MODELS[model]['sets'][0]})")
    if problems:
        raise Refused("; ".join(problems))
    ledger_args(a)
    out_dir = os.path.dirname(os.path.abspath(a.out)) if file_out else os.path.abspath(a.out)
    work = os.path.join(out_dir, f".{stem}_omni_work") if file_out else out_dir
    runner_cmd = [r["python"], os.path.join(RUNNERS, runner), "--src", r["src"], "--weights", r["weights"],
                  "--out", work] + rargs
    smoke_cmd = [r["python"], os.path.join(RUNNERS, "smoke.py"), "--model", model, "--src", r["src"], "--weights",
                 r["weights"], "--out", os.path.join(r["cache"], "smoke", model)]
    label = label_of(model, stem)
    if a.dry_run:
        print(f"geo3d {key[0]} {key[1]} ({ledger_model}) · {model} venv {r['python']}")
        print(f"checkout {r['src']} · weights {r['weights']} ({len(rows)} files ok) · cache {r['cache']}")
        print(("smoke: " if a.smoke_only else "run: ") + show(smoke_cmd if a.smoke_only else runner_cmd))
        print(f"device {a.device}: " + ("CUDA checks skipped, no GPU lock" if a.device == "cpu" else
                                        "tools/cuda_check.py require (arch, CUDA runtimes, smoke passed), GPU lock "
                                        f"'{label}'"))
        print("dry-run: nothing ran, no ledger row")
        return 0
    if a.watched and not a.smoke_only:
        raise Refused("--watched goes with --smoke-only (the first smoke test of an env, main session only)")
    cc = None
    if a.device == "cuda":
        cc = cuda_check()
        if cc is None:
            raise Refused("tools/cuda_check.py missing: GPU runs of model envs outside ComfyUI are refused without "
                          "the CUDA architecture check (#102)")
        scan = (r["src"], r["shims"])
        if a.smoke_only:
            smoke_out = os.path.join(r["cache"], "smoke", model)
            for sub in ("hf", "torch", "numba", "tmp"):
                os.makedirs(os.path.join(r["cache"], sub), exist_ok=True)
            os.makedirs(smoke_out, exist_ok=True)
            try:
                rep = cc.smoke(r["python"], label, cmd=smoke_cmd, timeout=a.smoke_timeout, watched=a.watched,
                               scan=scan, env=child_env(r, "cuda"), cwd=smoke_out)
            except cc.Refused as e:
                raise Refused(str(e))
            sm = getattr(rep, "smoke", None) or {}
            if sm.get("status") != "ok":
                raise Failed(f"smoke test of the {model} env: {sm.get('status')} (exit {sm.get('rc')}) after "
                             f"{sm.get('seconds')} s; see its output above")
            print(f"geo3d: smoke test of the {model} env passed in {sm.get('seconds')} s")
            return 0
        try:
            cc.require(r["python"], exts=MODELS[model]["exts"], smoke=True, scan=scan)
        except cc.Refused as e:
            raise Refused(str(e))
    elif a.smoke_only:
        raise Refused("--smoke-only tests the CUDA path: not with --device cpu")
    if file_out:
        os.makedirs(work, exist_ok=True)
        runner_cmd += omni_control(a, work)
        outs = []
    with gpu_turn(label, a.device == "cuda"):
        return _run_locked(a, key, r, stem, runner_cmd, outs, ledger_model, work, file_out)


def _run_locked(a, key, r, stem, cmd, outs, ledger_model, work, file_out):
    A = ark()
    os.makedirs(work, exist_ok=True)
    for sub in ("hf", "torch", "numba", "tmp"):
        os.makedirs(os.path.join(r["cache"], sub), exist_ok=True)
    rid = A.new_req()
    req = {"kind": "image", "model": ledger_model, "size": "-", "count": 1, "out": a.out}
    tag = f"seed={a.seed}"
    A.reserve(a, req, rid, tag=tag)
    hook = review_hook(a, stem)
    if hook:
        hook.start(f"geo3d {key[0]} {key[1]} {stem}")
    logged = {"done": False}

    def final(status, note="", usage=""):
        if not logged["done"]:
            A.log_row(a, req, rid, status, "; ".join(x for x in (tag, note) if x), usage=usage)
            logged["done"] = True
            if hook and status != "ok":
                hook.failed(f"failed: {status}")

    t0 = time.monotonic()
    try:
        try:
            rc, wall = run_child(cmd, child_env(r, a.device), work, a.timeout)
        except Failed as e:
            final("interrupted" if "timeout" in str(e) else "failed", str(e),
                  f"gpu_s={round(time.monotonic() - t0, 1)}")
            raise
        usage = f"gpu_s={round(wall, 1)}"
        if rc != 0:
            final("failed", f"runner exited with {rc}", usage)
            raise Failed(f"the {key[0]} {key[1]} runner exited with {rc} (see its output above)")
        result = work
        if file_out:
            produced = os.path.join(work, "omni.glb")
            if not os.path.isfile(produced):
                final("failed", "no omni.glb", usage)
                raise Failed(f"the runner finished without {produced}")
            if os.path.exists(a.out):
                final("failed", "output appeared meanwhile", usage)
                raise Failed(f"{a.out} appeared while this job ran: not replaced (the result stays in {produced})")
            os.replace(produced, a.out)
            result = a.out
        missing = [o for o in outs if not os.path.isfile(os.path.join(work, o))]
        if missing:
            final("failed", f"missing outputs: {', '.join(missing)}", usage)
            raise Failed(f"the runner finished without {', '.join(missing)}")
        extra = {}
        if key == ("rig", "auto"):
            extra["bones"] = dump_bones(os.path.join(work, outs[0]), work, a.timeout)
        side = {"tool": "tools/geo3d/geo3d.py", "job": f"{key[0]} {key[1]}", "model": ledger_model, "req": rid,
                "seed": a.seed, "input": os.path.abspath(a.mesh if key[0] != "omni" else a.image),
                "input_sha256": sha256(a.mesh if key[0] != "omni" else a.image), "python": r["python"],
                "src": r["src"], "weights": r["weights"], "device": a.device, "seconds": round(wall, 1),
                "command": cmd[1:], "outputs": outs or [os.path.basename(a.out)], "created": A.utc_now(), **extra}
        write_json(os.path.join(work, "geo3d.json") if not file_out else a.out + ".json", side)
        final("ok", "", usage)
        if hook:
            glb = a.out if file_out else next((os.path.join(work, o) for o in outs if o.endswith(".glb")), None)
            if glb:
                glbstep().publish_glb(hook.rv, f"{stem} {key[0]} {key[1]}", glb)     # never raises
            hook.finish([], message=f"{round(wall)} s")
        print(f"geo3d {key[0]} {key[1]} {stem}: ok in {wall:.0f} s -> {result}")
        return 0
    except Failed:
        raise
    except BaseException as e:
        if not logged["done"]:
            status = "interrupted" if isinstance(e, (KeyboardInterrupt, A.Interrupted)) else "failed"
            final(status, A.err_note(e) if status == "failed" else str(e) or "interrupted",
                  f"gpu_s={round(time.monotonic() - t0, 1)}")
        raise
    finally:
        if not logged["done"]:
            final("failed", "stopped", f"gpu_s={round(time.monotonic() - t0, 1)}")


def dump_bones(fbx, out_dir, timeout=None):
    """Blender (background, no render): the skeleton of a FBX/GLB -> out_dir/bones.json. -> file name."""
    bl = _load("film_geo3d_blender", os.path.join(TOOLS, "blender", "blender.py"))
    exe, why = bl.find()
    if not exe:
        raise Failed(f"Blender not found for the bones dump: {why}")
    out = os.path.join(out_dir, "bones.json")
    cmd = [exe, "-b", "--factory-startup", "--python-exit-code", "1", "-P", BONES_DUMP, "--", "--in", fbx,
           "--out", out]
    rc, _ = run_child(cmd, dict(os.environ), out_dir, timeout)
    if rc != 0 or not os.path.isfile(out):
        raise Failed(f"bones_dump.py failed (exit {rc}): no {out}")
    return "bones.json"


# ------------------------------------------------------------------ env
def cmd_env(a):
    models = list(MODELS) if a.model == "all" else [a.model]
    bad = 0
    for model in models:
        r = resolve(model)
        rows = weight_rows(model, r["weights"])
        ok = [x for x in rows if x[3]]
        print(f"{model}: checkout {r['src']} ({'found' if os.path.isdir(r['src']) else 'MISSING'})")
        print(f"  python {r['python']} ({'found' if os.path.isfile(r['python']) else 'MISSING'})")
        print(f"  weights {r['weights']}: {len(ok)}/{len(rows)} files ok"
              + "".join(f"\n    {state:10} {m['dir']}/{m['folder']}/{m['file']}" for m, _, state, okk in rows
                        if not okk))
        print(f"  cache {r['cache']}" + (f" (refused: on C:)" if c_drive_problem(r["cache"], "x") else ""))
        bad += (not os.path.isdir(r["src"])) + (not os.path.isfile(r["python"])) + (len(ok) != len(rows))
        if a.probe:
            if not os.path.isfile(r["python"]):
                continue
            cmd = [r["python"], os.path.join(RUNNERS, "probe.py"), "--model", model, "--src", r["src"]]
            with gpu_turn(label_of(model, "probe")):
                rc, _ = run_child(cmd, child_env(r, "cuda"), r["cache"] if os.path.isdir(r["cache"]) else None, 300)
            bad += rc != 0
    print("cuda_check: " + ("tools/cuda_check.py found" if cuda_check() else
                            "tools/cuda_check.py MISSING: every GPU run is refused"))
    return FAILED if bad else 0


# ------------------------------------------------------------------ models (#143)
def tree_size(path):
    """(files, bytes) under path (a file counts as one)."""
    if os.path.isfile(path):
        return 1, os.path.getsize(path)
    n = b = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                b += os.path.getsize(os.path.join(root, f))
                n += 1
            except OSError:
                pass
    return n, b


def _existing(path):
    while path and not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return path


def same_volume(a, b):
    """True when a and b (or their nearest existing parents) are on one volume: a rename, never a copy."""
    try:
        return os.stat(_existing(a)).st_dev == os.stat(_existing(b)).st_dev
    except OSError:
        return False


def gb(n):
    return f"{n / 1e9:.2f} GB"


def migrate_plan(src, dst):
    """-> {"src", "dst", "moves": [{name, from, to, files, bytes, state}], "problems": [...]} (reads only).
    state: move | conflict (the target exists: left alone) ."""
    plan = {"src": src, "dst": dst, "moves": [], "problems": []}
    if not src or not os.path.isdir(src):
        plan["problems"].append(f"old store {src} not found: nothing to move")
        return plan
    if not dst:
        plan["problems"].append("no target (LOCALAPPDATA / FILM_COMFY_MODELS unset)")
        return plan
    if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst)):
        plan["problems"].append(f"the old store and the target are the same folder ({src})")
        return plan
    if not same_volume(src, dst):
        plan["problems"].append(f"{src} and {dst} are on different drives: refused (a move there is a copy; the rule is "
                                "rename on the same drive, #143)")
    for name in sorted(os.listdir(src)):
        p = os.path.join(src, name)
        if not os.path.isdir(p):
            continue
        files, size = tree_size(p)
        target = os.path.join(dst, name)
        plan["moves"].append({"name": name, "from": p, "to": target, "files": files, "bytes": size,
                              "state": "conflict" if os.path.exists(target) else "move"})
    if not plan["moves"]:
        plan["problems"].append(f"no model folder in {src}")
    return plan


# Lock folders that were never in the old store (#172): {"name": the lock's dir, "env": an override of the source,
# "default": the source under <main checkout>/.. }. They are small (configs): copied, never moved.
EXTRAS = ({"name": "facebook__opt-350m", "env": "FILM_GEO3D_OPT350M", "default": (".ai3d", "hf", "opt-350m")},)
EXTRA_COPY_MAX = 50 * 1024 ** 2         # bytes: a bigger folder is not "a config": refused (move it by hand)


def extra_source(x, env=None):
    env = os.environ if env is None else env
    v = (env.get(x["env"]) or "").strip()
    return os.path.abspath(v) if v else os.path.join(lab_parent(), *x["default"])


def extras_plan(dst, lock=None, env=None):
    """-> [{name, from, to, files, bytes, state, why}] for EXTRAS (reads only). state: copy | present (the lock files
    are already in the shared folder) | conflict (the target exists without them: left alone) | no-source |
    too-big | no-target."""
    lock = lock or load_lock()
    out = []
    for x in EXTRAS:
        entries = [e for e in lock["models"] if e.get("dir") == x["name"]]
        if not entries:
            continue                        # the lock does not name it: nothing to plan
        src = extra_source(x, env)
        item = {"name": x["name"], "from": src, "to": os.path.join(dst, x["name"]) if dst else None, "files": 0,
                "bytes": 0, "state": "copy", "why": ""}
        if not dst:
            item.update(state="no-target", why="no target (LOCALAPPDATA / FILM_COMFY_MODELS unset)")
        elif all(os.path.isfile(weight_path(dst, e)) for e in entries):
            item.update(state="present", why="already in the shared folder")
        elif os.path.exists(item["to"]):
            item.update(state="conflict", why="the target exists without the lock's files: left alone")
        elif not os.path.isdir(src):
            item.update(state="no-source", why=f"source not found (set {x['env']})")
        else:
            item["files"], item["bytes"] = tree_size(src)
            miss = [e["file"] for e in entries if not os.path.isfile(weight_path(os.path.dirname(src), dict(
                e, dir=os.path.basename(src))))]
            if miss:
                item.update(state="no-source", why=f"the source lacks {', '.join(miss)}")
            elif item["bytes"] > EXTRA_COPY_MAX:
                item.update(state="too-big", why=f"{gb(item['bytes'])} is more than a config folder "
                                                 f"({EXTRA_COPY_MAX // 1024 ** 2} MB): move it by hand")
        out.append(item)
    return out


class CopyCheckFailed(OSError):
    """The copy in <to>.part is not what the plan and the lock say: it never got its final name (#235)."""

    def __init__(self, part, problems):
        super().__init__(f"the copy in {part} failed its check")
        self.part, self.problems = part, list(problems)


def copy_extra(item, lock=None):
    """Copy one planned extra (state copy) into the shared folder; the source stays. The copy is written to
    <to>.part and checked THERE (files, bytes, the lock's sizes and sha256) before it is renamed to <to>, so a bad
    copy never has the name a runner or the next plan reads (#235; it used to be renamed, then set aside as
    .failed). A failed check raises CopyCheckFailed and leaves <to>.part for the owner to look at."""
    part = item["to"] + ".part"
    if os.path.exists(part):
        raise OSError(f"{part} exists (an earlier copy stopped): remove it by hand")
    shutil.copytree(item["from"], part)
    bad = verify_tree(part, item["name"], item["files"], item["bytes"], lock, when="in the copy")
    if bad:
        raise CopyCheckFailed(part, bad)
    os.rename(part, item["to"])


def verify_tree(path, name, files, size, lock=None, when="after the move"):
    """The folder `path` holds lock dir `name`: it has `files` files and `size` bytes, and every lock file under it
    has its size (and sha256 where the lock pins one). -> list of problems."""
    lock = lock or load_lock()
    bad = []
    got = tree_size(path) if os.path.isdir(path) else (0, 0)
    if got != (files, size):
        bad.append(f"{path}: {got[0]} files / {got[1]} bytes {when}, {files} / {size} before")
    for e in lock["models"]:
        if e["dir"] != name:
            continue
        p = weight_path(os.path.dirname(path), dict(e, dir=os.path.basename(path)))
        if not os.path.isfile(p):
            continue                    # not downloaded: the plan never had it
        if e.get("size") is not None and os.path.getsize(p) != e["size"]:
            bad.append(f"{p}: size {os.path.getsize(p)} != lock {e['size']}")
        elif e.get("sha256") and sha256(p) != e["sha256"]:
            bad.append(f"{p}: sha256 differs from the lock")
    return bad


def verify_moved(moves, lock=None):
    """After the renames: each target has the same files and bytes, and every lock file under it has its size (and
    sha256 where the lock pins one). -> list of problems."""
    bad = []
    for m in moves:
        bad += verify_tree(m["to"], m["name"], m["files"], m["bytes"], lock)
    return bad


def cmd_models(a):
    new = os.path.abspath(a.to) if a.to else new_models_root()
    old = os.path.abspath(a.src_from) if a.src_from else old_models_root()
    if not a.migrate:
        root = models_root()
        print(f"weights folder in use: {root}" + (" (FILM_GEO3D_MODELS)" if os.environ.get("FILM_GEO3D_MODELS") else ""))
        print(f"  place since #143: {new}" + ("" if root == new else "  <- not yet: models --migrate"))
        lock = load_lock()
        for model in MODELS:
            rows = weight_rows(model, root, lock)
            status = ", ".join(f"{s}: {(lock['sets'].get(s) or {}).get('status') or 'no status'}"
                               for s in MODELS[model]["sets"])
            print(f"  {model}: {sum(1 for x in rows if x[3])}/{len(rows)} lock files ok  [{status}]")
            for m, _p, state, ok in rows:
                if ok and state != "ok":
                    print(f"    {m['dir']}/{m['file']}: {state}")
        return 0
    plan = migrate_plan(old, new)
    extras = extras_plan(new)
    print(f"geo3d models --migrate: {old}  ->  {new}")
    for m in plan["moves"]:
        verb = "rename" if m["state"] == "move" else "SKIP (target exists)"
        print(f"  {verb:22} {m['name']:28} {m['files']:6} files {gb(m['bytes']):>10}   {m['from']} -> {m['to']}")
    todo = [m for m in plan["moves"] if m["state"] == "move"]
    print(f"total: {len(todo)} folder(s), {gb(sum(m['bytes'] for m in todo))} renamed on the same drive; nothing "
          f"copied, nothing deleted (the empty {old} stays)")
    copies = [x for x in extras if x["state"] == "copy"]
    if extras:
        print("lock files outside the shared folder (#172): copied, the source stays")
        for x in extras:
            verb = "copy" if x["state"] == "copy" else f"SKIP ({x['why']})"
            size = f"{x['files']:4} files {x['bytes']:>9} B" if x["state"] in ("copy", "too-big") else ""
            print(f"  {verb:22} {x['name']:28} {size}   {x['from']} -> {x['to']}")
    # with something to copy, an old store that is already empty or gone is not a refusal (#143 is done on the lab PC)
    fatal = [p for p in plan["problems"] if plan["moves"] or not copies or "different drives" in p]
    for p in plan["problems"]:
        print(f"{'REFUSED' if p in fatal else 'old store'}: {p}")
    if fatal:
        return REFUSED
    if not a.yes:
        print("plan only: run again with --yes after the owner approved it")
        return 0
    if (os.environ.get("FILM_AGENT") or "").strip():
        print(f"REFUSED: --yes moves the owner's models: main session only (FILM_AGENT={os.environ['FILM_AGENT']})")
        return REFUSED
    os.makedirs(new, exist_ok=True)
    copied = []
    for x in copies:
        try:
            copy_extra(x)
        except CopyCheckFailed as e:
            for b in e.problems:
                print(f"CHECK FAILED: {b}")
            print(f"geo3d: the copy of {x['name']} stays in {e.part} and never got its name {x['to']} (check it, "
                  f"then remove it by hand; the source {x['from']} is untouched); stopped, nothing renamed",
                  file=sys.stderr)
            return FAILED
        except OSError as e:
            print(f"geo3d: copy {x['from']} failed ({e}); stopped, nothing renamed", file=sys.stderr)
            return FAILED
        copied.append(x)
        print(f"  copied {x['name']} (the source {x['from']} stays)")
    bad = verify_moved(copied)
    for b in bad:
        print(f"CHECK FAILED: {b}")
    if bad:
        # a copy that failed its check must not look "present" to the next plan or to a runner: set it aside
        # (renamed, nothing deleted; the source is untouched)
        for x in copied:
            aside = x["to"] + ".failed"
            if any(b.startswith(x["to"]) for b in bad) and os.path.isdir(x["to"]) and not os.path.exists(aside):
                os.rename(x["to"], aside)
                print(f"  set aside: {aside} (check it, then remove it by hand)")
        return FAILED
    if copied and not todo:
        print(f"checked: {len(copied)} copied folder(s), files and bytes as the source; lock sizes ok")
        return 0
    done = []
    for m in todo:
        try:
            os.rename(m["from"], m["to"])
        except OSError as e:
            print(f"geo3d: rename {m['from']} failed ({e}); stopped (moved so far: {[d['name'] for d in done]})",
                  file=sys.stderr)
            return FAILED
        done.append(m)
        print(f"  moved {m['name']}")
    bad = verify_moved(done)
    for b in bad:
        print(f"CHECK FAILED: {b}")
    if bad:
        return FAILED
    print(f"checked: {len(done)} folder(s), files and bytes unchanged; lock sizes ok. Weights now in {new}")
    return 0


# ------------------------------------------------------------------ CLI
def common_run(q, timeout=1800):
    q.add_argument("--out", required=True)
    q.add_argument("--ledger", default=None, help="the episode's ledger.csv (env FILM_LEDGER)")
    q.add_argument("--no-ledger", action="store_true", help="ad-hoc test without a ledger (main session only)")
    q.add_argument("--device", choices=["cuda", "cpu"], default="cuda", help="cpu: P3-SAM only, slow, no GPU")
    q.add_argument("--smoke-only", action="store_true",
                   help="run the smoke test of the env (tiny mesh) through tools/cuda_check.py and stop")
    q.add_argument("--watched", action="store_true",
                   help="with --smoke-only: someone watches the machine (needed on a first run; main session only)")
    q.add_argument("--smoke-timeout", type=float, default=SMOKE_TIMEOUT, help="seconds for the smoke test (300)")
    q.add_argument("--timeout", type=float, default=timeout, help=f"kill the model after S seconds ({timeout})")
    q.add_argument("--dry-run", action="store_true", help="print the plan, run nothing, no ledger row")
    q.add_argument("--review", default=None, metavar="BUILD", help="publish the GLB to the review server")


def parser():
    p = argparse.ArgumentParser(prog="geo3d.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sp = p.add_subparsers(dest="cmd", required=True)
    q = sp.add_parser("env", help="paths, venvs, weights; --probe: torch/CUDA facts in each venv (GPU lock)")
    q.add_argument("--model", choices=list(MODELS) + ["all"], default="all")
    q.add_argument("--probe", action="store_true", help="run runners/probe.py in the venv (creates a CUDA context)")
    q = sp.add_parser("models", help="the weights folder; --migrate: move the old store into the shared Comfy models")
    q.add_argument("--migrate", action="store_true", help="print the plan (same-drive renames); --yes to do it")
    q.add_argument("--yes", action="store_true", help="with --migrate: rename (after the owner approved the plan)")
    q.add_argument("--from", dest="src_from", default=None, help="the old store (default %%LOCALAPPDATA%%/film-lab-models)")
    q.add_argument("--to", default=None, help="the target (default <shared Comfy models>/geo3d)")
    parts = sp.add_parser("parts", help="Hunyuan3D-Part: P3-SAM segment, X-Part complete")
    psp = parts.add_subparsers(dest="action", required=True)
    q = psp.add_parser("segment", help="P3-SAM: split a one-piece mesh into parts")
    q.add_argument("mesh")
    q.add_argument("--point-num", type=int, default=100000)
    q.add_argument("--prompt-num", type=int, default=400)
    q.add_argument("--threshold", type=float, default=0.95)
    q.add_argument("--seed", type=int, default=42)
    common_run(q)
    q = psp.add_parser("complete", help="X-Part: rebuild the parts (hidden faces) from the P3-SAM boxes")
    q.add_argument("mesh")
    q.add_argument("--aabb", required=True)
    q.add_argument("--keep", default=None, help="part numbers to keep, e.g. 0,1,2")
    q.add_argument("--steps", type=int, default=50)
    q.add_argument("--octree", type=int, default=512)
    q.add_argument("--seed", type=int, default=2026)
    q.add_argument("--dtype", choices=["fp16", "bf16", "fp32"], default="fp16")
    common_run(q)
    rig = sp.add_parser("rig", help="UniRig: skeleton (+ skin) proposal")
    rsp = rig.add_subparsers(dest="action", required=True)
    q = rsp.add_parser("auto", help="UniRig skeleton -> FBX + bones.json (--skin: skinned GLB)")
    q.add_argument("mesh")
    q.add_argument("--skin", action="store_true", help="also predict the skin weights and merge (rigged GLB)")
    q.add_argument("--seed", type=int, default=12345)
    q.add_argument("--faces", type=int, default=50000, help="faces the mesh is reduced to for the model (50000)")
    common_run(q)
    omni = sp.add_parser("omni", help="Hunyuan3D-Omni: image to 3D under a control")
    osp = omni.add_subparsers(dest="action", required=True)
    q = osp.add_parser("gen", help="one GLB from the concept + a skeleton, bbox or point control")
    q.add_argument("--image", required=True)
    q.add_argument("--skeleton", default=None, help="bones.json (geo3d.py rig auto, or a hand-made one)")
    q.add_argument("--bbox", default=None, help="W,H,D proportions of the bounding box")
    q.add_argument("--points", default=None, help="pts.npy (N, 3) point control")
    q.add_argument("--steps", type=int, default=50)
    q.add_argument("--octree", type=int, default=512)
    q.add_argument("--guidance", type=float, default=4.5)
    q.add_argument("--seed", type=int, default=1234)
    q.add_argument("--flashvdm", action="store_true", help="FlashVDM decoding (faster)")
    common_run(q)
    return p


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    a = parser().parse_args(argv)
    try:
        if a.cmd == "env":
            return cmd_env(a)
        if a.cmd == "models":
            return cmd_models(a)
        return run_job(a, (a.cmd, a.action))
    except Refused as e:
        print(f"geo3d: refused: {e}", file=sys.stderr)
        return REFUSED
    except Failed as e:
        print(f"geo3d: {e}", file=sys.stderr)
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
