"""Issue #242: blender.py retopo (the registered AutoRemesher CLI, never downloaded; report: manifold,
self-intersections, density) with a fake Blender and a fake remesher, and the Blender-free numbers of
tools/blender/meshtopo.py (OBJ, topology, density)."""
import json, os, unittest
from unittest import mock

import numpy as np

import helpers
from test_blender import FAKE, make_exe

MT = helpers.load("blender/meshtopo.py", "film_meshtopo_t")
UC = helpers.load("blender/uvcheck.py", "film_uvcheck_t")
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


def quad_tris(p0, du, dv, uv0, uu, uvv, v0=0):
    """Two triangles of a parallelogram: 3D corner p0 + sides du, dv; UV corner uv0 + sides uu, uvv."""
    p0, du, dv, uv0, uu, uvv = (np.asarray(x, float) for x in (p0, du, dv, uv0, uu, uvv))
    P = np.array([[p0, p0 + du, p0 + du + dv], [p0, p0 + du + dv, p0 + dv]])
    U = np.array([[uv0, uv0 + uu, uv0 + uu + uvv], [uv0, uv0 + uu + uvv, uv0 + uvv]])
    return P, U, np.array([[v0, v0 + 1, v0 + 2], [v0, v0 + 2, v0 + 3]])


class TestUvCheck(unittest.TestCase):
    def test_texel_density_and_stretch(self):
        P, U, _ = quad_tris((0, 0, 0), (1, 0, 0), (0, 1, 0), (0.1, 0.1), (0.5, 0), (0, 0.5))
        st = UC.stats(P, U, 1000)["all"]
        self.assertEqual((st["texel_px_m_median"], st["stretch_p50"], st["area_m2"]), (500.0, 1.0, 1.0))
        P2, U2, _ = quad_tris((0, 0, 0), (1, 0, 0), (0, 1, 0), (0.1, 0.1), (0.5, 0), (0, 0.25))
        st = UC.stats(np.concatenate([P, P2]), np.concatenate([U, U2]), np.array([1000, 1000, 2000, 2000]),
                      {"a": np.array([1, 1, 0, 0], bool), "b": np.array([0, 0, 1, 1], bool)})
        self.assertEqual(st["a"]["stretch_p95_areaw"], 1.0)
        self.assertEqual(st["b"]["stretch_p50"], 2.0)
        self.assertAlmostEqual(st["b"]["texel_px_m_median"], 2000 * (0.125 ** 0.5), delta=0.1)
        flat = UC.stats(P, U * 0, 1000)["all"]
        self.assertEqual(flat["degenerate_uv_tris"], 2)
        self.assertNotIn("texel_px_m_median", flat)

    def test_islands_split_at_a_seam(self):
        _, U1, T1 = quad_tris((0, 0, 0), (1, 0, 0), (0, 1, 0), (0.1, 0.1), (0.2, 0), (0, 0.2))
        _, U2, _ = quad_tris((1, 0, 0), (1, 0, 0), (0, 1, 0), (0.3, 0.1), (0.2, 0), (0, 0.2))
        T2 = np.array([[1, 5, 6], [1, 6, 2]])                 # shares vertices 1 and 2 with the first quad
        joined = UC.islands(np.concatenate([T1, T2]), np.concatenate([U1, U2]))
        self.assertEqual(len(set(joined.tolist())), 1, "same vertices, same UVs there: one island")
        U2b = U2 + (0.3, 0.0)                                 # a seam: the shared vertices get other UVs
        split = UC.islands(np.concatenate([T1, T2]), np.concatenate([U1, U2b]))
        self.assertEqual(len(set(split.tolist())), 2)

    def test_overlap_of_two_islands_is_counted_touching_is_not(self):
        _, U1, T1 = quad_tris((0, 0, 0), (1, 0, 0), (0, 1, 0), (0.10, 0.10), (0.40, 0), (0, 0.40))
        _, U2, T2 = quad_tris((2, 0, 0), (1, 0, 0), (0, 1, 0), (0.50, 0.10), (0.40, 0), (0, 0.40), v0=4)
        U, T = np.concatenate([U1, U2]), np.concatenate([T1, T2])
        isl = UC.islands(T, U)
        ov = UC.overlap(U, isl, res=100)
        self.assertEqual((ov["overlap_px"], ov["fold_px"]), (0, 0), "the two squares only touch along u = 0.5")
        self.assertEqual(ov["tiles"]["1001"]["covered_px"], 2 * 40 * 40)
        U[2:] -= (0.10, 0.0)                                  # now 10 x 40 texels lie under both
        ov = UC.overlap(U, isl, res=100)
        self.assertEqual(ov["overlap_px"], 10 * 40)
        self.assertEqual(ov["tiles"]["1001"]["pairs"], [[0, 1, 400]])
        self.assertTrue(ov["tris"].all())
        self.assertFalse(ov["fold_tris"].any())
        U[2:] += (1.0, 0.0)                                   # the second island moved to tile 1002: no overlap
        ov = UC.overlap(U, isl, res=100)
        self.assertEqual(ov["overlap_px"], 0)
        self.assertEqual(sorted(ov["tiles"]), ["1001", "1002"])

    def test_fold_inside_one_island(self):
        # a strip of two quads whose second quad is folded back over the first (same island, shared UV edge)
        _, U1, T1 = quad_tris((0, 0, 0), (1, 0, 0), (0, 1, 0), (0.10, 0.10), (0.40, 0), (0, 0.40))
        U2 = np.array([[U1[0][1], [0.20, 0.10], [0.20, 0.50]], [U1[0][1], [0.20, 0.50], U1[0][2]]])
        T2 = np.array([[1, 4, 5], [1, 5, 2]])
        U, T = np.concatenate([U1, U2]), np.concatenate([T1, T2])
        isl = UC.islands(T, U)
        self.assertEqual(len(set(isl.tolist())), 1)
        ov = UC.overlap(U, isl, res=100)
        self.assertEqual(ov["overlap_px"], 0)
        self.assertGreater(ov["fold_px"], 30 * 40 * 0.9)
        self.assertTrue(ov["fold_tris"].any())


UV_FAKE = r'''
import json, os, sys
_argv = sys.argv[1:]
_script = _argv[_argv.index("-P") + 1] if "-P" in _argv else ""
if _script.endswith("uv_bpy.py"):
    with open(os.environ["FAKE_BLENDER_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps(_argv) + "\n")
    if os.environ.get("FAKE_BLENDER_FAIL") == "early":
        print("Error: Python: Traceback ... SLIM exploded", flush=True)
        sys.exit(1)
    rest = _argv[_argv.index("--") + 1:]
    out, name = rest[rest.index("--out") + 1], rest[rest.index("--name") + 1]
    check = "--check-only" in rest
    px = int(os.environ.get("FAKE_UV_OVERLAP", "0"))
    os.makedirs(out, exist_ok=True)
    files = {"blend": None if check else name + "_uv.blend", "json": "uv.json"}
    if not check:
        open(os.path.join(out, files["blend"]), "wb").write(b"BLENDER-fake")
    row = {"tris": 12, "area_m2": 6.0, "texel_px_m_median": 220.0, "texel_px_m_p05": 205.0, "stretch_p50": 1.05,
           "stretch_p95_areaw": 1.2}
    mism = [{"step": "pack", "tile": 1001, "want": 6, "selected": 9}] if os.environ.get("FAKE_UV_MISMATCH") else []
    rep = {"tool": "tools/blender/uv_bpy.py", "blender": "5.3.0", "object": "Body", "faces": 6, "files": files,
           "check_only": check, "select_mismatch": mism, "slim_solved_face_share_strict": 0.99, "fallback": {},
           "uv": {"islands": 3, "stats": {"all": row, "head": row},
                  "tiles": {"1001": {"res": 4096, "texel_px_m_median": 220.0, "group": "head"}},
                  "overlap": {"res": 1024, "overlap_px": px, "fold_px": 0, "faces": 2 if px else 0, "fold_faces": 0,
                              "tiles": {"1001": {"overlap_px": px, "fold_px": 0, "fill": 0.5, "covered_px": 9}}}},
           "env_gpu_held": os.environ.get("FILM_GPU_HELD")}
    json.dump(rep, open(os.path.join(out, "uv.json"), "w"))
    print("film-blender: uv: 3 islands", flush=True)
    sys.exit(1 if mism else 0)
'''


class TestUvCli(RetopoCase):
    def setUp(self):
        super().setUp()
        make_exe(self.bin, "blender", UV_FAKE + RETOPO_FAKE + FAKE)
        self.blend = self.tmp / "long_v02_retopo.blend"
        self.blend.write_bytes(b"BLENDER-fake")
        self.regions = self.tmp / "uv_regions.json"
        self.regions.write_text(json.dumps({"regions": [{"name": "head", "kind": "head", "box": {"y": [None, -1]}},
                                                        {"name": "trunk", "kind": "tube"}]}), encoding="utf-8")
        for k in ("FAKE_UV_OVERLAP", "FAKE_UV_MISMATCH"):
            os.environ.pop(k, None)

    def test_happy_path_no_gpu_no_bake(self):
        code, so, err = self.cli("uv", self.blend, "--out", self.out, "--regions", self.regions, "--px-per-m", 250)
        self.assertEqual(code, 0, err)
        (call,) = self.calls()
        self.assertEqual(call[call.index("-P") - 3], str(self.blend), "the .blend is opened by Blender itself")
        rest = call[call.index("--") + 1:]
        self.assertEqual(rest[rest.index("--px-per-m") + 1], "250")
        self.assertEqual(rest[rest.index("--name") + 1], "long_v02")
        self.assertNotIn("--check-only", rest)
        rep = json.loads((self.out / "uv.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["tool"], "tools/blender/blender.py uv")
        self.assertEqual(rep["warnings"], [])
        self.assertIsNone(rep["env_gpu_held"])
        self.assertIn("head: 220.0 px/m", so)
        self.assertTrue((self.out / "long_v02_uv.blend").is_file())
        self.assertFalse((self.tmp / "gpu").exists())

    def test_overlap_warns_issue_220(self):
        os.environ["FAKE_UV_OVERLAP"] = "37"
        code, so, err = self.cli("uv", self.blend, "--out", self.out, "--check-only")
        self.assertEqual(code, 0, err)
        self.assertIn("WARNING: UV islands overlap: 37 texels", so)
        self.assertIn("1001 (37 px)", so)
        (call,) = self.calls()
        self.assertIn("--check-only", call)
        self.assertFalse((self.out / "long_v02_uv.blend").exists(), "--check-only writes only uv.json")

    def test_selection_mismatch_fails_issue_212(self):
        os.environ["FAKE_UV_MISMATCH"] = "1"
        code, so, err = self.cli("uv", self.blend, "--out", self.out)
        self.assertEqual(code, 1)
        self.assertIn("selection mismatch while packing (#212)", so)

    def test_refusals_dry_run_and_failure(self):
        for argv, text in ((["--px-per-m", 0], "--px-per-m"), (["--overlap-res", 8], "--overlap-res"),
                           (["--regions", self.tmp / "none.json"], "--regions")):
            code, _, err = self.cli("uv", self.blend, "--out", self.out, *argv)
            self.assertEqual(code, 2, argv)
            self.assertIn(text, err)
        code, _, err = self.cli("uv", self.src, "--out", self.out)
        self.assertEqual(code, 2, "a .glb is refused: uv works on the .blend of retopo")
        self.assertEqual(self.calls(), [])
        code, so, err = self.cli("uv", self.blend, "--out", self.out, "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("uv_bpy.py", so)
        self.assertFalse(self.out.exists())
        os.environ["FAKE_BLENDER_FAIL"] = "early"
        code, _, err = self.cli("uv", self.blend, "--out", self.out)
        self.assertEqual(code, 1)
        self.assertIn("SLIM exploded", err)


class TestScripts(unittest.TestCase):
    def test_uv_script_packs_in_face_mode_with_the_rest_hidden(self):
        src = (helpers.TOOLS / "blender" / "uv_bpy.py").read_text(encoding="utf-8")
        compile(src, "uv_bpy.py", "exec")
        for m in ("mesh_select_mode = (False, False, True)", 'select_mode = {"FACE"}', "hide_others=True",
                  "sel_mismatch", "MINIMUM_STRETCH", "UC.overlap", "refusing:"):
            self.assertIn(m, src)
        for banned in ("bpy.ops.render", "bake(", "average_islands_scale()"):
            self.assertNotIn(banned, src.split('"""', 2)[2], f"uv_bpy.py must not call {banned}")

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
