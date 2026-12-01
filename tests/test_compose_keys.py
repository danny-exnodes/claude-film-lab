"""tools/compose/keys.py (the Python mirror of COMPOSE.keys): the shared vectors, a node cross-check against keys.js,
sample() for baking, the check CLI. Free: no browser, no API. The node cross-check is skipped without node."""
import hashlib, io, json, math, os, random, shutil, subprocess, sys, unittest
from pathlib import Path

from helpers import FIX, REPO, TmpDirCase, load, run_main

KEYS = load("compose/keys.py", "film_compose_keys")
NODE = shutil.which("node")
VECTORS = json.loads((FIX / "keys" / "vectors.json").read_text(encoding="utf-8"))
INLINE = REPO / "tools" / "compose" / "inline.py"
SAMPLES = REPO / ".claude" / "skills" / "film-compose-shot" / "templates"


def same(test, a, b, tol, what):
    if isinstance(b, dict):
        for k in b:
            same(test, a[k], b[k], tol, f"{what}.{k}")
    elif isinstance(b, list):
        test.assertEqual(len(a), len(b), what)
        for x, y in zip(a, b):
            test.assertLessEqual(abs(x - y), tol, f"{what}: {a} != {b}")
    else:
        test.assertLessEqual(abs(a - b), tol, f"{what}: {a} != {b}")


class TestKeysPy(TmpDirCase, unittest.TestCase):
    def test_vectors(self):
        for c in VECTORS["cases"]:
            same(self, KEYS.evaluate(c["track"], c["t"]), c["v"], c["tol"], c["name"])

    def test_check_vectors(self):
        for c in VECTORS["check"]:
            p = KEYS.check(c["track"], c.get("from"), c.get("to"), name=c["name"])
            if not c["problems"]:
                self.assertEqual(p, [], c["name"])
            for want in c["problems"]:
                self.assertTrue(any(want in x for x in p), f"{c['name']}: {p} has no {want!r}")

    def test_bad_keys_are_dropped_and_values_stay_finite(self):
        tr = [{"t": 0, "v": 1}, {"t": float("nan"), "v": 2}, {"t": 1, "v": "x"}, {"t": 2, "v": [1, 2]},
              {"t": 3, "v": 4, "ease": "bouncy"}, None, {"t": 4, "v": 2}]
        for t in (-1, 0.5, 2.5, 3.5, 9, float("nan"), float("inf")):
            self.assertTrue(math.isfinite(KEYS.evaluate(tr, t)), t)
        self.assertIsNone(KEYS.evaluate([], 1))
        self.assertIsNone(KEYS.evaluate("junk", 1))

    def test_time_option_and_symbolic_values(self):
        tr = [{"t": 0, "v": "Huy.head", "ease": "hold"}, {"t": 2, "v": 3.5, "ease": "inout"}]
        self.assertEqual(KEYS.check(tr, strings=lambda s: "." in s or s.isidentifier()), [])
        self.assertTrue(KEYS.check(tr)[0].startswith("keys keys: key 0: v 'Huy.head'"))
        self.assertEqual(KEYS.check(tr, 4.5, 9, time="shot", strings=lambda s: True), [])
        self.assertIn("(film time)", KEYS.check(tr, 4.5, 9, time="film", strings=lambda s: True)[0])

    def test_sample_bakes_every_frame(self):
        tr = [{"t": 0, "v": 0, "ease": "hold"}, {"t": 0.5, "v": 1, "ease": "linear"}, {"t": 1, "v": 3}]
        s = KEYS.sample(tr, 0, 1, 4)
        self.assertEqual([t for t, _ in s], [0, 0.25, 0.5, 0.75, 1])
        self.assertEqual([v for _, v in s], [0, 0, 1, 2, 3])
        with self.assertRaises(ValueError):
            KEYS.sample(tr, 1, 0, 24)

    def test_cli_check(self):
        d = self.tmp
        good, bad = d / "good.json", d / "bad.json"
        good.write_text(json.dumps({"focus": [{"t": 4.5, "v": 1.0}, {"t": 9, "v": 0.12}]}), encoding="utf-8")
        bad.write_text(json.dumps([{"t": 0, "v": 1, "ease": "bouncy"}]), encoding="utf-8")
        code, out, _ = run_main(KEYS.main, ["check", str(good), "--from", "4.5", "--to", "9"])
        self.assertEqual(code, 0, out)
        code, out, _ = run_main(KEYS.main, ["check", str(bad)])
        self.assertEqual(code, 1)
        self.assertIn("unknown ease 'bouncy'", out)
        code, _, err = run_main(KEYS.main, ["check", str(d / "missing.json")])
        self.assertEqual(code, 2)


class TestInlineSection(TmpDirCase, unittest.TestCase):
    """inline.py --init --section <file.js>: another FILM section (the #92 samples) in place of the examples."""

    def run_inline(self, *args):
        return subprocess.run([sys.executable, str(INLINE), *map(str, args)], capture_output=True, text=True)

    def setUp(self):
        super().setUp()
        self.film = self.tmp / "film.html"
        shutil.copy(FIX / "cinecode" / "film.html", self.film)

    def test_section_replaces_the_examples(self):
        r = self.run_inline(self.film, "--init", "--section", SAMPLES / "plates-keys-section.js")
        self.assertEqual(r.returncode, 0, r.stderr)
        html = self.film.read_text(encoding="utf-8")
        self.assertIn("const CAM_S01 = {", html)
        self.assertNotIn("function fieldGathers", html)
        self.assertIn(".then(loadPlates)", html)
        toon = self.tmp / "toon.html"
        shutil.copy(FIX / "cinecode" / "film.html", toon)
        r = self.run_inline(toon, "--init", "--toon", "--section", SAMPLES / "toon-keys-section.js")
        self.assertEqual(r.returncode, 0, r.stderr)
        html = toon.read_text(encoding="utf-8")
        self.assertIn("move: { keys: {", html)
        self.assertIn("// ---- tools/toon/dof.js", html)
        self.assertIn("// ---- tools/compose/keys.js", html)

    def test_section_without_init_or_unreadable_or_unseeded_is_refused(self):
        before = self.film.read_bytes()
        r = self.run_inline(self.film, "--section", SAMPLES / "plates-keys-section.js")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--section only goes with --init", r.stderr)
        r = self.run_inline(self.film, "--init", "--section", self.tmp / "missing.js")
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot be read", r.stderr)
        bad = self.tmp / "bad.js"
        bad.write_text("const CUES = { end: DURATION };\nconst x = Math.random();\n", encoding="utf-8")
        r = self.run_inline(self.film, "--init", "--section", bad)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unseeded time or randomness", r.stderr)
        self.assertEqual(self.film.read_bytes(), before, "nothing written")


@unittest.skipUnless(NODE, "node is not installed")
class TestKeysCrossCheck(unittest.TestCase):
    """keys.js and keys.py give the same value at 200 random times of every vector track (1e-9)."""

    def test_js_and_py_agree(self):
        rnd = random.Random(92)
        tracks = [c["track"] for c in VECTORS["cases"] if isinstance(c["track"], list)]
        tracks.append([{"t": 0, "v": [0, 1, 2], "ease": "spline"}, {"t": 0.4, "v": [3, -1, 2], "ease": "bezier:[.3,-0.4,.7,1.4]"},
                       {"t": 1.1, "v": [2, 2, 2], "ease": "hold"}, {"t": 2, "v": [5, 0, 1], "ease": "ease-out"}, {"t": 3, "v": [0, 0, 0]}])
        jobs = [(tr, rnd.uniform(-0.5, 3.5)) for tr in tracks for _ in range(200)]
        script = ("const fs=require('fs'),path=require('path');globalThis.window=undefined;"
                  "for(const f of ['core.js','keys.js'])(new Function(fs.readFileSync(path.join(process.argv[1],f),'utf8')))();"
                  "const jobs=JSON.parse(fs.readFileSync(0,'utf8'));"
                  "process.stdout.write(JSON.stringify(jobs.map(([tr,t])=>globalThis.COMPOSE.keys(tr,t))));")
        r = subprocess.run([NODE, "-e", script, str(REPO / "tools" / "compose")], input=json.dumps(jobs), capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        for (tr, t), js in zip(jobs, json.loads(r.stdout)):
            same(self, KEYS.evaluate(tr, t), js, 1e-9, f"t={t} track={tr}")


def playwright_ok():
    if not NODE:
        return False
    return subprocess.run([NODE, "-e", "require('playwright')"], capture_output=True).returncode == 0


THREE = Path(os.environ.get("FILM_THREE", "/opt/film-lab/vendor/three/build/three.module.js"))
PALETTE = "{ bg: '#efe7d6', ink: '#1a1714', accent: '#b02e22', dim: '#8c8475' }"


@unittest.skipUnless(playwright_ok(), "node + Playwright are needed for the browser renders")
class TestKeysSamplesInChromium(TmpDirCase, unittest.TestCase):
    """The two #92 samples rendered for real (headless Chromium; the TOON one through tools/toon/shoot.cjs with the
    pinned three.js): frames rendered forward, in reverse and twice at one time are the same bytes, and the focus blur
    is really drawn. Stand-in for cinecode's capture --verify (deterministic: yes) where cinecode is not installed."""

    def plates_page(self):
        ep = self.tmp / "ep"
        demo = load("compose/demo_plates.py", "film_demo_plates_keys")
        r = run_main(demo.main, [str(ep)])
        self.assertEqual(r[0], 0, r[2])
        inline = load("compose/inline.py", "film_inline_keys")
        kit, errors, _, _ = inline.kit_source()
        self.assertEqual(errors, [])
        anchors = inline.read_anchors(ep / "anchors.json")[0]
        section = (SAMPLES / "plates-keys-section.js").read_text(encoding="utf-8")
        driver = """
const canvas = document.getElementById('c'), g = canvas.getContext('2d'), S = { W: 960, H: 540 };
const cam0 = COMPOSE.camera;
window.renderAt = (t, o = {}) => {
  COMPOSE.camera = o.sharp ? (tt, oo) => cam0(tt, Object.assign({}, oo, { aperture: 0 })) : cam0;
  g.setTransform(1, 0, 0, 1, 0, 0); g.globalAlpha = 1; g.filter = 'none'; g.fillStyle = '#000'; g.fillRect(0, 0, 960, 540);
  const sc = SCENES.find((s) => t >= s.from && t < s.to) || SCENES[SCENES.length - 1];
  sc.draw(g, 0, t, S);
  COMPOSE.camera = cam0;
};
window.READY = loadPlates();
"""
        page = ep / "film" / "demo" / "page.html"
        page.parent.mkdir(parents=True)
        page.write_text('<!doctype html><html><head><meta charset="utf-8"></head><body><canvas id="c" width="960" height="540">'
                        f"</canvas>\n<script>\n{kit}\n{anchors}</script>\n<script>\nconst DURATION = 8, SEED = 7, PALETTE = {PALETTE};\n"
                        f"{section}\n{driver}</script></body></html>\n", encoding="utf-8")
        return page

    def shoot(self, page, times, tag, sharp=False):
        out = self.tmp / "frames"
        r = subprocess.run([NODE, str(REPO / "tests" / "js" / "compose_shoot.cjs"), "--page", str(page), "--out", str(out),
                            "--times", ",".join(repr(t) for t in times), "--tag", tag] + (["--sharp"] if sharp else []),
                           capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        info = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(info["errors"], [])
        self.assertEqual(info["warnings"], [], "the sample draws without a kit warning")
        return [(out / f"{tag}_{i}.png").read_bytes() for i in range(len(times))]

    def test_plates_sample_frames_are_the_same_bytes_in_any_order_and_the_blur_is_drawn(self):
        from PIL import Image, ImageChops, ImageStat
        page = self.plates_page()
        times = [i / 24 for i in range(0, 192, 12)]
        fwd = self.shoot(page, times, "fwd")
        rev = self.shoot(page, times[::-1], "rev")[::-1]
        self.assertEqual([hashlib.sha256(b).hexdigest() for b in fwd], [hashlib.sha256(b).hexdigest() for b in rev])
        twice = self.shoot(page, [3.25 + 1 / 96, 3.25 + 1 / 96], "twice")
        self.assertEqual(twice[0], twice[1])
        self.assertNotEqual(fwd[0], fwd[8], "the camera moves")
        soft, sharp = self.shoot(page, [1.0], "soft")[0], self.shoot(page, [1.0], "sharp", sharp=True)[0]
        a, b = (Image.open(io.BytesIO(x)).convert("RGB") for x in (soft, sharp))
        ridges = (0, 200, 960, 330)                             # the mountain ridges of L1 / L2 at 960x540
        far = ImageStat.Stat(ImageChops.difference(a.crop(ridges), b.crop(ridges))).mean
        self.assertGreater(sum(far) / 3, 0.3, "the far plates are blurred while the rocks are in focus")

    def toon_scene(self, drop_focus=False):
        script = ("const fs=require('fs');const src=fs.readFileSync(process.argv[1],'utf8');"
                  "const TOON={ready:()=>Promise.resolve()};"
                  "const f=new Function('DURATION','SEED','PALETTE','TOON',src+'\\nreturn sceneOf(\"s01\");');"
                  "process.stdout.write(JSON.stringify(f(8,7,{ink:'#000',accent:'#f00'},TOON)));")
        r = subprocess.run([NODE, "-e", script, str(SAMPLES / "toon-keys-section.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        scene = json.loads(r.stdout)
        if drop_focus:
            scene["camera"]["move"]["keys"].pop("focus")
            scene["camera"].pop("aperture")
        return scene

    @unittest.skipUnless(THREE.is_file(), "the pinned three.js is not installed (FILM_THREE)")
    def test_toon_sample_frames_are_the_same_bytes_in_any_order_and_the_dof_is_drawn(self):
        toon = load("toon/toon.py", "film_toon_keys")
        spec = {"w": 480, "h": 270, "fps": 24, "segments": [{"dur": 8, "scene": self.toon_scene()}]}
        frames = list(range(0, 192, 24)) + [156]
        out_f, out_r, out_n = self.tmp / "f", self.tmp / "r", self.tmp / "n"
        info = toon.shoot(spec, out_f, frames=",".join(map(str, frames)))
        self.assertEqual(info["warnings"], [])
        toon.shoot(spec, out_r, frames=",".join(map(str, frames[::-1])))
        for i in frames:
            name = f"{i:06d}.png"
            self.assertEqual((out_f / name).read_bytes(), (out_r / name).read_bytes(), f"frame {i} forward == reverse")
        plain = dict(spec, segments=[{"dur": 8, "scene": self.toon_scene(drop_focus=True)}])
        toon.shoot(plain, out_n, frames="156")
        self.assertNotEqual((out_f / "000156.png").read_bytes(), (out_n / "000156.png").read_bytes(),
                            "the depth of field changes the frame")


if __name__ == "__main__":
    unittest.main()
