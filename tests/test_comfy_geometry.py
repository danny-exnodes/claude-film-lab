"""Issue #96: `comfy.py run moge|moge-pano|da3` (tools/comfy/geometry.py) against the fake ComfyUI of test_comfy.py:
graphs and allow list, module dispatch and foreign flags, dry-run, refusals, every output downloaded (GLB, 16-bit
depth, normal, mask, the FOV text of PreviewAny), sidecar, ledger, GPU lock, /free, the da3 clip depth aligned into
one range. Nothing reaches a real server, a GPU or the network."""
import csv, io, json, os, unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import test_comfy
from test_comfy import ComfyCase, FakeComfy
from test_comfy_mesh import tiny_glb

comfy = test_comfy.comfy
GLB = tiny_glb()


def png16(a):
    buf = io.BytesIO()
    Image.fromarray(np.clip(np.round(a * 65535), 0, 65535).astype(np.uint16)).save(buf, "PNG")
    return buf.getvalue()


def item(name):
    return {"filename": name, "subfolder": "film-lab", "type": "output"}


def clip_depths(n=6, h=24, w=32):
    """True relative depth (far = big) of a static valley with a rock that comes closer, and DA3's per-frame min_max
    render of it (near = 1, one range per frame)."""
    yy, xx = np.mgrid[0:h, 0:w]
    base = 20.0 + 60.0 * (1 - yy / (h - 1))                          # far at the top, near at the bottom
    true, rendered = [], []
    for i in range(n):
        d = base.copy()
        d[8:16, 10:20] = 12.0 - 1.5 * i                               # the rock approaches: the frame's range grows
        lo, hi = d.min(), d.max()
        true.append(d)
        rendered.append(1 - (d - lo) / (hi - lo))
    return true, rendered


class FakeGeoComfy(FakeComfy):
    """The fake ComfyUI with the geometry models, answering a MoGe / DA3 graph with its outputs."""

    def __init__(self, frames=None):
        super().__init__()
        self.ws = False
        self.frames = frames or []
        for i, f in enumerate(self.frames, 1):
            self.files[f"da3_depth_{i:05d}_.png"] = png16(f)

    def history(self, pid):
        prompt = next((p["prompt"] for p in self.prompts if p.get("prompt_id") == pid), {})
        classes = {n.get("class_type") for n in prompt.values()}
        ok = {"status_str": "success", "completed": True,
              "messages": [["execution_start", {"prompt_id": pid, "timestamp": 1000}],
                           ["execution_success", {"prompt_id": pid, "timestamp": 4000}]]}
        if self.mode != "success" or not classes & {"MoGeInference", "MoGePanoramaInference", "DA3Inference"}:
            return super().history(pid)
        if "MoGeInference" in classes:
            out = {"5": {"3d": [item("moge_00001_.glb")]}, "7": {"images": [item("moge_depth_00001_.png")]},
                   "9": {"images": [item("moge_normal_00001_.png")]}, "11": {"images": [item("moge_mask_00001_.png")]},
                   "13": {"text": ["57.29"]}, "15": {"text": ["34.12"]}, "16": {"text": ["1210.5"]}}
        elif "MoGePanoramaInference" in classes:
            out = {"5": {"3d": [item("moge-pano_00001_.glb")]}, "7": {"images": [item("moge-pano_depth_00001_.png")]}}
        elif "LoadVideo" in classes:
            out = {"5": {"images": [item(f"da3_depth_{i:05d}_.png") for i in range(len(self.frames), 0, -1)]}}
        else:
            out = {"5": {"images": [item("da3_depth_00001_.png")]}, "7": {"images": [item("da3_sky_00001_.png")]}}
        return {"outputs": out, "status": ok}


class GeoCase(ComfyCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(test_comfy, "MP4", GLB)
        p.start()
        self.addCleanup(p.stop)
        self.plate = self.clean("plate.png")
        self.glb = str(self.tmp / "geometry" / "valley_v01.glb")

    def clean(self, name, size=(640, 360), haze=False):
        im = Image.new("RGB", size, (90, 120, 60))
        d = ImageDraw.Draw(im)
        for x in range(0, size[0], 16):
            d.line([(x, 0), (x + 40, size[1])], fill=(20, 30, 15) if x % 32 else (230, 220, 200), width=3)
        if haze:
            im = Image.blend(im.filter(ImageFilter.GaussianBlur(6)), Image.new("RGB", size, (215, 215, 220)), 0.75)
        path = self.tmp / name
        im.save(path)
        return str(path)

    def server(self, frames=None):
        f = FakeGeoComfy(frames)
        self.addCleanup(f.stop)
        os.environ["FILM_COMFY_URL"] = f.url
        f.owner = str(self.tmp / "gpu" / "gpu.owner")
        return f

    def geo(self, wid, *extra, out=None, image=True):
        args = ["run", wid] + (["--image", self.plate] if image else []) + ["--out", out or self.glb,
                                                                             "--ledger", self.ledger]
        return self.run_comfy(*args, *extra)


class TestGraphs(GeoCase):
    def test_graphs_allow_list_and_params(self):
        for wid, classes in (("moge", {"LoadMoGeModel", "MoGeInference", "MoGePointMapToMesh", "SaveGLB", "MoGeRender",
                                       "SaveImageAdvanced", "SaveImage", "MoGeGeometryToFOV", "PreviewAny", "LoadImage"}),
                             ("moge-pano", {"LoadImage", "LoadMoGeModel", "MoGePanoramaInference", "MoGePointMapToMesh",
                                            "SaveGLB", "MoGeRender", "SaveImageAdvanced"}),
                             ("da3", {"LoadImage", "LoadVideo", "GetVideoComponents", "LoadDA3Model", "DA3Inference",
                                      "DA3Render", "SaveImageAdvanced", "SaveImage"})):
            graph, meta, _ = comfy.load_workflow(wid)
            self.assertEqual(comfy.graph_classes(graph), classes, wid)
            self.assertEqual(comfy.disallowed(graph), [])
            self.assertEqual((meta["module"], meta["model_set"], meta["verified"]), ("geometry", "geometry", False))
            for node, inp in (x for v in meta["params"].values() for x in v):
                self.assertIn(inp, graph[node]["inputs"], f"{wid} {node}.{inp}")
            self.assertIn("Comfy-Org/workflow_templates", meta["source"])
        g, meta, _ = comfy.load_workflow("moge")
        self.assertEqual(g["2"]["inputs"]["model_name"], "moge_3_vitl_fp16.safetensors")
        self.assertEqual((g["7"]["inputs"]["format"], g["7"]["inputs"]["format.bit_depth"]), ("png", "16-bit"))
        self.assertEqual((g["12"]["inputs"]["axis"], g["14"]["inputs"]["axis"]), ("horizontal", "vertical"))
        geo = comfy.comfy_module("geometry")
        p = {"video": False, "detail": 7, "edge": 0.0, "refine": 2, "fov": 60.0}
        f = geo.fill_graph(comfy._Helpers(), g, meta, "moge", p, "up.png")
        self.assertEqual((f["3"]["inputs"]["resolution_level"], f["3"]["inputs"]["fov_x_degrees"],
                          f["3"]["inputs"]["refine_steps"], f["4"]["inputs"]["discontinuity_threshold"],
                          f["1"]["inputs"]["image"]), (7, 60.0, 2, 0.0, "up.png"))
        g, meta, _ = comfy.load_workflow("da3")
        still = geo.fill_graph(comfy._Helpers(), g, meta, "da3", {"video": False, "work_px": 1008}, "a.png")
        self.assertNotIn("20", still)
        self.assertEqual(still["3"]["inputs"]["image"], ["1", 0])
        self.assertEqual(still["4"]["inputs"]["output.normalization"], "min_max")
        clip = geo.fill_graph(comfy._Helpers(), g, meta, "da3", {"video": True, "work_px": 504}, "c.mp4")
        self.assertNotIn("1", clip)
        self.assertNotIn("6", clip)                                     # no sky mask per frame
        self.assertEqual((clip["3"]["inputs"]["image"], clip["20"]["inputs"]["file"], clip["3"]["inputs"]["resolution"]),
                         (["21", 0], "c.mp4", 504))
        self.assertEqual(comfy.dangling(clip), [])
        for cls in ("LoadMoGeModel", "LoadDA3Model", "CLIPVisionLoader"):
            self.assertIn(cls, comfy.MODEL_INPUTS)

    def test_workflows_lists_them(self):
        code, out, err = self.run_comfy("workflows")
        self.assertEqual(code, 0, err)
        for line in ("moge  MoGe-3 geometry", "moge-pano  MoGe panorama", "da3  Depth Anything 3",
                     "--work-px (default 1008 still, 504 clip)", "set geometry"):
            self.assertIn(line, out)

    def test_foreign_flags_are_refused_for_every_workflow(self):
        a = comfy.p.parse_args(["run", "moge", "--out", "x.glb", "--octree", "512", "--video", "c.mp4"])
        self.assertEqual(comfy.foreign_flags(a, "moge"), ["--octree (hunyuan3d)", "--video (da3)"])
        self.assertEqual(comfy.foreign_flags(a, "hunyuan3d"), ["--video (da3)"])
        for wid, extra in (("moge", ("--octree", "512")), ("moge", ("--video", self.plate)),
                           ("moge-pano", ("--fov", "60")), ("da3", ("--detail", "5")), ("qwen-t2i", ("--edge", "0.1")),
                           ("hunyuan3d", ("--faces", "1000")), ("moge", ("--prompt", "x")), ("moge", ("--seed", "3"))):
            code, _, err = self.geo(wid, *extra, out=str(self.tmp / ("o.png" if wid == "da3" else "o.glb")))
            self.assertEqual(code, 2, (wid, extra, err))
        self.assertFalse(os.path.exists(self.ledger))


class TestRun(GeoCase):
    def test_dry_run_sends_nothing(self):
        f = self.server()
        code, out, err = self.geo("moge", "--dry-run", "--detail", "8")
        self.assertEqual(code, 0, err)
        self.assertIn("workflow moge (comfy:moge) · 16 nodes · detail 8 · edge 0.04 · refine 3 · fov 0", out)
        self.assertIn("valley_v01.glb, valley_v01_depth.png, valley_v01_normal.png, valley_v01_mask.png", out)
        self.assertIn("clean plate ok", out)
        self.assertIn("dry-run: nothing uploaded or queued", out)
        self.assertEqual(f.prompts, [])
        self.assertFalse(os.path.exists(self.ledger))

    def test_moge_saves_every_output_and_the_fov(self):
        f = self.server()
        code, out, err = self.geo("moge", "--review", "")
        self.assertEqual(code, 0, err)
        stem = self.glb[:-4]
        self.assertEqual(Path(self.glb).read_bytes(), GLB)
        for suffix in ("_depth.png", "_normal.png", "_mask.png"):
            self.assertTrue(os.path.isfile(stem + suffix), suffix)
        side = json.loads(Path(self.glb + ".json").read_text(encoding="utf-8"))
        self.assertEqual((side["fov_x_deg"], side["fov_y_deg"], side["focal_px"]), (57.29, 34.12, 1210.5))
        self.assertEqual(side["files"], {"glb": "valley_v01.glb", "depth": "valley_v01_depth.png",
                                         "normal": "valley_v01_normal.png", "mask": "valley_v01_mask.png"})
        self.assertEqual(side["mesh"], {"verts": 3, "tris": 1})
        self.assertEqual(side["image_size"], [640, 360])
        self.assertEqual(side["plate"]["status"], "ok")
        self.assertIn("tools/env/env.py mesh", side["next"])
        sent = f.prompts[0]["prompt"]
        self.assertEqual(sent["1"]["inputs"]["image"], list(f.uploads)[0])
        self.assertTrue(any(h for m, path, h in f.held if path == "/prompt"), "the GPU lock is held while queued")
        self.assertEqual(len(f.frees), 1)
        rows = self.rows()
        self.assertEqual([(r["status"], r["model"], r["kind"]) for r in rows], [("pending", "comfy:moge", "image"),
                                                                                 ("ok", "comfy:moge", "image")])
        self.assertIn("detail=9; edge=0.04; refine=3; fov=0.0", rows[-1]["note"])
        code, _, err = self.geo("moge")                                       # every output exists now: refused
        self.assertEqual(code, 2)

    def test_existing_derived_file_refuses_before_anything(self):
        f = self.server()
        Path(self.glb[:-4] + "_depth.png").parent.mkdir(parents=True)
        Path(self.glb[:-4] + "_depth.png").write_bytes(b"x")
        code, _, err = self.geo("moge")
        self.assertEqual(code, 2)
        self.assertIn("_depth.png exists", err)
        self.assertEqual((f.prompts, f.uploads), ([], {}))

    def test_large_input_is_scaled_and_hazy_input_warned(self):
        f = self.server()
        big = self.clean("big.png", (3000, 1500), haze=True)
        code, out, err = self.run_comfy("run", "moge", "--image", big, "--out", self.glb, "--ledger", self.ledger)
        self.assertEqual(code, 0, err)
        self.assertIn("clean plate WARN", err + out)
        with Image.open(io.BytesIO(list(f.uploads.values())[0])) as up:
            self.assertEqual(up.size, (2048, 1024))

    def test_pano_warns_on_aspect_and_saves_glb_and_depth(self):
        f = self.server()
        pano = self.clean("pano.png", (1000, 600))
        code, out, err = self.run_comfy("run", "moge-pano", "--image", pano, "--out", self.glb, "--ledger", self.ledger)
        self.assertEqual(code, 0, err)
        self.assertIn("not an equirect of 2:1", err)
        self.assertTrue(os.path.isfile(self.glb[:-4] + "_depth.png"))
        self.assertNotIn("fov_x_deg", json.loads(Path(self.glb + ".json").read_text(encoding="utf-8")))

    def test_da3_still_and_refusals(self):
        f = self.server()
        out = str(self.tmp / "depth" / "s21_v01.png")
        code, so, err = self.geo("da3", out=out)
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(out) and os.path.isfile(out[:-4] + "_sky.png"))
        self.assertEqual(f.prompts[0]["prompt"]["3"]["inputs"]["resolution"], 1008)
        for extra, why in ((("--work-px", "500"), "multiple of 14"), (("--video", self.plate), "not both")):
            code, _, err = self.geo("da3", *extra, out=str(self.tmp / "d2.png"))
            self.assertEqual(code, 2, extra)
            self.assertIn(why, err)
        code, _, err = self.geo("da3", out=str(self.tmp / "d3.glb"))
        self.assertEqual(code, 2)

    def test_da3_clip_depth_is_aligned_into_one_range(self):
        true, rendered = clip_depths()
        f = self.server(rendered)
        clip = self.tmp / "s21_h3_v01.mp4"
        clip.write_bytes(b"\x00\x00\x00\x18ftypmp42 fake")
        out = self.tmp / "renders3d" / "s21_h3_depth_v01"
        code, so, err = self.run_comfy("run", "da3", "--video", str(clip), "--out", str(out), "--ledger", self.ledger)
        self.assertEqual(code, 0, err)
        names = sorted(p.name for p in (out / "depth").iterdir())
        self.assertEqual(names, [f"{i:04d}.png" for i in range(1, 7)])
        info = json.loads((out / "depth.json").read_text(encoding="utf-8"))
        self.assertEqual((info["relative"], info["frames"], info["near"]), (True, 6, "white"))
        self.assertIn("--depth", info["grade_hint"])
        got = []
        for n in names:
            with Image.open(out / "depth" / n) as im:
                self.assertEqual(im.mode, "I;16")
                got.append(np.asarray(im, dtype=np.float64) / 65535)
        allt = np.stack(true)
        lo, hi = allt.min(), allt.max()
        want = [1 - (t - lo) / (hi - lo) for t in true]                    # one range for the clip, near = white
        a, b = np.polyfit(np.concatenate([w.ravel() for w in want]), np.concatenate([g.ravel() for g in got]), 1)
        for g, w in zip(got, want):
            self.assertLess(np.abs(g - (a * w + b)).max(), 0.03)
        self.assertGreater(a, 0)
        bg = [g[2, 2] for g in got]                                         # a background pixel does not flicker
        self.assertLess(max(bg) - min(bg), 0.02)
        self.assertFalse((out / ".raw").exists())
        self.assertEqual(f.uploads and list(f.uploads)[0].endswith(".mp4"), True)

    def test_stabilize_keeps_a_static_clip(self):
        geo = comfy.comfy_module("geometry")
        _, rendered = clip_depths(n=1)
        frames = [rendered[0]] * 4
        out, fit = geo.stabilize_depth(frames)
        for o in out[1:]:
            self.assertLess(np.abs(o - out[0]).max(), 1e-6)
        self.assertEqual(fit["scale"], [1.0, 1.0, 1.0, 1.0])


if __name__ == "__main__":
    unittest.main()
