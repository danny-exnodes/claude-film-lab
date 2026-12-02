"""Model viewer helpers of the review app (#78, #105): tools/review/web/mesh-util.js under node (robust box with
non-finite points, trail bones of a long chain, mesh edges, safe media paths, view query), and source guards of
three-util.js (KTX2 still set up after a first load without a renderer) and viewer.js (full GLB fallback); the
mesh-review modes of #78 (mesh errors, UV checker, clipping plane, A/B split, ruler, sidecar rows, isolate, deep link)
as pure functions under node, and a source guard that viewer.js wires each of them."""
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


MODES_TEST = r"""
import { VIEW_MODES, channelMap, uvCheckerColor, clipPlane, splitRects, rulerTicks, meshRows, visibleSet,
         parseViewQuery, buildViewQuery, meshEdges, islandColors } from '%s';
// an open box (no top): 5 quads; a tetrahedron beside it; one edge shared by three triangles
const quad = (a, b, c, d) => [a, b, c, a, c, d];
const P = [0,0,0, 1,0,0, 1,0,1, 0,0,1, 0,1,0, 1,1,0, 1,1,1, 0,1,1];
const I = [...quad(0,1,2,3), ...quad(0,4,5,1), ...quad(1,5,6,2), ...quad(2,6,7,3), ...quad(3,7,4,0)];
const open = meshEdges(P, I);
const fan = meshEdges([0,0,0, 1,0,0, 0,1,0, 0,0,1, 0,-1,0], [0,1,2, 0,1,3, 0,1,4]);
const two = meshEdges([0,0,0, 1,0,0, 0,1,0, 5,0,0, 6,0,0, 5,1,0], [0,1,2, 3,4,5]);
const col = islandColors(two.islands);
const kept = (pl, p) => pl.normal[0] * p[0] + pl.normal[1] * p[1] + pl.normal[2] * p[2] + pl.constant >= 0;
const box = { min: [0, 0, -1], max: [2, 4, 1] };
console.log(JSON.stringify({
  modes: VIEW_MODES.map(([k]) => k),
  labels: VIEW_MODES.every(([, l]) => typeof l === 'string' && l.length > 1),
  channels: ['base', 'rough', 'nmap', 'solid'].map(channelMap),
  open: open.counts, openSegs: open.boundary.length / 6,
  openOnTop: Array.from(open.boundary).filter((_, i) => i %% 3 === 1).every((y) => y === 1),
  fan: fan.counts,
  two: two.counts, twoColours: [col.slice(0, 3).join() === col.slice(3, 6).join(), col.slice(0, 3).join() !== col.slice(9, 12).join()],
  checker: [uvCheckerColor(0.01, 0.01), uvCheckerColor(0.13, 0.01), uvCheckerColor(0.99, 0.99), uvCheckerColor(-3, 9)],
  clipY: clipPlane(box, 1, 0.25), clipFlip: clipPlane(box, 1, 0.25, true),
  keep: [kept(clipPlane(box, 1, 0.25), [1, 0.5, 0]), kept(clipPlane(box, 1, 0.25), [1, 3, 0]),
         kept(clipPlane(box, 1, 0.25, true), [1, 3, 0]), kept(clipPlane(box, 9, 7), [0.5, 0, 0])],
  split: splitRects(800, 600, 0.25), splitEdge: [splitRects(800, 600, 0).x, splitRects(800, 600, 1).x, splitRects(0, 0, 0.5)],
  ticks: [rulerTicks(2.31), rulerTicks(0.18), rulerTicks(37), rulerTicks(0), rulerTicks(NaN)],
  rows: meshRows({ rendered_tris: 6000000, budget: 'warn', glb_bytes: 3 * 1048576, preview: true, full_bytes: 90 * 1048576,
                   stray: true, iou: 0.412,
                   mesh_summary: { boundary_edges: 119, overshared_edges: 7, non_manifold_edges: 18000, degenerate_tris: 0,
                                   islands: 3, watertight: false, has_uv: false } }),
  rowsClean: meshRows({ rendered_tris: 1000, mesh_summary: { boundary_edges: 0, non_manifold_edges: 0, degenerate_tris: 0,
                                                             islands: 1, watertight: true, has_uv: true } }),
  rowsNone: meshRows(null),
  vis: [[...visibleSet([0, 1, 2], new Set([1]), null)], [...visibleSet([0, 1, 2], new Set([1]), 1)], [...visibleSet([0, 1], null, 7)]],
  view: parseViewQuery('step=3&ab=1&cam=front&mode=errors&ortho=1'),
  viewBad: parseViewQuery('mode=<script>&ortho=yes&cam=up'),
  link: buildViewQuery({ step: 3, ab: 1, mode: 'uv', ortho: 1 }),
}));
"""


@unittest.skipIf(NODE is None, "node is missing")
class TestViewerModes(unittest.TestCase):
    """#78: the pure parts of the mesh-review modes (mesh errors, UV checker, clipping plane, A/B split, ruler,
    stats rows of the sidecar, isolate, deep link)."""

    @classmethod
    def setUpClass(cls):
        src = MODES_TEST % (WEB / "mesh-util.js").resolve().as_uri()
        r = subprocess.run([NODE, "--input-type=module", "-e", src], capture_output=True, text=True, timeout=30,
                           encoding="utf-8")
        assert r.returncode == 0, r.stderr
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    def test_modes_and_channels(self):
        o = self.out
        self.assertEqual(o["modes"], ["solid", "wire", "wireover", "normals", "clay", "uv", "errors", "base", "rough",
                                      "nmap", "vcol"])
        self.assertTrue(o["labels"])
        self.assertEqual(o["channels"], ["map", "roughnessMap", "normalMap", None])

    def test_mesh_errors_of_an_open_box(self):
        o = self.out
        self.assertEqual(o["open"], {"tris": 10, "verts": 8, "boundary": 4, "overshared": 0, "degenerate": 0, "islands": 1})
        self.assertEqual(o["openSegs"], 4)
        self.assertTrue(o["openOnTop"], "the red segments are the rim of the missing top face")
        self.assertEqual((o["fan"]["overshared"], o["fan"]["boundary"]), (1, 6), "an edge of three faces is over-shared")
        self.assertEqual(o["two"]["islands"], 2)
        self.assertEqual(o["twoColours"], [True, True], "one colour per loose part")

    def test_uv_checker(self):
        a, b, far, clamped = self.out["checker"]
        self.assertNotEqual(a, b, "neighbouring squares differ")
        self.assertNotEqual(a, far)
        for c in (a, b, far, clamped):
            self.assertTrue(all(isinstance(x, int) and 0 <= x <= 255 for x in c), c)

    def test_clip_plane_and_split(self):
        o = self.out
        self.assertEqual(o["clipY"], {"normal": [0, -1, 0], "constant": 1, "at": 1})
        self.assertEqual(o["clipFlip"], {"normal": [0, 1, 0], "constant": -1, "at": 1})
        self.assertEqual(o["keep"], [True, False, True, True], "below the cut is kept, flip keeps above; bad input is clamped")
        self.assertEqual(o["split"], {"a": [0, 0, 200, 600], "b": [200, 0, 600, 600], "x": 200})
        self.assertEqual(o["splitEdge"][:2], [1, 799], "both halves keep at least one pixel")
        self.assertEqual(o["splitEdge"][2]["a"][2] + o["splitEdge"][2]["b"][2], 1)

    def test_ruler(self):
        t = self.out["ticks"]
        self.assertEqual(t[0], {"step": 0.5, "ticks": [0, 0.5, 1, 1.5, 2]})
        self.assertEqual(t[1]["step"], 0.02)
        self.assertEqual((t[2]["step"], len(t[2]["ticks"])), (5, 8))
        self.assertEqual(t[3], {"step": 0, "ticks": []})
        self.assertEqual(t[4], {"step": 0, "ticks": []})
        for x in t[:3]:
            self.assertLessEqual(len(x["ticks"]), 11)

    def test_stats_rows_flag_the_mesh_errors(self):
        rows = {r["label"]: r for r in self.out["rows"]}
        self.assertEqual(rows["Tam giác vẽ"]["cls"], "warn")
        self.assertEqual((rows["Cạnh hở"]["text"], rows["Cạnh hở"]["cls"]), ("119", "bad"))
        self.assertEqual(rows["Cạnh non-manifold"]["cls"], "bad")
        self.assertIn("18", rows["Cạnh non-manifold"]["text"])
        self.assertEqual(rows["Tam giác suy biến"]["cls"], "")
        self.assertEqual((rows["Khối rời"]["cls"], rows["Kín"]["text"], rows["Kín"]["cls"]), ("warn", "không", "warn"))
        self.assertEqual((rows["UV"]["text"], rows["Đỉnh lạc"]["cls"]), ("không", "warn"))
        self.assertEqual((rows["IoU bóng ↔ concept"]["text"], rows["IoU bóng ↔ concept"]["cls"]), ("0.412", "warn"))
        self.assertIn("File (bản nhẹ)", rows)
        self.assertEqual(rows["Bản đầy đủ"]["text"], "90.0 MB")
        self.assertFalse([r for r in self.out["rowsClean"] if r["cls"]], "a clean mesh has no warning")
        self.assertEqual(self.out["rowsNone"], [])

    def test_isolate_and_deep_link(self):
        o = self.out
        self.assertEqual(o["vis"], [[0, 2], [1], [0, 1]])
        self.assertEqual(o["view"], {"step": 3, "ab": 1, "cam": "front", "mode": "errors", "ortho": 1})
        self.assertEqual(o["viewBad"], {})
        self.assertEqual(o["link"], "mode=uv&step=3&ab=1&ortho=1")


class TestViewerSource(unittest.TestCase):
    def test_every_mode_of_the_issue_is_wired(self):
        """#78: viewer.js builds each review tool from the vendored three.js core (no new library)."""
        js = (WEB / "viewer.js").read_text(encoding="utf-8")
        for needle in ("seg(VIEW_MODES, 'mode', applyModeAll)",                 # every display mode has a button
                       "scene.overrideMaterial = mats.wirePass",               # wire over shaded
                       "new THREE.MeshBasicMaterial({ map: checkerTexture()",  # UV checker
                       "meshEdges(flat, g.index ? g.index.array : null)",      # mesh errors
                       "channelMaterial(k, derivedOf(model), m)",              # texture channels
                       "new THREE.SkeletonHelper(A.root)",                     # skeleton
                       "new THREE.OrthographicCamera(", "cameraDir(dirName)",  # orthographic + named views
                       "renderer.clippingPlanes = [plane]",                    # clipping plane
                       "rulerTicks(hgt)", "HUMAN = 1.7",                       # ruler + 1.7 m figure
                       "visibleSet(list.map((_, i) => i), view.hidden, view.solo)",   # hide / isolate
                       "splitRects(size.x, size.y, view.split)", "renderer.setScissor(...r.a)",   # A/B
                       "conceptOf(s)", "loadGLB(mediaUrl(first), { onProgress: progress })",      # concept, byte bar
                       "parseViewQuery((location.hash.split('?')[1] || ''))"):
            self.assertIn(needle, js)
        imports = [ln for ln in js.splitlines() if ln.startswith("import ") or ln.startswith("         ")]
        self.assertFalse([ln for ln in imports if "three/addons" in ln or "http" in ln],
                         "only three-util.js (vendored core, GLTFLoader, OrbitControls), lib.js and mesh-util.js")
        css = (WEB / "app.css").read_text(encoding="utf-8")
        for cls in (".mv-split", ".mv-concept", ".mv-ruler", ".mv-part", ".loadbar", ".mv .kv dd.bad"):
            self.assertIn(cls, css)

    def test_ktx2_after_a_first_load_without_renderer(self):
        js = (WEB / "three-util.js").read_text(encoding="utf-8")
        # loadGLB calls setupDecoders() first; a later setupDecoders(renderer) must still add KTX2
        self.assertIn("if (renderer && !ktx2Setup) ktx2Setup = decoders.then((out) => addKTX2(out, renderer));", js)
        self.assertIn("const p = setupDecoders().then(", js)

    def test_viewer_falls_back_to_the_full_glb(self):
        js = (WEB / "viewer.js").read_text(encoding="utf-8")
        self.assertRegex(js, r"import \{ safeMediaPath,[^;]*\} from './mesh-util.js';")
        self.assertIn("safeMediaPath(folder, step.stats && step.stats.full_glb, ['.glb'])", js)
        self.assertIn("gltf = await loadGLB(mediaUrl(full), { onProgress: progress })", js)


if __name__ == "__main__":
    unittest.main()
