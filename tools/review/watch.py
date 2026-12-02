#!/usr/bin/env python3
"""Watch a project's work folders and publish work in progress to the review dashboard (tools/review/README.md).

  python tools/review/watch.py <project> [--episode q01t03] [--dir characters --dir locations ...] [--interval 5]
                               [--since 12] [--blender PATH] [--no-glb] [--max-glb-mb 60] [--decimate R] [--once]

Agents write files; nobody calls the review client. This process scans <main checkout>/out/<project>/ every --interval
seconds (`review.py watch <project>` runs it detached, pid in out/_review/watch-<project>.pid; `review.py up` starts
one per project). Every file is routed by the path rules of tools/review/pipelines.json (`watch`, first match wins;
README "Watcher"): the build, the asset and its pipeline step (asset page, #81), the tree folder (#80), the video kind.
  characters/<slug>/, locations/<slug>/   one build per asset (<project>-<slug>, kind model): every new or changed
                                          image (png/jpg/webp, any depth) is a step (a JPEG preview, 1280 px q82, when
                                          Pillow is importable); an mp4 is a video; when <slug>.blend (or
                                          <slug>_vNN.blend) has been saved and left alone for 20 s, headless Blender
                                          (CPU, no render) exports it as GLB (bpy_export_glb.py) -> a GLB step, so
                                          "Bản vẽ dựng" and "Xem model" follow the model live
  <episode>/concepts/<asset>..., concepts/_edits/<asset>_e..., hunyuan3d-tests/<asset>/ (+ _inputs), style-frames/
  sfNN_<asset>_..., renders3d/turntable-<asset>/, motion-<asset>/, location-<asset>/
                                          the same asset build, steps concept / sua-concept / nen-trang / mesh (GLBs
                                          too) / style-frame / turntable / rig / anh-sang
  <episode>/renders3d/<shot>*/            one build per shot (<project>-<episode>-s21, kind render): images are steps,
                                          mp4s are videos
  <episode>/clips/*.mp4, renders/*.mp4    the episode's Video build (<project>-<episode>-video): every mp4 is a video
                                          (#82: shot, version, engine, kind from the name; poster + 720p proxy by
                                          ffmpeg when found); their images (contact sheets) are skipped
Frame sequences are skipped: folders named beauty, frames, passes, depth, normal(s), mask(s), control*, canny, pose...,
and any folder with 8 or more numbered frames (0001.png); a folder with fewer numbered frames may be a sequence that is
still being rendered: its numbered frames wait until the folder has not changed for SEQ_SETTLE seconds. A GLB bigger
than --max-glb-mb is exported again with a Decimate ratio that fits (--decimate R forces one). Tags of each build:
kind, engine blender, project, episode, subject (the slug) or shot, stage lookdev (characters/locations).
State: out/_review/watch-<project>.json (what was published; a restart publishes nothing twice). First run: only files
changed in the last --since hours (default 12) are published, older ones are marked as seen. A file is published once
two consecutive scans saw the same size and mtime and that mtime is 3 s old (a .blend: 20 s); a publish that the server
did not take is tried again on the next scan. Only folders and files inside out/<project>/ are read: --dir must be
relative without '..', and symlinks, junctions and anything whose real path leads outside are skipped.
Offline-safe like every publisher: without a server it keeps scanning and retries. While the server does not answer
(client.server_up(), asked once per scan) an mp4 is not published at all: no ffmpeg poster or 720p proxy is made for
nothing, the file waits; a proxy made just before a POST failed is kept by the client and used by the retry. Every
image, GLB and mp4 is sent with an idempotency key (build, path, size, mtime): a publish the server stored although
the POST timed out is not stored twice by the retry (#156).
GLB (review-models): one Blender run writes the full GLB (actions with skins when the .blend has any: --animations
auto), its light <stem>_preview.glb (<= --preview-tris rendered triangles, Draco) and the mesh sidecar <stem>_mesh.json;
the step shows the preview, the full file loads on request (glbstep.py). A .blend saved again with the same content
fingerprint is not exported (bpy_export_glb.py --skip-if); a GLB with the same bytes as the last export is removed.
<blend stem>_motion.json beside the .blend (blender.py motion-check --json) goes into the sidecar. Options: flags
--no-preview --no-full --preview-tris N --no-draco, or out/<project>/watch.json (--config; keys dirs, rules, glb
{preview, full, preview_tris, draco, animations, max_glb_mb, decimate, preview_from_glb}, since, interval; CLI wins;
tools/review/watch.example.json).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import client  # noqa: E402

EXPORT_SCRIPT = os.path.join(HERE, "bpy_export_glb.py")
BLENDER_PY = os.path.join(LAB, "tools", "blender", "blender.py")
IMAGES = (".png", ".jpg", ".jpeg", ".webp")
VIDEOS = (".mp4", ".m4v", ".webm", ".mov")
SKIP_DIRS = re.compile(r"^(?:beauty|frames?|passes|pass|depth|z|normals?|masks?|matte|control\w*|canny|lineart|"
                       r"openpose|pose|cryptomatte|ao|mist|__pycache__|\..*)$", re.I)
FRAME = re.compile(r"(?:^|[_.-])\d{3,6}\.(?:png|jpe?g|exr|tiff?|webp)$", re.I)
SEQUENCE_MIN = 8
SETTLE = 3.0                      # seconds since the last write before an image/video is published (and the same
                                  # size + mtime on two consecutive scans)
SEQ_SETTLE = 180.0                # a folder with a few numbered frames: how long it must stay unchanged (a sequence
                                  # still rendering is skipped once it has SEQUENCE_MIN frames)
BLEND_SETTLE = 20.0               # ... before a saved .blend is exported
DEFAULT_DIRS = ("characters", "locations")
EPISODE_DIRS = ("renders3d", "concepts", "hunyuan3d-tests", "style-frames", "clips", "renders")
SLUG_DIRS = ("characters", "locations")        # a build per sub folder even without files (its .blend is exported)
ANCHORS = ("concepts", "hunyuan3d-tests", "style-frames", "renders3d", "clips", "renders")
MODELS = (".glb",)                             # published only where a rule says "glb": true (Hunyuan3D meshes)
MAX_PER_SCAN = 40                 # publishes per scan (a big first run is spread over a few scans)
EXPORT_TIMEOUT = 1800
# --- GLB export options and watch.json (review-models) ------------------------------------------------------------
GLBSTEP = os.path.join(HERE, "glbstep.py")
WEB_GLB = os.path.join(LAB, "tools", "blender", "web_glb.py")
GLB_DEFAULTS = {"preview": True, "full": True, "preview_tris": 300_000, "draco": True, "animations": "auto",
                "max_glb_mb": 60.0, "decimate": None, "preview_from_glb": True}
CONFIG_KEYS = {"dirs", "rules", "glb", "since", "interval"}
UNCHANGED = object()              # run_export: the content fingerprint did not change (nothing written)
_GLBSTEP = []


class ConfigError(Exception):
    """A watch.json that cannot be used (exit 2)."""


def load_glbstep():
    """tools/review/glbstep.py loaded by path (None when missing)."""
    if not _GLBSTEP:
        mod = None
        if os.path.isfile(GLBSTEP):
            try:
                import importlib.util
                spec = importlib.util.spec_from_file_location("film_review_glbstep", GLBSTEP)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            except Exception as e:
                say(f"glbstep.py not loaded ({type(e).__name__}: {e})")
                mod = None
        _GLBSTEP.append(mod)
    return _GLBSTEP[0]


def _sha256(path):
    import hashlib
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def load_config(root, rel="watch.json", explicit=False):
    """out/<project>/watch.json -> dict of the known keys (validated). The file must be a plain file inside the
    project folder (relative path, no '..', no link); a missing default file is {} (an explicit --config must exist).
    Unknown keys: one warning each. Raises ConfigError on bad values."""
    why = bad_dir(rel)
    if why:
        raise ConfigError(f"--config {rel!r} {why}")
    path = os.path.join(root, rel)
    if not os.path.lexists(path):
        if explicit:
            raise ConfigError(f"no {path}")
        return {}
    real_root = os.path.realpath(root)
    if is_link(path) or not os.path.realpath(path).startswith(real_root.rstrip(os.sep) + os.sep) \
            or not os.path.isfile(path):
        raise ConfigError(f"{path}: not a plain file inside {root} (links are never followed)")
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path}: {e}")
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path}: must be a JSON object")
    for k in sorted(set(cfg) - CONFIG_KEYS):
        say(f"{os.path.basename(path)}: unknown key {k!r} ignored (known: {', '.join(sorted(CONFIG_KEYS))})")
    out = {}
    if "dirs" in cfg:
        d = cfg["dirs"]
        if not isinstance(d, list) or not all(isinstance(x, str) for x in d):
            raise ConfigError("dirs must be a list of folders relative to out/<project>/")
        for x in d:
            if bad_dir(x):
                raise ConfigError(f"dirs: {x!r} {bad_dir(x)}")
        out["dirs"] = d
    if "rules" in cfg:
        if not isinstance(cfg["rules"], list) or not all(isinstance(r, dict) for r in cfg["rules"]):
            raise ConfigError("rules must be a list of objects (the watch rule format)")
        out["rules"] = cfg["rules"]
    for k, lo in (("since", 0.0), ("interval", 0.5)):
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < lo:
                raise ConfigError(f"{k} must be a number >= {lo:g}")
            out[k] = float(v)
    if "glb" in cfg:
        g = cfg["glb"]
        if not isinstance(g, dict):
            raise ConfigError("glb must be an object")
        glb = {}
        for k, v in g.items():
            if k not in GLB_DEFAULTS:
                say(f"{os.path.basename(path)}: unknown glb key {k!r} ignored (known: {', '.join(GLB_DEFAULTS)})")
                continue
            if k in ("preview", "full", "draco", "preview_from_glb"):
                ok = isinstance(v, bool)
            elif k == "preview_tris":
                ok = isinstance(v, int) and not isinstance(v, bool) and v >= 1000
            elif k == "animations":
                ok = v in ("auto", "on", "off")
            elif k == "max_glb_mb":
                ok = isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
            else:                                   # decimate
                ok = v is None or (isinstance(v, (int, float)) and not isinstance(v, bool) and 0.01 <= v <= 1)
            if not ok:
                raise ConfigError(f"glb.{k}: bad value {v!r}")
            glb[k] = v
        if glb.get("full") is False and glb.get("preview") is False:
            raise ConfigError("glb: full and preview cannot both be false (use --no-glb)")
        out["glb"] = glb
    return out


def say(msg):
    try:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} watch: {msg}", flush=True)
    except Exception:
        pass


def build_id(*parts):
    """'son-hai-kinh', 'phuong-hoang' -> 'son-hai-kinh-phuong-hoang' (a valid build id, at most 64 characters)."""
    raw = "-".join(re.sub(r"[^A-Za-z0-9._-]+", "-", p).strip("-._") for p in parts if p)
    raw = re.sub(r"-{2,}", "-", raw).strip("-._")[:64].rstrip("-._")
    return raw if client.BUILD_ID.match(raw or "") else None


def bad_dir(d):
    """Why a watched folder is refused (absolute, a drive, '..'), else None: it must stay inside out/<project>/."""
    s = str(d or "").strip()
    if not s or os.path.isabs(s) or re.match(r"^(?:[A-Za-z]:|[\\/])", s):
        return "must be a folder relative to out/<project>/"
    if ".." in re.split(r"[\\/]+", s):
        return "must not contain '..'"
    return None


def is_link(path):
    """A symlink or a Windows junction (never followed: it may lead out of the project folder)."""
    try:
        if os.path.islink(path):
            return True
        isj = getattr(os.path, "isjunction", None)
        return bool(isj and isj(path))
    except OSError:
        return True


def find_blender(explicit=None):
    """--blender, else tools/blender/blender.py find() (FILM_BLENDER, PATH, Program Files), else None."""
    if explicit:
        return explicit if os.path.isfile(explicit) or shutil.which(explicit) else None
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("film_blender_for_watch", BLENDER_PY)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        path, _ = mod.find()
        return path
    except Exception:
        return shutil.which("blender")


def mp4_duration(path):
    try:
        import review
        return review.mp4_duration(path)
    except Exception:
        return None


def glb_stats(path):
    try:
        import review
        return review.glb_stats(path) or {}
    except Exception:
        return {}


def load_rules(extra=None):
    """The watcher's path rules: `extra` first (review-models merges watch.json rules here: dicts with "match" or a
    compiled "re"), then the `watch` rules of tools/review/pipelines.json. -> [rule] with "re" compiled."""
    rules = []
    for i, r in enumerate(extra or []):
        if not isinstance(r, dict):
            continue
        rule = dict(r)
        if "re" not in rule:
            try:
                rule["re"] = re.compile(str(r.get("match")), re.I)
            except (re.error, TypeError, ValueError, OverflowError, RecursionError):
                client.warn_once(f"watch rule {i}: bad regex dropped")
                continue
        rules.append(rule)
    return rules + client.load_pipelines()["watch"]


def classify(rel, project, rules=None, episode=None):
    """Route one path (relative to out/<project>/, '/'-separated) by the first matching rule -> {build, title, kind,
    asset, episode, shot, pipeline, step, section, folder, video_kind, engine, label, slug_folder, glb, slug}, or None
    (no rule, or a `skip` rule). Asset builds are <project>-<asset> in the shared tree folder _chung/<section>/<asset>;
    other builds use the rule's `build` template ({project}, {episode}, {shot}, {item}, {section})."""
    rel = str(rel).replace("\\", "/").lstrip("/")
    for rule in rules if rules is not None else load_rules():
        m = rule["re"].search(rel)
        if not m:
            continue
        if rule.get("skip"):
            return None
        g = {k: v for k, v in m.groupdict().items() if v}
        raw_asset = g.get("asset")
        asset = client.slug(raw_asset) if raw_asset else None
        ep = (g.get("episode") or "").lower() or None
        shot = (g.get("shot") or "").lower() or None
        section = rule.get("section") or "khac"
        item = g.get("item") or ""
        tpl = rule.get("build") or ("{project}-{asset}" if asset else "{project}-{episode}-{section}")
        try:
            raw = tpl.format(project=project, asset=asset or "", episode=ep or episode or "", shot=shot or "",
                             item=item, section=section)
        except (KeyError, IndexError, ValueError):
            continue
        bid = build_id(*raw.split("-"))
        if not bid:
            return None
        pipe = rule.get("pipeline")
        if asset:
            pipes = client.load_pipelines()["pipelines"] if pipe else {}
            folder = client.place_folder(None, (pipes.get(pipe) or {}).get("section", section), asset)
        else:
            folder = client.place_folder(ep or episode, section, shot or (client.slug(item) if item else None))
        parts = rel.split("/")
        if rule.get("slug_folder"):
            label_parts = parts[2:]
        else:
            idx = next((i for i, x in enumerate(parts[:-1]) if x in ANCHORS), None)
            label_parts = parts[idx + 1:] if idx is not None else parts[-1:]
        label = os.path.splitext("/".join(label_parts) or parts[-1])[0][:200]
        return {"build": bid, "kind": rule.get("kind") or ("model" if asset else "render"), "asset": asset,
                "episode": ep, "shot": shot, "pipeline": pipe, "step": rule.get("step"), "section": section,
                "folder": folder, "video_kind": rule.get("video_kind"), "engine": rule.get("engine"),
                "label": label, "slug_folder": bool(rule.get("slug_folder")), "glb": bool(rule.get("glb")),
                "slug": raw_asset if rule.get("slug_folder") else None, "item": item or None}
    return None


class Unit:
    """One build: an asset (characters/<slug>, concepts, Hunyuan meshes, turntables ... of one slug), a shot of
    renders3d, or an episode folder (concept sheets, clips). items: (path, kind, seq, classification) of this scan."""

    def __init__(self, bid, title, kind, root, folders, tags, slug=None):
        self.bid, self.title, self.kind, self.root, self.folders = bid, title, kind, root, folders
        self.tags, self.slug = tags, slug
        self.asset = self.pipeline = self.folder = None
        self.items = []
        self.cls = None                # the classification of the file being published (publish_glb reads it)


class Watcher:
    def __init__(self, project, *, episode=None, dirs=None, out_root=None, state_file=None, make_review=None,
                 blender=None, glb=True, max_glb_mb=60.0, decimate=None, since=12.0, clock=time.time,
                 runner=subprocess.run, registry=None, probe=None):
        self.project, self.episode = project, episode
        self.probe = probe             # () -> is the review server up? default client.server_up (real client only)
        self._up = None                # the answer of this scan
        self.root = os.path.abspath(out_root or client.lab_out(project))
        self.real_root = os.path.realpath(self.root)
        self.dirs = list(dirs) if dirs else list(DEFAULT_DIRS) + [f"{episode or '*'}/{d}" for d in EPISODE_DIRS]
        for d in [d for d in self.dirs if bad_dir(d)]:
            say(f"--dir {d!r} skipped: {bad_dir(d)}")
            self.dirs.remove(d)
        self.state_file = state_file or client.lab_out("_review", f"watch-{project}.json")
        self.make_review = make_review     # (bid, title, kind, tags) -> a review; default client.Review (below)
        self.rules = load_rules()
        self.blender_arg, self.blender = blender, None
        self.glb, self.max_glb_mb, self.decimate = glb, max_glb_mb, decimate
        self.since, self.clock, self.runner = since, clock, runner
        self.labels = ((registry if registry is not None else client.load_registry()).get("subject") or {}).get(
            "values") or {}
        self.reviews = {}
        self.prev = {}                 # path -> (size, mtime) of the previous scan: a file must look the same twice
        self.prev_seq = {}             # folder -> (frames, newest mtime) of the previous scan (a possible sequence)
        self.state = self.load()

    # ------------------------------------------------------------------ state
    def load(self):
        try:
            with open(self.state_file, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("files"), dict):
                d.setdefault("blends", {})
                d["first"] = False
                return d
        except (OSError, ValueError):
            pass
        return {"files": {}, "blends": {}, "first": True}

    def save(self):
        os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
        tmp = self.state_file + ".part"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in self.state.items() if k != "first"}, f)
        os.replace(tmp, self.state_file)

    # ------------------------------------------------------------------ what to watch
    def inside(self, path):
        """True when path is no link and its real path stays under the real out/<project>/ folder."""
        if is_link(path):
            return False
        real = os.path.realpath(path)
        return real == self.real_root or real.startswith(self.real_root.rstrip(os.sep) + os.sep)

    def watched_dirs(self):
        out = []
        for d in self.dirs:
            if "*" in d:
                import glob
                found = sorted(p for p in glob.glob(os.path.join(self.root, d)) if os.path.isdir(p))
            else:
                found = [os.path.join(self.root, d)] if os.path.isdir(os.path.join(self.root, d)) else []
            out += [p for p in found if self.inside(p)]
        return out

    def classify(self, path):
        return classify(self.rel(path), self.project, self.rules, self.episode)

    def unit_for(self, units, cls, folder):
        """The Unit of a classification (created on first sight); a slug folder (characters/locations) always wins
        the unit's kind, tags and home folder (its .blend is exported from there)."""
        u = units.get(cls["build"])
        asset = cls["asset"]
        if u is None:
            u = units[cls["build"]] = Unit(cls["build"], self.title_of(cls), cls["kind"], self.root, [], {},
                                           slug=None)
            u.tags = self.tags_of(cls)
        if cls["slug_folder"] and not u.slug:
            u.slug, u.kind, u.tags = cls["slug"], cls["kind"], self.tags_of(cls)
            u.folders.insert(0, folder)
        elif folder not in u.folders:
            u.folders.append(folder)
        u.asset = u.asset or asset
        u.pipeline = u.pipeline or cls["pipeline"]
        u.folder = u.folder if (u.folder and not cls["slug_folder"]) else cls["folder"]
        return u

    def title_of(self, cls):
        if cls["asset"]:
            slug = cls["asset"]
            return self.labels.get(slug) or slug.replace("-", " ").replace("_", " ").capitalize()
        ep = (cls["episode"] or self.episode or "").upper()
        if cls["shot"]:
            return f"{cls['shot'].upper()} · renders3d"
        names = {"concept": "Concept", "video": "Video", "sinh-vat": "Phôi mesh", "boi-canh": "Style frames"}
        if cls["section"] in names:
            return f"{names[cls['section']]} · {ep}" if ep else names[cls["section"]]
        return f"{cls['item'] or cls['build']} · renders3d"

    def tags_of(self, cls):
        tags = {"kind": cls["kind"], "engine": cls["engine"] or "blender", "project": self.project}
        if cls["kind"] in ("concept", "clip", "image") and not cls["engine"]:
            tags.pop("engine")
        if cls["asset"]:
            tags["subject"] = cls["asset"]
            if cls["slug_folder"]:
                tags["stage"] = "lookdev"
        ep = cls["episode"] or self.episode
        if ep:
            tags["episode"] = ep
        if cls["shot"]:
            tags["shot"] = cls["shot"]
        return tags

    def units(self):
        """The builds of this scan: every file of the watched folders routed by the rules (classify), plus one unit
        per characters/<slug> and locations/<slug> folder (a .blend alone is exported too)."""
        units = {}
        for d in self.watched_dirs():
            if os.path.basename(d) in SLUG_DIRS:
                try:
                    subs = sorted(e for e in os.listdir(d) if not e.startswith(".")
                                  and os.path.isdir(os.path.join(d, e)) and self.inside(os.path.join(d, e)))
                except OSError:
                    subs = []
                for e in subs:
                    cls = classify(f"{self.rel(os.path.join(d, e))}/_", self.project, self.rules, self.episode)
                    if cls and cls["slug_folder"]:
                        self.unit_for(units, cls, os.path.join(d, e))
            for path, kind, seq in self.files(d):
                cls = self.classify(path)
                if not cls or (kind == "glb" and not cls["glb"]):
                    continue
                if os.path.basename(d) in SLUG_DIRS and cls["slug_folder"]:
                    home = os.path.join(d, self.rel(path).split("/")[1])
                else:
                    home = d
                self.unit_for(units, cls, home).items.append((path, kind, seq, cls))
        return [units[k] for k in sorted(units)]

    def files(self, folder):
        """(path, kind, seq) of the images and videos under folder, frame sequences and pass folders left out (and
        links, and whatever leads outside out/<project>/). seq: (folder, frames, newest mtime) for a numbered frame
        in a folder with fewer than SEQUENCE_MIN of them (it may be a sequence still being rendered), else None."""
        out = []
        if not self.inside(folder):
            return out
        for cur, dirs, names in os.walk(folder):
            dirs[:] = sorted(x for x in dirs if not SKIP_DIRS.match(x) and self.inside(os.path.join(cur, x)))
            frames = [n for n in names if FRAME.search(n)]
            if len(frames) >= SEQUENCE_MIN:
                continue                                         # a frame sequence: its images are not steps
            seq = None
            if frames:
                newest = 0.0
                for n in frames:
                    try:
                        newest = max(newest, os.stat(os.path.join(cur, n)).st_mtime)
                    except OSError:
                        pass
                seq = (cur, len(frames), newest)
            for n in sorted(names):
                ext = os.path.splitext(n)[1].lower()
                kind = "image" if ext in IMAGES else "video" if ext in VIDEOS else "glb" if ext in MODELS else None
                path = os.path.join(cur, n)
                if kind and self.inside(path):
                    out.append((path, kind, seq if n in frames else None))
        return out

    def blends(self, unit):
        """The newest <slug>.blend / <slug>_vNN.blend directly in the slug folder, or None."""
        if not unit.slug:
            return None
        folder = unit.folders[0]
        pat = re.compile(r"^" + re.escape(unit.slug) + r"(?:_v\d+)?\.blend$", re.I)
        try:
            found = [os.path.join(folder, n) for n in os.listdir(folder) if pat.match(n)]
        except OSError:
            return None
        found = [p for p in found if os.path.isfile(p)]
        return max(found, key=lambda p: os.path.getmtime(p)) if found else None

    # ------------------------------------------------------------------ one scan
    def review(self, unit):
        rv = self.reviews.get(unit.bid)
        if rv is None:
            if self.make_review is not None:
                rv = self.make_review(unit.bid, unit.title, unit.kind, unit.tags)
            else:
                rv = client.Review(unit.bid, unit.title, unit.kind, project=self.project, tags=unit.tags, append=True,
                                   folder=unit.folder, asset=unit.asset, pipeline=unit.pipeline)
            self.reviews[unit.bid] = rv
        return rv

    def rel(self, path):
        return os.path.relpath(path, self.root).replace("\\", "/")

    def server_up(self):
        """Is the review server there? Asked at most once per scan. A Watcher with make_review (a test's fake
        reviews) and no probe counts as up."""
        if self.probe is None and self.make_review is not None:
            return True
        if self._up is None:
            try:
                self._up = bool((self.probe or client.server_up)())
            except Exception:
                self._up = False
            if not self._up and not getattr(self, "_down_said", False):
                say("the review server does not answer: videos wait (no poster/proxy is encoded meanwhile)")
            self._down_said = not self._up
        return self._up

    def key_kw(self, rv, unit, path):
        """{"key": ...} for a review that takes idempotency keys (client.Review), else {}: the same file state
        (build, path, size, mtime) is one event on the server however often it is sent."""
        if getattr(rv, "idempotent", False) is not True:
            return {}
        try:
            st = os.stat(path)
        except OSError:
            return {}
        return {"key": client.event_key(unit.bid, self.rel(path), st.st_size, st.st_mtime_ns)}

    def scan(self):
        """One pass over every unit. -> {"published": n, "exported": n, "pending": n}. A new or changed file is
        published on the scan after the one that first saw it with this size and mtime (settled)."""
        now = self.clock()
        first = self.state.get("first", False)          # cleared only once a scan's state is saved
        cutoff = now - self.since * 3600 if first else None
        files, budget = self.state["files"], MAX_PER_SCAN
        self._up = None
        report = {"published": 0, "exported": 0, "pending": 0}
        seen, seen_seq = {}, {}
        for unit in self.units():
            posted = 0
            for path, kind, seq, cls in unit.items:
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                key = self.rel(path)
                sig = [st.st_mtime, st.st_size]
                seen[key] = (st.st_size, st.st_mtime)
                if seq:
                    seen_seq[seq[0]] = seq[1:]
                old = files.get(key)
                if old and old[:2] == sig and old[2]:
                    continue                                  # published already
                if cutoff is not None and st.st_mtime < cutoff:
                    files[key] = sig + [True]                 # first run: old work is only marked as seen
                    continue
                if now - st.st_mtime < SETTLE or self.prev.get(key) != seen[key]:
                    report["pending"] += 1                    # still written, or not seen like this before
                    continue
                if seq and (self.prev_seq.get(seq[0]) != seq[1:] or now - seq[2] < SEQ_SETTLE):
                    report["pending"] += 1                    # maybe a sequence that is still rendering
                    continue
                if budget <= 0 or (kind == "video" and not self.server_up()):
                    report["pending"] += 1                    # no server: an mp4 waits (no ffmpeg for nothing)
                    continue
                budget -= 1
                ok = self.publish(unit, path, kind, None, cls)
                files[key] = sig + [bool(ok)]
                if ok:
                    posted += 1
                else:
                    report["pending"] += 1
            if self.glb and unit.slug:
                done = self.export_if_saved(unit, now, first)
                report["exported"] += done
                posted += done
            if posted:
                report["published"] += posted
                self.review(unit).done(f"{posted} file mới")
        self.prev, self.prev_seq = seen, seen_seq
        self.save()
        self.state.pop("first", None)
        return report

    def publish(self, unit, path, kind, folder=None, cls=None):
        """One settled file: an image is a step (asset + pipeline step of its rule), an mp4 a video (#82; a review
        without video() gets a render), a rule's GLB goes to self.publish_glb(unit, path, label) when the Watcher has
        it (review-models; unit.cls holds the classification) else a GLB step."""
        cls = cls or self.classify(path) or {}
        rv = self.review(unit)
        label = cls.get("label") or os.path.splitext(os.path.basename(path))[0]
        step_kw = {k: v for k, v in (("asset", cls.get("asset")), ("pipeline_step", cls.get("step"))) if v}
        key_kw = self.key_kw(rv, unit, path)
        if kind == "image":
            return rv.step(label, image=path, **step_kw, **key_kw)
        if kind == "glb":
            unit.cls = cls
            if hasattr(self, "publish_glb"):
                return self.publish_glb(unit, path, label)
            return rv.step(label, glb=path, stats=dict(glb_stats(path), glb_bytes=os.path.getsize(path)), **step_kw,
                           **key_kw)
        if hasattr(rv, "video"):
            return rv.video(path, label, shot=cls.get("shot"), video_kind=cls.get("video_kind"),
                            asset=cls.get("asset"), pipeline_step=cls.get("step"), engine=cls.get("engine"),
                            episode=cls.get("episode"), **key_kw)
        return rv.render(label, video=path, duration=mp4_duration(path), engine="blender", **key_kw)

    # ------------------------------------------------------------------ .blend -> GLB (review-models)
    def glb_opt(self, key):
        """watch.json `glb` options and the CLI flags (main() sets self.glb_opts), else GLB_DEFAULTS."""
        return (getattr(self, "glb_opts", None) or {}).get(key, GLB_DEFAULTS[key])

    def export_if_saved(self, unit, now, first):
        blend = self.blends(unit)
        if not blend:
            return 0
        try:
            st = os.stat(blend)
        except OSError:
            return 0
        key = self.rel(blend)
        rec = self.state["blends"].get(key) or {}
        if rec.get("mtime") == st.st_mtime and rec.get("posted"):
            return 0
        if first and st.st_mtime < now - self.since * 3600:
            self.state["blends"][key] = {"mtime": st.st_mtime, "posted": True}
            return 0
        if now - st.st_mtime < BLEND_SETTLE:
            return 0
        rv = self.review(unit)
        if rec.get("mtime") != st.st_mtime or not rec.get("glb") or not os.path.isfile(rec["glb"]):
            res = self.export(unit, blend, rv, skip_if=rec.get("fingerprint"))
            if res is UNCHANGED:                 # saved again, nothing visible changed: no export, no step (#84)
                rec = dict(rec, mtime=st.st_mtime, posted=True)
                rec.pop("failed", None)
                self.state["blends"][key] = rec
                return 0
            if not res:
                self.state["blends"][key] = dict(rec, mtime=st.st_mtime, posted=True, failed=True)
                return 0
            sha = _sha256(res["full"])
            if sha and sha == rec.get("sha"):    # the same GLB bytes as the last export: remove the new files
                for p in res["files"]:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                self.state["blends"][key] = dict(rec, mtime=st.st_mtime, posted=True,
                                                 fingerprint=res.get("fingerprint") or rec.get("fingerprint"))
                say(f"{os.path.basename(blend)}: same GLB as the last export, not published again")
                return 0
            rec = {"mtime": st.st_mtime, "glb": res["step"], "full": res["full"] if res["full_kept"] else None,
                   "preview": res["preview"], "mesh": res["mesh"], "stats": res["stats"], "posted": False,
                   "fingerprint": res.get("fingerprint"), "sha": sha}
            self.state["blends"][key] = rec
        extra = {}
        if rec.get("stats") and os.path.isfile(rec["stats"]):
            try:
                with open(rec["stats"], encoding="utf-8") as f:
                    js = json.load(f)
                extra = {k: v for k, v in js.items() if k in ("verts", "faces", "decimate", "fingerprint", "lod")}
                if (js.get("dropped") or {}).get("hair_curves"):
                    extra["dropped"] = {"hair_curves": js["dropped"]["hair_curves"]}
            except (OSError, ValueError):
                pass
        elif os.path.isfile(rec["glb"] + ".json"):
            try:
                with open(rec["glb"] + ".json", encoding="utf-8") as f:
                    extra = {k: v for k, v in json.load(f).items() if k in ("verts", "faces", "decimate")}
            except (OSError, ValueError):
                pass
        preview = rec.get("preview") if rec.get("preview") and os.path.isfile(rec["preview"]) else None
        full = rec.get("full") or (None if preview else rec["glb"])
        ok = self.publish_step_glb(rv, f"{os.path.basename(blend)} · GLB", full, preview, rec.get("mesh"), extra)
        rec["posted"] = bool(ok)
        return 1 if ok else 0

    def publish_step_glb(self, rv, label, full, preview, mesh, extra):
        """glbstep.publish_glb: preview as the step's GLB, the full file as stats.full_glb, the sidecar as stats.mesh."""
        gs = load_glbstep()
        if gs is None:                           # tools/review/glbstep.py missing: the plain step of old
            path = preview or full
            return rv.step(os.path.basename(label), glb=path, stats=dict(glb_stats(path), **extra))
        if full is None:                         # --no-full: only the light copy
            return gs.publish_glb(rv, label, preview, sidecar=mesh if mesh and os.path.isfile(mesh) else None,
                                  make_sidecar=False, extra_stats=extra)
        return gs.publish_glb(rv, label, full, preview=preview, sidecar=mesh if mesh and os.path.isfile(mesh) else None,
                              make_sidecar=False, extra_stats=extra)

    def publish_glb(self, unit, path, label):
        """A .glb that a watch rule routes (hunyuan3d-tests/<asset>/*.glb, ...): glbstep with a mesh sidecar and, when
        it is heavier than glb.preview_tris and Blender is found, a light preview made by web_glb.py export."""
        rv = self.review(unit)
        cls = getattr(unit, "cls", None) or getattr(self, "cls", None) or {}    # the rule's asset + pipeline step (review-core)
        step_kw = {k: v for k, v in (("asset", cls.get("asset")), ("pipeline_step", cls.get("step"))) if v}
        step_kw.update(self.key_kw(rv, unit, path))
        light = None
        try:
            if self.glb_opt("preview") and self.glb_opt("preview_from_glb"):
                gs = load_glbstep()
                info = gs.web_glb().inspect(path, sample=1000) if gs else None
                if info and info["rendered_tris"] > self.glb_opt("preview_tris"):
                    if self.blender is None:
                        self.blender = find_blender(self.blender_arg) or ""
                    if self.blender:
                        folder = rv.media_dir()
                        out = os.path.join(folder, os.path.splitext(os.path.basename(path))[0] + "_preview.glb")
                        k = 2
                        while os.path.exists(out):
                            out = os.path.join(folder, f"{os.path.splitext(os.path.basename(path))[0]}_preview-{k}.glb")
                            k += 1
                        cmd = [sys.executable, WEB_GLB, "export", path, "--out", out, "--preview", "--no-mesh-report",
                               "--max-tris", str(self.glb_opt("preview_tris")), "--blender", self.blender,
                               "--compress", "draco" if self.glb_opt("draco") else "none"]
                        r = self.runner(cmd, capture_output=True, timeout=EXPORT_TIMEOUT, cwd=folder)
                        light = out if r.returncode == 0 and os.path.isfile(out) else None
        except Exception as e:
            say(f"preview of {os.path.basename(path)} skipped ({type(e).__name__}: {e})")
        gs = load_glbstep()
        if gs is None:
            return rv.step(label, glb=path, stats=glb_stats(path), **step_kw)
        return gs.publish_glb(rv, label, path, preview=light, **step_kw)

    def export(self, unit, blend, rv, skip_if=None):
        """Headless Blender exports blend into the build's media folder (no copy): the full GLB, its light preview
        and the mesh sidecar in one run. -> {"step", "full", "full_kept", "preview", "mesh", "stats", "files",
        "fingerprint"}, UNCHANGED (the content fingerprint is still skip_if) or None."""
        if self.blender is None:
            self.blender = find_blender(self.blender_arg) or ""
        if not self.blender:
            say(f"no Blender found (FILM_BLENDER or --blender): {os.path.basename(blend)} not exported")
            return None
        folder = rv.media_dir()
        stem = base = f"{unit.slug}-{time.strftime('%Y%m%d-%H%M%S', time.localtime(self.clock()))}"
        k = 2
        while any(os.path.lexists(os.path.join(folder, stem + s)) for s in (".glb", ".glb.json", "_preview.glb",
                                                                            "_mesh.json", "-lite.glb")):
            stem, k = f"{base}-{k}", k + 1                 # never overwrite an earlier export of the same second
        key = f"watch-glb-{stem}"[:100]
        rv.job("blender", "running", 0.0, message=f"xuất GLB {os.path.basename(blend)}", job=key)
        t0 = time.monotonic()
        ratio = self.decimate
        want_preview, want_full = self.glb_opt("preview"), self.glb_opt("full")
        full = os.path.join(folder, stem + ".glb")
        preview = os.path.join(folder, stem + "_preview.glb") if want_preview else None
        mesh = os.path.join(folder, stem + "_mesh.json")
        motion = os.path.join(os.path.dirname(blend), os.path.splitext(os.path.basename(blend))[0] + "_motion.json")
        motion = motion if os.path.isfile(motion) and self.inside(motion) else None
        out = self.run_export(blend, full, ratio, preview=preview, mesh=mesh, skip_if=skip_if, motion=motion)
        if out is UNCHANGED:
            rv.job("blender", "done", 1.0, gpu_s=round(time.monotonic() - t0, 1), message="GLB không đổi", job=key)
            say(f"{os.path.basename(blend)}: saved again, the content did not change: not exported")
            return UNCHANGED
        if out and ratio is None and self.max_glb_mb and os.path.getsize(out) > self.max_glb_mb * 2 ** 20:
            size_mb = os.path.getsize(out) / 2 ** 20
            ratio = max(0.05, min(0.9, self.max_glb_mb / size_mb * 0.85))
            say(f"{os.path.basename(out)} is {size_mb:.0f} MB > {self.max_glb_mb:g} MB: decimating to {ratio:.2f}")
            small = self.run_export(blend, os.path.join(folder, stem + "-lite.glb"), ratio)
            if small and small is not UNCHANGED:
                for p in (out, out + ".json"):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                out = small
        gpu = round(time.monotonic() - t0, 1)
        if not out:
            rv.job("blender", "failed", gpu_s=gpu, message="xuất GLB lỗi", job=key)   # a fixed category: public page
            return None
        rv.job("blender", "done", 1.0, gpu_s=gpu, message="GLB xong", job=key)
        say(f"exported {os.path.basename(blend)} -> {os.path.basename(out)} ({os.path.getsize(out) / 2 ** 20:.1f} MB)")
        stats = full + ".json" if os.path.isfile(full + ".json") else out + ".json"
        fp = None
        try:
            with open(stats, encoding="utf-8") as f:
                fp = json.load(f).get("fingerprint")
        except (OSError, ValueError):
            pass
        preview = preview if preview and os.path.isfile(preview) else None
        kept = bool(want_full or not preview)
        files = [p for p in (out, preview, mesh, stats) if p and os.path.isfile(p)]
        if not kept and os.path.isfile(out):            # --no-full: the full GLB was only needed for the sidecar
            try:
                os.remove(out)
            except OSError:
                pass
        return {"step": preview or out, "full": out, "full_kept": kept, "preview": preview,
                "mesh": mesh if os.path.isfile(mesh) else None, "stats": stats, "files": files, "fingerprint": fp}

    def run_export(self, blend, out, ratio, *, preview=None, mesh=None, skip_if=None, motion=None):
        """One background Blender run (CPU, no render; cwd = the output folder) of bpy_export_glb.py. -> out, UNCHANGED
        or None."""
        cmd = [self.blender, "-b", "--factory-startup", blend, "--python-exit-code", "1", "-P", EXPORT_SCRIPT, "--",
               out]
        if ratio is not None and ratio < 1:
            cmd += ["--decimate", f"{ratio:.3f}"]
        if preview:
            cmd += ["--preview", preview, "--max-tris", str(int(self.glb_opt("preview_tris"))),
                    "--draco" if self.glb_opt("draco") else "--no-draco"]
        if mesh:
            cmd += ["--mesh-report", mesh]
        cmd += ["--animations", str(self.glb_opt("animations"))]
        if skip_if:
            cmd += ["--skip-if", str(skip_if)]
        if motion:
            cmd += ["--motion", motion]
        try:
            r = self.runner(cmd, capture_output=True, timeout=EXPORT_TIMEOUT, cwd=os.path.dirname(out))
        except (OSError, subprocess.SubprocessError) as e:
            say(f"Blender export failed ({type(e).__name__}: {e})")
            return None
        if skip_if and not r.returncode and not os.path.isfile(out):
            try:
                with open(out + ".json", encoding="utf-8") as f:
                    note = json.load(f)
                if isinstance(note, dict) and note.get("unchanged"):
                    try:
                        os.remove(out + ".json")            # closed first (Windows)
                    except OSError:
                        pass
                    return UNCHANGED
            except (OSError, ValueError):
                pass
        if r.returncode or not os.path.isfile(out):
            tail = (r.stderr or b"")[-600:]
            say(f"Blender export failed (exit {r.returncode}): "
                f"{tail.decode('utf-8', 'replace') if isinstance(tail, bytes) else tail}")
            return None
        return out

    def run(self, interval):
        say(f"watching {self.root} ({', '.join(self.dirs)}) every {interval:g} s; state {self.state_file}")
        while True:
            t0 = time.monotonic()
            try:
                r = self.scan()
                if r["published"] or r["exported"]:
                    say(f"published {r['published']} (GLB {r['exported']}); {r['pending']} waiting")
            except Exception as e:              # never exit on one bad scan
                say(f"scan failed: {type(e).__name__}: {e}")
            time.sleep(max(0.5, interval - (time.monotonic() - t0)))


def apply_config(a, cfg):
    """CLI flags win over watch.json, watch.json over the defaults. Sets a.dir/since/interval/max_glb_mb/decimate;
    -> the glb options for Watcher.glb_opts. Raises ConfigError on a bad flag value."""
    glb = dict(GLB_DEFAULTS, **(cfg.get("glb") or {}))
    if a.dir is None and cfg.get("dirs"):
        a.dir = list(cfg["dirs"])
    a.since = a.since if a.since is not None else cfg.get("since", 12.0)
    a.interval = a.interval if a.interval is not None else cfg.get("interval", 5.0)
    a.max_glb_mb = a.max_glb_mb if a.max_glb_mb is not None else glb["max_glb_mb"]
    a.decimate = a.decimate if a.decimate is not None else glb["decimate"]
    if a.no_preview:
        glb["preview"] = False
    if a.no_full:
        glb["full"] = False
    if a.no_draco:
        glb["draco"] = False
    if a.preview_tris is not None:
        if a.preview_tris < 1000:
            raise ConfigError("--preview-tris must be >= 1000")
        glb["preview_tris"] = a.preview_tris
    if not glb["full"] and not glb["preview"]:
        raise ConfigError("--no-full and --no-preview together publish nothing (use --no-glb)")
    return glb


def main(argv=None):
    p = argparse.ArgumentParser(prog="watch.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("project")
    p.add_argument("--episode", default=None)
    p.add_argument("--dir", action="append", default=None,
                   help="folder relative to out/<project>/ (repeatable; no absolute path, no '..')")
    p.add_argument("--interval", type=float, default=None, help="seconds between scans (default 5)")
    p.add_argument("--since", type=float, default=None, help="first run: files of the last N hours (default 12)")
    p.add_argument("--blender", default=None)
    p.add_argument("--no-glb", action="store_true")
    p.add_argument("--max-glb-mb", type=float, default=None, help="decimate a full GLB larger than this (default 60)")
    p.add_argument("--decimate", type=float, default=None)
    p.add_argument("--once", action="store_true")
    p.add_argument("--config", default=None, help="watch.json relative to out/<project>/ (default watch.json if present)")
    p.add_argument("--no-preview", action="store_true", help="no light <stem>_preview.glb")
    p.add_argument("--no-full", action="store_true", help="publish only the light preview (no full GLB)")
    p.add_argument("--preview-tris", type=int, default=None, help="rendered-triangle budget of the preview (300000)")
    p.add_argument("--no-draco", action="store_true", help="preview without Draco compression")
    a = p.parse_args(argv)
    if not client.BUILD_ID.match(a.project) or (a.episode and not client.BUILD_ID.match(a.episode)):
        print("watch: refused: project/episode must be folder names ([A-Za-z0-9][A-Za-z0-9._-]*)", file=sys.stderr)
        return 2
    for d in a.dir or []:
        if bad_dir(d):
            print(f"watch: refused: --dir {d!r} {bad_dir(d)}", file=sys.stderr)
            return 2
    if a.decimate is not None and not 0.01 <= a.decimate <= 1:
        print("watch: refused: --decimate must be 0.01..1", file=sys.stderr)
        return 2
    root = os.path.abspath(client.lab_out(a.project))
    try:
        cfg = load_config(root, a.config or "watch.json", explicit=bool(a.config)) if os.path.isdir(root) else {}
        glb_opts = apply_config(a, cfg)
    except ConfigError as e:
        print(f"watch: refused: {e}", file=sys.stderr)
        return 2
    w = Watcher(a.project, episode=a.episode, dirs=a.dir, blender=a.blender, glb=not a.no_glb,
                max_glb_mb=a.max_glb_mb, decimate=a.decimate, since=a.since)
    if not os.path.isdir(w.root):
        print(f"watch: refused: no folder {w.root}", file=sys.stderr)
        return 2
    w.glb_opts = glb_opts
    if cfg.get("rules"):
        merge = globals().get("load_rules")
        if callable(merge):
            w.rules = merge(cfg["rules"])
        else:
            say("watch.json rules need the watch rule engine (load_rules): ignored on this version")
    if a.once:                         # two scans: a file is published once it looked the same twice
        r1 = w.scan()
        time.sleep(SETTLE)
        r = w.scan()
        r["published"] += r1["published"]
        r["exported"] += r1["exported"]
        say(f"published {r['published']} (GLB {r['exported']}); {r['pending']} waiting")
        return 0
    try:
        w.run(max(1.0, a.interval))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
