"""Publish to the review dashboard from a custom Blender script (an agent's build_x.py; runs inside Blender 5.x).

    import sys; sys.path.insert(0, "<lab>/tools/review")
    import bpy_publish as rp
    rp.review(title="Uyên sồ", tags={"subject": "uyen-so"})     # build = $FILM_REVIEW_BUILD (<project>-<slug>)
    rp.publish_scene("đầu + cổ v2")                              # GLB (+ light preview, mesh sidecar) as a step
    rp.publish_step("turntable khung 1", image="/abs/t_0001.png")
    rp.publish_render("turntable", video="/abs/turntable.mp4")

Every function returns True when the event was delivered and never raises: without a server (or without a build id)
it returns False and the script goes on. Nothing here renders.
- review(build=None, title=None, kind="model", tags=None): the cached client.Review of the build (FILM_REVIEW_BUILD
  when build is None); None when there is no build id.
- publish_step(label, image=None, glb=None, stats=None): one step (an image and/or a GLB; a GLB is published
  through glbstep.py like publish_glb, with `stats` added).
- publish_glb(label, path, preview=None, sidecar=None, concept=None): a GLB file through tools/review/glbstep.py
  (light preview as the step, the full file on request, mesh sidecar, triangle budget).
- publish_scene(label, objects=None, preview=True, animations="auto"): exports the scene (or objects) as GLB into the
  build's media folder (actions with skins when there are any), writes the mesh sidecar in-process (read-only on the
  scene), and, when the GLB is heavier than 300 000 rendered triangles or 20 MB, makes the light preview in a separate
  background Blender (tools/blender/web_glb.py export --preview: the open scene is never modified). Skipped (True) when
  the content fingerprint did not change since the previous publish_scene of this build.
- publish_render(label, video=None, image=None, **kw): a turntable or clip (client.Review.render).
"""
import importlib.util
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(os.path.dirname(HERE))
BLENDER_DIR = os.path.join(LAB, "tools", "blender")
PREVIEW_TRIS = 300_000
PREVIEW_MB = 20.0
_REVIEWS = {}
_LAST = {"build": None}


def _load(path, name):
    mod = sys.modules.get(name)
    if mod is None:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules[name] = mod
    return mod


def _client():
    if "client" in sys.modules and hasattr(sys.modules["client"], "Review"):
        return sys.modules["client"]
    return _load(os.path.join(HERE, "client.py"), "film_review_client_bpy")


def _glbstep():
    return _load(os.path.join(HERE, "glbstep.py"), "film_review_glbstep")


def _say(msg):
    try:
        print(f"review: {msg}", file=sys.stderr, flush=True)
    except Exception:
        pass


def review(build=None, title=None, kind="model", tags=None):
    """The cached Review of build (default $FILM_REVIEW_BUILD), or None."""
    try:
        bid = (build or os.environ.get("FILM_REVIEW_BUILD") or "").strip()
        if not bid:
            return None
        rv = _REVIEWS.get(bid)
        if rv is None:
            # append: the server numbers the steps, so several publishers (comfy hook, watcher, this script) never
            # overwrite each other's step 1 in a shared <project>-<slug> build
            rv = _REVIEWS[bid] = _client().Review(bid, title, kind, tags=tags, append=True)
        _LAST["build"] = bid
        return rv
    except Exception as e:
        _say(f"no review build ({type(e).__name__}: {e})")
        return None


def _rv():
    return review(_LAST["build"]) if _LAST["build"] else review()


def publish_step(label, image=None, glb=None, stats=None):
    """One step. A GLB goes through glbstep like publish_glb (#157: mesh sidecar, triangle budget, the same bytes
    twice in a row are one step); `stats` are added to glbstep's, `image` rides along. A step that brings an image
    or stats of its own is never dropped as a repeat (the same model with a new turntable image is a new step)."""
    try:
        rv = _rv()
        if not rv:
            return False
        if glb and os.path.isfile(str(glb)):
            kw = {"image": image} if image else {}
            return bool(_glbstep().publish_glb(rv, label, str(glb), extra_stats=stats,
                                               dedupe=not (image or stats), **kw))
        return bool(rv.step(label, glb=glb, image=image, stats=stats))
    except Exception as e:
        _say(f"step {label!r} not published ({type(e).__name__}: {e})")
        return False


def publish_glb(label, path, preview=None, sidecar=None, concept=None):
    try:
        rv = _rv()
        return bool(rv and _glbstep().publish_glb(rv, label, path, preview=preview, sidecar=sidecar, concept=concept))
    except Exception as e:
        _say(f"GLB {label!r} not published ({type(e).__name__}: {e})")
        return False


def publish_render(label, video=None, image=None, **kw):
    try:
        rv = _rv()
        return bool(rv and rv.render(label, video=video, image=image, **kw))
    except Exception as e:
        _say(f"render {label!r} not published ({type(e).__name__}: {e})")
        return False


def _free_name(folder, stem, ext):
    for k in range(1, 10000):
        p = os.path.join(folder, f"{stem}{ext}" if k == 1 else f"{stem}-{k}{ext}")
        if not os.path.exists(p):
            return p
    raise RuntimeError("no free name")


def make_preview(glb, out, blender=None, runner=subprocess.run, timeout=1800):
    """Light copy of glb by tools/blender/web_glb.py export --preview in a separate background Blender. -> out or None."""
    import bpy
    exe = blender or bpy.app.binary_path
    w = os.path.join(BLENDER_DIR, "web_glb.py")
    py = _python()
    if not py:
        return None
    cmd = [py, w, "export", glb, "--out", out, "--preview", "--no-mesh-report", "--blender", exe]
    try:
        r = runner(cmd, capture_output=True, timeout=timeout, cwd=os.path.dirname(out))
    except (OSError, subprocess.SubprocessError) as e:
        _say(f"preview not made ({type(e).__name__}: {e})")
        return None
    return out if r.returncode == 0 and os.path.isfile(out) else None


def _python():
    """A Python for the web_glb.py host CLI: Blender's own (sys.executable inside Blender 5.x is its bundled Python)."""
    return sys.executable if sys.executable and os.path.isfile(sys.executable) else None


def publish_scene(label, objects=None, preview=True, animations="auto", runner=subprocess.run):
    """Export, sidecar, optional light preview, one step. True also when nothing changed (skipped)."""
    try:
        import bpy
        rv = _rv()
        if rv is None:
            return False
        bw = _load(os.path.join(BLENDER_DIR, "bpy_web_glb.py"), "film_bpy_web_glb")
        snap = _load(os.path.join(HERE, "bpy_snapshot.py"), "film_bpy_snapshot")
        objs = list(objects) if objects is not None else [o for o in bpy.context.scene.objects]
        fp = bw.fingerprint(objs)
        if getattr(rv, "_bpy_publish_fp", None) == fp:
            return True
        folder = rv.media_dir()
        stem = "scene-" + time.strftime("%Y%m%d-%H%M%S")
        glb = _free_name(folder, stem, ".glb")
        snap.export_glb(glb, objects, animations)
        sidecar = None
        try:
            groups, hair = bw.gather(objs, bpy.context.evaluated_depsgraph_get())
            try:
                acts = bw.actions_info(bpy.context.scene)
                rep = bw.web_glb.mesh_report(bw.report_parts(groups), source="blender", actions=acts,
                                             dropped={"hair_curves": len(hair), "objects": hair[:40]})
            finally:
                for g in groups:
                    bpy.data.meshes.remove(g.mesh)
            sidecar = os.path.splitext(glb)[0] + "_mesh.json"
            bw.web_glb.write_new(sidecar, rep)
        except Exception as e:
            _say(f"mesh sidecar skipped ({type(e).__name__}: {e})")
            sidecar = None
        light = None
        if preview:
            info = bw.web_glb.inspect(glb, sample=1000)
            if info["rendered_tris"] > PREVIEW_TRIS or os.path.getsize(glb) > PREVIEW_MB * 2 ** 20:
                light = make_preview(glb, os.path.splitext(glb)[0] + "_preview.glb", runner=runner)
        ok = _glbstep().publish_glb(rv, label, glb, preview=light, sidecar=sidecar, make_sidecar=False,
                                    extra_stats={"fingerprint": fp})
        if ok:
            rv._bpy_publish_fp = fp
        return bool(ok)
    except Exception as e:
        _say(f"scene {label!r} not published ({type(e).__name__}: {e})")
        return False
