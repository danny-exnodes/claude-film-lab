"""blender.py CLI module of the fast one-shot 3D pipeline (issues #108, #109, #110, #112): loaded by
tools/blender/blender.py (CLI_MODULES), which hands it its live globals as `bl` (bl.Refused, bl.run_blender, ...).

New subcommands (add_parsers):
  playblast (<shot3d.json> | --scene F.blend[#Cam]) --out D [--eevee] [--size 960x540] [--frames A:B]
        motion review in minutes instead of a Cycles animatic: preset playblast-wb (Workbench) or playblast-eevee
  bench (<shot3d.json> | --scene F.blend[#Cam]) --out D [--presets cycles-fast,cycles-fast2,eevee-fast] [--reference final]
        once per new scene: ~24 spread + 4 consecutive frames per preset, s/frame, projected minutes, SSIM vs the
        reference, flicker, VRAM -> bench.json/bench.txt/sheet.png and the fastest preset that passes
  flicker <frames dir | clip.mp4> [--start N --count M] [--json F]   the flicker index alone (CPU)
  lod-check (<shot3d.json> | --scene F.blend[#Cam]) --frames A,A+1,B,B+1   LOD swaps / random_id changes (no render)
  lod-fix <in.blend> --out <new.blend>   path LOD + tint_rand + Instancer attribute, saved as a new file
  gui <file.blend> [--frame N]   Blender GUI with --online-mode for the Blender MCP add-on, waits for its port
  mcp-status / mcp-patch [--yes]   the blender-mcp server's Windows stdin patch and add-on (tools/blender/mcp_setup.py)
Flags of render / still (render_flags): --preset --camera-path --lod-mode --mist; render also --segment
--delete-frames --min-free-gb --bench. `render --preset/--segment` runs here (render_fast): frozen preset, free-disk
check, segmented encode while rendering, decoded-frame verification, Lanczos + unsharp upscale to the spec size.
`render|still --scene F.blend` without a spec runs tools/blender/blendscene.py (render_scene). `check --deep` and
`check --scene` inspect .blend files with tools/blender/scenetools.py (deep_check).
"""
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCENETOOLS = os.path.join(HERE, "scenetools.py")
GUI_START = os.path.join(HERE, "gui_start.py")
LOD_MODES = ("auto", "path", "camera", "off")
MIST_MODES = ("keep", "cheap", "final", "compositor", "hide")
PLAYBLAST_SIZE = "960x540"
MCP_PORT = 9876


def _load(name):
    sp = importlib.util.spec_from_file_location(f"film_blender_{name}", os.path.join(HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(sp)
    sys.modules.setdefault(sp.name, mod)
    sp.loader.exec_module(mod)
    return mod


rp = _load("render_presets")
fr = _load("fastrender")
lodpath = _load("lodpath")


def _metrics(bl):
    """tools/blender/benchmetrics.py (numpy + Pillow), loaded on use."""
    try:
        return _load("benchmetrics")
    except ImportError as e:
        raise bl.Refused(f"bench/flicker need numpy and Pillow ({e}): pip install numpy Pillow")


# ------------------------------------------------------------------ flags of render / still
def render_flags(q, cmd, bl):
    if cmd not in ("render", "still"):
        return
    q.add_argument("--preset", default=None,
                   help=f"frozen render preset of tools/blender/render_presets.json ({', '.join(rp.names())})")
    q.add_argument("--camera-path", default=None, metavar="PATH.json",
                   help="--scene without a spec: key the camera from a path (keyframes/points/samples json or a shot3d.json)")
    q.add_argument("--lod-mode", choices=LOD_MODES, default=None,
                   help="camera-distance LOD of geometry-nodes hosts: path = chosen once along the whole camera path "
                        "(default auto: path when the camera moves)")
    q.add_argument("--mist", choices=MIST_MODES, default=None, help="mist recipe (default: the preset's, else keep)")
    if cmd == "render":
        q.add_argument("--segment", type=int, default=None, metavar="N",
                       help="encode every N frames while rendering (ffmpeg), join and verify at the end")
        q.add_argument("--delete-frames", action="store_true",
                       help="with --segment: delete a segment's beauty PNGs (not its first) once its mp4 decoded in full")
        q.add_argument("--min-free-gb", type=float, default=2.0,
                       help="refuse when the estimated render would leave less free disk (default 2)")
        q.add_argument("--bench", default=None, metavar="bench.json",
                       help="the bench.json in which a requires_bench preset passed")


def _preset(a, bl):
    name = getattr(a, "preset", None)
    if not name:
        return None
    try:
        return rp.get(name)
    except rp.PresetError as e:
        raise bl.Refused(str(e))


def check_bench(a, preset, bl, source):
    """A requires_bench preset needs --bench FILE whose `passed` lists it and whose source is this shot/scene."""
    if not preset.get("requires_bench"):
        return
    path = getattr(a, "bench", None)
    if not path:
        raise bl.Refused(f"--preset {preset['name']} changes the look: run `blender.py bench` with it first and pass "
                         "--bench <out>/bench.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise bl.Refused(f"--bench {path}: cannot read ({e})")
    if preset["name"] not in (data.get("passed") or []):
        raise bl.Refused(f"--bench {path}: {preset['name']} did not pass the bench ({', '.join(data.get('passed') or []) or 'none passed'})")
    if data.get("source") and source and os.path.normcase(data["source"]) != os.path.normcase(source):
        raise bl.Refused(f"--bench {path} was measured on {os.path.basename(data['source'])}, not on this shot")


def render_args(a, shot, bl):
    """scene.py flags of --preset / --lod-mode / --mist (+ the refusals of a frozen preset)."""
    extra = []
    preset = _preset(a, bl)
    if getattr(a, "camera_path", None):
        raise bl.Refused("--camera-path is for --scene without a spec (a shot3d.json defines its own camera)")
    if preset:
        if getattr(a, "samples", None) or getattr(a, "preview", False):
            raise bl.Refused(f"--preset {preset['name']} is frozen: no --samples / --preview (no per-shot A/B)")
        eng = preset["engine"] if preset["engine"] in bl.spec.ENGINES else None
        if getattr(a, "engine", None) and eng and a.engine != eng:
            raise bl.Refused(f"--engine {a.engine} contradicts --preset {preset['name']} ({preset['engine']})")
        check_bench(a, preset, bl, os.path.abspath(a.spec) if getattr(a, "spec", None) else None)
        extra += ["--preset", preset["name"]]
    if getattr(a, "lod_mode", None):
        extra += ["--lod-mode", a.lod_mode]
    if getattr(a, "mist", None):
        extra += ["--mist", a.mist]
    return extra


def takes_render(a):
    """render with --preset / --segment / --delete-frames runs here (render_fast)."""
    return bool(getattr(a, "preset", None) or getattr(a, "segment", None) or getattr(a, "delete_frames", False))


# ------------------------------------------------------------------ the shared render job
class Job:
    """One render into an empty --out: Blender command, frames, sizes, encode plan."""

    def __init__(self, a, bl, cmd_extra, frames, spec_size, preset, passes=(), masks=0, total=None, label="render",
                 engine=None, fps=24, mask_ids=(), source=None):
        self.a, self.bl, self.extra, self.frames, self.fps = a, bl, list(cmd_extra), list(frames), fps
        self.spec_size = tuple(int(x) for x in spec_size) if spec_size else None
        self.preset, self.passes, self.masks, self.label = preset, list(passes), masks, label
        self.total = total or len(self.frames)
        self.engine = engine
        self.mask_ids = list(mask_ids)          # ids of the masked assets (a shot3d render): the mask/<id>/ folders
        self.source = os.path.abspath(source) if source else None    # the spec or the .blend (journal, --resume)
        self.resume = bool(getattr(a, "resume", False))
        self.rsize = rp.render_size(preset, self.spec_size) if (preset and self.spec_size) else self.spec_size
        self.upscale = bool(preset and self.spec_size and rp.needs_upscale(preset, self.spec_size, self.rsize))
        self.segment = getattr(a, "segment", None)
        self.delete = bool(getattr(a, "delete_frames", False))
        self.no_mp4 = bool(getattr(a, "no_mp4", False))
        self.ff = None if self.no_mp4 else bl.ffmpeg_path()
        self.contiguous = len(self.frames) > 1 and self.frames == list(range(self.frames[0], self.frames[-1] + 1))

    def refusals(self):
        a, bl = self.a, self.bl
        if self.resume and (self.segment or self.delete):
            raise bl.Refused("--resume: not with --segment / --delete-frames (their PNGs may already be gone); "
                             "render the missing frames with --frames into a new folder")
        if self.delete and not self.segment:
            raise bl.Refused("--delete-frames needs --segment N")
        if self.segment is not None:
            if self.segment < 2:
                raise bl.Refused("--segment must be at least 2 frames")
            if self.no_mp4:
                raise bl.Refused("--segment encodes an mp4: drop --no-mp4")
            if not self.contiguous:
                raise bl.Refused("--segment needs contiguous frames (A:B)")
            if not self.ff:
                raise bl.Refused("--segment needs ffmpeg on PATH or FILM_FFMPEG (Blender's encoder cannot segment)")
        if self.upscale and not self.no_mp4 and self.contiguous and not self.ff:
            raise bl.Refused(f"--preset {self.preset['name']} renders at {self.rsize[0]}x{self.rsize[1]} and upscales "
                             "with ffmpeg: put ffmpeg on PATH (or FILM_FFMPEG), or use --no-mp4")
        self.disk(print_only=getattr(a, "dry_run", False))

    def disk(self, print_only=False):
        if not self.spec_size:
            return None
        need = fr.disk_need(len(self.frames), self.rsize, self.passes, self.masks, self.segment, self.delete,
                            out_size=self.spec_size)
        free, where = fr.free_bytes(self.a.out)
        msg = fr.disk_message(need, free, where, getattr(self.a, "min_free_gb", 2.0) or 0.0)
        line = f"disk: ~{need / fr.GB:.1f} GB needed, {free / fr.GB:.1f} GB free"
        if print_only:
            print(f"blender: {line}" + (f" -> would be refused: {msg}" if msg else ""))
            return None
        if msg:
            raise self.bl.Refused(msg)
        print(f"blender: {line}", flush=True)
        return need

    def command(self, blender, spec_path, scene, todo=None):
        """todo: --resume, the frames still to render (no Blender mp4: a resumed render is encoded by ffmpeg)."""
        extra = list(self.extra) if todo is None else self.bl._journal_sig(self.extra) + ["--frames", frame_ranges(todo)]
        if self.engine:
            extra += ["--engine", self.engine]
        mp4 = os.path.join(os.path.abspath(self.a.out), "beauty.mp4")
        if todo is None and not self.no_mp4 and not self.ff and self.contiguous:
            extra += ["--mp4", mp4]
        return self.bl.command(blender, spec_path, self.a.out, extra, scene=scene)

    def header(self):
        """First line of <out>/journal.jsonl (#176): what must be the same for --resume."""
        bl = self.bl
        return {"tool": "tools/blender/blender.py render (fastcli)", "source": self.source,
                "source_sha256": bl.sha256(self.source) if self.source and os.path.isfile(self.source) else None,
                "preset": self.preset["name"] if self.preset else None,
                "profile_sha256": rp.profile_sha256(self.preset) if self.preset else None,
                "engine": self.engine, "args": bl._journal_sig(self.extra), "frames": self.frames,
                "size": list(self.rsize) if self.rsize else None, "fps": self.fps, "inputs": self.inputs()}

    def inputs(self):
        """The other files a frame depends on: the --scene .blend (path, sha256, camera) and the --camera-path file.
        --resume refuses when one of them changed, so frames of two scenes or cameras never share a folder."""
        a, bl, out = self.a, self.bl, {}
        scene = getattr(a, "scene", None)
        if scene:
            path, cam = bl.scene_arg(scene)
            path = os.path.abspath(path)
            out["scene"] = os.path.normcase(path)
            out["scene_sha256"] = bl.sha256(path) if os.path.isfile(path) else None
            out["scene_camera"] = cam or None
        cp = getattr(a, "camera_path", None)
        if cp:
            out["camera_path_sha256"] = bl.sha256(cp) if os.path.isfile(cp) else None
        return out

    def files(self, f):
        return self.bl.frame_files(os.path.abspath(self.a.out), f, self.passes, self.mask_ids)

    def resume_plan(self):
        """--resume: (header, reused, todo, partial) from <out>/journal.jsonl; Refused unless the journal is of the
        same source file (sha256), preset (name and settings hash), flags and frames, and the render did not finish.
        A frame is kept only when the journal names it and every PNG of it is complete."""
        bl, out = self.bl, self.a.out
        header, done = bl.read_journal(out)
        if header is None:
            raise bl.Refused(f"--resume: {os.path.join(out, bl.JOURNAL)} missing or unreadable (only renders started "
                             "by this blender.py can be resumed)")
        if os.path.isfile(os.path.join(out, "render.json")):
            raise bl.Refused(f"--resume: {out} has a render.json: that render finished, nothing to resume")
        want = self.header()
        if "source_sha256" not in header:
            raise bl.Refused(f"--resume: the journal in {out} is of a render without --scene/--preset: resume it "
                             "with the same flags")
        if header.get("source_sha256") != want["source_sha256"]:
            raise bl.Refused(f"--resume: {self.source} changed since the render started (sha256 differs): render anew")
        if header.get("inputs") != want["inputs"]:
            raise bl.Refused("--resume: the --scene file, its camera or the --camera-path file differ from the "
                             "interrupted render (or changed since): render anew")
        if header.get("preset") != want["preset"]:
            raise bl.Refused(f"--resume: preset {header.get('preset')!r} in the journal, {want['preset']!r} now")
        if header.get("profile_sha256") != want["profile_sha256"]:
            raise bl.Refused(f"--resume: preset {want['preset']} changed since the render started (profile_sha256 "
                             "differs): render anew")
        if header.get("args") != want["args"] or header.get("frames") != want["frames"] \
                or header.get("engine") != want["engine"]:
            raise bl.Refused("--resume: the flags or frames differ from the interrupted render "
                             f"(journal: {' '.join(header.get('args') or [])} · {len(header.get('frames') or [])} frames)")
        reused = [f for f in self.frames if f in done and all(bl.png_complete(p) for p in self.files(f))]
        keep = set(reused)
        todo = [f for f in self.frames if f not in keep]
        partial = [p for f in todo for p in self.files(f) if os.path.exists(p)]
        return header, reused, todo, partial

    def run_resume(self, spec_path, scene, hook):
        """--resume (#176): render only the frames the journal does not show complete, into the same folder; a cut
        frame's files are renamed *.partial first, nothing is deleted. render.json lists every frame + `resumed`;
        the mp4 is encoded over all frames (ffmpeg; none without it). -> (render.json dict, review renders)."""
        a, bl = self.a, self.bl
        out = os.path.abspath(a.out)
        header, reused, todo, partial = self.resume_plan()
        print(f"blender: resume {a.out}: {len(reused)} frame(s) kept, {len(todo)} to render"
              + (f" ({frame_ranges(todo)})" if todo else "")
              + (f", {len(partial)} cut file(s) set aside" if partial else ""), flush=True)
        blender = bl.blender_or_fail(a.dry_run)
        if a.dry_run:
            if todo:
                cmd = self.command(blender, spec_path, scene, todo)
                print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
            return None, []
        aside = []
        for p in partial:
            aside.append(bl._keep_aside(p))
            print(f"blender: cut frame set aside -> {aside[-1]}", flush=True)
        journal = bl.Journal(out)
        journal.resumed({"reused": len(reused), "todo": todo, "set_aside": len(partial)})
        info = {"tool": header.get("tool"), "size": header.get("size"), "fps": header.get("fps"),
                "engine": None, "device": None, "preset": header.get("preset"), "mean_seconds_per_frame": None,
                "seconds_per_frame": []}
        if todo:
            with bl.gpu_turn(a, hook):
                rc, built, tail = bl.run_blender(self.command(blender, spec_path, scene, todo), a.timeout, hook,
                                                 on_frame=journal.frame)
            if rc != 0:
                raise bl.Failed(f"Blender exited with {rc}:\n" + "\n".join(tail[-15:]))
            try:
                with open(os.path.join(out, "render.json"), encoding="utf-8") as f:
                    info = json.load(f)
            except (OSError, ValueError):
                raise bl.Failed(f"Blender finished but wrote no readable {os.path.join(out, 'render.json')}")
            bl.check_device(info, self.label)
        missing = [f for f in self.frames if not all(bl.png_complete(p) for p in self.files(f))]
        if missing:
            if os.path.isfile(os.path.join(out, "render.json")):     # not a finished render: --resume may go on
                bl._keep_aside(os.path.join(out, "render.json"))
            raise bl.Failed(f"--resume: frames still incomplete after the render: {missing[:10]}")
        info["frames"] = [self.frames[0], self.frames[-1]] if self.contiguous or len(self.frames) == 1 else self.frames
        info["frames_rendered"] = todo
        info["resumed"] = {"reused": reused if len(reused) <= 50 else [reused[0], reused[-1]],
                           "reused_count": len(reused), "rendered": len(todo),
                           "set_aside": [os.path.relpath(p, out).replace(os.sep, "/") for p in aside],
                           "journal": bl.JOURNAL}
        vf = fr.upscale_filter(self.spec_size) if self.upscale else None
        info["mp4"] = self.encode(dict(info, mp4=None), out, vf, None) if self.ff else None
        info["output_size"] = list(self.spec_size) if (self.upscale and info["mp4"]) else info.get("size")
        info["upscale"] = vf if (self.upscale and info["mp4"]) else None
        bl.write_json(os.path.join(out, "render.json"), info)
        return info, [bl.render_entry(out, info, self.label)]

    def run(self, spec_path, scene, hook):
        """Render (GPU lock), then encode/verify. -> (render.json dict, review renders) or (None, []) on --dry-run."""
        a, bl = self.a, self.bl
        blender = bl.blender_or_fail(a.dry_run)
        cmd = self.command(blender, spec_path, scene)
        if a.dry_run:
            print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
            if self.segment:
                print(f"then: ffmpeg every {self.segment} frames -> segments/, verified"
                      + (", PNGs deleted after verification" if self.delete else "") + " -> beauty.mp4")
            if self.upscale:
                print(f"then: upscale {self.rsize[0]}x{self.rsize[1]} -> {self.spec_size[0]}x{self.spec_size[1]} "
                      f"({fr.upscale_filter(self.spec_size)})")
            return None, []
        os.makedirs(a.out, exist_ok=True)
        out = os.path.abspath(a.out)
        vf = fr.upscale_filter(self.spec_size) if self.upscale else None
        journal = self.bl.Journal(out, dict(self.header(), started=time.strftime("%Y-%m-%dT%H:%M:%S")))   # #176
        enc = None
        if self.segment:
            enc = fr.SegmentEncoder(self.ff, os.path.join(out, "beauty"), self.frames, self.fps,
                                    os.path.join(out, "segments"), self.segment, os.path.join(out, "beauty.mp4"),
                                    vf=vf, delete=self.delete, log=lambda m: print(m, flush=True))
        try:
            with bl.gpu_turn(a, hook):
                if enc:
                    enc.start()
                def on_frame(frame, i=None, n=None):
                    journal.frame(frame)
                    if enc:
                        enc.on_frame(frame, i, n)
                rc, built, tail = bl.run_blender(cmd, a.timeout, hook, on_frame=on_frame)
        except BaseException:
            if enc:
                enc.stop()
            raise
        if rc != 0:
            if enc:
                enc.stop()
            raise bl.Failed(f"Blender exited with {rc}:\n" + "\n".join(tail[-15:]))
        info_path = os.path.join(out, "render.json")
        try:
            with open(info_path, encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            if enc:
                enc.stop()
            raise bl.Failed(f"Blender finished but wrote no readable {info_path}")
        try:                                            # #115: a Cycles render must name a GPU device
            bl.check_device(info, self.label)
        except bl.Failed:
            if enc:
                enc.stop()
            raise
        info["mp4"] = self.encode(info, out, vf, enc)
        info["output_size"] = list(self.spec_size) if (self.upscale and info["mp4"]) else info.get("size")
        info["upscale"] = vf if (self.upscale and info["mp4"]) else None
        bl.write_json(info_path, info)
        return info, [bl.render_entry(out, info, self.label)]

    def encode(self, info, out, vf, enc):
        """Segment join (enc), one ffmpeg encode (+ upscale) with decoded-frame verification, or Blender's mp4."""
        bl = self.bl
        if enc:
            try:
                return enc.finish()
            except RuntimeError as e:
                raise bl.Failed(f"encode failed (frames kept): {e}")
        if self.no_mp4 or not self.contiguous:
            return None
        if not self.ff:
            return info.get("mp4")                      # Blender's own encoder (no ffmpeg to verify it)
        mp4 = os.path.join(out, "beauty.mp4")
        try:
            fr.run_ff(fr.encode_cmd(self.ff, os.path.join(out, "beauty"), self.frames[0], len(self.frames),
                                    info["fps"], mp4, vf))
        except RuntimeError as e:
            raise bl.Failed(str(e))
        got = fr.count_frames(self.ff, mp4)
        if got != len(self.frames):
            raise bl.Failed(f"beauty.mp4 decodes to {got} frames, expected {len(self.frames)} (frames kept)")
        return {"file": "beauty.mp4", "encoder": "ffmpeg", "segments": 0, "decoded_frames": got, "deleted_frames": 0}


def frame_ranges(frames):
    """--frames text both scene.py (spec.parse_frames) and blendscene.py read: "A:B" for one run of consecutive
    frames, else "A,B,C"."""
    frames = list(frames)
    if len(frames) > 1 and frames == list(range(frames[0], frames[-1] + 1)):
        return f"{frames[0]}:{frames[-1]}"
    return ",".join(str(f) for f in frames)


def _say_done(info, out, n):
    size = info.get("output_size") or info.get("size") or ["?", "?"]
    print(f"rendered {n} frames {info['size'][0]}x{info['size'][1]}"
          + (f" -> {size[0]}x{size[1]}" if info.get("upscale") else "")
          + f" {info.get('engine')} on {info.get('device')} · {info.get('mean_seconds_per_frame')} s/frame"
          + (f" · preset {info['preset']}" if info.get("preset") else "") + f" -> {out}")


def render_fast(a, shot, bl):
    """render <spec> --preset / --segment: verified (and segmented) encode, upscale, free-disk check."""
    W, H, fps, n = bl.spec.timeline(shot, a.preview)
    frames = list(range(1, n + 1))
    extra = bl._render_args(a, shot)
    if a.frames:
        try:
            frames = bl.spec.parse_frames(a.frames, n)
        except ValueError as e:
            raise bl.Refused(str(e))
        extra += ["--frames", a.frames]
    passes = shot["passes"]
    if a.passes:
        pa = bl.passes_arg(a.passes)
        extra += ["--passes", pa]
        passes = [] if pa == "none" else pa.split(",")
    preset = _preset(a, bl)
    engine = (preset["engine"] if preset and preset["engine"] in bl.spec.ENGINES else None) or a.engine or shot["engine"]
    mask_ids = [x["id"] for x in shot["assets"] if x.get("mask", True)]
    stem = os.path.splitext(os.path.basename(a.spec))[0]
    job = Job(a, bl, extra, frames, (W, H), preset, passes, len(mask_ids), label=stem, engine=engine, fps=fps,
              mask_ids=mask_ids, source=a.spec)
    job.refusals()
    title = f"render {os.path.basename(a.spec)} · {len(frames)} frames" + (f" · {preset['name']}" if preset else "")
    return _run_job(a, bl, job, a.spec, getattr(a, "scene", None), title, len(frames))


def _run_job(a, bl, job, spec_path, scene, title, n):
    """Claim --out and run the job, or (--resume, #176) go on in the folder of an interrupted render."""
    hook = bl.review_hook(a)
    if job.resume:
        with bl.resume_claim(a.out, a.dry_run):
            info = bl.with_review(hook, title + " · resume", lambda: job.run_resume(spec_path, scene, hook))
        if info is None:
            return 0
        r = info["resumed"]
        if not info.get("mp4") and not job.no_mp4:
            print("blender: no beauty.mp4 (" + ("frames are not contiguous" if not job.contiguous else
                                                "ffmpeg not found: a resumed render is encoded with ffmpeg only") + ")")
        print(f"resumed {a.out}: {r['reused_count']} frames kept, {r['rendered']} rendered"
              + (f" on {info.get('device')}" if info.get("device") else ""))
        return 0
    bl.check_out_dir(a.out)
    with bl.claim_out(a.out, a.dry_run):
        info = bl.with_review(hook, title, lambda: job.run(spec_path, scene, hook))
    if info is None:
        return 0
    _say_done(info, a.out, n)
    return 0


# ------------------------------------------------------------------ .blend scenes (no spec)
def scenetool(bl, a, blend, task, args=(), camera=None):
    """Run tools/blender/scenetools.py on a .blend in the background (no render, no GPU lock). -> result dict."""
    blender = bl.blender_or_fail(False)
    tmp = tempfile.mkdtemp(prefix="film-scenetools-")
    res = os.path.join(tmp, "result.json")
    cmd = [blender, "-b", "--factory-startup", blend, "--python-exit-code", "1", "-P", SCENETOOLS, "--",
           "--task", task, "--result", res] + (["--camera", camera] if camera else []) + list(args)
    try:
        rc, _, tail = bl.run_blender(cmd, getattr(a, "timeout", None))
        if rc != 0:
            raise bl.Failed(f"Blender exited with {rc} ({task}):\n" + "\n".join(tail[-15:]))
        try:
            with open(res, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            raise bl.Failed(f"scenetools {task} wrote no result")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def scene_frames(bl, a, path, cam):
    """(first, last, fps, (w, h)) of a .blend, read by a background Blender (scenetools.py --task info); a
    --camera-path sets the range to its length and fps."""
    info = scenetool(bl, a, path, "info", [], cam)
    first, last, fps = info["frame_start"], info["frame_end"], info["fps"]
    if getattr(a, "camera_path", None):
        cp = lodpath.load_path(a.camera_path, bl.spec)
        last, fps = first + len(cp["points"]) - 1, cp["fps"]
    return first, last, fps, tuple(info["size"])


def _blend_frames(text, first, last, bl):
    if not text:
        return list(range(first, last + 1))
    out = []
    try:
        for part in str(text).split(","):
            if ":" in part:
                x, y = (int(v) for v in part.split(":"))
                out += list(range(x, y + 1))
            elif part.strip():
                out.append(int(part))
    except ValueError:
        raise bl.Refused(f"--frames {text}: A:B or A,B,C")
    if not out or any(not first <= f <= last for f in out):
        raise bl.Refused(f"--frames {text}: the .blend's frames are {first}..{last}")
    return sorted(dict.fromkeys(out))


def _scene_extra(a, bl, preset):
    extra = []
    if preset:
        if getattr(a, "samples", None) or getattr(a, "preview", False):
            raise bl.Refused(f"--preset {preset['name']} is frozen: no --samples / --preview (no per-shot A/B)")
        extra += ["--preset", preset["name"]]
    if getattr(a, "camera_path", None):
        if not os.path.isfile(a.camera_path):
            raise bl.Refused(f"--camera-path {a.camera_path}: no such file")
        try:
            lodpath.load_path(a.camera_path, bl.spec)
        except lodpath.PathError as e:
            raise bl.Refused(str(e))
        extra += ["--camera-path", os.path.abspath(a.camera_path)]
    if getattr(a, "lod_mode", None):
        extra += ["--lod-mode", a.lod_mode]
    if getattr(a, "mist", None):
        extra += ["--mist", a.mist]
    if getattr(a, "no_dof", False):
        extra.append("--no-dof")
    return extra


def render_scene(a, bl):
    """render | still --scene FILE.blend[#Camera] without a spec: blendscene.py renders the file as is."""
    path, cam = bl.scene_arg(a.scene)
    preset = _preset(a, bl)
    if preset:
        check_bench(a, preset, bl, path)
        if getattr(a, "engine", None) and preset["engine"] in bl.spec.ENGINES and a.engine != preset["engine"]:
            raise bl.Refused(f"--engine {a.engine} contradicts --preset {preset['name']} ({preset['engine']})")
    if getattr(a, "look", None):
        raise bl.Refused("--look is for shot3d.json renders (a .blend keeps its own materials)")
    extra = _scene_extra(a, bl, preset)
    if getattr(a, "size", None):
        extra += ["--size", "%dx%d" % bl.size_of(a.size)]
    if a.cmd == "still":
        return _still_scene(a, bl, extra)
    if getattr(a, "passes", None):
        raise bl.Refused("--passes: a .blend renders beauty only (render a shot3d.json for passes)")
    if a.dry_run and not getattr(a, "resume", False):    # no Blender run to read the file: range and size unknown
        frames, fps, size = [1, 2], 24, None
    else:
        first, last, fps, size = scene_frames(bl, a, path, cam)
        frames = _blend_frames(a.frames, first, last, bl)
    if a.frames:
        extra += ["--frames", a.frames]
    stem = os.path.splitext(os.path.basename(path))[0]
    job = Job(a, bl, extra, frames, size, preset, label=stem, fps=fps, source=path)
    if a.dry_run and not job.resume:
        job.contiguous = True
    job.refusals()
    title = f"render {os.path.basename(path)} · {len(frames)} frames" + (f" · {preset['name']}" if preset else "")
    return _run_job(a, bl, job, None, a.scene, title, len(frames))


def _still_scene(a, bl, extra):
    if os.path.exists(a.out):
        raise bl.Refused(f"{a.out} exists (nothing is overwritten; use a new name, e.g. _v02)")
    extra = extra + ["--frames", str(a.frame)]
    parent = os.path.dirname(os.path.abspath(a.out))
    os.makedirs(parent, exist_ok=True)
    work = tempfile.mkdtemp(prefix=".blender-still-", dir=parent)
    try:
        blender = bl.blender_or_fail(a.dry_run)
        cmd = bl.command(blender, None, work, extra, scene=a.scene)
        if a.dry_run:
            print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
            return 0
        with bl.gpu_turn(a):
            rc, _, tail = bl.run_blender(cmd, a.timeout)
        if rc != 0:
            raise bl.Failed(f"Blender exited with {rc}:\n" + "\n".join(tail[-15:]))
        with open(os.path.join(work, "render.json"), encoding="utf-8") as f:
            info = bl.check_device(json.load(f), "still")      # #115: Cycles on the GPU only
        bl.move_new(os.path.join(work, "beauty", f"{a.frame:04d}.png"), a.out)
        info = finish_still(a, info, a.out, bl)
        side = os.path.splitext(a.out)[0] + ".render.json"
        if not os.path.exists(side):
            bl.write_json(side, info)
    except FileNotFoundError as e:
        raise bl.Failed(f"Blender finished without the frame ({e.filename})")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    size = info.get("output_size") or info["size"]
    print(f"still frame {a.frame} {size[0]}x{size[1]} {info['engine']} · "
          f"{info['mean_seconds_per_frame']} s -> {a.out}")
    return 0


def finish_still(a, info, png, bl):
    """#155 (N6): a preset with render_height renders the still smaller than the spec/--size: upscale the png to that
    size the way render upscales its mp4 (render.json `output_size`, `upscale`). Called by blender.py cmd_still and
    _still_scene. -> info."""
    spec_size, size = info.get("spec_size"), info.get("size")
    if not (info.get("preset") and spec_size and size) or list(spec_size) == list(size):
        return info
    preset = _preset(a, bl)
    if not (preset and preset.get("upscale")):
        return info
    try:
        how = fr.upscale_png(png, spec_size, bl.ffmpeg_path())
    except (RuntimeError, OSError, ImportError) as e:
        raise bl.Failed(f"still: upscale {size[0]}x{size[1]} -> {spec_size[0]}x{spec_size[1]} failed ({e}); "
                        f"the {size[0]}x{size[1]} frame is kept at {png}")
    print(f"blender: still upscaled {size[0]}x{size[1]} -> {spec_size[0]}x{spec_size[1]} ({how})", flush=True)
    return dict(info, output_size=list(spec_size), upscale=how)


# ------------------------------------------------------------------ playblast
def _source(a, bl):
    """(spec path or None, shot or None, scene arg or None) of playblast/bench/lod-check; exactly one is needed."""
    if bool(a.spec) == bool(getattr(a, "scene", None)):
        raise bl.Refused(f"{a.cmd}: give a shot3d.json or --scene FILE.blend[#Camera] (one of them)")
    if a.spec:
        if getattr(a, "camera_path", None):
            raise bl.Refused("--camera-path is for --scene (a shot3d.json defines its own camera)")
        return a.spec, bl.load_shot(a.spec), None
    bl.scene_arg(a.scene)
    return None, None, a.scene


def cmd_playblast(a, bl):
    spec_path, shot, scene = _source(a, bl)
    preset = rp.get("playblast-eevee" if a.eevee else "playblast-wb")
    size = bl.size_of(a.size)
    a.preset, a.segment, a.delete_frames, a.no_mp4, a.min_free_gb = preset["name"], None, False, False, 0.5
    if shot:
        W, H, fps, n = bl.spec.timeline(shot, False)
        frames = list(range(1, n + 1))
        if a.frames:
            try:
                frames = bl.spec.parse_frames(a.frames, n)
            except ValueError as e:
                raise bl.Refused(str(e))
        extra = ["--preset", preset["name"], "--passes", "none", "--size", "%dx%d" % size]
        extra += (["--frames", a.frames] if a.frames else []) + (["--lod-mode", a.lod_mode] if a.lod_mode else [])
        label = os.path.splitext(os.path.basename(spec_path))[0] + " playblast"
        job = Job(a, bl, extra, frames, size, preset, label=label, engine="eevee", fps=fps)
    else:
        extra = _scene_extra(a, bl, preset) + ["--size", "%dx%d" % size]
        path, cam = bl.scene_arg(scene)
        if a.dry_run:
            frames, fps = [1, 2], 24
        else:
            first, last, fps, _ = scene_frames(bl, a, path, cam)
            frames = _blend_frames(a.frames, first, last, bl)
        extra += ["--frames", a.frames] if a.frames else []
        label = os.path.splitext(os.path.basename(path))[0] + " playblast"
        job = Job(a, bl, extra, frames, size, preset, label=label, fps=fps)
        if a.dry_run:
            job.contiguous = True
    job.refusals()
    bl.check_out_dir(a.out)
    hook = bl.review_hook(a)
    with bl.claim_out(a.out, a.dry_run):
        info = bl.with_review(hook, f"playblast {label} · {len(frames)} frames ({preset['name']})",
                              lambda: job.run(spec_path, scene, hook))
    if info is None:
        return 0
    print(f"playblast {len(frames)} frames {size[0]}x{size[1]} ({preset['name']}) · "
          f"{info.get('mean_seconds_per_frame')} s/frame -> {os.path.join(a.out, 'beauty.mp4')}")
    return 0


# ------------------------------------------------------------------ bench
def cmd_bench(a, bl):
    spec_path, shot, scene = _source(a, bl)
    names = [x.strip() for x in a.presets.split(",") if x.strip()]
    if not names:
        raise bl.Refused("--presets: at least one preset")
    if a.reference in names:
        names.remove(a.reference)
    data = None
    if getattr(a, "presets_file", None):
        try:
            data = rp.load(a.presets_file)
        except (OSError, ValueError) as e:
            raise bl.Refused(f"--presets-file {a.presets_file}: cannot read ({e})")
    if spec_path and getattr(a, "subject", "auto") not in (None, "", "auto", "none"):
        raise bl.Refused("--subject: the subject mask of bench needs --scene FILE.blend (shot3d.json: not yet)")
    presets = {}
    for nm in [a.reference] + names:
        try:
            presets[nm] = rp.get(nm, data)
        except rp.PresetError as e:
            raise bl.Refused(str(e))
    if spec_path:
        W, H, fps, n = bl.spec.timeline(shot, False)
        first, last, size = 1, n, (W, H)
        source = os.path.abspath(spec_path)
    else:
        path, cam = bl.scene_arg(scene)
        source = path
        if a.dry_run:
            first, last, fps, size = 1, 48, 24, (1920, 1080)
        else:
            first, last, fps, size = scene_frames(bl, a, path, cam)
    spread, run = fr.bench_frames(first, last, a.spread, a.run, a.run_at)
    frames = sorted(set(spread) | set(run))
    total = last - first + 1
    bl.check_out_dir(a.out)
    plan = f"bench {len(presets)} presets ({', '.join(presets)}) on {len(frames)} frames of {total} " \
           f"({len(spread)} spread + {len(run)} consecutive from {run[0] if run else '-'})"
    if a.dry_run:
        print(plan)
        blender = bl.blender_or_fail(True)
        for nm, p in presets.items():
            print(" ".join(bl.command(blender, spec_path, os.path.join(a.out, nm),
                                      _bench_extra(a, bl, p, frames, spec_path), scene=scene)))
        return 0
    bm = _metrics(bl)
    hook = bl.review_hook(a)
    with bl.claim_out(a.out):
        res = bl.with_review(hook, plan, lambda: _bench_run(a, bl, bm, presets, frames, spread, run, total, size,
                                                           spec_path, scene, source, hook))
    print(res["report"])
    return 0


def _bench_extra(a, bl, preset, frames, spec_path):
    extra = ["--frames", ",".join(map(str, frames)), "--preset", preset["name"]]
    if getattr(a, "presets_file", None):
        extra += ["--presets-file", os.path.abspath(a.presets_file)]
    subject = getattr(a, "subject", "auto")
    if not spec_path and preset["name"] == a.reference and subject not in (None, "", "none"):
        extra += ["--subject-mask", subject]           # #164: mask of the subject on the reference frames
    if spec_path:
        extra += ["--passes", "none"]
        eng = preset["engine"] if preset["engine"] in bl.spec.ENGINES else None
        if eng:
            extra += ["--engine", eng]
    elif getattr(a, "camera_path", None):
        extra += ["--camera-path", os.path.abspath(a.camera_path)]
    if a.lod_mode:
        extra += ["--lod-mode", a.lod_mode]
    return extra


def _bench_run(a, bl, bm, presets, frames, spread, run, total, size, spec_path, scene, source, hook):
    out = os.path.abspath(a.out)
    blender = bl.blender_or_fail(False)
    rows = {}
    with bl.gpu_turn(a, hook):
        for k, (nm, p) in enumerate(presets.items()):
            d = os.path.join(out, nm)
            os.makedirs(d, exist_ok=True)
            cmd = bl.command(blender, spec_path, d, _bench_extra(a, bl, p, frames, spec_path), scene=scene)
            if hook:
                hook.update(k / len(presets), f"bench {nm} ({k + 1}/{len(presets)})", force=True)
            with fr.VramPoller(query=VRAM_QUERY) as vp:
                rc, _, tail = bl.run_blender(cmd, a.timeout)
            if rc != 0:
                raise bl.Failed(f"Blender exited with {rc} (preset {nm}):\n" + "\n".join(tail[-15:]))
            with open(os.path.join(d, "render.json"), encoding="utf-8") as f:
                info = bl.check_device(json.load(f), f"bench {nm}")   # #115: Cycles on the GPU only
            times = dict(zip(frames, info.get("seconds_per_frame") or []))
            spf = fr.steady([times[f] for f in frames if f in times])
            rows[nm] = {"seconds_per_frame": spf, "minutes": fr.project_minutes(spf, total) if spf else None,
                        "first_frame_s": (info.get("seconds_per_frame") or [None])[0], "vram_peak_mib": vp.peak,
                        "engine": info.get("engine"), "size": info.get("size"), "dir": nm}
    ref = a.reference
    png = lambda nm, f: os.path.join(out, nm, "beauty", f"{f:04d}.png")
    mpath = lambda f: os.path.join(out, ref, "mask", f"{f:04d}.png")
    have_mask = all(os.path.isfile(mpath(f)) for f in frames)        # #164: the reference rendered a subject mask
    masks = {f: bm.load_mask(mpath(f)) for f in frames} if have_mask else {}
    if have_mask and not any(m.any() for m in masks.values()):
        masks, have_mask = {}, False                                   # subject never on screen: no subject gate
    ref_flicker = (bm.flicker([bm.load_gray(png(ref, f)) for f in run], masks=[masks[f] for f in run] if masks else None)
                   if len(run) > 1 else None)
    rows[ref]["flicker"] = ref_flicker
    for nm in presets:
        if nm == ref:
            rows[nm]["ssim"] = 1.0
            rows[nm]["flicker_ratio"] = 1.0
            if have_mask:
                rows[nm]["subject_ssim"], rows[nm]["subject_flicker_ratio"] = 1.0, 1.0
            continue
        s, sub = [], []
        for f in spread:
            x, r = bm.load_gray(png(nm, f)), bm.load_gray(png(ref, f))
            s.append(bm.ssim(x, r))
            v = bm.ssim(x, r, mask=masks[f]) if have_mask else None
            if v is not None:
                sub.append(v)
        rows[nm]["ssim"] = round(sum(s) / len(s), 4) if s else None
        fl = (bm.flicker([bm.load_gray(png(nm, f)) for f in run], masks=[masks[f] for f in run] if masks else None)
              if len(run) > 1 else None)
        rows[nm]["flicker"] = fl
        rows[nm]["flicker_ratio"] = (round(fl["tex"] / ref_flicker["tex"], 3)
                                     if fl and ref_flicker and fl.get("tex") and ref_flicker.get("tex") else None)
        if have_mask:
            rows[nm]["subject_ssim"] = round(sum(sub) / len(sub), 4) if sub else None
            rows[nm]["subject_ssim_min"] = round(min(sub), 4) if sub else None
            rows[nm]["subject_flicker_ratio"] = (round(fl["subject"] / ref_flicker["subject"], 3)
                                                 if fl and ref_flicker and fl.get("subject") and ref_flicker.get("subject")
                                                 else None)
    cand = {nm: r for nm, r in rows.items() if nm != ref}
    picked, verdict, closest = fr.pick(cand, a.ssim_min, a.flicker_max, a.budget_min,
                                       subject_ssim_min=a.subject_ssim_min, subject_flicker_max=a.subject_flicker_max)
    mid = spread[len(spread) // 2]
    sheet = bm.contact_sheet([(f"{nm} · {rows[nm]['seconds_per_frame']} s/f · SSIM {rows[nm].get('ssim')}",
                               png(nm, mid)) for nm in presets], os.path.join(out, "sheet.png"),
                             title=f"bench frame {mid}")
    data = {"tool": "tools/blender/blender.py bench", "date": fr.stamp(), "source": source,
            "kind": "shot3d" if spec_path else "blend", "frames": {"spread": spread, "run": run, "total": total},
            "size": list(size), "reference": ref, "presets": rows,
            "rule": {"ssim_min": a.ssim_min, "flicker_max": a.flicker_max, "budget_min": a.budget_min,
                     "subject_ssim_min": a.subject_ssim_min if have_mask else None,
                     "subject_flicker_max": a.subject_flicker_max if have_mask else None,
                     "pick": "fastest preset that passes"},
            "subject": {"mask": have_mask, "arg": a.subject,
                        "share": (ref_flicker or {}).get("subject_share") if have_mask else None},
            "presets_file": os.path.abspath(a.presets_file) if a.presets_file else None,
            "verdict": verdict, "passed": [nm for nm, v in verdict.items() if v["pass"]], "picked": picked,
            "closest": closest}
    bl.write_json(os.path.join(out, "bench.json"), data)
    lines = [f"bench {os.path.basename(source)}: {len(spread)} spread + {len(run)} consecutive frames of {total}"]
    for nm, r in rows.items():
        v = verdict.get(nm)
        lines.append(f"  {nm:<18} {r['seconds_per_frame']} s/frame -> {r['minutes']} min · SSIM {r.get('ssim')} · "
                     f"flicker {r.get('flicker_ratio')}x"
                     + (f" · subject SSIM {r.get('subject_ssim')} flicker {r.get('subject_flicker_ratio')}x"
                        if have_mask else "") + f" · VRAM {r.get('vram_peak_mib')} MiB"
                     + ("" if v is None else (" · PASS" if v["pass"] else " · fail: " + "; ".join(v["why"]))))
    lines.append(f"picked: {picked} -> blender.py render ... --preset {picked}" if picked else
                 f"no preset passes (closest: {closest}); keep --preset {ref} or loosen --budget-min")
    report = "\n".join(lines)
    with open(os.path.join(out, "bench.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(report + "\n")
    renders = [{"label": f"bench {os.path.basename(source)}", "image": sheet, "engine": "blender"}] if sheet else []
    return {"report": report, "data": data}, renders


VRAM_QUERY = None       # tests: a function -> MiB; None = nvidia-smi
BENCH_PRESETS = "cycles-fast,cycles-fast2,eevee-fast"


# ------------------------------------------------------------------ flicker, lod-check, lod-fix
def cmd_flicker(a, bl):
    bm = _metrics(bl)
    if a.json and os.path.exists(a.json):
        raise bl.Refused(f"{a.json} exists (nothing is overwritten; use a new name, e.g. _v02)")
    if os.path.isdir(a.src):
        files = bm.frame_files(a.src, a.start, a.count + 1 if a.count else None)
        frames = [bm.load_gray(f) for f in files]
    elif a.src.lower().endswith(".mp4") and os.path.isfile(a.src):
        ff = bl.ffmpeg_path()
        if not ff:
            raise bl.Refused("flicker on an mp4 needs ffmpeg (or give the PNG folder)")
        frames = bm.frames_from_mp4(ff, a.src, a.start, (a.count or 24) + 1)
    else:
        raise bl.Refused(f"{a.src}: a folder of PNG frames or an .mp4")
    if len(frames) < 2:
        raise bl.Refused(f"{a.src}: fewer than 2 frames")
    r = bm.flicker(frames)
    print(f"flicker {os.path.basename(os.path.normpath(a.src))}: {r['pairs']} pairs · textured residual {r['tex']} "
          f"(p95 {r['p95']}) · smooth {r['smooth']} · index {r['ratio']} · textured blocks "
          f"{round(100 * r['textured_share'])} %")
    if a.json:
        bl.write_json(a.json, dict(r, src=os.path.abspath(a.src), start=a.start, tool="tools/blender/blender.py flicker"))
    return 0


def _blend_assets(shot, spec_path, bl):
    base = os.path.dirname(os.path.abspath(spec_path))
    out = []
    for x in shot["assets"]:
        src = x["src"]
        if src.startswith(("preset:", "prim:")):
            continue
        p = bl.spec.blend_src(src)[0]
        if p.lower().endswith(".blend"):
            p = p if os.path.isabs(p) else os.path.join(base, p)
            out.append(os.path.abspath(p))
    return list(dict.fromkeys(out))


def cmd_lod_check(a, bl):
    spec_path, shot, scene = _source(a, bl)
    try:
        frames = [int(x) for x in a.frames.split(",") if x.strip()]
    except ValueError:
        raise bl.Refused("--frames: A,A+1,B,B+1 (frame numbers)")
    if len(frames) < 2:
        raise bl.Refused("--frames: at least two consecutive frames (A,A+1)")
    if a.json and os.path.exists(a.json):
        raise bl.Refused(f"{a.json} exists (nothing is overwritten)")
    args = ["--frames", ",".join(map(str, frames)), "--lod-mode", a.lod_mode]
    if spec_path:
        targets = [(p, None) for p in _blend_assets(shot, spec_path, bl)]
        args += ["--camera-path", os.path.abspath(spec_path)]
        if not targets:
            print(f"lod-check: {spec_path} has no .blend asset (nothing to check)")
            return 0
    else:
        targets = [bl.scene_arg(scene)]
        if getattr(a, "camera_path", None):
            args += ["--camera-path", os.path.abspath(a.camera_path)]
    results, bad = [], False
    for path, cam in targets:
        r = scenetool(bl, a, path, "lod-check", args, cam)
        results.append(r)
        print(f"lod-check {os.path.basename(path)} ({a.lod_mode}): {r['pairs']} pair(s), {r['swaps']} LOD swap(s), "
              f"{r['random_id_changed']} random_id change(s) at the same LOD, {r['missing']} missing")
        bad = bad or bool(r["swaps"] or r["random_id_changed"])
    if a.json:
        bl.write_json(a.json, {"tool": "tools/blender/blender.py lod-check", "results": results})
    if bad and a.lod_mode == "path":
        print("lod-check: path mode still swaps LOD or changes random ids (run blender.py lod-fix)", file=sys.stderr)
        return 1
    if bad:
        print("lod-check: per-frame LOD swaps (camera mode): render with --lod-mode path or lod-fix the file")
    return 0


def cmd_lod_fix(a, bl):
    if not a.src.lower().endswith(".blend") or not os.path.isfile(a.src):
        raise bl.Refused(f"{a.src}: not an existing .blend file")
    if not a.out.lower().endswith(".blend"):
        raise bl.Refused("--out must be a new .blend file")
    if os.path.exists(a.out):
        raise bl.Refused(f"{a.out} exists (nothing is overwritten; use a new name, e.g. _v02)")
    if os.path.normcase(os.path.abspath(a.out)) == os.path.normcase(os.path.abspath(a.src)):
        raise bl.Refused("--out must differ from the input .blend")
    side = os.path.splitext(a.out)[0] + ".lodfix.json"
    if os.path.exists(side):
        raise bl.Refused(f"{side} exists")
    args = ["--out", os.path.abspath(a.out), "--seed", str(a.seed), "--name", a.name]
    if a.camera_path:
        try:
            lodpath.load_path(a.camera_path, bl.spec)
        except lodpath.PathError as e:
            raise bl.Refused(str(e))
        args += ["--camera-path", os.path.abspath(a.camera_path)]
    if a.dry_run:
        print(f"lod-fix {a.src} -> {a.out} (scenetools.py --task lod-fix {' '.join(args)})")
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    r = scenetool(bl, a, os.path.abspath(a.src), "lod-fix", args)
    if not os.path.isfile(a.out):
        raise bl.Failed("Blender finished without the new .blend")
    bl.write_json(side, dict(r, tool="tools/blender/blender.py lod-fix", src=os.path.abspath(a.src)))
    lod = r.get("lod") or {}
    print(f"lod-fix -> {a.out}: path LOD on {len(lod.get('hosts') or [])} host(s) ({lod.get('applied', 'none')}), "
          f"{a.name} on {sum((r.get('stable_random') or {}).values())} instancer(s), "
          f"{sum((r.get('materials') or {}).values())} Object Info > Random link(s) -> Instancer attribute"
          + ("".join(f"\n  note: {s}" for s in r.get("skipped") or [])) + f" ({side})")
    return 0


# ------------------------------------------------------------------ check --deep / --scene
def deep_check(a, shot, bl):
    """scenetools inspect on the shot's .blend assets (--deep) or on --scene: WARNING / INFO lines; 1 on warnings
    with --strict, 2 when Blender failed, else 0."""
    targets = []
    if getattr(a, "scene", None):
        targets.append(bl.scene_arg(a.scene))
    if shot is not None and getattr(a, "deep", False):
        targets += [(p, None) for p in _blend_assets(shot, a.spec, bl) if os.path.isfile(p)]
    if not targets:
        return 0
    warns = 0
    for path, cam in dict.fromkeys(targets):
        try:
            r = scenetool(bl, a, path, "inspect", [], cam)
        except (bl.Failed, bl.Refused) as e:
            print(f"ERROR: inspect {os.path.basename(path)}: {e}", file=sys.stderr)
            return 2
        for w in r.get("warnings") or []:
            print(f"WARNING: {os.path.basename(path)}: {w}")
        for i in r.get("info") or []:
            print(f"INFO: {os.path.basename(path)}: {i}")
        warns += len(r.get("warnings") or [])
        print(f"inspect {os.path.basename(path)}: {len(r.get('hosts') or [])} geometry-nodes host(s), "
              f"{len(r.get('mist') or [])} mist volume(s), {len(r.get('warnings') or [])} warning(s)")
    return 1 if (warns and getattr(a, "strict", False)) else 0


# ------------------------------------------------------------------ gui (Blender MCP)
def port_open(port, host="127.0.0.1", timeout=0.5):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def gui_command(blender, a):
    args = []
    if a.frame is not None:
        args += ["--frame", str(a.frame)]
    if a.camera_view:
        args.append("--camera-view")
    if a.hide_mist:
        args.append("--hide-mist")
    return [blender, "--online-mode", os.path.abspath(a.src), "--python", GUI_START, "--"] + args


def _popen_detached(cmd, cwd, env):
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "cwd": cwd,
          "env": env}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x8) | \
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


POPEN = _popen_detached          # tests replace it
PORT_OPEN = port_open


def cmd_gui(a, bl):
    if not a.src.lower().endswith(".blend") or not os.path.isfile(a.src):
        raise bl.Refused(f"{a.src}: not an existing .blend file")
    if PORT_OPEN(a.port) and not a.allow_second:
        raise bl.Refused(f"127.0.0.1:{a.port} is already listening (another Blender GUI with the MCP add-on?); "
                         "use that one, close it, or --allow-second (the second GUI gets no MCP bridge)")
    blender = bl.blender_or_fail(a.dry_run)
    cmd = gui_command(blender, a)
    if a.dry_run:
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return 0
    env = dict(os.environ, BLENDER_MCP_PORT=str(a.port)) if a.port != MCP_PORT else dict(os.environ)
    proc = POPEN(cmd, os.path.dirname(os.path.abspath(a.src)), env)
    print(f"blender: GUI started (pid {proc.pid}) with --online-mode: {os.path.basename(a.src)}", flush=True)
    if a.no_wait:
        return 0
    deadline = time.monotonic() + a.wait
    while time.monotonic() < deadline:
        if PORT_OPEN(a.port):
            print(f"blender-mcp: listening on 127.0.0.1:{a.port} (pid {proc.pid})")
            return 0
        if proc.poll() is not None:
            raise bl.Failed(f"Blender exited with {proc.returncode} before the MCP add-on listened")
        time.sleep(0.5)
    print(f"blender-mcp: not listening after {a.wait:g} s: add-on enabled? (docs/RUNBOOK.md: Blender MCP không nghe "
          f"9876); Blender keeps running (pid {proc.pid})", file=sys.stderr)
    return 1


def cmd_mcp_status(a, bl):
    ms = _load("mcp_setup")
    st = ms.status(port=a.port)
    if a.json:
        print(json.dumps(st, indent=2))
    else:
        for line in ms.lines(st):
            print(line)
    return st["code"]


def cmd_mcp_patch(a, bl):
    ms = _load("mcp_setup")
    return ms.patch_cli(yes=a.yes, out=print)


# ------------------------------------------------------------------ parsers
def add_parsers(sp, common, review_arg, bl):
    def source(q):
        q.add_argument("spec", nargs="?", help="shot3d.json (or --scene)")
        q.add_argument("--scene", default=None, metavar="FILE.blend[#Camera]", help="an existing .blend instead of a spec")
        q.add_argument("--camera-path", default=None, metavar="PATH.json",
                       help="--scene: key the camera from a path json (keyframes/points/samples or a shot3d.json)")
        q.add_argument("--lod-mode", choices=LOD_MODES, default=None, help="camera-distance LOD (default auto)")

    q = sp.add_parser("playblast", help="motion review in minutes (Workbench or EEVEE, 960x540) instead of a Cycles animatic")
    source(q)
    q.add_argument("--out", required=True)
    q.add_argument("--eevee", action="store_true", help="preset playblast-eevee (light + volumes) instead of Workbench")
    q.add_argument("--size", default=PLAYBLAST_SIZE, help=f"WxH (default {PLAYBLAST_SIZE})")
    q.add_argument("--frames", default=None, help="A:B or A,B,C")
    q.add_argument("--dry-run", action="store_true")
    q.add_argument("--timeout", type=float, default=None)
    review_arg(q)
    q = sp.add_parser("bench", help="once per new scene: time + SSIM + flicker of render presets, pick the fastest that passes")
    source(q)
    q.add_argument("--out", required=True)
    q.add_argument("--presets", default=BENCH_PRESETS, help=f"candidates (comma list, default {BENCH_PRESETS})")
    q.add_argument("--reference", default="final", help="the reference preset (default final)")
    q.add_argument("--spread", type=int, default=24, help="frames spread over the shot (default 24)")
    q.add_argument("--run", type=int, default=4, help="consecutive frames for the flicker index (default 4)")
    q.add_argument("--run-at", type=int, default=None, help="first of the consecutive frames (default: the middle)")
    q.add_argument("--budget-min", type=float, default=50.0, help="projected minutes for the whole shot (default 50)")
    q.add_argument("--ssim-min", type=float, default=0.85, help="SSIM vs the reference (default 0.85)")
    q.add_argument("--flicker-max", type=float, default=1.35, help="flicker vs the reference's (default 1.35x)")
    q.add_argument("--subject", default="auto", metavar="auto|none|NAME,NAME",
                   help="--scene: objects/collections of the subject, masked on the reference (#164); auto = "
                        "collection film_subject / bench_creature or objects with film_subject (default)")
    q.add_argument("--subject-ssim-min", type=float, default=fr.SUBJECT_SSIM_MIN,
                   help=f"SSIM inside the subject mask (default {fr.SUBJECT_SSIM_MIN})")
    q.add_argument("--subject-flicker-max", type=float, default=fr.SUBJECT_FLICKER_MAX,
                   help=f"flicker of the subject blocks vs the reference's (default {fr.SUBJECT_FLICKER_MAX}x)")
    q.add_argument("--presets-file", default=None, metavar="F.json",
                   help="candidates from another render_presets.json (ablations; render.json profile_file)")
    q.add_argument("--dry-run", action="store_true")
    q.add_argument("--timeout", type=float, default=None)
    review_arg(q)
    q = sp.add_parser("flicker", help="flicker index of consecutive frames (PNG folder or mp4), CPU")
    q.add_argument("src")
    q.add_argument("--start", type=int, default=0, help="first frame (index in the folder / the mp4)")
    q.add_argument("--count", type=int, default=0, help="pairs to measure (default all; mp4: 24)")
    q.add_argument("--json", default=None, help="write the numbers here (must not exist)")
    q = sp.add_parser("lod-check", help="LOD swaps and random_id changes between consecutive frames (no render)")
    q.add_argument("spec", nargs="?", help="shot3d.json (its .blend assets) or --scene")
    q.add_argument("--scene", default=None, metavar="FILE.blend[#Camera]")
    q.add_argument("--camera-path", default=None, metavar="PATH.json")
    q.add_argument("--frames", required=True, help="A,A+1,B,B+1")
    q.add_argument("--lod-mode", choices=("path", "camera"), default="path", help="check as rendered (default path)")
    q.add_argument("--json", default=None, help="write the result here (must not exist)")
    q.add_argument("--timeout", type=float, default=None)
    q = sp.add_parser("lod-fix", help="one-time scene fix: path LOD + tint_rand + Instancer attribute -> a new .blend")
    q.add_argument("src", help="the .blend to fix (never changed)")
    q.add_argument("--out", required=True, help="the new .blend (must not exist)")
    q.add_argument("--camera-path", default=None, metavar="PATH.json", help="default: the file's animated camera")
    q.add_argument("--seed", type=int, default=0)
    q.add_argument("--name", default="tint_rand", help="attribute name (default tint_rand)")
    q.add_argument("--dry-run", action="store_true")
    q.add_argument("--timeout", type=float, default=None)
    q = sp.add_parser("gui", help="open a .blend in the Blender GUI with --online-mode (Blender MCP add-on), wait for its port")
    q.add_argument("src")
    q.add_argument("--frame", type=int, default=None)
    q.add_argument("--camera-view", action="store_true", help="every 3D view in the camera view")
    q.add_argument("--hide-mist", action="store_true", help="hide mist volumes in the viewport (renders keep them)")
    q.add_argument("--port", type=int, default=MCP_PORT, help=f"MCP add-on port (default {MCP_PORT})")
    q.add_argument("--wait", type=float, default=60.0, help="seconds to wait for the port (default 60)")
    q.add_argument("--no-wait", action="store_true")
    q.add_argument("--allow-second", action="store_true", help="start even when the port is taken")
    q.add_argument("--dry-run", action="store_true")
    q = sp.add_parser("mcp-status", help="blender-mcp installed? Windows stdin patch? add-on? port listening?")
    q.add_argument("--port", type=int, default=MCP_PORT)
    q.add_argument("--json", action="store_true", help="print the status as JSON")
    q = sp.add_parser("mcp-patch", help="plan (or with --yes apply) the stdin=DEVNULL patch of blender-mcp's *_for_cli tools")
    q.add_argument("--yes", action="store_true", help="write the patch (keeps a .orig copy)")

    def wrap(fn):
        return lambda a: fn(a, bl)
    return {"playblast": wrap(cmd_playblast), "bench": wrap(cmd_bench), "flicker": wrap(cmd_flicker),
            "lod-check": wrap(cmd_lod_check), "lod-fix": wrap(cmd_lod_fix), "gui": wrap(cmd_gui),
            "mcp-status": wrap(cmd_mcp_status), "mcp-patch": wrap(cmd_mcp_patch)}
