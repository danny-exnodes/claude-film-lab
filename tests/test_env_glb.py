"""tools/env/glb.py (#101 sa ban): normalized integer COLOR_0 / TEXCOORD_0 (what trimesh and ComfyUI's SaveGLB
write) read as 0..1, and the round trip of env's own writer; tools/env/env.py refuses outputs that would land on C:
(#99, pathsafe) before writing anything."""
import json, os, shutil, struct, tempfile, unittest
from pathlib import Path
from unittest import mock

import numpy as np

import helpers
from helpers import TmpDirCase, load, run_main

glb = load("env/glb.py", "film_env_glb_test")


def tiny_glb(path, colors_u8, uv_u16):
    """One triangle with COLOR_0 as normalized uint8 VEC4 and TEXCOORD_0 as normalized uint16 VEC2."""
    V = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32)
    F = np.array([0, 1, 2], np.uint32)
    C = np.asarray(colors_u8, np.uint8).reshape(3, 4)
    T = np.asarray(uv_u16, np.uint16).reshape(3, 2)
    blobs, views, off = [V.tobytes(), F.tobytes(), C.tobytes(), T.tobytes()], [], 0
    for b in blobs:
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b)})
        off += (len(b) + 3) // 4 * 4
    binary = b"".join(b + b"\0" * ((4 - len(b) % 4) % 4) for b in blobs)
    gltf = {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "COLOR_0": 2, "TEXCOORD_0": 3}, "indices": 1}]}],
            "buffers": [{"byteLength": len(binary)}], "bufferViews": views,
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                           "min": [0, 0, 0], "max": [1, 1, 0]},
                          {"bufferView": 1, "componentType": 5125, "count": 3, "type": "SCALAR"},
                          {"bufferView": 2, "componentType": 5121, "count": 3, "type": "VEC4", "normalized": True},
                          {"bufferView": 3, "componentType": 5123, "count": 3, "type": "VEC2", "normalized": True}]}
    js = json.dumps(gltf).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    data = struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(binary))
    data += struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(binary), 0x004E4942) + binary
    with open(path, "wb") as f:
        f.write(data)
    return path


class TestEnvGlb(TmpDirCase, unittest.TestCase):
    def test_normalized_colors_and_uv_read_as_0_to_1(self):
        p = tiny_glb(self.tmp / "t.glb", [128, 0, 255, 255] * 3, [0, 65535, 32768, 0, 65535, 65535])
        (part,) = glb.read(str(p))
        self.assertAlmostEqual(part["color"][0, 0], 128 / 255, places=6)
        self.assertEqual(part["color"][0, 2], 1.0)
        self.assertLessEqual(part["color"].max(), 1.0)
        self.assertEqual(part["uv"][0].tolist(), [0.0, 1.0])
        self.assertAlmostEqual(part["uv"][1, 0], 32768 / 65535, places=6)

    def test_round_trip_of_the_writer(self):
        V = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], float)
        F = np.array([[0, 1, 2]])
        col = np.array([[0.5, 0.25, 1.0, 1.0]] * 3)
        out = self.tmp / "w.glb"
        glb.write_glb(str(out), V, F, col)
        (part,) = glb.read(str(out))
        # write_glb goes through meshcheck.write_glb (normalized uint8 colours): back within one step of 1/255
        np.testing.assert_allclose(part["color"][:, :4], col, atol=1 / 255 + 1e-9)

    def test_one_writer_no_private_copy(self):
        """#157: write_glb is meshcheck.write_glb (no fallback copy); write_parts is the multi-part writer; neither
        replaces a file."""
        V = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], float)
        F = np.array([[0, 1, 2]])
        calls = []
        real = glb.meshcheck().write_glb
        with mock.patch.object(glb.meshcheck(), "write_glb", lambda *a, **kw: (calls.append(kw), real(*a, **kw))[1]):
            glb.write_glb(str(self.tmp / "one.glb"), V, F)
        self.assertEqual(len(calls), 1)
        with self.assertRaises(FileExistsError):
            glb.write_glb(str(self.tmp / "one.glb"), V, F)
        two = self.tmp / "two.glb"
        glb.write_parts(str(two), [{"V": V, "F": F}, {"V": V + 2, "F": F, "color": np.ones((3, 3)) * 0.5}])
        parts = glb.read(str(two))
        self.assertEqual((len(parts), glb.counts(parts)), (2, {"verts": 6, "tris": 2}))
        with self.assertRaises(FileExistsError):
            glb.write_parts(str(two), [{"V": V, "F": F}])
        src = (helpers.TOOLS / "env" / "glb.py").read_text(encoding="utf-8")
        self.assertNotIn("r4-dedupe", src)
        self.assertNotIn("_write_parts_private", src)


class TestEnvOutputs(TmpDirCase, unittest.TestCase):
    def test_relative_out_outside_the_lab_is_refused(self):
        env = load("env/env.py", "film_env_cli_test")
        elsewhere = tempfile.mkdtemp(prefix="film-test-outside-", dir=helpers.SYSTEM_TMP)  # outside the lab
        self.addCleanup(shutil.rmtree, elsewhere, True)
        cwd = os.getcwd()
        os.chdir(elsewhere)
        self.addCleanup(os.chdir, cwd)
        src = tiny_glb(self.tmp / "in.glb", [0, 0, 0, 255] * 3, [0] * 6)
        with mock.patch.dict(os.environ, {"FILM_OUT_ROOTS": str(self.tmp)}):
            code, _, err = run_main(env.main, ["mesh", str(src), "--out", "rel_env_v01.glb"])
            self.assertEqual(code, env.REFUSED, err)
            self.assertIn("relative path", err)
            code, _, err = run_main(env.main, ["kit", "index", "kit_rel"])
            self.assertEqual(code, env.REFUSED, err)
            self.assertIsNone(env.check_outputs(env.parser().parse_args(
                ["mesh", str(src), "--out", str(self.tmp / "ok_env_v01.glb")])), "inside a lab root: allowed")
        self.assertEqual(os.listdir(elsewhere), [], "nothing written")


class TestEnvFreesVram(unittest.TestCase):
    def test_failures_after_keep_models_free_comfy(self):
        # a failed first qwen-edit of pano (it carries --keep-models) and a fill whose MoGe GLB cannot be read left
        # ComfyUI's models in VRAM after the GPU lock was released
        src = (Path(__file__).resolve().parents[1] / "tools" / "env" / "env.py").read_text(encoding="utf-8")
        self.assertIn('if calls > 1 or "--keep-models" in argv:', src)
        self.assertIn("if calls:                    # qwen-edit/moge ran with --keep-models", src)


if __name__ == "__main__":
    unittest.main()
