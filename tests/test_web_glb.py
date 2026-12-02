"""tools/blender/web_glb.py (#105, #78, #87): rendered triangles with EXT_mesh_gpu_instancing, budget verdicts, robust
box and stray points, allocate(), the mesh sidecar v1 (boundary/over-shared segments, islands, UV), report refusing
compressed files, the check/report/export CLI against a fake Blender, and bpy_web_glb.py source guards.
TestWebGlbBlender runs the real Blender (background, CPU, no render) on synthetic scenes; it is skipped unless a
Blender is found on Windows (or FILM_TEST_BLENDER=1)."""
import json, os, struct, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

import numpy as np

import helpers
from helpers import REPO, TmpDirCase, load, run_main

wg = load("blender/web_glb.py", "film_web_glb_test")
BPY = REPO / "tools" / "blender" / "bpy_web_glb.py"


# --- synthetic GLBs ----------------------------------------------------------------------------------------------------
def box(sx=2.0, sy=1.0, sz=0.5, at=(0, 0, 0)):
    x, y, z = sx / 2, sy / 2, sz / 2
    V = np.array([[-x, -y, -z], [x, -y, -z], [x, y, -z], [-x, y, -z],
                  [-x, -y, z], [x, -y, z], [x, y, z], [-x, y, z]]) + np.array(at)
    F = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                  [3, 7, 6], [3, 6, 2], [0, 4, 7], [0, 7, 3], [1, 2, 6], [1, 6, 5]])
    return V, F


def grid(n=64, size=60.0, y=0.0):
    xs = np.linspace(-size / 2, size / 2, n)
    X, Z = np.meshgrid(xs, xs)
    V = np.stack([X.ravel(), np.full(X.size, y), Z.ravel()], 1)
    F = []
    for r in range(n - 1):
        for c in range(n - 1):
            a = r * n + c
            F += [[a, a + n, a + 1], [a + 1, a + n, a + n + 1]]
    return V, np.array(F)


class Glb:
    """A tiny GLB writer: meshes (V, F[, uv]), nodes, EXT_mesh_gpu_instancing, fake Draco meshes (counts + bounds
    only), animations with extras."""

    def __init__(self):
        self.bin, self.views, self.accs, self.meshes, self.nodes, self.anims, self.used = b"", [], [], [], [], [], set()

    def acc(self, arr, ctype, typ, bounds=False):
        data = arr.tobytes()
        self.views.append({"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)})
        a = {"bufferView": len(self.views) - 1, "componentType": ctype, "count": len(arr), "type": typ}
        if bounds:
            a.update(min=np.atleast_1d(arr.min(0)).tolist(), max=np.atleast_1d(arr.max(0)).tolist())
        self.accs.append(a)
        self.bin += data + b"\0" * (-len(data) % 4)
        return len(self.accs) - 1

    def mesh(self, V, F, uv=False, name=None):
        V = np.asarray(V, np.float32)
        attrs = {"POSITION": self.acc(V, 5126, "VEC3", True)}
        if uv:
            attrs["TEXCOORD_0"] = self.acc(np.zeros((len(V), 2), np.float32), 5126, "VEC2")
        idx = self.acc(np.asarray(F, np.uint32).reshape(-1), 5125, "SCALAR")
        self.meshes.append({"name": name or f"m{len(self.meshes)}", "primitives": [{"attributes": attrs,
                                                                                     "indices": idx}]})
        return len(self.meshes) - 1

    def draco_mesh(self, verts, tris, lo, hi, name=None):
        self.used.add("KHR_draco_mesh_compression")
        self.accs.append({"componentType": 5126, "count": verts, "type": "VEC3", "min": list(lo), "max": list(hi)})
        pos = len(self.accs) - 1
        self.accs.append({"componentType": 5125, "count": tris * 3, "type": "SCALAR"})
        self.meshes.append({"name": name or "d", "primitives": [{"attributes": {"POSITION": pos}, "indices": pos + 1,
                                                                 "extensions": {"KHR_draco_mesh_compression": {
                                                                     "bufferView": 0, "attributes": {"POSITION": 0}}}}]})
        return len(self.meshes) - 1

    def node(self, mesh=None, t=None, instances=None, children=None, name=None):
        n = {"name": name or f"n{len(self.nodes)}"}
        if mesh is not None:
            n["mesh"] = mesh
        if t is not None:
            n["translation"] = list(t)
        if children:
            n["children"] = children
        if instances is not None:
            self.used.add("EXT_mesh_gpu_instancing")
            if self.used & {"KHR_draco_mesh_compression"}:      # no binary: counts only
                self.accs.append({"componentType": 5126, "count": len(instances), "type": "VEC3"})
                tr = len(self.accs) - 1
            else:
                tr = self.acc(np.asarray(instances, np.float32), 5126, "VEC3")
            n["extensions"] = {"EXT_mesh_gpu_instancing": {"attributes": {"TRANSLATION": tr}}}
        self.nodes.append(n)
        return len(self.nodes) - 1

    def animation(self, name, duration, label=None):
        t = self.acc(np.array([0.0, duration], np.float32), 5126, "SCALAR", True)
        a = {"name": name, "samplers": [{"input": t, "output": t}], "channels": []}
        if label:
            a["extras"] = {"label_vi": label}
        self.anims.append(a)

    def write(self, path, roots=None):
        kids = {c for n in self.nodes for c in n.get("children") or []}
        gltf = {"asset": {"version": "2.0"}, "scene": 0,
                "scenes": [{"nodes": roots if roots is not None else [i for i in range(len(self.nodes))
                                                                       if i not in kids]}],
                "nodes": self.nodes, "meshes": self.meshes, "accessors": self.accs, "bufferViews": self.views,
                "buffers": [{"byteLength": len(self.bin)}]}
        if self.anims:
            gltf["animations"] = self.anims
        if self.used:
            gltf["extensionsUsed"] = sorted(self.used)
        js = json.dumps(gltf).encode()
        js += b" " * (-len(js) % 4)
        body = struct.pack("<II", len(js), 0x4E4F534A) + js
        if self.bin:
            body += struct.pack("<II", len(self.bin), 0x004E4942) + self.bin
        Path(path).write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)
        return str(path)


class TestInspect(TmpDirCase, unittest.TestCase):
    def test_rendered_triangles_count_every_placement_and_instance(self):
        g = Glb()
        m = g.mesh(*box())                                           # 12 tris
        g.node(m)                                                    # 1 placement
        g.node(m, instances=[[i, 0, 0] for i in range(5)])           # 5 GPU instances
        info = wg.inspect(g.write(self.tmp / "a.glb"))
        self.assertEqual((info["unique_tris"], info["rendered_tris"], info["instances"]), (12, 72, 5))
        self.assertEqual((info["meshes"], info["instanced_meshes"], info["budget"], info["compressed"]),
                         (1, 1, "ok", None))
        self.assertEqual(info["bbox_source"], "vertices")
        self.assertAlmostEqual(info["bbox"]["max"][0], 5.0, places=3)

    def test_budget_verdicts_on_compressed_counts(self):
        g = Glb()
        peak = g.draco_mesh(400_000, 800_000, (-1, 0, -1), (1, 3, 1), "peak")
        g.node(peak, instances=[[i, 0, 0] for i in range(198)])
        info = wg.inspect(g.write(self.tmp / "heavy.glb"))
        self.assertEqual(info["rendered_tris"], 800_000 * 198)
        self.assertEqual((info["budget"], info["compressed"], info["bbox_source"]), ("refuse", "draco", "accessor-bounds"))
        g = Glb()
        g.node(g.draco_mesh(3_000_000, 6_000_000, (0, 0, 0), (1, 1, 1)))
        self.assertEqual(wg.inspect(g.write(self.tmp / "six.glb"))["budget"], "warn")
        self.assertEqual(wg.budget_verdict(4_999_999), "ok")
        self.assertEqual(wg.budget_verdict(15_000_001), "refuse")

    def test_terrain_sentinels_and_a_tree_on_the_hole_are_stray(self):
        V, F = grid(64, 60.0)
        V[:8, 1] = -50_000.0                                         # heightfield sentinel vertices
        g = Glb()
        t = g.mesh(V, F, name="terrain")
        g.node(t)
        tree = g.mesh(*box(0.5, 2.0, 0.5), name="tree")
        pos = [[x, 1.0, z] for x in range(-20, 20, 4) for z in range(-20, 20, 4)] + [[5.0, -50_000.0, 5.0]]
        g.node(tree, instances=pos)
        info = wg.inspect(g.write(self.tmp / "terrain.glb"))
        self.assertTrue(info["stray"]["verdict"], info["stray"])
        self.assertLess(info["bbox"]["min"][1], -49_000)
        rb = info["robust_bbox"]
        self.assertGreater(rb["min"][1], -5.0, "the robust box is the real terrain")
        self.assertLess(abs(rb["max"][0] - 30.0), 1.0)
        lines = wg.summary_lines(info)
        self.assertTrue(any("điểm lạc" in l for l in lines), lines)
        mask = wg.stray_mask(np.array(pos))
        self.assertEqual(mask.tolist(), [False] * (len(pos) - 1) + [True])

    def test_a_dense_small_part_does_not_hide_a_wide_sparse_one(self):
        rng = np.random.default_rng(1)
        dense = rng.normal(0, 0.5, (20_000, 3))
        wide = np.stack([np.linspace(-30, 30, 200), np.zeros(200), np.linspace(-30, 30, 200)], 1)
        rb = wg.robust_box(np.concatenate([dense, wide, [[0, -50_000, 0]]]))
        self.assertLess(rb["min"][0], -29)
        self.assertGreater(rb["min"][1], -10)

    def test_animations_morphs_and_bad_files(self):
        g = Glb()
        g.node(g.mesh(*box()))
        g.animation("flap", 2.0, "Vỗ cánh bay")
        info = wg.inspect(g.write(self.tmp / "a.glb"))
        self.assertEqual(info["animations"], [{"name": "flap", "duration": 2.0, "channels": 0}])
        (self.tmp / "bad.glb").write_bytes(b"not a glb at all, really")
        with self.assertRaises(wg.WebGlbError):
            wg.inspect(str(self.tmp / "bad.glb"))


class TestAllocate(unittest.TestCase):
    def test_budget_is_met_with_floors_proxies_and_instances(self):
        meshes = [{"name": "peak", "tris": 800_000, "instances": 198}, {"name": "terrain", "tris": 500_000, "instances": 1},
                  {"name": "rock", "tris": 40, "instances": 3}]
        t = wg.allocate(meshes, 300_000, proxy_from=64, proxy_tris=1500)
        total = sum(t[m["name"]] * m["instances"] for m in meshes)
        self.assertLessEqual(total, 300_000)
        self.assertLessEqual(t["peak"], 1500, "used 198 times: a proxy first")
        self.assertEqual(t["rock"], 40, "never above its own triangles, floor kept")
        self.assertGreater(t["terrain"], 1000)
        self.assertEqual(wg.allocate([{"name": "a", "tris": 100, "instances": 1}], 1000), {"a": 100})
        floors = wg.allocate([{"name": "a", "tris": 10_000, "instances": 1000}], 1000, min_tris=64)
        self.assertEqual(floors, {"a": 64}, "unreachable budget: the floors")


class TestMeshReport(TmpDirCase, unittest.TestCase):
    def test_open_box_and_two_islands(self):
        V, F = box()
        F_open = F[2:]                                               # one quad face (two tris) removed
        V2, F2 = box(0.2, 0.2, 0.2, at=(3, 0, 0))
        rep = wg.mesh_report([{"name": "than", "V": V, "F": F_open, "has_uv": True, "instances": 1},
                              {"name": "vay", "V": V2, "F": F2, "has_uv": False, "instances": 1}])
        t = rep["totals"]
        self.assertEqual((t["boundary_edges"], t["overshared_edges"], t["islands"]), (4, 0, 2))
        self.assertEqual((t["watertight"], t["has_uv"], t["tris"]), (False, False, 22))
        self.assertEqual(len(rep["segments"]["boundary"]), 4 * 6)
        seg = np.array(rep["segments"]["boundary"]).reshape(-1, 2, 3)
        self.assertTrue(np.allclose(np.abs(seg[:, :, 2]), 0.25), "the hole is on the z = -0.25 face")
        self.assertEqual([m["name"] for m in rep["meshes"]], ["than", "vay"])
        self.assertEqual((rep["meshes"][0]["watertight"], rep["meshes"][1]["watertight"]), (False, True))
        self.assertTrue(any("not watertight" in w for w in rep["warnings"]))
        self.assertTrue(any("no UV" in w for w in rep["warnings"]))
        self.assertEqual((rep["version"], rep["space"]), (1, "gltf"))

    def test_overshared_degenerate_and_truncation(self):
        V, F = box()
        F = np.concatenate([F, [[0, 2, 7]], [[1, 1, 2]]])           # a fin on edge 0-2 + a degenerate triangle
        rep = wg.mesh_report([{"name": "x", "V": V, "F": F, "has_uv": True}], max_segments=1)
        self.assertGreaterEqual(rep["totals"]["overshared_edges"], 1)
        self.assertEqual(rep["totals"]["degenerate_tris"], 1)
        self.assertTrue(rep["segments"]["truncated"])
        self.assertLessEqual(len(rep["segments"]["boundary"]), 6)

    def test_report_glb_writes_the_sidecar_and_refuses_draco(self):
        g = Glb()
        V, F = box()
        g.node(g.mesh(V, F[2:], uv=True, name="than"))
        g.node(g.mesh(*box(0.2, 0.2, 0.2, at=(3, 0, 0)), uv=True), instances=[[0, 0, 0], [1, 0, 0]])
        g.animation("flap", 1.0, "Vỗ cánh bay")
        glb = g.write(self.tmp / "phoi.glb")
        motion = self.tmp / "phoi_motion.json"
        motion.write_text(json.dumps({"version": 1, "actions": {"flap": {"fps": 24, "metrics": {
            "slide_mm": {"value": 7.5, "limit": 5, "ok": False, "where": "foot.L frames 12-20"},
            "kink_deg": {"value": None, "ok": None, "why": "no chain of 6+ bones"}}, "ok": False}}}), encoding="utf-8")
        code, out, err = run_main(wg.main, ["report", glb, "--motion", str(motion)])
        self.assertEqual(code, 0, err)
        rep = json.loads((self.tmp / "phoi_mesh.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["totals"]["boundary_edges"], 4)
        self.assertEqual(rep["meshes"][1]["instances"], 2)
        self.assertEqual(rep["actions"][0]["label_vi"], "Vỗ cánh bay")
        self.assertEqual(rep["motion"]["flap"]["metrics"]["slide_mm"]["ok"], False, "copied verbatim")
        self.assertEqual(run_main(wg.main, ["report", glb])[0], 2, "the sidecar exists: never overwritten")
        d = Glb()
        d.node(d.draco_mesh(8, 12, (0, 0, 0), (1, 1, 1)))
        code, _, err = run_main(wg.main, ["report", d.write(self.tmp / "d.glb")])
        self.assertEqual(code, 2)
        self.assertIn("draco-compressed", err)

    def test_names(self):
        self.assertEqual(wg.sidecar_name("/a/x_preview.glb").replace("\\", "/"), "/a/x_mesh.json")
        self.assertEqual(wg.sidecar_name("/a/x.glb").replace("\\", "/"), "/a/x_mesh.json")
        self.assertEqual(wg.preview_name("/a/x.glb").replace("\\", "/"), "/a/x_preview.glb")
        self.assertEqual(wg.motion_name("/a/huy_v3.blend").replace("\\", "/"), "/a/huy_v3_motion.json")
        (self.tmp / "huy_v3.blend").write_bytes(b"x")
        self.assertIsNone(wg.find_lod(self.tmp / "huy_v3.blend"))
        (self.tmp / "huy_lod1.blend").write_bytes(b"x")
        self.assertEqual(Path(wg.find_lod(self.tmp / "huy_v3.blend")).name, "huy_lod1.blend")
        (self.tmp / "huy_v3_lod1.blend").write_bytes(b"x")
        self.assertEqual(Path(wg.find_lod(self.tmp / "huy_v3.blend")).name, "huy_v3_lod1.blend")

    def test_load_motion_takes_the_shared_schema_verbatim(self):
        p = self.tmp / "m.json"
        act = {"fps": 24, "frames": [1, 48], "metrics": {"linear_ratio": {"value": 0.1, "limit": 0.05, "ok": False}}}
        p.write_text(json.dumps({"version": 1, "actions": {"walk": act, "flap": {"metrics": {}}}}), encoding="utf-8")
        self.assertEqual(wg.load_motion(str(p), ["walk"]), {"walk": act})
        self.assertEqual(set(wg.load_motion(str(p))), {"walk", "flap"})
        self.assertEqual(wg.load_motion(str(self.tmp / "none.json")), {})


class TestCheckCli(TmpDirCase, unittest.TestCase):
    def test_exit_codes_and_json(self):
        g = Glb()
        g.node(g.mesh(*box()), instances=[[i, 0, 0] for i in range(10)])
        glb = g.write(self.tmp / "a.glb")
        code, out, _ = run_main(wg.main, ["check", glb])
        self.assertEqual(code, 0)
        self.assertIn("tam giác render 120 (10 instance)", out)
        code, out, _ = run_main(wg.main, ["check", glb, "--warn-tris", "50", "--max-tris", "100"])
        self.assertEqual(code, 1)
        self.assertIn("REFUSE", out)
        code, out, _ = run_main(wg.main, ["check", glb, "--json"])
        self.assertEqual(json.loads(out)["rendered_tris"], 120)
        self.assertEqual(run_main(wg.main, ["check", str(self.tmp / "none.glb")])[0], 2)

    def test_tools_is_plan_only(self):
        with mock.patch.object(wg, "find_blender", lambda x=None: None), \
                mock.patch.object(wg.subprocess, "run", side_effect=AssertionError("nothing runs")):
            code, out, _ = run_main(wg.main, ["tools"])
        self.assertEqual(code, 0)
        self.assertIn("nothing is downloaded", out)
        src = (REPO / "tools" / "blender" / "web_glb.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"urllib|urlopen|requests\.|curl |wget ")


FAKE_BLENDER = r'''
import json, os, struct, sys
argv = sys.argv[1:]
log = os.environ.get("FAKE_WEBGLB_LOG")
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": argv, "cwd": os.getcwd()}) + "\n")
rest = argv[argv.index("--") + 1:]
def opt(k):
    return rest[rest.index(k) + 1] if k in rest else None
def glb(path, tris):
    gltf = {"asset": {"version": "2.0"}, "accessors": [{"count": 3, "type": "VEC3", "componentType": 5126,
            "min": [0, 0, 0], "max": [1, 1, 1]}, {"count": tris * 3, "type": "SCALAR", "componentType": 5125}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}], "nodes": [{"mesh": 0}],
            "scenes": [{"nodes": [0]}], "extensionsUsed": ["KHR_draco_mesh_compression"]}
    js = json.dumps(gltf).encode(); js += b" " * (-len(js) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js
    open(path, "wb").write(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)
stats = opt("--stats")
if opt("--skip-if") == "same":
    json.dump({"unchanged": True, "fingerprint": "same"}, open(stats, "w")); sys.exit(0)
if os.environ.get("FAKE_WEBGLB_FAIL"):
    print("Error: boom"); sys.exit(1)
if opt("--preview"):
    glb(opt("--preview"), int(os.environ.get("FAKE_WEBGLB_TRIS", "1000")))
if opt("--full"):
    glb(opt("--full"), 50000)
if opt("--mesh-report"):
    json.dump({"version": 1, "totals": {"boundary_edges": 4}}, open(opt("--mesh-report"), "w"))
if stats:
    json.dump({"fingerprint": "fp1", "warnings": ["1 hair curves object(s) dropped"]}, open(stats, "w"))
'''


def make_exe(folder, name, source):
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


class TestExportCli(TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        (self.tmp / "bin").mkdir()
        self.exe = make_exe(self.tmp / "bin", "blender", FAKE_BLENDER)
        self.log = self.tmp / "argv.log"
        # the temp folder is a lab root (pathsafe, #99): on Windows it is on C:
        self.env = mock.patch.dict(os.environ, {"FAKE_WEBGLB_LOG": str(self.log), "FILM_OUT_ROOTS": str(self.tmp)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.blend = self.tmp / "work" / "huy_v3.blend"
        self.blend.parent.mkdir()
        self.blend.write_bytes(b"BLENDER")
        self.out = self.tmp / "out"

    def calls(self):
        return [json.loads(l) for l in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def export(self, *extra):
        return run_main(wg.main, ["export", str(self.blend), "--blender", str(self.exe), *map(str, extra)])

    def test_preview_preset_full_sidecar_and_never_overwrite(self):
        code, out, err = self.export("--out", self.out / "huy_preview.glb", "--preview", "--full-out", self.out / "huy.glb")
        self.assertEqual(code, 0, err + out)
        (call,) = self.calls()
        argv = call["argv"]
        self.assertEqual(argv[0:3], ["-b", "--factory-startup", str(self.blend.resolve())])
        self.assertIn("bpy_web_glb.py", argv[argv.index("-P") + 1])
        rest = argv[argv.index("--") + 1:]
        for k, v in (("--max-tris", "300000"), ("--texture-size", "1024"), ("--image-format", "webp"),
                     ("--compress", "draco"), ("--animations", "auto"), ("--lod", "auto")):
            self.assertEqual(rest[rest.index(k) + 1], v, k)
        self.assertTrue(rest[rest.index("--mesh-report") + 1].endswith("huy_mesh.json"))
        self.assertEqual(Path(call["cwd"]).resolve(), self.out.resolve(), "Blender runs in the output folder")
        self.assertIn("WARN 1 hair curves", out)
        self.assertTrue((self.out / "huy_preview.glb").is_file() and (self.out / "huy.glb").is_file())
        code, _, err = self.export("--out", self.out / "huy_preview.glb", "--preview")
        self.assertEqual(code, 2)
        self.assertIn("never overwritten", err)

    def test_relative_out_outside_the_lab_is_refused(self):
        # #99: a relative --out from a folder outside the lab (C:\ on the lab PC) would land there: refused, no Blender
        import tempfile, shutil
        elsewhere = tempfile.mkdtemp(prefix="film-test-outside-", dir=helpers.SYSTEM_TMP)  # outside the lab
        self.addCleanup(shutil.rmtree, elsewhere, True)
        cwd = os.getcwd()
        os.chdir(elsewhere)
        self.addCleanup(os.chdir, cwd)
        code, _, err = self.export("--out", "rel_preview.glb", "--preview")
        self.assertEqual(code, 2, err)
        self.assertIn("relative path", err)
        code, _, err = self.export("--out", self.out / "abs_preview.glb", "--preview", "--full-out", "rel.glb")
        self.assertEqual(code, 2, err)
        self.assertIn("--full-out", err)
        self.assertEqual(self.calls(), [], "refused before Blender")
        self.assertEqual(os.listdir(elsewhere), [])

    def test_dry_run_lod_sibling_motion_and_skip(self):
        (self.blend.parent / "huy_lod1.blend").write_bytes(b"B")
        (self.blend.parent / "huy_v3_motion.json").write_text('{"version": 1, "actions": {}}', encoding="utf-8")
        code, out, err = self.export("--out", self.out / "p.glb", "--preview", "--full-out", self.out / "f.glb", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("lod:", out)
        lines = [l for l in out.splitlines() if "bpy_web_glb.py" in l]
        self.assertEqual(len(lines), 2, "LOD file for the preview, the original for the full GLB + sidecar")
        self.assertIn("huy_lod1.blend", lines[0])
        self.assertIn("--motion", lines[1])
        self.assertEqual(self.calls(), [], "dry run: nothing ran")
        code, out, err = self.export("--out", self.out / "q.glb", "--preview", "--lod", "off", "--skip-if", "same")
        self.assertEqual(code, 0, err)
        self.assertIn("unchanged", out)
        self.assertFalse((self.out / "q.glb").exists())

    def test_refusals_failures_budget_and_glb_input(self):
        self.assertEqual(self.export("--out", self.out / "x.txt")[0], 2)
        self.assertEqual(run_main(wg.main, ["export", str(self.tmp / "none.blend"), "--out", str(self.out / "a.glb")])[0], 2)
        self.assertEqual(self.export("--out", self.out / "a.glb", "--full-out", self.out / "b.glb")[0], 2,
                         "--full-out needs --preview")
        with mock.patch.object(wg, "find_blender", lambda x=None: None):
            code, _, err = run_main(wg.main, ["export", str(self.blend), "--out", str(self.out / "a.glb")])
        self.assertEqual(code, 2)
        self.assertIn("no Blender", err)
        with mock.patch.dict(os.environ, {"FAKE_WEBGLB_FAIL": "1"}):
            self.assertEqual(self.export("--out", self.out / "f.glb", "--preview", "--lod", "off")[0], 1)
        with mock.patch.dict(os.environ, {"FAKE_WEBGLB_TRIS": "20000000"}):
            code, out, _ = self.export("--out", self.out / "big.glb", "--max-tris", "300000", "--lod", "off")
        self.assertEqual(code, 1, "over the refuse budget")
        self.assertIn("REFUSE", out)
        g = Glb()
        g.node(g.mesh(*box()))
        src = g.write(self.tmp / "phoi.glb")
        code, _, err = run_main(wg.main, ["export", src, "--blender", str(self.exe), "--out", str(self.out / "phoi_preview.glb"),
                                          "--preview"])
        self.assertEqual(code, 0, err)
        argv = self.calls()[-1]["argv"]
        self.assertNotIn(str(Path(src).resolve()), argv[:3], "a .glb is imported by the script, not opened")
        self.assertEqual(argv[argv.index("--import-glb") + 1], str(Path(src).resolve()))


class TestBpySource(unittest.TestCase):
    def test_compiles_and_uses_the_agreed_exporter_options(self):
        src = BPY.read_text(encoding="utf-8")
        compile(src, str(BPY), "exec")
        for needle in ('export_animation_mode="ACTIONS"', "export_gpu_instances", "export_draco_mesh_compression_enable",
                       "export_meshopt_compression_enable", "new_from_object", "export_skins=bool(animated)",
                       "return _motion_bpy().action_fcurves(action)", '"label_vi"', "remove_doubles",
                       '"VOXEL"'):
            self.assertIn(needle, src)
        # #157: the F-curve reader is motion_bpy's, not a private copy (no layers > strips > channelbags loop here)
        self.assertNotIn("r4-dedupe", src)
        self.assertNotIn("channelbags\", None)", src)
        self.assertEqual(src.count("def action_fcurves("), 1)
        self.assertNotIn("render.render", src, "never renders")
        self.assertNotIn("save_as_mainfile", src, "never saves the .blend")
        wsrc = (REPO / "tools" / "blender" / "web_glb.py").read_text(encoding="utf-8")
        self.assertNotRegex(wsrc, r"^\s*import (bpy|numpy)", "stdlib at import, no bpy")


def real_blender():
    if os.environ.get("FILM_TEST_BLENDER") == "1" or os.name == "nt":
        return wg.find_blender()
    return None


BLENDER = real_blender()


def machine_snapshot():
    """What else ran when an export hit its 110 s limit (#234): the other Blender processes, free memory and the
    GPU lock's holder (read-only: `gpu_run.py status`). Never raises."""
    lines = ["", "--- machine when the export timed out (#234) ---"]
    probes = [[sys.executable, str(REPO / "tools" / "gpu_run.py"), "status"]]
    if os.name == "nt":
        probes.append(["powershell", "-NoProfile", "-Command",
                       "Get-CimInstance Win32_Process -Filter \"Name='blender.exe'\" | ForEach-Object { "
                       "'{0} cpu={1}s {2}' -f $_.ProcessId, [int](($_.KernelModeTime + $_.UserModeTime) / 1e7), "
                       "($_.CommandLine -replace '^(.{0,200}).*', '$1') }; "
                       "$o = Get-CimInstance Win32_OperatingSystem; "
                       "'free RAM {0:N1} GB, free commit {1:N1} GB' -f ($o.FreePhysicalMemory / 1MB), "
                       "($o.FreeVirtualMemory / 1MB)"])
    for cmd in probes:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace",
                               stdin=subprocess.DEVNULL)
            lines.append((r.stdout or r.stderr).strip()[:3000])
        except (OSError, subprocess.SubprocessError) as e:
            lines.append(f"{os.path.basename(cmd[0])}: {type(e).__name__}")
    return os.linesep.join(lines) + os.linesep


@unittest.skipUnless(BLENDER, "the real Blender runs on Windows only (or FILM_TEST_BLENDER=1)")
class TestWebGlbBlender(TmpDirCase, unittest.TestCase):
    """Background Blender, CPU, no render; outputs in the test's temp folder (set TMP/TEMP off C:).

    LOAD-SENSITIVE (#234): test_heavy_static_scene_fits_the_budget hit the export's 110 s limit twice inside a batch
    of Blender tests while it takes 16-23 s alone (the export itself: 9-11 s in Blender, decimate 5.5 s, mesh report
    2.6 s). Measured 2026-12-02: 24 busy CPU threads slow it by 12 % only and memory was free, so plain CPU load is
    not the cause; the limit stays at 110 s and a timeout now reports the machine's state (machine_snapshot).
    Seen once in 7 runs the same day: Blender 5.3 died in the export's "budget" step with EXCEPTION_ACCESS_VIOLATION
    in blender::bke::ntree_copy_data under the threaded depsgraph evaluation (deg_update_eval_copy_datablock), i.e. a
    race inside Blender while bpy_web_glb.py changes the scene; a crashing Blender that Windows then dumps is the
    likeliest way to the 110 s (not proven: no timeout was caught with the snapshot yet)."""

    def setUp(self):
        super().setUp()
        # the temp folder is a lab root for web_glb's path check (#99): with TMP on C: it is otherwise refused
        env = mock.patch.dict(os.environ, {"FILM_OUT_ROOTS": str(self.tmp)})
        env.start()
        self.addCleanup(env.stop)

    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.scenes = Path(tempfile.mkdtemp(prefix="film-webglb-scenes-"))
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P",
                            str(REPO / "tests" / "fixtures" / "web_glb" / "build_scenes.py"), "--", str(cls.scenes)],
                           capture_output=True, timeout=120, cwd=str(cls.scenes))
        if r.returncode:
            raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.scenes, ignore_errors=True)

    def export(self, src, *extra):
        code, out, err = run_main(wg.main, ["export", str(src), "--blender", BLENDER, "--timeout", "110", *map(str, extra)])
        if code and "TimeoutExpired" in err:
            err += machine_snapshot()
        self.assertEqual(code, 0, out + err)
        return out

    def test_heavy_static_scene_fits_the_budget(self):
        out = self.tmp / "heavy_preview.glb"
        self.export(self.scenes / "heavy.blend", "--out", out, "--preview")
        info = wg.inspect(str(out))
        st = json.loads((self.tmp / "heavy_preview.glb.json").read_text(encoding="utf-8"))
        self.assertLessEqual(info["rendered_tris"], 300_000)
        self.assertIn("EXT_mesh_gpu_instancing", info["extensions_used"])
        self.assertEqual((info["compressed"], info["instances"]), ("draco", 199), "the tree on the hole is dropped")
        self.assertLess(os.path.getsize(out), 20 * 2 ** 20)
        self.assertEqual((st["clamped_verts"], st["dropped_stray_instances"], st["textures"]["resized"]), (8, 1, 1))
        self.assertFalse(info["stray"]["verdict"], "clamped and dropped: the preview frames right")
        rep = json.loads((self.tmp / "heavy_mesh.json").read_text(encoding="utf-8"))
        self.assertTrue(rep["stray"]["verdict"], "the sidecar describes the full scene")
        self.assertEqual(rep["totals"]["boundary_edges"], 512, "the terrain grid's open border")
        # same file, same fingerprint: --skip-if writes only the unchanged note
        out2 = self.tmp / "again.glb"
        text = self.export(self.scenes / "heavy.blend", "--out", out2, "--preview", "--skip-if", st["fingerprint"])
        self.assertIn("unchanged", text)
        self.assertFalse(out2.exists())

    def test_actions_skins_labels_hair(self):
        out, full = self.tmp / "anim_preview.glb", self.tmp / "anim.glb"
        self.export(self.scenes / "anim.blend", "--out", out, "--preview", "--full-out", full)
        for f in (out, full):
            info = wg.inspect(str(f))
            self.assertEqual(sorted(a["name"] for a in info["animations"]), ["blink_sk", "flap", "fold", "walk"])
            self.assertEqual((info["skins"], info["morph_targets"]), (1, 1))
        gltf, _ = wg.read_chunks(str(out))
        labels = {a["name"]: (a.get("extras") or {}).get("label_vi") for a in gltf["animations"]}
        self.assertEqual(labels["flap"], "Vỗ cánh bay")
        rep = json.loads((self.tmp / "anim_mesh.json").read_text(encoding="utf-8"))
        self.assertEqual({a["name"]: a.get("label_vi") for a in rep["actions"]}["fold"], "Gập cánh đáp")
        self.assertEqual(rep["dropped"]["hair_curves"], 1)
        st = json.loads((self.tmp / "anim_preview.glb.json").read_text(encoding="utf-8"))
        self.assertTrue(st["animated"])
        out3 = self.tmp / "anim_meshopt.glb"
        self.export(self.scenes / "anim.blend", "--out", out3, "--max-tris", "300000", "--compress", "meshopt",
                    "--no-mesh-report")
        self.assertEqual(wg.inspect(str(out3))["compressed"], "meshopt")

    def test_lod_collection_makes_the_preview(self):
        out = self.tmp / "l_preview.glb"
        self.export(self.scenes / "lodcoll.blend", "--out", out, "--preview", "--full-out", self.tmp / "l.glb")
        st = json.loads((self.tmp / "l_preview.glb.json").read_text(encoding="utf-8"))
        self.assertEqual(st["lod"], "creature_LOD1")
        self.assertEqual(wg.inspect(str(out))["unique_tris"], 80, "the LOD1 icosphere")
        full = wg.inspect(str(self.tmp / "l.glb"))
        self.assertEqual((full["meshes"], full["unique_tris"] > 10_000), (1, True), "the full GLB leaves *_LOD out")


if __name__ == "__main__":
    unittest.main()
