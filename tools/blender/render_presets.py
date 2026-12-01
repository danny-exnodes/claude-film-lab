"""Frozen render presets (issue #108): tools/blender/render_presets.json, read by blender.py (CPU side, stdlib) and by
scene.py / blendscene.py inside Blender (apply()). A preset is never changed per shot: `blender.py bench` picks one per
scene, `render --preset NAME` uses it as is.

  load() -> the json · validate(data) -> errors · names() · get(name) -> merged preset (`base` resolved)
  render_size(preset, (W, H)) -> (w, h) · needs_upscale(preset, spec, render) · apply(scene, preset, say) -> skipped

Only whitelisted attributes are set (CYCLES_KEYS, EEVEE_KEYS, WORKBENCH_KEYS, RENDER_KEYS); apply() returns the ones this
Blender lacks (render.json `preset_skipped`), never drops them silently.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "render_presets.json")
VERSION = 1

ENGINES = ("cycles", "eevee", "workbench")
BLENDER_ENGINE = {"cycles": "CYCLES", "eevee": "BLENDER_EEVEE", "workbench": "BLENDER_WORKBENCH"}
UPSCALES = ("lanczos-unsharp",)
DENOISE = ("oidn", "off", "keep")
MIST = ("keep", "cheap", "final", "compositor", "hide")
# key -> python type(s) the value must have (bool is checked before int: True is an int in Python)
CYCLES_KEYS = {"max_bounces": int, "diffuse_bounces": int, "glossy_bounces": int, "transmission_bounces": int,
               "volume_bounces": int, "transparent_max_bounces": int, "use_light_tree": bool,
               "auto_scrambling_distance": bool, "volume_step_rate": float, "volume_max_steps": int,
               "use_fast_gi": bool, "ao_bounces_render": int, "adaptive_min_samples": int,
               "texture_limit_render": str, "filter_width": float, "sample_clamp_indirect": float,
               "denoising_input_passes": str, "denoising_prefilter": str}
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
FIELDS = {"note", "base", "engine", "render_height", "upscale", "samples", "adaptive_threshold", "denoise",
          "png_compression", "motion_blur", "persistent_data", "mist", "requires_bench", "measured", *SECTIONS}
REQUIRED = ("engine", "render_height", "upscale", "samples", "denoise", "mist", "requires_bench")
MEASURED_KEYS = {"seconds_per_frame", "minutes_per_shot", "frames", "size", "instances", "ssim", "flicker_vs_final",
                 "date"}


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
    m = p.get("measured")
    if m is not None:
        if not isinstance(m, dict):
            err.append(f"presets.{name}.measured: an object or null")
        else:
            for k, v in m.items():
                if k not in MEASURED_KEYS:
                    err.append(f"presets.{name}.measured.{k}: unknown key (numbers only: {', '.join(sorted(MEASURED_KEYS))})")
                elif k == "date":
                    if not (isinstance(v, str) and len(v) == 10 and v[4] == "-" and v[7] == "-"):
                        err.append(f"presets.{name}.measured.date: YYYY-MM-DD")
                elif k == "size":
                    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) for x in v)):
                        err.append(f"presets.{name}.measured.size: [w, h]")
                elif not _num(v):
                    err.append(f"presets.{name}.measured.{k}: must be a number")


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
