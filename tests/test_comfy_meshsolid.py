"""#201: `comfy.py run mesh-solid` (core RemeshMesh solid -> FillHoles; tools/comfy/mesh_solid.py) against the fake
ComfyUI of test_comfy.py: the graph is the one the experiment ran, core classes only, refusals, the GLB + stub
uploads, the download, sidecar, ledger row comfy:mesh-solid, GPU lock, out_gate, dry-run, --revoxel, a seedless job
file for --resume, the review step through glbstep. Nothing reaches a real server, a GPU or the network."""
import io, json, os, unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import test_comfy
import test_comfy_trellis2 as tt
from test_comfy import ComfyCase, FakeComfy

comfy = test_comfy.comfy
WID = "mesh-solid"
GLB = tt.GLB
# out/_v2-lab/b1/zhulong/geo/scripts/comfy_remesh.py as it ran on ComfyUI 0.43.1 (2026-12-01), names aside
RAN = {
    "1": {"class_type": "Load3D", "inputs": {"model_file": "M", "width": 64, "height": 64,
          "image": {"image": "S", "mask": "S", "normal": "S", "recording": "", "camera_info": {}}}},
    "2": {"class_type": "Get3DComponents", "inputs": {"model_3d": ["1", 6]}},
    "3": {"class_type": "RemeshMesh", "inputs": {"mesh": ["2", 0], "resolution": 512, "sign_mode": "solid",
          "sign_mode.fill": 20.0, "sign_mode.qef": False, "band": 1.0, "project_back": 0.0, "fix_poles": True,
          "smooth_iters": 0, "drop_small_components": 0.01, "precluster_max_verts": 20000000}},
    "4": {"class_type": "FillHoles", "inputs": {"mesh": ["3", 0], "max_perimeter": 0.03, "weld_epsilon_rel": 1e-5,
          "max_vertices": 16, "fill_chains": False}},
    "5": {"class_type": "GetMeshInfo", "inputs": {"mesh": ["4", 0]}},
    "6": {"class_type": "SaveGLB", "inputs": {"mesh": ["5", 0], "filename_prefix": "film-lab/mesh-solid"}},
}


class FakeSolid(FakeComfy):
    def __init__(self):
        super().__init__()
        self.ws = False
        self.files["mesh-solid_00001_.glb"] = GLB

    def history(self, pid):
        prompt = next((p["prompt"] for p in self.prompts if p.get("prompt_id") == pid), {})
        if self.mode == "success" and any(n.get("class_type") == "RemeshMesh" for n in prompt.values()):
            return {"outputs": {"6": {"3d": [{"filename": "mesh-solid_00001_.glb", "subfolder": "film-lab",
                                              "type": "output"}]},
                                "5": {"text": ["Vertices:   286,874 (286.9K)\nFaces:      574,104 (574.1K)"]}},
                    "status": {"status_str": "success", "completed": True,
                               "messages": [["execution_start", {"prompt_id": pid, "timestamp": 1000}],
                                            ["execution_success", {"prompt_id": pid, "timestamp": 3000}]]}}
        return super().history(pid)


class Case(ComfyCase):
    def setUp(self):
        super().setUp()
        self.raw = str(self.tmp / "assets" / "thu_raw_v01.glb")
        os.makedirs(os.path.dirname(self.raw))
        Path(self.raw).write_bytes(GLB)
        self.solid = str(self.tmp / "assets" / "thu_solid_v01.glb")

    def server(self):
        f = FakeSolid()
        self.addCleanup(f.stop)
        os.environ["FILM_COMFY_URL"] = f.url
        f.owner = str(self.tmp / "gpu" / "gpu.owner")
        return f

    def run_s(self, *extra, mesh=None, out=None):
        return self.run_comfy("run", WID, "--mesh", mesh or self.raw, "--out", out or self.solid, "--ledger",
                              self.ledger, *extra)


class TestGraph(Case):
    def test_graph_is_the_one_that_ran_and_core_only(self):
        template, meta, _ = comfy.load_workflow(WID)
        self.assertEqual(comfy.disallowed(template), [])
        self.assertEqual((meta["kind"], meta["module"], meta["ledger_model"], meta["model_set"]),
                         ("mesh", "mesh_solid", "comfy:mesh-solid", None))
        for node, inp in (x for v in meta["params"].values() for x in v):
            self.assertIn(inp, template[node]["inputs"], f"{node}.{inp}")
        m = comfy.comfy_module("mesh_solid")
        p = {"res": 512, "fill": 20.0, "holes": 0.03, "drop_small": 0.01, "revoxel": None}
        g = m.fill_graph(comfy._Helpers(), template, meta, WID, p, "M", "S")
        self.assertEqual(g, RAN)
        self.assertEqual(comfy.dangling(g), [])
        self.assertEqual(comfy.model_entries(g, comfy.load_lock()), [])           # no model weights
        self.assertEqual(comfy.graph_classes(g),
                         {"Load3D", "Get3DComponents", "RemeshMesh", "FillHoles", "GetMeshInfo", "SaveGLB"})
        p2 = dict(p, res=256, fill=5.0, holes=0.1, drop_small=0.0, revoxel=1024)
        g2 = m.fill_graph(comfy._Helpers(), template, meta, WID, p2, "M", "S")
        self.assertEqual((g2["3"]["inputs"]["resolution"], g2["3"]["inputs"]["sign_mode.fill"],
                          g2["4"]["inputs"]["max_perimeter"], g2["3"]["inputs"]["drop_small_components"]),
                         (256, 5.0, 0.1, 0.0))
        self.assertEqual((g2["7"]["class_type"], g2["7"]["inputs"]["resolution"], g2["7"]["inputs"]["sign_mode"],
                          g2["7"]["inputs"]["sign_mode.manifold"], g2["7"]["inputs"]["mesh"]),
                         ("RemeshMesh", 1024, "sdf", True, ["4", 0]))
        self.assertEqual(g2["5"]["inputs"]["mesh"], ["7", 0])
        self.assertEqual(template["1"]["inputs"]["image"]["image"], "<stub>")     # the template is not mutated

    def test_stub_png_is_a_png(self):
        m = comfy.comfy_module("mesh_solid")
        with Image.open(io.BytesIO(m.stub_png())) as im:
            self.assertEqual((im.size, im.mode, im.getpixel((1, 1))), ((4, 4), "RGB", (255, 255, 255)))


class TestRun(Case):
    def test_dry_run_and_refusals(self):
        f = self.server()
        code, out, err = self.run_s("--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("workflow mesh-solid (comfy:mesh-solid) · 6 nodes · grid 512 · fill 20", out)
        self.assertIn("3 verts, 1 tris", out)
        self.assertIn("models: none", out)
        self.assertEqual(f.prompts, [])
        self.assertEqual(f.uploads, {})
        code, out, err = self.run_s("--dry-run", "--revoxel", "768")
        self.assertEqual(code, 0, err)
        self.assertIn("7 nodes", out)
        self.assertIn("revoxel 768 (sdf, manifold: not measured yet)", out)
        txt = self.tmp / "not.glb"
        txt.write_text("hello")
        png = self.image("a.png", (64, 64), (1, 2, 3))
        for extra, kw, why in ((("--remesh-res", "16"), {}, "32..2048"),
                               (("--revoxel", "4096"), {}, "--revoxel 4096"),
                               (("--fill", "-1"), {}, "--fill"),
                               (("--drop-small", "0.9"), {}, "--drop-small"),
                               (("--image", png), {}, "--image"),
                               (("--seed", "3"), {}, "--seed"),
                               (("--voxel-res", "1024"), {}, "--voxel-res (trellis2"),
                               ((), {"mesh": str(self.tmp / "none.glb")}, "no such file"),
                               ((), {"mesh": str(txt)}, "not a readable GLB"),
                               ((), {"mesh": png}, "a .glb is expected"),
                               ((), {"out": str(self.tmp / "x.png")}, "saves a GLB"),
                               ((), {"out": self.raw}, "never replaced")):
            code, _, err = self.run_s(*extra, **kw)
            self.assertEqual(code, 2, (extra, kw))
            self.assertIn(why, err)
        code, _, err = self.run_comfy("run", WID, "--out", self.solid, "--ledger", self.ledger)
        self.assertEqual(code, 2)
        self.assertIn("needs --mesh", err)
        code, _, err = self.run_comfy("run", "trellis2", "--image", png, "--mesh", self.raw, "--out", self.solid,
                                      "--ledger", self.ledger)
        self.assertEqual(code, 2)
        self.assertIn("--mesh (mesh-solid)", err)
        self.assertFalse(os.path.exists(self.ledger))
        self.assertEqual(f.prompts, [])

    def test_run_saves_glb_sidecar_and_ledger(self):
        f = self.server()
        code, out, err = self.run_s("--remesh-res", "256")
        self.assertEqual(code, 0, err)
        self.assertEqual(Path(self.solid).read_bytes(), GLB)
        (prompt,) = f.prompts
        g = prompt["prompt"]
        self.assertEqual(comfy.disallowed(g), [])
        self.assertEqual(sorted(n["class_type"] for n in g.values()),
                         ["FillHoles", "Get3DComponents", "GetMeshInfo", "Load3D", "RemeshMesh", "SaveGLB"])
        mesh_name, stub = g["1"]["inputs"]["model_file"], g["1"]["inputs"]["image"]["image"]
        self.assertRegex(mesh_name, r"^film-lab_[0-9a-f]{12}_mesh\.glb$")
        self.assertEqual(f.uploads[mesh_name], GLB)                               # the source bytes, untouched
        self.assertEqual(g["1"]["inputs"]["image"]["mask"], stub)
        with Image.open(io.BytesIO(f.uploads[stub])) as im:
            self.assertEqual(im.size, (4, 4))
        self.assertEqual(g["3"]["inputs"]["resolution"], 256)
        side = json.loads(Path(self.solid + ".json").read_text(encoding="utf-8"))
        self.assertEqual((side["workflow"], side["model"], side["mesh"], side["models"]),
                         (WID, "comfy:mesh-solid", {"verts": 3, "tris": 1}, []))
        self.assertEqual(side["params"], {"res": 256, "fill": 20.0, "holes": 0.03, "drop_small": 0.01, "revoxel": None})
        self.assertIn("Faces:      574,104", side["mesh_info"])
        self.assertEqual(side["input"]["sha256"], comfy.sha256_file(self.raw))
        self.assertEqual(side["input"]["mesh"], {"verts": 3, "tris": 1})
        self.assertIn("mesh-prep", side["next"][1])
        self.assertEqual(side["gpu_seconds"], 2.0)
        rows = self.rows()
        self.assertEqual([(r["status"], r["model"], r["kind"]) for r in rows],
                         [("pending", "comfy:mesh-solid", "image"), ("ok", "comfy:mesh-solid", "image")])
        self.assertIn("res=256; fill=20; holes=0.03; drop_small=0.01", rows[-1]["note"])
        self.assertEqual(test_comfy.ark.cost_units(rows[-1]), 0.0)
        self.assertEqual(len(f.frees), 1)                                          # /free before the lock goes
        self.assertFalse((self.tmp / "gpu" / "gpu.owner").exists())
        self.assertTrue(any(m == "POST" and path == "/prompt" and held for m, path, held in f.held))   # GPU lock held
        self.assertFalse(os.path.exists(self.solid + ".job.json"))
        self.assertIn("saved", out)
        self.assertIn("blender.py mesh-check", out)
        code, _, err = self.run_s()
        self.assertEqual(code, 2)                                                  # versions only go up

    def rows(self):
        import csv
        with open(self.ledger, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def test_out_gate_runs_before_the_gpu(self):
        f = self.server()
        with mock.patch.object(comfy, "out_gate", side_effect=SystemExit(2)) as gate:
            code, _, _ = self.run_s()
        self.assertEqual(code, 2)
        self.assertEqual(gate.call_args.kwargs.get("extra_mb"), comfy.MESH_MB)
        self.assertEqual((f.prompts, f.uploads), ([], {}))
        self.assertFalse(os.path.exists(self.ledger))

    def test_failed_job_keeps_a_seedless_job_file_that_resumes(self):
        f = self.server()
        f.mode = "error"
        code, _, err = self.run_s()
        self.assertEqual(code, 1)
        rows = self.rows()
        self.assertEqual([r["status"] for r in rows], ["pending", "failed"])
        job = json.loads(Path(self.solid + ".job.json").read_text(encoding="utf-8"))
        self.assertEqual((job["workflow"], job["status"], job["seed"]), (WID, "failed", None))
        self.assertNotIn("--seed", job["argv"])                                    # no "--seed None" to replay
        f.mode = "success"
        code, out, err = self.run_comfy("run", "--resume", self.solid)
        self.assertEqual(code, 0, err)
        self.assertEqual(Path(self.solid).read_bytes(), GLB)
        self.assertIn("resume-of=", self.rows()[-1]["note"])

    def test_server_without_the_mesh_nodes_refuses(self):
        f = self.server()
        f.missing_classes = {"RemeshMesh"}
        code, _, err = self.run_s()
        self.assertEqual(code, 2)
        self.assertIn("RemeshMesh", err)
        self.assertEqual(f.prompts, [])
        f.missing_classes = set()
        f.modules["FillHoles"] = "custom_nodes.some_pack"                          # a custom node under a core name
        code, _, err = self.run_s()
        self.assertEqual(code, 2)
        self.assertIn("FillHoles", err)

    def test_review_step_goes_through_glbstep(self):
        self.server()
        events = self.tmp / "events.jsonl"
        client = self.tmp / "client.py"
        client.write_text("import json\n"
                          f"LOG = {str(events)!r}\n"
                          "def path_tags(*a):\n    return {}\n"
                          "class RV:\n"
                          "    def step(self, label, glb=None, stats=None, **k):\n"
                          "        open(LOG, 'a').write(json.dumps(['step', label, glb, stats]) + '\\n')\n"
                          "        return True\n"
                          "class Hook:\n"
                          "    def __init__(self):\n        self.rv, self.key = RV(), None\n"
                          "    def start(self, m, **k):\n        pass\n"
                          "    def update(self, *a, **k):\n        pass\n"
                          "    def failed(self, m):\n        pass\n"
                          "    def finish(self, r, gpu_s=None, message=None):\n        pass\n"
                          "def job_hook(build, tool, kind='render', tags=None, label=None, **kw):\n"
                          "    open(LOG, 'a').write(json.dumps(['hook', build, tool, kind, tags, label]) + '\\n')\n"
                          "    return Hook()\n", encoding="utf-8")
        with mock.patch.object(comfy, "REVIEW_CLIENT", str(client)):
            code, _, err = self.run_s("--review", "thu-solid")
        self.assertEqual(code, 0, err)
        ev = [json.loads(l) for l in events.read_text().splitlines()]
        self.assertEqual(ev[0], ["hook", "thu-solid", "comfy", "model", {"engine": "comfy-mesh-solid"}, WID])
        kind, label, glb, stats = ev[1]
        self.assertEqual((kind, label, glb), ("step", "thu_solid_v01", self.solid))
        self.assertEqual((stats["verts"], stats["tris"]), (3, 1))
        self.assertIn("budget", stats)                                             # glbstep's stats, not a bare step
        self.assertIn("glb_bytes", stats)


if __name__ == "__main__":
    unittest.main()
