#!/usr/bin/env python3
"""One GPU job at a time on the lab PC (RTX, 16 GB VRAM): a lab-wide lock for every agent, session and git worktree.

  python tools/gpu_run.py [--label L] [--wait SEC] [--priority high|normal] [--light [--vram GB]] [--cwd DIR]
                          [--cuda-env PY] [--pid-file F] -- <command ...>
        run the command while holding the GPU lock: waits in the queue while another job holds it (prints who and
        the place in the queue), then runs the command and exits with its exit code. --wait SEC: give up after SEC
        seconds of waiting, queue time included (exit 75, the command never ran). Default: wait as long as it takes.
        --priority high: a short job someone is waiting for (a demo capture, a review still) goes before the normal
        tickets, but never before one that has waited PRIORITY_CAP (20 min). --cwd DIR: run the command in DIR.
        --cuda-env PY: refuse (exit 2) unless tools/cuda_check.py accepts that Python's CUDA env (arch, runtimes,
        a recorded smoke test; docs/RUNBOOK.md "Máy BSOD khi chạy model mới"). --pid-file F: gpu_run's pid is in F
        while it waits or runs (removed at the end), so a script waiting on a marker can give up when the job is gone.
  python tools/gpu_run.py status [--json]
        who holds the GPU ("<label> · pid <n> · since <time>") or "free", then the queue: "queue (N):" and one line
        per waiting job in order ("1. <label> · pid <n> · waiting 12 min [high]"), and "slot 2: ..." while a light
        job shares the GPU. --json: {"holder", "free", "queue", "slot2"}.

In Python (in-process, e.g. tools/blender/blender.py, tools/comfy/comfy.py):

    from gpu_run import gpu_lock, GpuBusy
    with gpu_lock("blender render s21", wait=None):
        ...                                   # the GPU work

`blender.py render|still|turntable|keyframes|lookbook` and `comfy.py run` take the lock by themselves (never for
--dry-run, check or find), so `gpu_run.py` is only needed around other GPU commands (an ad-hoc Blender script, a
one-off ComfyUI client). A command run by gpu_run that takes the lock again does not deadlock: the holder exports
FILM_GPU_HELD=<its pid> to its children, and a child whose FILM_GPU_HELD names the pid in the owner file goes on
without locking (the same holds for nested gpu_lock() blocks in one process).

The lock is ONE file for all git worktrees of the lab: <main checkout>/out/_gpu/gpu.lock (the main checkout is found
with `git rev-parse --git-common-dir`; outside git: this repo). The holder writes gpu.owner next to it, JSON
{"label": str, "pid": int, "since": "<ISO-8601 UTC>"} (+ "eta": seconds when the job gave an estimate), and deletes
it when done. The label is cut to [A-Za-z0-9 _.:/-], 60 characters: the review monitor shows it on a public page, so
it never carries a command line or a path (callers pass short job names such as "blender render s21"). The operating
system frees the lock when the holder dies (Windows msvcrt.locking, POSIX flock); a stale gpu.owner is ignored and
cleaned by `status`.

LIGHT JOBS - a second slot (2026-11-30, asked by the lab owner: let two agents share the GPU when it has room,
with rules and careful gates): `gpu_run.py --light [--vram GB] -- <cmd>` (or gpu_lock(light=True,
vram=GB), or FILM_GPU_LIGHT=<GB> for in-process callers) declares a small job (clip/still/turntable preview, TRELLIS,
Qwen-Edit; at most LIGHT_VRAM_MAX GB). A light job takes slot 1 when it is free; otherwise it may take slot 2
(gpu2.lock, holder in gpu2.owner) only when ALL gates pass at that moment:
  gate 1  slot 1 is held by a job that declared itself light (a heavy or unknown holder always runs alone);
  gate 2  nvidia-smi answers, and free VRAM >= the declared vram + LIGHT_VRAM_MARGIN GB;
  gate 3  GPU temperature < LIGHT_TEMP_MAX C;
  gate 4  the declared vram <= LIGHT_VRAM_MAX GB (bigger declarations run as heavy).
A heavy job (the default: Cycles film renders, simulations, H3, anything not declared light) takes slot 1 and then
waits for slot 2 too, so it always runs alone. Lock order is always slot 1 then slot 2 (no deadlock); a light job never
holds both. While a light job runs in slot 2, gpu_run checks VRAM every LIGHT_WATCH s and warns on stderr when free
VRAM falls under LIGHT_VRAM_FLOOR GB. `status` shows both slots.
Light jobs queue like every job (their ticket says light); a light job not first in the queue may take slot 2 only
when every ticket ahead of it is light too, so it never jumps a waiting heavy job.

IDLE HOLDER WARNING (#115, 2026-11-30: a Blender started with --factory-startup and no OptiX rendered on the CPU
while it held the lock and blocked four agents): while a job holds a slot, gpu_lock() samples the GPU utilisation
(nvidia-smi --query-gpu=utilization.gpu) every IDLE_SAMPLE s. When it stays under IDLE_UTIL % for FILM_GPU_IDLE_WARN
seconds (default IDLE_WARN = 60; 0 = off) it prints "gpu: WARNING the GPU is idle ..." on stderr and writes
"idle_s" (seconds idle so far) and "util" (last %) into the holder's owner file; `status` shows a WARNING line under
the holder. Nothing is stopped: the holder may be loading a big scene, or rendering on the CPU (a bug: find out
which). The fields go away when the GPU works again. No nvidia-smi: no samples, no warning.

Queue (FIFO, #90): a job that finds the lock taken (or other jobs waiting) writes a ticket into queue/ next to the
lock, named <time_ns>-<pid>-<hex>.ticket (O_EXCL), JSON {"label", "pid", "since", "priority", "host"}, and keeps an OS
lock on one byte far past the JSON while it waits (so readers can still read it). Only the first ticket in order tries
the GPU lock: no job can be starved by others that poll at the right moment. A ticket whose byte lock can be taken
by someone else belongs to a dead process and is removed by whoever scans the queue (any waiter, `status`). Order:
high-priority tickets and tickets older than PRIORITY_CAP first, then by arrival.

Windows paths (#99, #107): `bash`/`sh` as the command run Git Bash (WSL's System32\\bash.exe cannot see D:/; FILM_GIT_BASH
overrides), and an explicit WSL bash/wsl.exe is refused. A Blender command started from a folder on the system drive
with relative path arguments is refused (it would write C:\\out\\...); otherwise it runs in --cwd or, from C:, in
tools/pathsafe.py's blender_cwd(), and a background Blender gets `-P tools/blender/pathguard.py` (render output, .blend
saves, Python writes and temp files never on C: outside the lab: Blender exits 5 with "film-pathguard: refused" before
writing; FILM_BLENDER_GUARD=0 turns that off). Other commands only get a warning.

VRAM RECLAIM (#162, bench L ran 6.5x slower while an idle ComfyUI kept 10.8 GB): a heavy job that got the GPU checks
free VRAM (nvidia-smi); under FILM_GPU_HEAVY_FREE_GB (default 8) it asks the local ComfyUI (FILM_COMFY_URL, localhost
only) GET /queue and, when nothing runs or waits, POST /free {unload_models, free_memory}, waits up to RECLAIM_WAIT s,
prints one line and appends a JSON line to vram.log next to the lock; still short (ComfyUI busy outside the lock,
another program) -> "gpu: WARNING only N GB VRAM free" (the job runs anyway). comfy.py's own jobs (label "comfy ...")
and light jobs never do it; gpu_lock(reclaim=False) or FILM_GPU_RECLAIM=0 turn it off.

Env: FILM_GPU_LOCK (another lock file; gpu.owner and queue/ go next to it), FILM_GPU_QUEUE=0 (no lock at all: gpu_run
runs the command at once, gpu_lock() does nothing), FILM_GPU_WAIT (default seconds to wait in blender.py/comfy.py),
FILM_GPU_PRIORITY (high|normal for in-process callers), FILM_GPU_PRIORITY_CAP (seconds, default 1200),
FILM_GPU_LIGHT=<GB> (in-process callers are light jobs), FILM_GPU_IDLE_WARN (seconds, 0 = off), FILM_GPU_HELD (set by the holder for its children; never
set it by hand), FILM_GIT_BASH, FILM_BLENDER_GUARD, FILM_GPU_RECLAIM, FILM_GPU_HEAVY_FREE_GB, FILM_COMFY_URL.
Exit codes: the command's own; 75 the wait ran out (nothing was run); 2 bad arguments or a refused command (nothing
was run, no ticket, no lock); 128+N stopped by signal N.
Stopping gpu_run (SIGTERM/SIGHUP on POSIX, Ctrl+Break on Windows) stops the command first (terminate, then kill after
TERM_GRACE seconds) and only then frees the GPU; Ctrl+C reaches the command too, so gpu_run waits for it. A hard kill
of gpu_run itself (kill -9, Windows TerminateProcess: Task Manager, Stop-Process, taskkill /F) cannot be caught: the
lock is freed while the command may still run (docs/RUNBOOK.md, "GPU queue").
"""
import contextlib
import datetime
import importlib.util
import json
import ntpath
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
BUSY_EXIT = 75                  # EX_TEMPFAIL: the GPU stayed busy for --wait seconds, the command never ran
REFUSED_EXIT = 2                # bad arguments or a refused command: nothing ran, no ticket, no lock
POLL = 1.0                      # seconds between tries while the GPU is busy
OWNER_GRACE = 0.5               # seconds to wait for a new holder's owner file before naming it "unknown"
LABEL_MAX = 60
LABEL_BAD = re.compile(r"[^A-Za-z0-9 _.:/-]+")
HELD_ENV = "FILM_GPU_HELD"
TERM_GRACE = 10.0               # seconds the command gets to exit after terminate() before it is killed
LIGHT_VRAM_DEFAULT = 6.0        # GB a light job is assumed to need when it does not say
LIGHT_VRAM_MAX = 8.0            # a job declaring more than this is not light (gate 4)
LIGHT_VRAM_MARGIN = 3.0         # GB that must stay free on top of the declared need (gate 2)
LIGHT_TEMP_MAX = 83             # C (gate 3)
LIGHT_VRAM_FLOOR = 1.0          # GB: warn while two jobs run and free VRAM drops under this
LIGHT_WATCH = 15.0              # seconds between VRAM checks of a slot-2 job
TICKET_GRACE = 2.0              # a ticket this young counts as alive (the gap between creating and locking it)
TICKET_BYTE = 1 << 30           # the byte of a ticket a waiter keeps locked (far past its JSON: readers stay free)
PRIORITY_CAP = 1200.0           # a normal ticket older than this (s) ranks with the high-priority ones
TICKET_NAME = re.compile(r"^(\d{1,20})-(\d+)-([0-9a-f]+)\.ticket$")
PATHGUARD = os.path.join(HERE, "blender", "pathguard.py")
IDLE_UTIL = 5.0                 # % GPU utilisation under which the holder counts as idle (#115)
IDLE_WARN = 60.0                # seconds idle before the warning (FILM_GPU_IDLE_WARN; 0 = off)
IDLE_SAMPLE = 10.0              # seconds between utilisation samples (shorter when the warning window is short)
GPU_LINE = re.compile(r"^GPU \d+: ([^(\n]+)", re.M)
HEAVY_FREE_GB = 8.0             # a heavy job wants at least this much free VRAM (FILM_GPU_HEAVY_FREE_GB, #162)
RECLAIM_WAIT = 10.0             # seconds to wait for VRAM to come back after ComfyUI's POST /free
COMFY_URL = "http://127.0.0.1:8188"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
COMFY_LABEL = re.compile(r"(^|: )comfy\b")     # comfy.py's own jobs ("comfy run <wid>", "comfy free") need its models

if os.name == "nt":
    import msvcrt
else:
    import fcntl

_depth = 0                      # nested gpu_lock() blocks of this process that hold the lock


class GpuBusy(TimeoutError):
    """The GPU stayed busy for the whole wait; nothing ran."""

    def __init__(self, waited, holder):
        self.waited, self.holder = waited, holder
        super().__init__(f"the GPU is still busy after {waited:.0f} s (held by: {describe(holder)})")


class Refused(ValueError):
    """A command gpu_run will not start (exit 2, before any ticket or lock)."""


# --- places ------------------------------------------------------------------------------------------------------
_main = None


def main_checkout():
    """The main checkout of this repo (shared by every git worktree), else this repo's folder."""
    global _main
    if _main is None:
        _main = REPO
        try:
            r = subprocess.run(["git", "-C", REPO, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                               capture_output=True, text=True, timeout=10)
            common = r.stdout.strip()
            if r.returncode == 0 and common:
                common = os.path.normpath(common if os.path.isabs(common) else os.path.join(REPO, common))
                if os.path.basename(common) == ".git":
                    _main = os.path.dirname(common)
        except (OSError, subprocess.SubprocessError):
            pass
    return _main


def lock_path():
    env = (os.environ.get("FILM_GPU_LOCK") or "").strip()
    return os.path.abspath(env) if env else os.path.join(main_checkout(), "out", "_gpu", "gpu.lock")


def owner_path(lock=None):
    return os.path.join(os.path.dirname(lock or lock_path()), "gpu.owner")


def lock2_path(lock=None):
    return os.path.join(os.path.dirname(lock or lock_path()), "gpu2.lock")


def owner2_path(lock=None):
    return os.path.join(os.path.dirname(lock or lock_path()), "gpu2.owner")


def gpu_query():
    """(free_gb, total_gb, temp_c) from nvidia-smi, or None when it cannot be read (then no second slot).
    FILM_GPU_FAKE_SMI="free,total,temp" (MiB, MiB, C) replaces nvidia-smi in tests."""
    fake = os.environ.get("FILM_GPU_FAKE_SMI")
    try:
        if fake:
            first = fake
        else:
            r = subprocess.run(["nvidia-smi", "--query-gpu=memory.free,memory.total,temperature.gpu",
                                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
            first = r.stdout.strip().splitlines()[0]
        free, total, temp = (float(x) for x in first.split(","))
        return free / 1024.0, total / 1024.0, temp
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def gpu_util():
    """GPU utilisation in % (the highest over the GPUs) from nvidia-smi, or None when it cannot be read.
    FILM_GPU_FAKE_UTIL=<percent> replaces nvidia-smi in tests."""
    fake = os.environ.get("FILM_GPU_FAKE_UTIL")
    try:
        if fake:
            return float(fake)
        r = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10)
        vals = [float(x) for x in r.stdout.split() if x.strip()]
        return max(vals) if r.returncode == 0 and vals else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def gpu_list():
    """GPU names from `nvidia-smi -L`: a list ([] when nvidia-smi runs but lists no GPU, e.g. the driver is down), or
    None when nvidia-smi cannot be started (not installed: cannot tell). FILM_GPU_FAKE_LIST="none" | "name,name"
    replaces it in tests."""
    fake = (os.environ.get("FILM_GPU_FAKE_LIST") or "").strip()
    if fake:
        return [] if fake.lower() == "none" else [n.strip() for n in fake.split(",") if n.strip()]
    try:
        r = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    names = [m.group(1).strip() for m in GPU_LINE.finditer(r.stdout or "")]
    return names if r.returncode == 0 else []


def idle_window():
    """FILM_GPU_IDLE_WARN seconds (default IDLE_WARN); 0 or less = no idle watch."""
    try:
        v = float(os.environ.get("FILM_GPU_IDLE_WARN") or IDLE_WARN)
    except ValueError:
        return IDLE_WARN
    return max(0.0, v)


class IdleWatch:
    """While a job holds a slot: sample gpu_util(); after `window` s under IDLE_UTIL % warn once on stderr and keep
    "idle_s"/"util" in the owner file (status shows them); busy again -> the fields go. Never stops the job."""

    def __init__(self, owner_file, label, window=None):
        self.path, self.label = owner_file, label
        self.window = idle_window() if window is None else window
        self.step = min(IDLE_SAMPLE, max(0.05, self.window / 4))
        self.stop = threading.Event()
        self.thread = None
        self.warned = False

    def start(self):
        if self.window > 0:
            self.thread = threading.Thread(target=self._run, name="gpu-idle-watch", daemon=True)
            self.thread.start()
        return self

    def close(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=15)

    def _owner(self, idle=None, util=None):
        """Add (idle given) or drop the idle fields of our own owner file; never after close() was asked for."""
        data = read_owner(path=self.path)
        if not data or data.get("pid") != os.getpid():
            return
        if idle is None:
            if "idle_s" not in data:
                return
            data.pop("idle_s", None)
            data.pop("util", None)
        else:
            data["idle_s"], data["util"] = round(idle), round(util, 1)
        tmp = f"{self.path}.{os.getpid()}.idle.tmp"
        with contextlib.suppress(OSError):
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                json.dump(data, f)
                f.write("\n")
            if not self.stop.is_set():
                os.replace(tmp, self.path)
        with contextlib.suppress(OSError):
            os.remove(tmp)

    def _run(self):
        low_since = None
        while not self.stop.wait(self.step):
            util = gpu_util()
            if util is None:
                if low_since is None and not self.warned:
                    return                  # no nvidia-smi: nothing to watch
                continue
            now = time.monotonic()
            if util < IDLE_UTIL:
                low_since = now if low_since is None else low_since
                idle = now - low_since + self.step          # the first low sample stands for the step before it
                if idle >= self.window:
                    if not self.warned:
                        self.warned = True
                        print(f"gpu: WARNING the GPU is idle ({util:.0f} % < {IDLE_UTIL:g} %) for {idle:.0f} s while "
                              f"'{self.label}' holds it: loading a scene, or rendering on the CPU? (#115; nothing "
                              "is stopped)", file=sys.stderr, flush=True)
                    self._owner(idle, util)
            else:
                if self.warned:
                    print(f"gpu: the GPU works again ({util:.0f} %) for '{self.label}'", file=sys.stderr, flush=True)
                    self._owner()
                low_since, self.warned = None, False


# --- VRAM held by an idle ComfyUI (#162) --------------------------------------------------------------------------
def heavy_free_gb():
    try:
        return float(os.environ.get("FILM_GPU_HEAVY_FREE_GB") or HEAVY_FREE_GB)
    except ValueError:
        return HEAVY_FREE_GB


def reclaim_enabled():
    return (os.environ.get("FILM_GPU_RECLAIM") or "1").strip().lower() not in ("0", "off", "no", "false")


def comfy_url(env=None):
    """FILM_COMFY_URL (default 127.0.0.1:8188) when it names this machine, else None (never a remote server)."""
    env = os.environ if env is None else env
    url = (env.get("FILM_COMFY_URL") or COMFY_URL).strip().rstrip("/")
    try:
        host = urllib.parse.urlsplit(url).hostname
    except ValueError:
        return None
    return url if host in LOCAL_HOSTS else None


def _http(method, url, body=None, timeout=3.0):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:          # noqa: S310 - local ComfyUI only
        raw = r.read(1 << 20)
    return json.loads(raw.decode("utf-8")) if raw.strip() else {}


def comfy_idle(url, timeout=3.0):
    """True: ComfyUI answers GET /queue with nothing running or pending · False: it has a job · None: no answer."""
    try:
        q = _http("GET", url + "/queue", timeout=timeout)
    except (OSError, ValueError):
        return None
    if not isinstance(q, dict):
        return None
    return not (q.get("queue_running") or q.get("queue_pending"))


def reclaim_vram(label, lock=None, *, query=None, need_gb=None, wait=None, say=None):
    """A heavy job that just got the GPU (#162: an idle ComfyUI kept 10.8 GB and made a bench 6.5x slower): when free
    VRAM is under need_gb (FILM_GPU_HEAVY_FREE_GB, default 8) and the local ComfyUI (FILM_COMFY_URL) answers GET
    /queue with no job, POST /free {unload_models, free_memory} and wait up to RECLAIM_WAIT s for the VRAM. One line
    on stderr and one JSON line in <lock folder>/vram.log either way; still short -> a WARNING (nothing is stopped).
    Plain HTTP (tools/comfy/comfy.py is not imported). -> the log record, or None when nothing had to be done."""
    query = query or gpu_query
    say = say or (lambda m: print(m, file=sys.stderr, flush=True))
    need = heavy_free_gb() if need_gb is None else float(need_gb)
    q = query()
    if q is None:
        return None                     # no nvidia-smi: cannot tell
    free0 = q[0]
    if free0 >= need:
        return None
    rec = {"time": _now_iso(), "label": clean_label(label), "free_gb": round(free0, 2), "need_gb": need,
           "comfy": None, "action": "none"}
    url = comfy_url()
    idle = comfy_idle(url) if url else None
    rec["comfy"] = {True: "idle", False: "busy", None: "absent"}[idle]
    free = free0
    if idle:
        try:
            _http("POST", url + "/free", {"unload_models": True, "free_memory": True}, timeout=10.0)
            rec["action"] = "free"
        except (OSError, ValueError) as e:
            rec["action"] = f"free failed ({type(e).__name__})"
        if rec["action"] == "free":
            end = time.monotonic() + (RECLAIM_WAIT if wait is None else wait)
            while True:
                q = query()
                free = q[0] if q else free
                if free >= need or time.monotonic() >= end:
                    break
                time.sleep(0.5)
            say(f"gpu: ComfyUI was idle and held VRAM ({free0:.1f} GB free < {need:g} GB): POST /free -> "
                f"{free:.1f} GB free ({rec['label']})")
    rec["free_after_gb"] = round(free, 2)
    if free < need:
        why = {"busy": "ComfyUI has a job running outside the GPU lock",
               "absent": "no local ComfyUI answers: another program holds it",
               "idle": "even after ComfyUI's /free"}[rec["comfy"]]
        say(f"gpu: WARNING only {free:.1f} GB VRAM free (< {need:g} GB) for '{rec['label']}': {why} "
            "(nvidia-smi shows who; the job runs anyway, maybe slower)")
    try:
        with open(os.path.join(os.path.dirname(lock or lock_path()), "vram.log"), "a", encoding="utf-8",
                  newline="\n") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass
    return rec


def light_gate(vram, lock=None):
    """(ok, reason): the four gates for running a light job in slot 2 next to the slot-1 holder."""
    if vram > LIGHT_VRAM_MAX:
        return False, f"declared {vram:g} GB > {LIGHT_VRAM_MAX:g} GB: not a light job"
    owner = read_owner(lock)
    if not owner or not owner.get("light"):
        return False, "slot 1 holder is heavy or unknown: it runs alone"
    q = gpu_query()
    if q is None:
        return False, "nvidia-smi unreadable"
    free, _total, temp = q
    if free < vram + LIGHT_VRAM_MARGIN:
        return False, f"free VRAM {free:.1f} GB < {vram:g} + {LIGHT_VRAM_MARGIN:g} GB"
    if temp >= LIGHT_TEMP_MAX:
        return False, f"GPU {temp:.0f} C >= {LIGHT_TEMP_MAX} C"
    return True, f"free VRAM {free:.1f} GB, {temp:.0f} C"


def light_beside_slot2(vram, f2):
    """A light job that just took slot 1: True when slot 2 is free, or when free VRAM and temperature allow running
    next to the job in slot 2 (gates 2-3; the slot-2 job is light by construction). f2: an open gpu2.lock handle."""
    if _try_lock(f2):
        _unlock(f2)
        return True
    q = gpu_query()
    return bool(q) and q[0] >= vram + LIGHT_VRAM_MARGIN and q[2] < LIGHT_TEMP_MAX


def queue_dir(lock=None):
    """The ticket folder: queue/ next to the lock file (out/_gpu/queue of the main checkout by default)."""
    return os.path.join(os.path.dirname(lock or lock_path()), "queue")


def enabled():
    return (os.environ.get("FILM_GPU_QUEUE") or "1").strip().lower() not in ("0", "off", "no", "false")


def default_wait():
    """FILM_GPU_WAIT seconds, else None (wait as long as it takes)."""
    try:
        v = float(os.environ.get("FILM_GPU_WAIT") or "")
    except ValueError:
        return None
    return v if v >= 0 else None


def priority_cap():
    try:
        v = float(os.environ.get("FILM_GPU_PRIORITY_CAP") or "")
    except ValueError:
        return PRIORITY_CAP
    return v if v >= 0 else PRIORITY_CAP


def clean_label(label):
    """A label safe for the public review page: [A-Za-z0-9 _.:/-], at most 60 characters, never empty."""
    s = " ".join(LABEL_BAD.sub(" ", str(label or "")).split())[:LABEL_MAX].strip()
    return s or "gpu-job"


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_sibling(name):
    """tools/<name>.py loaded by path (gpu_run.py may itself be loaded by path, without tools/ on sys.path), or None."""
    path = os.path.join(HERE, name + ".py")
    if not os.path.isfile(path):
        return None
    sp = importlib.util.spec_from_file_location("film_gpu_run_" + name, path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


# --- owner file --------------------------------------------------------------------------------------------------
def read_owner(lock=None, path=None):
    """The owner JSON as a dict, or None (no file, unreadable)."""
    try:
        with open(path or owner_path(lock), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def describe(owner):
    if not owner:
        return "unknown (no gpu.owner)"
    kind = f" · light {owner.get('vram')} GB" if owner.get("light") else ""
    return f"{owner.get('label', '?')} · pid {owner.get('pid', '?')} · since {owner.get('since', '?')}{kind}"


def _write_owner(lock, label, light=False, vram=None, eta=None, path=None):
    path = path or owner_path(lock)
    data = {"label": label, "pid": os.getpid(), "since": _now_iso()}
    if light:
        data["light"], data["vram"] = True, vram
    if eta is not None:
        with contextlib.suppress(TypeError, ValueError):
            data["eta"] = round(float(eta), 1)
    tmp = f"{path}.{os.getpid()}.tmp"
    for _ in range(5):                  # Windows: a reader may have the file open for a moment
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                json.dump(data, f)
                f.write("\n")
            os.replace(tmp, path)
            return data
        except OSError:
            time.sleep(0.05)
    with contextlib.suppress(OSError):
        os.remove(tmp)
    return data                         # the owner file is advisory: the lock itself is what counts


def _remove_owner(lock, path=None):
    _remove(path or owner_path(lock))


def _remove(path, tries=5):
    """Remove a file; True when it is gone. Windows: a reader may hold it open for a moment (sharing violation)."""
    for _ in range(tries):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            time.sleep(0.05)
    return False


# --- the lock itself -----------------------------------------------------------------------------------------------
def _try_lock(f):
    """True when this open file now holds the exclusive lock (non-blocking)."""
    try:
        if os.name == "nt":
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(f):
    with contextlib.suppress(OSError):
        if os.name == "nt":
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _open(lock):
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    return open(lock, "a+b")


def held_by_parent(lock=None):
    """True when FILM_GPU_HELD names the pid that the owner file says holds the lock (we run inside its job)."""
    held = (os.environ.get(HELD_ENV) or "").strip()
    if not held:
        return False
    for path in (owner_path(lock), owner2_path(lock)):
        owner = read_owner(lock, path)
        if owner and str(owner.get("pid")) == held:
            return True
    return False


def status(lock=None):
    """(holder dict or None, free?) — checks the lock itself, so a stale owner file left by a killed job reads free."""
    lock = lock or lock_path()
    if not os.path.exists(lock):
        return None, True
    with _open(lock) as f:
        if _try_lock(f):
            _remove_owner(lock)         # nobody holds it: an owner file here is stale
            _unlock(f)
            return None, True
    return read_owner(lock), False


def status2(lock=None):
    """(holder dict or None, free?) of slot 2."""
    lock2 = lock2_path(lock)
    if not os.path.exists(lock2):
        return None, True
    with _open(lock2) as f:
        if _try_lock(f):
            _remove_owner(lock, owner2_path(lock))
            _unlock(f)
            return None, True
    return read_owner(lock, owner2_path(lock)), False


def _light_default():
    """FILM_GPU_LIGHT=<GB> makes in-process callers light (blender.py, comfy.py); empty/0 = heavy."""
    try:
        v = float(os.environ.get("FILM_GPU_LIGHT") or 0)
    except ValueError:
        return None
    return v if v > 0 else None


# --- the queue (FIFO tickets, #90) -----------------------------------------------------------------------------------
def _byte_lock(fd):
    """Lock TICKET_BYTE of an open ticket (non-blocking). True when this fd now holds it."""
    try:
        if os.name == "nt":
            os.lseek(fd, TICKET_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _byte_unlock(fd):
    with contextlib.suppress(OSError):
        if os.name == "nt":
            os.lseek(fd, TICKET_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)


def normalize_priority(value):
    """'high' or 'normal' (None reads FILM_GPU_PRIORITY)."""
    v = str(value if value is not None else os.environ.get("FILM_GPU_PRIORITY") or "normal").strip().lower()
    return "high" if v == "high" else "normal"


def _newest_ticket_ns(qdir):
    """The arrival stamp of the newest ticket in the queue folder (0 when it is empty)."""
    try:
        names = os.listdir(qdir)
    except OSError:
        return 0
    return max((int(m.group(1)) for m in map(TICKET_NAME.match, names) if m), default=0)


class Ticket:
    """This process's place in the queue: an O_EXCL file kept open with its byte lock held until it is closed.
    The arrival stamp in its name orders the queue, so it never goes back (#234): a new ticket is stamped after the
    newest one waiting even when the wall clock stepped back (WSL2 time sync, NTP), and a waiter whose ticket
    vanished takes its new one with the old stamp (t_ns) and keeps its place."""

    def __init__(self, lock, label, priority="normal", light=False, t_ns=None):
        qdir = queue_dir(lock)
        os.makedirs(qdir, exist_ok=True)
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0)
        keep = t_ns
        while True:
            t_ns = keep if keep is not None else max(time.time_ns(), _newest_ticket_ns(qdir) + 1)
            self.path = os.path.join(qdir, f"{t_ns:020d}-{os.getpid()}-{secrets.token_hex(3)}.ticket")
            try:
                self.fd = os.open(self.path, flags)
                break
            except FileExistsError:
                continue
        self.t_ns = t_ns
        self.data = {"label": clean_label(label), "pid": os.getpid(), "since": _now_iso(),
                     "priority": normalize_priority(priority), "host": socket.gethostname()[:60],
                     "light": bool(light)}
        os.write(self.fd, (json.dumps(self.data) + "\n").encode("utf-8"))
        # A scanner may hold the byte for an instant while it tests whether this ticket is alive: try for a second
        # before giving up, and leave neither the descriptor nor the file behind when it fails.
        end = time.monotonic() + 1.0
        while not _byte_lock(self.fd):
            if time.monotonic() >= end:
                fd, self.fd = self.fd, None
                with contextlib.suppress(OSError):
                    os.close(fd)
                _remove(self.path)
                raise OSError(f"cannot lock the new ticket {self.path}")
            time.sleep(0.02)

    def close(self):
        """Give the place up: unlock, close, remove (a scanner removes it when the remove loses a race)."""
        fd, self.fd = self.fd, None
        if fd is None:
            return
        _byte_unlock(fd)
        with contextlib.suppress(OSError):
            os.close(fd)
        _remove(self.path)


def _ticket_alive(path, t_ns, now_ns):
    """A ticket's process still waits: its byte lock cannot be taken (or it is younger than TICKET_GRACE). A stamp
    ahead of the clock (the clock stepped back, #234) gets no grace: a dead ticket must not block the queue until
    the clock catches up."""
    if 0 <= (now_ns - t_ns) / 1e9 < TICKET_GRACE:
        return True
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except FileNotFoundError:
        return False
    except OSError:
        return True                     # cannot open it now (Windows sharing): treat as alive, look again later
    try:
        if _byte_lock(fd):
            _byte_unlock(fd)
            return False
        return True
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _read_ticket(path):
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read(4096).decode("utf-8", "replace").strip() or "{}")
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _scan_queue(lock=None, own=None):
    """The live tickets in queue order (dead ones removed): [{"path", "t_ns", "label", "pid", "since", "priority",
    "waited_s", "class"}]. own: this process's ticket path (alive by definition)."""
    qdir = queue_dir(lock)
    try:
        names = os.listdir(qdir)
    except OSError:
        return []
    now_ns, cap, out = time.time_ns(), priority_cap(), []
    for name in names:
        m = TICKET_NAME.match(name)
        if not m:
            continue
        path = os.path.join(qdir, name)
        t_ns, pid = int(m.group(1)), int(m.group(2))
        if path != own and not _ticket_alive(path, t_ns, now_ns):
            _remove(path)
            continue
        data = _read_ticket(path)
        waited = max(0.0, (now_ns - t_ns) / 1e9)
        prio = "high" if data.get("priority") == "high" else "normal"
        out.append({"path": path, "t_ns": t_ns, "pid": pid, "label": clean_label(data.get("label")),
                    "since": data.get("since"), "priority": prio, "waited_s": round(waited, 1),
                    "class": 0 if prio == "high" or waited > cap else 1, "light": bool(data.get("light"))})
    out.sort(key=lambda t: (t["class"], t["t_ns"], t["pid"]))
    return out


def queue_list(lock=None):
    """The waiting jobs in order: [{"label", "pid", "since", "waited_s", "priority"}] (dead tickets are cleaned)."""
    return [{k: t[k] for k in ("label", "pid", "since", "waited_s", "priority", "light")}
            for t in _scan_queue(lock or lock_path())]


@contextlib.contextmanager
def gpu_lock(label="gpu-job", wait=None, *, on_wait=None, quiet=False, priority=None, eta=None, light=None, vram=None,
             reclaim=None):
    """Hold the lab's GPU for the block. wait: seconds before GpuBusy is raised, queue time included (None = no
    limit). on_wait(owner dict or None): called when the wait starts and when the holder changes (for a progress line).
    priority: 'high' | 'normal' (None: FILM_GPU_PRIORITY). eta: the job's estimate in seconds (shown by `status`).
    light=True (or FILM_GPU_LIGHT=<GB>): a small job that may share the GPU with another light job (slot 2, gated:
    see the module doc); vram: GB it needs (default LIGHT_VRAM_DEFAULT). Heavy jobs (default) hold both slots.
    reclaim: once a heavy job holds the GPU it checks free VRAM and frees an idle ComfyUI's models (reclaim_vram,
    #162); None = yes unless the label is comfy.py's own ("comfy run ...": it needs its models) or FILM_GPU_RECLAIM=0.
    Yields the owner dict written for this job (slot 2: with "slot": 2), or None when no lock was taken
    (FILM_GPU_QUEUE=0, or the lock is already held by this process or by the parent job that started us)."""
    global _depth
    lock = lock_path()
    if not enabled() or _depth > 0 or held_by_parent(lock):
        _depth += 1
        try:
            yield None
        finally:
            _depth -= 1
        return
    if light is None:
        env_gb = _light_default()
        light, vram = (True, vram or env_gb) if env_gb else (False, vram)
    vram = float(vram or LIGHT_VRAM_DEFAULT) if light else None
    if light and vram > LIGHT_VRAM_MAX:
        light, vram = False, None             # gate 4: too big to share, runs alone
    label = clean_label(label)
    f1, f2 = _open(lock), _open(lock2_path(lock))
    t0, last, said = time.monotonic(), (), ()
    ticket, held, slot = None, [], 0
    try:
        if not _scan_queue(lock) and _try_lock(f1):             # free and nobody waiting: take it at once
            if light and not light_beside_slot2(vram, f2):        # slot 2 busy and no room next to it: queue up
                _unlock(f1)
            else:
                held.append(f1)
                slot = 1
        if not slot:
            ticket = Ticket(lock, label, priority, light=bool(light))
            while True:
                q = _scan_queue(lock, own=ticket.path)
                place = next((i for i, t in enumerate(q, 1) if t["path"] == ticket.path), 0)
                if not place:                       # our ticket vanished (queue/ cleared by hand, or a scanner
                    stamp = ticket.t_ns             # took it for dead): a new one with the old stamp, same place
                    ticket.close()
                    ticket = Ticket(lock, label, priority, light=bool(light), t_ns=stamp)
                    continue
                if place == 1 and _try_lock(f1):
                    if light and not light_beside_slot2(vram, f2):    # gates 2-3 next to a busy slot 2
                        _unlock(f1)
                    else:
                        held.append(f1)
                        slot = 1
                        break
                if light and all(t.get("light") for t in q[:place - 1]):     # never jump a waiting heavy job
                    ok, _why = light_gate(vram, lock)
                    if ok and _try_lock(f2):
                        if light_gate(vram, lock)[0]:          # re-check: the slot-1 holder may have changed
                            held.append(f2)
                            slot = 2
                            break
                        _unlock(f2)
                owner = read_owner(lock)
                waited = time.monotonic() - t0
                if owner is None and waited < OWNER_GRACE and (wait is None or waited < wait):
                    time.sleep(0.05)        # the holder took the lock a moment ago: its owner file is on the way
                    continue
                key = (owner or {}).get("pid"), (owner or {}).get("label")
                if (key, place, len(q)) != said:
                    said = (key, place, len(q))
                    if not quiet:
                        print(f"gpu: waiting for the GPU (held by: {describe(owner)}; place {place} of {len(q)})",
                              file=sys.stderr, flush=True)
                if key != last:
                    last = key
                    if on_wait:
                        with contextlib.suppress(Exception):
                            on_wait(owner)
                waited = time.monotonic() - t0
                if wait is not None and waited >= wait:
                    raise GpuBusy(waited, owner)
                time.sleep(POLL if wait is None else max(0.0, min(POLL, wait - waited)))
        if slot == 1:
            owner = _write_owner(lock, label, light, vram, eta)
            if ticket is not None:
                ticket.close()
                ticket = None
            if not light:                         # heavy: also wait for a light job in slot 2 to finish
                told = False
                try:
                    while not _try_lock(f2):
                        other = read_owner(lock, owner2_path(lock))
                        if not told:
                            told = True
                            if not quiet:
                                print(f"gpu: waiting for slot 2 to empty (held by: {describe(other)})",
                                      file=sys.stderr, flush=True)
                            if on_wait:
                                with contextlib.suppress(Exception):
                                    on_wait(other)
                        waited = time.monotonic() - t0
                        if wait is not None and waited >= wait:
                            raise GpuBusy(waited, other)
                        time.sleep(POLL if wait is None else max(0.0, min(POLL, wait - waited)))
                except BaseException:             # gave up (GpuBusy, a stop signal): no owner file left behind
                    _remove_owner(lock)
                    raise
                held.append(f2)
                if reclaim is None:
                    reclaim = reclaim_enabled() and not COMFY_LABEL.search(label)
                if reclaim:
                    with contextlib.suppress(Exception):        # advisory: never stops the job
                        reclaim_vram(label, lock)
        else:
            owner = _write_owner(lock, label, light, vram, eta, path=owner2_path(lock))
            ticket.close()
            ticket = None
        if (last or slot == 2) and not quiet:
            kind = f", light {vram:g} GB" if light else ""
            print(f"gpu: got the GPU (slot {slot}{kind}) after {time.monotonic() - t0:.0f} s ({label})",
                  file=sys.stderr, flush=True)
        if slot == 2:
            owner = dict(owner, slot=2)          # slot 1 yields the owner file as before
        prev = os.environ.get(HELD_ENV)
        os.environ[HELD_ENV] = str(os.getpid())
        _depth += 1
        watch = IdleWatch(owner2_path(lock) if slot == 2 else owner_path(lock), label).start()
        try:
            yield owner
        finally:
            watch.close()
            _depth -= 1
            if prev is None:
                os.environ.pop(HELD_ENV, None)
            else:
                os.environ[HELD_ENV] = prev
            _remove_owner(lock, owner2_path(lock) if slot == 2 else None)
    finally:
        if ticket is not None:
            ticket.close()
        for f in reversed(held):
            _unlock(f)
        f1.close()
        f2.close()


# --- the command (#99, #107) ---------------------------------------------------------------------------------------
WSL_BASH = ("\\system32\\bash.exe", "\\sysnative\\bash.exe", "\\windowsapps\\bash.exe")


def _wsl_path(path):
    p = str(path).replace("/", "\\").lower()
    return p.endswith(WSL_BASH) or ntpath.basename(p) in ("wsl.exe", "wsl")


def git_bash(*, which=shutil.which, isfile=os.path.isfile, env=None):
    """Git Bash's bash.exe on Windows, or None: FILM_GIT_BASH; next to `git` on PATH; the usual install folders."""
    env = os.environ if env is None else env
    cands = [env.get("FILM_GIT_BASH") or ""]
    g = which("git")
    if g:
        d = ntpath.dirname(g)
        cands += [ntpath.join(d, "..", "bin", "bash.exe"), ntpath.join(d, "..", "usr", "bin", "bash.exe"),
                  ntpath.join(d, "..", "..", "bin", "bash.exe")]
    cands += [r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"]
    if env.get("LOCALAPPDATA"):
        cands.append(ntpath.join(env["LOCALAPPDATA"], "Programs", "Git", "bin", "bash.exe"))
    for c in cands:
        if c and not _wsl_path(c) and isfile(c):
            return ntpath.normpath(c)
    return None


def resolve_command(cmd, *, nt=None, which=shutil.which, isfile=os.path.isfile, env=None, say=None):
    """The command to start, before the lock is taken. On Windows a bare `bash`/`sh` becomes Git Bash (a bare name
    would start WSL's System32\\bash.exe, which cannot see D:/); an explicit WSL bash or wsl.exe is refused (Refused),
    as is a bare bash when only WSL's is found. Elsewhere the command is unchanged."""
    nt = os.name == "nt" if nt is None else nt
    cmd = list(cmd)
    if not nt or not cmd:
        return cmd
    say = say or (lambda msg: print(msg, file=sys.stderr, flush=True))
    exe = str(cmd[0])
    fix = '"C:/Program Files/Git/bin/bash.exe" x.sh (docs/RUNBOOK.md: gpu_run và bash trên Windows)'
    if _wsl_path(exe) and ("\\" in exe or "/" in exe or ntpath.basename(exe).lower().startswith("wsl")):
        raise Refused(f"{exe} is WSL: it cannot see D:/ paths; run Git Bash by its path instead: {fix}")
    name = ntpath.basename(exe).lower()
    if name not in ("bash", "bash.exe", "sh", "sh.exe") or "\\" in exe or "/" in exe:
        return cmd
    found = git_bash(which=which, isfile=isfile, env=env)
    if not found:
        w = which(exe)
        if w and not _wsl_path(w):
            found = w
        else:
            raise Refused(f"`{exe}` would start WSL bash ({w or 'System32'}), which cannot see D:/ paths, and no Git "
                          f"Bash was found (FILM_GIT_BASH): {fix}")
    say(f"gpu_run: {exe} -> {found} (Git Bash; WSL bash cannot see D:/)")
    return [found] + cmd[1:]


def blender_guard(cmd, env=None, guard_exists=None, say=None):
    """cmd with `-P tools/blender/pathguard.py` after `-b`/`--background` (and after a .blend right behind it), for a
    background Blender; unchanged when it is not background, already guarded or FILM_BLENDER_GUARD=0. When the guard
    script is missing in this checkout (#99: not written yet) nothing is injected (a missing -P file would make
    Blender print an error, then exit 1 or run on unguarded) and `say` gets a warning."""
    env = os.environ if env is None else env
    if (env.get("FILM_BLENDER_GUARD") or "1").strip().lower() in ("0", "off", "no", "false"):
        return list(cmd)
    if not (os.path.isfile(PATHGUARD) if guard_exists is None else guard_exists):
        if say and any(t in ("-b", "--background") for t in cmd[1:]):
            say("gpu_run: WARNING: tools/blender/pathguard.py is missing (#99): this Blender runs without the output "
                "guard; give absolute output paths on D:")
        return list(cmd)
    cmd = list(cmd)
    head = cmd[:cmd.index("--")] if "--" in cmd else cmd
    if any(os.path.basename(str(c)) == "pathguard.py" for c in head):
        return cmd
    for i, tok in enumerate(head[1:], 1):
        if tok in ("-b", "--background"):
            at = i + 1
            if at < len(head) and str(head[at]).lower().endswith(".blend"):
                at += 1
            return cmd[:at] + ["-P", PATHGUARD] + cmd[at:]
    return cmd


def plan_command(cmd, cwd=None, *, nt=None, which=shutil.which, isfile=os.path.isfile, env=None, getcwd=os.getcwd,
                 sysdrive=None, ps=None, say=None):
    """-> (command, cwd to run it in or None). Refused before any ticket or lock: WSL bash (resolve_command); a
    Blender command started from a folder on the system drive with relative path arguments (#99). A Blender command
    from C: runs in pathsafe.blender_cwd(); a background Blender gets the pathguard. Other commands: a warning."""
    nt = os.name == "nt" if nt is None else nt
    env = os.environ if env is None else env
    say = say or (lambda msg: print(msg, file=sys.stderr, flush=True))
    cmd = resolve_command(cmd, nt=nt, which=which, isfile=isfile, env=env, say=say)
    if not cmd:
        return cmd, cwd
    ps = ps if ps is not None else _load_sibling("pathsafe")
    exe_name = ntpath.basename(os.path.basename(str(cmd[0]))).lower()
    if ps is None:
        if exe_name.startswith("blender"):
            say("gpu_run: WARNING: tools/pathsafe.py missing: no path checks for this Blender command")
        return cmd, cwd
    run_cwd = cwd or getcwd()
    sd = sysdrive if sysdrive is not None else ps.system_drive(env, nt=nt)
    on_sys = bool(nt and sd and ntpath.splitdrive(run_cwd)[0].upper() == sd)
    rel = ps.relative_path_args(cmd[1:], nt=nt)
    if ps.is_blender(cmd[0]):
        if on_sys and rel:
            raise Refused(f"Blender from {run_cwd} (system drive {sd}) with relative paths {', '.join(rel)}: they "
                          "would land on C: (C:\\out\\...). Give absolute paths on D: or --cwd <a folder on D:> "
                          "(docs/RUNBOOK.md: Blender ghi nhầm vào ổ C:)")
        if cwd is None and on_sys:
            cwd = ps.blender_cwd()
        if nt:                          # POSIX renders to /tmp are legitimate: the guard is for the Windows lab PC
            cmd = blender_guard(cmd, env, say=say)
    elif on_sys and rel:
        say(f"gpu_run: WARNING: relative paths {', '.join(rel)} while the current folder {run_cwd} is on the system "
            f"drive {sd}: outputs may land on C:; prefer absolute paths on D: or --cwd")
    return cmd, cwd


def cuda_gate(python):
    """--cuda-env: tools/cuda_check.py require(python) (Refused when it refuses or is missing)."""
    cc = _load_sibling("cuda_check")
    if cc is None:
        raise Refused("--cuda-env: tools/cuda_check.py is missing in this checkout")
    try:
        cc.require(python)
    except cc.Refused as e:
        raise Refused(f"--cuda-env {python}: {e}") from None


# --- CLI -----------------------------------------------------------------------------------------------------------
USAGE = ("usage: gpu_run.py [--label L] [--wait SEC] [--priority high|normal] [--light [--vram GB]] [--cwd DIR] "
         "[--cuda-env PY] [--pid-file F] -- <command ...>  |  gpu_run.py status [--json]")
VALUE_OPTS = ("--label", "--wait", "--priority", "--cwd", "--cuda-env", "--pid-file", "--vram")


def _parse(argv):
    """-> {"label", "wait", "priority", "cwd", "cuda_env", "pid_file", "cmd"}; SystemExit(message) on bad input."""
    o = {"label": os.environ.get("FILM_AGENT") or "gpu-job", "wait": None, "priority": None, "cwd": None,
         "cuda_env": None, "pid_file": None, "light": False, "vram": None, "cmd": []}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            o["cmd"] = argv[i + 1:]
            return o
        if "=" in a and a.split("=", 1)[0] in VALUE_OPTS:
            argv = argv[:i] + a.split("=", 1) + argv[i + 1:]
            a = argv[i]
        if a in VALUE_OPTS:
            if i + 1 >= len(argv):
                raise SystemExit(f"gpu_run: {a} needs a value\n{USAGE}")
            v = argv[i + 1]
            if a == "--wait":
                try:
                    o["wait"] = float(v)
                except ValueError:
                    raise SystemExit(f"gpu_run: --wait must be seconds, not {v!r}\n{USAGE}") from None
                if o["wait"] < 0:
                    raise SystemExit(f"gpu_run: --wait must be >= 0\n{USAGE}")
            elif a == "--priority":
                if v not in ("high", "normal"):
                    raise SystemExit(f"gpu_run: --priority must be high or normal, not {v!r}\n{USAGE}")
                o["priority"] = v
            elif a == "--vram":
                try:
                    o["vram"] = float(v)
                except ValueError:
                    raise SystemExit(f"gpu_run: --vram must be GB, not {v!r}\n{USAGE}") from None
            elif a == "--cwd":
                if not os.path.isdir(v):
                    raise SystemExit(f"gpu_run: --cwd {v}: no such folder\n{USAGE}")
                o["cwd"] = os.path.abspath(v)
            else:
                o[a[2:].replace("-", "_")] = v
            i += 2
            continue
        if a == "--light":
            o["light"] = True
            i += 1
            continue
        if a.startswith("-"):
            raise SystemExit(f"gpu_run: unknown option {a}\n{USAGE}")
        o["cmd"] = argv[i:]             # the command starts here (no `--`)
        return o
    return o


class _Stop(BaseException):
    """A stop signal for gpu_run itself (raised once by the handler)."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


def stop_signals():
    """The signals that stop gpu_run gracefully: SIGTERM (+ SIGHUP) on POSIX, Ctrl+Break (SIGBREAK) on Windows."""
    names = ("SIGTERM", "SIGHUP", "SIGBREAK")
    return [getattr(signal, n) for n in names if hasattr(signal, n)]


def stop_child(proc, grace=None):
    """Terminate the command, kill it after `grace` seconds, wait until it is gone (before the GPU lock is freed)."""
    grace = TERM_GRACE if grace is None else grace
    if proc.poll() is not None:
        return
    with contextlib.suppress(OSError):
        proc.terminate()
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()
        proc.wait()


def _watch_vram(proc, label):
    """Slot-2 job: warn on stderr while free VRAM is under LIGHT_VRAM_FLOOR (two jobs share the GPU)."""
    warned = False
    while proc.poll() is None:
        try:
            proc.wait(timeout=LIGHT_WATCH)
            return
        except subprocess.TimeoutExpired:
            pass
        q = gpu_query()
        if q and q[0] < LIGHT_VRAM_FLOOR and not warned:
            warned = True
            print(f"gpu: WARNING free VRAM {q[0]:.1f} GB < {LIGHT_VRAM_FLOOR:g} GB while sharing the GPU ({label})",
                  file=sys.stderr, flush=True)


def _run_locked(cmd, label, wait, cwd=None, priority=None, light=False, vram=None):
    """Run cmd under the GPU lock; a stop signal stops the command before the lock is released."""
    fired = []

    def on_stop(signum, frame):
        if not fired:                   # once: a second signal must not break the cleanup below
            fired.append(signum)
            raise _Stop(signum)

    prev = {}
    for sig in stop_signals():
        with contextlib.suppress(ValueError, OSError):      # ValueError: not the main thread
            prev[sig] = signal.signal(sig, on_stop)
    proc = None
    try:
        with gpu_lock(label, wait, priority=priority, light=light or None, vram=vram) as held:
            try:
                try:
                    proc = subprocess.Popen(cmd, cwd=cwd)
                except OSError as e:
                    print(f"gpu_run: cannot run {cmd[0]}: {e}", file=sys.stderr)
                    return 127
                if held and held.get("slot") == 2:
                    _watch_vram(proc, label)
                while True:
                    try:
                        return proc.wait()
                    except KeyboardInterrupt:     # the child got the Ctrl+C too: wait for it, then free the GPU
                        continue
            except _Stop as e:
                if proc is not None:
                    print(f"gpu_run: stopped by signal {e.signum}: stopping the command before the GPU is released",
                          file=sys.stderr, flush=True)
                    stop_child(proc)
                return 128 + e.signum
    except _Stop as e:                  # while waiting for the lock: nothing ran
        return 128 + e.signum
    finally:
        for sig, h in prev.items():
            with contextlib.suppress(ValueError, OSError):
                signal.signal(sig, h)


def _minutes(s):
    s = float(s)
    return f"{s:.0f} s" if s < 90 else f"{s / 60:.0f} min"


def print_status(as_json=False):
    if not enabled():
        print(json.dumps({"holder": None, "free": True, "queue": [], "off": True}) if as_json
              else "free (FILM_GPU_QUEUE=0: the GPU queue is off)")
        return 0
    owner, free = status()
    owner2, free2 = status2()
    q = queue_list()
    if as_json:                         # free only when both slots are (a light job may run alone in slot 2)
        print(json.dumps({"holder": None if free else owner, "free": free and free2, "queue": q,
                          "slot2": None if free2 else owner2}, ensure_ascii=False))
        return 0
    print(describe(owner) if not free else "free" if free2 else "free slot 1 (a light job runs in slot 2)")
    if not free2 and owner2:            # a heavy job holds slot 2 silently (no gpu2.owner)
        print(f"slot 2: {describe(owner2)}")
    if not free and owner and owner.get("eta"):
        print(f"  estimate: ~{_minutes(owner['eta'])} of GPU (the job's own estimate)")
    for o, held in ((owner, not free), (owner2, not free2)):
        if held and o and o.get("idle_s") is not None:
            print(f"  WARNING: GPU idle ({o.get('util')} % < {IDLE_UTIL:g} %) for {_minutes(o['idle_s'])} while "
                  f"{o.get('label', '?')} holds it: loading, or rendering on the CPU? (#115; not stopped)")
    if q:
        print(f"queue ({len(q)}):")
        for n, t in enumerate(q, 1):
            print(f"  {n}. {t['label']} · pid {t['pid']} · waiting {_minutes(t['waited_s'])}"
                  + (" [high]" if t["priority"] == "high" else ""))
    return 0


def _write_pid(path):
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"{os.getpid()}\n")
    except OSError as e:
        raise SystemExit(f"gpu_run: cannot write --pid-file {path}: {e}")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):        # a Windows console (cp1252) must not garble or crash on "·"
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    if argv in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if argv and argv[0] == "status":
        if argv[1:] not in ([], ["--json"]):
            print(USAGE, file=sys.stderr)
            return REFUSED_EXIT
        return print_status(argv[1:] == ["--json"])
    try:
        o = _parse(argv)
    except SystemExit as e:
        print(e, file=sys.stderr)
        return REFUSED_EXIT
    if not o["cmd"]:
        print(USAGE, file=sys.stderr)
        return REFUSED_EXIT
    try:
        cmd, cwd = plan_command(o["cmd"], o["cwd"])
        if o["cuda_env"]:
            cuda_gate(o["cuda_env"])
    except Refused as e:
        print(f"gpu_run: refused: {e}; nothing was run", file=sys.stderr)
        return REFUSED_EXIT
    if o["pid_file"]:
        try:
            _write_pid(o["pid_file"])
        except SystemExit as e:
            print(e, file=sys.stderr)
            return REFUSED_EXIT
    try:
        if not enabled():
            print("gpu: FILM_GPU_QUEUE=0: running without the GPU lock", file=sys.stderr, flush=True)
            return subprocess.call(cmd, cwd=cwd)
        try:
            return _run_locked(cmd, o["label"], o["wait"], cwd, o["priority"], o["light"], o["vram"])
        except GpuBusy as e:
            print(f"gpu_run: {e}; the command was not run", file=sys.stderr)
            return BUSY_EXIT
    finally:
        if o["pid_file"]:
            _remove(o["pid_file"])


if __name__ == "__main__":
    sys.exit(main())
