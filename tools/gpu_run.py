#!/usr/bin/env python3
"""One GPU job at a time on the lab PC (RTX, 16 GB VRAM): a lab-wide lock for every agent, session and git worktree.

  python tools/gpu_run.py [--label L] [--wait SEC] -- <command ...>
        run the command while holding the GPU lock: waits while another job holds it (prints who), then runs the
        command and exits with its exit code. --wait SEC: give up after SEC seconds of waiting (exit 75, the
        command never ran). Default: wait as long as it takes.
  python tools/gpu_run.py status      who holds the GPU ("<label> · pid <n> · since <time>") or "free"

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
{"label": str, "pid": int, "since": "<ISO-8601 UTC>"}, and deletes it when done. The label is cut to
[A-Za-z0-9 _.:/-], 60 characters: the review monitor shows it on a public page, so it never carries a command line or
a path (callers pass short job names such as "blender render s21"). The operating system frees the lock when the
holder dies (Windows msvcrt.locking, POSIX flock); a stale gpu.owner is ignored and cleaned by `status`.

LIGHT JOBS - a second slot (2026-11-30, the lab owner: "thử áp dụng quy tắc cho chạy 2 agent song song khi GPU còn dư
xem. nhớ đặt rules và có các cổng check kỹ"): `gpu_run.py --light [--vram GB] -- <cmd>` (or gpu_lock(light=True,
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
Env: FILM_GPU_LOCK (another lock file; gpu.owner goes next to it), FILM_GPU_QUEUE=0 (no lock at all: gpu_run runs
the command at once, gpu_lock() does nothing), FILM_GPU_WAIT (default seconds to wait in blender.py/comfy.py),
FILM_GPU_HELD (set by the holder for its children; never set it by hand).
Exit codes: the command's own; 75 the wait ran out (nothing was run); 2 bad arguments; 128+N stopped by signal N.
Stopping gpu_run (SIGTERM/SIGHUP on POSIX, Ctrl+Break on Windows) stops the command first (terminate, then kill after
TERM_GRACE seconds) and only then frees the GPU; Ctrl+C reaches the command too, so gpu_run waits for it. A hard kill
of gpu_run itself (kill -9, Windows TerminateProcess: Task Manager, Stop-Process, taskkill /F) cannot be caught: the
lock is freed while the command may still run (docs/RUNBOOK.md, "GPU queue").
"""
import contextlib
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
BUSY_EXIT = 75                  # EX_TEMPFAIL: the GPU stayed busy for --wait seconds, the command never ran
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


def enabled():
    return (os.environ.get("FILM_GPU_QUEUE") or "1").strip().lower() not in ("0", "off", "no", "false")


def default_wait():
    """FILM_GPU_WAIT seconds, else None (wait as long as it takes)."""
    try:
        v = float(os.environ.get("FILM_GPU_WAIT") or "")
    except ValueError:
        return None
    return v if v >= 0 else None


def clean_label(label):
    """A label safe for the public review page: [A-Za-z0-9 _.:/-], at most 60 characters, never empty."""
    s = " ".join(LABEL_BAD.sub(" ", str(label or "")).split())[:LABEL_MAX].strip()
    return s or "gpu-job"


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


def _write_owner(lock, label, light=False, vram=None, path=None):
    path = path or owner_path(lock)
    data = {"label": label, "pid": os.getpid(),
            "since": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")}
    if light:
        data["light"], data["vram"] = True, vram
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
    for _ in range(5):
        try:
            os.remove(path or owner_path(lock))
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.05)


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


@contextlib.contextmanager
def gpu_lock(label="gpu-job", wait=None, *, on_wait=None, quiet=False, light=None, vram=None):
    """Hold the lab's GPU for the block. wait: seconds before GpuBusy is raised (None = no limit).
    light=True (or FILM_GPU_LIGHT=<GB>): a small job that may share the GPU with another light job (slot 2, gated:
    see the module doc); vram: GB it needs (default LIGHT_VRAM_DEFAULT). Heavy jobs (default) hold both slots.
    on_wait(owner dict or None): called when the wait starts and when the holder changes (for a progress line).
    Yields the owner dict written for this job (with "slot": 1|2), or None when no lock was taken (FILM_GPU_QUEUE=0,
    or the lock is already held by this process or by the parent job that started us)."""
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
    t0, last, held = time.monotonic(), (), []
    slot = 0
    try:
        while True:
            if _try_lock(f1):
                held.append(f1)
                slot = 1
                break
            if light:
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
                time.sleep(0.05)
                continue
            key = (owner or {}).get("pid"), (owner or {}).get("label")
            if key != last:
                last = key
                if not quiet:
                    print(f"gpu: waiting for the GPU (held by: {describe(owner)})", file=sys.stderr, flush=True)
                if on_wait:
                    with contextlib.suppress(Exception):
                        on_wait(owner)
            waited = time.monotonic() - t0
            if wait is not None and waited >= wait:
                raise GpuBusy(waited, owner)
            time.sleep(POLL if wait is None else max(0.0, min(POLL, wait - waited)))
        if slot == 1:
            owner = _write_owner(lock, label, light, vram)
            if not light:                         # heavy: also wait for a light job in slot 2 to finish
                said = False
                while not _try_lock(f2):
                    other = read_owner(lock, owner2_path(lock))
                    if not said and not quiet:
                        said = True
                        print(f"gpu: waiting for slot 2 to empty (held by: {describe(other)})",
                              file=sys.stderr, flush=True)
                    waited = time.monotonic() - t0
                    if wait is not None and waited >= wait:
                        raise GpuBusy(waited, other)
                    time.sleep(POLL)
                held.append(f2)
        else:
            owner = _write_owner(lock, label, light, vram, path=owner2_path(lock))
        if (last or slot == 2) and not quiet:
            kind = f", light {vram:g} GB" if light else ""
            print(f"gpu: got the GPU (slot {slot}{kind}) after {time.monotonic() - t0:.0f} s ({label})",
                  file=sys.stderr, flush=True)
        if slot == 2:
            owner = dict(owner, slot=2)          # slot 1 yields the owner file as before
        prev = os.environ.get(HELD_ENV)
        os.environ[HELD_ENV] = str(os.getpid())
        _depth += 1
        try:
            yield owner
        finally:
            _depth -= 1
            if prev is None:
                os.environ.pop(HELD_ENV, None)
            else:
                os.environ[HELD_ENV] = prev
            _remove_owner(lock, owner2_path(lock) if slot == 2 else None)
    finally:
        for f in reversed(held):
            _unlock(f)
        f1.close()
        f2.close()


# --- CLI -----------------------------------------------------------------------------------------------------------
USAGE = "usage: gpu_run.py [--label L] [--wait SEC] [--light [--vram GB]] -- <command ...>  |  gpu_run.py status"


def _parse(argv):
    label = os.environ.get("FILM_AGENT") or "gpu-job"
    wait = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            return label, wait, argv[i + 1:]
        if a in ("--label", "--wait") and i + 1 < len(argv):
            if a == "--label":
                label = argv[i + 1]
            else:
                try:
                    wait = float(argv[i + 1])
                except ValueError:
                    raise SystemExit(f"gpu_run: --wait must be seconds, not {argv[i + 1]!r}\n{USAGE}") from None
                if wait < 0:
                    raise SystemExit(f"gpu_run: --wait must be >= 0\n{USAGE}")
            i += 2
            continue
        if a.startswith("--label="):
            label = a.split("=", 1)[1]
        elif a.startswith("--wait="):
            return _parse(argv[:i] + ["--wait", a.split("=", 1)[1]] + argv[i + 1:])
        elif a.startswith("-"):
            raise SystemExit(f"gpu_run: unknown option {a}\n{USAGE}")
        else:
            return label, wait, argv[i:]          # the command starts here (no `--`)
        i += 1
    return label, wait, []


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


def _split_light(argv):
    """Take --light / --vram GB out of argv (before the command); returns (argv, light, vram)."""
    out, light, vram, i = [], False, None, 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            out += argv[i:]
            break
        if a == "--light":
            light = True
        elif a == "--vram" and i + 1 < len(argv):
            try:
                vram = float(argv[i + 1])
            except ValueError:
                raise SystemExit(f"gpu_run: --vram must be GB, not {argv[i + 1]!r}\n{USAGE}") from None
            i += 1
        elif a.startswith("--vram="):
            return _split_light(argv[:i] + ["--vram", a.split("=", 1)[1]] + argv[i + 1:])
        elif not a.startswith("-") and (not out or out[-1] not in ("--label", "--wait")):
            out += argv[i:]                    # the command starts here
            break
        else:
            out.append(a)
        i += 1
    return out, light, vram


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


def _run_locked(cmd, label, wait, light=False, vram=None):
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
        with gpu_lock(label, wait, light=light or None, vram=vram) as held:
            try:
                try:
                    proc = subprocess.Popen(cmd)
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


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if argv == ["status"]:
        if not enabled():
            print("free (FILM_GPU_QUEUE=0: the GPU queue is off)")
            return 0
        owner, free = status()
        print("free" if free else describe(owner))
        owner2, free2 = status2()
        if not free2 and owner2:            # a heavy job holds slot 2 silently (no gpu2.owner)
            print(f"slot 2: {describe(owner2)}")
        return 0
    try:
        argv, light, vram = _split_light(argv)
        label, wait, cmd = _parse(argv)
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 2
    if not cmd:
        print(USAGE, file=sys.stderr)
        return 2
    if not enabled():
        print("gpu: FILM_GPU_QUEUE=0: running without the GPU lock", file=sys.stderr, flush=True)
        return subprocess.call(cmd)
    try:
        return _run_locked(cmd, label, wait, light, vram)
    except GpuBusy as e:
        print(f"gpu_run: {e}; the command was not run", file=sys.stderr)
        return BUSY_EXIT


if __name__ == "__main__":
    sys.exit(main())
