#!/usr/bin/env python3
"""CUDA env check for model environments outside ComfyUI (#102): never run an extension that the GPU cannot run.

On 2026-11-27 the lab PC blue-screened twice (0x20001, 0x133 in nvlddmkm) when P3-SAM started: spconv built for CUDA
12.6 (no Blackwell sm_120 kernels: they need CUDA >= 12.8) with CUDA 12 DLLs loaded next to torch cu130. This tool
reads the env's files (dist-info names, CUDA DLLs, compiled extensions) and refuses before any GPU work.

  python tools/cuda_check.py check --python PY [--ext NAME ...] [--allow-unknown NAME ...] [--deep] [--json]
        [--no-record]
        PY = the env's python (or its site-packages folder). Exit 0 ok, 2 refused, 1 cannot inspect (no python, no
        nvidia-smi). By default only files are read: no torch import, no CUDA context. --deep also imports torch in
        the env (torch.version.cuda, torch.cuda.get_arch_list(): needs sm_<gpu> or a compatible PTX).
  python tools/cuda_check.py smoke --python PY --label L [--timeout 300] [--watched] [--allow-unknown NAME ...]
        -- <small command>
        the check, then the small command (a <= 50k-triangle mesh, a few steps) under the GPU lock, killed (with its
        child processes) after --timeout s (exit 124). Refused (exit 2) while a Blender process runs (#102: no Blender
        next to a new CUDA model), and on the first run of this env on this machine unless --watched (the owner
        watches the screen; refused when FILM_AGENT is set). Warns when TdrDelay >= 30 s (lower it to 10-20 s while
        testing). The result is recorded; exit = the command's code.
  python tools/cuda_check.py envs        the recorded envs: python, first seen, last smoke test, runs

Rules (each refuses, exit 2): R1 a CUDA build (torch or an extension) older than the GPU needs (MIN_CUDA: sm_120 and
sm_100 need 12.8); R2 two CUDA runtime majors in one env (torch cu13 + nvidia-cuda-runtime-cu12, cudart64_12.dll, an
extension built for 12); R3 torch missing, CPU-only or with no CUDA build; R4 a compiled CUDA extension (spconv, cumm,
torch_scatter, flash_attn, xformers, ...) whose CUDA version cannot be read from its name or version (--allow-unknown
NAME after checking it by hand).
Record: cuda_envs.json next to the GPU lock (out/_gpu/ of the main checkout), keyed by a fingerprint of the env's
dist-info names + GPU arch + driver: {python, first_seen, smoke: {status, at, seconds}, runs}. tools/gpu_health.py
names an env first seen within 24 h before a bugcheck.

Python API (the wrappers of model envs, e.g. tools/geo3d): require(python, exts=(), *, smoke=True) -> Report and
smoke(python, label, cmd, *, timeout=300, watched=False) -> Report; both raise Refused (the caller exits 2).
`python tools/gpu_run.py --cuda-env PY -- <command>` applies require() to any ad-hoc command.
Env: FILM_GPU_ARCH (e.g. 12.0: the GPU's compute capability without nvidia-smi; tests), FILM_GPU_LOCK, FILM_AGENT.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SMOKE_EXIT = 124                # the smoke command ran out of time (killed)
# Lowest CUDA toolkit whose builds carry kernels for a compute capability (SASS or PTX the driver can JIT).
MIN_CUDA = {(12, 0): (12, 8), (10, 0): (12, 8), (9, 0): (11, 8), (8, 9): (11, 8), (8, 6): (11, 1), (8, 0): (11, 0),
            (7, 5): (10, 0)}
# Packages that ship compiled CUDA code (their own kernels); triton compiles for the GPU at run time and is not here.
CUDA_PACKAGES = ("spconv", "cumm", "torch_scatter", "torch_cluster", "torch_sparse", "torch_spline_conv",
                 "flash_attn", "xformers", "pytorch3d", "nvdiffrast", "kaolin", "diso", "sageattention",
                 "bitsandbytes", "apex", "diff_gaussian_rasterization", "simple_knn", "tinycudann", "mamba_ssm",
                 "causal_conv1d", "torchsparse", "MinkowskiEngine", "cupy", "flex_gemm", "o_voxel", "cubvh",
                 "torch_points_kernels", "pointnet2_ops", "gsplat")
CU_SUFFIX = re.compile(r"(?:^|[-_.+])cu(?:da)?(\d{2,3})(?:x)?(?=$|[-_.+])", re.I)
CUDART = (re.compile(r"^cudart64_(\d+)\.dll$", re.I), re.compile(r"^libcudart\.so\.(\d+)", re.I),
          re.compile(r"^nvrtc64_(\d+)_0(?:\.alt)?\.dll$", re.I), re.compile(r"^libnvrtc\.so\.(\d+)", re.I))
EXT_FILES = (".pyd", ".so")


class Refused(Exception):
    """The env must not run on this GPU (or the smoke test may not start): the caller exits 2."""


class CannotInspect(Exception):
    """The env or the GPU cannot be read (exit 1)."""


class Report:
    """What check found: .ok, .problems (refusals), .warnings, .fingerprint, .torch, .exts, .runtimes, .smoke."""

    def __init__(self, **kw):
        self.python = kw.get("python")
        self.gpu = kw.get("gpu") or {}
        self.dists = kw.get("dists") or {}
        self.torch = kw.get("torch")
        self.exts = kw.get("exts") or []
        self.runtimes = kw.get("runtimes") or []
        self.dlls = kw.get("dlls") or []
        self.site = kw.get("site") or []
        self.problems, self.warnings = [], []
        self.fingerprint = kw.get("fingerprint")
        self.smoke = None
        self.returncode = None

    @property
    def ok(self):
        return not self.problems

    def to_dict(self):
        return {k: getattr(self, k) for k in ("python", "gpu", "torch", "exts", "runtimes", "dlls", "site",
                                              "problems", "warnings", "fingerprint", "smoke", "returncode")} | {
            "ok": self.ok}


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load(name):
    path = os.path.join(HERE, name + ".py")
    if not os.path.isfile(path):
        return None
    sp = importlib.util.spec_from_file_location("film_cuda_check_" + name, path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


# --- the GPU ----------------------------------------------------------------------------------------------------------
def gpu_arch():
    """{"name", "cap": (major, minor), "driver"} of GPU 0 (nvidia-smi; FILM_GPU_ARCH overrides). CannotInspect."""
    env = (os.environ.get("FILM_GPU_ARCH") or "").strip()
    if env:
        m = re.fullmatch(r"(\d+)\.(\d+)", env)
        if not m:
            raise CannotInspect(f"FILM_GPU_ARCH={env}: expected <major>.<minor>, e.g. 12.0")
        return {"name": "FILM_GPU_ARCH", "cap": (int(m.group(1)), int(m.group(2))),
                "driver": os.environ.get("FILM_GPU_DRIVER") or "?"}
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,compute_cap,driver_version", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise CannotInspect(f"nvidia-smi not available ({e}): cannot tell the GPU's arch (set FILM_GPU_ARCH)")
    line = (r.stdout.strip().splitlines() or [""])[0]
    parts = [p.strip() for p in line.split(",")]
    m = re.fullmatch(r"(\d+)\.(\d+)", parts[1]) if len(parts) >= 3 else None
    if r.returncode != 0 or not m:
        raise CannotInspect(f"nvidia-smi gave no compute capability ({line or r.stderr.strip()[:120]})")
    return {"name": parts[0], "cap": (int(m.group(1)), int(m.group(2))), "driver": parts[2]}


def min_cuda(cap):
    """The lowest CUDA version whose builds run on compute capability cap (the nearest lower table entry)."""
    best = None
    for k, v in sorted(MIN_CUDA.items()):
        if k <= tuple(cap):
            best = v
    return best or (10, 0)


# --- the env ----------------------------------------------------------------------------------------------------------
def site_dirs(python):
    """The env's package folders: python = an interpreter (its sys.path, .pth folders included; run with -I -S? no:
    -I only, so .pth files are honoured) or a site-packages folder (+ the folders its .pth files name)."""
    if os.path.isdir(python):
        dirs = [os.path.abspath(python)]
        for n in sorted(os.listdir(python)):
            if n.endswith(".pth"):
                try:
                    with open(os.path.join(python, n), encoding="utf-8", errors="replace") as f:
                        for line in f:
                            line = line.strip()
                            if line and not line.startswith(("#", "import ")) and os.path.isdir(line):
                                dirs.append(os.path.abspath(line))
                except OSError:
                    pass
        return list(dict.fromkeys(dirs))
    if not os.path.isfile(python):
        raise CannotInspect(f"{python}: neither a python executable nor a site-packages folder")
    try:
        r = subprocess.run([python, "-I", "-c", "import sys, json; print(json.dumps(sys.path))"],
                           capture_output=True, text=True, timeout=60)
        paths = json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as e:
        raise CannotInspect(f"cannot ask {python} for its sys.path ({type(e).__name__}: {e})")
    return [p for p in dict.fromkeys(os.path.abspath(p) for p in paths if p and os.path.isdir(p))
            if any(n.endswith(".dist-info") for n in _listdir(p))]


def _listdir(path):
    try:
        return os.listdir(path)
    except OSError:
        return []


def norm_name(name):
    return re.sub(r"[-_.]+", "_", name).lower()


def cuda_of(text):
    """'cu126' / '+cu130' / 'cuda12x' in a name or version -> (major, minor|None); 'cpu' -> 'cpu'; else None."""
    if re.search(r"(?:^|[+._-])cpu(?:$|[+._-])", text, re.I):
        return "cpu"
    m = CU_SUFFIX.search(text)
    if not m:
        return None
    d = m.group(1)
    if len(d) == 2:                     # cu12 / cuda12x: the major only
        return (int(d), None)
    return (int(d[:-1]), int(d[-1])) if len(d) == 3 and d[0] == "1" else (int(d[:2]), int(d[2:]) if len(d) > 2 else None)


def _fmt(v):
    return "cpu" if v == "cpu" else (f"{v[0]}" if v[1] is None else f"{v[0]}.{v[1]}") if v else "?"


def scan_env(python):
    """Read the env's files: dists {name: version}, torch {version, cuda}, CUDA runtime majors with their source,
    compiled CUDA extensions {name, cuda, files}, CUDA DLLs. No import of anything from the env."""
    dirs = site_dirs(python)
    dists, dist_dirs = {}, {}
    for d in dirs:
        for n in _listdir(d):
            if n.endswith(".dist-info"):
                base = n[:-len(".dist-info")]
                name, _, ver = base.partition("-")
                key = norm_name(name)
                dists.setdefault(key, ver)
                dist_dirs.setdefault(key, (d, name))
    rep = Report(python=python, dists=dists, site=dirs)
    tv = dists.get("torch")
    rep.torch = {"version": tv, "cuda": _fmt(cuda_of("+" + tv.split("+", 1)[1])) if tv and "+" in tv else
                 (None if tv else None)} if tv else None
    runtimes = []
    if tv and "+" in tv:
        c = cuda_of("+" + tv.split("+", 1)[1])
        if isinstance(c, tuple):
            runtimes.append({"major": c[0], "source": f"torch {tv}"})
    for key, ver in dists.items():
        if key.startswith("nvidia_cuda_runtime") or key.startswith("nvidia_cuda_nvrtc"):
            c = cuda_of(key)
            major = c[0] if isinstance(c, tuple) else (int(ver.split(".")[0]) if ver[:1].isdigit() else None)
            if major:
                runtimes.append({"major": major, "source": f"{dist_dirs[key][1]} {ver}"})
    for d in dirs:
        for root, subdirs, files in os.walk(d):
            subdirs[:] = [s for s in subdirs if not s.endswith((".dist-info", "__pycache__", ".egg-info"))]
            for f in files:
                for rx in CUDART:
                    m = rx.match(f)
                    if m:
                        digits = m.group(1)
                        major = int(digits[:2]) if len(digits) >= 3 and digits[0] == "1" else int(digits[:2]) \
                            if len(digits) >= 2 else int(digits)
                        if digits.startswith("1") and len(digits) == 3 and digits[1] == "1":
                            major = 11
                        rep.dlls.append({"file": f, "folder": root, "major": major})
                        runtimes.append({"major": major, "source": os.path.join(os.path.relpath(root, d), f)})
                        break
    rep.runtimes = runtimes
    for pkg in CUDA_PACKAGES:
        key = norm_name(pkg)
        dist_key = next((k for k in dists if k == key or k.startswith(key + "_cu") or k.startswith(key + "_cuda")),
                        None)
        files = []
        for d in dirs:
            top = os.path.join(d, pkg)
            if os.path.isdir(top):
                for root, _s, fs in os.walk(top):
                    files += [os.path.join(root, f) for f in fs if f.lower().endswith(EXT_FILES) or ".so." in f]
            files += [os.path.join(d, f) for f in _listdir(d) if f.lower().startswith(pkg.lower())
                      and (f.lower().endswith(EXT_FILES) or ".so." in f)]
        if not files and not dist_key:
            continue
        cuda = None
        if dist_key:
            cuda = cuda_of(dist_key) or (cuda_of(dists[dist_key]) if "cu" in dists[dist_key].lower() else None)
        rep.exts.append({"name": pkg, "dist": f"{dist_dirs[dist_key][1]}-{dists[dist_key]}" if dist_key else None,
                         "cuda": _fmt(cuda) if cuda else None, "compiled": bool(files), "files": len(files),
                         "_cuda": cuda})
        if isinstance(cuda, tuple):
            rep.runtimes.append({"major": cuda[0], "source": f"{pkg} built for CUDA {_fmt(cuda)}"})
    return rep


def fingerprint(rep):
    blob = json.dumps({"dists": sorted(f"{k}-{v}" for k, v in rep.dists.items()), "cap": list(rep.gpu.get("cap", ())),
                       "driver": rep.gpu.get("driver")}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:20]


def check(python, exts=(), allow_unknown=(), deep=False):
    """scan_env + the rules R1-R4 (+ the --deep probe) -> Report (problems = refusals). CannotInspect."""
    gpu = gpu_arch()
    rep = scan_env(python)
    rep.gpu = {"name": gpu["name"], "cap": list(gpu["cap"]), "driver": gpu["driver"]}
    need = min_cuda(gpu["cap"])
    cap = f"sm_{gpu['cap'][0]}{gpu['cap'][1]}"
    allow = {norm_name(x) for x in allow_unknown}
    t = rep.torch
    if not t:
        rep.problems.append("R3: no torch in this env (a CUDA model needs a CUDA build of torch)")
    else:
        c = cuda_of("+" + t["version"].split("+", 1)[1]) if "+" in t["version"] else None
        if c == "cpu":
            rep.problems.append(f"R3: torch {t['version']} is CPU-only")
        elif c is None:
            rep.warnings.append(f"torch {t['version']}: its CUDA build is not in the version (use --deep to read it)")
        elif (c[0], c[1] or 0) < need:
            rep.problems.append(f"R1: torch {t['version']} is built for CUDA {_fmt(c)}; {cap} needs CUDA >= "
                                f"{need[0]}.{need[1]}")
    for e in rep.exts:
        c = e.pop("_cuda", None)
        if isinstance(c, tuple) and (c[0], c[1] or 0) < need:
            rep.problems.append(f"R1: {e['dist'] or e['name']} is built for CUDA {_fmt(c)}; {cap} needs CUDA >= "
                                f"{need[0]}.{need[1]} (its kernels may hang the GPU: #102)")
        elif c is None and e["compiled"] and norm_name(e["name"]) not in allow:
            rep.problems.append(f"R4: {e['dist'] or e['name']} has compiled CUDA code but its CUDA version cannot be "
                                f"read; check it by hand, then --allow-unknown {e['name']}")
    majors = sorted({r["major"] for r in rep.runtimes})
    if len(majors) > 1:
        src = "; ".join(f"{r['source']} (CUDA {r['major']})" for r in rep.runtimes)
        rep.problems.append(f"R2: two CUDA runtimes in one process ({', '.join(map(str, majors))}): {src}")
    have = {norm_name(e["name"]) for e in rep.exts}
    for x in exts or ():
        if norm_name(x) not in have and norm_name(x) not in rep.dists:
            rep.problems.append(f"{x}: not installed in this env")
    if deep:
        probe = deep_probe(python, gpu["cap"])
        rep.torch = dict(rep.torch or {}, probe=probe)
        if probe.get("problem"):
            rep.problems.append(probe["problem"])
    rep.fingerprint = fingerprint(rep)
    return rep


def deep_probe(python, cap):
    """Import torch in the env (CUDA build, arch list). Off by default: it loads the CUDA libraries."""
    if os.path.isdir(python):
        return {"problem": "--deep needs the env's python executable, not a folder"}
    code = ("import json, torch; print(json.dumps({'cuda': torch.version.cuda, "
            "'arch': torch.cuda.get_arch_list() if hasattr(torch.cuda, 'get_arch_list') else []}))")
    try:
        r = subprocess.run([python, "-I", "-c", code], capture_output=True, text=True, timeout=300)
        d = json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as e:
        return {"problem": f"--deep: cannot import torch in {python} ({type(e).__name__})"}
    want = f"sm_{cap[0]}{cap[1]}"
    ptx = [a for a in d.get("arch") or [] if a.startswith("compute_")]
    ok = want in (d.get("arch") or []) or any(int(re.sub(r"\D", "", a) or 0) <= cap[0] * 10 + cap[1] for a in ptx)
    if not ok:
        d["problem"] = f"R1: torch's arch list {d.get('arch')} has no {want} and no PTX it could JIT"
    return d


# --- record ----------------------------------------------------------------------------------------------------------
def envs_path():
    gr = _load("gpu_run")
    lock = gr.lock_path() if gr else os.path.join(os.path.dirname(HERE), "out", "_gpu", "gpu.lock")
    return os.path.join(os.path.dirname(lock), "cuda_envs.json")


def read_envs():
    try:
        with open(envs_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def record(rep, **update):
    """Merge into cuda_envs.json: first_seen once, then the given fields (smoke=..., runs+1 with runs=True)."""
    path = envs_path()
    d = read_envs()
    rec = d.setdefault(rep.fingerprint, {"python": rep.python, "first_seen": _now(), "runs": 0,
                                         "torch": (rep.torch or {}).get("version"), "gpu": rep.gpu})
    if update.pop("runs", False):
        rec["runs"] = int(rec.get("runs") or 0) + 1
    rec.update(update)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(d, f, indent=1)
            f.write("\n")
        os.replace(tmp, path)
    except OSError as e:
        print(f"cuda_check: WARNING: could not write {path} ({e})", file=sys.stderr)
    return rec


def smoked(rep):
    rec = read_envs().get(rep.fingerprint) or {}
    return (rec.get("smoke") or {}).get("status") == "ok"


# --- API -------------------------------------------------------------------------------------------------------------
def require(python, exts=(), *, smoke=True, allow_unknown=()):
    """Before every GPU run of a model env outside ComfyUI: the check passes and (smoke=True) a successful smoke test
    of this exact env is recorded. -> Report; raises Refused."""
    try:
        rep = check(python, exts, allow_unknown)
    except CannotInspect as e:
        raise Refused(f"cannot check the CUDA env: {e}") from None
    if not rep.ok:
        raise Refused("; ".join(rep.problems))
    if smoke and not smoked(rep):
        raise Refused(f"no successful smoke test recorded for this env ({rep.fingerprint}): first run "
                      f"python tools/cuda_check.py smoke --python {python} --label <job> --watched -- <small command> "
                      "with the owner at the screen and no Blender running (docs/RUNBOOK.md: Máy BSOD khi chạy model mới)")
    record(rep, runs=True)
    return rep


def _blender_running():
    """True when a Blender process runs on this machine (tasklist on Windows, /proc elsewhere)."""
    if os.name == "nt":
        try:
            r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return False
        return any(line.split(",")[0].strip('"').lower().startswith("blender") for line in r.stdout.splitlines())
    for pid in _listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
                    if f.read().strip().lower().startswith("blender"):
                        return True
            except OSError:
                pass
    return False


blender_running = _blender_running          # tests replace it


def _kill_tree(proc):
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()


def smoke(python, label, cmd, *, timeout=300, watched=False, allow_unknown=()):
    """The first GPU run of an env: check, refuse while Blender runs, the --watched gate on a first run (refused for an
    agent), the small command under the GPU lock with a timeout (the tree is killed), the result recorded.
    -> Report (.smoke = {status ok|failed|timeout, at, seconds, rc}, .returncode); raises Refused before running."""
    try:
        rep = check(python, (), allow_unknown)
    except CannotInspect as e:
        raise Refused(f"cannot check the CUDA env: {e}") from None
    if not rep.ok:
        raise Refused("; ".join(rep.problems))
    if not cmd:
        raise Refused("smoke needs the small command after --")
    if blender_running():
        raise Refused("a Blender process runs: never test a new CUDA model next to Blender, not even a CPU render "
                      "(#102: the 0x133 crash hit blender.exe's core); close it and try again")
    agent = (os.environ.get("FILM_AGENT") or "").strip()
    if watched and agent:
        raise Refused(f"--watched means the owner watches the screen; an agent ({agent}) cannot claim it")
    if not smoked(rep) and not watched:
        raise Refused(f"first run of this env on this machine ({rep.fingerprint}): it needs --watched (the owner at "
                      "the screen, ready to stop it) (docs/RUNBOOK.md: Máy BSOD khi chạy model mới)")
    gh = _load("gpu_health")
    tdr = None
    try:
        tdr = gh.tdr_values() if gh else None
    except Exception:                   # noqa: BLE001
        pass
    if tdr and (tdr.get("TdrDelay") or 0) >= 30:
        print(f"cuda_check: WARNING: TdrDelay is {tdr['TdrDelay']} s: a hung kernel becomes a bugcheck instead of a "
              "driver reset; lower it to 10-20 s while testing a new model (docs/RUNBOOK.md: GPU reset / TDR)",
              file=sys.stderr)
    gr = _load("gpu_run")
    lock = gr.gpu_lock(f"{agent + ': ' if agent else ''}cuda smoke {label}", gr.default_wait()) if gr else None
    record(rep)
    t0 = time.monotonic()
    status, rc = "failed", None
    kw = {"creationflags": 0x00000200} if os.name == "nt" else {"start_new_session": True}
    try:
        with (lock if lock is not None else _nullctx()):
            proc = subprocess.Popen(cmd, **kw)
            try:
                rc = proc.wait(timeout=timeout)
                status = "ok" if rc == 0 else "failed"
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                status, rc = "timeout", SMOKE_EXIT
            except BaseException:
                _kill_tree(proc)
                raise
    except OSError as e:
        raise Refused(f"cannot run {cmd[0]}: {e}") from None
    finally:
        secs = round(time.monotonic() - t0, 1)
        rep.smoke = {"status": status, "at": _now(), "seconds": secs, "rc": rc, "label": label}
        record(rep, smoke=rep.smoke)
    rep.returncode = rc
    return rep


class _nullctx:
    def __enter__(self):
        return None

    def __exit__(self, *a):
        return False


# --- CLI -------------------------------------------------------------------------------------------------------------
def print_report(rep):
    g = rep.gpu
    print(f"GPU: {g.get('name')} sm_{g['cap'][0]}{g['cap'][1]} (driver {g.get('driver')}); builds need CUDA >= "
          f"{'.'.join(map(str, min_cuda(tuple(g['cap']))))}")
    t = rep.torch
    print(f"torch: {t['version'] + ' (CUDA ' + str(t['cuda']) + ')' if t else 'not installed'}")
    for r in rep.runtimes:
        print(f"  CUDA runtime {r['major']}: {r['source']}")
    for e in rep.exts:
        print(f"  extension {e['name']}: {e['dist'] or 'no dist-info'} · CUDA {e['cuda'] or '?'}"
              + (f" · {e['files']} compiled file(s)" if e["compiled"] else " · no compiled files"))
    for w in rep.warnings:
        print(f"WARNING: {w}")
    for p in rep.problems:
        print(f"REFUSED: {p}")
    print(f"env {rep.fingerprint}: {'ok' if rep.ok else 'refused'}"
          + ("; smoke test recorded ok" if rep.ok and smoked(rep) else ""))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1:]
    p = argparse.ArgumentParser(prog="cuda_check.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sp = p.add_subparsers(dest="cmd", required=True)
    q = sp.add_parser("check", help="read the env's files and apply the rules (no torch import)")
    q.add_argument("--python", required=True, help="the env's python, or its site-packages folder")
    q.add_argument("--ext", action="append", default=[], metavar="NAME", help="an extension the model needs")
    q.add_argument("--allow-unknown", action="append", default=[], metavar="NAME",
                   help="accept this compiled extension although its CUDA version cannot be read")
    q.add_argument("--deep", action="store_true", help="also import torch in the env (loads CUDA; off by default)")
    q.add_argument("--json", action="store_true")
    q.add_argument("--no-record", action="store_true", help="do not write cuda_envs.json")
    q = sp.add_parser("smoke", help="the first GPU run of an env: a small command under the GPU lock, recorded")
    q.add_argument("--python", required=True)
    q.add_argument("--label", required=True, help="short job name for the GPU lock")
    q.add_argument("--timeout", type=float, default=300.0, help="seconds before the command is killed (default 300)")
    q.add_argument("--watched", action="store_true", help="the owner watches the screen (first run; not for agents)")
    q.add_argument("--allow-unknown", action="append", default=[], metavar="NAME")
    sp.add_parser("envs", help="the recorded envs")
    a = p.parse_args(argv)
    try:
        if a.cmd == "envs":
            d = read_envs()
            if not d:
                print(f"no env recorded ({envs_path()})")
            for fp, r in sorted(d.items(), key=lambda kv: kv[1].get("first_seen") or ""):
                sm = r.get("smoke") or {}
                print(f"{fp}  {r.get('python')}  first seen {r.get('first_seen')}  smoke "
                      f"{sm.get('status', 'never')}{' ' + sm['at'] if sm.get('at') else ''}  runs {r.get('runs', 0)}")
            return 0
        if a.cmd == "check":
            rep = check(a.python, a.ext, a.allow_unknown, a.deep)
            if not a.no_record and rep.ok:
                record(rep)
            if a.json:
                print(json.dumps(rep.to_dict(), indent=1, default=str))
            else:
                print_report(rep)
            return 0 if rep.ok else 2
        rep = smoke(a.python, a.label, cmd, timeout=a.timeout, watched=a.watched, allow_unknown=a.allow_unknown)
        print(f"cuda_check: smoke {rep.smoke['status']} in {rep.smoke['seconds']} s (exit {rep.returncode}); recorded "
              f"in {envs_path()}")
        return rep.returncode
    except CannotInspect as e:
        print(f"cuda_check: cannot inspect: {e}", file=sys.stderr)
        return 1
    except Refused as e:
        print(f"cuda_check: refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
