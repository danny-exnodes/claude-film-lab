"""Issue #242: blender.py retopo (the registered AutoRemesher CLI, never downloaded; report: manifold,
self-intersections, density) with a fake Blender and a fake remesher, and the Blender-free numbers of
tools/blender/meshtopo.py (OBJ, topology, density)."""
import json, os, unittest
from unittest import mock

import numpy as np

import helpers
from test_blender import FAKE, make_exe

MT = helpers.load("blender/meshtopo.py", "film_meshtopo_t")
bl = helpers.load("blender/blender.py", "film_blender_cli_retopo")
RU = next(m for m in bl._cli_modules() if m.__name__.endswith("retopouv"))


def cube(quads=True, at=(0, 0, 0), s=1.0):
    V = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float) * s + np.array(at, float)
    Q = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
    return V, (Q if quads else [t for q in Q for t in ([q[0], q[1], q[2]], [q[0], q[2], q[3]])])


class TestMeshTopo(helpers.TmpDirCase, unittest.TestCase):
    def test_closed_cube_is_manifold(self):
        V, F = cube()
        t = MT.topo(V, F)
        self.assertTrue(t["manifold"])
        self.assertEqual((t["faces"], t["quads"], t["tris"], t["boundary_edges"], t["islands"], t["euler"]),
                         (6, 6, 12, 0, 1, 2))
        self.assertEqual(MT.valence(V, F)["valence_hist"]["3"], 8)
        self.assertEqual(MT.valence(V, F)["irregular_vert_share"], 1.0)

    def test_open_overshared_bowtie_loose(self):
        V, F = cube()
        t = MT.topo(V, F[:-1])
        self.assertFalse(t["manifold"])
        self.assertEqual(t["boundary_edges"], 4)
        V2 = np.vstack([V, [[0.5, 0.5, 3.0]]])              # a fin on an edge of the cube: that edge has 3 faces
        t = MT.topo(V2, F + [[0, 1, 8]])
        self.assertEqual((t["overshared_edges"], t["boundary_edges"]), (1, 2))
        self.assertFalse(t["manifold"])
        Vb, Fb = cube(at=(1, 1, 1))                         # two cubes sharing ONE corner vertex: a bow-tie
        Fb = [[7 if i == 0 else i + 8 for i in f] for f in Fb]
        t = MT.topo(np.vstack([V, Vb]), F + Fb)
        self.assertEqual((t["nonmanifold_verts"], t["boundary_edges"], t["overshared_edges"]), (1, 0, 0))
        self.assertEqual(t["islands"], 2, "islands are joined through edges, not through a single vertex")
        self.assertEqual(t["loose_verts"], 1, "vertex 8 (the second cube's own corner 0) is unused")
        self.assertFalse(t["manifold"])
        t = MT.topo(*cube(quads=False))
        self.assertTrue(t["manifold"])
        self.assertEqual((t["triangles"], t["quads"]), (12, 0))

    def test_flipped_face_is_still_one_fan(self):
        V, F = cube()
        F = [list(reversed(F[0]))] + F[1:]
        self.assertEqual(MT.topo(V, F)["nonmanifold_verts"], 0)

    def test_obj_round_trip_and_errors(self):
        V, F = cube()
        p = str(self.tmp / "c.obj")
        MT.write_obj(p, V, F)
        V2, F2 = MT.read_obj(p)
        np.testing.assert_allclose(V2, V)
        self.assertEqual(F2, F)
        (self.tmp / "n.obj").write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nf 1/1/1 2/1/1 -1/1/1\nf 1 1 2\n")
        V3, F3 = MT.read_obj(str(self.tmp / "n.obj"))
        self.assertEqual(F3, [[0, 1, 2]], "v/vt/vn corners, negative index, degenerate face dropped")
        (self.tmp / "bad.obj").write_text("v 0 0 0\nf 1 2 3\n")
        with self.assertRaises(MT.ObjError):
            MT.read_obj(str(self.tmp / "bad.obj"))
        with self.assertRaises(MT.ObjError):
            MT.read_obj(str(self.tmp / "missing.obj"))

    def test_density_bands_and_regions(self):
        # a long strip along y: fine quads (0.1) for y < 1, coarse (0.5) after -> the first bands are denser
        ys = np.concatenate([np.arange(0, 1, 0.1), np.arange(1, 5.01, 0.5)])
        V = np.array([[x, y, 0.0] for y in ys for x in (0.0, 0.1)])
        F = [[2 * i, 2 * i + 1, 2 * i + 3, 2 * i + 2] for i in range(len(ys) - 1)]
        d = MT.density_bands(V, F, bands=5)
        self.assertEqual(d["axis"], "y")
        self.assertEqual(sum(b["faces"] for b in d["bands"]), len(F))
        self.assertLess(d["bands"][0]["edge_median"], d["bands"][-1]["edge_median"])
        self.assertLessEqual(d["densest_vs_median"], 1.0)
        lab = (V[:, 1] >= 1).astype(int)
        r = MT.density_regions(V, F, lab, ["head", "body"])
        self.assertEqual(r["head"]["faces"] + r["body"]["faces"], len(F))
        self.assertLess(r["head"]["edge_median"], r["body"]["edge_median"])
        got = MT.nearest_labels(np.array([[0.05, 0.2, 0], [0.05, 4.0, 0]]), V, lab)
        self.assertEqual(got.tolist(), [0, 1])


RETOPO_FAKE = r'''
import json, os, shutil, sys
_argv = sys.argv[1:]
_script = _argv[_argv.index("-P") + 1] if "-P" in _argv else ""
if _script.endswith("retopo_bpy.py"):
    with open(os.environ["FAKE_BLENDER_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps(_argv) + "\n")
    rest = _argv[_argv.index("--") + 1:]
    opt, i = {}, 0
    while i < len(rest):
        if i + 1 < len(rest) and not rest[i + 1].startswith("--"):
            opt[rest[i]] = rest[i + 1]; i += 2
        else:
            opt[rest[i]] = True; i += 1
    if os.environ.get("FAKE_BLENDER_FAIL") == opt["--stage"]:
        print("Error: Python: Traceback ... bmesh exploded", flush=True)
        sys.exit(1)
    if opt["--stage"] == "export":
        open(opt["--obj"], "w").write("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        json.dump({"tris": 1}, open(opt["--json"], "w"))
        print("film-blender: export: 3 verts, 1 tris", flush=True)
        sys.exit(0)
    assert os.path.isfile(opt["--obj"]), opt["--obj"]
    out, name = opt["--out"], opt["--name"]
    files = {"blend": name + "_retopo.blend", "glb": name + "_retopo.glb", "obj": name + "_retopo.obj",
             "json": "retopo.json"}
    for k in ("blend", "glb", "obj"):
        open(os.path.join(out, files[k]), "wb").write(b"fake")
    bad = os.environ.get("FAKE_RETOPO_OPEN") == "1"
    rep = {"tool": "tools/blender/retopo_bpy.py build", "blender": "5.3.0", "name": name, "files": files, "notes": [],
           "remeshed_obj": opt["--obj"], "labels": opt.get("--labels"), "drop": opt.get("--drop-labels"),
           "topo": {"verts": 8, "faces": 6, "tris": 12, "quads": 6, "triangles": 0, "ngons": 0,
                    "boundary_edges": 4 if bad else 0, "overshared_edges": 0, "nonmanifold_verts": 0, "loose_verts": 0,
                    "islands": 1, "largest_island_share": 1.0, "euler": 2, "manifold": not bad},
           "valence": {"irregular_vert_share": 1.0, "valence_hist": {"3": 8}},
           "density": {"axis": "y", "edge_median": 1.0, "densest_vs_median": 0.5,
                       "bands": [{"lo": 0, "hi": 1, "faces": 6, "face_share": 1.0, "edge_median": 0.5},
                                 {"lo": 1, "hi": 2, "faces": 0, "face_share": 0.0, "edge_median": None}]},
           "self_intersections": {"pairs": 0, "faces": 0, "face_share": 0.0, "by_band": [0, 0]},
           "hausdorff": {"h95_pct_len": 0.06, "max_pct_len": 0.4, "samples": int(opt["--samples"])},
           "env_gpu_held": os.environ.get("FILM_GPU_HELD")}
    json.dump(rep, open(os.path.join(out, "retopo.json"), "w"))
    print("film-blender: retopo: 6 faces", flush=True)
    sys.exit(0)
'''

REMESHER_FAKE = r'''
import json, os, sys, time
a = sys.argv[1:]
with open(os.environ["FAKE_REMESHER_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(a) + "\n")
print("fake autoremesher", a)
if os.environ.get("FAKE_REMESHER") == "fail":
    print("QuadCover exploded")
    sys.exit(7)
if os.environ.get("FAKE_REMESHER") == "slow":
    time.sleep(30)
if os.environ.get("FAKE_REMESHER") != "nofile":
    open(a[a.index("-o") + 1], "w").write("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n")
'''


class RetopoCase(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log, self.rlog = self.tmp / "argv.log", self.tmp / "remesher.log"
        exe = make_exe(self.bin, "blender", RETOPO_FAKE + FAKE)
        tools = self.tmp / "lab-tools"
        (tools / "autoremesher-9.9.9").mkdir(parents=True)
        rex = make_exe(tools / "autoremesher-9.9.9", "autoremesher", REMESHER_FAKE)
        self.lock = self.tmp / "lock.json"
        self.entry = {"name": "autoremesher", "version": "9.9.9", "exe": rex.name, "license": "MIT"}
        self.lock.write_text(json.dumps({"models": [], "tools": [self.entry]}), encoding="utf-8")
        env = {"FILM_BLENDER": str(exe), "FAKE_BLENDER_LOG": str(self.log), "FAKE_REMESHER_LOG": str(self.rlog),
               "FAKE_BLENDER_SPEC_PY": str(helpers.TOOLS / "blender" / "spec.py"), "FILM_LAB_TOOLS": str(tools),
               "FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock")}
        self.patches = [mock.patch.dict(os.environ, env), mock.patch.object(RU, "LOCK", str(self.lock))]
        for p in self.patches:
            p.start()
        for k in ("FAKE_BLENDER_FAIL", "FAKE_REMESHER", "FAKE_RETOPO_OPEN", "FILM_GPU_HELD"):
            os.environ.pop(k, None)
        self.src = self.tmp / "long_hero_v02.glb"
        self.src.write_bytes(b"glTF-fake")
        self.out = self.tmp / "retopo_v01"

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        super().tearDown()

    def cli(self, *argv):
        return helpers.run_main(bl.main, [str(a) for a in argv])

    def calls(self, log=None):
        log = log or self.log
        if not log.exists():
            return []
        return [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines() if l.strip()]


class TestRetopoCli(RetopoCase):
    def test_registered(self):
        self.assertIn("retopouv", bl.CLI_MODULES)
        self.assertEqual(RU.out_name("chuc-long_hero_v02.glb"), "chuc-long_v02")
        self.assertEqual(RU.out_name("hero.obj"), "hero")

    def test_happy_path_three_steps_no_gpu_lock(self):
        code, so, err = self.cli("retopo", self.src, "--out", self.out, "--faces", 5000, "--adaptivity", 0.5)
        self.assertEqual(code, 0, err)
        export, build = self.calls()
        self.assertEqual(export[export.index("--stage") + 1], "export")
        self.assertEqual(build[build.index("--stage") + 1], "build")
        (r,) = self.calls(self.rlog)
        self.assertEqual(r[r.index("--target-quads") + 1], "5000")
        self.assertEqual(r[r.index("--adaptivity") + 1], "0.5")
        self.assertEqual(r[r.index("-i") + 1], export[export.index("--obj") + 1])
        self.assertEqual(r[r.index("-o") + 1], build[build.index("--obj") + 1])
        rep = json.loads((self.out / "retopo.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["tool"], "tools/blender/blender.py retopo")
        self.assertEqual(rep["remesher"]["name"], "autoremesher")
        self.assertEqual(rep["remesher"]["version"], "9.9.9")
        self.assertEqual(rep["params"]["faces"], 5000)
        self.assertIsNone(rep["env_gpu_held"], "retopo never takes the GPU lock")
        self.assertEqual(rep["warnings"], [])
        self.assertIn("manifold", so)
        self.assertIn("long_v02_retopo.blend", so)
        self.assertFalse((self.out / bl.CLAIM).exists())
        self.assertFalse((self.tmp / "gpu").exists(), "no GPU lock file was ever made")

    def test_from_obj_skips_export_and_remesher_and_passes_labels(self):
        obj = self.tmp / "other.obj"
        obj.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        npz = self.tmp / "regions.npz"
        np.savez(npz, V=np.zeros((1, 3)), label=np.zeros(1, int), names=np.array(["body", "horn"]))
        os.environ["FAKE_RETOPO_OPEN"] = "1"
        code, so, err = self.cli("retopo", self.src, "--out", self.out, "--from-obj", obj, "--labels", npz,
                                 "--drop-labels", "horn")
        self.assertEqual(code, 0, err)
        (build,) = self.calls()
        self.assertEqual(self.calls(self.rlog), [])
        self.assertEqual(build[build.index("--obj") + 1], str(obj))
        self.assertEqual(build[build.index("--drop-labels") + 1], "horn")
        rep = json.loads((self.out / "retopo.json").read_text(encoding="utf-8"))
        self.assertIsNone(rep["remesher"])
        self.assertIn("NOT manifold", so)
        self.assertTrue(any("NOT manifold" in w for w in rep["warnings"]))

    def test_refusals_write_nothing(self):
        for argv, text in ((["--faces", 10], "--faces"), (["--adaptivity", 2], "--adaptivity"),
                           (["--drop-labels", "horn"], "--labels"), (["--from-obj", self.tmp / "no.obj"], "--from-obj"),
                           (["--bands", 1], "--bands")):
            code, _, err = self.cli("retopo", self.src, "--out", self.out, *argv)
            self.assertEqual(code, 2, argv)
            self.assertIn(text, err)
        code, _, err = self.cli("retopo", self.tmp / "nope.glb", "--out", self.out)
        self.assertEqual(code, 2)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.calls(), [])

    def test_missing_remesher_is_refused_never_downloaded(self):
        os.environ["FILM_LAB_TOOLS"] = str(self.tmp / "empty")
        code, _, err = self.cli("retopo", self.src, "--out", self.out)
        self.assertEqual(code, 2)
        self.assertIn("never downloads", err)
        self.assertFalse(self.out.exists())
        self.lock.write_text(json.dumps({"models": [], "tools": [dict(self.entry, version=None)]}), encoding="utf-8")
        code, _, err = self.cli("retopo", self.src, "--out", self.out)
        self.assertEqual(code, 2)
        self.assertIn("planned only", err)
        self.lock.write_text(json.dumps({"models": [], "tools": []}), encoding="utf-8")
        code, _, err = self.cli("retopo", self.src, "--out", self.out)
        self.assertEqual(code, 2)
        self.assertIn("no tool named", err)
        src = (helpers.TOOLS / "blender" / "retopouv.py").read_text(encoding="utf-8")
        for banned in ("urllib", "requests", "urlretrieve", "http.client", "gpu_turn", "render_into"):
            self.assertNotIn(banned, src)

    def test_the_real_lock_registers_the_remesher(self):
        lock = json.loads((helpers.TOOLS / "comfy" / "comfy.lock.json").read_text(encoding="utf-8"))
        (t,) = [t for t in lock["tools"] if t["name"] == RU.REMESHER]
        self.assertTrue(t["version"] and t["exe"])

    def test_remesher_failure_and_missing_output(self):
        os.environ["FAKE_REMESHER"] = "fail"
        code, _, err = self.cli("retopo", self.src, "--out", self.out)
        self.assertEqual(code, 1)
        self.assertIn("exited with 7", err)
        self.assertIn("QuadCover exploded", err)
        self.assertFalse((self.out / bl.CLAIM).exists())
        os.environ["FAKE_REMESHER"] = "nofile"
        code, _, err = self.cli("retopo", self.src, "--out", self.tmp / "r2")
        self.assertEqual(code, 1)
        self.assertIn("wrote no", err)

    def test_remesher_timeout(self):
        os.environ["FAKE_REMESHER"] = "slow"
        code, _, err = self.cli("retopo", self.src, "--out", self.out, "--remesher-timeout", 0.5)
        self.assertEqual(code, bl.TIMEOUT_EXIT)
        self.assertIn("--remesher-timeout", err)

    def test_blender_failure_and_dry_run(self):
        code, so, err = self.cli("retopo", self.src, "--out", self.out, "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertEqual(len([l for l in so.splitlines() if "retopo_bpy.py" in l]), 2)
        self.assertIn("--target-quads 70000", so)
        self.assertFalse(self.out.exists())
        os.environ["FAKE_BLENDER_FAIL"] = "build"
        code, _, err = self.cli("retopo", self.src, "--out", self.out)
        self.assertEqual(code, 1)
        self.assertIn("bmesh exploded", err)


class TestScripts(unittest.TestCase):
    def test_blender_scripts_compile_never_overwrite_never_render(self):
        for name, must in (("retopo_bpy.py", ("refusing:", "holes_fill", "triangle_fill", "recalc_face_normals",
                                              "BVHTree", "MT.topo")),):
            src = (helpers.TOOLS / "blender" / name).read_text(encoding="utf-8")
            compile(src, name, "exec")
            for m in must:
                self.assertIn(m, src, f"{name}: {m}")
            for banned in ("bpy.ops.render", "cycles", "bake("):
                self.assertNotIn(banned, src, f"{name} must not render or bake")


if __name__ == "__main__":
    unittest.main()
