"""Review model publishing (#78, #84, #105): review.py publish-model (rendered-triangle budget with instances: WARN,
refuse before anything is sent, --force-heavy; stray bbox warning; mesh sidecar; --concept IoU; --preview through a
fake Blender), glbstep.publish_glb (paths, dedupe, **step_kw, 8 KB stats), bpy_snapshot dropping a duplicate GLB,
bpy_publish (build from FILM_REVIEW_BUILD, offline-safe, publish_scene skipped on the same fingerprint),
bpy_export_glb's argv translation, and an agent's creature round reaching one build without the watcher."""
import importlib.util, json, os, sys, types, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

import helpers
from helpers import REPO, TmpDirCase, load, run_main
from test_review import FakeIngest, client, free_port, review, server
from test_web_glb import FAKE_BLENDER, Glb, box, grid, make_exe

glbstep = load("review/glbstep.py", "film_review_glbstep")
wg = glbstep.web_glb()

try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False


def fake_bpy(glb_bytes=None, objects=()):
    """A bpy module stub: export_scene.gltf writes fixed bytes (or a box GLB)."""
    m = types.ModuleType("bpy")
    calls = []

    def gltf(**kw):
        calls.append(kw)
        if glb_bytes is None:
            g = Glb()
            g.node(g.mesh(*box()))
            g.write(kw["filepath"])
        else:
            Path(kw["filepath"]).write_bytes(glb_bytes)

    m.calls = calls
    m.context = SimpleNamespace(scene=SimpleNamespace(objects=list(objects)), evaluated_depsgraph_get=lambda: None)
    m.ops = SimpleNamespace(export_scene=SimpleNamespace(gltf=gltf))
    m.data = SimpleNamespace(actions=[], meshes=SimpleNamespace(remove=lambda me: None))
    m.app = SimpleNamespace(binary_path="")
    return m


class IngestCase(TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeIngest()
        self.addCleanup(self.fake.stop)
        self.media = self.tmp / "media"
        env = mock.patch.dict(os.environ, {"FILM_REVIEW_URL": self.fake.url, "FILM_REVIEW_MEDIA": str(self.media)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("FILM_REVIEW_BUILD", None)
        nb = mock.patch.object(review, "build_exists", lambda bid: False)      # never asks the real 8790
        nb.start()
        self.addCleanup(nb.stop)

    def publish(self, *argv):
        return run_main(review.main, ["publish-model", *map(str, argv)])


class TestPublishModel(IngestCase):
    def test_refused_over_15m_rendered_triangles_nothing_sent(self):
        g = Glb()
        g.node(g.draco_mesh(400_000, 800_000, (-1, 0, -1), (1, 3, 1)), instances=[[i, 0, 0] for i in range(198)])
        heavy = g.write(self.tmp / "sa-ban.glb")
        code, out, err = self.publish(heavy, "--build", "q-saban")
        self.assertEqual(code, 2)
        self.assertIn("tam giác render 158 400 000 (198 instance)", out)
        self.assertIn("--force-heavy", err)
        self.assertEqual(self.fake.events, [], "refused before anything is sent")
        code, out, err = self.publish(heavy, "--build", "q-saban", "--force-heavy", "--open")
        self.assertEqual(code, 0, err)
        step = self.fake.of("step")[0]
        self.assertEqual((step["stats"]["budget"], step["stats"]["rendered_tris"]), ("refuse", 158_400_000))
        self.assertIn("mesh_note", step["stats"], "compressed: no sidecar, with the reason")

    def test_warn_stray_sidecar_and_paths(self):
        V, F = grid(64, 60.0)
        V[:8, 1] = -50_000.0
        g = Glb()
        g.node(g.mesh(V, F, uv=True, name="terrain"))
        g.node(g.mesh(*box(0.5, 2, 0.5)), instances=[[x, 1.0, 0] for x in range(-20, 20, 2)])
        glb = g.write(self.tmp / "terrain.glb")
        code, out, err = self.publish(glb, "--build", "q-ter", "--warn-tris", "1000", "--label", "sa bàn v1.3")
        self.assertEqual(code, 0, err)
        self.assertIn("WARN > 1 000 tam giác render", out)
        self.assertIn("điểm lạc", out)
        self.assertEqual(self.fake.types(), ["build", "step", "done"])
        st = self.fake.of("step")[0]["stats"]
        self.assertTrue(st["stray"])
        self.assertEqual(st["mesh"], "q-ter/terrain_mesh.json")
        self.assertTrue((self.media / "q-ter" / "terrain_mesh.json").is_file())
        self.assertEqual(st["mesh_summary"]["boundary_edges"], 4 * 63)
        self.assertNotIn("full_glb", st, "no preview: the step's GLB is the file itself")
        self.assertEqual(self.fake.of("step")[0]["glb"], "q-ter/terrain.glb")

    @unittest.skipUnless(HAVE_PIL, "Pillow is needed for the silhouette IoU")
    def test_concept_overlay_and_iou(self):
        from PIL import Image, ImageDraw
        g = Glb()
        g.node(g.mesh(*box(2.0, 1.0, 0.5)))
        glb = g.write(self.tmp / "box.glb")
        im = Image.new("RGB", (400, 300), "white")
        ImageDraw.Draw(im).rectangle([100, 100, 300, 200], fill="black")
        im.save(self.tmp / "concept.png")
        code, _, err = self.publish(glb, "--build", "c1", "--concept", self.tmp / "concept.png")
        self.assertEqual(code, 0, err)
        st = self.fake.of("step")[0]["stats"]
        self.assertEqual(st["concept"], "c1/concept.png")
        self.assertGreater(st["iou"], 0.9)
        self.assertEqual(self.publish(glb, "--build", "c1", "--concept", self.tmp / "none.png")[0], 2)

    def test_preview_through_a_fake_blender(self):
        (self.tmp / "bin").mkdir()
        exe = make_exe(self.tmp / "bin", "blender", FAKE_BLENDER)
        g = Glb()
        g.node(g.mesh(*box()))
        glb = g.write(self.tmp / "huy.glb")
        code, out, err = self.publish(glb, "--build", "p1", "--preview", "--blender", exe)
        self.assertEqual(code, 0, err + out)
        step = self.fake.of("step")[0]
        self.assertEqual(step["glb"], "p1/huy_preview.glb")
        self.assertEqual(step["stats"]["full_glb"], "p1/huy.glb")
        self.assertTrue(step["stats"]["preview"])
        self.assertTrue((self.media / "p1" / "huy.glb").is_file())


class FakeRv:
    def __init__(self, media):
        self.steps, self.media, self.build = [], Path(media), "b1"

    def media_dir(self):
        d = self.media / self.build
        d.mkdir(parents=True, exist_ok=True)
        return str(d)

    def publish_file(self, path):
        dest = Path(self.media_dir()) / Path(path).name
        dest.write_bytes(Path(path).read_bytes())
        return f"{self.build}/{dest.name}"

    def step(self, label, glb=None, stats=None, **kw):
        self.steps.append(dict(label=label, glb=glb, stats=stats, **kw))
        return True


class TestGlbStep(TmpDirCase, unittest.TestCase):
    def test_paths_dedupe_step_kw_and_size(self):
        g = Glb()
        V, F = box()
        g.node(g.mesh(V, F[2:], uv=True))
        g.animation("flap", 1.0, "Vỗ cánh bay")
        full = g.write(self.tmp / "x.glb")
        p = Glb()
        p.node(p.mesh(*box()))
        prev = p.write(self.tmp / "x_preview.glb")
        rv = FakeRv(self.tmp / "media")
        self.assertTrue(glbstep.publish_glb(rv, "v1", full, preview=prev, asset="huy", pipeline_step="mesh"))
        (s,) = rv.steps
        self.assertEqual((s["glb"], s["asset"], s["pipeline_step"]), (prev, "huy", "mesh"), "**step_kw forwarded")
        st = s["stats"]
        self.assertEqual((st["full_glb"], st["mesh"], st["preview"]), ("b1/x.glb", "b1/x_mesh.json", True))
        self.assertEqual(st["mesh_summary"]["boundary_edges"], 4)
        self.assertEqual(st["actions"], ["flap"])
        self.assertEqual(st["budget"], "ok")
        self.assertTrue(glbstep.publish_glb(rv, "v1 again", full, preview=prev))
        self.assertEqual(len(rv.steps), 1, "the same bytes again: no new step")
        big = {f"k{i}": "x" * 100 for i in range(200)}
        self.assertTrue(glbstep.publish_glb(rv, "v2", full, extra_stats={"bbox": big, "actions": list(range(2000))}))
        self.assertLessEqual(len(json.dumps(rv.steps[-1]["stats"])), 8000)

    def test_any_rv_with_step_only_and_errors_never_raise(self):
        log = []
        rv = SimpleNamespace(step=lambda label, glb=None, stats=None, **kw: log.append((label, glb, stats)) or True)
        g = Glb()
        g.node(g.mesh(*box()))
        self.assertTrue(glbstep.publish_glb(rv, "x", g.write(self.tmp / "a.glb"), make_sidecar=False))
        self.assertEqual(log[0][2]["verts"], 8)
        self.assertFalse(glbstep.publish_glb(rv, "y", str(self.tmp / "none.glb")))
        bad = SimpleNamespace(step=mock.Mock(side_effect=RuntimeError("boom")))
        with mock.patch("sys.stderr"):
            self.assertFalse(glbstep.publish_glb(bad, "z", str(self.tmp / "a.glb"), make_sidecar=False))


class TestBpySnapshot(TmpDirCase, unittest.TestCase):
    def test_a_duplicate_glb_is_dropped(self):
        bpy = fake_bpy(b"glTF same bytes")
        with mock.patch.dict(sys.modules, {"bpy": bpy}):
            snap = load("review/bpy_snapshot.py", "film_bpy_snapshot_test")
            rv = FakeRv(self.tmp / "media")
            rv.n = 0
            rv.step = lambda label, glb=None, image=None, stats=None, n=None: rv.steps.append((label, glb, n)) or True
            self.assertEqual(snap.snapshot(rv, "hull"), 1)
            rv.n = 1
            self.assertEqual(snap.snapshot(rv, "hull again"), 1, "the previous step number")
        self.assertEqual([s[0] for s in rv.steps], ["hull"])
        self.assertEqual(sorted(p.name for p in (self.tmp / "media" / "b1").iterdir()), ["step_01.glb"])
        self.assertFalse(bpy.calls[0]["export_animations"], "auto: no action in the scene")


class TestBpyExportGlb(unittest.TestCase):
    def test_old_and_new_argv(self):
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy()}):
            sys.path.insert(0, str(REPO / "tools" / "blender"))
            try:
                mod = load("review/bpy_export_glb.py", "film_bpy_export_glb_test")
            finally:
                sys.path.remove(str(REPO / "tools" / "blender"))
            old = mod.translate(["/x/a.glb", "--decimate", "0.5"])
            self.assertEqual(old[:4], ["--full", os.path.abspath("/x/a.glb"), "--stats", os.path.abspath("/x/a.glb") + ".json"])
            self.assertEqual(old[old.index("--decimate") + 1], "0.5")
            new = mod.translate(["/x/a.glb", "--preview", "/x/a_preview.glb", "--max-tris", "300000", "--no-draco",
                                 "--animations", "auto", "--skip-if", "fp", "--mesh-report", "/x/a_mesh.json"])
            for k, v in (("--preview", "/x/a_preview.glb"), ("--compress", "none"), ("--skip-if", "fp"),
                         ("--animations", "auto")):
                self.assertEqual(new[new.index(k) + 1], v)
            with self.assertRaises(SystemExit):
                mod.translate(["/x/a.glb", "--bogus"])


class BpyPublishCase(IngestCase):
    def fakes(self, fp="fp1"):
        bw = types.ModuleType("film_bpy_web_glb")
        bw.fingerprint = lambda objs: self.fp
        bw.gather = lambda objs, dg: ([], [])
        bw.actions_info = lambda scene: []
        bw.report_parts = lambda groups: []
        bw.web_glb = wg
        snap = types.ModuleType("film_bpy_snapshot")

        def export_glb(path, objects=None, animations=False):
            g = Glb()
            g.node(g.mesh(*box(sx=1.0 + int(self.fp[-1]))))            # another fingerprint, other bytes
            g.write(path)
        snap.export_glb = export_glb
        self.fp = fp
        return {"bpy": fake_bpy(), "film_bpy_web_glb": bw, "film_bpy_snapshot": snap}


class TestBpyPublish(BpyPublishCase):
    def test_build_from_env_offline_and_fingerprint_skip(self):
        with mock.patch.dict(sys.modules, self.fakes()):
            rp = load("review/bpy_publish.py", "film_bpy_publish_test")
            self.assertIsNone(rp.review(), "no FILM_REVIEW_BUILD: nothing to publish to")
            self.assertFalse(rp.publish_step("x"))
            with mock.patch.dict(os.environ, {"FILM_REVIEW_BUILD": "shk-uyen-so"}):
                self.assertTrue(rp.publish_scene("đầu v1"))
                self.assertTrue(rp.publish_scene("đầu v1 again"), "same fingerprint: skipped, still True")
                self.fp = "fp2"
                self.assertTrue(rp.publish_scene("đầu v2"))
            steps = self.fake.of("step")
            self.assertEqual([s["label"] for s in steps], ["đầu v1", "đầu v2"])
            self.assertEqual({s["build"] for s in steps}, {"shk-uyen-so"})
            self.assertEqual(steps[0]["stats"]["fingerprint"], "fp1")
            self.assertRegex(steps[0]["stats"]["mesh"], r"^shk-uyen-so/scene-\d{8}-\d{6}(-\d+)?_mesh\.json$")
        # #157: a GLB given to publish_step is a glbstep step too (budget + sidecar stats; same bytes once)
        with mock.patch.dict(sys.modules, self.fakes()), mock.patch.dict(os.environ, {"FILM_REVIEW_BUILD": "shk-step"}):
            rp = load("review/bpy_publish.py", "film_bpy_publish_step")
            g = Glb()
            g.node(g.mesh(*box()))
            path = self.tmp / "part_v01.glb"
            g.write(str(path))
            before = len(self.fake.of("step"))
            self.assertTrue(rp.publish_step("phần v1", glb=str(path), stats={"note": "tay"}))
            self.assertTrue(rp.publish_step("phần v1 lại", glb=str(path)), "the same bytes: True, no second step")
            new = self.fake.of("step")[before:]
            self.assertEqual([s["label"] for s in new], ["phần v1"])
            st = new[0]["stats"]
            self.assertEqual((st["note"], st["budget"], new[0]["glb"]), ("tay", "ok", "shk-step/part_v01.glb"))
            self.assertIn("rendered_tris", st)
            # the same model with stats (or an image) of its own is a new step, never dropped as a repeat
            self.assertTrue(rp.publish_step("phần v1 duyệt", glb=str(path), stats={"note": "duyệt"}))
            self.assertEqual([s["label"] for s in self.fake.of("step")[before:]], ["phần v1", "phần v1 duyệt"])
        with mock.patch.dict(sys.modules, self.fakes()), \
                mock.patch.dict(os.environ, {"FILM_REVIEW_URL": f"http://127.0.0.1:{free_port()}",
                                             "FILM_REVIEW_BUILD": "off-b"}), mock.patch("sys.stderr"):
            rp = load("review/bpy_publish.py", "film_bpy_publish_off")
            self.assertFalse(rp.publish_step("x", image=str(self.tmp / "none.png")))
            self.assertFalse(rp.publish_render("t", video=str(self.tmp / "none.mp4")))


import test_blender as tb  # noqa: E402  (the fake Blender of the blender tests)


class TestAgentLoopWithoutWatcher(tb.FakeBlenderCase):
    """An agent's creature round: concept (comfy image hook), phôi GLB (glbstep, as mesh3d would), Blender build
    (bpy_publish.publish_scene) and turntable (blender.py turntable --review) into one build <project>-<slug>."""

    def setUp(self):
        super().setUp()
        self.web = self.tmp / "web"
        self.web.mkdir()
        (self.web / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
        self.media = self.tmp / "media"
        self.media.mkdir()
        self.app = server.App(str(self.tmp / "db" / "review.db"), str(self.media), str(self.web), host="127.0.0.1",
                              public_port=0, ingest_port=0, quiet=True).start()
        self.addCleanup(self.app.stop)
        env = mock.patch.dict(os.environ, {"FILM_REVIEW_URL": f"http://127.0.0.1:{self.app.ingest_port}",
                                           "FILM_REVIEW_MEDIA": str(self.media), "FILM_REVIEW_BUILD": "shk-uyen-so"})
        env.start()
        self.addCleanup(env.stop)

    def get(self, path):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.app.public_port, timeout=5)
        try:
            c.request("GET", path)
            r = c.getresponse()
            return json.loads(r.read())
        finally:
            c.close()

    def test_one_build_shows_concept_mesh_blender_and_turntable(self):
        from PIL import Image
        png = self.tmp / "concept_v01.png"
        Image.new("RGB", (64, 64), "white").save(png)
        hook = client.job_hook(None, "comfy", kind="image", label="qwen-t2i", append=True)
        self.assertTrue(hook.image(str(png), label="concept v01"))
        g = Glb()
        g.node(g.mesh(*box()))
        phoi = g.write(self.tmp / "uyen-so_raw_v01.glb")
        rv = client.Review("shk-uyen-so", None, None, append=True)
        self.assertTrue(glbstep.publish_glb(rv, "hunyuan3d · phôi v01", phoi))
        fakes = BpyPublishCase.fakes(self)
        with mock.patch.dict(sys.modules, fakes):
            rp = load("review/bpy_publish.py", "film_bpy_publish_loop")
            self.assertTrue(rp.publish_scene("blender · đầu + cổ"))
        code, _, err = self.run_cli("turntable", "preset:giot", "--out", self.tmp / "tt")
        self.assertEqual(code, 0, err)
        d = self.get("/api/builds/shk-uyen-so")
        labels = [s["label"] for s in d["steps"]]
        self.assertIn("concept v01", labels)
        glbs = [s for s in d["steps"] if s.get("glb")]
        self.assertEqual([s["label"] for s in glbs], ["hunyuan3d · phôi v01", "blender · đầu + cổ"])
        self.assertTrue(glbs[0]["stats"]["mesh"].startswith("shk-uyen-so/"))
        renders = d.get("renders") or []
        self.assertTrue(any((r.get("video") or r.get("image") or "").startswith("shk-uyen-so/") for r in renders),
                        "turntable render (render or video event)")


if __name__ == "__main__":
    unittest.main()
