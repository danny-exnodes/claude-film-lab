"""Fakes shared by the fast-pipeline tests (issues #108-#110): a Blender that understands scene.py, blendscene.py and
scenetools.py argv, and an ffmpeg that encodes/joins/counts 'frames=N' files. Nothing renders, nothing is paid."""
import json, os, sys, unittest
from pathlib import Path
from unittest import mock

import helpers

BL = helpers.TOOLS / "blender"

FAKE_BLENDER = r'''
import json, os, struct, sys, time, zlib, random, math
argv = sys.argv[1:]
with open(os.environ["FAKE_BLENDER_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(argv) + "\n")
if argv == ["--version"]:
    print("Blender 5.3.0 (fake)"); sys.exit(0)
if os.environ.get("FAKE_BLENDER_FAIL") == "early":
    print("Error: Python: Traceback", flush=True); sys.exit(1)
script = os.path.basename(argv[argv.index("-P") + 1]) if "-P" in argv else ""
rest = argv[argv.index("--") + 1:] if "--" in argv else []
opt, i = {}, 0
FLAGS = {"preview", "no-dof", "scene-mode", "mask-only", "keep-engine"}
while i < len(rest):
    k = rest[i][2:]
    if k in FLAGS:
        opt[k] = True; i += 1
    else:
        opt[k] = rest[i + 1]; i += 2
import importlib.util
def load(name):
    sp = importlib.util.spec_from_file_location("fake_" + name, os.path.join(os.environ["FAKE_TOOLS"], name + ".py"))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
rp = load("render_presets")

def in_subject(x, y, w, h):                  # the fake subject: a centred box, w/4 x h/4
    return 3 * w // 8 <= x < 5 * w // 8 and 3 * h // 8 <= y < 5 * h // 8

def png(path, w, h, seed, frame, noise, black_subject=False, mask=False):
    rnd = random.Random(seed * 1000 + frame)
    rows = []
    if w * h > 20000:                        # big frames (upscale tests): flat grey, fast
        rows = [b"\x00" + bytes((128,)) * (3 * w)] * h
    for y in (range(h) if not rows else ()):
        row = bytearray([0])
        for x in range(w):
            v = 128 + 60 * math.sin((x + frame * 0.7) * 0.45) * math.cos(y * 0.37) + rnd.gauss(0, noise)
            v = max(0, min(255, int(v)))
            if mask:
                v = 255 if in_subject(x, y, w, h) else 0
            elif black_subject and in_subject(x, y, w, h):
                v = 0
            row += bytes((v, v, v))
        rows.append(bytes(row))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))

def frames_of(text, first, last):
    if not text:
        return list(range(first, last + 1))
    out = []
    for part in text.split(","):
        if ":" in part:
            a, b = map(int, part.split(":")); out += list(range(a, b + 1))
        else:
            out.append(int(part))
    return out

if script == "scenetools.py":
    task, res = opt["task"], opt["result"]
    if task == "info":
        a, b = map(int, os.environ.get("FAKE_BLEND_RANGE", "1:6").split(":"))
        w, h = map(int, os.environ.get("FAKE_BLEND_SIZE", "64x36").split("x"))
        r = {"task": "info", "frame_start": a, "frame_end": b, "fps": 24.0, "size": [w, h], "engine": "CYCLES",
             "camera": opt.get("camera", "Camera"), "cameras": ["Camera"]}
    elif task == "inspect":
        r = json.loads(os.environ.get("FAKE_INSPECT", '{"warnings": [], "info": [], "hosts": [], "mist": []}'))
    elif task == "lod-check":
        r = json.loads(os.environ.get("FAKE_LODCHECK", '{"pairs": 2, "swaps": 0, "random_id_changed": 0, "missing": 0, "frames": []}'))
    else:
        open(opt["out"], "wb").write(b"BLENDER-fake")
        r = {"task": "lod-fix", "out": opt["out"], "lod": {"applied": "path", "hosts": ["grass"]},
             "stable_random": {"GN": 2}, "materials": {"leaf": 1}, "skipped": []}
    json.dump(r, open(res, "w"))
    print("film-blender: %s done" % task, flush=True)
    sys.exit(0)

presets_data = rp.load(opt["presets-file"]) if "presets-file" in opt else None
preset = rp.get(opt["preset"], presets_data) if "preset" in opt else None
pname = preset["name"] if preset else "none"
if script == "blendscene.py":
    a, b = map(int, os.environ.get("FAKE_BLEND_RANGE", "1:6").split(":"))
    W, H = map(int, os.environ.get("FAKE_BLEND_SIZE", "64x36").split("x"))
    if "size" in opt:
        W, H = map(int, opt["size"].split("x"))
    frames, fps = frames_of(opt.get("frames"), a, b), 24
    passes, engine = [], (preset or {}).get("engine") or "cycles"
else:
    sp = importlib.util.spec_from_file_location("fake_spec", os.path.join(os.environ["FAKE_TOOLS"], "spec.py"))
    spec = importlib.util.module_from_spec(sp); sp.loader.exec_module(spec)
    data, errors = spec.load(opt["spec"])
    assert not errors, errors
    shot = spec.normalize(data)
    W, H, fps, n = spec.timeline(shot, opt.get("preview", False))
    if "size" in opt:
        W, H = map(int, opt["size"].split("x"))
    frames = spec.parse_frames(opt["frames"], n) if "frames" in opt else list(range(1, n + 1))
    passes = shot["passes"] if "passes" not in opt else ([] if opt["passes"] == "none" else opt["passes"].split(","))
    engine = opt.get("engine", shot["engine"])
spec_size = (W, H)
if preset:
    W, H = rp.render_size(preset, (W, H))
print(f"film-blender: scene built: {W}x{H} {fps} fps, {len(frames)} frames, engine {engine}", flush=True)
if os.environ.get("FAKE_BLENDER_FAIL") == "render":
    print("CUDA error", flush=True); sys.exit(1)
noise = json.loads(os.environ.get("FAKE_NOISE", "{}")).get(pname, 1.0)
spf = json.loads(os.environ.get("FAKE_TIMES", "{}")).get(pname, 0.01)
seed = sum(map(ord, pname))
out = opt["out"]
slow = float(os.environ.get("FAKE_SLOW", "0"))
black = pname in json.loads(os.environ.get("FAKE_SUBJECT_BLACK", "[]"))
for k, f in enumerate(frames, 1):
    png(os.path.join(out, "beauty", f"{f:04d}.png"), W, H, seed, f, noise, black_subject=black)
    if "subject-mask" in opt and os.environ.get("FAKE_SUBJECT", "1") == "1":
        png(os.path.join(out, "mask", f"{f:04d}.png"), W, H, 0, f, 0, mask=True)
    for p in passes:
        if p != "mask":
            png(os.path.join(out, p, f"{f:04d}.png"), W, H, 1, f, 0)
    print(f"film-blender: frame {f} ({k}/{len(frames)}) {spf:.2f} s", flush=True)
    if slow:
        time.sleep(slow)
mp4 = None
if "mp4" in opt:
    open(opt["mp4"], "w").write(f"frames={len(frames)}\n")
    mp4 = {"file": "beauty.mp4", "encoder": "blender"}
info = {"tool": "fake " + script, "engine": {"cycles": "CYCLES", "eevee": "BLENDER_EEVEE"}.get(engine, "BLENDER_WORKBENCH"),
        "device": os.environ.get("FAKE_BLENDER_DEVICE") or ("OPTIX: fake" if engine == "cycles" else "fake"),
        "size": [W, H], "spec_size": list(spec_size), "fps": fps, "frames": frames,
        "seconds_per_frame": [spf * 3] + [spf] * (len(frames) - 1), "mean_seconds_per_frame": spf, "blender": "5.3.0",
        "passes": passes, "mp4": mp4, "preset": preset["name"] if preset else None, "render_size": [W, H],
        "preset_skipped": [], "lod": {"mode": opt.get("lod-mode", "auto" if preset else "off")}, "mist": opt.get("mist"),
        **rp.profile(preset, opt.get("presets-file")),
        "env_gpu_held": os.environ.get("FILM_GPU_HELD")}
json.dump(info, open(os.path.join(out, "render.json"), "w"))
with open(os.environ["FAKE_BLENDER_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(["DONE", time.time()]) + "\n")
print("film-blender: done", flush=True)
'''

FAKE_FFMPEG = r'''
import json, os, sys, time
a = sys.argv[1:]
with open(os.environ["FAKE_FFMPEG_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps([time.time()] + a) + "\n")
def frames_in(path):
    try:
        for line in open(path, encoding="utf-8"):
            if line.startswith("frames="):
                return int(line.split("=")[1])
    except OSError:
        return None
    return None
if "null" in a:                                   # count: -i X ... -f null -progress pipe:1 -
    src = a[a.index("-i") + 1]
    n = frames_in(src)
    if n is None:
        sys.exit(1)
    bad = os.environ.get("FAKE_FF_BAD", "")
    if bad and (bad == "all" or os.path.basename(src) == bad):
        n -= 1
    print(f"frame={n}\nprogress=end")
    sys.exit(0)
out = a[-1]
if "concat" in a:
    lst = a[a.index("-i") + 1]
    total = 0
    for line in open(lst, encoding="utf-8"):
        line = line.strip()
        if line.startswith("file "):
            total += frames_in(line[6:-1]) or 0
    open(out, "w").write(f"frames={total}\nconcat\n")
    sys.exit(0)
start = int(a[a.index("-start_number") + 1])
count = int(a[a.index("-frames:v") + 1]) if "-frames:v" in a else 10 ** 6
pattern = a[a.index("-i") + 1]
n = 0
for f in range(start, start + count):
    if not os.path.isfile(pattern.replace("%04d", f"{f:04d}")):
        break
    n += 1
vf = a[a.index("-vf") + 1] if "-vf" in a else ""
open(out, "w").write(f"frames={n}\nvf={vf}\n")
'''


def make_exe(folder, name, source):
    """An executable running `source` with this Python (a .cmd wrapper on Windows)."""
    py = folder / f"{name}.py"
    py.write_text(source, encoding="utf-8")
    if os.name == "nt":
        exe = folder / f"{name}.cmd"
        exe.write_text(f'@"{sys.executable}" "{py}" %*\r\n', encoding="utf-8")
    else:
        exe = folder / name
        exe.write_text(f"#!{sys.executable}\nexec(open({str(py)!r}, encoding='utf-8').read())\n", encoding="utf-8")
        exe.chmod(0o755)
    return exe


def shot(**over):
    d = {"version": 1, "size": [64, 36], "fps": 12, "seconds": 0.5, "seed": 3, "look": "grey-layout",
         "assets": [{"id": "hero", "src": "preset:giot"}],
         "camera": {"move": "push-in", "from": [0, -6, 1.5], "target": "hero"}, "passes": []}
    d.update(over)
    return d


def fastcli(bl):
    return next(m for m in bl._cli_modules() if m.__name__.endswith("fastcli"))


class FastCase(helpers.TmpDirCase, unittest.TestCase):
    """A fake Blender + fake ffmpeg on a fresh blender.py instance; ffmpeg present unless self.no_ffmpeg()."""
    bl = None

    @classmethod
    def setUpClass(cls):
        cls.bl = helpers.load("blender/blender.py", "film_blender_cli_fast_" + cls.__name__)

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log, self.fflog = self.tmp / "argv.log", self.tmp / "ff.log"
        self.exe = make_exe(self.bin, "blender", FAKE_BLENDER)
        self.ff = make_exe(self.bin, "ffmpeg", FAKE_FFMPEG)
        self.env = mock.patch.dict(os.environ, {"FILM_BLENDER": str(self.exe), "FAKE_BLENDER_LOG": str(self.log),
                                                "FAKE_TOOLS": str(BL), "FAKE_FFMPEG_LOG": str(self.fflog),
                                                "FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock")})
        self.env.start()
        for k in ("FAKE_BLENDER_FAIL", "FILM_GPU_HELD", "FILM_GPU_QUEUE", "FILM_GPU_WAIT", "FILM_AGENT",
                  "FILM_REVIEW_BUILD", "FAKE_FF_BAD", "FAKE_NOISE", "FAKE_TIMES", "FAKE_SLOW", "FAKE_INSPECT",
                  "FAKE_LODCHECK", "FAKE_BLEND_RANGE", "FAKE_BLEND_SIZE", "FAKE_SUBJECT", "FAKE_SUBJECT_BLACK"):
            os.environ.pop(k, None)
        self.ffp = mock.patch.object(self.bl, "ffmpeg_path", lambda: str(self.ff))
        self.ffp.start()
        self.spec_path = self.tmp / "shot.json"
        self.spec_path.write_text(json.dumps(shot()), encoding="utf-8")

    def tearDown(self):
        mock.patch.stopall()
        self.env.stop()
        super().tearDown()

    def no_ffmpeg(self):
        self.ffp.stop()
        self.ffp = mock.patch.object(self.bl, "ffmpeg_path", lambda: None)
        self.ffp.start()

    def run_cli(self, *argv):
        return helpers.run_main(self.bl.main, [str(a) for a in argv])

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text(encoding="utf-8").splitlines() if l.strip()
                and not l.startswith('["DONE"')]

    def ffcalls(self):
        if not self.fflog.exists():
            return []
        return [json.loads(l) for l in self.fflog.read_text(encoding="utf-8").splitlines() if l.strip()]

    @staticmethod
    def opt(call, name):
        rest = call[call.index("--") + 1:]
        return rest[rest.index(name) + 1] if name in rest else None

    def render_json(self, out):
        return json.loads((Path(out) / "render.json").read_text(encoding="utf-8"))
