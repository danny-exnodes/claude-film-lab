"""Model viewer helpers of the review app (#78, #105): tools/review/web/mesh-util.js under node (robust box with
non-finite points, trail bones of a long chain, mesh edges, safe media paths, view query), and source guards of
three-util.js (KTX2 still set up after a first load without a renderer) and viewer.js (full GLB fallback)."""
import json, shutil, subprocess, unittest

from helpers import REPO

WEB = REPO / "tools" / "review" / "web"
NODE = shutil.which("node")

MESH_TEST = r"""
import { robustBox, pickTrailBones, meshEdges, safeMediaPath, parseViewQuery, buildViewQuery, strayInfo } from '%s';
const pts = [];
for (let i = 0; i < 300; i++) pts.push(i / 299, (i %% 7) / 6, (i %% 13) / 12);
const clean = robustBox(new Float32Array(pts));
for (let i = 0; i < 20; i++) pts.push(NaN, NaN, NaN);
pts.push(Infinity, 0, 0);
const dirty = robustBox(new Float32Array(pts));
const sentinel = pts.slice(0, 900).concat([0, -50000, 0]);
console.log(JSON.stringify({
  clean, dirty,
  sentinel: robustBox(new Float64Array(sentinel)),
  allNaN: robustBox(new Float32Array([NaN, NaN, NaN])),
  trail: pickTrailBones(['tail_1', 'tail_2', 'tail_9', 'tail_10', 'tail_11', 'head', 'wing_tip.L']),
  quad: meshEdges([0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0], [0, 1, 2, 0, 2, 3]).counts,
  split: meshEdges([0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 0, 0, 1, 1, 0, 0, 1, 0], null).counts,
  safe: [safeMediaPath('b1', 'b1/x.glb'), safeMediaPath('b1', 'b1/../x.glb'), safeMediaPath('b1', 'b2/x.glb'),
         safeMediaPath('b1', 'b1\\x.glb'), safeMediaPath('b1', 'b1/x.exe'), safeMediaPath('b1', 'b1/x.json', ['.glb'])],
  view: parseViewQuery('?action=flap&speed=9&cam=side&step=2&bad=1&loop=once'),
  query: buildViewQuery({ action: 'a b', speed: 1, cam: 'top' }),
  stray: strayInfo({ min: [0, -50000, 0], max: [1, 1, 1] }, { min: [0, 0, 0], max: [1, 1, 1] }).stray,
}));
"""


@unittest.skipIf(NODE is None, "node is missing")
class TestMeshUtil(unittest.TestCase):
    def test_pure_helpers(self):
        src = MESH_TEST % (WEB / "mesh-util.js").resolve().as_uri()
        r = subprocess.run([NODE, "--input-type=module", "-e", src], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        for k in ("min", "max"):
            self.assertTrue(all(isinstance(v, (int, float)) for v in out["dirty"][k]), f"NaN/Infinity points dropped: {out['dirty']}")
            for a, b in zip(out["dirty"][k], out["clean"][k]):
                self.assertAlmostEqual(a, b, places=5)
        self.assertGreater(out["sentinel"]["min"][1], -1, "a sentinel vertex 50 km away stays out of the robust box")
        self.assertIsNone(out["allNaN"])
        self.assertIn("tail_11", out["trail"], "the last bone of a chain by number, not by string order")
        self.assertNotIn("tail_9", out["trail"])
        self.assertEqual(out["trail"][0], "wing_tip.L")
        self.assertEqual(out["quad"], {"tris": 2, "verts": 4, "boundary": 4, "overshared": 0, "degenerate": 0, "islands": 1})
        self.assertEqual(out["split"]["verts"], 4, "non-indexed triangles are welded by position")
        self.assertEqual(out["split"]["boundary"], 4)
        self.assertEqual(out["safe"], ["b1/x.glb", None, None, None, None, None])
        self.assertEqual(out["view"], {"action": "flap", "cam": "side", "step": 2, "loop": "once"})
        self.assertEqual(out["query"], "action=a%20b&cam=top")
        self.assertTrue(out["stray"])


class TestViewerSource(unittest.TestCase):
    def test_ktx2_after_a_first_load_without_renderer(self):
        js = (WEB / "three-util.js").read_text(encoding="utf-8")
        # loadGLB calls setupDecoders() first; a later setupDecoders(renderer) must still add KTX2
        self.assertIn("if (renderer && !ktx2Setup) ktx2Setup = decoders.then((out) => addKTX2(out, renderer));", js)
        self.assertIn("const p = setupDecoders().then(", js)

    def test_viewer_falls_back_to_the_full_glb(self):
        js = (WEB / "viewer.js").read_text(encoding="utf-8")
        self.assertIn("import { safeMediaPath } from './mesh-util.js';", js)
        self.assertIn("safeMediaPath(folder, step.stats && step.stats.full_glb, ['.glb'])", js)
        self.assertIn("gltf = await loadGLB(mediaUrl(full))", js)


if __name__ == "__main__":
    unittest.main()
