"""V2-B1 (#134, #135): `comfy.py run pixal3d` (Pixal3D image-to-3D, one image or front + 1-3 views; tools/comfy/pixal3d.py)
against the fake ComfyUI of test_comfy.py: graphs and allow list, the MoGe FOV switch, --views parsing and the
common-scale framing of the views, refusals, the GLB download, sidecar (fov, views), ledger, GPU lock, /free; the
model sets and the lock's `tools` schema (no download). Nothing reaches a real server, a GPU or the network."""
import io, json, os, unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

import test_comfy
import test_comfy_trellis2 as tt
from test_comfy import FakeComfy

comfy = test_comfy.comfy
GLB = tt.GLB


class FakePixal(FakeComfy):
    def __init__(self):
        super().__init__()
        self.ws = False
        self.files["pixal3d_00001_.glb"] = GLB

    def history(self, pid):
        prompt = next((p["prompt"] for p in self.prompts if p.get("prompt_id") == pid), {})
        classes = {n.get("class_type") for n in prompt.values()}
        if self.mode == "success" and classes & {"Pixal3DConditioning", "Pixal3DMultiViewConditioning"}:
            outs = {"30": {"3d": [{"filename": "pixal3d_00001_.glb", "subfolder": "film-lab", "type": "output"}]}}
            if "MoGeGeometryToFOV" in classes:
                outs["34"] = {"text": ["38.25"]}
            return {"outputs": outs,
                    "status": {"status_str": "success", "completed": True,
                               "messages": [["execution_start", {"prompt_id": pid, "timestamp": 1000}],
                                            ["execution_success", {"prompt_id": pid, "timestamp": 201000}]]}}
        return super().history(pid)


class Case(tt.Case):
    def setUp(self):
        super().setUp()
        self.glb = str(self.tmp / "assets" / "giot_raw_v01.glb")

    def server(self):
        f = FakePixal()
        self.addCleanup(f.stop)
        os.environ["FILM_COMFY_URL"] = f.url
        f.owner = str(self.tmp / "gpu" / "gpu.owner")
        return f

    def view(self, name, w=300, h=500, canvas=(1200, 800), offset=(0, 0)):
        im = Image.new("RGB", canvas, (255, 255, 255))
        cx, cy = canvas[0] // 2 + offset[0], canvas[1] // 2 + offset[1]
        ImageDraw.Draw(im).rectangle((cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2), fill=(90, 90, 90))
        path = self.tmp / name
        im.save(path)
        return str(path)

    def run_p(self, *extra, wid="pixal3d", image=None):
        return self.run_comfy("run", wid, "--image", image or self.subject_png, "--seed", "9", "--out", self.glb,
                              "--ledger", self.ledger, *extra)


class TestGraphs(Case):
    def test_single_graph_moge_and_fixed_fov(self):
        graph, meta, _ = comfy.load_workflow("pixal3d")
        self.assertEqual(comfy.disallowed(graph), [])
        self.assertEqual((meta["kind"], meta["module"], meta["model_set"], meta["ledger_model"], meta["multiview"]),
                         ("mesh", "pixal3d", "pixal3d", "comfy:pixal3d", "pixal3d-mv"))
        self.assertIn("MIT", meta["licence"])
        for node, inp in (x for v in meta["params"].values() for x in v):
            self.assertIn(inp, graph[node]["inputs"], f"{node}.{inp}")
        m = comfy.comfy_module("pixal3d")
        p = {"seed": 5, "steps": 30, "cfg": 6.0, "voxel_res": 1024, "faces": 50000, "texture_size": 4096, "fov": "moge",
             "views": {}}
        g = m.fill_graph(comfy._Helpers(), graph, meta, "pixal3d", p, {"image": "up.png"})
        self.assertEqual(comfy.dangling(g), [])
        self.assertEqual(g["5"]["class_type"], "Pixal3DConditioning")
        self.assertEqual(g["5"]["inputs"]["camera_angle_x"], ["33", 0])            # FOV from MoGe-3
        self.assertEqual(g["31"]["inputs"]["model_name"], "moge_3_vitl_fp16.safetensors")
        self.assertEqual(g["3"]["inputs"]["pad_factor"], 1.1)
        self.assertEqual(g["6"]["inputs"]["unet_name"], "pixal3d_int8_convrot.safetensors")
        self.assertEqual(g["4"]["inputs"]["clip_name"], "dino_v3_L_naf_fp32.safetensors")
        self.assertEqual({g[n]["inputs"]["seed"] for n in ("15", "18", "20", "23")}, {5})
        self.assertEqual((g["19"]["inputs"]["target_resolution"], g["25"]["inputs"]["target_face_count"]), (1024, 50000))
        g = m.fill_graph(comfy._Helpers(), graph, meta, "pixal3d", dict(p, fov=35.0), {"image": "up.png"})
        self.assertEqual(comfy.dangling(g), [])
        self.assertEqual(g["5"]["inputs"]["camera_angle_x"], 35.0)
        self.assertFalse({"31", "32", "33", "34"} & set(g))                          # MoGe not loaded

    def test_multiview_graph_drops_missing_views(self):
        graph, meta, _ = comfy.load_workflow("pixal3d-mv")
        self.assertEqual(comfy.disallowed(graph), [])
        self.assertEqual((meta["model_set"], meta["ledger_model"]), ("pixal3d-mv", "comfy:pixal3d-mv"))
        m = comfy.comfy_module("pixal3d")
        p = {"seed": 1, "steps": 20, "cfg": 7.5, "voxel_res": 1536, "faces": 200000, "texture_size": 2048,
             "fov": 20.0, "views": {"back": "b.png"}}
        g = m.fill_graph(comfy._Helpers(), graph, meta, "pixal3d-mv", p, {"image": "f.png", "back": "b.png"})
        self.assertEqual(comfy.dangling(g), [])
        mv = g["5"]
        self.assertEqual(mv["class_type"], "Pixal3DMultiViewConditioning")
        self.assertEqual((mv["inputs"]["front"], mv["inputs"]["back"], mv["inputs"]["fov"]), (["1", 0], ["32", 0], 20.0))
        self.assertNotIn("left", mv["inputs"])
        self.assertNotIn("right", mv["inputs"])
        self.assertEqual((g["1"]["inputs"]["image"], g["32"]["inputs"]["image"]), ("f.png", "b.png"))
        self.assertFalse({"31", "33"} & set(g))
        self.assertEqual(g["6"]["inputs"]["unet_name"], "pixal3d_multiview_int8_convrot.safetensors")
        self.assertNotIn("RemoveBackground", comfy.ALLOWED_NODES)

    def test_parse_views(self):
        m = comfy.comfy_module("pixal3d")
        self.assertEqual(m.parse_views("l.png,b.png,r.png"), {"left": "l.png", "back": "b.png", "right": "r.png"})
        self.assertEqual(m.parse_views("-,b.png"), {"back": "b.png"})
        self.assertEqual(m.parse_views("_,b.png,"), {"back": "b.png"})
        self.assertEqual(m.parse_views(",,r.png"), {"right": "r.png"})
        for bad in ("-,-,-", "a,b,c,d", "", "_,_"):
            with self.assertRaises(ValueError):
                m.parse_views(bad)

    def test_views_are_framed_at_one_scale(self):
        m = comfy.comfy_module("pixal3d")
        front = self.view("front.png", w=200, h=500)
        side = self.view("side.png", w=600, h=500, offset=(150, 40))        # a long body seen from the side
        dsts = [str(self.tmp / "f_out.png"), str(self.tmp / "s_out.png")]
        info = m.frame_views([front, side], dsts, size=256)
        self.assertEqual(info[0]["side"], info[1]["side"])
        self.assertEqual(info[0]["side"], 662)                                # ceil(1.1 x 601 px)
        heights = []
        for d in dsts:
            with Image.open(d) as im:
                self.assertEqual((im.mode, im.size), ("RGB", (256, 256)))
                a = np.asarray(im)
            self.assertEqual(tuple(a[2, 2]), (0, 0, 0))                       # on black
            rows = np.nonzero((a > 40).any(axis=2).any(axis=1))[0]
            heights.append(rows.max() - rows.min())
            cols = np.nonzero((a > 40).any(axis=2).any(axis=0))[0]
            self.assertLess(abs((cols.min() + cols.max()) / 2 - 128), 3)       # centred on its subject
        self.assertLess(abs(heights[0] - heights[1]), 3)                       # same scale in both views


class TestRun(Case):
    def test_dry_run_and_refusals(self):
        f = self.server()
        code, out, err = self.run_p("--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("workflow pixal3d (comfy:pixal3d) · 34 nodes", out)
        self.assertIn("fov estimated by MoGe-3", out)
        self.assertEqual(f.prompts, [])
        v = self.view("back.png")
        code, out, err = self.run_p("--dry-run", "--views", f"_,{v}")
        self.assertEqual(code, 0, err)
        self.assertIn("workflow pixal3d-mv (comfy:pixal3d-mv)", out)
        self.assertIn("fov 20 deg", out)
        for extra, why in ((("--views", "_,_"), "every view is skipped"),
                           (("--views", "a,b,c,d"), "1-3 comma-separated"),
                           (("--views=-,missing.png",), "no such file"),
                           (("--fov", "200"), "1..170"),
                           (("--octree", "512"), "--octree (hunyuan3d)"),
                           (("--prompt", "x"), "--prompt"),
                           (("--voxel-res", "777"), "1024 | 1536")):
            code, _, err = self.run_p(*extra)
            self.assertEqual(code, 2, extra)
            self.assertIn(why, err)
        code, _, err = self.run_p(wid="pixal3d-mv")
        self.assertEqual(code, 2)
        self.assertIn("needs --views", err)
        grey = self.subject("grey.png", bg=(128, 128, 128))
        code, _, err = self.run_p("--views", f"{grey}")
        self.assertEqual(code, 2)
        self.assertIn("(left)", err)
        code, _, err = self.run_comfy("run", "trellis2", "--image", self.subject_png, "--views", grey, "--out",
                                      self.glb, "--ledger", self.ledger)
        self.assertEqual(code, 2)
        self.assertIn("--views (pixal3d, pixal3d-mv)", err)
        self.assertFalse(os.path.exists(self.ledger))

    def test_single_run_saves_glb_and_estimated_fov(self):
        f = self.server()
        code, out, err = self.run_p()
        self.assertEqual(code, 0, err)
        self.assertEqual(Path(self.glb).read_bytes(), GLB)
        side = json.loads(Path(self.glb + ".json").read_text(encoding="utf-8"))
        self.assertEqual(side["fov"], {"source": "moge-3", "deg": 38.25})
        self.assertEqual((side["workflow"], side["seed"], side["mesh"]), ("pixal3d", 9, {"verts": 3, "tris": 1}))
        self.assertIn("blender.py mesh-check", side["next"])
        up = list(f.uploads.values())[0]
        with Image.open(io.BytesIO(up)) as im:
            self.assertEqual((im.mode, im.size), ("RGBA", (1024, 1024)))
        self.assertEqual(len(f.frees), 1)
        rows = self.rows()
        self.assertEqual([(r["status"], r["model"]) for r in rows], [("pending", "comfy:pixal3d"), ("ok", "comfy:pixal3d")])
        self.assertIn("fov=moge", rows[-1]["note"])
        self.assertIn("fov 38.25 (moge-3)", out)
        code, _, err = self.run_p()
        self.assertEqual(code, 2)                                   # the GLB exists: versions only go up

    def test_multiview_run_uploads_framed_views(self):
        f = self.server()
        left, back = self.view("left.png"), self.view("back.png")
        code, out, err = self.run_p("--views", f"{left},{back}", "--fov", "25")
        self.assertEqual(code, 0, err)
        side = json.loads(Path(self.glb + ".json").read_text(encoding="utf-8"))
        self.assertEqual(side["workflow"], "pixal3d-mv")
        self.assertEqual(side["fov"], {"source": "given", "deg": 25.0})
        self.assertEqual(sorted(side["input"]["views"]), ["back", "front", "left"])
        self.assertEqual(len(f.uploads), 3)
        for data in f.uploads.values():
            with Image.open(io.BytesIO(data)) as im:
                self.assertEqual((im.mode, im.size), ("RGB", (1024, 1024)))
        g = f.prompts[-1]["prompt"]
        self.assertEqual(g["5"]["inputs"]["fov"], 25.0)
        self.assertNotIn("right", g["5"]["inputs"])
        rows = self.rows()
        self.assertEqual(rows[-1]["model"], "comfy:pixal3d-mv")
        self.assertIn("views=front+left+back", rows[-1]["note"])
        self.assertEqual({v["mask"] for v in side["input"]["views"].values()}, {"white"})


class TestCutOutViews(Case):
    """#195: an RGBA view is masked by its alpha, not by the 235 threshold (white fur, views cut from a dark sheet)."""

    def cutout(self, name, w=300, h=500, canvas=(1200, 800), fill=(250, 250, 250), under=(20, 20, 24)):
        """A near-white subject as a cut-out; the transparent pixels keep a dark colour (the old dark sheet)."""
        a = np.zeros((canvas[1], canvas[0], 4), np.uint8)
        a[..., :3] = under
        cx, cy = canvas[0] // 2, canvas[1] // 2
        a[cy - h // 2:cy + h // 2, cx - w // 2:cx + w // 2] = (*fill, 255)
        path = self.tmp / name
        Image.fromarray(a, "RGBA").save(path)
        return str(path)

    def test_alpha_is_the_mask(self):
        m = comfy.comfy_module("pixal3d")
        front = self.cutout("front.png", w=200)
        side = self.view("side.png", w=600, h=500)                     # a white-background view beside it
        dsts = [str(self.tmp / "f_out.png"), str(self.tmp / "s_out.png")]
        info = m.frame_views([front, side], dsts, size=256)
        self.assertEqual([i["mask"] for i in info], ["alpha", "white"])
        self.assertEqual(info[0]["side"], info[1]["side"])             # still one common scale
        self.assertEqual(info[0]["bbox"], [500, 150, 700, 650])
        with Image.open(dsts[0]) as im:
            a = np.asarray(im)
        self.assertEqual(tuple(a[2, 2]), (0, 0, 0))                    # the dark sheet under alpha 0 is gone
        self.assertGreater(int(a[128, 128].min()), 240)                # the white subject is kept, not a hole
        rows = np.nonzero((a > 40).any(axis=2).any(axis=1))[0]
        self.assertLess(abs((rows.max() - rows.min()) - 500 * 256 / info[0]["side"]), 3)
        with self.assertRaises(ValueError):
            m.frame_views([self.cutout("none.png", w=0, h=0)], [str(self.tmp / "x.png")])

    def test_opaque_rgba_is_a_white_background_view(self):
        m = comfy.comfy_module("pixal3d")
        p = self.tmp / "opaque.png"
        with Image.open(self.view("v.png")) as im:
            im.convert("RGBA").save(p)
        rgb, alpha = m.read_view(str(p))
        self.assertIsNone(alpha)
        self.assertEqual(m.frame_views([str(p)], [str(self.tmp / "o.png")], size=64)[0]["mask"], "white")

    def test_run_takes_cutouts_and_refuses_a_clipped_one(self):
        f = self.server()
        front, left = self.cutout("front.png", w=200), self.cutout("left.png", w=600)
        code, out, err = self.run_comfy("run", "pixal3d", "--image", front, "--views", left, "--seed", "9", "--out",
                                        self.glb, "--ledger", self.ledger)
        self.assertEqual(code, 0, err)
        self.assertIn("mask from the alpha channel (RGBA cut-out): front, left", out)
        self.assertNotIn("clean plate", out)
        side = json.loads(Path(self.glb + ".json").read_text(encoding="utf-8"))
        self.assertEqual({k: v["mask"] for k, v in side["input"]["views"].items()}, {"front": "alpha", "left": "alpha"})
        self.assertEqual(side["input"]["views"]["left"]["background"]["mask"], "alpha")
        self.assertIsNone(side["plate"])
        for data in f.uploads.values():
            with Image.open(io.BytesIO(data)) as im:
                a = np.asarray(im)
            self.assertEqual((im.mode, a.shape[:2]), ("RGB", (1024, 1024)))
            self.assertGreater(int(a[512, 512].min()), 240)
        clipped = self.cutout("clipped.png", w=1200)                   # the cut-out runs into both edges
        out2 = str(self.tmp / "assets" / "giot_raw_v02.glb")
        code, _, err = self.run_comfy("run", "pixal3d", "--image", front, "--views", clipped, "--seed", "9", "--out",
                                      out2, "--ledger", self.ledger)
        self.assertEqual(code, 2)
        self.assertIn("the cut-out touches the edge", err)
        self.assertIn("(left)", err)

    def test_one_image_path_is_unchanged(self):
        self.server()
        code, out, err = self.run_p("--dry-run", image=self.cutout("front.png", fill=(90, 90, 90)))
        self.assertEqual(code, 0, err)                                 # flattened on white as before (mesh3d._rgb)
        self.assertNotIn("alpha channel", out)


class TestPlateOnWhite(Case):
    """#193: the clean-plate check of a subject on a white page is taken on the subject, not on the page."""

    def sheet(self, name="sheet.png", fill=None):
        """A sheet image as the standard asks: a small textured subject, whole, on a pure white 1536 px page."""
        a = np.full((1536, 1536, 3), 255, np.uint8)
        yy, xx = np.mgrid[0:560, 0:400]
        check = np.where(((yy // 40) + (xx // 40)) % 2 == 0, 50, 190).astype(np.uint8)      # 40 px checker
        body = np.dstack([check, check, check]) if fill is None else np.full((560, 400, 3), fill, np.uint8)
        a[488:1048, 568:968] = body
        path = self.tmp / name
        Image.fromarray(a, "RGB").save(path)
        return str(path)

    def test_a_correct_white_sheet_is_not_hazy_bright_or_clipped(self):
        geo = comfy.comfy_module("geometry")
        img = self.sheet()
        whole = geo.plate_check(img)                               # the scene check: the bug's three reasons
        self.assertEqual(whole["status"], "WARN")
        self.assertEqual([r.split(" ")[0] for r in whole["reasons"]], ["hazy", "bright", "clipped"])
        rep = geo.plate_check(img, 235)
        self.assertEqual((rep["status"], rep["reasons"], rep["scope"]), ("ok", [], "subject"))
        self.assertEqual(rep["metrics"]["haze"], 0.0)
        self.assertAlmostEqual(rep["metrics"]["subject_share"], 560 * 400 / 1536 ** 2, places=2)
        self.assertIn("clean plate ok (subject on white", rep["line"])

    def test_a_poor_subject_still_warns(self):
        geo = comfy.comfy_module("geometry")
        rep = geo.plate_check(self.sheet("flat.png", fill=(12, 12, 12)), 235)      # a flat, nearly black subject
        self.assertEqual(rep["status"], "WARN")
        why = " ".join(rep["reasons"])
        self.assertIn("low contrast", why)
        self.assertIn("dark", why)
        self.assertNotIn("hazy", why)
        self.assertIn("measured on the subject only", rep["line"])
        blank = self.tmp / "blank.png"
        Image.new("RGB", (64, 64), (255, 255, 255)).save(blank)
        self.assertIsNone(geo.plate_check(str(blank), 235))                         # no subject: no verdict

    def test_run_prints_no_plate_warning_for_a_white_sheet(self):
        img = self.sheet()
        for wid, out in (("pixal3d", self.glb), ("trellis2", str(self.tmp / "assets" / "t_raw_v01.glb"))):
            with self.subTest(wid=wid):
                code, text, err = self.run_comfy("run", wid, "--image", img, "--seed", "9", "--out", out, "--ledger",
                                                 self.ledger, "--dry-run")
                self.assertEqual(code, 0, err)
                self.assertNotIn("clean plate WARN", text + err)
                self.assertIn("clean plate ok (subject on white", text)
        dirty = np.full((800, 800, 3), 200, np.uint8)                               # grey page: not a white sheet
        dirty[300:500, 300:500] = 60
        Image.fromarray(dirty, "RGB").save(self.tmp / "dirty.png")
        code, text, err = self.run_p("--allow-bg", "--dry-run", image=str(self.tmp / "dirty.png"))
        self.assertEqual(code, 0, err)
        self.assertNotIn("subject on white", text)                                  # the whole-image check as before


class TestLock(test_comfy.ComfyCase):
    def test_pixal3d_sets(self):
        lock = comfy.load_lock()
        by = {m["file"]: m for m in lock["models"]}
        want = {"pixal3d_int8_convrot.safetensors": ("pixal3d", "diffusion_models", 5584555824),
                "dino_v3_L_naf_fp32.safetensors": ("pixal3d", "clip_vision", 1215214176),
                "pixal3d_multiview_int8_convrot.safetensors": ("pixal3d-mv", "diffusion_models", 5584555824)}
        for f, (s, folder, size) in want.items():
            m = by[f]
            self.assertEqual((m["set"], m["folder"], m["size"], m["hf"]["repo"]), (s, folder, size, "Comfy-Org/Pixal3D"))
            self.assertRegex(m["sha256"], r"^[0-9a-f]{64}$")                  # the HF LFS oid, pinned
            self.assertTrue(m["hf"]["path"].endswith(f))
        self.assertEqual(lock["sets"]["pixal3d"]["requires"], ["trellis2", "geometry"])
        self.assertEqual(lock["sets"]["pixal3d-mv"]["requires"], ["pixal3d"])
        self.assertIn("MIT", lock["sets"]["pixal3d"]["license"])
        self.assertEqual(comfy.model_family("dino_v3_L_naf_fp32.safetensors"), "Pixal3D")
        self.assertEqual(comfy.model_family("pixal3d_multiview_int8_convrot.safetensors"), "Pixal3D")
        self.assertEqual(comfy.model_family("dino_v3_vit_l.safetensors"), "TRELLIS.2")

    def test_tools_schema(self):
        lock = comfy.load_lock()
        names = [t["name"] for t in lock["tools"]]
        self.assertEqual(sorted(names), ["autoremesher", "ftetwild", "instant-meshes", "quadwild-bimdf"])
        installed = {t["name"]: t for t in lock["tools"] if t["url"]}          # #202: owner approved 2026-12-01
        self.assertEqual(sorted(installed), ["autoremesher", "instant-meshes", "quadwild-bimdf"])
        for t in installed.values():                                         # pinned: comfy.py never downloads them
            self.assertTrue(t["version"] and t["license"] and t["sha256"] and t["size"] > 0, t["name"])
            self.assertEqual(comfy.tool_dir_name(t), f"{t['name']}-{t['version']}")
        self.assertIsNone(next(t for t in lock["tools"] if t["name"] == "ftetwild")["url"])
        base = json.loads(Path(comfy.LOCK_FILE).read_text(encoding="utf-8"))
        bad_cases = (
            ({"name": "Bad Name"}, "tools[0].name"),
            ({"name": "x", "url": "http://plain"}, "https URL"),
            ({"name": "x", "version": "1.0", "url": "https://e.org/x.zip"}, "must be pinned too"),
            ({"name": "x", "exe": "../evil.exe"}, "inside the tool folder"),
            ({"name": "x", "sha256": "abc"}, "64 lowercase hex"),
        )
        for entry, why in bad_cases:
            path = self.tmp / "lock.json"
            path.write_text(json.dumps(dict(base, tools=[entry])), encoding="utf-8")
            with self.assertRaises(SystemExit):
                with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                    comfy.load_lock(str(path))
            self.assertIn(why, err.getvalue(), entry)
        good = {"name": "instant-meshes", "version": "1.0", "url": "https://e.org/im.zip", "size": 10,
                "sha256": "a" * 64, "license": "BSD-3-Clause", "exe": "Instant Meshes.exe"}
        path = self.tmp / "lock.json"
        path.write_text(json.dumps(dict(base, tools=[good])), encoding="utf-8")
        with self.assertRaises(SystemExit):                                   # a space in exe is not a plain path
            with mock.patch("sys.stderr", new_callable=io.StringIO):
                comfy.load_lock(str(path))
        good["exe"] = "bin/instant-meshes.exe"
        path.write_text(json.dumps(dict(base, tools=[good])), encoding="utf-8")
        self.assertEqual(comfy.load_lock(str(path))["tools"][0]["name"], "instant-meshes")

    def test_inventory_lists_tools_and_fetch_plans_pixal3d(self):
        models = self.tmp / "models"
        models.mkdir()
        os.environ["FILM_COMFY_MODELS"] = str(models)
        tools = self.tmp / "lab-tools"
        (tools / "instant-meshes-1.0" / "bin").mkdir(parents=True)
        (tools / "instant-meshes-1.0" / "bin" / "im.exe").write_bytes(b"x")
        base = json.loads(Path(comfy.LOCK_FILE).read_text(encoding="utf-8"))
        lock = self.tmp / "lock.json"
        lock.write_text(json.dumps(dict(base, tools=[
            {"name": "instant-meshes", "version": "1.0", "exe": "bin/im.exe"},
            {"name": "quadwild", "version": "2.0"}, {"name": "ftetwild"}])), encoding="utf-8")
        with mock.patch.dict(os.environ, {"FILM_LAB_TOOLS": str(tools)}):
            code, out, err = self.run_comfy("models", "--inventory", "--lock", str(lock))
        self.assertEqual(code, 0, err)
        self.assertIn("instant-meshes   instant-meshes-1.0", out)
        self.assertRegex(out, r"instant-meshes-1\.0 +present")
        self.assertRegex(out, r"quadwild-2\.0 +missing")
        self.assertRegex(out, r"ftetwild +- +planned")
        roomy = mock.Mock(free=500 * 10**9, total=1000 * 10**9, used=500 * 10**9)
        with mock.patch.object(comfy.shutil, "disk_usage", return_value=roomy):
            code, out, err = self.run_comfy("models", "--fetch", "pixal3d")
        self.assertEqual(code, 0, err)
        self.assertIn("to download: 2 file(s), 6.80 GB", out)
        self.assertIn("sha256 pinned in the lock", out)
        self.assertIn("plan only: nothing downloaded", out)


if __name__ == "__main__":
    unittest.main()
