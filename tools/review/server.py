#!/usr/bin/env python3
"""Film Lab review server: live status of 3D builds and renders, a model viewer and a video timeline (tools/review/).

Runs in the film-lab-review container (tools/review/docker-compose.yml); standard library only.

  python server.py --db /data/review.db --media /media --web /app/web [--public-port 8790] [--ingest-port 8791]

Two listeners:
  public 8790 (read-only: GET/HEAD only, every other method is 405)
      /                      the web app (tools/review/web/), no directory listing
      /api/health            {"ok": true, ...}
      /api/builds            every build, newest first (summary rows, with tags and a display name)
      /api/builds/<id>       one build with its steps, renders and jobs
      /api/builds/<id>/steps | /renders | /jobs
      /api/renders           every render of every build, plus the video rows (the timeline's library)
      /api/tree[?archived=1] projects -> episodes (+ Dùng chung) -> sections -> items, counts per node (#80)
      /api/projects          <media>/_projects.json (labels, episode order, chapters, assets)
      /api/pipelines         pipelines.json: sections and the steps of each asset pipeline (#81)
      /api/assets?project=P[&episode=E]       the asset x step grid; /api/assets/<project>/<asset>: the asset page
      /api/videos?project=&episode=&shot=&asset=&build=&kind=   the Video section (videos + legacy renders, #82)
      /api/builds/<id>/files | /zip           the build's media files; all of them as one ZIP (stored, at most
                             REVIEW_ZIP_MAX_MB, MAX_ZIPS at once)
                             /api/builds, tree, assets, videos and renders are cached per data revision (every
                             stored event and every change of _projects.json, pipelines.json or the tag files is a
                             new one); at most API_HEAVY of them are computed at once, a request that waits longer
                             than API_WAIT s answers 503 + Retry-After (#156)
      /api/tags              the tag registry (tags.json, merged with <media>/_tags.json): groups, colours, labels
      /api/metrics?window=10m|24h   machine metrics from monitor.py: 2 s samples (10 min, memory) or 1 min averages
                             (24 h, SQLite), plus the latest full sample
      /api/comfy             ComfyUI state from monitor.py: up, queue, current job's steps, last 10 jobs (+ linked build)
      /api/stream            Server-Sent Events: build, step, progress, render, job, done, fail, metrics, comfy
                             (metrics and comfy: at most one each per 2 s, not replayed) + heartbeat; at most
                             MAX_SSE streams at once (503 above), each closed after SSE_LIFETIME (EventSource reconnects)
      /media/<path>          files under the read-only media mount, HTTP Range (206/416), allowlisted types only;
                             ?dl=1 (or ?download=1): Content-Disposition attachment (save instead of play)
  ingest 8791 (write)
      POST /ingest/event     one JSON event (types above, plus video and mark); an optional header
                             X-Film-Review-Key (idempotency key, [A-Za-z0-9._:-]{8,128}): the same key again for the
                             same build and type stores nothing and answers {"ok": true, "duplicate": true} (a
                             client's retry after a timeout never doubles a step); unknown types and fields are refused
                             (400); a build's kind is set when it is created or restarted only; metrics and
                             comfy events carry no build. The Host header must be 127.0.0.1|localhost|[::1]:<port> and
                             every POST needs the header X-Film-Review: 1 (403 otherwise): a web page cannot send it
                             cross-origin without a CORS preflight, which this server never approves (DNS rebinding).
Public text: every stored string is scrubbed (an absolute path becomes its base name) and capped; old builds, steps,
renders, jobs and history rows are pruned (MAX_BUILDS, MAX_STEPS, ...). A slow client cannot hold a thread: socket
timeouts, a deadline for the request head, a bounded SSE lifetime.
The compose file publishes both ports on 127.0.0.1 only; ngrok tunnels 8790. This process is the only one that opens
the SQLite database (a named Docker volume): nothing else may share the .db file.
"""
import argparse
import base64
import collections
import email.utils
import hashlib
import json
import mimetypes
import os
import posixpath
import queue
import re
import socket
import sqlite3
import sys
import threading
import time
import unicodedata
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "1.4.0"
SCHEMA_VERSION = 3               # PRAGMA user_version; Store._migrate() brings an older database up to it
BUILD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
KINDS = ("model", "render", "clip", "demo", "image", "concept")     # image/concept: a gallery of generated images
TAG_GROUP = re.compile(r"^[a-z][a-z0-9_]{0,23}\Z")
TAG_VALUE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}\Z")
# Group names that are keys of every JavaScript object ({}.constructor ...): refused, the page keys objects by group.
RESERVED_GROUPS = frozenset({"constructor", "prototype", "__proto__", "tostring", "valueof", "hasownproperty",
                             "isprototypeof", "tolocalestring"})
MAX_TAG_GROUPS = 16
MAX_TAG_VALUES = 8               # per group
STATUSES = ("queued", "building", "rendering", "done", "failed")
JOB_TOOLS = ("blender", "comfy")
JOB_STATUSES = ("queued", "running", "done", "failed")
MAX_BODY = 256 * 1024
HEARTBEAT = 15.0
REPLAY = 500                     # events kept for SSE reconnects (Last-Event-ID)
CHUNK = 64 * 1024
METRICS_RING = 300               # 10 min of 2 s samples, in memory
MINUTE = 60.0                    # the 24 h history: one averaged row per minute in SQLite
KEEP_HISTORY = 24 * 3600.0
PUSH_EVERY = 2.0                 # SSE: at most one metrics and one comfy event per 2 s (the newest one wins)
MONITOR_STALE = 10.0             # no sample for this long: the monitor is shown as offline
MAX_SSE = 64                     # concurrent SSE streams; more answer 503
SSE_LIFETIME = 600.0             # an SSE stream ends after 10 min (the browser's EventSource reconnects at once)
SSE_SEND_TIMEOUT = 30.0          # a stalled SSE reader is dropped after this long
PUBLIC_TIMEOUT = 15.0            # socket timeout while a request is read (and of an idle keep-alive connection)
REQUEST_DEADLINE = 20.0          # the whole request head (line + headers) must arrive within this (slow loris)
SEND_TIMEOUT = 60.0              # one 64 KB chunk of a file must be taken by the client within this
MAX_BUILDS = 500                 # retention: the oldest builds (by updated) go, with their steps, renders and jobs
MAX_STEPS = 2000                 # per build: the lowest step numbers go
MAX_RENDERS = 500                # per build: the oldest go
MAX_JOBS = 200                   # per build: the oldest go
MAX_MINUTES = int(KEEP_HISTORY // MINUTE) + 60      # metrics_min rows, besides the 24 h age limit
MAX_VIDEOS = 500                 # per build: the oldest video rows go
MAX_MARKS = 5000                 # approval marks (asset steps and videos): the oldest go
MAX_ZIPS = 2                     # /api/builds/<id>/zip streams at once (503 + Retry-After above)
ZIP_MAX_MB = 2048                # REVIEW_ZIP_MAX_MB: a build bigger than this is refused (413)
ZIP_MIN_SECONDS = 600.0          # a zip download may take this long at least ...
ZIP_MIN_RATE = 256 * 1024        # ... or total / this (bytes per second); then the stream is cut (zip_deadline)
INGEST_HEADER = "X-Film-Review"
KEY_HEADER = "X-Film-Review-Key"   # optional idempotency key of one event (#156): a re-sent event is stored once
INGEST_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,128}\Z")
MAX_KEYS = 20000                 # idempotency keys kept (the oldest go) ...
KEEP_KEYS = 7 * 24 * 3600.0      # ... and none older than this
API_CACHE = 64                   # JSON bodies of /api/builds|tree|assets|videos|renders kept for one data revision
API_CACHE_BODY = 4 * 2 ** 20     # a bigger body is computed every time (never cached)
API_HEAVY = 2                    # that many of those are computed at once; the other requests wait ...
API_WAIT = 10.0                  # ... at most this long, then 503 + Retry-After (the ingest port is never starved)

MEDIA_TYPES = {
    ".glb": "model/gltf-binary", ".gltf": "model/gltf+json", ".bin": "application/octet-stream",
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".flac": "audio/flac",
    ".json": "application/json",
}
WEB_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".json": "application/json", ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}
WEB_TYPES[".wasm"] = "application/wasm"     # the Draco/Basis decoders of the model viewer (review-models)

# Event schema: type -> {field: (kind, required)}. "build" is implied for every type.
STR, NUM, INT, OBJ, PATH, BOOL, TAGS, SLUG, FOLDER = "str", "num", "int", "obj", "path", "bool", "tags", "slug", "folder"
# Image metadata of a step (a ComfyUI/Seedream image): stored in steps.meta, shown by the gallery (web/gallery.js).
STEP_META = {"prompt": STR, "seed": INT, "model": STR, "sampler_steps": INT, "seconds": NUM, "width": INT,
             "height": INT, "workflow": STR, "item": INT, "items": INT, "chosen": BOOL}
JOB_DETAIL = {"label": STR, "step": INT, "steps": INT, "item": INT, "items": INT, "eta": NUM}
VIDEO_KINDS = ("render", "clip", "turntable", "preview", "motion", "draft", "final", "other")
VIDEO_STATUSES = ("rendering", "done", "approved", "rejected")
MARK_STATUSES = ("approved", "redo", "running", "done", "clear")         # an asset step
VIDEO_MARKS = ("approved", "rejected", "clear")                        # a video
SHOT_ID = re.compile(r"^s\d{2,3}\Z")
# folder of a build in the project tree: <episode or _chung>/<section>[/<item>] (#80)
FOLDER_RE = re.compile(r"^[a-z0-9_][a-z0-9._-]{0,47}(/[a-z0-9][a-z0-9._-]{0,47}){0,2}\Z")
EVENTS = {
    "build": {"title": (STR, False), "kind": (STR, False), "project": (STR, False), "expected_steps": (INT, False),
              "status": (STR, False), "restart": (BOOL, False), "tags": (TAGS, False), "folder": (FOLDER, False),
              "asset": (SLUG, False), "pipeline": (SLUG, False), "pipeline_step": (SLUG, False),
              "archived": (BOOL, False)},
    "step": dict({"label": (STR, True), "n": (INT, False), "glb": (PATH, False), "image": (PATH, False),
                  "stats": (OBJ, False), "asset": (SLUG, False), "pipeline_step": (SLUG, False),
                  "original": (PATH, False)}, **{k: (t, False) for k, t in STEP_META.items()}),
    "progress": {"progress": (NUM, True), "message": (STR, False), "status": (STR, False)},
    "render": {"label": (STR, True), "video": (PATH, False), "image": (PATH, False), "frames": (INT, False),
               "fps": (NUM, False), "duration": (NUM, False), "engine": (STR, False),
               "seconds_per_frame": (NUM, False)},
    "job": dict({"job": (STR, False), "tool": (STR, True), "status": (STR, True), "progress": (NUM, False),
                 "gpu_s": (NUM, False), "message": (STR, False)}, **{k: (t, False) for k, t in JOB_DETAIL.items()}),
    "done": {"message": (STR, False)},
    "fail": {"message": (STR, False)},
    # a video of the project's Video section (#82): renders, AI clips, turntables, drafts
    "video": {"label": (STR, True), "video": (PATH, True), "proxy": (PATH, False), "poster": (PATH, False),
              "video_kind": (STR, False), "shot": (STR, False), "engine": (SLUG, False), "version": (INT, False),
              "asset": (SLUG, False), "project": (SLUG, False), "episode": (SLUG, False),
              "pipeline_step": (SLUG, False), "duration": (NUM, False), "width": (INT, False),
              "height": (INT, False), "fps": (NUM, False), "frames": (INT, False), "status": (STR, False),
              "progress": (NUM, False), "source": (OBJ, False)},
    # the director's approval (#81): an asset step (project, asset, step) or a video (video)
    "mark": {"project": (SLUG, False), "asset": (SLUG, False), "step": (SLUG, False), "video": (PATH, False),
             "status": (STR, True), "file": (PATH, False), "note": (STR, False)},
}
MAX_STR = {"title": 200, "label": 200, "message": 500, "project": 100, "engine": 60, "job": 100, "kind": 20,
           "status": 20, "tool": 20, "prompt": 2000, "model": 120, "workflow": 60, "note": 500, "video_kind": 20,
           "shot": 4}
# Integer/number ranges of the optional fields (inclusive); the lower bound 0 also covers "must be >= 0".
RANGES = {"seed": (0, 2 ** 64 - 1), "sampler_steps": (1, 10000), "seconds": (0, 1e7), "width": (1, 65535),
          "height": (1, 65535), "item": (1, 100000), "items": (1, 100000), "step": (0, 10 ** 7),
          "steps": (1, 10 ** 7), "eta": (0, 1e8), "version": (0, 9999)}

# Anything that looks like an absolute path: UNC (\\server\share\...), a drive (C:\..., D:/...), POSIX (/home/x/...,
# ~/x/...). A segment before a separator may hold spaces ("C:\Program Files\..."), the last one may not. Stored and
# public text keeps the base name only. client.py has the same pattern (a test keeps the two equal).
PATHLIKE = re.compile(r"(?:\\\\|(?<![A-Za-z0-9])[A-Za-z]:[\\/]|(?<![\w.:/~-])~?/(?=[^\s/]))"
                      r"(?:[^\\/\"'<>|\r\n]*[\\/])*[^\s\\/\"'<>|]*")
CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def _basename(m):
    parts = [p.strip() for p in re.split(r"[\\/]", m.group(0)) if p.strip()]
    last = parts[-1] if parts else ""
    return "\u2026" if not last or re.fullmatch(r"[A-Za-z]:|~", last) else last


def scrub(text, limit=500):
    """Public text: every absolute path -> its base name ('…' when it has none), control characters -> one space,
    at most `limit` characters."""
    if not isinstance(text, str):
        return text
    return PATHLIKE.sub(_basename, CONTROL.sub(" ", text)).strip()[:limit]


def scrub_obj(v, depth=0):
    """scrub() every string (keys too) of a JSON value (the stats of a step)."""
    if isinstance(v, str):
        return scrub(v, 200)
    if isinstance(v, (dict, list)) and depth >= 8:
        return None                 # deeper than 8 levels: dropped, never served unscrubbed (an absolute path)
    if isinstance(v, dict):
        return {scrub(str(k), 60): scrub_obj(x, depth + 1) for k, x in v.items()}
    if isinstance(v, list):
        return [scrub_obj(x, depth + 1) for x in v]
    return v

# kind is checked in validate() (KINDS), not by the table: a new kind never needs a table rebuild again.
BUILDS_TABLE = """
CREATE TABLE IF NOT EXISTS {name} (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  kind TEXT NOT NULL,
  project TEXT,
  status TEXT NOT NULL CHECK (status IN ('queued','building','rendering','done','failed')),
  progress REAL NOT NULL DEFAULT 0 CHECK (progress >= 0 AND progress <= 1),
  expected_steps INTEGER,
  current TEXT,
  message TEXT,
  thumb TEXT,
  started REAL NOT NULL,
  updated REAL NOT NULL,
  finished REAL,
  tags TEXT,
  folder TEXT,
  asset TEXT,
  pipeline TEXT,
  pstep TEXT,
  archived REAL
);
"""
BUILD_V3 = (("folder", "TEXT"), ("asset", "TEXT"), ("pipeline", "TEXT"), ("pstep", "TEXT"), ("archived", "REAL"))
STEP_V3 = (("asset", "TEXT"), ("pstep", "TEXT"), ("original", "TEXT"))
VIDEO_COLS = ("label", "video", "proxy", "poster", "project", "episode", "shot", "video_kind", "engine", "version",
              "asset", "pstep", "duration", "width", "height", "fps", "frames", "status", "progress", "source")
BUILD_COLS = ("id", "title", "kind", "project", "status", "progress", "expected_steps", "current", "message", "thumb",
              "started", "updated", "finished")
SCHEMA = BUILDS_TABLE.format(name="builds") + """
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY,
  build TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
  n INTEGER NOT NULL,
  label TEXT NOT NULL,
  stats TEXT,
  glb TEXT,
  image TEXT,
  t REAL NOT NULL,
  meta TEXT,
  asset TEXT,
  pstep TEXT,
  original TEXT,
  UNIQUE (build, n)
);
CREATE TABLE IF NOT EXISTS renders (
  id INTEGER PRIMARY KEY,
  build TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  video TEXT,
  image TEXT,
  frames INTEGER,
  fps REAL,
  duration REAL,
  engine TEXT,
  seconds_per_frame REAL,
  t REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  build TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
  job TEXT NOT NULL,
  tool TEXT NOT NULL CHECK (tool IN ('blender','comfy')),
  status TEXT NOT NULL CHECK (status IN ('queued','running','done','failed')),
  progress REAL,
  gpu_s REAL,
  message TEXT,
  started REAL NOT NULL,
  t REAL NOT NULL,
  label TEXT,
  step INTEGER,
  steps INTEGER,
  item INTEGER,
  items INTEGER,
  eta REAL,
  UNIQUE (build, job)
);
CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY,
  build TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  video TEXT NOT NULL,
  proxy TEXT,
  poster TEXT,
  project TEXT,
  episode TEXT,
  shot TEXT,
  video_kind TEXT,
  engine TEXT,
  version INTEGER,
  asset TEXT,
  pstep TEXT,
  duration REAL,
  width INTEGER,
  height INTEGER,
  fps REAL,
  frames INTEGER,
  status TEXT,
  progress REAL,
  source TEXT,
  t REAL NOT NULL,
  UNIQUE (build, video)
);
CREATE TABLE IF NOT EXISTS marks (
  id INTEGER PRIMARY KEY,
  project TEXT,
  asset TEXT,
  step TEXT,
  video TEXT,
  status TEXT NOT NULL,
  file TEXT,
  note TEXT,
  t REAL NOT NULL,
  UNIQUE (project, asset, step),
  UNIQUE (video)
);
CREATE TABLE IF NOT EXISTS metrics_min (
  t INTEGER PRIMARY KEY,
  data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingest_keys (
  key TEXT PRIMARY KEY,
  t REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS steps_build ON steps(build, n);
CREATE INDEX IF NOT EXISTS renders_build ON renders(build, t);
CREATE INDEX IF NOT EXISTS jobs_build ON jobs(build, t);
CREATE INDEX IF NOT EXISTS videos_build ON videos(build, t);
"""


class BadEvent(ValueError):
    """400: the event does not match the schema."""


# ------------------------------------------------------------------ validation
def safe_rel(path):
    """A media path relative to the media root ('build/file.glb') or None when it could leave the root."""
    if not isinstance(path, str) or not path or len(path) > 400 or "\x00" in path or "\\" in path:
        return None
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return None
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return path


def validate(ev):
    """-> (type, build id, clean fields). Raises BadEvent."""
    if not isinstance(ev, dict):
        raise BadEvent("the body must be a JSON object")
    kind = ev.get("type")
    if kind not in EVENTS:
        raise BadEvent(f"unknown event type {kind!r} (one of {', '.join(EVENTS)})")
    bid = ev.get("build")
    if not isinstance(bid, str) or not BUILD_ID.match(bid):
        raise BadEvent("build must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}")
    schema = EVENTS[kind]
    extra = sorted(set(ev) - set(schema) - {"type", "build"})
    if extra:
        raise BadEvent(f"{kind}: unknown field(s) {', '.join(extra)}")
    out = {}
    for name, (ftype, required) in schema.items():
        v = ev.get(name)
        if v is None:
            if required:
                raise BadEvent(f"{kind}: {name} is required")
            continue
        if ftype == STR:
            if not isinstance(v, str):
                raise BadEvent(f"{kind}: {name} must be a string")
            v = scrub(v, MAX_STR.get(name, 200))
        elif ftype in (NUM, INT):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
                raise BadEvent(f"{kind}: {name} must be a number")
            if ftype == INT:
                if int(v) != v:
                    raise BadEvent(f"{kind}: {name} must be an integer")
                v = int(v)
        elif ftype == BOOL:
            if not isinstance(v, bool):
                raise BadEvent(f"{kind}: {name} must be true or false")
        elif ftype == OBJ:
            if not isinstance(v, dict):
                raise BadEvent(f"{kind}: {name} must be an object")
            if len(json.dumps(v)) > 8192:
                raise BadEvent(f"{kind}: {name} is too large (8 KB)")
            v = scrub_obj(v)
        elif ftype == PATH:
            if safe_rel(v) is None or not v.startswith(bid + "/"):
                raise BadEvent(f"{kind}: {name} must be a media path under '{bid}/' (no '..', no absolute path)")
        elif ftype == TAGS:
            v = clean_tags(v, f"{kind}: {name}")
        elif ftype == SLUG:
            if not isinstance(v, str) or not TAG_VALUE.match(v):
                raise BadEvent(f"{kind}: {name} must be a slug ({TAG_VALUE.pattern})")
        elif ftype == FOLDER:
            if not isinstance(v, str) or not FOLDER_RE.match(v):
                raise BadEvent(f"{kind}: {name} must be <episode>/<section>[/<item>] ({FOLDER_RE.pattern})")
        if name in RANGES and ftype in (NUM, INT) and not RANGES[name][0] <= v <= RANGES[name][1]:
            lo, hi = RANGES[name]
            raise BadEvent(f"{kind}: {name} must be {lo:g}..{hi:g}")
        out[name] = v
    if kind == "build":
        if "kind" in out and out["kind"] not in KINDS:
            raise BadEvent(f"build: kind must be one of {', '.join(KINDS)}")
        if "status" in out and out["status"] not in STATUSES:
            raise BadEvent(f"build: status must be one of {', '.join(STATUSES)}")
        if "expected_steps" in out and not 0 < out["expected_steps"] <= 100000:
            raise BadEvent("build: expected_steps must be 1..100000")
    if kind == "progress":
        if not 0 <= out["progress"] <= 1:
            raise BadEvent("progress: progress must be 0..1")
        if "status" in out and out["status"] not in ("queued", "building", "rendering"):
            raise BadEvent("progress: status must be queued, building or rendering")
    if kind == "step" and "n" in out and not 0 < out["n"] <= 100000:
        raise BadEvent("step: n must be 1..100000")
    if kind == "render" and not (out.get("video") or out.get("image")):
        raise BadEvent("render: video or image is required")
    if kind == "video":
        if "video_kind" in out and out["video_kind"] not in VIDEO_KINDS:
            raise BadEvent(f"video: video_kind must be one of {', '.join(VIDEO_KINDS)}")
        if "status" in out and out["status"] not in VIDEO_STATUSES:
            raise BadEvent(f"video: status must be one of {', '.join(VIDEO_STATUSES)}")
        if "shot" in out and not SHOT_ID.match(out["shot"]):
            raise BadEvent("video: shot must look like s21 (s + 2 or 3 digits)")
        if "progress" in out and not 0 <= out["progress"] <= 1:
            raise BadEvent("video: progress must be 0..1")
        if "engine" in out and len(out["engine"]) > 40:
            raise BadEvent("video: engine must be at most 40 characters")
        if "source" in out and len(json.dumps(out["source"])) > 4096:
            raise BadEvent("video: source is too large (4 KB)")
    if kind == "mark":
        if out.get("video"):
            if any(k in out for k in ("project", "asset", "step", "file")):
                raise BadEvent("mark: a video mark takes video, status and note only")
            if out["status"] not in VIDEO_MARKS:
                raise BadEvent(f"mark: a video status must be one of {', '.join(VIDEO_MARKS)}")
        else:
            missing = [k for k in ("project", "asset", "step") if k not in out]
            if missing:
                raise BadEvent(f"mark: {', '.join(missing)} required (or video)")
            if out["status"] not in MARK_STATUSES:
                raise BadEvent(f"mark: status must be one of {', '.join(MARK_STATUSES)}")
    if kind == "job":
        if out["tool"] not in JOB_TOOLS:
            raise BadEvent(f"job: tool must be one of {', '.join(JOB_TOOLS)}")
        if out["status"] not in JOB_STATUSES:
            raise BadEvent(f"job: status must be one of {', '.join(JOB_STATUSES)}")
        if "progress" in out and not 0 <= out["progress"] <= 1:
            raise BadEvent("job: progress must be 0..1")
        if "step" in out and "steps" in out and out["step"] > out["steps"]:
            raise BadEvent("job: step must be <= steps")
    if "item" in out and "items" in out and out["item"] > out["items"]:
        raise BadEvent(f"{kind}: item must be <= items")
    for name in ("fps", "duration", "seconds_per_frame", "gpu_s", "frames"):
        if name in out and out[name] < 0:
            raise BadEvent(f"{kind}: {name} must be >= 0")
    return kind, bid, out


def clean_tags(v, where="tags"):
    """{group: value | [values]} -> {group: [values]} (deduplicated, order kept). Group and value must be slugs (the
    client normalises them first): nothing but [a-z0-9._-] ever reaches the public page. An empty list removes the
    group when it is merged into a build's tags. Raises BadEvent."""
    if not isinstance(v, dict):
        raise BadEvent(f"{where} must be an object {{group: value or [values]}}")
    if len(v) > MAX_TAG_GROUPS:
        raise BadEvent(f"{where}: at most {MAX_TAG_GROUPS} groups")
    out = {}
    for group, vals in v.items():
        if not isinstance(group, str) or not TAG_GROUP.match(group) or group in RESERVED_GROUPS:
            raise BadEvent(f"{where}: group {str(group)[:30]!r} must match {TAG_GROUP.pattern} "
                           f"(and not be {', '.join(sorted(RESERVED_GROUPS))})")
        if isinstance(vals, str):
            vals = [vals]
        if not isinstance(vals, list) or len(vals) > MAX_TAG_VALUES:
            raise BadEvent(f"{where}.{group}: a value or a list of at most {MAX_TAG_VALUES}")
        clean = []
        for x in vals:
            if not isinstance(x, str) or not TAG_VALUE.match(x):
                raise BadEvent(f"{where}.{group}: value {str(x)[:30]!r} must match {TAG_VALUE.pattern}")
            if x not in clean:
                clean.append(x)
        out[group] = clean
    return out


def public_meta(meta):
    """Step metadata for the API: `seed` is also given as the string `seed_str` (exact: a browser parses JSON numbers
    as doubles, which round a seed above 2**53)."""
    meta = dict(meta or {})
    if isinstance(meta.get("seed"), int) and not isinstance(meta["seed"], bool):
        meta["seed_str"] = str(meta["seed"])
    return meta


def merge_tags(stored, given):
    """The build's tags after an event: each given group replaces the stored one; an empty list removes it."""
    out = {g: list(v) for g, v in (stored or {}).items()}
    for g, vals in (given or {}).items():
        if vals:
            out[g] = list(vals)
        else:
            out.pop(g, None)
    return dict(list(out.items())[:MAX_TAG_GROUPS])


# ------------------------------------------------------------------ tag registry and inference (old builds)
def fold(text):
    """Lower case ASCII: 'Phượng hoàng Đỏ' -> 'phuong hoang do' (accents and đ folded)."""
    text = str(text or "").replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower()


def slugify(text, most=48):
    s = re.sub(r"[^a-z0-9._-]+", "-", fold(text)).strip("-._")[:most].strip("-._")
    return s if s and TAG_VALUE.match(s) else None


class Registry:
    """tags.json (shipped with the server) merged with the optional <media>/_tags.json (project labels, e.g. the subjects
    of a series, kept out of the repo); re-read when either file changes. Never raises: a broken file counts as empty.
    Labels are public text: scrubbed like every other string."""

    def __init__(self, path, overlay=None):
        self.paths = [p for p in (path, overlay) if p]
        self.sig = None
        self.data = {"version": 1, "groups": {}}
        self.lock = threading.Lock()

    def get(self):
        sig = []
        for p in self.paths:
            try:
                st = os.stat(p)
                sig.append((p, st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((p, None, None))
        with self.lock:
            if sig != self.sig:
                self.sig = sig
                self.data = {"version": 1, "groups": read_registry([p for p, m, _ in sig if m is not None])}
            return self.data


def read_registry(paths):
    """Groups of the registry files, later files merged over earlier ones (values added or relabelled)."""
    groups = {}
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("groups"), dict):
            continue
        for name, g in doc["groups"].items():
            if not isinstance(g, dict) or not TAG_GROUP.match(str(name)) or name in RESERVED_GROUPS:
                continue
            cur = groups.setdefault(name, {"label": name, "color": "#8d9ab2", "values": {}})
            if isinstance(g.get("values"), dict):
                cur["values"].update({str(a): scrub(str(b), 60) for a, b in g["values"].items()
                                      if TAG_VALUE.match(str(a))})
            for k in ("label", "color"):
                if isinstance(g.get(k), str):
                    cur[k] = scrub(g[k], 60)
            if isinstance(g.get("open"), bool):
                cur["open"] = g["open"]
            if isinstance(g.get("pattern"), str):
                cur["pattern"] = g["pattern"][:200]
            if isinstance(g.get("labels_re"), list):
                cur["labels_re"] = [[str(x[0])[:200], scrub(str(x[1]), 60)] for x in g["labels_re"]
                                    if isinstance(x, list) and len(x) == 2][:10]
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", cur["color"]):
                cur["color"] = "#8d9ab2"
    return groups


ENGINE_RULES = ((r"blender", "blender"), (r"qwen", "comfy-qwen"), (r"(?<![a-z0-9])h3(?![a-z0-9])|minimax", "comfy-h3"),
                (r"seedance", "seedance"), (r"seedream", "seedream"), (r"(?<![a-z-])toon(?![a-z-])", "toon"),
                (r"three\.?js", "three"), (r"(?<![a-z])tts(?![a-z])|vieneu", "tts"))
LOOK_RULES = ((r"realistic|ta thuc|chan thuc|chan-thuc", "realistic"), (r"ink[- ]?wash|thuy[- ]mac", "ink-wash"),
              (r"toon[- ]ink", "toon-ink"), (r"(?<![a-z])clay(?![a-z])|dat set", "clay"),
              (r"gr[ae]y[- ]?layout|layout xam", "grey-layout"))
STAGE_RULES = ((r"lookdev", "lookdev"), (r"(?<![a-z0-9])g2(?![0-9])", "g2"), (r"(?<![a-z0-9])g3(?![0-9])", "g3"),
               (r"(?<![a-z])final(?![a-z])|ban cuoi", "final"))
KIND_RULES = ((r"(?<![a-z])concept(?![a-z])", "concept"), (r"turntable|(?<![a-z0-9])tt(?![a-z0-9])", "turntable"))
EPISODE = re.compile(r"(?<![a-z0-9])q\s*0*(\d{1,2})\s*[·.\-_ ]?\s*t\s*0*(\d{1,2})(?![0-9])"
                     r"|(?<![a-z0-9])ep\s*0*(\d{1,3})(?![0-9])")
SHOT = re.compile(r"(?<![a-z0-9])s(\d{2,3})(?![0-9])")


def infer_tags(bid, title, kind, project, registry=None):
    """Tags of a build that was published without any (old builds, old callers), guessed from its id, title, kind and
    project: kind, engine, look, stage, episode, shot, project and the registry's subjects. Only what is recognised."""
    text = fold(f"{bid} {title or ''}").replace("_", " ")
    tags = {}
    k = kind if kind in KINDS else None
    for pat, val in KIND_RULES:
        if re.search(pat, text):
            k = val
            break
    if k:
        tags["kind"] = [k]
    for group, rules in (("engine", ENGINE_RULES), ("look", LOOK_RULES), ("stage", STAGE_RULES)):
        vals = list(dict.fromkeys(v for pat, v in rules if re.search(pat, text)))
        if group == "look" and "grey-layout" in vals:
            vals = ["grey-layout"]
        if vals:
            tags[group] = vals[:MAX_TAG_VALUES]
    m = EPISODE.search(text)
    if m:
        tags["episode"] = [f"q{int(m.group(1)):02d}t{int(m.group(2)):02d}" if m.group(1) else f"ep{int(m.group(3)):02d}"]
    shots = list(dict.fromkeys(f"s{int(x):02d}" for x in SHOT.findall(text)))
    if shots:
        tags["shot"] = shots[:MAX_TAG_VALUES]
    if project and slugify(project):
        tags["project"] = [slugify(project)]
    groups = (registry.get() if registry else {}).get("groups") or {}
    subs = []
    for slug, label in ((groups.get("subject") or {}).get("values") or {}).items():
        words = [slug.replace("-", " ").replace("_", " ")] + ([fold(label)] if label else [])
        if any(w and re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", text.replace("-", " "))
               for w in words):
            subs.append(slug)
    if subs:
        tags["subject"] = subs[:MAX_TAG_VALUES]
    return tags


def _tag_like(part):
    p = fold(part).strip()
    if not p or len(p.split()) > 3:
        return False
    if EPISODE.fullmatch(p) or SHOT.fullmatch(p) or p in ("image", "render", "model", "clip"):
        return True
    return any(re.search(pat, p) for pat, _ in ENGINE_RULES + LOOK_RULES + STAGE_RULES + KIND_RULES)


def display_name(title):
    """The title without the annotations that are chips now: '(Blender, realistic)', '(Qwen-Image)', ' · Q1·T3'.
    An annotation goes only when every part of it is recognised; never empty."""
    t = str(title or "")
    t2 = re.sub(r"\s*\(([^()]{1,80})\)",
                lambda m: "" if all(_tag_like(x) for x in m.group(1).split(",")) else m.group(0), t)
    parts = re.split(r"\s+·\s+", t2)
    if len(parts) > 1:
        parts = [parts[0]] + [p for p in parts[1:] if not _tag_like(p)]
    out = " · ".join(parts).strip(" ·-")
    return out or t


# ------------------------------------------------------------------ project tree, pipelines, assets (#80 #81 #82)
DEFAULT_PIPELINES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pipelines.json")
PROJECTS_FILE = "_projects.json"   # in the media root, like _tags.json: project/episode/asset labels (hand-edited)
SLUG_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}\Z")
NO_PROJECT, SHARED = "_khac", "_chung"
NO_PROJECT_LABEL, SHARED_LABEL, ARCHIVE_LABEL = "Chưa xếp dự án", "Dùng chung", "Lưu trữ"
ASSET_SECTIONS = ("sinh-vat", "boi-canh")
ACTIVE_STATUSES = ("queued", "building", "rendering")
EMPTY_PIPELINES = {"sections": [], "pipelines": {}, "watch": [], "infer": []}


def _compile(pat, where, warn):
    try:
        return re.compile(pat, re.I)
    except (re.error, TypeError, ValueError, OverflowError, RecursionError):
        warn(f"{where}: bad regex dropped")
        return None


def _warn(msg):
    try:
        sys.stderr.write(f"review: WARN {msg}\n")
    except Exception:
        pass


def load_pipelines(path, warn=None):
    """pipelines.json -> {"sections": [[id, label]], "pipelines": {id: {label, section, steps: [{id, label, gate}]}},
    "watch": [rule], "infer": [rule]} with every rule's regex compiled ("re"). Ids must be slugs; a rule whose regex
    does not compile is dropped (one WARN); a missing or broken file gives empty tables. Never raises."""
    warn = warn or _warn
    out = {"sections": [], "pipelines": {}, "watch": [], "infer": []}
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError, TypeError):
        return out
    if not isinstance(doc, dict):
        return out
    for x in doc.get("sections") or []:
        if isinstance(x, list) and len(x) == 2 and SLUG_ID.match(str(x[0])):
            out["sections"].append([str(x[0]), scrub(str(x[1]), 60)])
    pipes = doc.get("pipelines") if isinstance(doc.get("pipelines"), dict) else {}
    for pid, p in pipes.items():
        if not SLUG_ID.match(str(pid)) or not isinstance(p, dict):
            continue
        steps = []
        for st in p.get("steps") or []:
            if isinstance(st, dict) and SLUG_ID.match(str(st.get("id", ""))):
                steps.append({"id": st["id"], "label": scrub(str(st.get("label") or st["id"]), 60),
                              "gate": bool(st.get("gate"))})
        out["pipelines"][pid] = {"label": scrub(str(p.get("label") or pid), 60),
                                 "section": str(p.get("section") or "khac"), "steps": steps}
    for key in ("watch", "infer"):
        for i, r in enumerate(doc.get(key) or []):
            if not isinstance(r, dict) or not isinstance(r.get("match"), str):
                continue
            rx = _compile(r["match"], f"pipelines.json {key}[{i}]", warn)
            if rx is None:
                continue
            rule = {k: v for k, v in r.items() if k != "match" and isinstance(v, (str, bool, int))}
            for k in ("pipeline", "step", "section"):
                if k in rule and not SLUG_ID.match(str(rule[k])):
                    rule.pop(k)
            rule["re"] = rx
            out[key].append(rule)
    return out


class FileTable:
    """A JSON file re-read when it changes (mtime + size), like Registry; never raises."""

    def __init__(self, path, reader):
        self.path, self.reader = path, reader
        self.sig = False
        self.data = reader(None)
        self.lock = threading.Lock()

    def get(self):
        try:
            st = os.stat(self.path)
            sig = (st.st_mtime_ns, st.st_size)
        except (OSError, TypeError, ValueError):
            sig = None
        with self.lock:
            if sig != self.sig:
                self.sig = sig
                try:
                    self.data = self.reader(self.path if sig else None)
                except Exception:
                    self.data = self.reader(None)
            return self.data


def read_pipelines(path):
    return load_pipelines(path) if path else dict(EMPTY_PIPELINES)


def _num(v, default):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def read_projects(path):
    """<media>/_projects.json -> {id: {label, order, cover, match: [re], episodes: {ep: {label, order, chapters}},
    assets: {slug: {label, pipeline}}}}. Labels are public text (scrubbed); a bad entry is skipped. Never raises."""
    out = {}
    if not path:
        return out
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return out
    projects = doc.get("projects") if isinstance(doc, dict) else None
    if not isinstance(projects, dict):
        return out
    for pid, p in projects.items():
        if not SLUG_ID.match(str(pid)) or not isinstance(p, dict):
            continue
        rec = {"label": scrub(str(p.get("label") or pid), 80), "order": _num(p.get("order"), 999),
               "cover": p["cover"] if safe_rel(p.get("cover")) else None, "match": [], "episodes": {}, "assets": {}}
        for pat in p.get("match") or []:
            rx = _compile(pat, f"_projects.json {pid}.match", lambda m: None) if isinstance(pat, str) else None
            if rx is not None:
                rec["match"].append(rx)
        eps = p.get("episodes") if isinstance(p.get("episodes"), dict) else {}
        for ep, e in eps.items():
            if not TAG_VALUE.match(str(ep)) or not isinstance(e, dict):
                continue
            chapters = []
            for c in e.get("chapters") or []:
                if isinstance(c, dict) and TAG_VALUE.match(str(c.get("id", ""))):
                    shots = [x for x in (c.get("shots") or []) if isinstance(x, str) and SHOT_ID.match(x)][:2]
                    chapters.append({"id": c["id"], "label": scrub(str(c.get("label") or c["id"]), 80),
                                     "shots": shots})
            rec["episodes"][ep] = {"label": scrub(str(e.get("label") or ep), 80), "order": _num(e.get("order"), 999),
                                   "chapters": chapters}
        assets = p.get("assets") if isinstance(p.get("assets"), dict) else {}
        for slug, a in assets.items():
            if not TAG_VALUE.match(str(slug)) or not isinstance(a, dict):
                continue
            pipe = a.get("pipeline") if isinstance(a.get("pipeline"), str) and SLUG_ID.match(a["pipeline"]) else None
            rec["assets"][slug] = {"label": scrub(str(a.get("label") or slug), 80), "pipeline": pipe}
        out[pid] = rec
    return out


def public_projects(projects):
    """_projects.json for the API (regexes as text)."""
    return {pid: dict(p, match=[r.pattern for r in p["match"]]) for pid, p in projects.items()}


def slug_label(slug):
    s = str(slug).replace("-", " ").replace("_", " ").strip()
    return s[:1].upper() + s[1:]


def registry_label(registry, group, value):
    """A tag value's label from the registry: its values table, else its labels_re ('q01t03' -> 'Q1·T3')."""
    g = ((registry.get() if registry else {}).get("groups") or {}).get(group) or {}
    if value in (g.get("values") or {}):
        return g["values"][value]
    for pat, repl in g.get("labels_re") or []:
        try:
            if re.search(pat, value):
                return re.sub(pat, re.sub(r"\$(\d)", lambda m: "\\" + m.group(1), repl), value)
        except (re.error, IndexError):
            continue
    return None


def infer_place(text, pipelines):
    """The first infer rule of pipelines.json matching the folded build id + title -> {asset, shot, pipeline, step,
    section, per_step_asset} (only what the rule gives), else {}."""
    for rule in pipelines.get("infer") or []:
        m = rule["re"].search(text)
        if not m:
            continue
        g = m.groupdict()
        out = {k: rule[k] for k in ("pipeline", "step", "section", "per_step_asset") if k in rule}
        for k in ("asset", "shot"):
            if g.get(k) and slugify(g[k]):
                out[k] = slugify(g[k])
        return out
    return {}


def known_assets(projects, registry):
    """{slug: (project or None, pipeline or None)}: _projects.json assets and the registry's subjects."""
    out = {}
    groups = (registry.get() if registry else {}).get("groups") or {}
    for slug in ((groups.get("subject") or {}).get("values") or {}):
        out.setdefault(slug, (None, None))
    for pid, p in projects.items():
        for slug, a in p["assets"].items():
            out[slug] = (pid, a.get("pipeline"))
    return out


EPISODE_PREFIX = re.compile(r"^(?:q\d\dt\d\d|ep\d{2,3})-")


def trim_asset(asset, known=None):
    """An inferred asset without the project/episode prefix of the build id: 'son-hai-kinh-huy' -> 'huy' when huy is a
    known asset (the longest known suffix wins), 'q01t03-huy' -> 'huy'."""
    for slug in sorted(known or (), key=len, reverse=True):
        if asset == slug or asset.endswith("-" + slug):
            return slug
    return EPISODE_PREFIX.sub("", asset) or asset


def asset_of(b, pipelines, known=None):
    """(asset, pipeline, step, infer result) of a build summary: its columns, else the infer rules, else a single
    subject tag, else a known asset its id ends with (son-hai-kinh-huy). Read time only: nothing is written back."""
    tags = b.get("tags") or {}
    inf = infer_place(fold(f"{b.get('id', '')} {b.get('title') or ''}"), pipelines)
    if inf.get("asset"):
        inf["asset"] = trim_asset(inf["asset"], known)
    asset = b.get("asset") or inf.get("asset")
    if not asset and len(tags.get("subject") or []) == 1:
        asset = tags["subject"][0]
    if not asset and known:
        bid = fold(b.get("id", ""))
        for slug in sorted(known, key=len, reverse=True):
            if bid == slug or bid.endswith("-" + slug):
                asset = slug
                break
    pipe = b.get("pipeline") or inf.get("pipeline")
    if asset and known and (known.get(asset) or (None, None))[1]:
        pipe = b.get("pipeline") or known[asset][1]
    return asset, pipe, b.get("pstep") or inf.get("step"), inf


def place_of(b, projects, pipelines, known=None):
    """Where a build summary sits in the project tree -> {project, episode, section, item, asset, pipeline, step}.
    project: column / tag / _projects.json match / the one project listing its episode / '_khac'; episode: folder /
    tag / '_chung'; section: folder / the asset pipeline's section / infer rules / kind / 'khac'; item: the asset
    (sinh-vat and boi-canh), the shot (shot), else the build id."""
    tags = b.get("tags") or {}
    bid = str(b.get("id", ""))
    folder = [x for x in str(b.get("folder") or "").split("/") if x]
    project = slugify(b.get("project")) if b.get("project") else None
    if not project or (project not in projects and (tags.get("project") or [None])[0] in projects):
        project = (tags.get("project") or [None])[0] or project
    if not project:
        for pid, p in projects.items():
            if any(r.search(bid) for r in p["match"]):
                project = pid
                break
    episode = folder[0] if folder else (tags.get("episode") or [None])[0]
    if not project and episode and episode != SHARED:
        owners = [pid for pid, p in projects.items() if episode in p["episodes"]]
        if len(owners) == 1:
            project = owners[0]
    asset, pipe, step, inf = asset_of(b, pipelines, known)
    if not project and asset and known and (known.get(asset) or (None, None))[0]:
        project = known[asset][0]
    section = (folder[1] if len(folder) > 1 else None) or inf.get("section")
    if not section and asset and pipe in (pipelines.get("pipelines") or {}):
        section = pipelines["pipelines"][pipe]["section"]
    shots = tags.get("shot") or []
    shot = inf.get("shot") or (shots[0] if len(shots) == 1 else None)
    if not section:
        kind = b.get("kind")
        kinds = tags.get("kind") or []
        if kind in ("image", "concept") or "concept" in kinds:
            section = "concept"
        elif "audio" in kinds or "tts" in (tags.get("engine") or []):
            section = "am-thanh"
        elif shot and kind in ("render", "clip"):
            section = "shot"
        elif asset and ("turntable" in kinds or kind == "model"):
            section = "sinh-vat"
        elif b.get("videos") and not b.get("steps") and not b.get("renders"):
            section = "video"
        else:
            section = "khac"
    if len(folder) > 2:
        item = folder[2]
    elif section in ASSET_SECTIONS and asset:
        item = asset
    elif section == "shot" and shot:
        item = shot
    else:
        item = bid
    return {"project": project or NO_PROJECT, "episode": episode or SHARED, "section": section, "item": item,
            "asset": asset, "pipeline": pipe, "step": step}


def step_status(rows, mark, running):
    """A pipeline step's status: the director's mark (approved/redo, or running/done as he set it) > running (a
    build of that step building/rendering or a running job) > done (rows exist) > none."""
    if mark and mark.get("status") in ("approved", "redo", "running", "done"):
        return mark["status"]
    if running:
        return "running"
    return "done" if rows else "none"


# --- machine metrics and ComfyUI state (monitor.py). The public page shows them: names are tightly limited so a path,
# a command line or a user name can never get through, whatever the sender puts in.
SYS_EVENTS = ("metrics", "comfy")
# Job labels: exactly the labels of monitor.py's allow list (HEAVY + "ComfyUI (python)"; a test keeps both equal).
PROC_LABELS = frozenset({"blender", "ComfyUI Desktop", "ComfyUI (python)", "ffmpeg", "DaVinci Resolve", "Unreal Editor",
                         "Houdini", "Maya", "ollama", "llama.cpp"})
DISK_NAME = re.compile(r"^(?:[A-Z]:|/)\Z")
GPU_NAME = re.compile(r"^[A-Za-z0-9 ._()+-]{1,60}\Z")
PROMPT_ID = re.compile(r"^[A-Za-z0-9-]{1,64}\Z")
GPU_OWNER = re.compile(r"^[A-Za-z0-9 _.:/-]{1,60}\Z")     # monitor.py's gpu_owner_label() gives exactly this
BIG = 1e16
GPU_FIELDS = {"util": (0, 100), "mem_used": (0, BIG), "mem_total": (0, BIG), "temp": (-50, 200), "power": (0, 5000)}
CURRENT_FIELDS = {"step": (0, 1e7), "total": (1, 1e7), "pct": (0, 100), "s_per_step": (0, 1e7), "elapsed": (0, 1e8),
                  "eta": (0, 1e8), "bar": (1, 1e4), "job_elapsed": (0, 1e8)}
HISTORY_FIELDS = {"t": (0, 1e11), "duration": (0, 1e8), "steps": (0, 1e7), "s_per_step": (0, 1e7), "bars": (0, 1e4)}
HISTORY_STATUS = ("ok", "failed", "interrupted")


def _sys_num(where, v, lo, hi, integer=False):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
        raise BadEvent(f"{where} must be a number")
    if not lo <= v <= hi:
        raise BadEvent(f"{where} must be {lo:g}..{hi:g}")
    if integer:
        if int(v) != v:
            raise BadEvent(f"{where} must be an integer")
        return int(v)
    return round(float(v), 3)


def _sys_keys(where, obj, allowed):
    if not isinstance(obj, dict):
        raise BadEvent(f"{where} must be an object")
    extra = sorted(set(obj) - set(allowed))
    if extra:
        raise BadEvent(f"{where}: unknown field(s) {', '.join(map(str, extra))}")


def _sys_list(where, v, most):
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > most:
        raise BadEvent(f"{where} must be a list of at most {most}")
    return v


def validate_sys(ev):
    """A metrics or comfy event of monitor.py -> (type, clean dict). Raises BadEvent."""
    kind = ev.get("type")
    if kind == "metrics":
        _sys_keys("metrics", ev, ("type", "t", "cpu", "ram_used", "ram_total", "gpus", "disks", "procs", "gpu_owner",
                                  "gpu_queue"))
        out = {"cpu": _sys_num("metrics: cpu", ev.get("cpu"), 0, 100),
               "ram_used": _sys_num("metrics: ram_used", ev.get("ram_used"), 0, BIG, True),
               "ram_total": _sys_num("metrics: ram_total", ev.get("ram_total"), 0, BIG, True),
               "gpus": [], "disks": [], "procs": [], "gpu_owner": None, "gpu_queue": []}
        for i, q in enumerate(_sys_list("metrics: gpu_queue", ev.get("gpu_queue"), 10)):   # jobs waiting for the GPU
            _sys_keys(f"metrics: gpu_queue[{i}]", q, ("label", "since"))
            label = q.get("label")
            if not isinstance(label, str) or not GPU_OWNER.fullmatch(label):
                raise BadEvent(f"metrics: gpu_queue[{i}].label must match {GPU_OWNER.pattern}")
            out["gpu_queue"].append({"label": scrub(label, 60),
                                     "since": _sys_num(f"metrics: gpu_queue[{i}].since", q.get("since"), 0, 1e11)})
        owner = ev.get("gpu_owner")
        if owner is not None:           # who holds the GPU lock (tools/gpu_run.py): a free-text label, tightly limited
            _sys_keys("metrics: gpu_owner", owner, ("label", "since"))
            label = owner.get("label")
            if not isinstance(label, str) or not GPU_OWNER.fullmatch(label):
                raise BadEvent(f"metrics: gpu_owner.label must match {GPU_OWNER.pattern}")
            out["gpu_owner"] = {"label": scrub(label, 60),
                                "since": _sys_num("metrics: gpu_owner.since", owner.get("since"), 0, 1e11)}
        for i, g in enumerate(_sys_list("metrics: gpus", ev.get("gpus"), 8)):
            _sys_keys(f"metrics: gpus[{i}]", g, ("name",) + tuple(GPU_FIELDS))
            name = g.get("name")
            if name is not None and (not isinstance(name, str) or not GPU_NAME.fullmatch(name)):
                raise BadEvent(f"metrics: gpus[{i}].name must match {GPU_NAME.pattern}")
            d = {"name": name}
            for f, (lo, hi) in GPU_FIELDS.items():
                d[f] = _sys_num(f"metrics: gpus[{i}].{f}", g.get(f), lo, hi, f.startswith("mem_"))
            out["gpus"].append(d)
        for i, d in enumerate(_sys_list("metrics: disks", ev.get("disks"), 26)):
            _sys_keys(f"metrics: disks[{i}]", d, ("name", "free", "total"))
            if not isinstance(d.get("name"), str) or not DISK_NAME.fullmatch(d["name"]):
                raise BadEvent(f"metrics: disks[{i}].name must be a drive letter like C: (or /)")
            out["disks"].append({"name": d["name"],
                                 "free": _sys_num(f"metrics: disks[{i}].free", d.get("free"), 0, BIG, True),
                                 "total": _sys_num(f"metrics: disks[{i}].total", d.get("total"), 0, BIG, True)})
        for i, p in enumerate(_sys_list("metrics: procs", ev.get("procs"), 20)):
            _sys_keys(f"metrics: procs[{i}]", p, ("name", "count"))
            if not isinstance(p.get("name"), str) or p["name"] not in PROC_LABELS:
                raise BadEvent(f"metrics: procs[{i}].name must be one of the allow-listed job labels")
            cnt = _sys_num(f"metrics: procs[{i}].count", p.get("count"), 1, 9999, True)
            out["procs"].append({"name": p["name"], "count": cnt or 1})
        return kind, out
    if kind == "comfy":
        _sys_keys("comfy", ev, ("type", "t", "up", "running", "pending", "prompt_id", "log", "current", "history"))
        if not isinstance(ev.get("up"), bool):
            raise BadEvent("comfy: up (true/false) is required")
        if ev.get("log") is not None and not isinstance(ev["log"], bool):
            raise BadEvent("comfy: log must be true or false")
        out = {"up": ev["up"], "log": bool(ev.get("log")),
               "running": _sys_num("comfy: running", ev.get("running"), 0, 100000, True),
               "pending": _sys_num("comfy: pending", ev.get("pending"), 0, 100000, True),
               "prompt_id": _prompt_id("comfy: prompt_id", ev.get("prompt_id")), "current": None, "history": []}
        cur = ev.get("current")
        if cur is not None:
            _sys_keys("comfy: current", cur, CURRENT_FIELDS)
            out["current"] = {f: _sys_num(f"comfy: current.{f}", cur.get(f), lo, hi, f in ("step", "total", "bar"))
                              for f, (lo, hi) in CURRENT_FIELDS.items()}
            if out["current"]["step"] is None or out["current"]["total"] is None:
                raise BadEvent("comfy: current needs step and total")
        for i, h in enumerate(_sys_list("comfy: history", ev.get("history"), 10)):
            _sys_keys(f"comfy: history[{i}]", h, tuple(HISTORY_FIELDS) + ("status", "prompt_id"))
            d = {f: _sys_num(f"comfy: history[{i}].{f}", h.get(f), lo, hi, f in ("steps", "bars"))
                 for f, (lo, hi) in HISTORY_FIELDS.items()}
            st = h.get("status") or "ok"
            if st not in HISTORY_STATUS:
                raise BadEvent(f"comfy: history[{i}].status must be one of {', '.join(HISTORY_STATUS)}")
            d["status"] = st
            d["prompt_id"] = _prompt_id(f"comfy: history[{i}].prompt_id", h.get("prompt_id"))
            out["history"].append(d)
        return kind, out
    raise BadEvent(f"unknown event type {kind!r}")


def _prompt_id(where, v):
    if v is None:
        return None
    if not isinstance(v, str) or not PROMPT_ID.fullmatch(v):
        raise BadEvent(f"{where} must match {PROMPT_ID.pattern}")
    return v


def flat_sample(s):
    """A full metrics sample -> the chart row {t, cpu, ram_used, ram_total, gpu_util, vram_used, vram_total, gpu_temp,
    gpu_power} (the first GPU)."""
    g = (s.get("gpus") or [{}])[0]
    return {"t": s["t"], "cpu": s.get("cpu"), "ram_used": s.get("ram_used"), "ram_total": s.get("ram_total"),
            "gpu_util": g.get("util"), "vram_used": g.get("mem_used"), "vram_total": g.get("mem_total"),
            "gpu_temp": g.get("temp"), "gpu_power": g.get("power")}


FLAT_FIELDS = ("cpu", "ram_used", "ram_total", "gpu_util", "vram_used", "vram_total", "gpu_temp", "gpu_power")


def downsample(rows, bucket=MINUTE):
    """Chart rows -> one row per bucket (t = bucket start): the mean of every field (None ignored), the peak GPU
    temperature and VRAM, the sample count, and the disks of the bucket's last sample."""
    groups = {}
    for r in rows:
        groups.setdefault(int(r["t"] // bucket * bucket), []).append(r)
    out = []
    for t in sorted(groups):
        g = groups[t]
        row = {"t": t, "n": len(g)}
        for f in FLAT_FIELDS:
            vals = [r[f] for r in g if r.get(f) is not None]
            row[f] = round(sum(vals) / len(vals), 2) if vals else None
        temps = [r["gpu_temp"] for r in g if r.get("gpu_temp") is not None]
        vram = [r["vram_used"] for r in g if r.get("vram_used") is not None]
        row["gpu_temp_max"] = max(temps) if temps else None
        row["vram_max"] = max(vram) if vram else None
        disks = [r["disks"] for r in g if r.get("disks")]
        row["disks"] = disks[-1] if disks else []
        out.append(row)
    return out


# ------------------------------------------------------------------ storage
def load_tags(text):
    try:
        d = json.loads(text) if text else {}
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def effective_tags(b):
    """The tags of a build row for the API: the stored tags, plus kind and project from their columns when the tags do
    not name them (every card gets a kind chip)."""
    tags = load_tags(b.get("tags"))
    if not tags.get("kind") and b.get("kind"):
        tags = dict({"kind": [b["kind"]]}, **tags)
    if not tags.get("project") and b.get("project") and slugify(b["project"]):
        tags["project"] = [slugify(b["project"])]
    return tags


DUPLICATE = object()               # Store.apply: the event's idempotency key was stored before


class Store:
    """The SQLite database (one connection, one lock: this process is its only user)."""

    def __init__(self, path, registry=None, projects=None, pipelines=None):
        self.projects = projects or FileTable(None, read_projects)        # .get() -> read_projects() result
        self.pipelines = pipelines or FileTable(DEFAULT_PIPELINES, read_pipelines)
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.registry = registry
        self.rev = 0                   # +1 with every stored event: the heavy read APIs are cached per revision
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA busy_timeout=5000")
            self.db.executescript(SCHEMA)
            self._migrate()
            self.db.execute("PRAGMA foreign_keys=ON")

    def _migrate(self):
        """Bring a database of an older server up to SCHEMA_VERSION (idempotent, one transaction).
        v2: builds loses the CHECK on kind (new kinds image/concept) and gains tags, back-filled by infer_tags() from
        the id, title, kind and project; steps gains meta; jobs gains label/step/steps/item/items/eta.
        v3 (#80 #81 #82): builds gains folder/asset/pipeline/pstep/archived, steps gains asset/pstep/original; the
        videos and marks tables come from SCHEMA (CREATE TABLE IF NOT EXISTS). A v1 database goes v1 -> v2 -> v3 in one
        run. Foreign keys are off while builds is rebuilt (its steps, renders and jobs must not cascade away)."""
        db = self.db
        if db.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
            return

        def cols(table):
            return {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("BEGIN IMMEDIATE")
        try:
            sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='builds'").fetchone()[0]
            if "kind IN" in sql or "tags" not in cols("builds"):
                keep = ", ".join(c for c in BUILD_COLS if c in cols("builds"))
                db.execute("DROP TABLE IF EXISTS builds_v2")
                db.execute(BUILDS_TABLE.format(name="builds_v2"))
                db.execute(f"INSERT INTO builds_v2 ({keep}) SELECT {keep} FROM builds")
                db.execute("DROP TABLE builds")
                db.execute("ALTER TABLE builds_v2 RENAME TO builds")
            if "meta" not in cols("steps"):
                db.execute("ALTER TABLE steps ADD COLUMN meta TEXT")
            for table, new in (("builds", BUILD_V3), ("steps", STEP_V3)):          # v3
                have = cols(table)
                for col, typ in new:
                    if col not in have:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            have = cols("jobs")
            for col, typ in (("label", "TEXT"), ("step", "INTEGER"), ("steps", "INTEGER"), ("item", "INTEGER"),
                             ("items", "INTEGER"), ("eta", "REAL")):
                if col not in have:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {col} {typ}")
            for r in db.execute("SELECT id, title, kind, project FROM builds WHERE tags IS NULL").fetchall():
                tags = infer_tags(r["id"], r["title"], r["kind"], r["project"], self.registry)
                db.execute("UPDATE builds SET tags=? WHERE id=?", (json.dumps(tags), r["id"]))
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise

    def close(self):
        with self.lock:
            self.db.close()

    # --- reads
    def _summary(self, row):
        b = dict(row)
        bid = b["id"]
        b["tags"] = effective_tags(b)
        b["name"] = display_name(b["title"])
        b["steps"] = self.db.execute("SELECT COUNT(*) FROM steps WHERE build=?", (bid,)).fetchone()[0]
        b["images"] = self.db.execute("SELECT COUNT(*) FROM steps WHERE build=? AND image IS NOT NULL",
                                      (bid,)).fetchone()[0]
        b["renders"] = self.db.execute("SELECT COUNT(*) FROM renders WHERE build=?", (bid,)).fetchone()[0]
        b["videos"] = self.db.execute("SELECT COUNT(*) FROM videos WHERE build=? AND video NOT IN "
                                      "(SELECT video FROM renders WHERE build=? AND video IS NOT NULL)",
                                      (bid, bid)).fetchone()[0]
        last = self.db.execute("SELECT glb FROM steps WHERE build=? AND glb IS NOT NULL ORDER BY n DESC LIMIT 1",
                               (bid,)).fetchone()
        b["last_glb"] = last[0] if last else None
        job = self.db.execute("SELECT * FROM jobs WHERE build=? ORDER BY t DESC LIMIT 1", (bid,)).fetchone()
        b["job"] = dict(job) if job else None
        b["pipeline_step"] = b.get("pstep")
        projects = self.projects.get()
        b["place"] = place_of(b, projects, self.pipelines.get(), known_assets(projects, self.registry))
        return b

    def builds(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM builds ORDER BY updated DESC, rowid DESC").fetchall()
            return [self._summary(r) for r in rows]

    def videos(self, bid=None):
        """Rows of the videos table (source parsed), oldest first; one build or all."""
        with self.lock:
            if bid is None:
                rows = self.db.execute("SELECT * FROM videos ORDER BY t, id").fetchall()
            else:
                rows = self.db.execute("SELECT * FROM videos WHERE build=? ORDER BY t, id", (bid,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["source"] = json.loads(d["source"]) if d["source"] else {}
            except ValueError:
                d["source"] = {}
            d["pipeline_step"] = d.get("pstep")
            out.append(d)
        return out

    def marks(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM marks ORDER BY t, id").fetchall()]

    def build(self, bid):
        with self.lock:
            row = self.db.execute("SELECT * FROM builds WHERE id=?", (bid,)).fetchone()
            return self._summary(row) if row else None

    def rows(self, table, bid=None):
        order = {"steps": "n", "renders": "t, id", "jobs": "t, id"}[table]
        with self.lock:
            if bid is None:
                rows = self.db.execute(f"SELECT * FROM {table} ORDER BY {order}").fetchall()
            else:
                rows = self.db.execute(f"SELECT * FROM {table} WHERE build=? ORDER BY {order}", (bid,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for col in ("stats", "meta"):
                if col in d:
                    try:
                        d[col] = json.loads(d[col]) if d[col] else {}
                    except ValueError:
                        d[col] = {}
            if isinstance(d.get("meta"), dict):
                d["meta"] = public_meta(d["meta"])
            out.append(d)
        return out

    # --- writes
    def _ensure(self, bid, now, kind="model"):
        row = self.db.execute("SELECT id FROM builds WHERE id=?", (bid,)).fetchone()
        if not row:
            tags = json.dumps(infer_tags(bid, bid, kind, None, self.registry))
            self.db.execute("INSERT INTO builds (id, title, kind, status, progress, started, updated, tags) "
                            "VALUES (?, ?, ?, 'building', 0, ?, ?, ?)", (bid, bid, kind, now, now, tags))
            self._prune_builds(bid)

    def _prune_builds(self, keep):
        """Retention: at most MAX_BUILDS builds; the least recently updated go (their rows cascade). Never `keep`."""
        self.db.execute("DELETE FROM builds WHERE id IN (SELECT id FROM builds WHERE id != ? ORDER BY updated DESC, "
                        "rowid DESC LIMIT -1 OFFSET ?)", (keep, max(0, MAX_BUILDS - 1)))
        # the idempotency keys of a pruned build go with it: a later re-publish under the same id must be stored,
        # not answered "duplicate" (key = build, type and key joined by line feeds)
        self.db.execute("DELETE FROM ingest_keys WHERE substr(key, 1, instr(key, char(10)) - 1) NOT IN "
                        "(SELECT id FROM builds)")

    def _prune_rows(self, table, bid, newest_first, most):
        """Retention: at most `most` rows of one build in steps/renders/jobs (the rest of `newest_first` go)."""
        self.db.execute(f"DELETE FROM {table} WHERE id IN (SELECT id FROM {table} WHERE build=? "
                        f"ORDER BY {newest_first} LIMIT -1 OFFSET ?)", (bid, most))

    def apply(self, kind, bid, f, now=None, key=None):
        """Store one validated event. -> the stored row (dict) for the SSE payload; DUPLICATE when an event with this
        idempotency key (per build and type) was stored before: nothing is written (the key and the event go in one
        transaction, so a client that re-sends after a timeout never doubles a step)."""
        now = time.time() if now is None else now
        with self.lock:
            db = self.db
            db.execute("BEGIN IMMEDIATE")
            try:
                if key:
                    full = f"{bid}\n{kind}\n{key}"
                    if db.execute("SELECT 1 FROM ingest_keys WHERE key=?", (full,)).fetchone():
                        db.execute("ROLLBACK")
                        return DUPLICATE
                    db.execute("INSERT INTO ingest_keys (key, t) VALUES (?, ?)", (full, now))
                    db.execute("DELETE FROM ingest_keys WHERE t < ?", (now - KEEP_KEYS,))
                    db.execute("DELETE FROM ingest_keys WHERE key IN (SELECT key FROM ingest_keys ORDER BY t DESC, "
                               "rowid DESC LIMIT -1 OFFSET ?)", (MAX_KEYS,))
                data = self._apply(db, kind, bid, f, now)
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
            self.rev += 1
            return data

    def _apply(self, db, kind, bid, f, now):
        if kind == "build":
            row = db.execute("SELECT * FROM builds WHERE id=?", (bid,)).fetchone()
            only_archive = "archived" in f and not (set(f) - {"archived"})
            if row is None and only_archive:
                return dict(f)                      # archiving a build that does not exist: nothing to do
            if row is None:
                title, kind = f.get("title") or bid, f.get("kind") or "model"
                if "tags" in f:
                    tags = merge_tags({}, f["tags"])
                else:               # an old caller: guess them (kind, engine, look, episode... from id and title)
                    tags = infer_tags(bid, title, kind, f.get("project"), self.registry)
                db.execute("INSERT INTO builds (id, title, kind, project, status, progress, expected_steps, started, "
                           "updated, tags, folder, asset, pipeline, pstep, archived) "
                           "VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (bid, title, kind, f.get("project"), f.get("status") or "building",
                            f.get("expected_steps"), now, now, json.dumps(tags), f.get("folder"), f.get("asset"),
                            f.get("pipeline"), f.get("pipeline_step"), now if f.get("archived") else None))
                self._prune_builds(bid)
            else:
                # archiving only must not reorder the board; kind is sticky: set on create and on restart only (an
                # image hook, a mesh step and a turntable into the same asset build must not flip the card's link)
                sets, vals = ([] if only_archive else ["updated=?"]), ([] if only_archive else [now])
                cols = ("title", "kind", "project", "expected_steps", "status") if f.get("restart") else (
                    "title", "project", "expected_steps", "status")
                for col in cols + ("folder", "asset", "pipeline"):
                    if col in f:
                        sets.append(f"{col}=?")
                        vals.append(f[col])
                if "pipeline_step" in f:
                    sets.append("pstep=?")
                    vals.append(f["pipeline_step"])
                if "archived" in f:
                    sets.append("archived=?")
                    vals.append((row["archived"] or now) if f["archived"] else None)
                if "tags" in f:
                    sets.append("tags=?")
                    vals.append(json.dumps(merge_tags(load_tags(row["tags"]), f["tags"])))
                if f.get("status") in ("queued", "building", "rendering"):
                    sets.append("finished=NULL")
                if f.get("restart"):            # a new run of the same build: its old steps and jobs go
                    db.execute("DELETE FROM steps WHERE build=?", (bid,))
                    db.execute("DELETE FROM jobs WHERE build=?", (bid,))
                    # their idempotency keys too (not the key of this very event, stored at `now`): the new run may
                    # publish the same files again and they must be stored
                    db.execute("DELETE FROM ingest_keys WHERE substr(key, 1, ?) = ? AND t < ?",
                               (len(bid) + 1, bid + chr(10), now))
                    sets += ["started=?", "progress=0", "current=NULL", "message=NULL", "thumb=NULL", "finished=NULL"]
                    vals.append(now)
                    if "status" not in f:
                        sets.append("status='building'")
                if sets:
                    db.execute(f"UPDATE builds SET {', '.join(sets)} WHERE id=?", vals + [bid])
            return dict(f)
        if kind == "mark":
            return self._mark(db, bid, f, now)
        self._ensure(bid, now, "render" if kind in ("render", "job") else "clip" if kind == "video" else "model")
        if kind == "step":
            n = f.get("n")
            if n is None:
                n = db.execute("SELECT COALESCE(MAX(n), 0) + 1 FROM steps WHERE build=?", (bid,)).fetchone()[0]
            stats = json.dumps(f.get("stats") or {}, ensure_ascii=False)
            meta = {k: f[k] for k in STEP_META if k in f}
            db.execute("INSERT INTO steps (build, n, label, stats, glb, image, t, meta, asset, pstep, original) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                       "ON CONFLICT(build, n) DO UPDATE SET label=excluded.label, stats=excluded.stats, "
                       "glb=excluded.glb, image=excluded.image, t=excluded.t, meta=excluded.meta, "
                       "asset=excluded.asset, pstep=excluded.pstep, original=excluded.original",
                       (bid, n, f["label"], stats, f.get("glb"), f.get("image"), now,
                        json.dumps(meta, ensure_ascii=False) if meta else None, f.get("asset"),
                        f.get("pipeline_step"), f.get("original")))
            self._prune_rows("steps", bid, "n DESC", MAX_STEPS)
            exp = db.execute("SELECT expected_steps FROM builds WHERE id=?", (bid,)).fetchone()[0]
            prog = min(1.0, n / exp) if exp else None
            sets = ["current=?", "updated=?", "status=CASE WHEN status IN ('queued','done','failed') "
                                              "THEN 'building' ELSE status END", "finished=NULL"]
            vals = [f["label"], now]
            if prog is not None:
                sets.append("progress=?")
                vals.append(prog)
            if f.get("image"):
                sets.append("thumb=?")
                vals.append(f["image"])
            db.execute(f"UPDATE builds SET {', '.join(sets)} WHERE id=?", vals + [bid])
            return {"build": bid, "n": n, "label": f["label"], "stats": f.get("stats") or {}, "glb": f.get("glb"),
                    "image": f.get("image"), "t": now, "meta": public_meta(meta), "asset": f.get("asset"),
                    "pstep": f.get("pipeline_step"), "original": f.get("original")}
        if kind == "progress":
            sets, vals = ["progress=?", "updated=?"], [f["progress"], now]
            if "message" in f:
                sets.append("current=?")
                vals.append(f["message"])
            if "status" in f:
                sets += ["status=?", "finished=NULL"]
                vals.append(f["status"])
            db.execute(f"UPDATE builds SET {', '.join(sets)} WHERE id=?", vals + [bid])
            return dict(f, t=now)
        if kind == "render":
            cols = ("label", "video", "image", "frames", "fps", "duration", "engine", "seconds_per_frame")
            same = db.execute("SELECT id FROM renders WHERE build=? AND video IS ? AND image IS ?",
                              (bid, f.get("video"), f.get("image"))).fetchone()
            if same:            # the same file published again: one row, newest metadata
                db.execute(f"UPDATE renders SET {', '.join(c + '=?' for c in cols)}, t=? WHERE id=?",
                           [f.get(c) for c in cols] + [now, same[0]])
                rid = same[0]
            else:
                rid = db.execute(f"INSERT INTO renders (build, {', '.join(cols)}, t) "
                                 f"VALUES (?, {', '.join('?' * len(cols))}, ?)",
                                 [bid] + [f.get(c) for c in cols] + [now]).lastrowid
                self._prune_rows("renders", bid, "t DESC, id DESC", MAX_RENDERS)
            sets, vals = ["updated=?"], [now]
            if f.get("image"):
                sets.append("thumb=COALESCE(thumb, ?)")
                vals.append(f["image"])
            db.execute(f"UPDATE builds SET {', '.join(sets)} WHERE id=?", vals + [bid])
            return dict({c: f.get(c) for c in cols}, id=rid, build=bid, t=now)
        if kind == "job":
            key = f.get("job") or f["tool"]
            detail = tuple(JOB_DETAIL)
            db.execute(f"INSERT INTO jobs (build, job, tool, status, progress, gpu_s, message, started, t, "
                       f"{', '.join(detail)}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, {', '.join('?' * len(detail))}) "
                       "ON CONFLICT(build, job) DO UPDATE SET "
                       "tool=excluded.tool, status=excluded.status, progress=COALESCE(excluded.progress, progress), "
                       "gpu_s=COALESCE(excluded.gpu_s, gpu_s), message=COALESCE(excluded.message, message), "
                       "t=excluded.t, " + ", ".join(f"{c}=COALESCE(excluded.{c}, {c})" for c in detail),
                       (bid, key, f["tool"], f["status"], f.get("progress"), f.get("gpu_s"), f.get("message"),
                        now, now) + tuple(f.get(c) for c in detail))
            self._prune_rows("jobs", bid, "t DESC, id DESC", MAX_JOBS)
            sets, vals = ["updated=?"], [now]
            if f["status"] == "running":
                sets += ["status=CASE WHEN status='building' THEN status ELSE 'rendering' END", "finished=NULL"]
                if f.get("progress") is not None:
                    sets.append("progress=?")
                    vals.append(f["progress"])
                if f.get("message"):
                    sets.append("current=?")
                    vals.append(f["message"])
            db.execute(f"UPDATE builds SET {', '.join(sets)} WHERE id=?", vals + [bid])
            row = db.execute("SELECT * FROM jobs WHERE build=? AND job=?", (bid, key)).fetchone()
            return dict(row)
        if kind == "video":
            vals = {c: f.get(c) for c in VIDEO_COLS if c in f}
            if "pipeline_step" in f:
                vals["pstep"] = f["pipeline_step"]
            if "source" in vals:
                vals["source"] = json.dumps(vals["source"], ensure_ascii=False)
            cols = [c for c in VIDEO_COLS if c != "video"]
            same = db.execute("SELECT id FROM videos WHERE build=? AND video=?", (bid, f["video"])).fetchone()
            if same:            # the same file again: one row, the newest metadata (like a render)
                db.execute(f"UPDATE videos SET {', '.join(c + '=?' for c in cols)}, t=? WHERE id=?",
                           [vals.get(c) for c in cols] + [now, same[0]])
                vid = same[0]
            else:
                vid = db.execute(f"INSERT INTO videos (build, video, {', '.join(cols)}, t) "
                                 f"VALUES (?, ?, {', '.join('?' * len(cols))}, ?)",
                                 [bid, f["video"]] + [vals.get(c) for c in cols] + [now]).lastrowid
                self._prune_rows("videos", bid, "t DESC, id DESC", MAX_VIDEOS)
            sets, vals2 = ["updated=?"], [now]
            if f.get("poster"):
                sets.append("thumb=COALESCE(thumb, ?)")
                vals2.append(f["poster"])
            db.execute(f"UPDATE builds SET {', '.join(sets)} WHERE id=?", vals2 + [bid])
            row = dict(db.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone())
            row["source"] = f.get("source") or {}
            row["pipeline_step"] = row.get("pstep")
            return row
        if kind == "done":
            db.execute("UPDATE builds SET status='done', progress=1, finished=?, updated=?, "
                       "message=COALESCE(?, message) WHERE id=?", (now, now, f.get("message"), bid))
            return dict(f, t=now)
        if kind == "fail":
            db.execute("UPDATE builds SET status='failed', finished=?, updated=?, message=? WHERE id=?",
                       (now, now, f.get("message") or "failed", bid))
            return dict(f, t=now)
        raise BadEvent(kind)

    def _mark(self, db, bid, f, now):
        """The director's approval (#81). An asset step: (project, asset, step) -> one row; a video: one row per file.
        `clear` deletes the row. A file is kept as the approved image/model of the step (published into the build)."""
        if f.get("video"):
            if f["status"] == "clear":
                db.execute("DELETE FROM marks WHERE video=?", (f["video"],))
            else:
                db.execute("INSERT INTO marks (video, status, note, t) VALUES (?, ?, ?, ?) ON CONFLICT(video) DO "
                           "UPDATE SET status=excluded.status, note=excluded.note, t=excluded.t",
                           (f["video"], f["status"], f.get("note"), now))
        else:
            key = (f["project"], f["asset"], f["step"])
            if f["status"] == "clear":
                db.execute("DELETE FROM marks WHERE project=? AND asset=? AND step=?", key)
            else:
                db.execute("INSERT INTO marks (project, asset, step, status, file, note, t) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(project, asset, step) DO UPDATE SET "
                           "status=excluded.status, file=excluded.file, note=excluded.note, t=excluded.t",
                           key + (f["status"], f.get("file"), f.get("note"), now))
            if f.get("file"):
                self._ensure(bid, now, "model")
                db.execute("UPDATE builds SET updated=? WHERE id=?", (now, bid))
        db.execute("DELETE FROM marks WHERE id IN (SELECT id FROM marks ORDER BY t DESC, id DESC LIMIT -1 OFFSET ?)",
                   (MAX_MARKS,))
        return dict(f, t=now)

    # --- machine metrics history (1-min rows) and ComfyUI links
    def save_minutes(self, rows, prune_before):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                for r in rows:
                    self.db.execute("INSERT OR REPLACE INTO metrics_min (t, data) VALUES (?, ?)",
                                    (int(r["t"]), json.dumps(r, separators=(",", ":"))))
                self.db.execute("DELETE FROM metrics_min WHERE t < ?", (int(prune_before),))
                self.db.execute("DELETE FROM metrics_min WHERE t IN (SELECT t FROM metrics_min ORDER BY t DESC "
                                "LIMIT -1 OFFSET ?)", (MAX_MINUTES,))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def minutes(self, since):
        with self.lock:
            rows = self.db.execute("SELECT data FROM metrics_min WHERE t >= ? ORDER BY t", (int(since),)).fetchall()
        out = []
        for (data,) in rows:
            try:
                out.append(json.loads(data))
            except ValueError:
                pass
        return out

    def comfy_build(self, prompt_id):
        """The build whose comfy.py job ran this prompt (comfy.py --review names the job comfy-<prompt id>), with the
        job's workflow label and batch position (image k/N) when comfy.py sent them."""
        with self.lock:
            row = self.db.execute("SELECT j.build, b.title, b.kind, j.label, j.item, j.items, j.step, j.steps "
                                  "FROM jobs j JOIN builds b ON b.id = j.build "
                                  "WHERE j.tool = 'comfy' AND j.job = ? ORDER BY j.t DESC LIMIT 1",
                                  ("comfy-" + prompt_id,)).fetchone()
        if not row:
            return None
        return {"id": row[0], "title": display_name(row[1]), "kind": row[2], "workflow": row[3], "item": row[4],
                "items": row[5], "step": row[6], "steps": row[7]}


# ------------------------------------------------------------------ cache of the heavy read APIs (#156)
class ApiCache:
    """JSON bodies of the heavy read APIs (/api/builds, tree, assets, videos, renders), valid for one data revision
    (Store.rev + the signatures of _projects.json, pipelines.json and the tag registry): a public page that is
    reloaded, or opened by many viewers, costs one computation per change instead of one per request. A miss is
    computed by at most `heavy` requests at once; the others wait up to `wait` s (and then find the body cached) or
    get None (503 + Retry-After), so public load cannot hold Store.lock against the ingest port."""

    def __init__(self, most=None, heavy=None, wait=None):
        self.most = API_CACHE if most is None else most
        self.wait = API_WAIT if wait is None else wait
        self.gate = threading.BoundedSemaphore(API_HEAVY if heavy is None else heavy)
        self.lock = threading.Lock()
        self.rev = None
        self.items = collections.OrderedDict()
        self.hits = self.misses = self.busy = 0

    def _cached(self, rev, key):
        with self.lock:
            if rev != self.rev:
                self.items.clear()
                self.rev = rev
            hit = self.items.get(key)
            if hit is not None:
                self.items.move_to_end(key)
            return hit

    def get(self, rev, key, compute):
        """-> (code, body bytes) of compute() -> (code, obj), cached per (rev, key); None when too busy."""
        hit = self._cached(rev, key)
        if hit is not None:
            self.hits += 1
            return hit
        if not self.gate.acquire(timeout=self.wait):
            self.busy += 1
            return None
        try:
            hit = self._cached(rev, key)             # computed by the request this one waited for
            if hit is not None:
                self.hits += 1
                return hit
            self.misses += 1
            code, obj = compute()
            body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(body) <= API_CACHE_BODY:
                with self.lock:
                    if rev == self.rev:
                        self.items[key] = (code, body)
                        while len(self.items) > self.most:
                            self.items.popitem(last=False)
            return code, body
        finally:
            self.gate.release()

    def stats(self):
        return {"hits": self.hits, "misses": self.misses, "busy": self.busy, "size": len(self.items)}


# ------------------------------------------------------------------ live events
class Hub:
    """Fan-out of stored events to the SSE clients, with a replay buffer for Last-Event-ID."""

    def __init__(self):
        self.lock = threading.Lock()
        self.clients = set()
        self.seq = 0
        self.recent = []
        self.closed = threading.Event()

    def publish(self, kind, payload, keep=True):
        with self.lock:
            self.seq += 1
            item = (self.seq, kind, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            if keep:
                self.recent = (self.recent + [item])[-REPLAY:]
            for q in list(self.clients):
                try:
                    q.put_nowait(item)
                except queue.Full:          # a stalled client: drop it (its stream ends; the browser reconnects)
                    self.clients.discard(q)
            return self.seq

    def subscribe(self, last_id=None):
        """-> (queue, backlog), or (None, []) when MAX_SSE streams are open already."""
        q = queue.Queue(maxsize=1000)
        with self.lock:
            if len(self.clients) >= MAX_SSE:
                return None, []
            backlog = [it for it in self.recent if last_id is not None and it[0] > last_id]
            self.clients.add(q)
        return q, backlog

    def unsubscribe(self, q):
        with self.lock:
            self.clients.discard(q)


class Throttle:
    """At most one publish per `every` seconds. A value offered too soon is held and the newest held value goes out when
    the interval ends, so viewers are never flooded and the last state always arrives."""

    def __init__(self, publish, every=None, clock=time.monotonic):
        self.publish, self.every, self.clock = publish, PUSH_EVERY if every is None else every, clock
        self.lock = threading.Lock()
        self.last = None
        self.pending = None
        self.timer = None
        self.closed = False

    def offer(self, payload):
        with self.lock:
            if self.closed:
                return False
            now = self.clock()
            wait = 0.0 if self.last is None else self.last + self.every - now
            if wait <= 0 and self.timer is None:
                self.last = now
                send = True
            else:
                self.pending = payload
                if self.timer is None:
                    self.timer = threading.Timer(max(0.0, wait), self._flush)
                    self.timer.daemon = True
                    self.timer.start()
                send = False
        if send:
            self.publish(payload)
        return send

    def _flush(self):
        with self.lock:
            payload, self.pending, self.timer = self.pending, None, None
            if payload is None or self.closed:
                return
            self.last = self.clock()
        self.publish(payload)

    def close(self):
        with self.lock:
            self.closed = True
            if self.timer:
                self.timer.cancel()
                self.timer = None


class Machine:
    """monitor.py's samples: a ring of 2 s samples (10 min) in memory, 1-min averages in SQLite (24 h), the newest
    ComfyUI state."""

    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock
        self.lock = threading.Lock()
        self.ring = collections.deque(maxlen=METRICS_RING)
        self.latest = None
        self.bucket = []            # chart rows of the minute in progress
        self.comfy = None
        self.links = {}             # prompt id -> build (positive answers only)

    def add_metrics(self, sample, now=None):
        now = self.clock() if now is None else now
        sample = dict(sample, t=round(now, 2))
        row = dict(flat_sample(sample), disks=sample.get("disks") or [])
        flush = []
        with self.lock:
            self.ring.append(sample)
            self.latest = sample
            if self.bucket and int(self.bucket[0]["t"] // MINUTE) != int(now // MINUTE):
                flush, self.bucket = downsample(self.bucket), []
            self.bucket.append(row)
        if flush:
            self.store.save_minutes(flush, now - KEEP_HISTORY)
        return sample

    def window(self, name, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            if name == "10m":
                rows = [flat_sample(s) for s in self.ring if s["t"] >= now - 600]
                return {"interval": 2, "samples": rows}
            live = downsample(self.bucket) if self.bucket else []
        rows = self.store.minutes(now - KEEP_HISTORY) + live
        for r in rows:
            r.pop("disks", None)
        return {"interval": 60, "samples": rows}

    def set_comfy(self, state, now=None):
        now = self.clock() if now is None else now
        state = dict(state, t=round(now, 2))
        state["build"] = self.link(state.get("prompt_id"), fresh=True)
        for h in state.get("history") or []:
            h["build"] = self.link(h.get("prompt_id"))
        with self.lock:
            self.comfy = state
        return state

    def link(self, pid, fresh=False):
        """The build of a prompt. fresh: the running prompt, read again each time (its image k/N moves on); finished
        prompts come from the cache."""
        if not pid:
            return None
        if pid in self.links and not fresh:
            return self.links[pid]
        b = self.store.comfy_build(pid)
        if b:
            if len(self.links) > 500:
                self.links.clear()
            self.links[pid] = b
        return b

    def status(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            latest, comfy = self.latest, self.comfy
        m_age = round(now - latest["t"], 1) if latest else None
        c_age = round(now - comfy["t"], 1) if comfy else None
        return {"latest": latest, "age": m_age, "online": m_age is not None and m_age < MONITOR_STALE,
                "comfy": comfy, "comfy_age": c_age, "comfy_online": c_age is not None and c_age < MONITOR_STALE}


# ------------------------------------------------------------------ files
def resolve_under(root, rel):
    """Absolute path of rel under root, or None when it escapes (.., absolute, symlink out) or is not a file."""
    rel = safe_rel(rel)
    if rel is None:
        return None
    root_real = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root_real, *rel.split("/")))
    if os.path.commonpath([root_real, full]) != root_real or full == root_real:
        return None
    return full


def etag_of(st):
    return '"%x-%x"' % (int(st.st_mtime_ns), st.st_size)


def parse_range(header, size):
    """-> None (no/ignored range), (start, end) inclusive, or 'bad' (416)."""
    if not header:
        return None
    m = re.fullmatch(r"\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*", header)
    if not m:
        if header.strip().startswith("bytes=") and "," in header:
            return None                      # several ranges: answer 200 with the whole file (RFC 9110 allows it)
        return "bad"
    a, b = m.group(1), m.group(2)
    if a == "" and b == "":
        return "bad"
    if a == "":
        n = int(b)
        if n == 0:
            return "bad"
        return (max(0, size - n), size - 1) if size else "bad"
    start = int(a)
    end = int(b) if b else size - 1
    if start >= size or end < start:
        return "bad"
    return start, min(end, size - 1)


def importmap_hashes(web_root):
    """CSP hashes of the inline import maps of the web app's pages ('sha256-...')."""
    out = []
    if not web_root or not os.path.isdir(web_root):
        return out
    for name in sorted(os.listdir(web_root)):
        if not name.endswith(".html"):
            continue
        with open(os.path.join(web_root, name), encoding="utf-8") as fh:
            html = fh.read()
        for m in re.finditer(r'<script type="importmap">(.*?)</script>', html, re.S):
            digest = hashlib.sha256(m.group(1).encode("utf-8")).digest()
            out.append("'sha256-%s'" % base64.b64encode(digest).decode())
    return out


def csp_header(hashes):
    """connect-src needs blob: too: three.js's GLTFLoader fetch()es the blob: URLs of a GLB's embedded textures.
    script-src 'wasm-unsafe-eval' lets the viewer compile its WebAssembly decoders; JavaScript eval stays refused."""
    script = " ".join(["'self'", "'wasm-unsafe-eval'"] + hashes)    # WebAssembly decoders (Draco), never eval
    return ("default-src 'none'; script-src %s; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "media-src 'self' blob:; connect-src 'self' blob:; font-src 'self'; worker-src 'self' blob:; "
            "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % script)


# ------------------------------------------------------------------ tree, assets, videos, files (read side, #80-#82)
def _counts(builds):
    c = {"builds": 0, "active": 0, "failed": 0, "done": 0, "videos": 0}
    for b in builds:
        c["builds"] += 1
        c["active"] += b.get("status") in ACTIVE_STATUSES
        c["failed"] += b.get("status") == "failed"
        c["done"] += b.get("status") == "done"
        c["videos"] += (b.get("videos") or 0) + (b.get("renders") or 0)
    return c


def episode_label(ep, project, projects, registry):
    if ep == SHARED:
        return SHARED_LABEL
    e = (projects.get(project) or {}).get("episodes", {}).get(ep)
    return (e or {}).get("label") or registry_label(registry, "episode", ep) or ep


def project_label(pid, projects, registry):
    if pid == NO_PROJECT:
        return NO_PROJECT_LABEL
    p = projects.get(pid)
    return (p or {}).get("label") or registry_label(registry, "project", pid) or slug_label(pid)


def asset_label(slug, project, projects, registry):
    a = (projects.get(project) or {}).get("assets", {}).get(slug)
    return (a or {}).get("label") or registry_label(registry, "subject", slug) or slug_label(slug)


def tree_of(builds, projects, pipelines, registry=None, archived=False):
    """/api/tree: projects -> episodes (+ Dùng chung) -> sections -> items, with status counts per node and the
    archive count per project. archived: archived builds are counted in their nodes too."""
    sec_labels = dict(pipelines.get("sections") or [])
    order = [s for s, _ in pipelines.get("sections") or []]
    by = {}
    for b in builds:
        pl = b["place"]
        by.setdefault(pl["project"], []).append(b)
    out = []
    for pid, bs in by.items():
        live = [b for b in bs if archived or not b.get("archived")]
        eps = {}
        for b in live:
            pl = b["place"]
            eps.setdefault(pl["episode"], {}).setdefault(pl["section"], {}).setdefault(pl["item"], []).append(b)
        episodes, shared = [], None
        for ep, secs in eps.items():
            sections = []
            for sec in sorted(secs, key=lambda x: (order.index(x) if x in order else 99, x)):
                items = []
                for item, ibs in sorted(secs[sec].items(), key=lambda kv: -max(x["updated"] for x in kv[1])):
                    label = (asset_label(item, pid, projects, registry) if sec in ASSET_SECTIONS
                             else item.upper() if SHOT_ID.match(item) else (ibs[0].get("name") or item)
                             if len(ibs) == 1 and item == ibs[0]["id"] else item)
                    items.append({"id": item, "label": label, "counts": _counts(ibs),
                                  "updated": max(x["updated"] for x in ibs), "builds": [x["id"] for x in ibs]})
                allb = [x for ibs in secs[sec].values() for x in ibs]
                sections.append({"id": sec, "label": sec_labels.get(sec, slug_label(sec)), "counts": _counts(allb),
                                 "items": items})
            allb = [x for s_ in secs.values() for ibs in s_.values() for x in ibs]
            meta = (projects.get(pid) or {}).get("episodes", {}).get(ep) or {}
            node = {"id": ep, "label": episode_label(ep, pid, projects, registry), "order": meta.get("order", 999),
                    "counts": _counts(allb), "updated": max(x["updated"] for x in allb), "sections": sections}
            if ep == SHARED:
                shared = node
            else:
                episodes.append(node)
        episodes.sort(key=lambda e: (e["order"], e["id"]))
        p = projects.get(pid) or {}
        cover = p.get("cover") or next((b.get("thumb") for b in sorted(live, key=lambda x: -x["updated"])
                                        if b.get("thumb")), None)
        out.append({"id": pid, "label": project_label(pid, projects, registry), "order": p.get("order", 999),
                    "cover": cover, "updated": max(x["updated"] for x in bs), "counts": _counts(live),
                    "episodes": episodes, "shared": shared,
                    "archive": {"count": sum(1 for b in bs if b.get("archived"))}})
    out.sort(key=lambda p: (p["id"] == NO_PROJECT, p["order"], -p["updated"]))
    return {"projects": out, "sections": [list(x) for x in pipelines.get("sections") or []]}


def _pipe_of(asset, place_pipe, project, projects, pipelines):
    a = (projects.get(project) or {}).get("assets", {}).get(asset) or {}
    pipe = a.get("pipeline") or place_pipe
    return pipe if pipe in (pipelines.get("pipelines") or {}) else None


def _step_asset(label, asset_ids):
    """An old concept-_edits build: the asset of a step from its label prefix ('huy_e1_s1717' -> 'huy')."""
    low = fold(label)
    for slug in sorted(asset_ids, key=len, reverse=True):
        if low == slug or low.startswith(slug + "_") or low.startswith(slug + "-"):
            return slug
    m = re.match(r"^([a-z0-9]+(?:-[a-z0-9]+)*?)_e\d", low)
    return m.group(1) if m else None


def asset_rows(store, project, episode=None):
    """Every item of every asset of a project: {asset: {"pipeline", "episodes", "builds": {id}, "items": {step:
    [item]}, "running": {step: progress}}} from steps (asset/pstep or the build's), renders and videos."""
    projects, pipelines = store.projects.get(), store.pipelines.get()
    builds = [b for b in store.builds() if b["place"]["project"] == project and not b.get("archived")
              and (episode is None or b["place"]["episode"] in (episode, SHARED))]
    known = set(known_assets(projects, store.registry)) | {b["place"]["asset"] for b in builds if b["place"]["asset"]}
    assets = {}

    def slot(asset, b):
        a = assets.setdefault(asset, {"pipeline": None, "episodes": set(), "builds": set(), "items": {},
                                      "running": {}, "updated": 0})
        a["builds"].add(b["id"])
        if b["place"]["episode"] != SHARED:
            a["episodes"].add(b["place"]["episode"])
        a["pipeline"] = a["pipeline"] or _pipe_of(asset, b["place"]["pipeline"], project, projects, pipelines)
        a["updated"] = max(a["updated"], b["updated"])
        return a

    for b in builds:
        pl = b["place"]
        per_step = infer_place(fold(f"{b['id']} {b.get('title') or ''}"), pipelines).get("per_step_asset")
        steps = store.rows("steps", b["id"])
        renders = store.rows("renders", b["id"])
        videos = store.videos(b["id"])
        job = b.get("job") or {}
        running = b.get("status") in ACTIVE_STATUSES or job.get("status") == "running"
        prog = job.get("progress") if job.get("status") == "running" else b.get("progress")
        touched = set()
        for s in steps:
            asset = s.get("asset") or (_step_asset(s["label"], known) if per_step else None) or pl["asset"]
            pstep = s.get("pstep") or pl["step"]
            if not asset or not pstep:
                continue
            a = slot(asset, b)
            a["items"].setdefault(pstep, []).append({"build": b["id"], "n": s["n"], "label": s["label"],
                                                     "image": s.get("image"), "glb": s.get("glb"),
                                                     "original": s.get("original"), "t": s["t"]})
            touched.add((asset, pstep))
        for r in [x for x in renders if x.get("video") or x.get("image")] + videos:
            asset = r.get("asset") or pl["asset"]
            pstep = r.get("pstep") or pl["step"]
            if not asset or not pstep:
                continue
            a = slot(asset, b)
            a["items"].setdefault(pstep, []).append({"build": b["id"], "label": r["label"], "video": r.get("video"),
                                                     "image": r.get("poster") or r.get("image"), "t": r["t"]})
            touched.add((asset, pstep))
        if pl["asset"] and pl["step"]:
            slot(pl["asset"], b)
            touched.add((pl["asset"], pl["step"]))
        if running:
            for asset, pstep in touched or set():
                assets[asset]["running"][pstep] = prog
    return assets, projects, pipelines


def cell_of(items, mark, running):
    items = sorted(items or [], key=lambda x: x["t"])
    last_img = next((x.get("image") for x in reversed(items) if x.get("image")), None)
    last_glb = next((x.get("glb") for x in reversed(items) if x.get("glb")), None)
    return {"status": step_status(items, mark, running is not False),
            "versions": len(items), "t": items[-1]["t"] if items else (mark or {}).get("t"),
            "thumb": (mark or {}).get("file") if ((mark or {}).get("file") or "").lower().endswith(
                (".png", ".jpg", ".jpeg", ".webp")) else last_img,
            "glb": last_glb,
            "progress": running if isinstance(running, (int, float)) and not isinstance(running, bool) else None}


def asset_grid(store, project, episode=None):
    """/api/assets?project=P[&episode=E]: one row per asset, one cell per pipeline step (status, versions, time, thumb,
    progress); steps outside the asset's pipeline go to `extra`."""
    assets, projects, pipelines = asset_rows(store, project, episode)
    marks = {}
    for m in store.marks():
        if m.get("project") == project and m.get("asset"):
            marks.setdefault(m["asset"], {})[m["step"]] = m
            if m["asset"] not in assets and episode is None:
                assets[m["asset"]] = {"pipeline": _pipe_of(m["asset"], None, project, projects, pipelines),
                                      "episodes": set(), "builds": set(), "items": {}, "running": {}, "updated": m["t"]}
    rows = []
    for slug, a in assets.items():
        pipe = a["pipeline"] or "creature-blender"
        ids = [s["id"] for s in pipelines.get("pipelines", {}).get(pipe, {}).get("steps", [])]
        cells = {sid: cell_of(a["items"].get(sid), marks.get(slug, {}).get(sid), a["running"].get(sid, False)
                              if sid in a["running"] else False) for sid in ids}
        extra = {k: cell_of(v, None, False) for k, v in a["items"].items() if k not in ids}
        rows.append({"id": slug, "label": asset_label(slug, project, projects, store.registry), "pipeline": pipe,
                     "episodes": sorted(a["episodes"]), "updated": a["updated"], "cells": cells, "extra": extra,
                     "builds": sorted(a["builds"])})
    rows.sort(key=lambda r: (r["pipeline"], r["label"]))
    return {"project": project, "episode": episode, "pipelines": public_pipelines(pipelines), "assets": rows}


def public_pipelines(pipelines):
    return {"sections": pipelines.get("sections") or [], "pipelines": pipelines.get("pipelines") or {}}


def asset_page(store, project, asset):
    """/api/assets/<project>/<asset>: the stepper (every step of the asset's pipeline with its items and mark), the
    builds and videos of the asset, the approved concept and model, the marks."""
    assets, projects, pipelines = asset_rows(store, project)
    a = assets.get(asset) or {"pipeline": _pipe_of(asset, None, project, projects, pipelines), "episodes": set(),
                              "builds": set(), "items": {}, "running": {}, "updated": 0}
    marks = {m["step"]: m for m in store.marks() if m.get("project") == project and m.get("asset") == asset}
    if not a["builds"] and not marks:
        return None
    pipe = a["pipeline"] or "creature-blender"
    steps = []
    defs = pipelines.get("pipelines", {}).get(pipe, {}).get("steps", [])
    for st in defs + [{"id": k, "label": slug_label(k), "gate": False, "extra": True}
                      for k in a["items"] if k not in {d["id"] for d in defs}]:
        items = sorted(a["items"].get(st["id"]) or [], key=lambda x: x["t"])
        run = a["running"].get(st["id"], False) if st["id"] in a["running"] else False
        cell = cell_of(items, marks.get(st["id"]), run)
        last = items[-1] if items else {}
        link = None
        if last.get("glb"):
            link = f"#/model/{last['build']}"
        elif last.get("video"):
            link = f"#/videos?build={last['build']}"
        elif last.get("image"):
            link = f"#/images/{last['build']}"
        elif last:
            link = f"#/build/{last['build']}"
        steps.append(dict(st, **cell, link=link, items=items[-50:], mark=marks.get(st["id"])))
    summaries = [b for b in store.builds() if b["id"] in a["builds"]]
    videos = [v for v in video_rows(store, summaries) if (v.get("asset") or asset) == asset]

    def approved(step_ids, want):
        for sid in step_ids:
            m = marks.get(sid)
            if m and m["status"] == "approved" and m.get("file"):
                return m["file"]
        for sid in step_ids:
            m = marks.get(sid)
            if m and m["status"] == "approved":
                for x in reversed(sorted(a["items"].get(sid) or [], key=lambda x: x["t"])):
                    if x.get(want):
                        return x[want]
        return None
    concept_steps = ["duyet-concept", "sua-concept", "concept"] if pipe == "creature-blender" else ["duyet", "style-frame"]
    return {"asset": {"id": asset, "label": asset_label(asset, project, projects, store.registry), "project": project,
                      "project_label": project_label(project, projects, store.registry), "pipeline": pipe,
                      "pipeline_label": pipelines.get("pipelines", {}).get(pipe, {}).get("label", pipe),
                      "episodes": sorted(a["episodes"])},
            "steps": steps, "builds": summaries, "videos": videos,
            "approved": {"concept": approved(concept_steps, "image"),
                         "model": approved(["duyet-model", "turntable", "lookdev"], "glb")},
            "marks": list(marks.values())}


VERSION_RE = re.compile(r"_v(\d{1,4})(?![0-9])")
SHOT_IN_NAME = re.compile(r"(?:^|[_/-])(s\d{2,3})(?=[_.-]|$)")


def legacy_kind(b, r):
    name = fold(f"{r.get('label') or ''} {r.get('video') or ''}")
    kinds = (b.get("tags") or {}).get("kind") or []
    if "turntable" in name or "turntable" in kinds:
        return "turntable"
    for k in ("draft", "final", "motion"):
        if re.search(rf"(?<![a-z]){k}(?![a-z])", name):
            return k
    if re.search(r"preview|playblast", name):
        return "preview"
    if b.get("kind") == "clip" or re.search(r"(?<![a-z0-9])h3|seedance|comfy", name):
        return "clip"
    return "render"


def engine_slug(text):
    t = fold(text or "")
    for pat, val in ENGINE_RULES:
        if re.search(pat, t):
            return val
    return slugify(t)[:40] if slugify(t) else None


def video_rows(store, builds, f=None):
    """/api/videos rows: the videos table plus the legacy renders that carry a video (legacy: true; kind, shot and
    version guessed), never twice for the same file. f: filters project, episode, shot, asset, build, kind."""
    f = f or {}
    marks = {m["video"]: m for m in store.marks() if m.get("video")}
    out = []
    for b in builds:
        pl = b["place"]
        tags = b.get("tags") or {}
        rows = store.videos(b["id"])
        have = {r["video"] for r in rows}
        for r in rows:
            name = r["video"]
            r.update({"legacy": False, "build_title": b.get("name") or b.get("title"), "tags": tags,
                      "project": r.get("project") or pl["project"], "episode": r.get("episode") or pl["episode"],
                      "asset": r.get("asset") or pl["asset"], "mark": marks.get(name)})
            if not r.get("shot"):
                m = SHOT_IN_NAME.search(os.path.basename(name).lower())
                r["shot"] = m.group(1) if m else ((tags.get("shot") or [None])[0])
            out.append(r)
        for r in store.rows("renders", b["id"]):
            if not r.get("video") or r["video"] in have:
                continue
            base = os.path.basename(r["video"]).lower()
            m = SHOT_IN_NAME.search(base)
            v = VERSION_RE.search(base)
            out.append({"id": f"r{r['id']}", "build": b["id"], "label": r["label"], "video": r["video"],
                        "proxy": None, "poster": r.get("image"), "project": pl["project"], "episode": pl["episode"],
                        "shot": m.group(1) if m else ((tags.get("shot") or [None])[0]),
                        "video_kind": legacy_kind(b, r), "engine": engine_slug(r.get("engine")) or
                        ((tags.get("engine") or [None])[0]), "version": int(v.group(1)) if v else None,
                        "asset": pl["asset"], "pstep": pl["step"], "pipeline_step": pl["step"],
                        "duration": r.get("duration"), "width": None, "height": None, "fps": r.get("fps"),
                        "frames": r.get("frames"), "status": "done", "progress": None, "source": {}, "t": r["t"],
                        "legacy": True, "build_title": b.get("name") or b.get("title"), "tags": tags,
                        "mark": marks.get(r["video"])})
    keep = []
    for r in out:
        if any(f.get(k) and str(r.get(k) or "") != f[k] for k in ("project", "episode", "shot", "asset", "build")):
            continue
        if f.get("kind") and r.get("video_kind") != f["kind"]:
            continue
        keep.append(r)
    keep.sort(key=lambda r: (r.get("shot") or "~", -(r.get("version") or 0), -r["t"]))
    return keep


def media_files(media, bid):
    """Every allow-listed media file under <media>/<bid>/ (no links, no dot files, nothing outside): [{path, name,
    size, type, t}] sorted by path."""
    root = resolve_under(media, bid)
    out = []
    if not root or not os.path.isdir(root) or os.path.islink(os.path.join(media, bid)):
        return out
    for cur, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not os.path.islink(os.path.join(cur, d)))
        for n in sorted(names):
            full = os.path.join(cur, n)
            ext = os.path.splitext(n)[1].lower()
            if n.startswith(".") or ext not in MEDIA_TYPES or os.path.islink(full):
                continue
            rel = bid + "/" + os.path.relpath(full, root).replace(os.sep, "/")
            if resolve_under(media, rel) is None:
                continue
            try:
                st = os.stat(full)
            except OSError:
                continue
            typ = MEDIA_TYPES[ext].split("/")[0]
            out.append({"path": rel, "name": n, "size": st.st_size, "t": round(st.st_mtime, 2),
                        "type": {"model": "model", "video": "video", "image": "image", "audio": "audio"}.get(
                            typ, "data")})
    return out


def zip_deadline(total):
    """Seconds a whole zip download may take: ZIP_MIN_SECONDS, or longer at ZIP_MIN_RATE for a big build (a client
    reading one chunk per SEND_TIMEOUT would otherwise hold one of the MAX_ZIPS slots for days)."""
    return max(ZIP_MIN_SECONDS, total / ZIP_MIN_RATE)


def download_disposition(full):
    """Content-Disposition of ?dl=1: an ASCII-safe filename plus the RFC 5987 UTF-8 one (never CR/LF or quotes)."""
    name = os.path.basename(full)
    safe = "".join(c if (c.isascii() and (c.isalnum() or c in "._-")) else "_" for c in name) or "file"
    return f"attachment; filename=\"{safe}\"; filename*=UTF-8''{urllib.parse.quote(name, safe='')}"


class _ZipOut:
    """The socket as a write-only, unseekable stream for zipfile (it then writes data descriptors)."""

    def __init__(self, wfile):
        self.wfile = wfile
        self.cut = False            # set when the zip is abandoned: later writes (zipfile's close) go nowhere

    def write(self, b):
        if not self.cut:
            self.wfile.write(b)
        return len(b)

    def flush(self):
        self.wfile.flush()

    def tell(self):
        raise OSError("unseekable")

    def seekable(self):
        return False


# ------------------------------------------------------------------ HTTP
class Reaper:
    """Shuts down connections whose request head did not arrive within REQUEST_DEADLINE (a slow-loris client that
    sends one byte now and then never trips the per-read socket timeout)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.watch = {}
        self.stopped = threading.Event()

    def arm(self, key, sock, seconds):
        with self.lock:
            self.watch[key] = (time.monotonic() + seconds, sock)

    def disarm(self, key):
        """-> False when the deadline had already fired for key."""
        with self.lock:
            return self.watch.pop(key, None) is not None

    def run(self):
        while not self.stopped.wait(0.2):
            now = time.monotonic()
            with self.lock:
                late = [k for k, (t, _) in self.watch.items() if t <= now]
                socks = [self.watch.pop(k)[1] for k in late]
            for s in socks:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


DEFAULT_TAGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tags.json")
OVERLAY_TAGS = "_tags.json"        # in the media root: project labels (never a build folder: ids start [A-Za-z0-9])


class App:
    def __init__(self, db, media, web, host="0.0.0.0", public_port=8790, ingest_port=8791, quiet=False,
                 ingest_hosts=(), tags=None, pipelines=None):
        self.registry = Registry(tags or DEFAULT_TAGS, os.path.join(os.path.abspath(media), OVERLAY_TAGS))
        self.projects = FileTable(os.path.join(os.path.abspath(media), PROJECTS_FILE), read_projects)
        self.pipelines = FileTable(pipelines or DEFAULT_PIPELINES, read_pipelines)
        self.store = Store(db, self.registry, self.projects, self.pipelines)
        self.zips = threading.BoundedSemaphore(MAX_ZIPS)
        self.api_cache = ApiCache()
        try:
            self.zip_max = max(1, int(float(os.environ.get("REVIEW_ZIP_MAX_MB") or ZIP_MAX_MB))) * 2 ** 20
        except ValueError:
            self.zip_max = ZIP_MAX_MB * 2 ** 20
        self.hub = Hub()
        self.reaper = Reaper()
        self.ingest_hosts = {h.strip().lower() for h in ingest_hosts if h.strip()}
        self.machine = Machine(self.store)
        self.push = {k: Throttle(lambda p, k=k: self.hub.publish(k, p, keep=False)) for k in SYS_EVENTS}
        self.media = os.path.abspath(media)
        self.web = os.path.abspath(web) if web else None
        self.csp = csp_header(importmap_hashes(self.web))
        self.quiet = quiet
        self.started = time.time()
        self.public = ThreadingHTTPServer((host, public_port), make_public(self))
        self.ingest = ThreadingHTTPServer((host, ingest_port), make_ingest(self))
        for s in (self.public, self.ingest):
            s.daemon_threads = True
        self.threads = []

    @property
    def public_port(self):
        return self.public.server_address[1]

    @property
    def ingest_port(self):
        return self.ingest.server_address[1]

    def start(self):
        for s in (self.public, self.ingest):
            t = threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
            t.start()
            self.threads.append(t)
        threading.Thread(target=self._heartbeat, daemon=True).start()
        threading.Thread(target=self.reaper.run, daemon=True).start()
        return self

    def _heartbeat(self):
        while not self.hub.closed.wait(HEARTBEAT):
            self.hub.publish("heartbeat", {"t": time.time()}, keep=False)

    def stop(self):
        self.hub.closed.set()
        self.reaper.stopped.set()
        for t in self.push.values():
            t.close()
        for s in (self.public, self.ingest):
            s.shutdown()
            s.server_close()
        self.store.close()

    def data_rev(self):
        """What the heavy read APIs depend on: the stored events and the three hand-edited tables."""
        self.projects.get(), self.pipelines.get(), self.registry.get()          # re-read when a file changed
        return (self.store.rev, self.projects.sig, self.pipelines.sig, repr(self.registry.sig))

    def ingest_event(self, ev, key=None):
        if isinstance(ev, dict) and ev.get("type") in SYS_EVENTS:
            return self.ingest_sys(ev)
        kind, bid, fields = validate(ev)
        data = self.store.apply(kind, bid, fields, key=key)
        if data is DUPLICATE:                       # the same event again (a client's retry): stored once, sent once
            return {"ok": True, "duplicate": True, "build": self.store.build(bid)}
        summary = self.store.build(bid)
        seq = self.hub.publish(kind, {"type": kind, "build": summary, "data": data})
        return {"ok": True, "id": seq, "build": summary}

    def ingest_sys(self, ev):
        kind, fields = validate_sys(ev)
        if kind == "metrics":
            sample = self.machine.add_metrics(fields)
            self.push[kind].offer({"type": kind, "sample": sample})
        else:
            state = self.machine.set_comfy(fields)
            self.push[kind].offer({"type": kind, "comfy": state})
        return {"ok": True}


class Base(BaseHTTPRequestHandler):
    server_version = "film-lab-review/" + VERSION
    sys_version = ""
    protocol_version = "HTTP/1.1"
    app = None

    def log_message(self, fmt, *args):
        if not self.app.quiet:
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    # --- slow clients: a socket timeout for every read (and an idle keep-alive), a deadline for the request head
    def setup(self):
        self.timeout = PUBLIC_TIMEOUT
        super().setup()

    def handle_one_request(self):
        try:
            self.connection.settimeout(PUBLIC_TIMEOUT)      # a file or stream before may have set a longer one
        except OSError:
            pass
        key = id(self)
        self.app.reaper.arm(key, self.connection, REQUEST_DEADLINE)
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            self.close_connection = True
        finally:
            self.app.reaper.disarm(key)

    def parse_request(self):
        ok = super().parse_request()
        if not self.app.reaper.disarm(id(self)):            # too slow: the socket is shut already
            self.close_connection = True
            return False
        return ok

    def send_json(self, obj, code=200, extra=None):
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.common_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_body(self, body, code=200, extra=None):
        """send_json of an already encoded JSON body (ApiCache)."""
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.common_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def common_headers(self):
        pass

    def not_allowed(self, allow):
        self.close_connection = True            # the request body (if any) is not read
        self.send_json({"error": f"method {self.command} not allowed"}, 405, {"Allow": allow})


class PublicHandler(Base):
    """Read-only: GET and HEAD. Every other method answers 405."""

    def __getattr__(self, name):
        if name.startswith("do_"):
            return lambda: self.not_allowed("GET, HEAD")
        raise AttributeError(name)

    def common_headers(self):
        self.send_header("Content-Security-Policy", self.app.csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            url = urllib.parse.urlsplit(self.path)
            raw = url.path
            if raw.startswith("/media/"):
                qs = urllib.parse.parse_qs(url.query, keep_blank_values=True)
                dl = any(k in qs and (qs[k][-1] or "1").lower() not in ("0", "no", "false") for k in ("dl", "download"))
                return self.serve_media(raw[len("/media/"):], download=dl)
            if raw == "/api/stream":
                return self.stream()
            if raw.startswith("/api/"):
                return self.api(raw[len("/api/"):], urllib.parse.parse_qs(url.query))
            return self.serve_web(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    # --- API
    def api(self, path, qs):
        try:
            return self._api(path, qs)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise
        except Exception as e:                      # a bug must not drop the connection without an answer
            if not self.app.quiet:
                sys.stderr.write(f"api /{path}: {type(e).__name__}: {e}\n")
            return self.send_json({"error": f"server error ({type(e).__name__})"}, 500)

    CACHED = ("builds", "tree", "assets", "videos", "renders")        # the heavy list routes (ApiCache)
    # the parameters each cached route reads (sorted); nothing else enters the cache key, so ?kind=<random> on a
    # route that ignores it is the same entry and cannot fill the cache or hold the compute slots
    CACHED_QS = {"builds": (), "renders": (), "tree": ("archived",), "assets": ("episode", "project"),
                 "videos": ("asset", "build", "episode", "kind", "project", "shot")}

    def _api(self, path, qs):
        parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/")]
        if parts[0] in self.CACHED and (len(parts) == 1 or parts[0] == "assets"):
            # A decoded segment with a slash (/api/assets/a%2Fb) is no route; it must never share a key with the real
            # path /api/assets/a/b (cache poisoning), so it is refused and the key is the JSON of the decoded parts
            # (unambiguous), plus only the parameters that route reads, in the fixed order of CACHED_QS: ?_=<random>
            # cannot fill the cache and the parameter order does not matter.
            if any("/" in x or "\\" in x or "\0" in x for x in parts):
                return self.send_json({"error": "not found"}, 404)
            reads = self.CACHED_QS[parts[0]] if len(parts) == 1 else ()
            key = json.dumps([parts, [(k, qs[k][0]) for k in reads if qs.get(k)]], ensure_ascii=True)
            if len(key) > 600:
                return self.send_json({"error": "query too long"}, 400)
            got = self.app.api_cache.get(self.app.data_rev(), key, lambda: self._api_data(parts, qs))
            if got is None:
                return self.send_json({"error": "busy: try again"}, 503, {"Retry-After": "2"})
            return self.send_body(got[1], got[0])
        code, obj = self._api_data(parts, qs)
        if code is None:
            return obj()
        return self.send_json(obj, code)

    def _api_data(self, parts, qs):
        """-> (HTTP code, JSON object); (None, callable) for the one route that streams (zip)."""
        store = self.app.store
        if parts == ["health"]:
            return 200, {"ok": True, "version": VERSION, "uptime": round(time.time() - self.app.started, 1),
                         "clients": len(self.app.hub.clients), "monitor": self.app.machine.status()["online"],
                         "api_cache": self.app.api_cache.stats()}
        if parts == ["metrics"]:
            win = (qs.get("window") or ["10m"])[0]
            if win not in ("10m", "24h"):
                return 400, {"error": "window must be 10m or 24h"}
            st = self.app.machine.status()
            out = {"window": win, "now": round(time.time(), 2), "latest": st["latest"], "age": st["age"],
                   "online": st["online"]}
            out.update(self.app.machine.window(win))
            return 200, out
        if parts == ["comfy"]:
            st = self.app.machine.status()
            return 200, {"comfy": st["comfy"], "age": st["comfy_age"], "online": st["comfy_online"]}
        if parts == ["builds"]:
            return 200, {"builds": store.builds()}
        if parts == ["tags"]:
            return 200, self.app.registry.get()
        if parts == ["renders"]:
            builds = {b["id"]: b for b in store.builds()}
            rows = store.rows("renders")
            for r in rows:
                b = builds.get(r["build"]) or {}
                r["build_title"] = b.get("title")
                r["project"] = b.get("project")
            have = {(r["build"], r.get("video")) for r in rows}
            for v in store.videos():                # video rows in the render shape: the timeline library sees them
                if (v["build"], v["video"]) in have:
                    continue
                b = builds.get(v["build"]) or {}
                rows.append({"id": f"v{v['id']}", "build": v["build"], "label": v["label"],
                             "video": v.get("proxy") or v["video"], "original": v["video"], "image": v.get("poster"),
                             "frames": v.get("frames"), "fps": v.get("fps"), "duration": v.get("duration"),
                             "engine": v.get("engine"), "seconds_per_frame": None, "t": v["t"],
                             "build_title": b.get("title"), "project": b.get("project"), "video_row": True})
            rows.sort(key=lambda r: r["t"])
            return 200, {"renders": rows}
        if parts == ["tree"]:
            arch = (qs.get("archived") or ["0"])[0] in ("1", "true", "yes")
            return 200, tree_of(store.builds(), self.app.projects.get(), self.app.pipelines.get(),
                                self.app.registry, archived=arch)
        if parts == ["projects"]:
            return 200, {"projects": public_projects(self.app.projects.get())}
        if parts == ["pipelines"]:
            return 200, public_pipelines(self.app.pipelines.get())
        if parts == ["assets"]:
            project = (qs.get("project") or [""])[0]
            episode = (qs.get("episode") or [None])[0]
            if not (TAG_VALUE.match(project) or project == NO_PROJECT) or (episode and not TAG_VALUE.match(episode)
                                                                           and episode != SHARED):
                return 400, {"error": "project (and episode) must be slugs"}
            return 200, asset_grid(store, project, episode)
        if len(parts) == 3 and parts[0] == "assets":
            if not all(TAG_VALUE.match(x) or x == NO_PROJECT for x in parts[1:]):
                return 400, {"error": "project and asset must be slugs"}
            page = asset_page(store, parts[1], parts[2])
            if page is None:
                return 404, {"error": "no such asset"}
            return 200, page
        if parts == ["videos"]:
            f = {k: (qs.get(k) or [""])[0] for k in ("project", "episode", "shot", "asset", "build", "kind")}
            if any(v and not (TAG_VALUE.match(v) or v in (NO_PROJECT, SHARED) or BUILD_ID.match(v))
                   for v in f.values()):
                return 400, {"error": "filters must be slugs"}
            builds = [b for b in store.builds() if not f["build"] or b["id"] == f["build"]]
            return 200, {"videos": video_rows(store, builds, f)}
        if len(parts) >= 2 and parts[0] == "builds" and BUILD_ID.match(parts[1]):
            b = store.build(parts[1])
            if not b:
                return 404, {"error": "no such build"}
            if len(parts) == 2:
                return 200, {"build": b, "steps": store.rows("steps", parts[1]),
                             "renders": store.rows("renders", parts[1]), "jobs": store.rows("jobs", parts[1]),
                             "videos": video_rows(store, [b])}
            if len(parts) == 3 and parts[2] in ("steps", "renders", "jobs"):
                return 200, {parts[2]: store.rows(parts[2], parts[1])}
            if len(parts) == 3 and parts[2] == "videos":
                return 200, {"videos": video_rows(store, [b])}
            if len(parts) == 3 and parts[2] == "files":
                files = media_files(self.app.media, parts[1])
                return 200, {"build": parts[1], "files": files, "total": sum(x["size"] for x in files),
                             "zip_max": self.app.zip_max}
            if len(parts) == 3 and parts[2] == "zip":
                return None, lambda: self.send_zip(parts[1])
        return 404, {"error": "not found"}

    def send_zip(self, bid):
        """The whole build as a ZIP (stored, zip64, streamed: no temp file, no Content-Length). At most MAX_ZIPS at
        once (503 + Retry-After), at most zip_max bytes of media (413)."""
        files = media_files(self.app.media, bid)
        total = sum(x["size"] for x in files)
        if total > self.app.zip_max:
            return self.send_json({"error": f"build is {total / 2 ** 20:.0f} MB, more than the "
                                            f"{self.app.zip_max / 2 ** 20:.0f} MB zip limit: download files one by one",
                                   "total": total, "zip_max": self.app.zip_max}, 413)
        if not self.app.zips.acquire(blocking=False):
            return self.send_json({"error": "too many zip downloads at once, try again soon"}, 503,
                                  {"Retry-After": "30"})
        try:
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", download_disposition(bid + ".zip"))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.common_headers()
            self.end_headers()
            if self.command == "HEAD":
                return
            self.connection.settimeout(SEND_TIMEOUT)
            deadline = time.monotonic() + zip_deadline(total)
            try:
                self._zip_body(bid, files, deadline)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                raise
            except Exception as e:      # 200 is already sent: never append a JSON 500 to the zip, cut the stream
                if not self.app.quiet:
                    sys.stderr.write(f"zip {bid}: stopped ({type(e).__name__}: {e})\n")
                self.abort_stream()
        finally:
            self.app.zips.release()

    def _zip_body(self, bid, files, deadline):
        """Stream the zip. A file that cannot be opened (deleted or locked since the listing) is left out and named
        in <bid>/_MISSING.txt; a read error inside a file or the total time limit raises (the caller cuts)."""
        missing = []
        out = _ZipOut(self.wfile)
        # on an error out.cut is set before zipfile closes anything: no data descriptor or central directory is
        # written after it, so the client gets a zip that fails to open, never a valid-looking one missing a file
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
            try:
                for x in files:
                    full = resolve_under(self.app.media, x["path"])
                    try:
                        src = open(full, "rb") if full and os.path.isfile(full) else None
                    except OSError:
                        src = None
                    if src is None:
                        missing.append(x["path"])
                        continue
                    with src, zf.open(x["path"], "w", force_zip64=True) as dst:
                        try:
                            for chunk in iter(lambda: src.read(CHUNK), b""):
                                if time.monotonic() > deadline:
                                    raise TimeoutError("zip took longer than its total time limit")
                                dst.write(chunk)
                        except BaseException:
                            out.cut = True
                            raise
                if missing:
                    zf.writestr(f"{bid}/_MISSING.txt", "Files that could not be read while this zip was made:\n"
                                + "\n".join(missing) + "\n")
            except BaseException:
                out.cut = True
                raise
        self.wfile.flush()

    def abort_stream(self):
        """End a response whose headers are sent: the client sees a cut download (no extra bytes are written)."""
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    # --- SSE
    def stream(self):
        if self.command == "HEAD":
            return self.send_json({}, 200)
        last = self.headers.get("Last-Event-ID")
        try:
            last = int(last) if last else None
        except ValueError:
            last = None
        q, backlog = self.app.hub.subscribe(last)
        if q is None:
            self.close_connection = True
            return self.send_json({"error": "too many live viewers, try again soon"}, 503, {"Retry-After": "10"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "keep-alive")
        self.common_headers()
        self.end_headers()
        self.close_connection = True
        end = time.monotonic() + SSE_LIFETIME            # then the browser's EventSource reconnects (Last-Event-ID)
        try:
            self.connection.settimeout(SSE_SEND_TIMEOUT)
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.write(("event: hello\ndata: %s\n\n" % json.dumps({"t": time.time(), "version": VERSION})).encode())
            for item in backlog:
                self.write_event(item)
            self.wfile.flush()
            while not self.app.hub.closed.is_set() and time.monotonic() < end:
                try:
                    item = q.get(timeout=max(0.01, min(1.0, end - time.monotonic())))
                except queue.Empty:
                    if q not in self.app.hub.clients:       # dropped as too slow
                        break
                    continue
                self.write_event(item)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.app.hub.unsubscribe(q)

    def write_event(self, item):
        seq, kind, data = item
        self.wfile.write(("id: %d\nevent: %s\ndata: %s\n\n" % (seq, kind, data)).encode("utf-8"))

    # --- files
    def serve_web(self, raw):
        if not self.app.web:
            return self.send_json({"error": "not found"}, 404)
        rel = urllib.parse.unquote(raw).lstrip("/") or "index.html"
        if rel.endswith("/"):
            rel += "index.html"
        full = resolve_under(self.app.web, rel)
        if full is None:
            return self.send_json({"error": "forbidden"}, 403)
        ext = os.path.splitext(full)[1].lower()
        if ext not in WEB_TYPES or not os.path.isfile(full):
            return self.send_json({"error": "not found"}, 404)
        cache = "public, max-age=86400" if "/vendor/" in "/" + rel else "no-cache"
        return self.send_file(full, WEB_TYPES[ext], cache, ranges=False)

    def serve_media(self, rel_raw, download=False):
        rel = urllib.parse.unquote(rel_raw)
        full = resolve_under(self.app.media, rel)
        if full is None:
            return self.send_json({"error": "forbidden"}, 403)
        ext = os.path.splitext(full)[1].lower()
        if ext not in MEDIA_TYPES or not os.path.isfile(full):
            return self.send_json({"error": "not found"}, 404)
        # ?dl=1 (or ?download=1): save instead of playing inline (phones open mp4 in the player otherwise)
        disp = download_disposition(full) if download else None
        return self.send_file(full, MEDIA_TYPES[ext], "public, max-age=300", ranges=True, disposition=disp)

    def send_file(self, full, ctype, cache, ranges, disposition=None):
        try:
            fh = open(full, "rb")
        except OSError:
            return self.send_json({"error": "not found"}, 404)
        with fh:
            st = os.fstat(fh.fileno())
            size, tag = st.st_size, etag_of(st)
            if self.headers.get("If-None-Match") == tag:
                self.send_response(304)
                self.send_header("ETag", tag)
                self.send_header("Content-Length", "0")
                self.common_headers()
                self.end_headers()
                return
            rng = parse_range(self.headers.get("Range"), size) if ranges else None
            if ranges and self.headers.get("If-Range") and self.headers.get("If-Range") != tag:
                rng = None
            if rng == "bad":
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.common_headers()
                self.end_headers()
                return
            start, end = rng if rng else (0, size - 1)
            length = max(0, end - start + 1)
            self.send_response(206 if rng else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("ETag", tag)
            self.send_header("Last-Modified", email.utils.formatdate(st.st_mtime, usegmt=True))
            self.send_header("Cache-Control", cache)
            if ranges:
                self.send_header("Accept-Ranges", "bytes")
            if disposition:
                self.send_header("Content-Disposition", disposition)
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.common_headers()
            self.end_headers()
            if self.command == "HEAD" or not length:
                return
            self.connection.settimeout(SEND_TIMEOUT)
            fh.seek(start)
            left = length
            while left > 0:
                buf = fh.read(min(CHUNK, left))
                if not buf:
                    break
                self.wfile.write(buf)
                left -= len(buf)


class IngestHandler(Base):
    """Write side: POST /ingest/event only (plus GET /ingest/health for the clients' probes)."""

    def __getattr__(self, name):
        if name.startswith("do_"):
            return lambda: self.not_allowed("POST")
        raise AttributeError(name)

    def host_ok(self):
        """DNS rebinding: a page of evil.example that resolves to 127.0.0.1 still sends Host: evil.example."""
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1:
            return False
        host = hosts[0].strip().lower()
        port = self.server.server_address[1]
        ok = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"} | self.app.ingest_hosts
        return host in ok

    def refuse(self, why):
        self.close_connection = True                # the request body (if any) is not read
        return self.send_json({"error": why}, 403)

    def do_GET(self):
        if not self.host_ok():
            return self.refuse("Host must be 127.0.0.1 or localhost with the ingest port")
        if self.path == "/ingest/health":
            return self.send_json({"ok": True, "version": VERSION})
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        if not self.host_ok():
            return self.refuse("Host must be 127.0.0.1 or localhost with the ingest port")
        if self.headers.get(INGEST_HEADER, "").strip() != "1":
            return self.refuse(f"the header {INGEST_HEADER}: 1 is required (tools/review/client.py sends it)")
        if self.path != "/ingest/event":
            self.close_connection = True
            return self.send_json({"error": "not found"}, 404)
        try:
            n = int(self.headers.get("Content-Length") or "-1")
        except ValueError:
            n = -1
        if n < 0:
            return self.send_json({"error": "Content-Length is required"}, 411)
        if n > MAX_BODY:
            self.close_connection = True
            return self.send_json({"error": "body too large"}, 413)
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        body = self.rfile.read(n)
        if ctype != "application/json":
            return self.send_json({"error": "Content-Type must be application/json"}, 415)
        try:
            ev = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return self.send_json({"error": "invalid JSON"}, 400)
        key = self.headers.get(KEY_HEADER)
        if key is not None:
            key = key.strip()
            if not INGEST_KEY.match(key):
                return self.send_json({"error": f"{KEY_HEADER} must match [A-Za-z0-9._:-]{{8,128}}"}, 400)
        try:
            return self.send_json(self.app.ingest_event(ev, key))
        except BadEvent as e:
            return self.send_json({"error": str(e)}, 400)
        except sqlite3.Error as e:
            return self.send_json({"error": f"database: {e}"}, 500)


def make_public(app):
    return type("Public", (PublicHandler,), {"app": app})


def make_ingest(app):
    return type("Ingest", (IngestHandler,), {"app": app})


def main(argv=None):
    p = argparse.ArgumentParser(prog="server.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("--db", default=os.environ.get("REVIEW_DB", "/data/review.db"))
    p.add_argument("--media", default=os.environ.get("REVIEW_MEDIA", "/media"))
    p.add_argument("--web", default=os.environ.get("REVIEW_WEB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")))
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--public-port", type=int, default=8790)
    p.add_argument("--ingest-port", type=int, default=8791)
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--tags", default=os.environ.get("REVIEW_TAGS", DEFAULT_TAGS),
                   help="tag registry (default tags.json next to server.py); <media>/_tags.json is merged over it")
    p.add_argument("--ingest-host", action="append", default=(os.environ.get("REVIEW_INGEST_HOSTS") or "").split(","),
                   help="another accepted Host of the ingest port (host:port), e.g. when it is published on another "
                        "port; 127.0.0.1|localhost|[::1]:<ingest port> are always accepted")
    p.add_argument("--pipelines", default=os.environ.get("REVIEW_PIPELINES", DEFAULT_PIPELINES),
                   help="pipelines.json (default next to server.py): tree sections, asset steps, inference rules")
    a = p.parse_args(argv)
    mimetypes.init()
    app = App(a.db, a.media, a.web, a.host, a.public_port, a.ingest_port, a.quiet, a.ingest_host, a.tags,
              a.pipelines).start()
    print(f"film-lab-review {VERSION}: public :{app.public_port} (read-only) · ingest :{app.ingest_port} · "
          f"db {a.db} · media {a.media}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        app.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
