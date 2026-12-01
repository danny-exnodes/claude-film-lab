"""CPU side of the fast one-shot pipeline (issue #108), stdlib only: free-disk estimate, segmented ffmpeg encode while
Blender renders, decoded-frame verification, Lanczos + unsharp upscale, the bench frame choice and the pick rule.
Used by tools/blender/fastcli.py; no Blender, no GPU.

Disk numbers (Blender 5.3 PNG, measured 2026-11-30): beauty 8-bit RGB ~8.3 MB per 1080p frame (4.2 bytes/pixel), depth
16-bit grey ~2.1, normal 16-bit RGB ~6.2, line/mask ~0.3 bytes/pixel; H.264 crf 14-18 ~0.15 MB per 1080p frame.
"""
import os
import queue
import re
import shutil
import subprocess
import threading
import time

BYTES_PER_PIXEL = {"beauty": 4.2, "depth": 2.1, "normal": 6.2, "line": 0.3, "mask": 0.3}
MP4_BYTES_PER_PIXEL = 0.15e6 / (1920 * 1080)
MARGIN = 1.15
GB = 1024 ** 3
UPSCALE_FILTER = "scale={w}:{h}:flags=lanczos,unsharp=5:5:0.6"
CRF = "18"


# ------------------------------------------------------------------ disk
def disk_need(frames, size, passes=(), masks=0, segment=None, delete=False, out_size=None):
    """Bytes a render needs on disk (x MARGIN): beauty PNGs (only 2 x segment of them with --segment --delete-frames,
    plus one kept first frame per segment), the passes, and the mp4 (segments + the joined file)."""
    w, h = (int(x) for x in size)
    px = w * h
    n = int(frames)
    beauty_frames = n
    if segment and delete:
        beauty_frames = min(n, 2 * int(segment) + -(-n // int(segment)))
    total = beauty_frames * px * BYTES_PER_PIXEL["beauty"]
    for p in passes:
        if p == "mask":
            total += n * px * BYTES_PER_PIXEL["mask"] * max(1, int(masks))
        elif p in BYTES_PER_PIXEL:
            total += n * px * BYTES_PER_PIXEL[p]
    ow, oh = (int(x) for x in (out_size or size))
    mp4 = n * ow * oh * MP4_BYTES_PER_PIXEL
    total += mp4 * (2 if segment else 1)
    return int(total * MARGIN)


def free_bytes(path, usage=None):
    """Free bytes on the disk of `path` (its nearest existing parent)."""
    usage = usage or shutil.disk_usage
    p = os.path.abspath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return usage(p).free, p


def disk_message(need, free, where, min_free_gb):
    """None when free - need stays above min_free_gb, else the refusal text."""
    if free - need >= float(min_free_gb) * GB:
        return None
    drive = os.path.splitdrive(where)[0] or where
    return (f"not enough disk: the render needs ~{need / GB:.1f} GB, {free / GB:.1f} GB free on {drive} "
            f"(and --min-free-gb {min_free_gb:g} must stay free); use --segment N --delete-frames, another --out "
            f"disk, or free space")


# ------------------------------------------------------------------ ffmpeg
def upscale_filter(size):
    w, h = (int(x) for x in size)
    return UPSCALE_FILTER.format(w=w, h=h)


def upscale_png(path, size, ff=None):
    """A still of a render_height preset to the asked size in place (#155 N6), like render's mp4: ffmpeg Lanczos +
    unsharp 5:5:0.6 when ffmpeg is there, else Pillow Lanczos + UnsharpMask(1.5, 60 %) (close, not byte-equal).
    -> the method used."""
    w, h = (int(x) for x in size)
    tmp = os.path.join(os.path.dirname(os.path.abspath(path)), "." + os.path.basename(path) + ".up.png")
    try:
        if ff:
            run_ff([ff, "-y", "-loglevel", "error", "-i", path, "-vf", upscale_filter((w, h)), tmp])
            how = "ffmpeg " + upscale_filter((w, h))
        else:
            from PIL import Image, ImageFilter
            with Image.open(path) as im:
                im.convert("RGB").resize((w, h), Image.LANCZOS).filter(
                    ImageFilter.UnsharpMask(radius=1.5, percent=60, threshold=0)).save(tmp, "PNG")
            how = "pillow lanczos + unsharp 1.5/60"
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return how


def encode_cmd(ff, frames_dir, first, count, fps, out, vf=None, crf=CRF):
    """libx264 yuv420p mp4 of `count` PNGs %04d.png from `first` (CPU encoder, like blender.py encode_ffmpeg)."""
    cmd = [ff, "-y", "-loglevel", "error", "-framerate", str(fps), "-start_number", str(first), "-i",
           os.path.join(frames_dir, "%04d.png"), "-frames:v", str(count)]
    if vf:
        cmd += ["-vf", vf]
    return cmd + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf), "-preset", "medium",
                  "-movflags", "+faststart", out]


def count_cmd(ff, mp4):
    return [ff, "-v", "error", "-nostats", "-i", mp4, "-map", "0:v:0", "-f", "null", "-progress", "pipe:1", "-"]


def count_frames(ff, mp4, run=subprocess.run):
    """Frames ffmpeg decodes from mp4 (the last `frame=` of -progress), or None when it cannot decode it."""
    try:
        r = run(count_cmd(ff, mp4), capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError:
        return None
    if r.returncode:
        return None
    found = re.findall(r"^frame=\s*(\d+)", (r.stdout or "") + "\n" + (r.stderr or ""), re.M)
    return int(found[-1]) if found else None


def concat_cmd(ff, list_file, out):
    return [ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", list_file, "-c", "copy",
            "-movflags", "+faststart", out]


def run_ff(cmd, run=subprocess.run):
    r = run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError("ffmpeg failed: " + (r.stderr or "")[-1500:])


def segment_plan(frames, every):
    """Contiguous frame list -> [[frames of segment 1], ...] of `every` frames (the last may be shorter)."""
    every = int(every)
    return [frames[i:i + every] for i in range(0, len(frames), every)]


class SegmentEncoder:
    """Encode the beauty PNGs in segments of `every` frames while Blender renders (on_frame from run_blender),
    verify each segment by decoding it, and with delete=True remove that segment's PNGs except its first frame
    once the decoded count matched. finish() encodes the rest, joins the segments (concat, stream copy) into `out`
    and verifies the whole file. A failed segment stops deleting for good; finish() then raises."""

    def __init__(self, ff, frames_dir, frames, fps, seg_dir, every, out, vf=None, delete=False, log=print,
                 run=subprocess.run):
        self.ff, self.dir, self.frames, self.fps = ff, frames_dir, list(frames), fps
        self.seg_dir, self.out, self.vf, self.delete, self.log, self.run = seg_dir, out, vf, delete, log, run
        self.plan = segment_plan(self.frames, every)
        self.parts, self.errors, self.deleted, self.done = [], [], 0, set()
        self.q = queue.Queue()
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.started = False

    def start(self):
        os.makedirs(self.seg_dir, exist_ok=True)
        self.thread.start()
        self.started = True
        return self

    def on_frame(self, frame, i, n):
        """Called after Blender wrote frame number i of n: queue every segment that is now complete."""
        for k, seg in enumerate(self.plan):         # frames are rendered in order: seg[-1] written = segment done
            if k not in self.done and frame >= seg[-1]:
                self.done.add(k)
                self.q.put((k, seg))

    def _encode(self, k, seg):
        path = os.path.join(self.seg_dir, f"seg_{k + 1:04d}.mp4")
        run_ff(encode_cmd(self.ff, self.dir, seg[0], len(seg), self.fps, path, self.vf), self.run)
        got = count_frames(self.ff, path, self.run)
        if got != len(seg):
            raise RuntimeError(f"segment {k + 1} decodes to {got} frames, expected {len(seg)}")
        return path

    def _work(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            k, seg = item
            try:
                path = self._encode(k, seg)
            except Exception as e:      # noqa: BLE001 - recorded, finish() raises
                self.errors.append(str(e))
                self.log(f"blender: segment {k + 1} failed ({e}); frames kept, no more deletion")
                continue
            self.parts.append((k, path))
            self.log(f"blender: segment {k + 1}/{len(self.plan)} encoded ({len(seg)} frames, verified)")
            if self.delete and not self.errors:
                for f in seg[1:]:
                    p = os.path.join(self.dir, f"{f:04d}.png")
                    try:
                        os.remove(p)
                        self.deleted += 1
                    except OSError:
                        pass

    def stop(self):
        """Stop the worker without encoding the rest (render failed)."""
        if self.started:
            self.q.put(None)
            self.thread.join()
            self.started = False

    def finish(self):
        """Encode what is left, join, verify. -> render.json mp4 dict; RuntimeError when anything failed."""
        for k, seg in enumerate(self.plan):
            if k not in self.done:
                self.done.add(k)
                self.q.put((k, seg))
        self.stop()
        if self.errors:
            raise RuntimeError("; ".join(self.errors))
        parts = [p for _, p in sorted(self.parts)]
        lst = os.path.join(self.seg_dir, "segments.txt")
        with open(lst, "w", encoding="utf-8", newline="\n") as f:
            for p in parts:
                f.write("file '" + os.path.abspath(p).replace("\\", "/").replace("'", "'\\''") + "'\n")
        run_ff(concat_cmd(self.ff, lst, self.out), self.run)
        got = count_frames(self.ff, self.out, self.run)
        if got != len(self.frames):
            raise RuntimeError(f"{os.path.basename(self.out)} decodes to {got} frames, expected {len(self.frames)}")
        return {"file": os.path.basename(self.out), "encoder": "ffmpeg", "segments": len(parts),
                "decoded_frames": got, "deleted_frames": self.deleted}


# ------------------------------------------------------------------ bench
def bench_frames(first, last, spread=24, run=4, run_at=None):
    """(spread frames evenly over first..last, `run` consecutive frames from run_at (default: the middle))."""
    first, last = int(first), int(last)
    n = last - first + 1
    spread = max(1, min(int(spread), n))
    if spread == 1:
        sp = [first]
    else:
        sp = sorted({first + round(i * (n - 1) / (spread - 1)) for i in range(spread)})
    run = max(0, min(int(run), n))
    start = int(run_at) if run_at is not None else first + (n - run) // 2
    start = max(first, min(start, last - run + 1))
    return sp, list(range(start, start + run))


def project_minutes(seconds_per_frame, frames):
    return round(float(seconds_per_frame) * int(frames) / 60.0, 1)


def steady(times):
    """Mean s/frame without the first frame (scene build, BVH)."""
    t = [float(x) for x in times]
    t = t[1:] if len(t) > 1 else t
    return round(sum(t) / len(t), 3) if t else None


SUBJECT_SSIM_MIN, SUBJECT_FLICKER_MAX = 0.80, 1.50     # #164 subject gate defaults (bench-v2, 2026-12-01)


def pick(results, ssim_min=0.85, flicker_max=1.35, budget_min=50.0, subject_ssim_min=SUBJECT_SSIM_MIN,
         subject_flicker_max=SUBJECT_FLICKER_MAX):
    """results: {preset: {"minutes", "ssim", "flicker_ratio"[, "subject_ssim", "subject_flicker_ratio"]}}
    (flicker_ratio = textured residual / the reference's). A preset passes when ssim >= ssim_min, flicker_ratio <=
    flicker_max, minutes <= budget_min and, when the bench measured the subject mask (#164), subject_ssim >=
    subject_ssim_min and subject_flicker_ratio <= subject_flicker_max (None = that check off); the FASTEST passing
    one is picked. -> (picked or None, {preset: {"pass": bool, "why": [...]}}, closest when none passes)."""
    verdict = {}
    for name, r in results.items():
        why = []
        ss = r.get("subject_ssim")
        if subject_ssim_min is not None and ss is not None and ss < subject_ssim_min:
            why.append(f"subject SSIM {ss} < {subject_ssim_min}")
        sf = r.get("subject_flicker_ratio")
        if subject_flicker_max is not None and sf is not None and sf > subject_flicker_max:
            why.append(f"subject flicker {sf:.2f}x > {subject_flicker_max}x")
        if r.get("ssim") is None or r["ssim"] < ssim_min:
            why.append(f"SSIM {r.get('ssim')} < {ssim_min}")
        if r.get("flicker_ratio") is not None and r["flicker_ratio"] > flicker_max:
            why.append(f"flicker {r['flicker_ratio']:.2f}x > {flicker_max}x")
        if r.get("minutes") is None or r["minutes"] > budget_min:
            why.append(f"{r.get('minutes')} min > {budget_min} min")
        verdict[name] = {"pass": not why, "why": why}
    passing = [n for n in results if verdict[n]["pass"]]
    if passing:
        return min(passing, key=lambda n: results[n]["minutes"]), verdict, None
    closest = min(results, key=lambda n: (len(verdict[n]["why"]), results[n].get("minutes") or 1e9)) if results else None
    return None, verdict, closest


class VramPoller:
    """Peak GPU memory (MiB) from `nvidia-smi --query-gpu=memory.used` once a second while a bench runs; None when
    nvidia-smi is absent. query: injectable for tests (-> int MiB or None)."""

    def __init__(self, query=None, every=1.0):
        self.query = query or self._nvidia_smi
        self.every, self.peak, self._stop = every, None, threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    @staticmethod
    def _nvidia_smi():
        exe = shutil.which("nvidia-smi")
        if not exe:
            return None
        try:
            r = subprocess.run([exe, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=5)
            vals = [int(x) for x in re.findall(r"\d+", r.stdout or "")]
            return max(vals) if vals else None
        except (OSError, subprocess.SubprocessError, ValueError):
            return None

    def _loop(self):
        while not self._stop.is_set():
            v = self.query()
            if v is not None:
                self.peak = v if self.peak is None else max(self.peak, v)
            self._stop.wait(self.every)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self.thread.join(timeout=5)
        return False


def stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")
