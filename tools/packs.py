#!/usr/bin/env python3
"""Working-folder packs for the Drive push (docs/CONVENTIONS.md §11.6 "Gói thư mục làm việc", issue #85).

A day of 3D work leaves a thousand small files (the 3D team's scripts, .blend saves, WIP pictures, logs) that the
Drive connector would push one approved create_file at a time. A pack turns one working folder into ONE zip with a
manifest, so `drive_sync.py plan` lists one upload per folder instead of one per file.

  out/<project>/_packs/<flattened folder>.zip     (drive_sync.py pack: kind "dir")
  out/<project>/_packs/asset-<slug>_<version>.zip (bundle.py --asset: kind "asset", an approved model)

The first member of every zip is `_pack.json`:
  {"version": 1, "pack": <zip name>, "kind": "dir"|"asset", "source": <folder key>|null, "drive_folder": <logical
   Drive folder>, "files": [{"path": <name in the zip>, "src": <key from the repo root>, "size", "sha256"}],
   "ignored": <files left out by the ignore patterns>}
Keys are paths from the repo root (projects/<project>/..., out/<project>/...), as in .pulled.sha256. The zip is
deterministic (sorted members, 1980-01-01, mode 0644, no clock in the manifest): an unchanged folder gives the same
bytes, so the same sha256, so `plan` says unchanged.

Ignore patterns (never packed, never planned): DEFAULT_IGNORE, drive_sync's temp patterns and
projects/<project>/.drivesyncignore (gitignore-lite, see read_ignore). Standard library only.
"""
import fnmatch, hashlib, json, os, re, zipfile

PACK_VERSION = 1
PACK_SUBDIR = "_packs"                       # out/<project>/_packs/
MANIFEST = "_pack.json"
IGNORE_FILE = ".drivesyncignore"             # projects/<project>/.drivesyncignore (pushed to 00_QuanLy)
DEFAULT_IGNORE = ("*.blend1", "*.blend[0-9]", "*.blend@", "__pycache__/", "*.pyc", "*.log", ".work/")
TEMP_IGNORE = ("*.b64", "*.orig", "*.bak", "*.tmp", "*.part", "*~", "*.lock", "*.swp")   # = drive_sync.TEMP_PATTERNS
STORED = {".png", ".jpg", ".jpeg", ".mp4", ".webp", ".zip", ".glb", ".npz", ".gz", ".7z", ".mov", ".exr"}
BIG_MEMBER = 1 << 30                         # WARN: a 1 GiB member is slow to upload through the connector
ZIP64_AT = 1 << 31


class PackError(Exception):
    """A pack that cannot be made or read (exit 2 in the CLIs)."""


# --- ignore patterns ------------------------------------------------------------------------------------------

def parse_ignore(text):
    """[(pattern, negate, dir_only, anchored)] from .drivesyncignore text: `#` comments and blank lines skipped,
    `!pat` re-includes, `name/` matches a folder, a pattern with `/` inside matches the path from the root."""
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        neg = line.startswith("!")
        if neg:
            line = line[1:].strip()
        dir_only = line.endswith("/")
        line = line.strip("/") if dir_only else line.lstrip("/") if line.startswith("/") else line
        if not line:
            continue
        anchored = "/" in line
        out.append((line, neg, dir_only, anchored))
    return out


def read_ignore(project_dir):
    """Ignore rules for a project: built-ins, temp patterns, then projects/<project>/.drivesyncignore."""
    rules = parse_ignore("\n".join(DEFAULT_IGNORE + TEMP_IGNORE))
    path = os.path.join(project_dir, IGNORE_FILE)
    if os.path.isfile(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            rules += parse_ignore(f.read())
    return rules


def _match(rule, parts):
    pat, _neg, dir_only, anchored = rule
    if anchored:
        # `a/b/*.npz`, `**/renders_tmp`: the path from the root (or any suffix, for a leading **/), or a folder prefix
        heads = range(len(parts) - (1 if dir_only else 0), 0, -1)
        floating = pat.startswith("**/")
        core = pat[3:] if floating else pat
        for n in heads:
            starts = range(0, n) if floating else (0,)
            for s in starts:
                if fnmatch.fnmatchcase("/".join(parts[s:n]), core):
                    return True
        return False
    names = parts[:-1] if dir_only else parts
    return any(fnmatch.fnmatchcase(p, pat) for p in names)


def ignored_by(rel, rules):
    """True when rel (a path inside projects/<project>/ or out/<project>/, POSIX) is ignored; last matching rule
    wins, so `!pattern` re-includes."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if not parts or parts[-1] == IGNORE_FILE:
        return False
    hit = False
    for rule in rules:
        if _match(rule, parts):
            hit = not rule[1]
    return hit


# --- names and folders ----------------------------------------------------------------------------------------

def project_of(key):
    """('projects'|'out', project, rest) of a key, or None."""
    parts = key.split("/")
    if len(parts) >= 3 and parts[0] in ("projects", "out"):
        return parts[0], parts[1], "/".join(parts[2:])
    return None


def inner_rel(key):
    """Path of a key inside its root (projects/<p>/ or out/<p>/), for the ignore rules."""
    p = project_of(key)
    return p[2] if p else key


def pack_name(key):
    """Zip name of a folder pack: projects/demo/ep01-x/film3d-blender -> ep01-x__film3d-blender.zip,
    out/demo/characters/huy -> out__characters__huy.zip."""
    p = project_of(key)
    if not p:
        raise PackError(f"{key}: not a folder of projects/<project>/ or out/<project>/")
    flat = p[2].strip("/").replace("/", "__")
    return ("out__" if p[0] == "out" else "") + flat + ".zip"


def pack_dir(lab_root, project):
    return os.path.join(lab_root, "out", project, PACK_SUBDIR)


def default_drive_folder(key, episode_dir_of=None):
    """Logical Drive folder of a pack of the folder `key`, or None (then --drive-folder is needed).
    episode_dir_of(media id) -> episode folder name (ep01-x) or None, for out/<p>/<id>/... folders."""
    p = project_of(key)
    if not p:
        return None
    root, _project, rest = p
    parts = rest.split("/")
    from episode_id import RE_DIR, RE_ID          # tools/episode_id.py: ep<NN>[-slug] | q<NN>[-]t<NN>[-slug]
    if parts[0] in ("characters", "locations") and len(parts) >= 2:
        base = "02_KinhThu/NhanVat" if parts[0] == "characters" else "02_KinhThu/BoiCanh"
        return f"{base}/{parts[1]}/{PACK_SUBDIR}"
    if root == "projects" and RE_DIR.match(parts[0]) and len(parts) >= 2:
        return f"03_KichBan/{parts[0]}/{PACK_SUBDIR}"
    if root == "out" and RE_ID.match(parts[0]) and len(parts) >= 2 and episode_dir_of:
        ep = episode_dir_of(parts[0])
        if not ep:
            return None
        if parts[1] in ("vo", "audio"):
            return f"04_SanXuat/{ep}/_ChuaDuyet/{PACK_SUBDIR}"
        return f"04_SanXuat/{ep}/assets"
    return None


# --- writing --------------------------------------------------------------------------------------------------

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _info(arc, compress):
    info = zipfile.ZipInfo(arc, date_time=(1980, 1, 1, 0, 0, 0))
    info.external_attr = 0o644 << 16
    info.compress_type = compress
    return info


def write_pack(zip_path, members, manifest):
    """Write a deterministic zip: _pack.json first, then members [(name in zip, abs path, key)] sorted by name.
    manifest: the _pack.json dict without "files" (filled here with path/src/size/sha256). Written through
    <zip>.part + os.replace. -> the full manifest."""
    files = []
    for arc, full, key in sorted(members, key=lambda m: m[0]):
        files.append({"path": arc, "src": key, "size": os.path.getsize(full), "sha256": sha256_file(full)})
    man = dict(manifest, version=PACK_VERSION, pack=os.path.basename(zip_path), files=files)
    os.makedirs(os.path.dirname(os.path.abspath(zip_path)), exist_ok=True)
    tmp = zip_path + ".part"
    try:
        with zipfile.ZipFile(tmp, "w", allowZip64=True) as z:
            data = (json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")
            with z.open(_info(MANIFEST, zipfile.ZIP_DEFLATED), "w") as dst:
                dst.write(data)
            for (arc, full, _key), f in zip(sorted(members, key=lambda m: m[0]), files):
                comp = zipfile.ZIP_STORED if os.path.splitext(arc)[1].lower() in STORED else zipfile.ZIP_DEFLATED
                with open(full, "rb") as src, z.open(_info(arc, comp), "w", force_zip64=f["size"] >= ZIP64_AT) as dst:
                    for chunk in iter(lambda: src.read(1 << 20), b""):
                        dst.write(chunk)
        os.replace(tmp, zip_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return man


# --- reading --------------------------------------------------------------------------------------------------

class Pack:
    """One zip of out/<project>/_packs/ with its manifest."""

    def __init__(self, path, manifest):
        self.path, self.m = path, manifest
        self.kind = manifest.get("kind", "dir")
        self.source = manifest.get("source")
        self.drive_folder = manifest.get("drive_folder")
        self.files = [f for f in manifest.get("files", []) if isinstance(f, dict) and f.get("src")]

    def by_src(self):
        return {f["src"]: f for f in self.files}


def read_manifest(zip_path):
    try:
        with zipfile.ZipFile(zip_path) as z:
            man = json.loads(z.read(MANIFEST).decode("utf-8"))
    except (zipfile.BadZipFile, KeyError, OSError, ValueError, UnicodeDecodeError) as e:
        raise PackError(f"{zip_path}: not a pack ({type(e).__name__}: {e})")
    if not isinstance(man, dict) or not isinstance(man.get("files"), list):
        raise PackError(f"{zip_path}: {MANIFEST} has no files list")
    return man


def read_packs(lab_root, project):
    """([Pack], [problem text]) for every zip in out/<project>/_packs/ (unreadable zips are problems, not fatal)."""
    d = pack_dir(lab_root, project)
    packs, problems = [], []
    if not os.path.isdir(d):
        return packs, problems
    for name in sorted(os.listdir(d)):
        full = os.path.join(d, name)
        if not name.endswith(".zip") or not os.path.isfile(full):
            continue
        try:
            packs.append(Pack(full, read_manifest(full)))
        except PackError as e:
            problems.append(str(e))
    return packs, problems


def under(key, folder_key):
    return bool(folder_key) and (key == folder_key or key.startswith(folder_key.rstrip("/") + "/"))


def safe_member_key(key, project):
    """True when a manifest src key stays in projects/<project>/ or out/<project>/ (no .., no absolute path)."""
    if not isinstance(key, str) or key.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", key) or "\\" in key:
        return False
    parts = key.split("/")
    return (len(parts) >= 3 and parts[0] in ("projects", "out") and parts[1] == project
            and not any(p in ("", ".", "..") for p in parts))
