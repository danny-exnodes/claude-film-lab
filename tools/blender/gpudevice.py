"""Cycles on the GPU, never on the CPU (issue #115). Loaded by scene.py, blendscene.py and paintproj.py inside
Blender, and by blender.py (CPU side, no bpy) for the same environment check before the GPU lock is taken.

  FILM_BLENDER_DEVICE   unset/empty or OPTIX -> OptiX (the default, set explicitly: `blender -b --factory-startup`
                        resets the preferences to "no compute device", which would render on the CPU);
                        CUDA -> CUDA; anything else (CPU, HIP, AUTO, ...) is refused.

use_gpu(scene) sets the Cycles add-on preferences to that backend, enables its GPUs only (the CPU device is unticked:
no hybrid CPU+GPU render), sets scene.cycles.device = "GPU" and returns the device label for render.json
("OPTIX: NVIDIA GeForce RTX 5070 Ti"). When the backend or a GPU of that kind is missing it prints
"film-blender: no GPU: <why>" and exits Blender with NO_GPU_EXIT before anything is rendered; blender.py turns that
line into "refused" (exit 2). There is no CPU fallback: a GPU error is diagnosed, never worked around on the CPU.
FILM_BLENDER_FAKE_NO_GPU=1 makes use_gpu() behave as if no GPU were found (tests of the refusal path only).
"""
import os
import sys

DEVICES = ("OPTIX", "CUDA")
DEFAULT = "OPTIX"
NO_GPU_EXIT = 4                 # Blender's exit code when no GPU was found (blender.py: refused, exit 2)
MARK = "film-blender: no GPU: "  # the line blender.py looks for in Blender's output


class DeviceError(ValueError):
    """FILM_BLENDER_DEVICE names something that is not a GPU backend this lab renders on."""


def wanted(env=None):
    """'OPTIX' | 'CUDA' from FILM_BLENDER_DEVICE (unset = OPTIX); DeviceError for anything else (CPU included)."""
    env = os.environ if env is None else env
    v = (env.get("FILM_BLENDER_DEVICE") or "").strip().upper()
    if not v:
        return DEFAULT
    if v in DEVICES:
        return v
    if v == "CPU":
        raise DeviceError("FILM_BLENDER_DEVICE=CPU is refused: renders run on the GPU only (OptiX; CUDA by "
                          "FILM_BLENDER_DEVICE=CUDA). A GPU error is diagnosed, never worked around on the CPU (#115)")
    raise DeviceError(f"FILM_BLENDER_DEVICE={v} is not a GPU backend of this lab: OPTIX (default) or CUDA")


def no_gpu(why):
    """Print the marker line and exit Blender with NO_GPU_EXIT (nothing rendered)."""
    print(MARK + why, flush=True)
    sys.stdout.flush()
    sys.exit(NO_GPU_EXIT)


def _prefs():
    import bpy
    return bpy.context.preferences.addons["cycles"].preferences


def _refresh(prefs):
    for name in ("refresh_devices", "get_devices"):        # get_devices() is the older name
        fn = getattr(prefs, name, None)
        if fn:
            fn()
            return


def use_gpu(sc, prefs=None, env=None, say=None):
    """Cycles of scene sc on the GPU backend FILM_BLENDER_DEVICE names; -> 'OPTIX: <gpu name>'. Never the CPU:
    no backend / no GPU of that kind -> no_gpu() (exit NO_GPU_EXIT)."""
    env = os.environ if env is None else env
    try:
        kind = wanted(env)
    except DeviceError as e:
        return no_gpu(str(e))
    prefs = prefs if prefs is not None else _prefs()
    gpus = []
    fake_none = (env.get("FILM_BLENDER_FAKE_NO_GPU") or "").strip() not in ("", "0")
    if not fake_none:
        try:
            prefs.compute_device_type = kind
        except TypeError:
            return no_gpu(f"this Blender build has no {kind} backend (FILM_BLENDER_DEVICE)")
        _refresh(prefs)
        gpus = [d for d in prefs.devices if d.type == kind]
    if not gpus:
        return no_gpu(f"Cycles found no {kind} device (driver, Blender build, or another process holding the GPU?): "
                      "nothing rendered; check `nvidia-smi` and `python tools/gpu_health.py report --hours 2`")
    for d in prefs.devices:
        d.use = d.type == kind                              # the CPU entry stays off: no hybrid render
    sc.cycles.device = "GPU"
    label = f"{kind}: {gpus[0].name}"
    if say:
        say(f"Cycles device {label}")
    return label
