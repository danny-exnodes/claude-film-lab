"""bench-v2: the lab's standard benchmark scene (issue #127, V2 spec 8.0). Pure part (stdlib only, any Python):
the build config (size ci|lab, load S|M|L, seed, components on/off, mist, LOD), its validation and fingerprint, the
scatter counts and the camera path. The scene itself is built inside Blender by tools/blender/bench/scene_bpy.py
(started by `blender.py bench-scene`, tools/blender/benchcli.py) from code and assets that ship with the repo and
with Blender: presets.py meshes, rigs/serpent.py, the procedural hair node assets and a CC0 studio-light HDRI of
Blender's datafiles. Nothing is downloaded.

    cfg = make_config(size="lab", load="M", seed=7, without=["hair"], mist="final")
    cfg_json(cfg)                       # canonical bytes: same arguments -> same bytes
    camera_keys(cfg)                    # one {"frame", "pos", "target", "lens", "focus"} per frame

Coordinates: metres, Z up, the camera flies along +Y up a river valley toward a serpent on the bank; far mountains at
the end of the valley; the river centre line is river_x(y).
"""
import hashlib
import json
import math

NAME = "bench-v2"
VERSION = 1
FPS = 24
SECONDS = 5.0
TIMELINE = int(round(FPS * SECONDS))            # 120 frames: the camera path always spans the full 5 s
SIZES = {
    "ci": {"size": [64, 36], "frames": 3, "terrain_res": 48, "mountain_res": 60, "hair_density": 200.0},
    "lab": {"size": [1920, 1080], "frames": TIMELINE, "terrain_res": 320, "mountain_res": 220, "hair_density": 3000.0},
}
LOADS = {                                        # instances per scatter kind (exact: points are placed in Python)
    "S": {"pines": 1200, "grass": 8400, "stones": 400},
    "M": {"pines": 9000, "grass": 88000, "stones": 3000},
    "L": {"pines": 24000, "grass": 268000, "stones": 8000},
}
COMPONENTS = ("terrain", "mountains", "water", "rocks", "pines", "grass", "stones", "creature", "hair",
              "sun", "fill", "rim", "emissive", "card", "motion_blur", "dof")
ALIASES = {"scatter": ("pines", "grass", "stones"), "lights": ("sun", "fill", "rim")}
MISTS = ("final", "cheap", "compositor", "none")
LODS = ("path", "camera", "off")
HDRIS = ("sunrise", "sunset", "forest", "city", "courtyard", "night", "studio", "interior")
DEFAULTS = {"size": "lab", "load": "M", "seed": 7, "mist": "final", "lod": "path", "samples": 64, "hdri": "sunrise"}

# the world (metres) -- shared by the builder, the scatter and the tests
TERRAIN = {"x": [-450.0, 450.0], "y": [-120.0, 1600.0], "water_z": 0.0}
MOUNTAINS = {"at": [0.0, 1560.0, 0.0], "width": 2600.0, "depth": 420.0, "height": 270.0, "peaks": 7}
SCATTER = {   # kind: band |x - river_x(y)| in [d0, d1], y range, LOD switch distance (m), scale range, base size
    "pines": {"d": [24.0, 440.0], "y": [-100.0, 1350.0], "lod_m": 140.0, "scale": [0.6, 1.25], "height": 14.0},
    "grass": {"d": [11.0, 140.0], "y": [-60.0, 260.0], "lod_m": 28.0, "scale": [0.6, 1.4], "height": 0.55},
    "stones": {"d": [7.0, 70.0], "y": [-60.0, 420.0], "lod_m": 45.0, "scale": [0.12, 0.7], "height": 0.8},
}
CREATURE = {"y": 78.0, "offset": 19.0, "scale": 3.0, "glide_m": 3.0, "period_s": 2.0}
CAMERA = {"y": [-15.0, 55.0], "offset": [-6.0, 5.0], "z": [8.5, 6.0], "lens": [30.0, 42.0], "fstop": 2.8,
          "shutter": 0.5, "aim_z": 1.2}
CARD = {"y": 30.0, "offset": -17.0, "size": [2.0, 3.0]}


class ConfigError(ValueError):
    """A bench-v2 config that cannot be built (blender.py: refused, exit 2)."""


def river_x(y):
    """x of the river's centre line at y (a slow meander)."""
    return 18.0 * math.sin(y / 85.0) + 6.0 * math.sin(y / 37.0 + 1.3)


def _components(without, only):
    def expand(items, what):
        out = []
        for it in items or ():
            it = str(it).strip()
            if not it:
                continue
            if it in ALIASES:
                out += list(ALIASES[it])
            elif it in COMPONENTS:
                out.append(it)
            else:
                raise ConfigError(f"{what} {it!r}: not one of {', '.join(COMPONENTS + tuple(ALIASES))}")
        return out
    off = set(expand(without, "--without"))
    if only:
        keep = set(expand(only, "--only"))
        off |= set(COMPONENTS) - keep
    if "creature" in off:
        off.add("hair")                             # hair grows on the creature
    return {c: c not in off for c in COMPONENTS}


def make_config(size=None, load=None, seed=None, without=(), only=(), mist=None, lod=None, samples=None, hdri=None):
    """Validated build config (a plain dict, JSON-ready). ConfigError on anything the builder cannot do."""
    size = size or DEFAULTS["size"]
    load = (load or DEFAULTS["load"]).upper()
    mist = mist or DEFAULTS["mist"]
    lod = lod or DEFAULTS["lod"]
    hdri = hdri or DEFAULTS["hdri"]
    seed = DEFAULTS["seed"] if seed is None else seed
    samples = DEFAULTS["samples"] if samples is None else samples
    if size not in SIZES:
        raise ConfigError(f"--size {size!r}: one of {', '.join(SIZES)}")
    if load not in LOADS:
        raise ConfigError(f"--load {load!r}: one of {', '.join(LOADS)}")
    if mist not in MISTS:
        raise ConfigError(f"--mist {mist!r}: one of {', '.join(MISTS)}")
    if lod not in LODS:
        raise ConfigError(f"--lod {lod!r}: one of {', '.join(LODS)}")
    if hdri not in HDRIS:
        raise ConfigError(f"--hdri {hdri!r}: one of {', '.join(HDRIS)} (Blender's bundled CC0 studio lights)")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2 ** 31:
        raise ConfigError(f"--seed {seed!r}: an integer 0..2^31-1")
    if isinstance(samples, bool) or not isinstance(samples, int) or not 1 <= samples <= 4096:
        raise ConfigError(f"--samples {samples!r}: 1..4096 (the `final` reference's Cycles samples)")
    sz = SIZES[size]
    comp = _components(without, only)
    counts = {k: (n if comp[k] else 0) for k, n in LOADS[load].items()}
    return {
        "name": NAME, "version": VERSION, "size_name": size, "size": list(sz["size"]), "fps": FPS,
        "frames": sz["frames"], "timeline": TIMELINE, "load": load, "seed": seed, "mist": mist, "lod": lod,
        "samples": samples, "hdri": hdri, "components": comp, "counts": counts,
        "terrain_res": sz["terrain_res"], "mountain_res": sz["mountain_res"], "hair_density": sz["hair_density"],
    }


def cfg_json(cfg):
    """Canonical JSON bytes of a config (sorted keys, LF): the same config always gives the same bytes."""
    return (json.dumps(cfg, sort_keys=True, indent=1, ensure_ascii=True) + "\n").encode("ascii")


def fingerprint(cfg):
    return hashlib.sha256(cfg_json(cfg)).hexdigest()[:16]


def stem(cfg):
    """File stem of the built scene: bench-v2_M_lab_s7 (+ _no-<components> / _mist-<mode> / _lod-<mode> / _spp<N>)."""
    s = f"{NAME}_{cfg['load']}_{cfg['size_name']}_s{cfg['seed']}"
    off = [c for c in COMPONENTS if not cfg["components"][c]]
    if off:
        s += "_no-" + "-".join(off)
    for key in ("mist", "lod", "hdri"):
        if cfg[key] != DEFAULTS[key]:
            s += f"_{key}-{cfg[key]}"
    if cfg["samples"] != DEFAULTS["samples"]:
        s += f"_spp{cfg['samples']}"
    return s


def instance_total(cfg):
    return sum(cfg["counts"].values())


def _lerp(a, b, k):
    return a + (b - a) * k


def ease(k):
    """Sine ease in-out (a camera that starts and lands softly)."""
    k = min(1.0, max(0.0, k))
    return 0.5 - 0.5 * math.cos(math.pi * k)


def creature_anchor():
    """(x, y) of the serpent's centre on the bank (z comes from the terrain inside Blender)."""
    y = CREATURE["y"]
    return river_x(y) + CREATURE["offset"], y


def camera_keys(cfg=None, frames=None):
    """One key per frame of the 5 s timeline (or `frames`): the camera flies up the river (eased), drifts across it,
    sinks toward the water, zooms 30 -> 42 mm and always aims at the serpent; focus = distance to the aim point.
    -> [{"frame", "pos": [x, y, z], "target": [x, y, z], "lens", "focus"}]."""
    n = TIMELINE
    frames = list(frames or range(1, (cfg or {}).get("frames", n) + 1))
    cx, cy = creature_anchor()
    out = []
    for f in frames:
        k = ease((f - 1) / float(n - 1))
        y = _lerp(*CAMERA["y"], k)
        x = river_x(y) + _lerp(*CAMERA["offset"], k)
        z = _lerp(*CAMERA["z"], k) + 0.35 * math.sin(2.0 * math.pi * (f - 1) / n)
        glide = CREATURE["glide_m"] * (f - 1) / float(n - 1)
        tgt = [cx, cy - glide - 3.0, CAMERA["aim_z"]]          # a bit ahead of the centre, toward the head
        focus = math.sqrt(sum((p - q) ** 2 for p, q in zip((x, y, z), tgt)))
        out.append({"frame": f, "pos": [round(x, 6), round(y, 6), round(z, 6)],
                    "target": [round(v, 6) for v in tgt], "lens": round(_lerp(*CAMERA["lens"], k), 6),
                    "focus": round(focus, 6)})
    return out


def yaw_pitch(pos, target):
    """Heading of the direction pos -> target in the lodpath.py convention (lodpath.forward): yaw in degrees from +Y
    toward +X, pitch in degrees up from the horizon."""
    dx, dy, dz = (t - p for p, t in zip(pos, target))
    yaw = math.degrees(math.atan2(dx, dy))
    pitch = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
    return yaw, pitch


def camera_path_json(cfg):
    """The camera path as a lodpath.py `keyframes` file (one per frame of the scene, with yaw/pitch/lens): for
    `blender.py lod-check --camera-path` and mist frustum boxes."""
    kf = []
    for k in camera_keys(cfg):
        yaw, pitch = yaw_pitch(k["pos"], k["target"])
        kf.append({"f": k["frame"], "x": k["pos"][0], "y": k["pos"][1], "z": k["pos"][2], "yaw_deg": round(yaw, 6),
                   "pitch_deg": round(pitch, 6), "roll_deg": 0.0, "lens_mm": k["lens"]})
    return {"fps": FPS, "keyframes": kf, "source": NAME}


def plan_text(cfg):
    """Human summary of a config (dry-run, manifest)."""
    on = [c for c in COMPONENTS if cfg["components"][c]]
    off = [c for c in COMPONENTS if not cfg["components"][c]]
    c = cfg["counts"]
    return (f"{NAME} {cfg['size_name']} {cfg['size'][0]}x{cfg['size'][1]} {cfg['frames']} frames @ {cfg['fps']} fps, "
            f"load {cfg['load']} = {instance_total(cfg)} instances (pines {c['pines']}, grass {c['grass']}, "
            f"stones {c['stones']}), seed {cfg['seed']}, mist {cfg['mist']}, LOD {cfg['lod']}, final {cfg['samples']} spp, "
            f"HDRI {cfg['hdri']}\n  on: {', '.join(on)}" + (f"\n  off: {', '.join(off)}" if off else ""))
