"""Issue #101: `comfy.py run trellis2` (TRELLIS.2 image-to-3D with PBR texture, tools/comfy/trellis2.py) against the
fake ComfyUI of test_comfy.py: graph and allow list, the white-background check and the local alpha, refusals, the
GLB download, sidecar (textures found), ledger, GPU lock, /free, review step; the model set is plan-only
(test_comfy_models). Nothing reaches a real server, a GPU or the network."""
import io, json, os, struct, unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

import test_comfy
from test_comfy import ComfyCase, FakeComfy

comfy = test_comfy.comfy
WID = "trellis2"


def textured_glb():
    """One textured triangle: POSITION, TEXCOORD_0, indices, a material with base colour + metallic-roughness maps."""
    png = io.BytesIO()
    Image.new("RGB", (4, 4), (200, 120, 40)).save(png, "PNG")
    img = png.getvalue()
    pos = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    uv = struct.pack("<6f", 0, 0, 1, 0, 0, 1)
    idx = struct.pack("<3I", 0, 1, 2)
    blob = pos + uv + idx + img
    blob += b"\0" * (-len(blob) % 4)
    gltf = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}]}],
            "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0},
                                                    "metallicRoughnessTexture": {"index": 0}}}],
            "textures": [{"source": 0}], "images": [{"bufferView": 3, "mimeType": "image/png"}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                          {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC2"},
                          {"bufferView": 2, "componentType": 5125, "count": 3, "type": "SCALAR"}],
            "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 24},
                            {"buffer": 0, "byteOffset": 60, "byteLength": 12},
                            {"buffer": 0, "byteOffset": 72, "byteLength": len(img)}],
            "buffers": [{"byteLength": len(blob)}]}
    js = json.dumps(gltf).encode()
    js += b" " * (-len(js) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(blob), 0x004E4942) + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


GLB = textured_glb()


class FakeTrellis(FakeComfy):
    def __init__(self):
        super().__init__()
        self.ws = False
        self.files["trellis2_00001_.glb"] = GLB

    def history(self, pid):
        prompt = next((p["prompt"] for p in self.prompts if p.get("prompt_id") == pid), {})
        if self.mode == "success" and any(n.get("class_type") == "Trellis2Conditioning" for n in prompt.values()):
            return {"outputs": {"30": {"3d": [{"filename": "trellis2_00001_.glb", "subfolder": "film-lab",
                                               "type": "output"}]}},
                    "status": {"status_str": "success", "completed": True,
                               "messages": [["execution_start", {"prompt_id": pid, "timestamp": 1000}],
                                            ["execution_success", {"prompt_id": pid, "timestamp": 181000}]]}}
        return super().history(pid)


class Case(ComfyCase):
    def setUp(self):
        super().setUp()
        self.subject_png = self.subject("nha-san.png")
        self.glb = str(self.tmp / "assets" / "kit" / "nha-san_raw_v01.glb")

    def subject(self, name, bg=(255, 255, 255), box=(300, 150, 900, 650)):
        im = Image.new("RGB", (1200, 800), bg)
        d = ImageDraw.Draw(im)
        d.polygon([(300, 400), (600, 150), (900, 400)], fill=(90, 60, 40))     # a roof
        d.rectangle((360, 400, 840, 650), fill=(150, 110, 70))
        path = self.tmp / name
        im.save(path)
        return str(path)

    def server(self):
        f = FakeTrellis()
        self.addCleanup(f.stop)
        os.environ["FILM_COMFY_URL"] = f.url
        f.owner = str(self.tmp / "gpu" / "gpu.owner")
        return f

    def run_t(self, *extra, image=None):
        return self.run_comfy("run", WID, "--image", image or self.subject_png, "--seed", "9", "--out", self.glb,
                              "--ledger", self.ledger, *extra)


class TestTrellis2(Case):
    def test_graph_allow_list_and_fill(self):
        graph, meta, _ = comfy.load_workflow(WID)
        self.assertEqual(comfy.disallowed(graph), [])
        self.assertEqual((meta["kind"], meta["module"], meta["model_set"], meta["ledger_model"]),
                         ("mesh", "trellis2", "trellis2", "comfy:trellis2"))
        self.assertIn("MIT", meta["licence"])
        for node, inp in (x for v in meta["params"].values() for x in v):
            self.assertIn(inp, graph[node]["inputs"], f"{node}.{inp}")
        t = comfy.comfy_module("trellis2")
        p = {"seed": 5, "steps": 30, "cfg": 6.0, "voxel_res": 1024, "faces": 50000, "texture_size": 4096}
        g = t.fill_graph(comfy._Helpers(), graph, meta, WID, p, "up.png")
        self.assertEqual(comfy.dangling(g), [])
        self.assertEqual({g[n]["inputs"]["seed"] for n in ("15", "18", "20", "23")}, {5})
        self.assertEqual((g["18"]["inputs"]["steps"], g["15"]["inputs"]["steps"], g["23"]["inputs"]["cfg"]), (30, 12, 1.0))
        self.assertEqual((g["19"]["inputs"]["target_resolution"], g["25"]["inputs"]["target_face_count"],
                          g["28"]["inputs"]["texture_size"], g["27"]["inputs"]["resolution"]), (1024, 50000, 4096, 4096))
        self.assertEqual(g["2"]["inputs"]["mask"], ["1", 1])                # ComfyUI's LoadImage mask is 1 - alpha
        self.assertEqual(g["6"]["inputs"]["unet_name"], "trellis_2_int8_convrot.safetensors")
        self.assertEqual(g["4"]["inputs"]["clip_name"], "dino_v3_vit_l.safetensors")
        self.assertNotIn("RemoveBackground", comfy.ALLOWED_NODES)

    def test_alpha_from_the_white_background(self):
        t = comfy.comfy_module("trellis2")
        rgba = self.tmp / "a.png"
        share = t.alpha_from_white(self.subject_png, rgba)
        with Image.open(rgba) as im:
            self.assertEqual(im.mode, "RGBA")
            a = np.asarray(im.getchannel("A"))
        self.assertEqual((a[5, 5], a[500, 600]), (0, 255))
        self.assertTrue(0.2 < share < 0.4)

    def test_dry_run_and_refusals(self):
        f = self.server()
        code, out, err = self.run_t("--dry-run", "--voxel-res", "1024")
        self.assertEqual(code, 0, err)
        self.assertIn("workflow trellis2 (comfy:trellis2) · 30 nodes · steps 20 · cfg 7.5 · voxel 1024", out)
        self.assertIn("alpha from the white background", out)
        self.assertEqual(f.prompts, [])
        for extra, why in ((("--voxel-res", "777"), "1024 | 1536"), (("--texture-size", "300"), "1024 | 2048 | 4096"),
                           (("--faces", "10"), "--faces"), (("--octree", "512"), "--octree (hunyuan3d)"),
                           (("--detail", "3"), "--detail (moge, moge-pano)"), (("--prompt", "x"), "--prompt")):
            code, _, err = self.run_t(*extra)
            self.assertEqual(code, 2, extra)
            self.assertIn(why, err)
        grey = self.subject("grey.png", bg=(128, 128, 128))
        code, _, err = self.run_t(image=grey)
        self.assertEqual(code, 2)
        self.assertIn("--allow-bg", err)
        code, out, err = self.run_t("--dry-run", "--allow-bg", image=grey)
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(self.ledger))

    def test_run_saves_the_textured_glb(self):
        f = self.server()
        code, out, err = self.run_t("--faces", "100000")
        self.assertEqual(code, 0, err)
        self.assertEqual(Path(self.glb).read_bytes(), GLB)
        side = json.loads(Path(self.glb + ".json").read_text(encoding="utf-8"))
        self.assertEqual((side["seed"], side["faces"], side["voxel_res"], side["texture_size"]), (9, 100000, 1536, 2048))
        self.assertEqual(side["mesh"], {"verts": 3, "tris": 1})
        self.assertEqual((side["textures"]["baseColor"], side["textures"]["metallicRoughness"],
                          side["textures"]["normal"]), (True, True, False))
        self.assertIn("blender.py mesh-check", side["next"])
        self.assertIn("MIT", side["licence"])
        up = list(f.uploads.values())[0]
        with Image.open(io.BytesIO(up)) as im:
            self.assertEqual((im.mode, im.size), ("RGBA", (1024, 1024)))
        self.assertTrue(any(h for m, path, h in f.held if path == "/prompt"))
        self.assertEqual(len(f.frees), 1)
        rows = self.rows()
        self.assertEqual([(r["status"], r["model"]) for r in rows], [("pending", "comfy:trellis2"),
                                                                      ("ok", "comfy:trellis2")])
        self.assertIn("seed=9; steps=20; voxel=1536; faces=100000; texture=2048", rows[-1]["note"])
        self.assertIn("next: python tools/blender/blender.py mesh-check", out)
        code, _, err = self.run_t()
        self.assertEqual(code, 2)                                   # the GLB exists: versions only go up

    def test_execution_error_is_a_failed_ledger_row(self):
        f = self.server()
        f.mode = "error"
        code, _, err = self.run_t("--keep-models")
        self.assertEqual(code, 1)
        self.assertEqual(self.rows()[-1]["status"], "failed")
        self.assertFalse(os.path.exists(self.glb))
        self.assertEqual(f.frees, [])


if __name__ == "__main__":
    unittest.main()
