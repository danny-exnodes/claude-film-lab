"""Golden test of the V1 render outputs (issue #131, V2 spec 2.1 "Pass Contract v2"): V2 must not change the PNG
outputs of V1 (beauty/, depth/, normal/, line/, mask/<asset>/), beauty.mp4 or render.json, which grade.py, bundle.py,
hybrid.py and check_episode.py read. Hashes and numbers live in tests/golden/v1.json; no image is in the repo.

Without Blender (WSL, cloud, GitHub CI) -- always runs:
- tests/golden/v1.json is well formed and follows the V1 pass formats (beauty 8-bit RGB, depth 16-bit grey, normal
  16-bit RGB, line and mask 8-bit grey); the demo specs it was made from are unchanged (sha256 of each spec file);
- check_render_json(): every V1 key of render.json (v1.json `render_json_keys`, with its type) is in
  tests/golden/render_v1_sample.json (a render.json of the lab PC, the spec path cut to the repo) and the validator
  catches a missing or retyped key (V2 may add keys, never drop or retype one);
- the 16-bit PNG reader (Pillow cuts 16-bit RGB to 8 bits) and the SSIM / grid measures.

With Blender + an NVIDIA GPU (the lab PC) -- skipped otherwise, like test_blender_render, and skipped on a PC whose
GPU is not the one of the golden (FILM_GOLDEN_FORCE=1 compares anyway):
- renders every CASE once (small: --preview 960x540, 2-3 frames, every pass of the spec; EEVEE, Cycles ink-wash,
  Cycles realistic with motion blur; the lookbook at 480x270) into out/_golden_tmp/ (never C:) and compares each
  output with v1.json: the same relative paths; per PNG the size, bit depth, colour type and PIL mode; then the
  file's `compare` rule, measured by --measure (several renders on the same PC) and written by --update:
    bytes   the sha256 of the file is the golden one: every frame of the pass was bit-exact in every run
            (tools/blender/README.md determinism table, #181; measured 2026-12-01: beauty of EEVEE, depth and mask of
            EEVEE and Cycles, the lookbook);
    stats   the pass is not bit-exact run to run: Cycles on OptiX beauty (OIDN on the GPU since #185: 1 step of
            8 bits on ~3-8 % of the pixels, none by more than 2 steps; OIDN on the CPU was ~0.02 %), normal and
            line of both engines (EEVEE: a few edge pixels flip in some runs, ALWAYS_STATS).
            Always: the 32x18 grid fingerprint of the decoded pixels (block means, every channel, uint16 base64 in
            v1.json) differs from the golden one by at most `grid_max_abs` (largest block) and `grid_mean_abs`
            (mean), the full-frame means by at most `mean_max_abs`. And when the reference frames of the last
            --update are on this PC (ref_root(), not in the repo): full-frame SSIM >= `ssim_full_min` (0.999), share
            of pixels off by one 8-bit step or more <= `diff_frac_max`, by more than 2 steps <= `big_diff_frac_max`.
            Each threshold sits between the measured noise and the next frame of a slow push-in (THRESHOLDS); a
            file whose noise is within 2x of one gets its own looser value (v1.json `thresholds` of the file,
            file_thresholds(), capped by LOOSEN_CAPS so a real change is still caught);
    mp4     beauty.mp4 of Blender's own encoder: the sha256 of the file (scene.py encode_mp4 writes no stamp
            metadata since #180, so the same frames give the same mp4 bytes; a case whose beauty frames are not
            bit-exact, Cycles, gets `exists`); with ffmpeg on PATH only "exists, not empty";
  render.json passes check_render_json() and keeps the case's engine, look, size, fps, frames, passes, masks,
  samples, seed (v1.json `render_json` of the case); lookbook.json keeps its frame, size and engine per look.
  Each render takes the GPU lock (tools/gpu_run.py) like any blender.py render: ~2 min of GPU in all on the
  RTX 5070 Ti, plus the wait for the lock; on a busy lab PC hold the lock once for all the cases:
    python tools/gpu_run.py --label golden --wait 3600 -- python -m unittest discover -s tests -p test_golden_v1.py
  A failed case keeps its renders and names the folder.

Updating the golden on purpose (tests/golden/v1.json):
  Allowed only for a reviewed, intended change of the V1 output -- a look or a pass changed on purpose, a new
  Blender (5.3 -> 5.x), a new GPU driver or GPU on the lab PC, a demo spec or a CASE edited -- and never to make a
  failing test pass when the change was not meant (then fix the code). The PR says why and quotes the measurement.
  On the lab PC (Windows Python, the GPU is free or the lock waits):
    python tests/test_golden_v1.py --measure D:/Projects/Danny/claude-film-lab/out/_v2-lab/golden/run-YYYYMMDD
    python tests/test_golden_v1.py --update  D:/Projects/Danny/claude-film-lab/out/_v2-lab/golden/run-YYYYMMDD
    python -m unittest test_golden_v1 -v          (in tests/: renders once more, must pass)
  (or all three under one `tools/gpu_run.py --label golden-update --wait 3600 -- ...` turn).
  --measure renders each case --runs N times (default 3) into <dir>/a/<case>, <dir>/b/<case>, ... (a case folder
  already there is kept: a new <dir>, or a higher --runs to add runs) and writes <dir>/determinism.json (per file,
  each run against run a: same bytes? the worst SSIM, differing pixels, grid difference);
  --update classifies each pass from it (bit-exact in every run -> `bytes`, else `stats`; normal and line are always
  `stats`; mp4 -> `mp4` when the same bytes in every run, else `exists`), records run a
  in v1.json (keeping its thresholds and render_json_keys) and copies A's frames to ref_root(). Commit v1.json with
  the reason in the message. --measure DIR --cases a,b measures some cases (an update needs all of them).
  render_json_keys only grows: a key is dropped only with every reader of render.json changed in the same PR.
"""
import argparse, hashlib, json, os, re, shutil, struct, subprocess, sys, tempfile, time, unittest, zlib
from pathlib import Path

import helpers

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
GOLDEN = GOLDEN_DIR / "v1.json"
SAMPLE = GOLDEN_DIR / "render_v1_sample.json"
CLI = str(helpers.TOOLS / "blender" / "blender.py")
DEMO = helpers.TOOLS / "blender" / "demo"

# Each case: the blender.py arguments after the command (the spec is relative to tools/blender/demo/, the --out folder
# is added). Small and quick, every pass of the spec, the default engine (EEVEE) and one Cycles case (OptiX + OIDN).
CASES = {
    "ink-wash-mountains": {"spec": "ink-wash-mountains.json",
                           "args": ["render", "{spec}", "--preview", "--frames", "1:3"]},
    "giot-walk": {"spec": "giot-walk.json", "args": ["render", "{spec}", "--preview", "--frames", "1:3"]},
    "rack-focus": {"spec": "rack-focus.json", "args": ["render", "{spec}", "--preview", "--frames", "1:3"]},
    "ink-wash-mountains-cycles": {"spec": "ink-wash-mountains.json",
                                  "args": ["render", "{spec}", "--preview", "--frames", "1:2", "--engine", "cycles",
                                           "--samples", "16"]},
    "giot-walk-realistic-cycles": {"spec": "giot-walk.json",
                                   "args": ["render", "{spec}", "--preview", "--frames", "1:2", "--engine", "cycles",
                                            "--look", "realistic", "--samples", "16"]},
    "lookbook": {"spec": "lookbook.json", "args": ["lookbook", "--spec", "{spec}", "--size", "480x270"]},
}
# blender.py's claim marker and its --resume journal (timestamps, wave 2): never V1 outputs
IGNORED = (".film-claim", "journal.jsonl")
GRID = (32, 18)                     # block means of the `stats` fingerprint (columns, rows): 30x30 px at 960x540


# ------------------------------------------------------------------ PNG (16-bit RGB too: Pillow cuts it to 8 bits)
def png_header(path):
    """(width, height, bit depth, colour type) from the IHDR chunk."""
    with open(path, "rb") as f:
        head = f.read(33)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise ValueError(f"{path}: not a PNG")
    w, h, depth, ctype = struct.unpack(">IIBB", head[16:26])
    return w, h, depth, ctype


CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}         # grey, RGB, grey+alpha, RGBA (no palette in render outputs)


def _unfilter(raw, h, stride, bpp):
    out = bytearray(h * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(h):
        ft = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if ft == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif ft == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif ft == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif ft != 0:
            raise ValueError(f"PNG filter type {ft}")
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return bytes(out)


def png_pixels(path):
    """The decoded pixels as a float numpy array (h, w, channels) scaled to 0..1, any bit depth (8/16)."""
    import numpy as np
    data = Path(path).read_bytes()
    w, h, depth, ctype = png_header(path)
    if ctype not in CHANNELS or depth not in (8, 16) or data[28] != 0:
        raise ValueError(f"{path}: colour type {ctype}, depth {depth}, interlace {data[28]} not supported")
    ch = CHANNELS[ctype]
    pos, idat = 8, []
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        if kind == b"IDAT":
            idat.append(data[pos + 8:pos + 8 + n])
        pos += 12 + n
    bpp = ch * depth // 8
    raw = _unfilter(zlib.decompress(b"".join(idat)), h, w * bpp, bpp)
    arr = np.frombuffer(raw, dtype=">u2" if depth == 16 else np.uint8).reshape(h, w, ch)
    return arr.astype(np.float64) / (65535.0 if depth == 16 else 255.0)


def pil_mode(path):
    try:
        from PIL import Image
    except ImportError:
        return None
    with Image.open(path) as im:
        return im.mode


def grid_means(px, grid=GRID):
    """Block means of a (h, w, c) 0..1 array on a cols x rows grid -> (rows, cols, c)."""
    import numpy as np
    h, w, c = px.shape
    cols, rows = grid
    ys = np.linspace(0, h, rows + 1).astype(int)
    xs = np.linspace(0, w, cols + 1).astype(int)
    return np.array([[px[ys[r]:ys[r + 1], xs[k]:xs[k + 1]].reshape(-1, c).mean(0) for k in range(cols)]
                     for r in range(rows)])


def grid_encode(grid):
    """A (rows, cols, c) 0..1 grid -> {"shape", "u16"}: uint16 little-endian (1/65535 steps), base64."""
    import base64
    import numpy as np
    q = np.clip(np.rint(grid * 65535.0), 0, 65535).astype("<u2")
    return {"shape": list(q.shape), "u16": base64.b64encode(q.tobytes()).decode("ascii")}


def grid_decode(entry):
    import base64
    import numpy as np
    return np.frombuffer(base64.b64decode(entry["u16"]), dtype="<u2").reshape(entry["shape"]).astype(np.float64) / 65535.0


def ssim(a, b, win=7):
    """Mean SSIM of two (h, w, c) 0..1 arrays (uniform win x win window, every channel, data range 1)."""
    import numpy as np
    win = max(1, min(win, a.shape[0], a.shape[1]))
    c1, c2 = 0.01 ** 2, 0.03 ** 2

    def box(x):
        s = np.cumsum(np.cumsum(np.pad(x, ((1, 0), (1, 0), (0, 0))), 0), 1)
        return (s[win:, win:] - s[:-win, win:] - s[win:, :-win] + s[:-win, :-win]) / (win * win)
    mu_a, mu_b = box(a), box(b)
    va = box(a * a) - mu_a ** 2
    vb = box(b * b) - mu_b ** 2
    cov = box(a * b) - mu_a * mu_b
    s = ((2 * mu_a * mu_b + c1) * (2 * cov + c2)) / ((mu_a ** 2 + mu_b ** 2 + c1) * (va + vb + c2))
    return float(s.mean())


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------------ render.json (V1 keys)
TYPES = {"str": str, "int": int, "number": (int, float), "bool": bool, "list": list, "dict": dict,
         "str|null": (str, type(None)), "list|null": (list, type(None)), "dict|null": (dict, type(None)),
         "int|null": (int, type(None))}


# render.json of `blender.py render <shot3d.json>` (scene.py) at the V1 baseline (main cb025f3, Blender 5.3): every key
# and its type. v1.6.0 wrote tool .. mp4; dof, checks and the preset/LOD/mist keys came after it, before V2.
RENDER_JSON_KEYS = {
    "tool": "str", "spec": "str", "spec_sha256": "str", "blender": "str", "engine": "str", "device": "str",
    "look": "str", "size": "list", "fps": "number", "frame_count": "int", "frames": "list", "preview": "bool",
    "samples": "int", "seed": "int", "passes": "list", "depth_range": "list", "masks": "list", "camera": "str",
    "seconds_per_frame": "list", "mean_seconds_per_frame": "number", "total_seconds": "number", "mp4": "dict|null",
    "dof": "dict|null", "checks": "dict", "preset": "str|null", "render_size": "list", "spec_size": "list",
    "preset_skipped": "list", "lod": "dict|null", "mist": "dict|null",
}


def check_render_json(info, keys):
    """Problems of a render.json dict against the V1 keys {name: type name} -> list of 'key: why' (empty = ok)."""
    bad = []
    for k, t in keys.items():
        if k not in info:
            bad.append(f"{k}: missing")
        elif not isinstance(info[k], TYPES[t]) or (t in ("int", "number") and isinstance(info[k], bool)):
            bad.append(f"{k}: {type(info[k]).__name__}, {t} expected")
    return bad


# ------------------------------------------------------------------ render one case
def tmp_root():
    root = Path(os.environ.get("FILM_GOLDEN_TMP") or helpers.REPO / "out" / "_golden_tmp")
    root.mkdir(parents=True, exist_ok=True)
    return root


def render_case(name, out, timeout=1800):
    """Run blender.py for CASES[name] into `out` (must not exist). -> (returncode, log tail)."""
    case = CASES[name]
    spec = str(DEMO / case["spec"])
    args = [a.replace("{spec}", spec) for a in case["args"]] + ["--out", str(out)]
    env = dict(os.environ)
    env.setdefault("FILM_BLENDER_DEVICE", "OPTIX")
    env.setdefault("FILM_AGENT", "golden-v1")
    r = subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace", env=env)
    return r.returncode, (r.stdout[-3000:] + r.stderr[-3000:])


def outputs(folder):
    """Relative paths ('/'-separated) of every output file of a render folder."""
    folder = Path(folder)
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")
                  if p.is_file() and p.name not in IGNORED and not any(s.startswith(".work-") for s in p.parts))


def describe(path, with_stats=False):
    """The golden entry of one output file."""
    p = Path(path)
    entry = {"bytes": p.stat().st_size, "sha256": sha256(p)}
    if p.suffix.lower() == ".png":
        w, h, depth, ctype = png_header(p)
        entry.update(size=[w, h], bit_depth=depth, color_type=ctype, mode=pil_mode(p))
        if with_stats:
            px = png_pixels(p)
            entry["mean"] = [round(float(v), 6) for v in px.reshape(-1, px.shape[2]).mean(0)]
            entry["grid"] = grid_encode(grid_means(px))
    return entry


def compare_files(a, b):
    """How far two renders of the same file are: same bytes, same pixels, SSIM, max |difference| (0..1)."""
    import numpy as np
    res = {"same_bytes": Path(a).read_bytes() == Path(b).read_bytes()}
    if Path(a).suffix.lower() != ".png":
        return res
    if res["same_bytes"]:
        res.update(same_pixels=True, ssim=1.0, max_abs=0.0, diff_pixels=0)
        return res
    pa, pb = png_pixels(a), png_pixels(b)
    if pa.shape != pb.shape:
        res.update(same_pixels=False, shape=[list(pa.shape), list(pb.shape)])
        return res
    d = np.abs(pa - pb)
    dp = d.max(axis=2)
    ga, gb = grid_q(pa), grid_q(pb)
    res.update(same_pixels=bool(d.max() == 0), ssim=round(ssim(pa, pb), 7), max_abs=round(float(d.max()), 6),
               mean_abs=round(float(d.mean()), 8), diff_pixels=int((dp > 0).sum()),
               visible_diff_pixels=int((dp > DIFF_EPS).sum()),
               big_diff_pixels=int((dp > BIG_DIFF).sum()), pixels=int(dp.size),
               grid_max_abs=round(float(np.abs(ga - gb).max()), 6), grid_mean_abs=round(float(np.abs(ga - gb).mean()), 8))
    return res


DIFF_EPS = 0.5 / 255            # a pixel differs: by one 8-bit step or more (16-bit last-bit noise does not count)
BIG_DIFF = 2.5 / 255            # a pixel "really" differs: more than 2 steps of 8 bits


def grid_q(px):
    """The grid fingerprint as stored (quantized to 1/65535), so a frame and its golden compare without rounding noise."""
    return grid_decode(grid_encode(grid_means(px)))


# ------------------------------------------------------------------ --measure / --update
WORST = {"ssim": min, "max_abs": max, "mean_abs": max, "diff_pixels": max, "visible_diff_pixels": max,
         "big_diff_pixels": max,
         "grid_max_abs": max, "grid_mean_abs": max}


def measure(root, names, runs=2):
    """Render every case `runs` times (a, b, c, ...) and compare each run with run a, file by file."""
    root = Path(root)
    old = root / "determinism.json"
    report = json.loads(old.read_text(encoding="utf-8")) if old.is_file() else {"cases": {}}
    report["machine"] = machine()
    letters = "abcdefgh"[:runs]
    for run in letters:
        for name in names:
            out = root / run / name
            if out.exists():
                print(f"golden: {out} exists, kept")
                continue
            t0 = time.time()
            rc, tail = render_case(name, out)
            print(f"golden: {run}/{name} exit {rc} ({time.time() - t0:.0f} s)", flush=True)
            if rc != 0:
                print(tail, file=sys.stderr)
                return 1
    for name in names:
        a = root / "a" / name
        fa = outputs(a)
        files = {rel: {"runs": len(letters), "same_bytes": True} for rel in fa}
        for run in letters[1:]:
            b = root / run / name
            fb = outputs(b)
            for rel in sorted(set(fa) | set(fb)):
                if rel not in fa or rel not in fb:
                    files.setdefault(rel, {})["only_in"] = "a" if rel in fa else run
                    continue
                f = files[rel]
                if rel.endswith(".json"):
                    f["json"] = True
                    f["same_bytes"] = f["same_bytes"] and (a / rel).read_bytes() == (b / rel).read_bytes()
                    continue
                c = compare_files(a / rel, b / rel)
                f["same_bytes"] = f["same_bytes"] and c["same_bytes"]
                if not c["same_bytes"]:
                    f.setdefault("differs_in", []).append(run)
                for k, pick in WORST.items():
                    if k in c:
                        f[k] = pick(f[k], c[k]) if k in f else c[k]
                if "pixels" in c:
                    f["pixels"] = c["pixels"]
        report["cases"][name] = files
        same = sum(1 for f in files.values() if f.get("same_bytes"))
        print(f"golden: {name}: {same}/{len(files)} files the same bytes in {len(letters)} runs")
        for rel, f in files.items():
            if not f.get("same_bytes") and not f.get("json"):
                print(f"  {rel}: {f}")
    report["cases"] = {k: report["cases"][k] for k in CASES if k in report["cases"]}
    (root / "determinism.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return 0


def machine():
    info = {"os": sys.platform}
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=30)
        info["gpu"] = r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.SubprocessError):
        info["gpu"] = None
    return info


def golden_text(gold):
    """v1.json text: indented, but every list of numbers (size, mean, a grid row of cells) on one line."""
    def flat(x, depth=0):
        return isinstance(x, (int, float, str)) or (isinstance(x, list) and depth < 2 and all(flat(v, depth + 1) for v in x))

    def dump(x, ind):
        pad = " " * ind
        if isinstance(x, dict) and x:
            body = ",\n".join(f"{pad} {json.dumps(k, ensure_ascii=False)}: {dump(v, ind + 1)}" for k, v in x.items())
            return "{\n" + body + "\n" + pad + "}"
        if isinstance(x, list) and x and not flat(x):
            return "[\n" + ",\n".join(f"{pad} {dump(v, ind + 1)}" for v in x) + "\n" + pad + "]"
        return json.dumps(x, ensure_ascii=False, separators=(", ", ": "))
    return dump(gold, 0) + "\n"


# Passes seen off by a few pixels in some run even when the runs of one --measure matched (the first measure of
# 2026-12-01 had EEVEE normal/line bit-exact in A and B; a third render flipped 7 + 8 edge pixels of frame 2).
ALWAYS_STATS = {name: {"normal", "line"} for name in CASES}


def pass_of(rel):
    """The pass a file belongs to: beauty, depth, normal, line, mask (all assets), or the file (lookbook)."""
    return rel.split("/")[0] if "/" in rel else rel


def update(root):
    root = Path(root)
    det = json.loads((root / "determinism.json").read_text(encoding="utf-8"))
    missing = sorted(set(CASES) - set(det["cases"]))
    if missing:
        sys.exit(f"--update needs every case measured; missing: {', '.join(missing)}")
    old = json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.is_file() else {}
    gold = {"version": 1, "issue": 131,
            "note": "tests/test_golden_v1.py: how it compares and how to update it on purpose",
            "machine": det.get("machine") or machine(), "thresholds": old.get("thresholds") or THRESHOLDS,
            "render_json_keys": old.get("render_json_keys") or RENDER_JSON_KEYS, "cases": {}}
    for name, case in CASES.items():
        a = root / "a" / name
        rj = a / "render.json"
        files = {}
        # a pass is bit-exact only when every frame of it was in every run: one frame off -> the whole folder is
        # `stats` (a line frame matched in one run and not in the next: classifying frame by frame would be flaky)
        loose = {pass_of(r) for r, m in det["cases"][name].items() if r.endswith(".png") and not m.get("same_bytes")}
        loose |= ALWAYS_STATS.get(name, set())
        for rel in outputs(a):
            if rel.endswith(".json"):
                continue
            m = det["cases"][name].get(rel) or {}
            rule = "stats" if pass_of(rel) in loose else "bytes"
            if rel.endswith(".mp4"):
                rule = "mp4" if m.get("same_bytes") else "exists"
            e = describe(a / rel, with_stats=(rule == "stats"))
            e["compare"] = rule
            if rule == "mp4":
                e["encoder"] = (json.loads(rj.read_text(encoding="utf-8")).get("mp4") or {}).get("encoder")
            if rule == "stats":
                e["measured"] = {k: m.get(k) for k in ("runs", *WORST) if m.get(k) is not None}
                loose_th = file_thresholds(m, gold["thresholds"])
                if loose_th:
                    e["thresholds"] = loose_th
            files[rel] = e
        entry = {"spec": case["spec"], "spec_sha256": sha256(DEMO / case["spec"]), "args": case["args"],
                 "files": files}
        if rj.is_file():
            info = json.loads(rj.read_text(encoding="utf-8"))
            entry["render_json"] = {k: info.get(k) for k in KEPT}
            gold["blender"] = info.get("blender")
        else:
            lb = json.loads((a / "lookbook.json").read_text(encoding="utf-8"))
            entry["lookbook_json"] = {"frame": lb["frame"], "size": lb["size"],
                                      "looks": {k: v["engine"] for k, v in lb["looks"].items()}}
        gold["cases"][name] = entry
    GOLDEN_DIR.mkdir(exist_ok=True)
    GOLDEN.write_text(golden_text(gold), encoding="utf-8", newline="\n")
    print(f"golden: wrote {GOLDEN}")
    ref = ref_root()
    if ref.exists():
        shutil.rmtree(ref)
    shutil.copytree(root / "a", ref, ignore=shutil.ignore_patterns("*.mp4", ".film-claim"))
    print(f"golden: reference frames (not committed) -> {ref}")
    return 0


# Measured 2026-12-01 (RTX 5070 Ti, driver 610.88, Blender 5.3, 960x540): run-to-run noise of the `stats` passes vs
# a real change as small as the next frame of a slow push-in (12 fps). The value used sits between the two.
THRESHOLDS = {
    # always (32x18 grid fingerprint of v1.json, block means 0..1, every channel)
    "grid_max_abs": 0.002,      # largest block difference: noise <= 0.0008 (EEVEE edge flips), next frame >= 0.0028
    "grid_mean_abs": 0.00001,   # mean block difference: noise <= 1e-6, next frame >= 2.2e-5
    "mean_max_abs": 0.001,      # full-frame mean per channel
    # with the reference frames of the last --update on this PC (ref_root(), not in the repo)
    "ssim_full_min": 0.999,     # full-frame SSIM: noise >= 0.999998
    "diff_frac_max": 0.001,     # share of pixels off by >= one 8-bit step: noise <= 0.00018 (94 of 518400), next
                                # frame of a stats pass >= 0.012 (16-bit normal: 1-LSB noise on 0.09 % of pixels, ignored)
    "big_diff_frac_max": 0.0001,  # ... by more than 2 steps of 8 bits: noise <= 0.000012, next frame >= 0.00033
}


# A `stats` file whose measured run-to-run noise comes within 2x of a global threshold gets its own, looser value
# (v1.json files.<rel>.thresholds; 2x the noise). Since #185 (OIDN on the GPU) Cycles beauty flips ~3-8 % of the
# pixels by one 8-bit step and its grid mean moves ~1.8e-5 run to run (OIDN on the CPU: ~0.02 %). The caps keep a
# real change caught: grid_max_abs and big_diff_frac_max stay under the next frame of a slow push-in (0.0028, 0.00033)
# and SSIM at 0.998 or more -- a loosened file is still checked by those.
LOOSEN_CAPS = {"diff_frac_max": 0.25, "grid_mean_abs": 0.0001, "grid_max_abs": 0.0025, "big_diff_frac_max": 0.0003,
               "mean_max_abs": 0.001}
SSIM_FLOOR = 0.998


def ceil2(x):
    """x rounded up to 2 significant digits (0.15402 -> 0.16)."""
    from decimal import ROUND_CEILING, Decimal
    d = Decimal(repr(x))
    return float(d.quantize(Decimal(1).scaleb(d.adjusted() - 1), rounding=ROUND_CEILING)) if x > 0 else 0.0


def file_thresholds(m, th):
    """Per-file thresholds from the measured noise m of one `stats` file (determinism.json) -> {} when the global
    ones keep a 2x margin. Raises SystemExit when even the cap is under 2x the noise (the pass is too noisy to
    guard: look at it before updating)."""
    px = m.get("pixels") or 0
    noise = {"diff_frac_max": m.get("visible_diff_pixels", 0) / px if px else 0.0,
             "big_diff_frac_max": m.get("big_diff_pixels", 0) / px if px else 0.0,
             "grid_mean_abs": m.get("grid_mean_abs") or 0.0, "grid_max_abs": m.get("grid_max_abs") or 0.0}
    out = {}
    for k, v in noise.items():
        if 2 * v > th[k]:
            if 2 * v > LOOSEN_CAPS[k]:
                raise SystemExit(f"golden: run-to-run {k} noise {v:.6g} is over half its cap {LOOSEN_CAPS[k]}")
            out[k] = ceil2(2 * v)
    if m.get("ssim") is not None and 1 - 2 * (1 - m["ssim"]) < th["ssim_full_min"]:
        want = 1 - 2 * (1 - m["ssim"])
        if want < SSIM_FLOOR:
            raise SystemExit(f"golden: run-to-run SSIM {m['ssim']} is under {(1 + SSIM_FLOOR) / 2}")
        out["ssim_full_min"] = round(want - 0.00005, 4)
    return out


def ref_root():
    """Reference frames of the last --update (not in the repo): $FILM_GOLDEN_REF, else out/_golden_ref/v1 of the main
    checkout (worktrees share it)."""
    env = os.environ.get("FILM_GOLDEN_REF")
    if env:
        return Path(env)
    try:
        r = subprocess.run(["git", "-C", str(helpers.REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                           capture_output=True, text=True, timeout=30)
        main = Path(r.stdout.strip()).parent if r.returncode == 0 and r.stdout.strip() else helpers.REPO
    except (OSError, subprocess.SubprocessError):
        main = helpers.REPO
    return main / "out" / "_golden_ref" / "v1"


KEPT = ("engine", "look", "size", "fps", "frame_count", "frames", "preview", "samples", "seed", "passes",
        "depth_range", "masks", "camera", "render_size", "spec_size")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--measure", metavar="DIR", help="render every case twice into DIR/a, DIR/b; DIR/determinism.json")
    g.add_argument("--update", metavar="DIR", help="write tests/golden/v1.json from a --measure DIR")
    ap.add_argument("--cases", default="", help="--measure: comma list of cases (default all)")
    ap.add_argument("--runs", type=int, default=3, help="--measure: renders of each case (2..8, default 3)")
    a = ap.parse_args(argv)
    if a.measure:
        names = [c for c in a.cases.split(",") if c] or list(CASES)
        bad = [c for c in names if c not in CASES]
        if bad:
            ap.error(f"unknown case {bad[0]} (one of {', '.join(CASES)})")
        if not 2 <= a.runs <= 8:
            ap.error("--runs: 2..8")
        return measure(a.measure, names, a.runs)
    return update(a.update)


# ------------------------------------------------------------------ tests
# The V1 pass formats (tools/blender/README.md "Đầu ra"): folder -> (bit depth, PNG colour type).
PASS_FORMATS = {"beauty": (8, 2), "depth": (16, 0), "normal": (16, 2), "line": (8, 0), "mask": (8, 0)}
# What the readers of render.json use (grade.py: fps, depth_range; bundle/check_episode/review: frames, size, engine).
READ_KEYS = ("fps", "depth_range", "frames", "size", "engine", "device", "passes", "masks", "mp4", "spec_sha256")


def load_golden():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def golden_gpu():
    """(Blender path, why) when this PC can run the golden renders: Blender found and nvidia-smi lists a GPU."""
    bl = helpers.load("blender/blender.py", "film_blender_cli_golden")
    path, why = bl.find()
    if not path:
        return None, f"Blender not found ({why})"
    if not shutil.which("nvidia-smi"):
        return None, "no nvidia-smi (renders run on an NVIDIA GPU only, #115)"
    try:
        r = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"nvidia-smi failed ({e})"
    if r.returncode != 0 or "GPU" not in r.stdout:
        return None, "nvidia-smi lists no GPU"
    return path, ""


class TestGoldenFile(unittest.TestCase):
    """tests/golden/v1.json itself: no Blender needed."""

    def setUp(self):
        self.g = load_golden()

    def test_cases_and_args_match(self):
        self.assertEqual(set(self.g["cases"]), set(CASES), "a case was added/removed: --measure + --update")
        for name, case in CASES.items():
            self.assertEqual(self.g["cases"][name]["args"], case["args"], name)
            self.assertEqual(self.g["cases"][name]["spec"], case["spec"], name)

    def test_demo_specs_unchanged(self):
        for name, case in CASES.items():
            self.assertEqual(sha256(DEMO / case["spec"]), self.g["cases"][name]["spec_sha256"],
                             f"tools/blender/demo/{case['spec']} changed: re-measure and update the golden on purpose "
                             f"(tests/test_golden_v1.py docstring)")

    def test_entries_follow_the_v1_pass_contract(self):
        th = self.g["thresholds"]
        self.assertGreaterEqual(th["ssim_full_min"], 0.999)
        for name, case in self.g["cases"].items():
            files = case["files"]
            self.assertTrue(files, name)
            for rel, e in files.items():
                with self.subTest(case=name, file=rel):
                    self.assertIn(e["compare"], ("bytes", "stats", "mp4", "exists"))
                    self.assertRegex(e["sha256"], r"^[0-9a-f]{64}$")
                    self.assertGreater(e["bytes"], 0)
                    if not rel.endswith(".png"):
                        self.assertEqual(rel, "beauty.mp4")
                        self.assertIn(e["compare"], ("mp4", "exists"))
                        if e["compare"] == "mp4":
                            self.assertNotIn("sha256_without_date", e, "#180: the mp4 compares its plain sha256")
                            self.assertIn(e["encoder"], ("blender", "ffmpeg"))
                        continue
                    self.assertIn(e["compare"], ("bytes", "stats"))
                    top = rel.split("/")[0]
                    want = PASS_FORMATS.get(top, (8, 2))                 # lookbook: <look>.png, beauty format
                    self.assertEqual((e["bit_depth"], e["color_type"]), want, f"{rel}: V1 format of {top}")
                    if case["args"][0] == "render":
                        self.assertEqual(e["size"], case["render_json"]["size"])
                    if e["compare"] == "stats":
                        ch = CHANNELS[e["color_type"]]
                        self.assertEqual(len(e["mean"]), ch)
                        self.assertEqual(e["grid"]["shape"], [GRID[1], GRID[0], ch])
                        self.assertEqual(grid_decode(e["grid"]).shape, (GRID[1], GRID[0], ch))
                        for k, v in (e.get("thresholds") or {}).items():        # looser only, never past the caps
                            if k == "ssim_full_min":
                                self.assertGreaterEqual(v, SSIM_FLOOR)
                                self.assertLess(v, th[k])
                            else:
                                self.assertLessEqual(v, LOOSEN_CAPS[k], k)
                                self.assertGreater(v, th[k], k)
                    else:
                        self.assertNotIn("thresholds", e)
            if case["args"][0] == "render":
                rj = case["render_json"]
                for p in rj["passes"]:
                    if p == "mask":
                        for asset in rj["masks"]:
                            self.assertTrue(any(r.startswith(f"mask/{asset}/") for r in files), (name, asset))
                    else:
                        self.assertTrue(any(r.startswith(p + "/") for r in files), (name, p))

    def test_png_tools(self):
        """The 16-bit reader and the measures on a tiny PNG written here (Pillow cannot read 16-bit RGB)."""
        import numpy as np
        rng = np.random.default_rng(1)
        a = rng.integers(0, 65535, size=(5, 7, 3), dtype=np.uint16)
        tmp = Path(tempfile.mkdtemp(prefix="film-golden-", dir=tmp_root()))
        try:
            for ft in range(5):                                     # every PNG filter type
                rows, prev = [], np.zeros(7 * 6, dtype=np.int64)
                for y in range(5):
                    cur = np.frombuffer(a[y].astype(">u2").tobytes(), dtype=np.uint8).astype(np.int64)
                    left = np.concatenate([np.zeros(6, np.int64), cur[:-6]])
                    upleft = np.concatenate([np.zeros(6, np.int64), prev[:-6]])
                    if ft == 0:
                        f = cur
                    elif ft == 1:
                        f = cur - left
                    elif ft == 2:
                        f = cur - prev
                    elif ft == 3:
                        f = cur - (left + prev) // 2
                    else:
                        p = left + prev - upleft
                        pa, pb, pc = abs(p - left), abs(p - prev), abs(p - upleft)
                        f = cur - np.where((pa <= pb) & (pa <= pc), left, np.where(pb <= pc, prev, upleft))
                    rows.append(bytes([ft]) + bytes((f & 255).astype(np.uint8)))
                    prev = cur

                def chunk(t, d):
                    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
                png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 7, 5, 16, 2, 0, 0, 0))
                       + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))
                p = tmp / f"f{ft}.png"
                p.write_bytes(png)
                self.assertEqual(png_header(p), (7, 5, 16, 2))
                np.testing.assert_allclose(png_pixels(p), a / 65535.0, err_msg=f"filter {ft}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        x = rng.random((18, 32, 3))
        self.assertAlmostEqual(ssim(x, x), 1.0, places=9)
        self.assertLess(ssim(x, rng.random((18, 32, 3))), 0.5)
        self.assertEqual(grid_means(x).shape, (GRID[1], GRID[0], 3))
        g = grid_means(x)
        self.assertLess(abs(grid_decode(grid_encode(g)) - g).max(), 1 / 65535)


class TestRenderJsonKeys(unittest.TestCase):
    """The V1 keys of render.json are still all there (V2 only adds keys, spec 2.1): no Blender needed."""

    def setUp(self):
        self.keys = load_golden()["render_json_keys"]
        self.sample = json.loads(SAMPLE.read_text(encoding="utf-8"))

    def test_sample_has_every_v1_key(self):
        self.assertEqual(check_render_json(self.sample, self.keys), [])

    def test_keys_cover_what_the_readers_use(self):
        for k in READ_KEYS:
            self.assertIn(k, self.keys)

    def test_validator_catches_a_missing_or_retyped_key(self):
        for k in self.keys:
            info = dict(self.sample)
            del info[k]
            self.assertEqual(check_render_json(info, self.keys), [f"{k}: missing"])
        info = dict(self.sample, fps="12", size=None, preview=1)
        self.assertEqual(sorted(b.split(":")[0] for b in check_render_json(info, self.keys)),
                         ["fps", "preview", "size"])
        self.assertEqual(check_render_json(dict(self.sample, v2_extra={"profile": "x"}), self.keys), [],
                         "V2 adds keys: allowed")

    def test_sample_has_no_user_paths(self):
        self.assertFalse(re.search(r"[A-Za-z]:\\\\|/home/|/Users/|\\\\Users\\\\", SAMPLE.read_text(encoding="utf-8")))


def case_problems(g, name, out, note=print):
    """What differs between the render folder `out` of case `name` and the golden g -> list of lines (empty = same)."""
    import numpy as np
    gold = g["cases"][name]
    got = sorted(r for r in outputs(out) if not r.endswith(".json"))
    if got != sorted(gold["files"]):
        return [f"output files changed: new {sorted(set(got) - set(gold['files']))}, "
                f"missing {sorted(set(gold['files']) - set(got))}"]
    bad = []
    for rel, e in gold["files"].items():
        p = out / rel
        th = dict(g["thresholds"], **(e.get("thresholds") or {}))         # a noisy file's own (file_thresholds)
        if e["compare"] in ("exists", "mp4"):
            if p.stat().st_size == 0:
                bad.append(f"{rel}: empty")
            enc = (json.loads((out / "render.json").read_text(encoding="utf-8")).get("mp4") or {}).get("encoder")
            if e["compare"] == "mp4" and enc == e["encoder"] and sha256(p) != e["sha256"]:
                bad.append(f"{rel}: bytes differ (sha256), encoder {enc}")
            continue
        w, h, depth, ctype = png_header(p)
        if ([w, h], depth, ctype) != (e["size"], e["bit_depth"], e["color_type"]):
            bad.append(f"{rel}: {w}x{h} {depth}-bit type {ctype}, golden {e['size']} {e['bit_depth']}-bit "
                       f"type {e['color_type']}")
            continue
        mode = pil_mode(p)
        if mode and e.get("mode") and mode != e["mode"]:
            bad.append(f"{rel}: PIL mode {mode}, golden {e['mode']}")
        if e["compare"] == "bytes":
            if sha256(p) != e["sha256"]:
                bad.append(f"{rel}: bytes differ (sha256), golden is bit-exact on this machine")
            continue
        px = png_pixels(p)
        gd = np.abs(grid_q(px) - grid_decode(e["grid"]))
        dmean = float(np.abs(px.reshape(-1, px.shape[2]).mean(0) - np.array(e["mean"])).max())
        if gd.max() > th["grid_max_abs"] or gd.mean() > th["grid_mean_abs"] or dmean > th["mean_max_abs"]:
            bad.append(f"{rel}: grid max |d| {gd.max():.5f} (max {th['grid_max_abs']}), grid mean |d| "
                       f"{gd.mean():.7f} (max {th['grid_mean_abs']}), frame mean |d| {dmean:.5f} "
                       f"(max {th['mean_max_abs']})")
        ref = ref_root() / name / rel
        if ref.is_file() and sha256(ref) == e["sha256"]:           # the reference frame of this golden
            rp = png_pixels(ref)
            dp = np.abs(px - rp).max(axis=2)
            fs, frac, big = ssim(px, rp), float((dp > DIFF_EPS).mean()), float((dp > BIG_DIFF).mean())
            if fs < th["ssim_full_min"] or frac > th["diff_frac_max"] or big > th["big_diff_frac_max"]:
                bad.append(f"{rel}: SSIM {fs:.6f} (min {th['ssim_full_min']}), {frac:.5%} pixels differ (max "
                           f"{th['diff_frac_max']:.3%}), {big:.5%} by > 2/255 (max {th['big_diff_frac_max']:.3%}),"
                           f" largest {dp.max():.4f}")
        else:
            note(f"  golden {name}/{rel}: no reference frame at {ref}: grid fingerprint only")
    if "render_json" in gold:
        info = json.loads((out / "render.json").read_text(encoding="utf-8"))
        bad += [f"render.json {b}" for b in check_render_json(info, g["render_json_keys"])]
        for k, v in gold["render_json"].items():
            if info.get(k) != v:
                bad.append(f"render.json {k}: {info.get(k)!r}, golden {v!r}")
    else:
        lb = json.loads((out / "lookbook.json").read_text(encoding="utf-8"))
        looks = {k: v["engine"] for k, v in lb["looks"].items()}
        if (lb["frame"], lb["size"], looks) != tuple(gold["lookbook_json"][k] for k in ("frame", "size", "looks")):
            bad.append(f"lookbook.json: frame {lb['frame']} size {lb['size']} looks {looks}, golden "
                       f"{gold['lookbook_json']}")
    return bad


BLENDER, _WHY = golden_gpu()


@unittest.skipUnless(BLENDER, _WHY)
class TestGoldenRender(unittest.TestCase):
    """Render every case on this PC and compare with tests/golden/v1.json (the lab PC: Windows, Blender, NVIDIA)."""

    @classmethod
    def setUpClass(cls):
        cls.g = load_golden()
        here = machine().get("gpu") or ""
        made = (cls.g.get("machine") or {}).get("gpu") or ""
        if here.split(",")[0].strip() != made.split(",")[0].strip() and not os.environ.get("FILM_GOLDEN_FORCE"):
            raise unittest.SkipTest(f"golden made on {made!r}, this PC has {here!r} (FILM_GOLDEN_FORCE=1 to compare)")
        cls.root = Path(tempfile.mkdtemp(prefix="golden-", dir=tmp_root()))
        cls.where = f"Blender {cls.g.get('blender')} / GPU {made!r} in the golden; this PC: GPU {here!r}"

    @classmethod
    def tearDownClass(cls):
        try:
            cls.root.rmdir()                       # only when every case passed (each removes its folder)
        except OSError:
            print(f"\n  golden: failed renders kept in {cls.root}")

    def check_case(self, name):
        out = self.root / name
        t0 = time.time()
        rc, tail = render_case(name, out)
        self.assertEqual(rc, 0, tail)
        print(f"\n  golden {name}: {time.time() - t0:.0f} s")
        bad = case_problems(self.g, name, out)
        self.assertFalse(bad, f"{name} differs from tests/golden/v1.json ({self.where}); renders kept in {out}:\n  "
                         + "\n  ".join(bad))
        shutil.rmtree(out, ignore_errors=True)


for _name in CASES:
    setattr(TestGoldenRender, "test_" + _name.replace("-", "_"), lambda self, n=_name: self.check_case(n))


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] in ("--measure", "--update", "-h", "--help"):
    sys.exit(main())
elif __name__ == "__main__":
    unittest.main()
