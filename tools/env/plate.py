"""Clean-plate check of an image that will be turned into geometry (MoGe, DA3, TRELLIS.2, Hunyuan3D): the rule of
blender-method.md "Bối cảnh từ ảnh (MoGe) và sa bàn": clear, evenly lit, high contrast, no mist, rays or weather
(atmosphere comes later as separate layers). Measured on the 2026-11-27 trial: a clean plate gave a 2x sharper mesh
and 21 % less texture stretching (occlusion holes did not change).

Metrics (the image scaled to 1024 px on its long side, luminance Y in 0..1):
  haze      median of the dark channel (min over RGB, 15 px minimum filter): ~0 on a clear outdoor image, high in mist
  contrast  RMS contrast (standard deviation of Y)
  sharpness variance of the Laplacian of Y
  brightness mean Y
  clipped   share of pixels with Y < 0.02 or > 0.98
-> {"status": "ok" | "WARN", "reasons": [...], "metrics": {...}}. A warning never refuses anything: the caller
prints it (comfy.py run moge|moge-pano|da3|trellis2 plan, env.py pano|saban, env.py plate-check).
numpy + scipy + Pillow only.
"""
import numpy as np

LIMITS = {"haze": 0.25, "contrast": 0.12, "sharpness": 0.0006, "brightness": (0.22, 0.85), "clipped": 0.05}


def load_rgb(path, long_side=1024):
    """float32 (H, W, 3) in 0..1, scaled so the long side is at most `long_side` (alpha flattened onto white)."""
    from PIL import Image, ImageOps
    with Image.open(path) as im0:
        im = ImageOps.exif_transpose(im0)
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            im = im.convert("RGBA")
            flat = Image.new("RGB", im.size, (255, 255, 255))
            flat.paste(im, mask=im.getchannel("A"))
            im = flat
        else:
            im = im.convert("RGB")
        s = long_side / max(im.size)
        if s < 1:
            im = im.resize((max(1, round(im.size[0] * s)), max(1, round(im.size[1] * s))), Image.LANCZOS)
        return np.asarray(im, dtype=np.float32) / 255.0


def metrics(rgb):
    from scipy.ndimage import laplace, minimum_filter
    y = rgb @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    dark = minimum_filter(rgb.min(axis=2), size=15, mode="nearest")
    return {"haze": round(float(np.median(dark)), 4), "contrast": round(float(y.std()), 4),
            "sharpness": round(float(laplace(y).var()), 6), "brightness": round(float(y.mean()), 4),
            "clipped": round(float(((y < 0.02) | (y > 0.98)).mean()), 4),
            "size": [int(rgb.shape[1]), int(rgb.shape[0])]}


def verdict(m, limits=None):
    lim = dict(LIMITS, **(limits or {}))
    why = []
    if m["haze"] > lim["haze"]:
        why.append(f"hazy (dark channel {m['haze']:.2f} > {lim['haze']}): mist, fog or haze in the image")
    if m["contrast"] < lim["contrast"]:
        why.append(f"low contrast (RMS {m['contrast']:.3f} < {lim['contrast']})")
    if m["sharpness"] < lim["sharpness"]:
        why.append(f"soft (Laplacian variance {m['sharpness']:.5f} < {lim['sharpness']})")
    lo, hi = lim["brightness"]
    if not lo <= m["brightness"] <= hi:
        why.append(f"{'dark' if m['brightness'] < lo else 'bright'} (mean {m['brightness']:.2f}, want {lo}..{hi})")
    if m["clipped"] > lim["clipped"]:
        why.append(f"clipped ({m['clipped']:.1%} of the pixels black or white): hard sun, rays or deep shadow")
    return {"status": "WARN" if why else "ok", "reasons": why, "metrics": m}


def check(path, limits=None):
    """The clean-plate verdict of an image file."""
    return verdict(metrics(load_rgb(path)), limits)


def line(path, rep):
    """One printable line of a verdict."""
    if rep["status"] == "ok":
        return f"clean plate ok: {path}"
    return f"clean plate WARN: {path}: " + "; ".join(rep["reasons"]) + (
        " (geometry images must be clear, evenly lit, high contrast, without mist or rays: blender-method.md)")
