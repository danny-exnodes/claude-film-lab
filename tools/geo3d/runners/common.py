"""Shared bootstrap of the geo3d runners (they run INSIDE a model's venv, started by tools/geo3d/geo3d.py; never by
hand): D:-only caches from the environment geo3d.py sets, offline Hugging Face, the lab's pure-torch shims first on
sys.path, the CUDA DLL folders of the venv's nvidia wheels (Windows). Heavy imports (torch, trimesh) stay inside the
functions that need them, so `--help` works without them.
Adapted from the lab owner's .ai3d/scripts/env_common.py (the lab's own code).
"""
import argparse
import glob
import os
import sys
import tempfile


def bootstrap(src=None, chdir=None):
    tmp = os.environ.get("TMP")
    if tmp:
        os.makedirs(tmp, exist_ok=True)
        tempfile.tempdir = tmp
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):        # auto_mask.py prints Chinese: a cp1252 console crashed it
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    shims = os.environ.get("FILM_GEO3D_SHIMS_DIR")
    if shims and os.path.isdir(shims) and shims not in sys.path:
        sys.path.insert(0, shims)
    site = os.path.join(sys.prefix, "Lib", "site-packages")
    for d in glob.glob(os.path.join(site, "nvidia", "*", "bin")):
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(d)
        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    if src and src not in sys.path:
        sys.path.insert(0, src)
    if chdir:
        os.chdir(chdir)


def parser(desc):
    ap = argparse.ArgumentParser(description=desc)
    ap.add_argument("--src", required=True, help="the model's checkout (FILM_GEO3D_SRC/<repo>)")
    ap.add_argument("--weights", required=True, help="FILM_GEO3D_MODELS (the HF snapshots, <org>__<repo>)")
    ap.add_argument("--out", required=True, help="output folder (geo3d.py made it)")
    return ap


def say(msg):
    print(f"geo3d-runner: {msg}", flush=True)
