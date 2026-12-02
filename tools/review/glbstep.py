"""Publish a GLB as one review step with everything the "Xem model" page uses (tools/review/README.md, "Xem model").

    from glbstep import publish_glb
    publish_glb(rv, "phôi v2", "x.glb", preview="x_preview.glb", sidecar="x_mesh.json", concept="concept.png")

- the step's `glb` is the light preview when there is one, else the file itself; the full file goes along as
  `stats.full_glb` (+ `full_bytes`), loaded by the viewer only on request ("Tải bản đầy đủ");
- the mesh sidecar (`<stem>_mesh.json`, tools/blender/web_glb.py) as `stats.mesh` (+ `mesh_summary`); made here from
  the full GLB when none is given (uncompressed and <= 3 M triangles, numpy importable);
- triangle budget with instances (`rendered_tris`, `budget` ok|warn|refuse), robust bounding box and stray verdict;
- a concept image as `stats.concept` (+ silhouette IoU `stats.iou` when Pillow and numpy are importable);
- the same GLB bytes twice in a row for one Review are not published again ("không nhân file").
Works with any `rv` that has `.step()` (the review client, a watcher's fake); `publish_file()` and `media_dir()` are
used when present. Runs on the host and inside Blender (stdlib; numpy/Pillow optional). Never raises: False on error.
"""
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(os.path.dirname(HERE))
WEB_GLB = os.path.join(LAB, "tools", "blender", "web_glb.py")
CLIENT = os.path.join(HERE, "client.py")
STATS_LIMIT = 8000                     # the server refuses step stats over 8 KB
REPORT_MAX_TRIS = 3_000_000


def _load(path, name):
    mod = sys.modules.get(name)
    if mod is None:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules[name] = mod
    return mod


def web_glb():
    return _load(WEB_GLB, "film_web_glb")


def load_client():
    if "client" in sys.modules and hasattr(sys.modules["client"], "Review"):
        return sys.modules["client"]
    return _load(CLIENT, "film_review_client_glbstep")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel(rv, path):
    """Media path of a file: publish_file() when the Review has it, else <build folder>/<name> for a file the caller
    already wrote into rv.media_dir() (a watcher), else None."""
    if not path or not os.path.isfile(path):
        return None
    pub = getattr(rv, "publish_file", None)
    if callable(pub):
        return pub(path)
    md = getattr(rv, "media_dir", None)
    if callable(md):
        folder = os.path.abspath(md())
        if os.path.dirname(os.path.abspath(path)) == folder:
            return f"{os.path.basename(folder)}/{os.path.basename(path)}"
    return None


def stats_for(glb, sidecar=None, preview=False):
    """Step stats of a GLB (README "Xem model": verts, tris, rendered_tris, instances, meshes, materials, animations,
    glb_bytes, bbox, robust_bbox, stray, budget, compressed) + the sidecar's mesh_summary/dropped. {} on error."""
    out = {}
    try:
        info = web_glb().inspect(glb)
        out = {"verts": info["verts"], "tris": info["unique_tris"], "rendered_tris": info["rendered_tris"],
               "instances": info["instances"], "meshes": info["meshes"], "materials": info["materials"],
               "animations": len(info["animations"]), "glb_bytes": info["glb_bytes"], "budget": info["budget"]}
        if info.get("compressed"):
            out["compressed"] = info["compressed"]
        if info.get("bbox"):
            out.update(bbox=info["bbox"], robust_bbox={k: info["robust_bbox"][k] for k in ("min", "max")},
                       stray=bool((info.get("stray") or {}).get("verdict")))
    except Exception as e:
        out["inspect_error"] = f"{type(e).__name__}: {e}"[:200]
        try:
            out["glb_bytes"] = os.path.getsize(glb)
        except OSError:
            pass
    if preview:
        out["preview"] = True
    if sidecar:
        out.update(sidecar_summary(sidecar))
    return out


def sidecar_summary(path):
    try:
        with open(path, encoding="utf-8") as f:
            rep = json.load(f)
        t = rep.get("totals") or {}
        out = {"mesh_summary": {k: t.get(k) for k in ("boundary_edges", "overshared_edges", "non_manifold_edges",
                                                       "degenerate_tris", "islands", "watertight", "has_uv")}}
        hair = (rep.get("dropped") or {}).get("hair_curves")
        if hair:
            out["dropped"] = {"hair_curves": hair}
        if rep.get("actions"):
            out["actions"] = [a.get("name") for a in rep["actions"]][:40]
        return out
    except (OSError, ValueError, AttributeError):
        return {}


def build_sidecar(glb, folder):
    """<folder>/<stem>_mesh.json from an uncompressed GLB of <= 3 M triangles, else None (with the reason)."""
    try:
        w = web_glb()
        info = w.inspect(glb, sample=1000)
        if info.get("compressed"):
            return None, f"{info['compressed']}-compressed: no sidecar"
        if info["unique_tris"] > REPORT_MAX_TRIS:
            return None, f"{info['unique_tris']} tris > {REPORT_MAX_TRIS}: no sidecar (web_glb.py report)"
        out = os.path.join(folder, os.path.basename(w.sidecar_name(glb)))
        if os.path.exists(out):
            return None, f"{out} exists"
        w.write_new(out, w.report_glb(glb))
        return out, None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"[:200]


def concept_iou(glb, concept):
    """Silhouette IoU of the GLB (front view) vs the concept image, or None (meshcheck: numpy + Pillow)."""
    try:
        mc = web_glb()._meshcheck()
        V, F, _ = mc.read_glb(glb)
        return round(mc.compare(mc.concept_mask(concept), mc.silhouette(V, F, "front"))["iou"], 4)
    except Exception:
        return None


def _fit(stats):
    """Drop the bulkiest optional keys until the stats fit the server's 8 KB limit."""
    for key in ("actions", "bbox", "robust_bbox", "dropped", "mesh_summary"):
        if len(json.dumps(stats, default=str)) <= STATS_LIMIT:
            break
        stats.pop(key, None)
    return stats


def publish_glb(rv, label, glb, *, preview=None, sidecar=None, make_sidecar=True, concept=None, extra_stats=None,
                dedupe=True, **step_kw):
    """One step: preview (or glb) as the step's GLB, glb as stats.full_glb when a preview is given, the sidecar as
    stats.mesh, the concept as stats.concept. **step_kw goes to rv.step (asset=, pipeline_step= of newer clients).
    dedupe=False publishes even when the bytes equal the last GLB step (the caller has something new to show with
    the same model: an image, stats).
    -> True when the step was delivered (or the same bytes were already the last step); False otherwise."""
    tmp = None
    try:
        show = preview if preview and os.path.isfile(preview) else glb
        if not show or not os.path.isfile(show):
            return False
        digest = sha256(show)
        if dedupe and getattr(rv, "_glbstep_last_sha", None) == digest:
            return True                                    # the same bytes as the last GLB step: nothing new
        stats = stats_for(show, preview=show is not glb)
        if show is not glb:
            rel = _rel(rv, glb)
            if rel:
                stats["full_glb"] = rel
                stats["full_bytes"] = os.path.getsize(glb)
        if not sidecar and make_sidecar:
            tmp = tempfile.mkdtemp(prefix="glbstep-")
            sidecar, why = build_sidecar(glb, tmp)
            if why:
                stats["mesh_note"] = why
        if sidecar and os.path.isfile(sidecar):
            rel = _rel(rv, sidecar)
            if rel:
                stats["mesh"] = rel
                stats.update(sidecar_summary(sidecar))
        if concept and os.path.isfile(concept):
            rel = _rel(rv, concept)
            if rel:
                stats["concept"] = rel
            iou = concept_iou(glb, concept)
            if iou is not None:
                stats["iou"] = iou
        if extra_stats:
            stats.update(extra_stats)
        ok = rv.step(label, glb=show, stats=_fit(stats), **step_kw)
        if ok:
            rv._glbstep_last_sha = digest
        return bool(ok)
    except Exception as e:
        try:
            print(f"review: GLB step {label!r} not published ({type(e).__name__}: {e})", file=sys.stderr)
        except Exception:
            pass
        return False
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
