#!/usr/bin/env python3
"""Path rules for outputs and Blender working folders on the lab PC (#99): nothing a lab tool starts may write to the
root of the system drive (C:\\out\\..., C:\\tmp\\...) through a relative or drive-relative path.

The owner's C: drive is small. Blender started with a relative --out, a `/tmp/` render path or `//` without a saved
.blend resolves it against its working folder, which was C: for agents started from C:. These helpers are used by
tools/gpu_run.py, tools/blender/blender.py and tools/blender/pathguard.py (inside Blender); stdlib only, no side
effects except blender_cwd() (creates its folder).

  check_output(path, cwd=None, what="--out", *, nt=None, env=None) -> None (ok) | str (why it is refused)
      refuses (a) a relative path while the current folder is outside every lab root, (b) on Windows a
      drive-relative path (\\x, /x or C:x: it lands at the root of the current drive), (c) on Windows an absolute
      path on the system drive outside every lab root
  lab_roots(env=None)      this checkout, the main checkout (git common dir), and FILM_OUT_ROOTS (os.pathsep list)
  blender_cwd()            FILM_BLENDER_CWD, else <this checkout>/out/_blender/cwd (created): Blender's cwd
  is_blender(exe)          blender[.exe], blender-launcher[.exe]
  relative_path_args(args, nt=None)   the tokens of a command line that look like relative file paths
  system_drive(env=None, nt=None)     "C:" (%SystemDrive%) on Windows, else None

Env: FILM_OUT_ROOTS (extra allowed roots), FILM_BLENDER_CWD (Blender's working folder).
"""
import ntpath
import os
import posixpath
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FILE_EXTS = (".blend", ".blend1", ".py", ".png", ".jpg", ".jpeg", ".exr", ".hdr", ".tif", ".tiff", ".webp", ".mp4",
             ".mov", ".mkv", ".avi", ".glb", ".gltf", ".fbx", ".obj", ".ply", ".stl", ".usd", ".usdc", ".usda",
             ".abc", ".json", ".csv", ".txt", ".log", ".npz", ".npy", ".wav", ".sh", ".yaml", ".yml")
_main = None


def _mod(nt):
    return ntpath if nt else posixpath


def _is_nt(nt):
    return os.name == "nt" if nt is None else bool(nt)


def system_drive(env=None, nt=None):
    """'C:' (from %SystemDrive%, default C:) on Windows, else None."""
    if not _is_nt(nt):
        return None
    env = os.environ if env is None else env
    d = str(env.get("SystemDrive") or env.get("SYSTEMDRIVE") or "C:").strip()
    return d[:2].upper() if len(d) >= 2 and d[1] == ":" else "C:"


def main_checkout():
    """The main checkout of this repo (git common dir; shared by every worktree), else this repo's folder."""
    global _main
    if _main is None:
        _main = REPO
        try:
            r = subprocess.run(["git", "-C", REPO, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                               capture_output=True, text=True, timeout=10)
            common = r.stdout.strip()
            if r.returncode == 0 and common:
                common = os.path.normpath(common if os.path.isabs(common) else os.path.join(REPO, common))
                if os.path.basename(common) == ".git":
                    _main = os.path.dirname(common)
        except (OSError, subprocess.SubprocessError):
            pass
    return _main


def lab_roots(env=None):
    """Folders a lab tool may write into through any path: this checkout, the main checkout, FILM_OUT_ROOTS."""
    env = os.environ if env is None else env
    roots = [REPO, main_checkout()]
    roots += [r.strip() for r in str(env.get("FILM_OUT_ROOTS") or "").split(os.pathsep) if r.strip()]
    out = []
    for r in roots:
        if r and r not in out:
            out.append(r)
    return out


def _norm(path, nt):
    m = _mod(nt)
    return m.normcase(m.normpath(path))


def inside(path, roots, nt=None):
    """True when path is one of roots or below one of them (case-insensitive on Windows)."""
    nt = _is_nt(nt)
    m = _mod(nt)
    p = _norm(path, nt)
    for r in roots:
        r = _norm(r, nt)
        if p == r or p.startswith(r.rstrip(m.sep) + m.sep):
            return True
    return False


def drive_relative(path, nt=None):
    """Windows: \\x or /x (root of the current drive) or C:x (the current folder of drive C:). Never on POSIX."""
    if not _is_nt(nt):
        return False
    p = str(path)
    drive, rest = ntpath.splitdrive(p)
    if not drive:
        return rest[:1] in ("\\", "/") and rest[:2] not in ("\\\\", "//")
    return len(drive) == 2 and drive[1] == ":" and rest[:1] not in ("\\", "/")


_LOCAL_SHARE = re.compile(r"^[\\/]{2}(localhost|127\.0\.0\.1|\[?::1\]?|\.)[\\/]([A-Za-z])\$(?=[\\/]|$)", re.I)


def plain_nt(path):
    """Windows: the same path without the device/UNC disguises that hide its drive (REVIEW-R4 N11):
    \\\\?\\C:\\x and \\\\.\\C:\\x -> C:\\x, \\\\?\\UNC\\localhost\\c$\\x and \\\\localhost\\c$\\x (also 127.0.0.1, ::1) -> C:\\x."""
    p = str(path)
    for pre in ("\\\\?\\", "\\\\.\\", "//?/", "//./"):
        if p.startswith(pre):
            rest = p[len(pre):]
            if rest[:4].upper() in ("UNC\\", "UNC/"):
                p = "\\\\" + rest[4:]
            else:
                p = rest
            break
    m = _LOCAL_SHARE.match(p)
    if m:
        p = m.group(2).upper() + ":" + (p[m.end():] or "\\")
    return p


def check_output(path, cwd=None, what="--out", *, nt=None, env=None, roots=None):
    """None when a tool may write to path, else the reason it is refused (one line, names the fix)."""
    if path is None or str(path) == "":
        return None
    nt = _is_nt(nt)
    m = _mod(nt)
    env = os.environ if env is None else env
    p = plain_nt(path) if nt else str(path)
    roots = lab_roots(env) if roots is None else list(roots)
    if drive_relative(p, nt):
        return (f"{what} {p}: a drive-relative path lands at the root of the current drive (C:\\out\\...): "
                "give an absolute path on the data drive (D:)")
    if not m.isabs(p):
        cwd = cwd or os.getcwd()
        if not inside(cwd, roots, nt):
            return (f"{what} {p}: a relative path while the current folder ({cwd}) is outside the lab "
                    f"({', '.join(roots)}): give an absolute path on the data drive (D:)")
        full = m.normpath(m.join(cwd, p))
    else:
        full = m.normpath(p)
    if nt:
        sd = system_drive(env, nt=True)
        if ntpath.splitdrive(full)[0].upper() == sd and not inside(full, roots, nt):
            return (f"{what} {p}: on the system drive {sd} outside the lab (the owner's C: is small): write to the "
                    "data drive (D:), or add the folder to FILM_OUT_ROOTS")
    return None


def blender_cwd():
    """Blender's working folder: FILM_BLENDER_CWD, else <this checkout>/out/_blender/cwd (created when missing)."""
    path = (os.environ.get("FILM_BLENDER_CWD") or "").strip() or os.path.join(REPO, "out", "_blender", "cwd")
    path = os.path.abspath(path)
    os.makedirs(path, exist_ok=True)
    return path


def is_blender(exe):
    """True for a Blender executable: blender, blender.exe, blender-launcher(.exe), any case and folder."""
    name = ntpath.basename(posixpath.basename(str(exe or ""))).lower()
    return name in ("blender", "blender.exe", "blender-launcher", "blender-launcher.exe")


_CODE = re.compile(r"[\s'\"()\[\]{};,<>|&*?$`]")


def _looks_relative(tok, nt):
    if not tok or tok.startswith("//") or "://" in tok or _CODE.search(tok) or not re.search(r"[A-Za-z]", tok):
        return False
    m = _mod(nt)
    if drive_relative(tok, nt):
        return True
    if m.isabs(tok) or (nt and ntpath.splitdrive(tok)[0]):
        return False
    seps = ("/", "\\") if nt else ("/",)
    return any(s in tok for s in seps) or tok.lower().endswith(FILE_EXTS)


def relative_path_args(args, nt=None):
    """The tokens of args that look like relative (or drive-relative) file paths: they contain a slash or end with a
    known file extension, have no spaces or code characters, are not options, not Blender's `//` (relative to the
    .blend) and not URLs. `--opt=value` is judged by its value."""
    nt = _is_nt(nt)
    found = []
    for tok in args or ():
        tok = str(tok)
        if tok.startswith("-"):
            if "=" not in tok:
                continue
            tok = tok.split("=", 1)[1]
        if _looks_relative(tok, nt):
            found.append(tok)
    return found
