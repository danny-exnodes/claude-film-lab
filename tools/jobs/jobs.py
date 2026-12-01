#!/usr/bin/env python3
"""Long renders in segments (issue #120, generalised from the Q1·T3 sa bàn P6 driver): plan a shot into segments,
render them one at a time with tools/blender/blender.py (called as a CLI; it takes the lab's GPU lock itself), stop
cleanly, resume, redo a segment as a new _v<NN>, check, encode and concat with decoded frame counts.

  python tools/jobs/jobs.py plan <job> (--spec S.json | --scene F.blend[#Cam] | both) (--every N | --cuts A,B,..)
                                 [--frames A:B] [--name N] [--min-free-gb 5] [--gpu-wait 3600] [-- <render flags, e.g. --preset cycles-fast>]
  python tools/jobs/jobs.py run <job> [--encode] [--dry-run]       render every segment without a valid version
  python tools/jobs/jobs.py redo <job> <seg> [<seg> ...]          render these again into new _v<NN> folders
  python tools/jobs/jobs.py status <job>
  python tools/jobs/jobs.py check <job> [--sigma 6] [--json F]    frames per segment, missing frames, luma jumps
  python tools/jobs/jobs.py encode <job> [--seg s01 ...] [--encoder auto|ffmpeg|blender] [--scale WxH] [--lut F.cube]
                                   [--crf 18] [--delete-png]
  python tools/jobs/jobs.py concat <job> [--out F.mp4] [--partial]
  python tools/jobs/jobs.py compare <job> <reference folder> [--ssim-min 0.999]

Job folder (absolute paths recommended, never C:): job.json (the plan), journal.jsonl (append-only events),
seg/<seg>_v<NN>/ (one `blender.py render --frames A:B --no-mp4` each: beauty/NNNN.png + render.json), logs/,
mp4/<seg>_v<NN>.mp4 (+ .json: decoded frame count, luma per frame), concat/<name>_v<NN>.mp4 (+ .json).
STOP in the job folder: stop after the current segment (remove it to go on). STOP-DISK: written by `run` when the
output disk has less than min_free_gb (+ the segment's estimate) free; `run` re-checks and clears it itself.
A segment version is valid when render.json names the segment's frames (and a GPU device for Cycles) and every
PNG decodes (stdlib: chunk CRCs + full zlib inflate), or when its PNGs were deleted after a verified encode.
The current version of a segment = the newest valid one; a killed render leaves an invalid folder that is kept,
and the next run renders into the next _v<NN> (nothing is ever overwritten).

Exit codes: 0 done · 1 a segment failed / a check or verification failed · 2 refused (bad arguments, no job.json,
source changed since plan) · 3 stopped (STOP, STOP-DISK, GPU wait timeout, signal): run again to continue."""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
BLENDER_PY = os.path.join(TOOLS, "blender", "blender.py")
SPEC_PY = os.path.join(TOOLS, "blender", "spec.py")
BPY_VIDEO = os.path.join(HERE, "bpy_video.py")
VERSION = 1
SEG_RE = re.compile(r"^(s\d{2,3})_v(\d{2,})$")
FRAME_LINE = re.compile(r"^blender: frame \d+ \((\d+)/(\d+)\)")
FIND_RE = re.compile(r"^blender (.+) \(([^()]*)\) via ")
GPU_DEVICE = re.compile(r"^(OPTIX|CUDA)\b")
# render flags a plan may pass to blender.py render; the job sets --out/--frames/--no-mp4/--scene itself
DENY_FLAGS = {"--out", "--frames", "--scene", "--no-mp4", "--segment", "--delete-frames", "--dry-run", "--preview",
              "--review"}
# the usual ones (blender.py render checks them; others pass with a warning)
PASS_FLAGS = ("--preset", "--engine", "--samples", "--look", "--passes", "--camera-path", "--lod-mode", "--mist",
              "--timeout", "--min-free-gb", "--bench")
STOPPED, REFUSED, FAILED = 3, 2, 1
LOCK_BYTE = 1 << 20             # run.lock: the byte Windows locks (the pid at offset 0 stays readable)


def blender_py():
    """tools/blender/blender.py (FILM_JOBS_BLENDER_PY: another script with the same CLI, for tests only)."""
    return (os.environ.get("FILM_JOBS_BLENDER_PY") or "").strip() or BLENDER_PY


class Refused(Exception):
    pass


class Stop(Exception):
    """The queue stops cleanly (exit 3)."""


# ------------------------------------------------------------------ small helpers
def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def say(msg):
    print(f"jobs: {msg}", flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def frames_arg(text):
    m = re.fullmatch(r"\s*(-?\d+)\s*:\s*(-?\d+)\s*", str(text or ""))
    if not m or int(m.group(1)) > int(m.group(2)):
        raise Refused(f"--frames {text}: A:B with A <= B")
    return int(m.group(1)), int(m.group(2))


def size_arg(text):
    m = re.fullmatch(r"(\d+)x(\d+)", str(text or "").lower())
    if not m:
        raise Refused(f"{text}: WxH")
    return int(m.group(1)), int(m.group(2))


def free_bytes(path):
    p = os.path.abspath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return shutil.disk_usage(p).free


@contextlib.contextmanager
def file_lock(path):
    """An exclusive byte lock on path (released by the OS when the process dies): one `run` per job. The pid is
    written at the start of the file and stays readable (Windows locks one byte far past it), so the run can be
    found and its tree killed: `taskkill /T /F /PID <pid>`."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
    locked = False
    try:
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, LOCK_BYTE, 0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            raise Refused(f"another jobs.py run holds {path}; wait for it or stop it (STOP)") from None
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        yield
    finally:
        with contextlib.suppress(OSError):
            if os.name == "nt" and locked:
                import msvcrt
                os.lseek(fd, LOCK_BYTE, 0)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        os.close(fd)


# ------------------------------------------------------------------ PNG check (stdlib, no PIL)
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def png_check(path):
    """-> (ok, (w, h) or None, why). Signature, every chunk's CRC, IHDR, IEND, and the IDAT stream inflates to
    exactly h * (1 + row bytes) (non-interlaced): a truncated or half-written PNG fails."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return False, None, f"unreadable ({e.strerror})"
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False, None, "not a PNG" if data else "empty file"
    pos, ihdr, idat, end = 8, None, [], False
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        crc = data[pos + 8 + n:pos + 12 + n]
        if len(body) != n or len(crc) != 4:
            return False, None, "truncated"
        if struct.unpack(">I", crc)[0] != zlib.crc32(kind + body) & 0xFFFFFFFF:
            return False, None, f"bad CRC in {kind.decode('latin-1')}"
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            end = True
            break
        pos += 12 + n
    if not ihdr or not end:
        return False, None, "no IHDR/IEND (truncated)"
    w, h, depth, ctype, _c, _f, interlace = ihdr
    if interlace or ctype not in CHANNELS:
        return True, (w, h), ""                       # not ours (blender writes non-interlaced RGB/RGBA)
    row = (w * CHANNELS[ctype] * depth + 7) // 8
    try:
        raw = zlib.decompressobj()
        size = len(raw.decompress(b"".join(idat))) + len(raw.flush())
    except zlib.error as e:
        return False, (w, h), f"image data does not inflate ({e})"
    if size != h * (1 + row):
        return False, (w, h), f"image data {size} bytes, expected {h * (1 + row)}"
    return True, (w, h), ""


# ------------------------------------------------------------------ the job
class Job:
    def __init__(self, folder):
        self.dir = os.path.abspath(folder)
        self.path = os.path.join(self.dir, "job.json")
        data = read_json(self.path)
        if not isinstance(data, dict) or data.get("kind") != "film-lab-job":
            raise Refused(f"{self.path}: no job here (run `jobs.py plan` first)")
        self.data = data
        self.segments = data["segments"]
        self.by_id = {s["id"]: s for s in self.segments}

    # paths
    def p(self, *parts):
        return os.path.join(self.dir, *parts)

    def seg_dir(self, sid, v):
        return self.p("seg", f"{sid}_v{v:02d}")

    def mp4_path(self, sid, v):
        return self.p("mp4", f"{sid}_v{v:02d}.mp4")

    def frames(self, seg):
        return list(range(seg["f0"], seg["f1"] + 1))

    # journal
    def log(self, event, **kw):
        rec = {"t": now(), "event": event, **kw}
        with open(self.p("journal.jsonl"), "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            with contextlib.suppress(OSError):
                os.fsync(f.fileno())
        return rec

    def journal(self):
        out = []
        try:
            with open(self.p("journal.jsonl"), encoding="utf-8") as f:
                for line in f:
                    with contextlib.suppress(ValueError):
                        out.append(json.loads(line))
        except OSError:
            pass
        return out

    # versions
    def versions(self, sid):
        """Version numbers that have a folder under seg/, ascending."""
        try:
            names = os.listdir(self.p("seg"))
        except OSError:
            return []
        out = []
        for n in names:
            m = SEG_RE.match(n)
            if m and m.group(1) == sid and os.path.isdir(self.p("seg", n)):
                out.append(int(m.group(2)))
        return sorted(out)

    def next_version(self, sid):
        vs = self.versions(sid)
        return (vs[-1] + 1) if vs else 1

    def encoded(self, sid, v):
        """The verified encode record of a version, or None."""
        js = read_json(self.mp4_path(sid, v) + ".json")
        seg = self.by_id[sid]
        if js and js.get("verified") and js.get("decoded") == len(self.frames(seg)) \
                and os.path.isfile(self.mp4_path(sid, v)):
            return js
        return None

    def validate(self, sid, v, deep=True):
        """-> (ok, why, info). See the module doc."""
        seg = self.by_id[sid]
        d = self.seg_dir(sid, v)
        want = self.frames(seg)
        info = read_json(os.path.join(d, "render.json"))
        if not isinstance(info, dict):
            have = len(self._pngs(d))
            return False, f"no readable render.json ({have}/{len(want)} PNG): interrupted or failed", {"pngs": have}
        fr = info.get("frames") or []
        got = list(range(fr[0], fr[1] + 1)) if len(fr) == 2 else list(fr)      # [first, last] when contiguous
        if got != want:
            return False, f"render.json frames {fr} are not the segment's {want[0]}..{want[-1]}", {}
        if str(info.get("engine") or "") == "CYCLES" and not GPU_DEVICE.match(str(info.get("device") or "")):
            return False, f"Cycles rendered on {info.get('device')!r}, not on the GPU (#115)", {}
        enc = self.encoded(sid, v)
        if enc and enc.get("deleted_png"):
            return True, "", {"render": info, "encoded": enc, "size": tuple(info.get("size") or ())}
        size, bad, stamps = None, [], {}
        cache = self.p("valid", f"{sid}_v{v:02d}.json")
        known = (read_json(cache) or {}).get("stamps") if deep else None
        for f in want:
            fp = os.path.join(d, "beauty", f"{f:04d}.png")
            try:
                st = os.stat(fp)
            except OSError:
                bad.append((f, "missing"))
                continue
            stamps[str(f)] = [st.st_size, st.st_mtime_ns]
            if known and known.get(str(f)) == stamps[str(f)]:
                ok, wh, why = True, None, ""                # decoded before and unchanged since
            elif deep:
                ok, wh, why = png_check(fp)
            else:
                ok, wh, why = (st.st_size > 0, None, "empty file")
            if not ok:
                bad.append((f, why))
            elif wh:
                if size is None:
                    size = wh
                elif wh != size:
                    bad.append((f, f"size {wh[0]}x{wh[1]} != {size[0]}x{size[1]}"))
        if bad:
            return False, f"{len(bad)} bad frame(s): " + ", ".join(f"{f} {w}" for f, w in bad[:6]), {"bad": bad}
        if deep and known != stamps:
            os.makedirs(self.p("valid"), exist_ok=True)
            write_json(cache, {"seg": sid, "version": v, "size": list(size) if size else None, "stamps": stamps})
        if size is None:
            size = tuple((read_json(cache) or {}).get("size") or info.get("size") or ())
        return True, "", {"render": info, "encoded": enc, "size": size}

    @staticmethod
    def _pngs(d):
        try:
            return [n for n in os.listdir(os.path.join(d, "beauty")) if n.endswith(".png")]
        except OSError:
            return []

    def current(self, sid, deep=True):
        """(version, info) of the newest valid version, or (None, None)."""
        for v in reversed(self.versions(sid)):
            ok, _why, info = self.validate(sid, v, deep)
            if ok:
                return v, info
        return None, None

    def bytes_per_frame(self):
        """Estimate from rendered versions (PNG bytes / frame), else 4 bytes per pixel of the plan's size."""
        tot = n = 0
        for seg in self.segments:
            for v in self.versions(seg["id"]):
                b = os.path.join(self.seg_dir(seg["id"], v), "beauty")
                for name in self._pngs(self.seg_dir(seg["id"], v)):
                    with contextlib.suppress(OSError):
                        tot += os.path.getsize(os.path.join(b, name))
                        n += 1
        if n:
            return tot / n
        w, h = self.data.get("size") or (1920, 1080)
        return w * h * 4

    def source_check(self):
        """Refused when the spec or the .blend changed since `plan` (render a new job instead)."""
        src = self.data["source"]
        for key in ("spec", "scene_file"):
            path = src.get(key)
            if not path:
                continue
            if not os.path.isfile(path):
                raise Refused(f"{key} {path} is gone")
            if sha256(path) != src.get(key + "_sha256"):
                raise Refused(f"{path} changed since `plan` (sha256 differs): plan a new job for the new source")


# ------------------------------------------------------------------ plan
def load_spec_module():
    import importlib.util
    sp = importlib.util.spec_from_file_location("film_jobs_spec", SPEC_PY)
    mod = importlib.util.module_from_spec(sp)
    sys.modules.setdefault(sp.name, mod)
    sp.loader.exec_module(mod)
    return mod


def find_blender():
    """Blender's path via `blender.py find` (FILM_BLENDER, PATH, Program Files)."""
    r = subprocess.run([sys.executable, blender_py(), "find"], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    m = FIND_RE.match((r.stdout or "").strip())
    if r.returncode or not m:
        raise Refused("Blender not found (`blender.py find`): " + (r.stderr or r.stdout).strip()[-300:])
    return m.group(1)


def blender_task(task, args, blend=None, timeout=None, workdir=None):
    """Run bpy_video.py <task> in a background Blender (CPU, no GPU lock). -> result dict."""
    blender = find_blender()
    workdir = workdir or os.getcwd()
    os.makedirs(workdir, exist_ok=True)
    res = os.path.join(workdir, f"_bpy_{task}_{os.getpid()}_{int(time.time() * 1000)}.json")
    cmd = [blender, "-b", "--factory-startup"] + ([blend] if blend else []) + \
          ["--python-exit-code", "1", "-P", BPY_VIDEO, "--", task, "--result", res] + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        data = read_json(res)
    finally:
        with contextlib.suppress(OSError):
            os.remove(res)
    if r.returncode or not isinstance(data, dict):
        tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-12:])
        raise RuntimeError(f"Blender {task} failed (exit {r.returncode}):\n{tail}")
    return data


def split_render_args(argv):
    if "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1:]
    return argv, []


def plan_segments(first, last, every=None, cuts=None):
    if every:
        if every < 1:
            raise Refused("--every must be >= 1")
        starts = list(range(first, last + 1, every))
    else:
        cs = sorted(set(cuts))
        bad = [c for c in cs if not first < c <= last]
        if bad:
            raise Refused(f"--cuts {bad}: each cut is the first frame of a new segment, within {first + 1}..{last}")
        starts = [first] + cs
    ends = [s - 1 for s in starts[1:]] + [last]
    width = 2 if len(starts) <= 99 else 3
    if len(starts) > 999:
        raise Refused(f"{len(starts)} segments: at most 999")
    return [{"id": f"s{i:0{width}d}", "f0": a, "f1": b, "n": b - a + 1}
            for i, (a, b) in enumerate(zip(starts, ends), 1)]


def cmd_plan(a, render_args):
    folder = os.path.abspath(a.job)
    if os.path.exists(os.path.join(folder, "job.json")):
        raise Refused(f"{folder} already has a job.json (nothing is overwritten): pick a new folder")
    if not a.spec and not a.scene:
        raise Refused("give --spec S.json, --scene F.blend[#Camera] or both")
    if bool(a.every) == bool(a.cuts):
        raise Refused("give exactly one of --every N and --cuts A,B,...")
    for flag in render_args:
        if flag.split("=")[0] in DENY_FLAGS:
            raise Refused(f"render flag {flag}: the job sets it itself (or it changes the frame numbering)")
        if flag.startswith("--") and flag.split("=")[0] not in PASS_FLAGS:
            say(f"warning: render flag {flag} is passed to blender.py render as is (not one of {', '.join(PASS_FLAGS)})")
    src = {"spec": None, "spec_sha256": None, "scene": None, "scene_file": None, "scene_file_sha256": None}
    size = fps = None
    if a.spec:
        if not os.path.isfile(a.spec):
            raise Refused(f"--spec {a.spec}: no such file")
        spec = load_spec_module()
        data, errors = spec.load(a.spec)
        if errors:
            raise Refused(f"{a.spec}: {len(errors)} error(s): " + "; ".join(errors[:4]))
        W, H, fps, n = spec.timeline(spec.normalize(data), False)
        first, last, size = 1, n, [W, H]
        src.update(spec=os.path.abspath(a.spec), spec_sha256=sha256(a.spec))
    if a.scene:
        path, _, cam = a.scene.partition("#")
        if not path.lower().endswith(".blend") or not os.path.isfile(path):
            raise Refused(f"--scene {a.scene}: not an existing .blend")
        src.update(scene=os.path.abspath(path) + (f"#{cam}" if cam else ""), scene_file=os.path.abspath(path),
                   scene_file_sha256=sha256(path))
        if not a.spec and not a.frames:
            info = blender_task("info", [], blend=os.path.abspath(path), workdir=folder)
            first, last, fps, size = info["frame_start"], info["frame_end"], info["fps"], info["size"]
        elif not a.spec:
            first, last = frames_arg(a.frames)
    if a.frames:
        f0, f1 = frames_arg(a.frames)
        if a.spec and not (first <= f0 and f1 <= last):
            raise Refused(f"--frames {a.frames}: the spec's frames are {first}..{last}")
        first, last = f0, f1
    segs = plan_segments(first, last, a.every, [int(x) for x in a.cuts.split(",") if x.strip()] if a.cuts else None)
    os.makedirs(folder, exist_ok=True)
    name = a.name or os.path.splitext(os.path.basename((a.spec or a.scene).split("#")[0]))[0]
    job = {"kind": "film-lab-job", "version": VERSION, "name": re.sub(r"[^A-Za-z0-9_.-]+", "-", name),
           "created": now(), "source": src, "frames": [first, last], "fps": fps, "size": size,
           "render_args": list(render_args), "min_free_gb": a.min_free_gb, "gpu_wait": a.gpu_wait,
           "segments": segs}
    write_json(os.path.join(folder, "job.json"), job)
    j = Job(folder)
    j.log("plan", segments=len(segs), frames=[first, last], render_args=list(render_args))
    say(f"planned {len(segs)} segment(s) over frames {first}..{last} ({last - first + 1} frames) -> {j.path}")
    for s in segs:
        print(f"  {s['id']}  {s['f0']}..{s['f1']}  ({s['n']} frames)")
    return 0


# ------------------------------------------------------------------ run / redo
class Runner:
    def __init__(self, job, a):
        self.job, self.a = job, a
        self.child = None

    def render_cmd(self, seg, out):
        src = self.job.data["source"]
        cmd = [sys.executable, blender_py(), "render"]
        if src.get("spec"):
            cmd.append(src["spec"])
        if src.get("scene"):
            cmd += ["--scene", src["scene"]]
        return cmd + ["--out", out, "--frames", f"{seg['f0']}:{seg['f1']}", "--no-mp4"] + \
            list(self.job.data.get("render_args") or [])

    def disk_ok(self, seg):
        need = self.job.bytes_per_frame() * seg["n"]
        free = free_bytes(self.job.dir)
        floor = float(self.job.data.get("min_free_gb") or 0) * 1024 ** 3
        return free - need >= floor, free, need

    def check_stops(self, seg):
        j = self.job
        if self.a.dry_run:
            ok, free, need = self.disk_ok(seg)
            say(f"{seg['id']}: STOP {'present' if os.path.exists(j.p('STOP')) else 'absent'}; disk "
                f"{free / 1024 ** 3:.1f} GB free, ~{need / 1024 ** 3:.2f} GB needed" + ("" if ok else " -> STOP-DISK"))
            return
        if os.path.exists(j.p("STOP")):
            j.log("stop", before=seg["id"], why="STOP file")
            raise Stop(f"STOP file in {j.dir}: stopped before {seg['id']} (remove STOP and run again)")
        ok, free, need = self.disk_ok(seg)
        if not ok:
            why = (f"{free / 1024 ** 3:.1f} GB free, {seg['id']} needs ~{need / 1024 ** 3:.1f} GB, floor "
                   f"{j.data.get('min_free_gb')} GB")
            with open(j.p("STOP-DISK"), "w", encoding="utf-8") as f:
                f.write(f"{now()} {why}\n")
            j.log("stop-disk", before=seg["id"], free_gb=round(free / 1024 ** 3, 2), need_gb=round(need / 1024 ** 3, 2))
            raise Stop(f"STOP-DISK: {why}; free space and run again")

    def render(self, seg):
        j, sid = self.job, seg["id"]
        v = j.next_version(sid)
        out = j.seg_dir(sid, v)
        os.makedirs(j.p("logs"), exist_ok=True)
        cmd = self.render_cmd(seg, out)
        if self.a.dry_run:
            say(f"{sid} v{v:02d}: " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
            return True
        env = dict(os.environ)
        env.setdefault("FILM_GPU_WAIT", str(int(j.data.get("gpu_wait") or 3600)))
        env.setdefault("PYTHONIOENCODING", "utf-8")
        logp = j.p("logs", f"{sid}_v{v:02d}.log")
        j.log("seg-start", seg=sid, v=v, frames=[seg["f0"], seg["f1"]], dir=os.path.relpath(out, j.dir).replace(os.sep, "/"))
        say(f"{sid} v{v:02d}: frames {seg['f0']}..{seg['f1']} -> {out}")
        t0 = time.time()
        text = []
        with open(logp, "a", encoding="utf-8", newline="\n") as log:
            log.write(f"# {now()} " + " ".join(cmd) + "\n")
            self.child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                          encoding="utf-8", errors="replace", env=env)
            try:
                for line in self.child.stdout:
                    log.write(line)
                    log.flush()
                    text = (text + [line.rstrip("\n")])[-60:]
                    m = FRAME_LINE.match(line)
                    if m and int(m.group(1)) % 10 and m.group(1) != m.group(2):
                        continue                            # every 10th frame line and the last one
                    if line.startswith("blender") or "refused" in line or "Error" in line:
                        print("  " + line.rstrip("\n"), flush=True)
                rc = self.child.wait()
            finally:
                self.child = None
        wall = round(time.time() - t0, 1)
        tail = "\n".join(text)
        if rc == 2 and "FILM_GPU_WAIT" in tail:
            j.log("wait-timeout", seg=sid, v=v, seconds=wall)
            raise Stop(f"{sid}: the GPU stayed busy for FILM_GPU_WAIT; queue stopped (run again later)")
        if rc == 2:
            j.log("refused", seg=sid, v=v, tail=text[-3:])
            raise Refused(f"{sid}: blender.py refused the render (see {logp}):\n" + "\n".join(text[-6:]))
        if rc >= 128 or rc < 0:
            j.log("stopped", seg=sid, v=v, rc=rc, seconds=wall)
            raise Stop(f"{sid}: blender.py stopped by a signal (exit {rc})")
        ok, why, info = j.validate(sid, v)
        if rc == 0 and ok:
            r = info["render"]
            j.log("seg-done", seg=sid, v=v, seconds=wall, render_seconds=r.get("total_seconds"),
                  spf=r.get("mean_seconds_per_frame"),
                  device=r.get("device"), size=r.get("size"))
            say(f"{sid} v{v:02d}: OK, {seg['n']} frames in {wall} s incl. the GPU wait, render "
                f"{r.get('total_seconds')} s ({r.get('mean_seconds_per_frame')} s/frame, "
                f"{r.get('device')})")
            return True
        j.log("seg-fail", seg=sid, v=v, rc=rc, why=why or f"blender.py exit {rc}", seconds=wall)
        say(f"{sid} v{v:02d}: FAILED (exit {rc}; {why or 'see the log'}); not retried. Log: {logp}")
        return False

    def queue(self, segs, force=()):
        j = self.job
        failed = []
        for seg in segs:
            sid = seg["id"]
            if sid not in force:
                v, _ = j.current(sid)
                if v:
                    say(f"{sid}: skip, v{v:02d} is valid")
                    continue
            self.check_stops(seg)
            if not self.render(seg):
                failed.append(sid)
                continue
            if getattr(self.a, "encode", False) and not self.a.dry_run:
                if encode_segment(j, seg, self.a) is False:
                    failed.append(sid)
        return failed

    def stop_child(self):
        if self.child and self.child.poll() is None:
            with contextlib.suppress(OSError):
                if os.name == "nt":                 # the whole tree: blender.py and its Blender
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.child.pid)], capture_output=True)
                else:                               # blender.py's handler kills Blender before the lock goes
                    self.child.send_signal(signal.SIGTERM)
            try:
                self.child.wait(timeout=60)
            except subprocess.TimeoutExpired:
                self.child.kill()


def abandoned(job):
    """Journal the renders a killed run left open (seg-start without seg-done/seg-fail/stopped) as seg-abandoned."""
    open_ = {}
    for r in job.journal():
        key = (r.get("seg"), r.get("v"))
        if r.get("event") == "seg-start":
            open_[key] = r
        elif r.get("event") in ("seg-done", "seg-fail", "stopped", "wait-timeout", "refused", "seg-abandoned"):
            open_.pop(key, None)
    for (sid, v), r in sorted(open_.items()):
        ok, why, _ = job.validate(sid, v, deep=False)
        job.log("seg-abandoned", seg=sid, v=v, started=r.get("t"), why=why or "run killed after the render ended")
        say(f"{sid} v{v:02d}: left open by a killed run ({why or 'complete'})")


def run_queue(a, segs_for, force_ids=()):
    job = Job(a.job)
    job.source_check()
    if a.dry_run:
        job.log = lambda *_a, **_k: None                    # a dry run leaves no trace in the journal
    with file_lock(job.p("run.lock")):
        abandoned(job)
        if os.path.exists(job.p("STOP-DISK")) and not a.dry_run:
            os.remove(job.p("STOP-DISK"))
            job.log("stop-disk-cleared", why="re-checked before each segment")
            say("STOP-DISK removed: the free space is checked again before each segment")
        runner = Runner(job, a)
        prev = {}

        def on_signal(signum, _frame):
            raise KeyboardInterrupt
        for name in ("SIGTERM", "SIGBREAK"):
            if hasattr(signal, name):
                with contextlib.suppress(ValueError, OSError):
                    prev[getattr(signal, name)] = signal.signal(getattr(signal, name), on_signal)
        job.log("run-start", pid=os.getpid(), force=list(force_ids))
        try:
            failed = runner.queue(segs_for(job), force=set(force_ids))
        except Stop as e:
            say(str(e))
            job.log("run-end", status="stopped")
            return STOPPED
        except KeyboardInterrupt:
            runner.stop_child()
            job.log("run-end", status="interrupted")
            say("interrupted: the segment being rendered is left as an invalid version; run again to continue")
            return STOPPED
        finally:
            for sig, h in prev.items():
                with contextlib.suppress(ValueError, OSError):
                    signal.signal(sig, h)
        todo = [s["id"] for s in job.segments if not job.current(s["id"], deep=False)[0]]
        job.log("run-end", status="failed" if failed else "done", failed=failed, missing=todo)
        if failed:
            say(f"{len(failed)} segment(s) failed: {', '.join(failed)} (not retried; `run` again renders them "
                f"into a new _v<NN>)")
            return FAILED
        if a.dry_run:
            return 0
        say(f"all {len(job.segments)} segment(s) have a valid version" if not todo else f"still missing: {todo}")
        return 0 if not todo else FAILED


def cmd_run(a):
    return run_queue(a, lambda job: job.segments)


def cmd_redo(a):
    job = Job(a.job)
    bad = [s for s in a.segs if s not in job.by_id]
    if bad:
        raise Refused(f"no segment {', '.join(bad)} (segments: {', '.join(job.by_id)})")
    job.log("redo", segs=a.segs)
    return run_queue(a, lambda j: [j.by_id[s] for s in a.segs], force_ids=a.segs)


# ------------------------------------------------------------------ status / check
def cmd_status(a):
    job = Job(a.job)
    print(f"job {job.data['name']}: frames {job.data['frames'][0]}..{job.data['frames'][1]}, "
          f"{len(job.segments)} segment(s), render flags {' '.join(job.data.get('render_args') or []) or '-'}")
    for flag in ("STOP", "STOP-DISK"):
        if os.path.exists(job.p(flag)):
            print(f"  {flag} present")
    for seg in job.segments:
        sid = seg["id"]
        rows = []
        for v in job.versions(sid):
            ok, why, _ = job.validate(sid, v, deep=False)
            rows.append(f"v{v:02d} {'ok' if ok else 'INVALID (' + why + ')'}"
                        + (" mp4" if job.encoded(sid, v) else ""))
        cur, _ = job.current(sid, deep=False)
        print(f"  {sid} {seg['f0']}..{seg['f1']}: " + ("; ".join(rows) or "not rendered")
              + (f"  -> current v{cur:02d}" if cur else ""))
    tail = job.journal()[-5:]
    for r in tail:
        print("  journal " + json.dumps(r, ensure_ascii=False))
    return 0


def luma_of_png(path):
    from PIL import Image, ImageStat
    with Image.open(path) as im:
        g = im.convert("L")
        if g.width > 160:
            g = g.resize((160, max(1, round(g.height * 160 / g.width))), Image.BOX)
        return round(ImageStat.Stat(g).mean[0], 3)


def lumas(job, sid, v):
    """Mean luma per frame of a version (cached in luma/; from the encode record when the PNGs are gone)."""
    cache = job.p("luma", f"{sid}_v{v:02d}.json")
    js = read_json(cache)
    if isinstance(js, list):
        return js
    enc = job.encoded(sid, v)
    if enc and enc.get("deleted_png"):
        return enc.get("luma")
    seg = job.by_id[sid]
    out = [luma_of_png(os.path.join(job.seg_dir(sid, v), "beauty", f"{f:04d}.png")) for f in job.frames(seg)]
    os.makedirs(job.p("luma"), exist_ok=True)
    write_json(cache, out)
    return out


def median(xs):
    s = sorted(xs)
    n = len(s)
    return (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2) if n else 0.0


def std(xs):
    if not xs:
        return 0.0
    m = sum(xs) / len(xs)
    return (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5


def luma_jumps(series, bounds, sigma=6.0):
    """series = [(frame, luma)], bounds = set of frames that start a segment (not the first).
    -> (stats, jumps [(frame, |dLuma|, at boundary?)]): a jump is |dLuma| > median + sigma * std of the in-segment
    differences (p6_check.py's rule, measured on the in-segment steps only)."""
    d = [(series[i][0], abs(series[i][1] - series[i - 1][1])) for i in range(1, len(series))]
    inner = [x for f, x in d if f not in bounds]
    med, sd = median(inner), std(inner)
    limit = med + sigma * (sd + 1e-6)
    jumps = [(f, round(x, 2), f in bounds) for f, x in d if x > limit]
    return {"median": round(med, 3), "std": round(sd, 3), "limit": round(limit, 3),
            "max": round(max((x for _, x in d), default=0.0), 3)}, jumps


def cmd_check(a):
    job = Job(a.job)
    problems, rows, series, bounds, sizes = [], [], [], set(), set()
    for k, seg in enumerate(job.segments):
        sid = seg["id"]
        v, info = job.current(sid)
        if not v:
            vs = job.versions(sid)
            why = job.validate(sid, vs[-1])[1] if vs else "not rendered"
            have = len(Job._pngs(job.seg_dir(sid, vs[-1]))) if vs else 0
            problems.append(f"{sid}: no valid version ({why})")
            rows.append({"seg": sid, "version": None, "frames": have, "need": seg["n"], "why": why})
            continue
        rows.append({"seg": sid, "version": v, "frames": seg["n"], "need": seg["n"],
                     "encoded": bool(info.get("encoded")), "size": list(info.get("size") or [])})
        if info.get("size"):
            sizes.add(tuple(info["size"]))
        try:
            lu = lumas(job, sid, v)
        except ImportError:
            lu = None
        if lu:
            if k:
                bounds.add(seg["f0"])
            series += list(zip(job.frames(seg), lu))
    if len(sizes) > 1:
        problems.append(f"segments have different frame sizes: {sorted(sizes)}")
    total = sum(r["frames"] for r in rows if r["version"])
    need = sum(s["n"] for s in job.segments)
    stats, jumps = luma_jumps(series, bounds, a.sigma) if len(series) > 2 else ({}, [])
    edge = [j for j in jumps if j[2]]
    if edge:
        problems.append("luma jump at a segment boundary: " + ", ".join(f"frame {f} |dL| {x}" for f, x, _ in edge))
    for r in rows:
        print(f"  {r['seg']}: " + (f"v{r['version']:02d} {r['frames']}/{r['need']} frames"
                                    + (" (mp4)" if r.get("encoded") else "") if r["version"]
                                    else f"MISSING ({r['frames']}/{r['need']} PNG; {r['why']})"))
    print(f"frames {total}/{need}; luma |dL| in-segment median {stats.get('median')} std {stats.get('std')} "
          f"limit {stats.get('limit')} max {stats.get('max')}; jumps {[(f, x) for f, x, _ in jumps[:10]]}"
          + (f" (boundary: {[f for f, _, b in jumps if b]})" if edge else ""))
    if a.json:
        if os.path.exists(a.json):
            raise Refused(f"--json {a.json} exists (nothing is overwritten)")
        write_json(a.json, {"segments": rows, "frames": total, "need": need, "luma": stats,
                            "jumps": [{"frame": f, "dl": x, "boundary": b} for f, x, b in jumps],
                            "problems": problems})
    job.log("check", frames=total, need=need, problems=problems)
    for p in problems:
        print(f"PROBLEM {p}")
    print("CHECK " + ("OK" if not problems else f"FAILED ({len(problems)})"))
    return 0 if not problems else FAILED


# ------------------------------------------------------------------ encode / concat
def ffmpeg_path():
    """ffmpeg like blender.py: $FILM_FFMPEG (an existing file) or ffmpeg on PATH; None = use Blender's encoder."""
    p = (os.environ.get("FILM_FFMPEG") or "").strip()
    return p if p and os.path.isfile(p) else shutil.which("ffmpeg")


def encoder_of(a):
    want = getattr(a, "encoder", "auto") or "auto"
    ff = ffmpeg_path()
    if want == "ffmpeg" and not ff:
        raise Refused("--encoder ffmpeg: no ffmpeg on PATH or in FILM_FFMPEG")
    if want == "blender" or (want == "auto" and not ff):
        return "blender", None
    return "ffmpeg", ff


def ff_count(ff, mp4):
    r = subprocess.run([ff, "-v", "error", "-i", mp4, "-map", "0:v:0", "-progress", "pipe:1", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    fr = [int(m) for m in re.findall(r"^frame=\s*(\d+)", r.stdout, re.M)]
    return fr[-1] if (fr and r.returncode == 0) else -1


def count_frames(job, enc, ff, mp4):
    """Decoded frames of an mp4 (ffmpeg: decode to null; Blender: decode every frame at low size)."""
    if enc == "ffmpeg":
        return ff_count(ff, mp4), None
    res = blender_task("probe", ["--in", mp4, "--fps", str(job.data.get("fps") or 24)], workdir=job.p("tmp"))
    return res["decoded"], res


def encode_segment(job, seg, a):
    """Encode the current version of a segment (outside the GPU lock). -> True (done/skipped) | False (failed)."""
    sid = seg["id"]
    v, info = job.current(sid)
    if not v:
        say(f"{sid}: no valid version to encode")
        return False
    if job.encoded(sid, v):
        say(f"{sid} v{v:02d}: mp4 already verified")
        return True
    enc, ff = encoder_of(a)
    if getattr(a, "lut", None) and enc != "ffmpeg":
        raise Refused("--lut needs ffmpeg (Blender's encoder has no 3D LUT): set FILM_FFMPEG or put ffmpeg on PATH")
    fps = (info["render"].get("fps") or job.data.get("fps") or 24)
    src = os.path.join(job.seg_dir(sid, v), "beauty")
    os.makedirs(job.p("mp4"), exist_ok=True)
    final = job.mp4_path(sid, v)
    part = final[:-4] + ".part.mp4"
    with contextlib.suppress(OSError):
        os.remove(part)                                    # a killed encode's leftover (ours, never a result)
    try:
        lu = lumas(job, sid, v)
    except ImportError:
        lu = None
    scale = size_arg(a.scale) if getattr(a, "scale", None) else None
    t0 = time.time()
    if enc == "ffmpeg":
        vf, cwd = [], None
        if getattr(a, "lut", None):
            if not os.path.isfile(a.lut):
                raise Refused(f"--lut {a.lut}: no such file")
            cwd = job.p("tmp")
            os.makedirs(cwd, exist_ok=True)
            shutil.copyfile(a.lut, os.path.join(cwd, "grade.cube"))   # short name: no drive colon in the filter
            vf.append("lut3d=file=grade.cube:interp=tetrahedral")
        if scale:
            vf.append(f"scale={scale[0]}:{scale[1]}:flags=lanczos,unsharp=5:5:0.6")
        cmd = [ff, "-y", "-loglevel", "error", "-framerate", f"{fps:g}", "-start_number", str(seg["f0"]),
               "-i", os.path.join(src, "%04d.png"), "-frames:v", str(seg["n"])] + \
              (["-vf", ",".join(vf)] if vf else []) + \
              ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(a.crf), "-preset", "medium",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
               "-movflags", "+faststart", os.path.abspath(part)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
        if r.returncode:
            job.log("encode-fail", seg=sid, v=v, encoder="ffmpeg", why=r.stderr[-300:])
            say(f"{sid} v{v:02d}: ffmpeg failed: {r.stderr.strip()[-300:]}")
            return False
        settings = {"encoder": "ffmpeg", "crf": a.crf, "scale": list(scale) if scale else None,
                    "lut": os.path.abspath(a.lut) if getattr(a, "lut", None) else None, "fps": fps}
    else:
        try:
            res = blender_task("encode", ["--frames-dir", src, "--first", str(seg["f0"]), "--last", str(seg["f1"]),
                                          "--fps", f"{fps:g}", "--out", os.path.abspath(part)]
                               + (["--scale", f"{scale[0]}x{scale[1]}"] if scale else []), workdir=job.p("tmp"))
        except RuntimeError as e:
            job.log("encode-fail", seg=sid, v=v, encoder="blender", why=str(e)[-300:])
            say(f"{sid} v{v:02d}: {e}")
            return False
        if not res.get("ok"):
            job.log("encode-fail", seg=sid, v=v, encoder="blender", why="no output file")
            return False
        settings = {"encoder": "blender", "quality": res.get("quality"), "scale": list(scale) if scale else None,
                    "lut": None, "fps": fps}
    got, probe = count_frames(job, enc, ff, part)
    rec = {"seg": sid, "version": v, "f0": seg["f0"], "f1": seg["f1"], "frames": seg["n"], "decoded": got,
           "verified": got == seg["n"], "size_bytes": os.path.getsize(part) if os.path.isfile(part) else 0,
           "seconds": round(time.time() - t0, 1), "luma": lu, "deleted_png": False, **settings}
    if probe:
        rec["decoded_luma"] = probe.get("luma")
    if got != seg["n"]:
        job.log("encode-fail", seg=sid, v=v, decoded=got, need=seg["n"])
        say(f"{sid} v{v:02d}: mp4 decodes to {got} frames, expected {seg['n']}: not accepted (PNGs kept)")
        with contextlib.suppress(OSError):
            os.remove(part)
        return False
    if os.path.exists(final):
        raise Refused(f"{final} exists (nothing is overwritten)")
    os.replace(part, final)
    write_json(final + ".json", rec)
    if getattr(a, "delete_png", False):
        d = os.path.join(job.seg_dir(sid, v), "beauty")
        for f in job.frames(seg)[1:]:                   # keep the first frame (a thumbnail of the segment)
            with contextlib.suppress(OSError):
                os.remove(os.path.join(d, f"{f:04d}.png"))
        rec["deleted_png"] = True
        write_json(final + ".json", rec)
    job.log("encode", seg=sid, v=v, encoder=settings["encoder"], decoded=got, deleted_png=rec["deleted_png"],
            seconds=rec["seconds"])
    say(f"{sid} v{v:02d}: mp4 {rec['size_bytes'] / 1e6:.1f} MB, {settings['encoder']}, decoded {got}/{seg['n']}")
    return True


def cmd_encode(a):
    job = Job(a.job)
    segs = [job.by_id[s] for s in a.seg] if a.seg else job.segments
    bad = [s for s in (a.seg or []) if s not in job.by_id]
    if bad:
        raise Refused(f"no segment {', '.join(bad)}")
    failed = [s["id"] for s in segs if not encode_segment(job, s, a)]
    if failed:
        say(f"encode failed or nothing to encode: {', '.join(failed)}")
    return FAILED if failed else 0


def next_free(path):
    stem, ext = os.path.splitext(path)
    k = 1
    while os.path.exists(f"{stem}_v{k:02d}{ext}"):
        k += 1
    return f"{stem}_v{k:02d}{ext}"


def cmd_concat(a):
    job = Job(a.job)
    have, missing = [], []
    for seg in job.segments:
        sid = seg["id"]
        v, _ = job.current(sid)
        rec = job.encoded(sid, v) if v else None
        if not rec:
            missing.append(sid + ("" if v else " (no valid render)") + (" (not encoded)" if v else ""))
            continue
        have.append((seg, v, rec))
    if missing and not a.partial:
        print("missing: " + ", ".join(missing))
        say("concat needs a verified mp4 of every segment's current version (`encode`), or --partial")
        return FAILED
    if not have:
        raise Refused("nothing to concat")
    keys = {(r["encoder"], json.dumps(r.get("scale")), r.get("crf"), r.get("quality"), r.get("lut")) for _, _, r in have}
    if len(keys) > 1:
        raise Refused(f"segments were encoded with different settings {sorted(keys)}: re-encode them alike")
    enc = have[0][2]["encoder"]
    ff = ffmpeg_path() if enc == "ffmpeg" else None
    if enc == "ffmpeg" and not ff:
        raise Refused("the segments are ffmpeg mp4s but no ffmpeg is found (FILM_FFMPEG / PATH)")
    out = os.path.abspath(a.out) if a.out else next_free(job.p("concat", job.data["name"] + ".mp4"))
    if os.path.exists(out):
        raise Refused(f"--out {out} exists (nothing is overwritten; e.g. _v02)")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    os.makedirs(job.p("tmp"), exist_ok=True)
    total = sum(r["frames"] for _, _, r in have)
    t0 = time.time()
    files = [job.mp4_path(s["id"], v) for s, v, _ in have]
    if enc == "ffmpeg":
        lst = job.p("tmp", f"concat_{os.getpid()}.txt")
        with open(lst, "w", encoding="utf-8", newline="\n") as f:
            f.write("".join("file '" + p.replace("\\", "/").replace("'", "'\\''") + "'\n" for p in files))
        r = subprocess.run([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy",
                            "-movflags", "+faststart", out], capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        with contextlib.suppress(OSError):
            os.remove(lst)
        if r.returncode:
            raise RuntimeError("ffmpeg concat failed: " + r.stderr[-400:])
        mode = "ffmpeg concat demuxer, -c copy"
    else:
        res = blender_task("concat", ["--in"] + files + ["--fps", str(have[0][2].get("fps") or 24), "--out", out],
                           workdir=job.p("tmp"))
        if not res.get("ok"):
            raise RuntimeError("Blender concat wrote no file")
        mode = "Blender VSE, re-encoded H.264"
    got, probe = count_frames(job, enc, ff, out)
    ok = got == total
    rec = {"file": out, "segments": [{"seg": s["id"], "version": v, "frames": r["frames"]} for s, v, r in have],
           "missing": missing, "frames": total, "decoded": got, "verified": ok, "mode": mode,
           "size_bytes": os.path.getsize(out), "seconds": round(time.time() - t0, 1)}
    if probe:
        rec["decoded_luma"] = probe.get("luma")
    write_json(out + ".json", rec)
    job.log("concat", file=os.path.relpath(out, job.dir) if out.startswith(job.dir) else out, frames=total,
            decoded=got, verified=ok, mode=mode)
    print(f"CONCAT {'OK' if ok else 'MISMATCH'} {out}: {rec['size_bytes'] / 1e6:.1f} MB, decoded {got} / expected "
          f"{total} frames ({len(have)} segment(s); {mode})" + (f"; missing {missing}" if missing else ""))
    return 0 if ok and not missing else FAILED


# ------------------------------------------------------------------ compare with a reference render
def ssim(a, b, r=3):
    """Mean SSIM of two grey float arrays (0..255), 7x7 uniform window (same as tools/blender/benchmetrics.py)."""
    import numpy as np

    def box(x):
        k = 2 * r + 1
        p = np.pad(x, r, mode="edge")
        s = np.pad(np.cumsum(np.cumsum(p, 0), 1), ((1, 0), (1, 0)))
        return (s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k]) / (k * k)
    a, b = np.asarray(a, np.float64), np.asarray(b, np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    ma, mb = box(a), box(b)
    va, vb, cov = box(a * a) - ma * ma, box(b * b) - mb * mb, box(a * b) - ma * mb
    return float((((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))).mean())


def cmd_compare(a):
    import numpy as np
    from PIL import Image
    job = Job(a.job)
    ref = a.reference
    if os.path.isdir(os.path.join(ref, "beauty")):
        ref = os.path.join(ref, "beauty")
    same_bytes = same_pixels = n = 0
    worst, sims, absent = [], [], []
    for seg in job.segments:
        v, info = job.current(seg["id"])
        if not v or (info.get("encoded") or {}).get("deleted_png"):
            raise Refused(f"{seg['id']}: no valid version with PNGs to compare")
        for f in job.frames(seg):
            p1 = os.path.join(job.seg_dir(seg["id"], v), "beauty", f"{f:04d}.png")
            p2 = os.path.join(ref, f"{f:04d}.png")
            if not os.path.isfile(p2):
                absent.append(f)
                continue
            n += 1
            with open(p1, "rb") as x, open(p2, "rb") as y:
                if x.read() == y.read():
                    same_bytes += 1
                    same_pixels += 1
                    sims.append(1.0)
                    continue
            with Image.open(p1) as i1, Image.open(p2) as i2:
                g1, g2 = i1.convert("RGB"), i2.convert("RGB")
                if g1.size != g2.size:
                    sims.append(0.0)
                    worst.append((0.0, f))
                    continue
                if g1.tobytes() == g2.tobytes():
                    same_pixels += 1
                    sims.append(1.0)
                    continue
                d = np.abs(np.asarray(g1, np.int16) - np.asarray(g2, np.int16))
                s = ssim(np.asarray(g1.convert("L"), np.float64), np.asarray(g2.convert("L"), np.float64))
                sims.append(s)
                worst.append((s, f, float(d.mean()), int(d.max())))
    worst.sort()
    lo = min(sims) if sims else 0.0
    ok = n > 0 and not absent and lo >= a.ssim_min
    rep = {"frames": n, "byte_identical": same_bytes, "pixel_identical": same_pixels,
           "ssim_min": round(lo, 6), "ssim_mean": round(sum(sims) / len(sims), 6) if sims else None,
           "worst": [{"frame": w[1], "ssim": round(w[0], 6), "mean_abs": round(w[2], 4) if len(w) > 2 else None,
                      "max_abs": w[3] if len(w) > 3 else None} for w in worst[:8]],
           "missing_in_reference": absent, "ssim_threshold": a.ssim_min, "ok": ok}
    print(json.dumps(rep, indent=2))
    if a.json:
        if os.path.exists(a.json):
            raise Refused(f"--json {a.json} exists")
        write_json(a.json, rep)
    job.log("compare", reference=os.path.abspath(a.reference), **{k: rep[k] for k in
                                                                    ("frames", "byte_identical", "pixel_identical",
                                                                     "ssim_min", "ok")})
    return 0 if ok else FAILED


# ------------------------------------------------------------------ CLI
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    argv, render_args = split_render_args(argv)
    p = argparse.ArgumentParser(prog="jobs.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sp = p.add_subparsers(dest="cmd", required=True)
    q = sp.add_parser("plan", help="split a shot into segments -> <job>/job.json (render flags after --)")
    q.add_argument("job")
    q.add_argument("--spec", default=None, help="shot3d.json")
    q.add_argument("--scene", default=None, metavar="FILE.blend[#Camera]")
    q.add_argument("--frames", default=None, help="A:B (default: the spec's / the .blend's range)")
    q.add_argument("--every", type=int, default=None, metavar="N", help="frames per segment")
    q.add_argument("--cuts", default=None, metavar="A,B,...", help="first frame of each segment after the first")
    q.add_argument("--name", default=None, help="name of the joined film (default: the spec/scene stem)")
    q.add_argument("--min-free-gb", type=float, default=5.0, help="STOP-DISK below this free space (default 5)")
    q.add_argument("--gpu-wait", type=int, default=3600, help="FILM_GPU_WAIT per segment, seconds (default 3600)")
    for q in (sp.add_parser("run", help="render every segment without a valid version"),
              sp.add_parser("redo", help="render these segments again into new _v<NN> folders")):
        q.add_argument("job")
        if q.prog.endswith("redo"):
            q.add_argument("segs", nargs="+", metavar="SEG")
        q.add_argument("--encode", action="store_true", help="encode each segment after it renders (outside the lock)")
        q.add_argument("--dry-run", action="store_true", help="print the blender.py commands, render nothing")
        q.add_argument("--encoder", choices=("auto", "ffmpeg", "blender"), default="auto")
        q.add_argument("--crf", type=int, default=18)
        q.add_argument("--scale", default=None, metavar="WxH")
        q.add_argument("--lut", default=None, metavar="F.cube")
        q.add_argument("--delete-png", action="store_true")
    q = sp.add_parser("status", help="segments, versions, STOP flags, journal tail")
    q.add_argument("job")
    q = sp.add_parser("check", help="frames per segment, missing frames, luma jumps at segment boundaries")
    q.add_argument("job")
    q.add_argument("--sigma", type=float, default=6.0, help="jump = |dLuma| > median + sigma*std (default 6)")
    q.add_argument("--json", default=None)
    q = sp.add_parser("encode", help="mp4 per segment (ffmpeg if found, else Blender), decoded frame count")
    q.add_argument("job")
    q.add_argument("--seg", nargs="+", default=None)
    q.add_argument("--encoder", choices=("auto", "ffmpeg", "blender"), default="auto",
                   help="auto: ffmpeg ($FILM_FFMPEG or PATH) else Blender's own encoder")
    q.add_argument("--crf", type=int, default=18, help="ffmpeg x264 CRF (default 18)")
    q.add_argument("--scale", default=None, metavar="WxH", help="ffmpeg: Lanczos + unsharp; Blender: VSE scale")
    q.add_argument("--lut", default=None, metavar="F.cube", help="ffmpeg only: 3D LUT before scaling")
    q.add_argument("--delete-png", action="store_true",
                   help="delete a segment's PNGs (not its first) once its mp4 decoded in full")
    q = sp.add_parser("concat", help="join the segments' mp4s in order, decoded frame count")
    q.add_argument("job")
    q.add_argument("--out", default=None, help="the joined mp4 (must not exist; default <job>/concat/<name>_vNN.mp4)")
    q.add_argument("--partial", action="store_true", help="join the segments that have an mp4, list the gaps")
    q = sp.add_parser("compare", help="frames vs a reference render (bytes, pixels, SSIM)")
    q.add_argument("job")
    q.add_argument("reference", help="a render folder (its beauty/) or a folder of NNNN.png")
    q.add_argument("--ssim-min", type=float, default=0.999)
    q.add_argument("--json", default=None)
    a = p.parse_args(argv)
    if render_args and a.cmd != "plan":
        p.error("render flags after -- belong to `plan`")
    fn = {"plan": lambda x: cmd_plan(x, render_args), "run": cmd_run, "redo": cmd_redo, "status": cmd_status,
          "check": cmd_check, "encode": cmd_encode, "concat": cmd_concat, "compare": cmd_compare}[a.cmd]
    try:
        return fn(a)
    except Refused as e:
        print(f"jobs: refused: {e}", file=sys.stderr)
        return REFUSED
    except RuntimeError as e:
        print(f"jobs: {e}", file=sys.stderr)
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
