"""Frozen render presets (issue #108): tools/blender/render_presets.json, read by blender.py (CPU side, stdlib) and by
scene.py / blendscene.py inside Blender (apply()). A preset is never changed per shot: `blender.py bench` picks one per
scene, `render --preset NAME` uses it as is.

  load() -> the json · validate(data) -> errors · names() · get(name) -> merged preset (`base` resolved)
  render_size(preset, (W, H)) -> (w, h) · needs_upscale(preset, spec, render) · apply(scene, preset, say) -> skipped
  profile(preset) -> {"profile", "profile_sha256"} for render.json (#130) · device_env(preset) -> env for gpudevice
  workbench_exposure(bpy, scene, preset, probe_png) -> render.json `workbench_view` (#187: `auto_exposure`)

Every preset names its GPU `device` (#130: "optix" | "cuda"; there is no CPU value, and gpudevice.py refuses the CPU
anyway; FILM_BLENDER_DEVICE, when set, still wins for a diagnosis run and render.json records what was used) and its
`outputs` ({"beauty": "png8" | "png16"}; "exr16"/"exr32" are reserved for the EXR opt-in, refused until implemented).
`measured` holds the numbers of `blender.py bench` on the lab's bench-v2 scene (docs/knowledge/bench-v2.md):
{date, machine, scene, "M": {...}, "L": {...}}; the 2026-11-30 flycam numbers stay under `measured_v1_flycam`.
`profile_sha256` hashes the merged preset without note/measured: same hash = same render settings.

Only whitelisted attributes are set (CYCLES_KEYS, EEVEE_KEYS, WORKBENCH_KEYS, RENDER_KEYS); apply() returns the ones this
Blender lacks (render.json `preset_skipped`), never drops them silently.
"""
import hashlib
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "render_presets.json")
VERSION = 1

ENGINES = ("cycles", "eevee", "workbench")
BLENDER_ENGINE = {"cycles": "CYCLES", "eevee": "BLENDER_EEVEE", "workbench": "BLENDER_WORKBENCH"}
UPSCALES = ("lanczos-unsharp",)
DENOISE = ("oidn", "off", "keep")
DEVICES = ("optix", "cuda")                 # GPU only (#115, #130): no "cpu"
OUTPUT_FORMATS = ("png8", "png16")
OUTPUT_RESERVED = ("exr16", "exr32")        # EXR opt-in: later (spec V2 2.1), refused until implemented
MIST = ("keep", "cheap", "final", "compositor", "hide")
# key -> python type(s) the value must have (bool is checked before int: True is an int in Python)
CYCLES_KEYS = {"max_bounces": int, "diffuse_bounces": int, "glossy_bounces": int, "transmission_bounces": int,
               "volume_bounces": int, "transparent_max_bounces": int, "use_light_tree": bool,
               "auto_scrambling_distance": bool, "volume_step_rate": float, "volume_max_steps": int,
               "use_fast_gi": bool, "ao_bounces_render": int, "adaptive_min_samples": int,
               "texture_limit_render": str, "filter_width": float, "sample_clamp_indirect": float,
               "denoising_input_passes": str, "denoising_prefilter": str, "denoising_quality": str,
               "denoising_use_gpu": bool, "use_animated_seed": bool, "seed": int, "sample_clamp_direct": float,
               "light_sampling_threshold": float, "min_light_bounces": int, "caustics_reflective": bool,
               "caustics_refractive": bool, "blur_glossy": float}
EEVEE_KEYS = {"taa_render_samples": int, "use_raytracing": bool, "ray_tracing_method": str, "use_fast_gi": bool,
              "fast_gi_method": str, "use_shadows": bool, "shadow_ray_count": int, "shadow_step_count": int,
              "use_volumetric_shadows": bool, "use_volume_custom_range": bool, "volumetric_start": float,
              "volumetric_end": float, "volumetric_samples": int, "volumetric_tile_size": str,
              "motion_blur_steps": int, "ray_tracing_options.resolution_scale": str,
              "ray_tracing_options.use_denoise": bool}
WORKBENCH_KEYS = {"render_aa": str, "shading.light": str, "shading.color_type": str, "shading.show_shadows": bool,
                  "shading.shadow_intensity": float, "shading.show_cavity": bool, "shading.cavity_type": str}
RENDER_KEYS = {"use_simplify": bool, "simplify_subdivision_render": int, "use_compositing": bool,
               "use_sequencer": bool}
SECTIONS = {"cycles": CYCLES_KEYS, "eevee": EEVEE_KEYS, "workbench": WORKBENCH_KEYS, "render": RENDER_KEYS}
FIELDS = {"note", "base", "engine", "device", "outputs", "render_height", "upscale", "samples", "adaptive_threshold",
          "denoise", "png_compression", "motion_blur", "persistent_data", "mist", "requires_bench", "measured",
          "measured_v1_flycam", "auto_exposure", *SECTIONS}
# auto_exposure (Workbench presets, #187): {"target": mean scene-linear luminance aimed at, "max_stops": upper limit}
AUTO_EXPOSURE_KEYS = ("target", "max_stops")
WORKBENCH_SKY = (0.55, 0.62, 0.70)          # display background of a Workbench playblast whose world is still default
REQUIRED = ("engine", "device", "outputs", "render_height", "upscale", "samples", "denoise", "mist", "requires_bench")
# measured_v1_flycam (2026-11-30, flycam2 v07, a deleted scene): flat numbers
MEASURED_KEYS = {"seconds_per_frame", "minutes_per_shot", "frames", "size", "instances", "ssim", "flicker_vs_final",
                 "date"}
# measured (bench-v2): {date, machine, scene, <load>: {numbers}}
BENCH_LOADS = ("S", "M", "L")
BENCH_KEYS = {"seconds_per_frame", "first_frame_s", "minutes_per_shot", "frames", "size", "instances", "ssim",
              "flicker_vs_final", "subject_ssim", "subject_flicker_vs_final", "vram_peak_mib", "passed"}
PROFILE_SKIP = ("note", "measured", "measured_v1_flycam", "name")


class PresetError(ValueError):
    """Unknown preset or a broken render_presets.json."""


def load(path=PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _type_ok(v, kind):
    if kind is bool:
        return isinstance(v, bool)
    if kind is int:
        return isinstance(v, int) and not isinstance(v, bool)
    if kind is float:
        return _num(v)
    return isinstance(v, kind)


def _check_one(name, p, err):
    for k in p:
        if k not in FIELDS:
            err.append(f"presets.{name}: unknown key {k!r}")
    if "engine" in p and p["engine"] is not None and p["engine"] not in ENGINES:
        err.append(f"presets.{name}.engine: {p['engine']!r} is not one of {', '.join(ENGINES)} (or null = keep)")
    rh = p.get("render_height")
    if rh is not None and not (isinstance(rh, int) and not isinstance(rh, bool) and 16 <= rh <= 8192 and rh % 2 == 0):
        err.append(f"presets.{name}.render_height: an even height 16..8192 or null")
    if p.get("upscale") is not None and p["upscale"] not in UPSCALES:
        err.append(f"presets.{name}.upscale: {p['upscale']!r} is not one of {', '.join(UPSCALES)} (or null)")
    s = p.get("samples")
    if s is not None and not (isinstance(s, int) and not isinstance(s, bool) and 1 <= s <= 4096):
        err.append(f"presets.{name}.samples: 1..4096 or null")
    t = p.get("adaptive_threshold")
    if t is not None and not (_num(t) and 0 < t < 1):
        err.append(f"presets.{name}.adaptive_threshold: 0..1 or null")
    if "denoise" in p and p["denoise"] not in DENOISE:
        err.append(f"presets.{name}.denoise: one of {', '.join(DENOISE)}")
    c = p.get("png_compression")
    if c is not None and not (isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= 100):
        err.append(f"presets.{name}.png_compression: 0..100 or null")
    mb = p.get("motion_blur")
    if mb is not None and not (_num(mb) and 0 <= mb <= 2):
        err.append(f"presets.{name}.motion_blur: shutter 0..2 frames (0 = off) or null (keep)")
    pd = p.get("persistent_data")
    if pd is not None and not isinstance(pd, bool):
        err.append(f"presets.{name}.persistent_data: true, false or null")
    if "mist" in p and p["mist"] not in MIST:
        err.append(f"presets.{name}.mist: one of {', '.join(MIST)}")
    if "requires_bench" in p and not isinstance(p["requires_bench"], bool):
        err.append(f"presets.{name}.requires_bench: true or false")
    for sec, keys in SECTIONS.items():
        d = p.get(sec)
        if d is None:
            continue
        if not isinstance(d, dict):
            err.append(f"presets.{name}.{sec}: must be an object")
            continue
        for k, v in d.items():
            if k not in keys:
                err.append(f"presets.{name}.{sec}.{k}: not a whitelisted attribute")
            elif not _type_ok(v, keys[k]):
                err.append(f"presets.{name}.{sec}.{k}: must be {keys[k].__name__}")
    ae = p.get("auto_exposure")
    if ae is not None and not (isinstance(ae, dict) and set(ae) == set(AUTO_EXPOSURE_KEYS) and _num(ae["target"])
                               and 0 < ae["target"] < 1 and _num(ae["max_stops"]) and 0 < ae["max_stops"] <= 6):
        err.append(f"presets.{name}.auto_exposure: null or an object {{target: 0..1, max_stops: 0..6}}")
    if "device" in p and p["device"] not in DEVICES:
        err.append(f"presets.{name}.device: {p['device']!r} is not one of {', '.join(DEVICES)} (GPU only, #115)")
    if "outputs" in p:
        o = p["outputs"]
        if not isinstance(o, dict) or set(o) != {"beauty"}:
            err.append(f"presets.{name}.outputs: an object {{\"beauty\": {' | '.join(OUTPUT_FORMATS)}}}")
        elif o["beauty"] in OUTPUT_RESERVED:
            err.append(f"presets.{name}.outputs.beauty: {o['beauty']} is the EXR opt-in, not implemented yet")
        elif o["beauty"] not in OUTPUT_FORMATS:
            err.append(f"presets.{name}.outputs.beauty: one of {', '.join(OUTPUT_FORMATS)}")
    _check_flat(name, "measured_v1_flycam", p.get("measured_v1_flycam"), err)
    m = p.get("measured")
    if m is None:
        return
    if not isinstance(m, dict):
        err.append(f"presets.{name}.measured: an object or null")
        return
    for k, v in m.items():
        where = f"presets.{name}.measured.{k}"
        if k == "date":
            if not _date_ok(v):
                err.append(f"{where}: YYYY-MM-DD")
        elif k == "machine":
            if not isinstance(v, str) or not v:
                err.append(f"{where}: GPU · Blender · backend")
        elif k == "scene":
            if not (isinstance(v, str) and v.startswith("bench-v2")):
                err.append(f"{where}: numbers come from the lab's bench-v2 scene only (not a project shot)")
        elif k in BENCH_LOADS:
            if not isinstance(v, dict):
                err.append(f"{where}: an object of numbers")
                continue
            for kk, vv in v.items():
                if kk not in BENCH_KEYS:
                    err.append(f"{where}.{kk}: unknown key ({', '.join(sorted(BENCH_KEYS))})")
                elif kk == "size":
                    if not (isinstance(vv, list) and len(vv) == 2 and all(isinstance(x, int) for x in vv)):
                        err.append(f"{where}.size: [w, h]")
                elif kk == "passed":
                    if not isinstance(vv, bool):
                        err.append(f"{where}.passed: true or false")
                elif not _num(vv):
                    err.append(f"{where}.{kk}: must be a number")
        else:
            err.append(f"{where}: unknown key (date, machine, scene, {', '.join(BENCH_LOADS)})")
    if "date" not in m:
        err.append(f"presets.{name}.measured: missing 'date'")


def _date_ok(v):
    return isinstance(v, str) and len(v) == 10 and v[4] == "-" and v[7] == "-"


def _check_flat(name, key, m, err):
    if m is None:
        return
    if not isinstance(m, dict):
        err.append(f"presets.{name}.{key}: an object or null")
        return
    for k, v in m.items():
        if k not in MEASURED_KEYS:
            err.append(f"presets.{name}.{key}.{k}: unknown key (numbers only: {', '.join(sorted(MEASURED_KEYS))})")
        elif k == "date":
            if not _date_ok(v):
                err.append(f"presets.{name}.{key}.date: YYYY-MM-DD")
        elif k == "size":
            if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) for x in v)):
                err.append(f"presets.{name}.{key}.size: [w, h]")
        elif not _num(v):
            err.append(f"presets.{name}.{key}.{k}: must be a number")


def validate(data):
    """Errors of a render_presets.json document ('presets.<name>.<key>: reason'); [] = valid."""
    err = []
    if not isinstance(data, dict):
        return ["(root): must be an object"]
    for k in data:
        if k not in ("version", "note", "presets"):
            err.append(f"(root): unknown key {k!r}")
    if data.get("version") != VERSION:
        err.append(f"version: must be {VERSION}")
    presets = data.get("presets")
    if not isinstance(presets, dict) or not presets:
        return err + ["presets: must be a non-empty object"]
    for name, p in presets.items():
        if not isinstance(p, dict):
            err.append(f"presets.{name}: must be an object")
            continue
        _check_one(name, p, err)
        base = p.get("base")
        if base is not None:
            if base not in presets or base == name:
                err.append(f"presets.{name}.base: {base!r} is not another preset")
            elif isinstance(presets[base], dict) and presets[base].get("base"):
                err.append(f"presets.{name}.base: {base!r} has a base itself (one level only)")
        else:
            for k in REQUIRED:
                if k not in p:
                    err.append(f"presets.{name}: missing {k!r}")
    return err


def _merge(base, over):
    out = json.loads(json.dumps(base))
    for k, v in over.items():
        if k in SECTIONS and isinstance(v, dict):
            out[k] = dict(out.get(k) or {}, **v)
        else:
            out[k] = v
    out.pop("base", None)
    return out


def names(data=None):
    data = data or load()
    return list(data["presets"])


def get(name, data=None):
    """The preset `name` with its `base` merged in (a deep copy); PresetError when unknown or invalid."""
    data = data or load()
    errors = validate(data)
    if errors:
        raise PresetError("render_presets.json: " + "; ".join(errors[:5]))
    presets = data["presets"]
    if name not in presets:
        raise PresetError(f"--preset {name!r} is not one of {', '.join(presets)}")
    p = presets[name]
    out = _merge(presets[p["base"]], p) if p.get("base") else json.loads(json.dumps(p))
    out["name"] = name
    return out


def _even(x):
    return max(2, int(round(x / 2.0)) * 2)


def render_size(preset, spec_size):
    """Frame size Blender renders at: the spec/--size/.blend size, or render_height with the same aspect (even),
    never larger than the spec size."""
    w, h = (int(x) for x in spec_size)
    rh = preset.get("render_height")
    if not rh or rh >= h:
        return w, h
    return _even(w * rh / float(h)), int(rh)


def needs_upscale(preset, spec_size, rsize):
    return bool(preset.get("upscale")) and tuple(rsize) != tuple(int(x) for x in spec_size)


def profile_sha256(preset):
    """sha256 of the merged preset's render settings (note and measured numbers left out): render.json
    `profile_sha256` (#130) - two renders with the same hash used the same settings."""
    canon = {k: v for k, v in preset.items() if k not in PROFILE_SKIP}
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def profile(preset, path=None):
    """render.json fields of a preset run: profile, profile_sha256 (+ profile_file when not the repo's file)."""
    if not preset:
        return {"profile": None, "profile_sha256": None}
    out = {"profile": preset.get("name"), "profile_sha256": profile_sha256(preset)}
    if path and os.path.normcase(os.path.abspath(path)) != os.path.normcase(PATH):
        out["profile_file"] = os.path.abspath(path)
    return out


def device_env(preset, env=None):
    """Environment for gpudevice.use_gpu(): the preset's device when FILM_BLENDER_DEVICE is unset (the variable,
    OPTIX or CUDA, still wins for a diagnosis run; gpudevice refuses anything else)."""
    env = dict(os.environ if env is None else env)
    if preset and preset.get("device") and not (env.get("FILM_BLENDER_DEVICE") or "").strip():
        env["FILM_BLENDER_DEVICE"] = preset["device"].upper()
    return env


def color_depth(preset, default="8"):
    """PNG bit depth of the beauty frames ("8" | "16") from outputs.beauty."""
    fmt = ((preset or {}).get("outputs") or {}).get("beauty")
    return {"png8": "8", "png16": "16"}.get(fmt, default)


# ------------------------------------------------------------------ inside Blender
def _set(root, dotted, value):
    obj = root
    parts = dotted.split(".")
    for p in parts[:-1]:
        obj = getattr(obj, p)
    if not hasattr(obj, parts[-1]):
        raise AttributeError(dotted)
    setattr(obj, parts[-1], value)


def viewport_colors(bpy):
    """Workbench `MATERIAL` colours: a material still on the default viewport grey takes its Principled Base Color
    (or the object's film_color hex) so a playblast is not all grey. -> number of materials changed."""
    n = 0
    for m in bpy.data.materials:
        try:
            if tuple(round(c, 3) for c in m.diffuse_color[:3]) != (0.8, 0.8, 0.8) or not m.node_tree:
                continue
            node = next((x for x in m.node_tree.nodes if x.type == "BSDF_PRINCIPLED"), None)
            if node is None:
                continue
            c = list(node.inputs["Base Color"].default_value)[:3]
            m.diffuse_color = (c[0], c[1], c[2], 1.0)
            n += 1
        except (AttributeError, KeyError, TypeError):
            continue
    return n


def exposure_stops(mean_luminance, target, max_stops):
    """Stops to add so that a frame of mean scene-linear luminance `mean_luminance` reaches `target`: 0..max_stops
    (a frame that is bright enough is never darkened)."""
    import math
    if not mean_luminance or mean_luminance <= 0:
        return 0.0
    return round(min(float(max_stops), max(0.0, math.log2(float(target) / mean_luminance))), 2)


def mean_luminance(rgba):
    """Mean scene-linear luminance (Rec.709) of the opaque pixels of a flat sRGB-encoded RGBA list; None = none."""
    total, n = 0.0, 0
    for i in range(0, len(rgba) - 3, 4):
        if rgba[i + 3] > 0.5:
            lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgba[i:i + 3]]
            total += 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
            n += 1
    return total / n if n else None


def workbench_exposure(bpy, scene, preset, probe_png, say=print):
    """Issue #187: a Workbench playblast of a scene authored for Cycles was nearly black. Workbench shows the
    materials' viewport colours under a studio light of about 1: albedos of 0.01-0.15 that a strong sun and the file's
    view transform (AgX + a contrast look) expose correctly in Cycles stay dark. With `auto_exposure` in the preset:
    view transform Standard without a look, one small probe frame of the current frame (transparent film, so the
    background does not count), exposure = stops that bring its mean scene-linear luminance to `target` (0..max_stops,
    never negative), and a world still on Blender's default grey becomes a light neutral sky. The scene in memory only.
    -> render.json `workbench_view` (None when the preset has no auto_exposure or the engine is not Workbench)."""
    ae = (preset or {}).get("auto_exposure")
    if not ae or scene.render.engine != "BLENDER_WORKBENCH":
        return None
    r, vs, im = scene.render, scene.view_settings, scene.render.image_settings
    was = {"view_transform": vs.view_transform, "look": vs.look, "exposure": round(vs.exposure, 3)}
    vs.view_transform = "Standard"
    try:
        vs.look = "None"
    except TypeError:
        pass
    vs.exposure, vs.gamma = 0.0, 1.0
    keep = (r.resolution_x, r.resolution_y, r.resolution_percentage, r.filepath, r.film_transparent, im.color_mode,
            r.use_compositing)
    h = 90
    r.resolution_x, r.resolution_y, r.resolution_percentage = _even(keep[0] * h / float(max(keep[1], 1))), h, 100
    r.film_transparent, im.color_mode, r.use_compositing, r.filepath = True, "RGBA", False, probe_png
    mean = None
    try:
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(probe_png)
        mean = mean_luminance(list(img.pixels))
        bpy.data.images.remove(img)
    finally:
        (r.resolution_x, r.resolution_y, r.resolution_percentage, r.filepath, r.film_transparent, im.color_mode,
         r.use_compositing) = keep
    stops = exposure_stops(mean, ae["target"], ae["max_stops"])
    vs.exposure = stops
    sky = False
    w = scene.world
    if w is not None and all(abs(c - 0.05) < 1e-3 for c in w.color):       # Blender's default viewport world colour
        w.color = tuple(c / 2.0 ** stops for c in WORKBENCH_SKY)
        sky = True
    info = {"view_transform": "Standard", "look": "None", "exposure": stops, "target": ae["target"],
            "max_stops": ae["max_stops"], "probe_mean_luminance": round(mean, 5) if mean is not None else None,
            "probe_frame": scene.frame_current, "sky_background": sky, "file_view": was}
    say(f"preset {preset.get('name', '?')}: Workbench view Standard, exposure +{stops:g} stops (probe mean luminance "
        f"{info['probe_mean_luminance']}, target {ae['target']}; the file had {was['view_transform']} / {was['look']})")
    return info


def apply(scene, preset, say=print):
    """Set the preset on a Blender scene (engine, samples, denoise, motion blur, PNG compression, persistent data and
    the whitelisted sections). Size and mist are the caller's (render_size, mist.py). -> attributes this Blender lacks."""
    skipped = []

    def put(root, key, value, label):
        try:
            _set(root, key, value)
        except (AttributeError, TypeError, ValueError) as e:
            skipped.append(label)
            say(f"preset {preset.get('name', '?')}: {label} not set ({type(e).__name__})")

    eng = preset.get("engine")
    if eng:
        put(scene.render, "engine", BLENDER_ENGINE[eng], "render.engine")
    engine = {"CYCLES": "cycles", "BLENDER_EEVEE": "eevee", "BLENDER_EEVEE_NEXT": "eevee",
              "BLENDER_WORKBENCH": "workbench"}.get(scene.render.engine, "")
    if preset.get("samples") is not None:
        if engine == "cycles":
            put(scene.cycles, "samples", int(preset["samples"]), "cycles.samples")
        elif engine == "eevee":
            put(scene.eevee, "taa_render_samples", int(preset["samples"]), "eevee.taa_render_samples")
    if engine == "cycles" and preset.get("adaptive_threshold") is not None:
        put(scene.cycles, "use_adaptive_sampling", True, "cycles.use_adaptive_sampling")
        put(scene.cycles, "adaptive_threshold", float(preset["adaptive_threshold"]), "cycles.adaptive_threshold")
    if engine == "cycles" and preset.get("denoise") in ("oidn", "off"):
        put(scene.cycles, "use_denoising", preset["denoise"] == "oidn", "cycles.use_denoising")
        if preset["denoise"] == "oidn":
            put(scene.cycles, "denoiser", "OPENIMAGEDENOISE", "cycles.denoiser")
    mb = preset.get("motion_blur")
    if mb is not None:
        put(scene.render, "use_motion_blur", mb > 0, "render.use_motion_blur")
        if mb > 0:
            put(scene.render, "motion_blur_shutter", float(mb), "render.motion_blur_shutter")
    if preset.get("png_compression") is not None:
        put(scene.render.image_settings, "compression", int(preset["png_compression"]), "image_settings.compression")
    if preset.get("persistent_data") is not None:
        put(scene.render, "use_persistent_data", bool(preset["persistent_data"]), "render.use_persistent_data")
    roots = {"cycles": lambda: scene.cycles, "eevee": lambda: scene.eevee, "workbench": lambda: scene.display,
             "render": lambda: scene.render}
    for sec in SECTIONS:
        for k, v in (preset.get(sec) or {}).items():
            try:
                root = roots[sec]()
            except AttributeError:
                skipped.append(f"{sec}.{k}")
                continue
            put(root, k, v, f"{sec}.{k}")
    if engine == "workbench" and (preset.get("workbench") or {}).get("shading.color_type") == "MATERIAL":
        try:
            import bpy
            say(f"preset {preset.get('name', '?')}: viewport colours from {viewport_colors(bpy)} material(s)")
        except ImportError:
            pass
    return skipped
