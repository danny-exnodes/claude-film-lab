"""Publish build/render progress to the Film Lab review server (tools/review/server.py). Standard library only.

Runs on the host (Windows or Linux, Python 3.10+) and inside Blender's Python 3.13:

    from client import Review                      # or load tools/review/client.py by path
    rv = Review("giot-demo", "Giọt", "demo", project="lab", expected_steps=10,
                tags={"engine": "blender", "look": "toon-ink", "episode": "q01t03", "subject": "giot"})
    rv.step("body", glb="out/step_01.glb", stats={"verts": 930})
    rv.step("concept 2/4", image="out/c2.png", meta={"prompt": "...", "seed": 42, "model": "qwen-image-2512",
                                                     "sampler_steps": 30, "seconds": 135.2, "item": 2, "items": 4})
    rv.progress(0.4, "frame 48/120")
    rv.job("blender", "running", progress=0.4, message="frame 48/120", step=48, steps=120)
    rv.render("beauty", video="out/beauty.mp4", frames=120, fps=24, duration=5.0)
    rv.video("out/son-hai-kinh/q01t03/clips/q01t03_s21_h3_v02.mp4")      # the project's Video section (#82)
    rv.done()                                       # or rv.fail("why")

Project tree and asset pages (#80 #81): Review(..., folder="q01t03/sinh-vat/huy", asset="huy",
pipeline="creature-blender", pipeline_step="mesh") and step(..., asset=, pipeline_step=); rv.archive();
rv.mark(project, asset, step, "approved", file=...). video(): shot/version/engine/kind/asset are read from the path
(video_meta), duration/size/fps from the mp4 (mp4_info), a poster (middle frame, 640 px JPEG) and, above 720p, a 720p
proxy are made with ffmpeg (FILM_FFMPEG, else PATH; CPU libx264, low priority; FILM_FFMPEG=off or
FILM_REVIEW_PROXY=off to skip); an old server that does not know `video` gets the same file as a `render`.

Files given to step()/render() are copied into <media>/<build>/ (never overwritten: a different file with the same
name gets a -2, -3 ... suffix; Review(link=True) hard-links files that never change), then the event is POSTed to
FILM_REVIEW_URL (default http://127.0.0.1:8791/ingest/event). <media> is FILM_REVIEW_MEDIA, else out/_review/media
of the lab's MAIN checkout (main_checkout(): from a git worktree too, so client and server always agree; review.py up
mounts the same folder).
A large PNG/WebP image is published as a JPEG preview (1280 px, q82, preview.py; needs Pillow, else the original goes).

Tags (tags.json, README "Chip"): {group: value or [values]}; values are normalised to slugs ("Q01T03" -> "q01t03");
an unknown group or value only prints a warning (never an error, never raises); a value that cannot be a slug is dropped.

Every POST carries the header X-Film-Review: 1 (the server refuses a POST without it: a web page cannot send it
cross-origin, so DNS rebinding cannot write). Text fields are scrubbed before they leave (an absolute path becomes its
base name; the server scrubs again): the dashboard is public.

Offline-safe: every call returns True/False and never raises into the caller. A request waits at most 2 s; after a
timeout the client stays quiet for 15 s (progress/job/step events are skipped; build, render, done and fail are
always tried) so a render never slows down because the review server is gone.

Re-sent events (#156): step(), render() and video() take key= (an idempotency key, [A-Za-z0-9._:-]{8,128}, sent as
the header X-Film-Review-Key): the server stores the same key of one build and event type once, so a publisher that
sends again after a timeout (the watcher) never doubles a step; an older server ignores the header. video() keeps the
poster and 720p proxy it made for a file (same path, size and mtime) while the Review object lives: a retry after a
failed POST does not run ffmpeg again. server_up() asks the ingest port's /ingest/health.

Env: FILM_REVIEW_URL (base URL of the ingest port; "off" disables publishing), FILM_REVIEW_MEDIA (media folder),
FILM_REVIEW_PREVIEW=off (publish images as they are), FILM_FFMPEG (ffmpeg for posters/proxies; "off": none),
FILM_REVIEW_PROXY=off (no 720p proxy).
"""
import functools
import hashlib
import struct
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(os.path.dirname(HERE))
DEFAULT_URL = "http://127.0.0.1:8791"
BUILD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
TIMEOUT = 2.0
QUIET_AFTER_TIMEOUT = 15.0
ALWAYS = ("build", "render", "done", "fail", "video", "mark")
TEXT_FIELDS = {"title": 200, "label": 200, "message": 500, "project": 100, "engine": 60, "prompt": 2000,
               "model": 120, "workflow": 60, "note": 500}                                   # server.py MAX_STR
FOLDER_RE = re.compile(r"^[a-z0-9_][a-z0-9._-]{0,47}(/[a-z0-9][a-z0-9._-]{0,47}){0,2}\Z")    # server.py FOLDER_RE
VIDEO_KINDS = ("render", "clip", "turntable", "preview", "motion", "draft", "final", "other")
MARK_STATUSES = ("approved", "redo", "running", "done", "clear")
VIDEO_MARKS = ("approved", "rejected", "clear")
# sidecar keys (<mp4>.json of comfy.py) that may go to the public page as a video's source
SOURCE_KEYS = ("workflow", "model", "seed", "req", "prompt_id", "gpu_seconds", "shot3d", "keyframe", "ledger", "vo",
               "cost", "steps", "width", "height", "frames", "fps")
PIPELINES_FILE = os.path.join(HERE, "pipelines.json")
BELOW_NORMAL = 0x00004000          # Windows BELOW_NORMAL_PRIORITY_CLASS (ffmpeg never competes with a render)
FFMPEG_TIMEOUT = 600
NAME_BAD = re.compile(r"[^A-Za-z0-9._-]+")
# The same as server.py (a test keeps them equal): tags, image metadata of a step, detail of a job.
TAG_GROUP = re.compile(r"^[a-z][a-z0-9_]{0,23}\Z")
TAG_VALUE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}\Z")
# Group names that are keys of every JavaScript object ({}.constructor ...): refused, the dashboard would break.
RESERVED_GROUPS = frozenset({"constructor", "prototype", "__proto__", "tostring", "valueof", "hasownproperty",
                             "isprototypeof", "tolocalestring"})
MAX_TAG_GROUPS = 16
MAX_TAG_VALUES = 8
STEP_META = {"prompt": str, "seed": int, "model": str, "sampler_steps": int, "seconds": float, "width": int,
             "height": int, "workflow": str, "item": int, "items": int, "chosen": bool}
JOB_DETAIL = {"label": str, "step": int, "steps": int, "item": int, "items": int, "eta": float}
RANGES = {"seed": (0, 2 ** 64 - 1), "sampler_steps": (1, 10000), "seconds": (0, 1e7), "width": (1, 65535),
          "height": (1, 65535), "item": (1, 100000), "items": (1, 100000), "step": (0, 10 ** 7),
          "steps": (1, 10 ** 7), "eta": (0, 1e8), "version": (0, 9999)}
TAGS_FILE = os.path.join(HERE, "tags.json")
PREVIEW_EXT = (".png", ".webp", ".tif", ".tiff", ".bmp")
PREVIEW_MIN = 256 * 1024          # smaller images go as they are

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # never through a system proxy
# Every publisher (this client, monitor.py) sends these; server.py refuses a POST without X-Film-Review: 1.
INGEST_HEADERS = {"Content-Type": "application/json", "X-Film-Review": "1"}
KEY_HEADER = "X-Film-Review-Key"   # server.py KEY_HEADER / INGEST_KEY
INGEST_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,128}\Z")
# The same pattern as server.py PATHLIKE (a test keeps the two equal): an absolute path -> its base name.
PATHLIKE = re.compile(r"(?:\\\\|(?<![A-Za-z0-9])[A-Za-z]:[\\/]|(?<![\w.:/~-])~?/(?=[^\s/]))"
                      r"(?:[^\\/\"'<>|\r\n]*[\\/])*[^\s\\/\"'<>|]*")
CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def _basename(m):
    parts = [p.strip() for p in re.split(r"[\\/]", m.group(0)) if p.strip()]
    last = parts[-1] if parts else ""
    return "…" if not last or re.fullmatch(r"[A-Za-z]:|~", last) else last


def scrub(text, limit=500):
    """Text for the public dashboard: absolute paths -> base names, no control characters, at most `limit` chars."""
    return PATHLIKE.sub(_basename, CONTROL.sub(" ", str(text))).strip()[:limit]


def ingest_url(base=None):
    base = (base or os.environ.get("FILM_REVIEW_URL") or DEFAULT_URL).strip().rstrip("/")
    if base.lower() in ("off", "0", "no", "false"):
        return None
    if base.endswith("/ingest/event"):
        return base
    return base + "/ingest/event"


def server_up(url=None, timeout=1.0):
    """True when something answers on the review server's ingest port (GET /ingest/health); False when publishing is
    off, the connection is refused or it times out. A publisher asks before work that is wasted without a server (the
    watcher's ffmpeg proxies)."""
    base = ingest_url(url)
    if not base:
        return False
    try:
        req = urllib.request.Request(base[:-len("/event")] + "/health", method="GET")
        with _OPENER.open(req, timeout=timeout) as r:
            r.read()
        return True
    except urllib.error.HTTPError:
        return True                    # something answers on the port (an older server without /ingest/health)
    except Exception:
        return False


def event_key(*parts):
    """An idempotency key from what identifies one publish (a path, its size and mtime ...): the same parts give the
    same key in every process, so a restarted publisher re-sends under the key it used before."""
    h = hashlib.sha256("\x1f".join(str(x) for x in parts).encode("utf-8", "replace")).hexdigest()
    return "k-" + h[:40]


@functools.lru_cache(maxsize=8)
def main_checkout(path=LAB):
    """The main checkout of the git repository at `path`: a linked worktree (its .git is a file 'gitdir: <main>/.git/
    worktrees/<name>' with a 'commondir' inside) -> the checkout that owns <main>/.git, the same answer as
    `git rev-parse --git-common-dir` (asked only when the .git file cannot be read; never in Blender otherwise).
    Not a git tree, or a bare/submodule layout: `path` itself. The lab's out/ (media, pid files, ComfyUI work folder)
    lives in the main checkout."""
    path = os.path.abspath(path)
    dotgit = os.path.join(path, ".git")
    if os.path.isdir(dotgit):
        return path
    if not os.path.isfile(dotgit):
        return path
    common = None
    try:
        with open(dotgit, encoding="utf-8") as f:
            line = f.read().strip()
        if line.startswith("gitdir:"):
            gitdir = os.path.normpath(os.path.join(path, line[len("gitdir:"):].strip()))
            common = gitdir
            cf = os.path.join(gitdir, "commondir")
            if os.path.isfile(cf):
                with open(cf, encoding="utf-8") as f:
                    common = os.path.normpath(os.path.join(gitdir, f.read().strip()))
    except OSError:
        common = None
    if common is None:
        try:
            r = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=path, capture_output=True, timeout=10,
                               text=True)
            common = os.path.normpath(os.path.join(path, r.stdout.strip())) if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            common = None
    if common and os.path.basename(common).lower() == ".git":
        return os.path.dirname(common)
    return path


def lab_out(*parts):
    """<main checkout>/out/<parts>: the lab's working folder, the same from every worktree."""
    return os.path.join(main_checkout(), "out", *parts)


def default_media():
    return lab_out("_review", "media")


def media_root(path=None):
    return os.path.abspath(path or os.environ.get("FILM_REVIEW_MEDIA") or default_media())


# ------------------------------------------------------------------ tags
def fold(text):
    """Lower case ASCII: 'Phượng hoàng' -> 'phuong hoang' (accents and đ folded)."""
    text = str(text).replace("\u0111", "d").replace("\u0110", "D")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower()


def slug(value):
    """A tag value as a slug: 'Q01T03' -> 'q01t03', 'Phượng hoàng' -> 'phuong-hoang'; None when nothing is left."""
    s = re.sub(r"[^a-z0-9._-]+", "-", fold(value).strip()).strip("-._")[:48].strip("-._")
    return s if s and TAG_VALUE.match(s) else None


_EP_SEG = re.compile(r"^(?:(ep[0-9]{2,3})|q([0-9]{2})-?t([0-9]{2}))(?:-|$)")
_SHOT_SEG = re.compile(r"(?:^|[_-])(s[0-9]{2,3})(?=[_.-]|$)")


def lab_roots():
    """The lab checkouts a path may belong to: this checkout and the main one (absolute, deduplicated)."""
    out = []
    for r in (LAB, main_checkout()):
        r = os.path.abspath(r)
        if r not in out:
            out.append(r)
    return out


_ABS_LIKE = re.compile(r"^(?:[A-Za-z]:|[\\/])")
_SEP = re.compile(r"[\\/]+")


def lab_parts(path, roots=None):
    """[segments] of `path` relative to the lab (this checkout or the main one), else None: an absolute path outside
    every lab root, one of another OS (D:\\x on Linux), or a relative path with '..' (never 'up' out of the lab). A
    relative path is taken as relative to the lab."""
    s = str(path or "").strip()
    if not s:
        return None
    roots = roots or lab_roots()
    if _ABS_LIKE.match(s):
        if os.name != "nt" and not s.startswith("/"):
            return None                                   # a Windows path on Linux: never inside the lab
        full = os.path.normpath(os.path.abspath(s))
    else:
        if ".." in _SEP.split(s):
            return None
        full = os.path.normpath(os.path.join(roots[0], s))
    for root in roots:
        try:
            rel = os.path.relpath(full, root)
        except ValueError:                                # another drive
            continue
        parts = [x for x in _SEP.split(rel) if x and x != "."]
        if parts and parts[0] != ".." and not os.path.isabs(rel):
            return parts
    return None


def path_tags(*paths):
    """Best-effort project / episode / shot tags from lab paths, for blender.py and comfy.py --review:
    out/<project>/<episode>/..., projects/<project>/<episode>-<slug>/..., <id>_s21_h3_v01.mp4, shots3d/s21.json.
    Only paths inside the lab count (lab_parts: this checkout or the main one; a relative path is relative to the lab):
    the project is the folder right under out/ or projects/ at the lab root (not _-prefixed); episode and shot are read
    only in the lab's own segments, never in the folders above it (a user or folder name must not become a public
    chip). Episode folders ep01 / q01t03 / q01-t03-<slug>; a tag already found by an earlier path wins. Never raises."""
    tags = {}
    try:
        roots = lab_roots()
    except Exception:
        return tags
    for p in paths:
        try:
            parts = lab_parts(p, roots) if p else None
        except Exception:
            parts = None
        if not parts:
            continue
        low = [x.lower() for x in parts]
        if len(low) > 2 and low[0] in ("out", "projects") and not low[1].startswith(("_", ".")):
            tags.setdefault("project", low[1])
        for seg in low[:-1]:
            m = _EP_SEG.match(seg)
            if m:
                tags.setdefault("episode", m.group(1) or f"q{m.group(2)}t{m.group(3)}")
                break
        m = _SHOT_SEG.search(os.path.splitext(low[-1])[0])
        if m:
            tags.setdefault("shot", m.group(1))
    return tags


def load_registry(media=None):
    """{group: {"values": {slug: label}, "open": bool, "pattern": str, "re": compiled}} of tags.json merged with
    <media>/_tags.json (project labels). Never raises: a file that is not JSON counts as empty; a group or value of the
    wrong type is skipped; a bad pattern is dropped with one warning (a hand-edited _tags.json must never stop a
    publisher)."""
    groups = {}
    for path in (TAGS_FILE, os.path.join(media_root(media), "_tags.json")):
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        found = doc.get("groups") if isinstance(doc, dict) else None
        if not isinstance(found, dict):
            continue
        for name, g in found.items():
            if not isinstance(name, str) or not valid_group(name) or not isinstance(g, dict):
                continue
            cur = groups.setdefault(name, {"values": {}})
            vals = g.get("values")
            if isinstance(vals, dict):
                cur["values"].update({k: v for k, v in vals.items() if isinstance(k, str) and isinstance(v, str)})
            if isinstance(g.get("open"), bool):
                cur["open"] = g["open"]
            if "pattern" in g:
                pat = g["pattern"]
                try:
                    if not isinstance(pat, str):
                        raise TypeError("not a string")
                    cur["re"] = re.compile(pat)
                    cur["pattern"] = pat
                except (re.error, TypeError, ValueError, OverflowError, RecursionError) as e:
                    cur.pop("re", None)
                    cur.pop("pattern", None)
                    warn_once(f"{os.path.basename(path)}: group {name!r}: bad pattern dropped ({type(e).__name__})")
    return groups


def valid_group(name):
    """A tag group name the server takes: TAG_GROUP and not a JavaScript object key (the page keys objects by group)."""
    return bool(TAG_GROUP.match(name)) and name not in RESERVED_GROUPS


_TAG_WARNED = set()


def warn_once(msg):
    """One line on stderr, once per message (never an error, never raises)."""
    if msg in _TAG_WARNED or len(_TAG_WARNED) > 200:
        return
    _TAG_WARNED.add(msg)
    try:
        print(f"review: WARN {msg}", file=sys.stderr, flush=True)
    except Exception:
        pass


def tag_warn(msg):
    warn_once(f"tag {msg} (tools/review/tags.json)")


def normalize_tags(tags, registry=None):
    """{group: value | [values]} -> {group: [slugs]} for the server. Unknown groups and values are kept with a warning;
    a group or value that cannot be a slug is dropped with a warning; [] (or None) is kept: it clears that group.
    Never raises."""
    out = {}
    if not tags:
        return out
    if not isinstance(tags, dict):
        tag_warn(f"tags must be a dict, got {type(tags).__name__}: ignored")
        return out
    reg = load_registry() if registry is None else registry
    for group, vals in tags.items():
        g = re.sub(r"[^a-z0-9_]+", "_", fold(group).strip()).strip("_")[:24]
        if not g or not valid_group(g):
            tag_warn(f"group {str(group)[:30]!r} is not a valid group name: dropped")
            continue
        if reg and g not in reg:
            tag_warn(f"unknown group {g!r}")
        if len(out) >= MAX_TAG_GROUPS:
            tag_warn(f"more than {MAX_TAG_GROUPS} groups: {g!r} dropped")
            continue
        if vals is None:
            vals = []
        elif isinstance(vals, (str, int, float)):
            vals = [vals]
        clean = []
        for v in list(vals)[:MAX_TAG_VALUES * 2]:
            s = slug(v)
            if not s:
                tag_warn(f"{g}: value {str(v)[:30]!r} is not a valid slug: dropped")
                continue
            spec = reg.get(g) if reg else None
            if spec and not spec.get("open") and s not in (spec.get("values") or {}) and not (
                    spec.get("re") is not None and spec["re"].match(s)):
                tag_warn(f"unknown value {g}={s!r}")
            if s not in clean:
                clean.append(s)
        if vals and not clean:          # every value was dropped: keep the group as it is (an explicit [] clears it)
            continue
        if len(clean) > MAX_TAG_VALUES:
            tag_warn(f"{g}: more than {MAX_TAG_VALUES} values, the rest dropped")
        out[g] = clean[:MAX_TAG_VALUES]
    return out


def clean_fields(given, schema, what):
    """Optional typed fields (STEP_META, JOB_DETAIL) inside the server's ranges; anything else dropped with a warning
    (the server would refuse the whole event)."""
    out = {}
    for k, v in (given or {}).items():
        typ = schema.get(k)
        if typ is None:
            warn_once(f"{what}: unknown field {k!r} dropped")
            continue
        if v is None:
            continue
        try:
            if typ is bool:
                v = bool(v)
            elif typ is int:                     # a Python int as it is: a seed may be > 2**53 (float would round it)
                if isinstance(v, bool):
                    raise ValueError
                if isinstance(v, float):
                    if not v.is_integer():
                        raise ValueError
                    v = int(v)
                elif not isinstance(v, int):
                    v = int(str(v).strip())
            elif typ is float:
                v = float(v)
                if v != v or v in (float("inf"), float("-inf")):
                    raise ValueError
            else:
                v = str(v)
        except (TypeError, ValueError, OverflowError):
            warn_once(f"{what}: {k}={str(v)[:20]!r} is not a {typ.__name__}: dropped")
            continue
        if k in RANGES and not RANGES[k][0] <= v <= RANGES[k][1]:
            warn_once(f"{what}: {k}={v!r} out of range: dropped")
            continue
        out[k] = v
    if "item" in out and "items" in out and out["item"] > out["items"]:
        out.pop("item")
    if "step" in out and "steps" in out and out["step"] > out["steps"]:
        out.pop("step")
    return out


def _load_preview():
    try:
        spec = importlib.util.spec_from_file_location("film_review_preview", os.path.join(HERE, "preview.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def safe_name(name):
    stem, ext = os.path.splitext(os.path.basename(name))
    stem = NAME_BAD.sub("_", stem).strip("._") or "file"
    ext = NAME_BAD.sub("", ext)
    return (stem[:80] + ext.lower()[:10]) if ext else stem[:80]


def _same_content(a, b, linked_ok=False):
    """b already holds a's bytes. The same file (a hard link made by an earlier publish) only counts when the caller
    publishes by link (linked_ok): otherwise the working file may have been rewritten in place since, and the step that
    shows b would change with it, so a fresh copy is published under the next name."""
    try:
        if os.path.samefile(a, b):
            return linked_ok
        if os.path.getsize(a) != os.path.getsize(b):
            return False
    except OSError:
        return False
    return _sha(a) == _sha(b)


def _place_new(tmp, dest):
    """Give the finished copy `tmp` the name `dest` without ever replacing a file: FileExistsError when dest exists."""
    try:
        os.link(tmp, dest)                 # atomic and no-clobber; tmp is removed by the caller
        return
    except FileExistsError:
        raise
    except OSError:
        pass                               # a filesystem without hard links
    if os.name == "nt":
        os.rename(tmp, dest)               # Windows: never replaces (FileExistsError)
        return
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as out, open(tmp, "rb") as src:
        shutil.copyfileobj(src, out, 1 << 20)


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Review:
    """One build on the review server. Every method returns True when the event was delivered."""

    idempotent = True                  # step(), render() and video() take key= (watch.py asks before passing it)

    def __init__(self, build_id, title=None, kind="model", project=None, expected_steps=None, *, url=None,
                 media=None, status=None, restart=False, announce=True, tags=None, append=False, preview=None,
                 link=False, folder=None, asset=None, pipeline=None, pipeline_step=None):
        self.build = str(build_id)
        # project tree (#80) and asset pages (#81): sent with every announce when given (slugs; a bad one is dropped)
        self.folder = folder if folder and FOLDER_RE.match(str(folder)) else None
        if folder and not self.folder:
            warn_once(f"folder {str(folder)[:60]!r} is not <episode>/<section>[/<item>]: not sent")
        self.asset, self.pipeline, self.pipeline_step = slug(asset or "") if asset else None, \
            slug(pipeline or "") if pipeline else None, slug(pipeline_step or "") if pipeline_step else None
        self.title = title             # None: not sent (an existing build keeps its title; a new one is named by its id)
        self.kind = kind
        self.project = project
        self.expected_steps = expected_steps
        self.status = status
        self.restart = bool(restart)
        self.url = ingest_url(url)
        self.media = media_root(media)
        # tags: sent with every announce; given groups replace the build's, other groups stay (server merge_tags)
        self.tags = normalize_tags(tags, load_registry(self.media)) if tags else None
        self.append = bool(append)     # steps carry no n: the server numbers them (a watcher that restarts)
        self.link = bool(link)         # publish_file: hard-link instead of copy (only for files that never change)
        env_preview = (os.environ.get("FILM_REVIEW_PREVIEW") or "").strip().lower() not in ("off", "0", "no", "false")
        self.preview = env_preview if preview is None else bool(preview)
        self._preview_note = False
        self.enabled = bool(self.url) and bool(BUILD_ID.match(self.build))
        self.n = 0
        self.last_error = None
        self._quiet_until = 0.0
        self._announced = False
        self._warned = False
        self._video_made = {}          # (path, size, mtime_ns) -> {"poster": rel, "proxy": rel}: ffmpeg runs once
        if not BUILD_ID.match(self.build):
            self._warn(f"build id {self.build!r} is not valid ([A-Za-z0-9][A-Za-z0-9._-]{{0,63}}): publishing is off")
        if announce:
            self.announce()

    # ------------------------------------------------------------------ public API
    def announce(self, status=None):
        ev = {"type": "build"}
        if self.title:
            ev["title"] = str(self.title)
        if self.kind:
            ev["kind"] = self.kind
        if self.project:
            ev["project"] = self.project
        if self.expected_steps:
            ev["expected_steps"] = int(self.expected_steps)
        if status or self.status:
            ev["status"] = status or self.status
        if self.restart and not self._announced:
            ev["restart"] = True
        if self.tags is not None:
            ev["tags"] = self.tags
        for key in ("folder", "asset", "pipeline", "pipeline_step"):
            if getattr(self, key, None):
                ev[key] = getattr(self, key)
        ok = self._post(ev)
        self._announced = self._announced or ok
        return ok

    def archive(self, flag=True):
        """Move the build to (flag) or out of the project's Lưu trữ node; files are never deleted. Only `archived` is
        sent (the board's order does not change)."""
        return self._post({"type": "build", "archived": bool(flag)})

    def media_dir(self):
        """<media>/<build>/ (created): write files straight here to skip the copy."""
        d = os.path.join(self.media, self.build)
        os.makedirs(d, exist_ok=True)
        return d

    def step(self, label, glb=None, image=None, stats=None, n=None, *, meta=None, preview=None, asset=None,
             pipeline_step=None, original=None, key=None):
        """One step: a GLB and/or an image (+ stats, + image metadata `meta`: prompt, seed, model, sampler_steps,
        seconds, width, height, workflow, item, items, chosen). preview: publish a large image as a JPEG preview
        (default: on unless FILM_REVIEW_PREVIEW=off). asset / pipeline_step: the asset page's step (#81; default the
        build's). original: a full-resolution file published untouched beside the preview (publish-image).
        key: idempotency key (event_key()): the server stores a step sent again under the same key once (#156)."""
        try:
            self.n = int(n) if n else self.n + 1
            ev = {"type": "step", "label": str(label)}
            if not self.append or n:
                ev["n"] = self.n
            if glb:
                rel = self.publish_file(glb)
                if rel:
                    ev["glb"] = rel
            if image:
                rel = self.publish_image(image, preview)
                if rel:
                    ev["image"] = rel
            if original:
                rel = self.publish_file(original)
                if rel:
                    ev["original"] = rel
            if stats:
                ev["stats"] = _jsonable(stats)
            for name, val in (("asset", asset), ("pipeline_step", pipeline_step)):
                if val and slug(val):
                    ev[name] = slug(val)
            ev.update(clean_fields(meta, STEP_META, "step meta"))
            return self._post(ev, key)
        except Exception as e:                       # never into the caller
            return self._failed(e)

    def progress(self, x, message=None, status=None):
        try:
            ev = {"type": "progress", "progress": max(0.0, min(1.0, float(x)))}
            if message:
                ev["message"] = str(message)
            if status:
                ev["status"] = status
            return self._post(ev)
        except Exception as e:
            return self._failed(e)

    def render(self, label, video=None, image=None, frames=None, fps=None, duration=None, engine=None,
               seconds_per_frame=None, preview=None, key=None):
        try:
            ev = {"type": "render", "label": str(label)}
            for name, path in (("video", video), ("image", image)):
                rel = (self.publish_image(path, preview) if name == "image" else self.publish_file(path)) if path else None
                if rel:
                    ev[name] = rel
            if "video" not in ev and "image" not in ev:
                return self._failed(ValueError("render: no file could be published"))
            for name, val, conv in (("frames", frames, int), ("fps", fps, float), ("duration", duration, float),
                                    ("seconds_per_frame", seconds_per_frame, float)):
                if val is not None:
                    ev[name] = conv(val)
            if engine:
                ev["engine"] = str(engine)
            return self._post(ev, key)
        except Exception as e:
            return self._failed(e)

    def job(self, tool, status, progress=None, gpu_s=None, message=None, job=None, **detail):
        """A render/generation job of the build. detail: label (workflow name, e.g. "qwen-t2i"), step/steps (sampler
        step i/n), item/items (image k/N of a batch), eta (seconds left)."""
        try:
            ev = {"type": "job", "tool": tool, "status": status}
            if job:
                ev["job"] = str(job)
            if progress is not None:
                ev["progress"] = max(0.0, min(1.0, float(progress)))
            if gpu_s is not None:
                ev["gpu_s"] = round(float(gpu_s), 1)
            if message:
                ev["message"] = str(message)
            ev.update(clean_fields(detail, JOB_DETAIL, "job"))
            return self._post(ev)
        except Exception as e:
            return self._failed(e)

    def video(self, path, label=None, *, shot=None, engine=None, version=None, video_kind=None, asset=None,
              pipeline_step=None, source=None, poster=None, proxy=None, status=None, image=None, project=None,
              episode=None, duration=None, fps=None, frames=None, make_poster=True, make_proxy=True, key=None):
        """A video of the project's Video section (#82): shot, version, engine, kind, asset, project and episode as
        the path says (video_meta) unless given; duration, size and fps from the mp4 (mp4_info); source = the
        whitelisted keys of the comfy sidecar <mp4>.json plus `source`. poster/image: the poster image, else ffmpeg's
        middle frame (make_poster); proxy: a 720p copy given, else made by ffmpeg when the video is taller than 720
        (make_proxy, FILM_REVIEW_PROXY). A server without `video` (older container) gets a render instead.
        The poster and proxy made for a file are kept (same path, size, mtime): calling again after a failed POST
        (server down) does not encode again (#156). key: idempotency key, as step()."""
        tmp = None
        try:
            src = str(path)
            if not os.path.isfile(src):
                return self._failed(ValueError(f"no such file: {os.path.basename(src)}"))
            meta = video_meta(src)
            info = mp4_info(src) or {}
            label = str(label or os.path.splitext(os.path.basename(src))[0])
            ev = {"type": "video", "label": label}
            rel = self.publish_file(src)
            if not rel:
                return self._failed(ValueError("video: the file could not be published"))
            ev["video"] = rel
            given = {"shot": shot, "engine": _engine_slug(engine) if engine else None, "version": version,
                     "video_kind": video_kind, "asset": asset, "pipeline_step": pipeline_step, "project": project,
                     "episode": episode}
            for k in ("shot", "engine", "version", "video_kind", "asset", "project", "episode"):
                v = given.get(k) if given.get(k) is not None else meta.get(k)
                if v is not None:
                    given[k] = v
            for k, v in given.items():
                if v is None:
                    continue
                if k == "version":
                    try:
                        v = int(v)
                    except (TypeError, ValueError):
                        continue
                    if 0 <= v <= 9999:
                        ev[k] = v
                elif k == "shot":
                    if re.fullmatch(r"s\d{2,3}", str(v)):
                        ev[k] = str(v)
                elif k == "video_kind":
                    if v in VIDEO_KINDS:
                        ev[k] = v
                elif slug(v):
                    ev[k] = slug(v)[:40] if k == "engine" else slug(v)
            dur = duration if duration is not None else info.get("duration")
            fps_ = fps if fps is not None else info.get("fps")
            for k, v, conv in (("duration", dur, float), ("fps", fps_, float), ("width", info.get("width"), int),
                               ("height", info.get("height"), int)):
                if v:
                    ev[k] = conv(v)
            frm = frames if frames is not None else info.get("frames") or (
                round(dur * fps_) if dur and fps_ else None)
            if frm:
                ev["frames"] = int(frm)
            if status in ("rendering", "done", "approved", "rejected"):
                ev["status"] = status
            src_meta = video_source(src, source)
            if src_meta:
                ev["source"] = src_meta
            poster = poster or image
            made = self._made_for(src)
            if not poster and made.get("poster"):
                ev["poster"] = made["poster"]                      # made on an earlier try: no ffmpeg again
            elif not poster and make_poster:
                tmp = tempfile.mkdtemp(prefix="review-video-")
                poster = make_video_poster(src, os.path.join(tmp, os.path.splitext(os.path.basename(src))[0]
                                                             + "_poster.jpg"), info.get("duration"))
                if poster:
                    prel = self.publish_image(poster)
                    if prel:
                        ev["poster"] = made["poster"] = prel
                poster = None
            if poster:
                prel = self.publish_image(poster)
                if prel:
                    ev["poster"] = prel
            if not proxy and made.get("proxy"):
                ev["proxy"] = made["proxy"]
            elif not proxy and make_proxy and (info.get("height") or 0) > 720 and _proxy_on():
                tmp = tmp or tempfile.mkdtemp(prefix="review-video-")
                proxy = make_video_proxy(src, os.path.join(tmp, os.path.splitext(os.path.basename(src))[0]
                                                           + "_720p.mp4"))
                if proxy:
                    xrel = self.publish_file(proxy)
                    if xrel:
                        ev["proxy"] = made["proxy"] = xrel
                proxy = None
            if proxy:
                xrel = self.publish_file(proxy)
                if xrel:
                    ev["proxy"] = xrel
            if self._post(ev, key):
                return True
            if "unknown event type" in str(self.last_error or ""):     # an older server: the same file as a render
                img = os.path.join(self.media, *ev["poster"].split("/")) if ev.get("poster") else None
                return self.render(label, video=src, image=img, frames=ev.get("frames"), fps=ev.get("fps"),
                                   duration=ev.get("duration"), engine=engine or ev.get("engine"), key=key)
            return False
        except Exception as e:
            return self._failed(e)
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)

    def _made_for(self, src):
        """The poster/proxy this Review made for src before (media paths that still exist), keyed by path + size +
        mtime: a rewritten file gets new ones. Bounded: one Review is one build."""
        try:
            st = os.stat(src)
            sig = (os.path.abspath(src), st.st_size, st.st_mtime_ns)
        except OSError:
            return {}
        if len(self._video_made) > 2000:
            self._video_made.clear()
        made = self._video_made.setdefault(sig, {})
        for k in list(made):
            if not os.path.isfile(os.path.join(self.media, *made[k].split("/"))):
                del made[k]
        return made

    def mark(self, project, asset, step, status, file=None, note=None):
        """The director's approval of an asset step (#81): status approved | redo | running | done | clear; file (an
        image or model) is published into this build and shown as the approved one."""
        try:
            if status not in MARK_STATUSES:
                return self._failed(ValueError(f"mark: status must be one of {', '.join(MARK_STATUSES)}"))
            ev = {"type": "mark", "project": slug(project), "asset": slug(asset), "step": slug(step),
                  "status": status}
            if not all((ev["project"], ev["asset"], ev["step"])):
                return self._failed(ValueError("mark: project, asset and step must be slugs"))
            if file:
                rel = self.publish_image(file) if os.path.splitext(str(file))[1].lower() in PREVIEW_EXT else \
                    self.publish_file(file)
                if not rel:
                    return False
                ev["file"] = rel
            if note:
                ev["note"] = str(note)
            return self._post(ev)
        except Exception as e:
            return self._failed(e)

    def mark_video(self, video_rel, status, note=None):
        """Approve / reject (or clear) a published video of this build: video_rel = '<build>/<file.mp4>'."""
        if status not in VIDEO_MARKS:
            return self._failed(ValueError(f"mark: a video status must be one of {', '.join(VIDEO_MARKS)}"))
        ev = {"type": "mark", "video": str(video_rel), "status": status}
        if note:
            ev["note"] = str(note)
        return self._post(ev)

    def done(self, message=None):
        return self._post({"type": "done", **({"message": str(message)} if message else {})})

    def fail(self, msg=None):
        return self._post({"type": "fail", "message": str(msg or "failed")[:500]})

    # ------------------------------------------------------------------ files
    def publish_image(self, path, preview=None):
        """publish_file() of an image; a large PNG/WebP/TIFF/BMP goes as a JPEG preview (1280 px, q82) when Pillow
        is importable (the original is published otherwise, with one note on stderr)."""
        want = self.preview if preview is None else bool(preview)
        try:
            big = os.path.splitext(str(path))[1].lower() in PREVIEW_EXT and os.path.getsize(path) >= PREVIEW_MIN
        except OSError:
            big = False
        if want and big:
            mod = _load_preview()
            tmp = tempfile.mkdtemp(prefix="review-preview-")
            try:
                out = os.path.join(tmp, os.path.splitext(os.path.basename(str(path)))[0] + ".jpg")
                done = mod.jpeg_preview(str(path), out) if mod else None
                if done:
                    return self.publish_file(done)
            except Exception:
                pass
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            if not self._preview_note:
                self._preview_note = True
                try:
                    print("review: Pillow not importable: images are published as they are (no JPEG preview)",
                          file=sys.stderr, flush=True)
                except Exception:
                    pass
        return self.publish_file(path)

    def publish_file(self, path, link=None):
        """Copy path into <media>/<build>/ -> the media-relative path, or None. A copy, not a hard link: a working file
        rewritten in place later (a watcher's WIP image, a re-render) must not change a step that was already
        published. link=True (or Review(link=True)) hard-links when the caller knows the file never changes (else
        it is copied). Never overwrites: a different file with the same name goes to <name>-2, -3 ..."""
        tmp = None
        try:
            want_link = self.link if link is None else bool(link)
            src = os.path.abspath(path)
            if not os.path.isfile(src):
                self._warn(f"no such file: {path}")
                return None
            folder = self.media_dir()
            if os.path.dirname(src) == os.path.abspath(folder):     # already in place (e.g. bpy_snapshot)
                return f"{self.build}/{os.path.basename(src)}"
            stem, ext = os.path.splitext(safe_name(src))
            for k in range(1, 10000):
                name = f"{stem}{ext}" if k == 1 else f"{stem}-{k}{ext}"
                dest = os.path.join(folder, name)
                if os.path.lexists(dest):
                    if _same_content(src, dest, want_link):
                        return f"{self.build}/{name}"
                    continue
                try:
                    if want_link:
                        try:
                            os.link(src, dest)
                            return f"{self.build}/{name}"
                        except FileExistsError:
                            raise
                        except OSError:
                            want_link = False          # another drive: copy
                    if tmp is None:                    # one copy, whatever name it ends up with
                        fd, tmp = tempfile.mkstemp(prefix=".publish-", suffix=".part", dir=folder)
                        with os.fdopen(fd, "wb") as out, open(src, "rb") as f:
                            shutil.copyfileobj(f, out, 1 << 20)
                        try:
                            os.chmod(tmp, 0o644)       # mkstemp makes it 0600: the container must read it
                        except OSError:
                            pass
                    _place_new(tmp, dest)
                    return f"{self.build}/{name}"
                except FileExistsError:                # another publisher took this name meanwhile: the next one
                    continue
            raise RuntimeError(f"no free name for {name} in {folder}")
        except Exception as e:
            self._failed(e)
            return None
        finally:
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ------------------------------------------------------------------ transport
    def _post(self, ev, key=None):
        if not self.enabled:
            return False
        try:
            kind = ev["type"]
            now = time.monotonic()
            if kind not in ALWAYS and now < self._quiet_until:
                return False
            if kind != "build" and not self._announced:
                if not self.announce() and now < self._quiet_until:
                    return False
            ev = dict(ev, build=self.build)
            for name, limit in TEXT_FIELDS.items():
                if isinstance(ev.get(name), str):
                    ev[name] = scrub(ev[name], limit)
            body = json.dumps(ev, ensure_ascii=False).encode("utf-8")
            headers = dict(INGEST_HEADERS)
            if key and INGEST_KEY.match(str(key)):       # a malformed key is not sent (the event still goes)
                headers[KEY_HEADER] = str(key)
            req = urllib.request.Request(self.url, data=body, method="POST", headers=headers)
            with _OPENER.open(req, timeout=TIMEOUT) as r:
                r.read()
            self.last_error = None
            return True
        except urllib.error.HTTPError as e:            # the server answered: a bad event, not an outage
            try:
                detail = json.loads(e.read().decode("utf-8")).get("error")
            except Exception:
                detail = e.reason
            return self._failed(RuntimeError(f"HTTP {e.code}: {detail}"))
        except Exception as e:
            reason = getattr(e, "reason", e)
            if isinstance(e, TimeoutError) or isinstance(reason, TimeoutError) or "timed out" in str(e):
                self._quiet_until = time.monotonic() + QUIET_AFTER_TIMEOUT
            return self._failed(e)

    def _failed(self, e):
        self.last_error = f"{type(e).__name__}: {e}"
        self._warn(f"not published ({self.last_error})")
        return False

    def _warn(self, msg):
        if not self._warned:                         # once per build: never floods a render log
            self._warned = True
            try:
                print(f"review: {msg} (further review warnings are silent)", file=sys.stderr, flush=True)
            except Exception:
                pass


def _jsonable(obj):
    try:
        json.dumps(obj)
        return obj
    except (TypeError, ValueError):
        return json.loads(json.dumps(obj, default=str))


class JobHook:
    """A render/generation job of tools/blender/blender.py or tools/comfy/comfy.py on a review build: start, throttled
    progress (at most one event per `every` seconds), images as steps (image()), finish (job done + renders + build
    done) or failed. label: the workflow name shown on the dashboard's ComfyUI card (e.g. "qwen-t2i")."""

    def __init__(self, review, tool, every=2.0, label=None):
        self.rv, self.tool, self.every, self.label = review, tool, every, label
        self.key = f"{tool}-{time.strftime('%Y%m%d-%H%M%S')}"
        self.t0 = time.monotonic()
        self.last = 0.0

    def _detail(self, detail):
        return dict({"label": self.label} if self.label else {}, **detail)

    def start(self, message, **detail):
        self.t0 = self.last = time.monotonic()
        return self.rv.job(self.tool, "running", 0.0, message=message, job=self.key, **self._detail(detail))

    def update(self, x, message, force=False, **detail):
        """detail: step/steps (sampler step i/n), item/items (image k/N), eta (s). Throttled unless force."""
        now = time.monotonic()
        if not force and now - self.last < self.every:
            return False
        self.last = now
        return self.rv.job(self.tool, "running", x, message=message, job=self.key, **self._detail(detail))

    def image(self, path, label=None, **meta):
        """One output image of the job as a step of the build (the gallery). meta: prompt, seed, model,
        sampler_steps, seconds, width, height, item, items (workflow defaults to the hook's label)."""
        if self.label and "workflow" not in meta:
            meta["workflow"] = self.label
        return self.rv.step(label or os.path.splitext(os.path.basename(str(path)))[0], image=path, meta=meta)

    def finish(self, renders=(), gpu_s=None, message=None, done=True):
        """Job done, then each render: one with a video goes to the Video section (Review.video: kind, shot and
        engine from the path and the build's tags, `image` as the poster; an older server gets a render), an
        image-only one stays a render; then the build is done."""
        gpu = round(time.monotonic() - self.t0, 1) if gpu_s is None else gpu_s
        ok = self.rv.job(self.tool, "done", 1.0, gpu_s=gpu, message=message or "done", job=self.key,
                         **self._detail({}))
        tags = getattr(self.rv, "tags", None) or {}
        for r in renders or ():
            if r.get("video") and hasattr(self.rv, "video"):
                kind = "turntable" if "turntable" in (tags.get("kind") or []) else (
                    video_meta(r["video"]).get("video_kind") or {"clip": "clip", "render": "render"}.get(
                        getattr(self.rv, "kind", None)))
                subj = (tags.get("subject") or [None])[0] if len(tags.get("subject") or []) == 1 else None
                ok = self.rv.video(r["video"], r.get("label"), image=r.get("image"), frames=r.get("frames"),
                                   fps=r.get("fps"), duration=r.get("duration"), engine=r.get("engine"),
                                   video_kind=kind, asset=subj,
                                   shot=(tags.get("shot") or [None])[0] if len(tags.get("shot") or []) == 1 else None,
                                   source={"workflow": self.label} if self.label else None) and ok
            else:
                ok = self.rv.render(**r) and ok
        if done:
            ok = self.rv.done(message) and ok
        return ok

    def failed(self, message):
        gpu = round(time.monotonic() - self.t0, 1)
        self.rv.job(self.tool, "failed", gpu_s=gpu, message=str(message)[:500], job=self.key, **self._detail({}))
        return self.rv.fail(message)


def job_hook(build, tool, kind="render", title=None, tags=None, label=None, asset=None, pipeline_step=None,
             folder=None, **kw):
    """A JobHook for --review BUILD or $FILM_REVIEW_BUILD, else None (never raises). title/tags: as Review();
    label: the workflow name (JobHook.label); asset / pipeline_step / folder: the asset page and tree (#80 #81)."""
    for key, val in (("asset", asset), ("pipeline_step", pipeline_step), ("folder", folder)):
        if val:
            kw[key] = val
    bid = (build or os.environ.get("FILM_REVIEW_BUILD") or "").strip()
    if not bid:
        return None
    try:
        rv = Review(bid, title, kind, status="rendering", tags=tags, **kw)
        return JobHook(rv, tool, label=label) if rv.enabled else None
    except Exception:
        return None


# ------------------------------------------------------------------ project tree, pipelines (#80 #81)
def place_folder(episode=None, section="khac", item=None):
    """The folder of a build in the project tree: '<episode or _chung>/<section>[/<item>]' (slugs), or None."""
    parts = [slug(episode) if episode else "_chung", slug(section)] + ([slug(item)] if item else [])
    if not all(parts):
        return None
    out = "/".join(parts)
    return out if FOLDER_RE.match(out) else None


def load_pipelines(path=None):
    """tools/review/pipelines.json -> {"sections", "pipelines", "watch", "infer"} with every rule's regex compiled
    ("re", case-insensitive). The same rules as server.py load_pipelines (a test keeps them equal): ids are slugs, a
    rule whose regex does not compile is dropped with one warning, a missing or broken file gives empty tables. Never
    raises."""
    out = {"sections": [], "pipelines": {}, "watch": [], "infer": []}
    try:
        with open(path or PIPELINES_FILE, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError, TypeError):
        return out
    if not isinstance(doc, dict):
        return out
    sid = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}\Z")
    out["sections"] = [list(x) for x in doc.get("sections") or []
                       if isinstance(x, list) and len(x) == 2 and sid.match(str(x[0]))]
    pipes = doc.get("pipelines") if isinstance(doc.get("pipelines"), dict) else {}
    for pid, p in pipes.items():
        if sid.match(str(pid)) and isinstance(p, dict):
            out["pipelines"][pid] = {"label": str(p.get("label") or pid), "section": str(p.get("section") or "khac"),
                                     "steps": [dict(id=st["id"], label=str(st.get("label") or st["id"]),
                                                    gate=bool(st.get("gate")))
                                               for st in p.get("steps") or []
                                               if isinstance(st, dict) and sid.match(str(st.get("id", "")))]}
    for key in ("watch", "infer"):
        for i, r in enumerate(doc.get(key) or []):
            if not isinstance(r, dict) or not isinstance(r.get("match"), str):
                continue
            try:
                rx = re.compile(r["match"], re.I)
            except (re.error, TypeError, ValueError, OverflowError, RecursionError):
                warn_once(f"pipelines.json {key}[{i}]: bad regex dropped")
                continue
            rule = {k: v for k, v in r.items() if k != "match" and isinstance(v, (str, bool, int))}
            for k in ("pipeline", "step", "section"):
                if k in rule and not sid.match(str(rule[k])):
                    rule.pop(k)
            rule["re"] = rx
            out[key].append(rule)
    return out


def pipeline_steps(pipelines=None):
    """{pipeline id: [step ids]} of pipelines.json (review.py mark checks a step against it)."""
    pipes = (pipelines or load_pipelines())["pipelines"]
    return {pid: [st["id"] for st in p["steps"]] for pid, p in pipes.items()}


# ------------------------------------------------------------------ videos (#82): metadata, mp4 boxes, ffmpeg
_ENGINES = ((r"(?<![a-z0-9])h3(?![a-z0-9])|minimax", "comfy-h3"), (r"seedance", "seedance"),
            (r"hunyuan", "comfy-hunyuan3d"), (r"qwen", "comfy-qwen"), (r"blender|renders3d", "blender"),
            (r"(?<![a-z-])toon(?![a-z-])", "toon"), (r"seedream", "seedream"))
_VERSION = re.compile(r"_v(\d{1,4})(?![0-9])")
_ASSET_DIR = re.compile(r"^(turntable|motion|location)-([a-z0-9]+(?:-[a-z0-9]+)*?)(?:_v(\d+)[^/]*|_[^/]*)?$")


def _engine_slug(text):
    """'comfy:h3-i2v' -> 'comfy-h3', 'blender cycles' -> 'blender'; else the text as a slug (<= 40)."""
    t = fold(text or "")
    for pat, val in _ENGINES:
        if re.search(pat, t):
            return val
    s = slug(t)
    return s[:40] if s else None


def video_meta(path):
    """What a video's path says (#82): {shot, version, engine, video_kind, asset, project, episode} (only what is
    found). q01t03_s64_h3_v05.mp4 -> s64, 5, comfy-h3, clip; renders3d/s21_v02/beauty.mp4 -> s21, 2, blender, render;
    renders3d/turntable-huy_v3/turntable.mp4 -> turntable, asset huy, 3; renders3d/motion-huy/walk.mp4 -> motion, huy;
    renders/q01t03_draft_v03.mp4 -> draft, 3. Never raises."""
    out = {}
    try:
        p = str(path).replace("\\", "/")
        parts = [x for x in p.split("/") if x]
        low = [x.lower() for x in parts]
        name = low[-1] if low else ""
        stem = os.path.splitext(name)[0]
        out.update({k: v for k, v in path_tags(path).items() if k in ("project", "episode", "shot")})
        m = _SHOT_SEG.search(stem)
        if m:
            out["shot"] = m.group(1)
        parent = low[-2] if len(low) > 1 else ""
        grand = low[-3] if len(low) > 2 else ""
        if grand == "renders3d" or parent == "renders3d":
            folder = parent if grand == "renders3d" else stem
            ma = _ASSET_DIR.match(folder)
            if ma:
                out["video_kind"] = {"turntable": "turntable", "motion": "motion", "location": "render"}[ma.group(1)]
                out["asset"] = ma.group(2)
                if ma.group(3):
                    out["version"] = int(ma.group(3))
            ms = re.match(r"^(s\d{2,3})(?![0-9])", folder)
            if ms:
                out["shot"] = ms.group(1)
            mv = _VERSION.search(folder)
            if mv and "version" not in out:
                out["version"] = int(mv.group(1))
            out.setdefault("video_kind", "render")
            out["engine"] = "blender"
        mv = _VERSION.search(stem)
        if mv:
            out["version"] = int(mv.group(1))
        for k in ("draft", "final"):
            if re.search(rf"(?:^|[_.-]){k}(?:[_.-]|$)", stem):
                out["video_kind"] = k
        if re.search(r"preview|playblast", stem) and out.get("video_kind") not in ("draft", "final"):
            out["video_kind"] = "preview"
        if "turntable" in stem and "video_kind" not in out:
            out["video_kind"] = "turntable"
        eng = _engine_slug(stem)
        if eng in ("comfy-h3", "seedance"):
            out["engine"] = eng
            out.setdefault("video_kind", "clip")
        if parent == "clips":
            out.setdefault("video_kind", "clip")
        elif parent == "renders" and "video_kind" not in out:
            out["video_kind"] = "render"
    except Exception:
        pass
    return out


def _boxes(f, start, end):
    """(type, payload start, box end) of the ISO-BMFF boxes in f[start:end] (seeks; never reads the payloads)."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(16)
        if len(head) < 8:
            return
        size, typ = struct.unpack(">I4s", head[:8])
        hdr = 8
        if size == 1:
            if len(head) < 16:
                return
            size = struct.unpack(">Q", head[8:16])[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            return
        yield typ, pos + hdr, min(pos + size, end)
        pos += size


def mp4_info(path):
    """{duration, width, height, fps, frames} of an mp4/mov from its boxes (stdlib): duration from mvhd, size from the
    video track's tkhd, fps from its mdhd timescale and stts; None when it cannot be read. moov is read wherever it
    is (start or end of the file), at most 64 MB of it."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            moov = next(((s, e) for t, s, e in _boxes(f, 0, size) if t == b"moov"), None)
            if not moov or moov[1] - moov[0] > 64 << 20:
                return None
            f.seek(moov[0])
            data = f.read(moov[1] - moov[0])
    except (OSError, struct.error, ValueError):
        return None
    import io
    buf = io.BytesIO(data)
    out = {}
    try:
        for typ, s, e in _boxes(buf, 0, len(data)):
            if typ == b"mvhd":
                ver = data[s]
                scale, dur = (struct.unpack(">IQ", data[s + 20:s + 32]) if ver == 1
                              else struct.unpack(">II", data[s + 12:s + 20]))
                if scale:
                    out["duration"] = round(dur / scale, 3)
            elif typ == b"trak":
                tr = _track(data, buf, s, e)
                if tr.get("video") and "width" not in out:
                    out.update({k: v for k, v in tr.items() if k != "video"})
    except (struct.error, IndexError, ValueError):
        pass
    return out or None


def _track(data, buf, s, e):
    tr = {}
    for typ, s2, e2 in _boxes(buf, s, e):
        if typ == b"tkhd":
            w, h = struct.unpack(">II", data[e2 - 8:e2])
            tr["width"], tr["height"] = w >> 16, h >> 16
        elif typ == b"mdia":
            scale = None
            for t3, s3, e3 in _boxes(buf, s2, e2):
                if t3 == b"hdlr" and data[s3 + 8:s3 + 12] == b"vide":
                    tr["video"] = True
                elif t3 == b"mdhd":
                    ver = data[s3]
                    scale = struct.unpack(">I", data[s3 + (20 if ver == 1 else 12):s3 + (24 if ver == 1 else 16)])[0]
                elif t3 == b"minf":
                    for t4, s4, e4 in _boxes(buf, s3, e3):
                        if t4 != b"stbl":
                            continue
                        for t5, s5, e5 in _boxes(buf, s4, e4):
                            if t5 == b"stts":
                                n = struct.unpack(">I", data[s5 + 4:s5 + 8])[0]
                                total = ticks = 0
                                for i in range(min(n, 100000)):
                                    cnt, delta = struct.unpack(">II", data[s5 + 8 + 8 * i:s5 + 16 + 8 * i])
                                    total += cnt
                                    ticks += cnt * delta
                                tr["_frames"], tr["_ticks"] = total, ticks
            if scale and tr.get("_ticks"):
                tr["fps"] = round(tr["_frames"] * scale / tr["_ticks"], 3)
                tr["frames"] = tr["_frames"]
    tr.pop("_frames", None)
    tr.pop("_ticks", None)
    return tr


def video_source(path, given=None):
    """A video's source panel: the whitelisted keys of the comfy sidecar <mp4>.json (workflow, model, seed, req,
    prompt_id, gpu_seconds) plus the caller's keys (shot3d, keyframe, ledger, vo, ...); scalar values only, text
    scrubbed (a path keeps its base name), at most 4 KB. Never raises."""
    out = {}
    try:
        with open(str(path) + ".json", encoding="utf-8") as f:
            side = json.load(f)
        if isinstance(side, dict):
            for k in SOURCE_KEYS:
                v = side.get(k)
                if isinstance(v, (str, int, float, bool)):
                    out[k] = v
    except (OSError, ValueError, TypeError):
        pass
    for k, v in (given or {}).items():
        if isinstance(k, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", k) and isinstance(v, (str, int, float, bool)):
            out[k] = v
    for k, v in list(out.items()):
        if isinstance(v, str):
            out[k] = scrub(v, 300)
    while out and len(json.dumps(out, ensure_ascii=False)) > 4000:
        out.pop(next(reversed(out)))
    return out


def ffmpeg_exe():
    """FILM_FFMPEG (a path, or 'off'), else ffmpeg on PATH, else None. Never downloaded."""
    env = (os.environ.get("FILM_FFMPEG") or "").strip()
    if env.lower() in ("off", "0", "no", "false"):
        return None
    if env:
        return env if os.path.isfile(env) or shutil.which(env) else None
    return shutil.which("ffmpeg")


def _proxy_on():
    return (os.environ.get("FILM_REVIEW_PROXY") or "").strip().lower() not in ("off", "0", "no", "false")


def _run_ffmpeg(args, out, timeout):
    exe = ffmpeg_exe()
    if not exe:
        warn_once("ffmpeg not found (FILM_FFMPEG or PATH): videos are published without poster/proxy")
        return None
    kw = {"creationflags": BELOW_NORMAL | 0x08000000} if os.name == "nt" else {}
    if os.name != "nt" and hasattr(os, "nice"):
        kw["preexec_fn"] = lambda: os.nice(10)
    try:
        r = subprocess.run([exe, "-hide_banner", "-nostdin", "-v", "error", "-y"] + args + [out],
                           capture_output=True, timeout=timeout, **kw)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        warn_once(f"ffmpeg failed ({type(e).__name__}): no poster/proxy")
        return None
    if r.returncode or not os.path.isfile(out) or not os.path.getsize(out):
        warn_once(f"ffmpeg failed (exit {r.returncode}): no poster/proxy for some videos")
        return None
    return out


def make_video_poster(src, out, duration=None):
    """The middle frame of src as a 640 px JPEG at out (CPU ffmpeg, low priority) -> out, or None."""
    mid = max(0.0, (duration or 0) / 2.0)
    return _run_ffmpeg(["-ss", f"{mid:.3f}", "-i", src, "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4"], out, 120)


def make_video_proxy(src, out):
    """A 720p H.264 copy of src at out (libx264 veryfast crf 26, faststart; CPU only, no hardware encoder, low
    priority, at most FFMPEG_TIMEOUT s) -> out, or None."""
    return _run_ffmpeg(["-i", src, "-vf", "scale=-2:720", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-c:a", "aac", "-b:a", "128k"], out,
                       FFMPEG_TIMEOUT)


def image_size(path):
    """(width, height) from a PNG, JPEG, WebP or GIF header (stdlib), else None."""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                return struct.unpack(">II", head[16:24])
            if head[:6] in (b"GIF87a", b"GIF89a"):
                return struct.unpack("<HH", head[6:10])
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                kind = head[12:16]
                if kind == b"VP8X":
                    f.seek(24)
                    b = f.read(6)
                    return int.from_bytes(b[0:3], "little") + 1, int.from_bytes(b[3:6], "little") + 1
                if kind == b"VP8 ":
                    f.seek(26)
                    w, h = struct.unpack("<HH", f.read(4))
                    return w & 0x3FFF, h & 0x3FFF
                if kind == b"VP8L":
                    f.seek(21)
                    b = f.read(4)
                    bits = int.from_bytes(b, "little")
                    return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    m = f.read(2)
                    if len(m) < 2 or m[0] != 0xFF:
                        return None
                    while m[1] == 0xFF:
                        m = m[1:] + f.read(1)
                    if 0xC0 <= m[1] <= 0xCF and m[1] not in (0xC4, 0xC8, 0xCC):
                        f.read(3)
                        h, w = struct.unpack(">HH", f.read(4))
                        return w, h
                    if m[1] in (0xD8, 0x01) or 0xD0 <= m[1] <= 0xD7:
                        continue
                    ln = struct.unpack(">H", f.read(2))[0]
                    f.seek(ln - 2, 1)
    except (OSError, struct.error, ValueError, IndexError):
        return None
    return None
