"""Inside Blender (CPU, no GPU lock, no render engine): the video side of tools/jobs/jobs.py when ffmpeg is missing.

  blender -b --factory-startup [F.blend] --python-exit-code 1 -P tools/jobs/bpy_video.py -- <task> --result R.json ...
    info                                   frame range, fps and output size of the opened .blend
    encode --frames-dir D --first A --last B --fps F --out M.mp4 [--scale WxH]
                                           PNG D/AAAA.png..BBBB.png -> H.264 mp4 (Blender's own FFmpeg, VSE)
    probe --in M.mp4 [--tmp DIR]          decode EVERY frame of the movie at low size (VSE render, RGBA PNG): a frame
                                           that does not decode renders transparent and is not counted; mean luma
    concat --in A.mp4 B.mp4 ... --fps F --out M.mp4
                                           movie strips end to end -> one H.264 mp4 (re-encoded: Blender cannot
                                           stream-copy; ffmpeg's concat demuxer does, jobs.py prefers it)
Every task writes its result as json to --result (never prints a path or a command line elsewhere)."""
import argparse
import json
import os
import shutil
import sys

import bpy


def parse(argv):
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    p = argparse.ArgumentParser(prog="bpy_video.py")
    p.add_argument("task", choices=("info", "encode", "probe", "concat"))
    p.add_argument("--result", required=True)
    p.add_argument("--frames-dir")
    p.add_argument("--first", type=int)
    p.add_argument("--last", type=int)
    p.add_argument("--fps", type=float, default=24.0)
    p.add_argument("--out")
    p.add_argument("--scale", default=None)
    p.add_argument("--in", dest="inputs", nargs="+", default=[])
    p.add_argument("--tmp", default=None)
    return p.parse_args(argv)


def video_scene(name, size, fps):
    sc = bpy.data.scenes.new(name)
    sc.render.resolution_x, sc.render.resolution_y = size
    sc.render.resolution_percentage = 100
    fps_i = int(round(fps))
    sc.render.fps, sc.render.fps_base = fps_i, fps_i / fps if fps else 1.0
    sc.view_settings.view_transform = "Standard"          # the PNGs are display-referred already: pass through
    sc.view_settings.look = "None"
    sc.render.use_sequencer = True
    sc.render.use_compositing = False
    for attr in dir(sc.render):
        if attr.startswith("use_stamp"):
            try:
                setattr(sc.render, attr, False)
            except (AttributeError, TypeError):
                pass
    return sc, sc.sequence_editor_create()


def h264(sc, path):
    im = sc.render.image_settings
    im.media_type = "VIDEO"
    im.file_format = "FFMPEG"
    ff = sc.render.ffmpeg
    ff.format = "MPEG4"
    ff.codec = "H264"
    ff.constant_rate_factor = "HIGH"
    ff.ffmpeg_preset = "GOOD"
    ff.audio_codec = "NONE"
    sc.render.filepath = path


def render_movie(sc, path):
    bpy.ops.render.render(animation=True, scene=sc.name)
    if not os.path.isfile(path):                         # Blender may append the frame range to the name
        d, stem = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
        cand = sorted(f for f in os.listdir(d) if f.startswith(stem) and f.endswith(".mp4"))
        if cand:
            os.replace(os.path.join(d, cand[0]), path)
    return os.path.isfile(path)


def size_arg(text):
    w, h = (int(x) for x in text.lower().split("x"))
    return w // 2 * 2, h // 2 * 2


def task_info(a):
    sc = bpy.context.scene
    pct = sc.render.resolution_percentage / 100.0
    return {"task": "info", "file": bpy.data.filepath, "frame_start": sc.frame_start, "frame_end": sc.frame_end,
            "fps": sc.render.fps / (sc.render.fps_base or 1.0),
            "size": [int(sc.render.resolution_x * pct) // 2 * 2, int(sc.render.resolution_y * pct) // 2 * 2],
            "engine": sc.render.engine, "camera": sc.camera.name if sc.camera else None}


def task_encode(a):
    names = [f"{f:04d}.png" for f in range(a.first, a.last + 1)]
    first = bpy.data.images.load(os.path.join(a.frames_dir, names[0]))
    src = tuple(first.size)
    bpy.data.images.remove(first)
    size = size_arg(a.scale) if a.scale else (src[0] // 2 * 2, src[1] // 2 * 2)
    sc, se = video_scene("jobs_encode", size, a.fps)
    strip = se.strips.new_image("frames", os.path.join(a.frames_dir, names[0]), 1, 1)
    for n in names[1:]:
        strip.elements.append(n)
    fit(strip, src, size)
    sc.frame_start, sc.frame_end = 1, len(names)
    h264(sc, os.path.abspath(a.out))
    ok = render_movie(sc, os.path.abspath(a.out))
    return {"task": "encode", "ok": ok, "frames": len(names), "source_size": list(src), "size": list(size),
            "encoder": "blender", "codec": "H264", "quality": "HIGH"}


def fit(strip, src, size):
    """Scale a strip of src pixels to fill size (the strips are created with the ORIGINAL fit)."""
    if src[0] and src[1] and tuple(src) != tuple(size):
        strip.transform.scale_x = size[0] / src[0]
        strip.transform.scale_y = size[1] / src[1]


def movie_strips(se, paths, fps):
    strips, at = [], 1
    for i, p in enumerate(paths):
        s = se.strips.new_movie(f"m{i:03d}", os.path.abspath(p), 1 + (i % 2), at)
        strips.append(s)
        at += s.frame_final_duration
    return strips, at - 1


def task_probe(a):
    path = os.path.abspath(a.inputs[0])
    sc, se = video_scene("jobs_probe", (16, 16), a.fps)
    strips, n = movie_strips(se, [path], a.fps)
    el = strips[0].elements[0] if len(strips[0].elements) else None
    w, h = (el.orig_width, el.orig_height) if el else (0, 0)
    tw = 160
    th = max(2, int(round(tw * h / w)) // 2 * 2) if w and h else 90
    sc.render.resolution_x, sc.render.resolution_y = tw, th
    fit(strips[0], (w, h), (tw, th))
    sc.frame_start, sc.frame_end = 1, max(1, n)
    tmp = a.tmp or os.path.join(os.path.dirname(os.path.abspath(a.result)), "probe_tmp")
    os.makedirs(tmp, exist_ok=True)
    im = sc.render.image_settings
    im.media_type, im.file_format, im.color_mode, im.color_depth = "IMAGE", "PNG", "RGBA", "8"
    sc.render.film_transparent = True
    sc.render.filepath = os.path.join(tmp, "p_")
    decoded, luma = 0, []
    if n:
        bpy.ops.render.render(animation=True, scene=sc.name)
    for f in range(1, n + 1):
        fp = os.path.join(tmp, f"p_{f:04d}.png")
        if not os.path.isfile(fp):
            luma.append(None)
            continue
        img = bpy.data.images.load(fp)
        px = list(img.pixels[:])
        bpy.data.images.remove(img)
        alpha = px[3::4]
        if not alpha or max(alpha) <= 0.0:
            luma.append(None)
            continue
        decoded += 1
        r, g, b = sum(px[0::4]), sum(px[1::4]), sum(px[2::4])
        luma.append(round(255.0 * (0.299 * r + 0.587 * g + 0.114 * b) / len(alpha), 3))
    shutil.rmtree(tmp, ignore_errors=True)
    return {"task": "probe", "file": path, "duration": n, "decoded": decoded, "size": [w, h], "luma": luma,
            "decoder": "blender"}


def task_concat(a):
    sc, se = video_scene("jobs_concat", (16, 16), a.fps)
    strips, n = movie_strips(se, a.inputs, a.fps)
    el = strips[0].elements[0]
    sc.render.resolution_x, sc.render.resolution_y = el.orig_width // 2 * 2, el.orig_height // 2 * 2
    sc.frame_start, sc.frame_end = 1, n
    h264(sc, os.path.abspath(a.out))
    ok = render_movie(sc, os.path.abspath(a.out))
    return {"task": "concat", "ok": ok, "frames": n, "durations": [s.frame_final_duration for s in strips],
            "encoder": "blender"}


def main():
    a = parse(sys.argv)
    fn = {"info": task_info, "encode": task_encode, "probe": task_probe, "concat": task_concat}[a.task]
    res = fn(a)
    with open(a.result, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2)
    print(f"film-jobs: {a.task} done", flush=True)


if __name__ == "__main__":
    main()
