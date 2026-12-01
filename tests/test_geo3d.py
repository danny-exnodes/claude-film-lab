"""tools/geo3d (#143, #152, #153): the weights folder (shared Comfy models + the old store as fallback), the migrate
plan (same-drive renames only, --yes does it and checks), the child process tree killed on timeout, the smoke test
run in the model's env through tools/cuda_check.py, the restored runners. No GPU, no model, no download."""
import io, json, os, shutil, subprocess, sys, time, types, unittest
from pathlib import Path
from unittest import mock

import helpers

g3 = helpers.load("geo3d/geo3d.py", "film_geo3d_test")
GEO3D = helpers.TOOLS / "geo3d"
RUNNERS = GEO3D / "runners"

FAKE_LOCK = {"sets": {"hunyuan3d-part": {}, "unirig": {}, "hunyuan3d-omni": {}, "dinov2-large": {}}, "models": [
    {"set": "hunyuan3d-part", "dir": "tencent__Hunyuan3D-Part", "folder": "p3sam", "file": "p3sam.safetensors",
     "size": 10, "sha256": None},
    {"set": "unirig", "dir": "VAST-AI__UniRig", "folder": "skeleton/x", "file": "model.ckpt", "size": 7,
     "sha256": None},
]}


class Case(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("FILM_GEO3D", "FILM_COMFY", "FILM_AGENT"))}
        env["LOCALAPPDATA"] = str(self.tmp / "la")
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        g3._WARNED.clear()

    def mk(self, rel, size=0):
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
        return p

    @property
    def new(self):
        return str(self.tmp / "la" / "Comfy-Desktop" / "ComfyUI-Shared" / "models" / "geo3d")

    @property
    def old(self):
        return str(self.tmp / "la" / "film-lab-models")


class TestModelsRoot(Case):
    def test_default_is_the_shared_comfy_models_folder(self):
        self.assertEqual(g3.models_root(), self.new)

    def test_film_comfy_models_moves_it(self):
        os.environ["FILM_COMFY_MODELS"] = str(self.tmp / "cm")
        self.assertEqual(g3.models_root(), str(self.tmp / "cm" / "geo3d"))

    def test_explicit_film_geo3d_models_wins(self):
        os.environ["FILM_GEO3D_MODELS"] = str(self.tmp / "mine")
        self.mk("la/film-lab-models/tencent__Hunyuan3D-Part/a", 1)
        self.assertEqual(g3.models_root(), str(self.tmp / "mine"))

    def test_old_store_is_read_with_a_warning_until_migrated(self):
        self.mk("la/film-lab-models/tencent__Hunyuan3D-Part/a", 1)
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            self.assertEqual(g3.models_root(), self.old)
            self.assertEqual(g3.models_root(), self.old)
        self.assertEqual(err.getvalue().count("models --migrate"), 1)

    def test_new_folder_wins_once_it_holds_models(self):
        self.mk("la/film-lab-models/tencent__Hunyuan3D-Part/a", 1)
        self.mk("la/Comfy-Desktop/ComfyUI-Shared/models/geo3d/tencent__Hunyuan3D-Part/a", 1)
        self.assertEqual(g3.models_root(), self.new)

    def test_resolve_uses_it(self):
        with mock.patch.object(g3, "lab_parent", lambda: str(self.tmp / "lab")):
            self.assertEqual(g3.resolve("parts")["weights"], self.new)


class TestMigrate(Case):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(g3, "load_lock", lambda path=None: FAKE_LOCK)
        p.start()
        self.addCleanup(p.stop)
        self.mk("la/film-lab-models/tencent__Hunyuan3D-Part/p3sam/p3sam.safetensors", 10)
        self.mk("la/film-lab-models/tencent__Hunyuan3D-Part/LICENSE.txt", 3)
        self.mk("la/film-lab-models/VAST-AI__UniRig/skeleton/x/model.ckpt", 7)
        self.mk("la/film-lab-models/notes.txt", 2)

    def run_cli(self, *args):
        return helpers.run_main(g3.main, ["models", *args])

    def test_plan_only_moves_nothing(self):
        code, out, _ = self.run_cli("--migrate")
        self.assertEqual(code, 0)
        self.assertIn("rename", out)
        self.assertIn("tencent__Hunyuan3D-Part", out)
        self.assertIn("nothing copied, nothing deleted", out)
        self.assertIn("plan only", out)
        self.assertTrue(os.path.isdir(os.path.join(self.old, "tencent__Hunyuan3D-Part")))
        self.assertFalse(os.path.exists(self.new))

    def test_plan_counts_files_and_bytes(self):
        plan = g3.migrate_plan(self.old, self.new)
        by = {m["name"]: m for m in plan["moves"]}
        self.assertEqual((by["tencent__Hunyuan3D-Part"]["files"], by["tencent__Hunyuan3D-Part"]["bytes"]), (2, 13))
        self.assertEqual(sorted(by), ["VAST-AI__UniRig", "tencent__Hunyuan3D-Part"])   # loose files stay
        self.assertEqual(plan["problems"], [])

    def test_yes_renames_checks_and_keeps_the_old_folder(self):
        code, out, err = self.run_cli("--migrate", "--yes")
        self.assertEqual(code, 0, out + err)
        self.assertIn("checked: 2 folder(s)", out)
        self.assertTrue(os.path.isfile(os.path.join(self.new, "tencent__Hunyuan3D-Part", "p3sam", "p3sam.safetensors")))
        self.assertTrue(os.path.isdir(self.old))                                        # not deleted
        self.assertTrue(os.path.isfile(os.path.join(self.old, "notes.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.old, "VAST-AI__UniRig")))
        self.assertEqual(g3.models_root(), self.new)
        code, out, _ = self.run_cli("--migrate")                                        # nothing left to move
        self.assertEqual(code, 2)
        self.assertIn("no model folder", out)

    def test_existing_target_is_left_alone(self):
        self.mk("la/Comfy-Desktop/ComfyUI-Shared/models/geo3d/VAST-AI__UniRig/keep.txt", 1)
        code, out, _ = self.run_cli("--migrate", "--yes")
        self.assertEqual(code, 0, out)
        self.assertIn("SKIP (target exists)", out)
        self.assertTrue(os.path.isdir(os.path.join(self.old, "VAST-AI__UniRig")))
        self.assertTrue(os.path.isfile(os.path.join(self.new, "VAST-AI__UniRig", "keep.txt")))

    def test_other_drive_is_refused(self):
        with mock.patch.object(g3, "same_volume", lambda a, b: False):
            code, out, _ = self.run_cli("--migrate", "--yes")
        self.assertEqual(code, 2)
        self.assertIn("different drives", out)
        self.assertTrue(os.path.isdir(os.path.join(self.old, "VAST-AI__UniRig")))

    def test_agent_cannot_run_yes(self):
        os.environ["FILM_AGENT"] = "geo3d"
        code, out, _ = self.run_cli("--migrate", "--yes")
        self.assertEqual(code, 2)
        self.assertIn("main session only", out)
        self.assertTrue(os.path.isdir(os.path.join(self.old, "VAST-AI__UniRig")))

    def test_verify_catches_a_wrong_size(self):
        moves = g3.migrate_plan(self.old, self.new)["moves"]
        os.makedirs(self.new)
        for m in moves:
            os.rename(m["from"], m["to"])
        Path(self.new, "VAST-AI__UniRig", "skeleton", "x", "model.ckpt").write_bytes(b"y" * 5)
        bad = g3.verify_moved(moves)
        self.assertTrue(any("files / " in b for b in bad), bad)
        self.assertTrue(any("size 5 != lock 7" in b for b in bad), bad)

    def test_models_lists_the_folder_in_use(self):
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn(f"weights folder in use: {self.old}", out)
        self.assertIn("not yet: models --migrate", out)


class TestKillTree(Case):
    def test_timeout_kills_the_grandchild(self):
        pidf = self.tmp / "gc.pid"
        code = (f"import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; "
                f"time.sleep(60)']); open({str(pidf)!r}, 'w').write(str(p.pid)); time.sleep(60)")
        with self.assertRaises(g3.Failed) as e:
            g3.run_child([sys.executable, "-c", code], dict(os.environ), None, 3)
        self.assertIn("killed with its children", str(e.exception))
        pid = int(pidf.read_text())
        deadline = time.time() + 10
        while time.time() < deadline and _alive(pid):
            time.sleep(0.2)
        self.assertFalse(_alive(pid))


def _alive(pid):
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in r.stdout
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except OSError:
        return False


class TestSmokeInEnv(Case):
    """--smoke-only goes through cuda_check.smoke with geo3d's child env, the checkout and shims scanned."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(g3, "load_lock", lambda path=None: FAKE_LOCK)
        p.start()
        self.addCleanup(p.stop)
        self.src = self.tmp / "src"
        (self.src / "Hunyuan3D-Part").mkdir(parents=True)
        self.py = self.mk("venv/python.exe")
        os.environ.update(FILM_GEO3D_SRC=str(self.src), FILM_GEO3D_PYTHON_PARTS=str(self.py),
                          FILM_GEO3D_MODELS=str(self.tmp / "w"), FILM_GEO3D_CACHE=str(self.tmp / "cache"))
        self.mk("w/tencent__Hunyuan3D-Part/p3sam/p3sam.safetensors", 10)
        self.mesh = self.mk("in/m.glb", 4)
        self.calls = []
        test = self

        class FakeCC:
            Refused = type("Refused", (Exception,), {})

            @staticmethod
            def smoke(python, label, cmd=None, **kw):
                test.calls.append(("smoke", python, cmd, kw))
                return types.SimpleNamespace(smoke={"status": test.status, "rc": 0, "seconds": 1.0})

            @staticmethod
            def require(python, exts=(), **kw):
                test.calls.append(("require", python, exts, kw))
                raise FakeCC.Refused("R5: test")

        self.status = "ok"
        p = mock.patch.object(g3, "c_drive_problem", lambda *a, **k: None)   # the temp folder may be on C:
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(g3, "cuda_check", lambda: FakeCC)
        p.start()
        self.addCleanup(p.stop)

    def run_job(self, *extra):
        return helpers.run_main(g3.main, ["parts", "segment", str(self.mesh), "--out", str(self.tmp / "out"),
                                          "--no-ledger", *extra])

    def test_smoke_runs_runners_smoke_py_in_the_env_with_the_child_env(self):
        code, out, err = self.run_job("--smoke-only", "--watched")
        self.assertEqual(code, 0, err)
        kind, python, cmd, kw = self.calls[0]
        self.assertEqual((kind, python), ("smoke", str(self.py)))
        self.assertEqual(cmd[0], str(self.py))
        self.assertTrue(cmd[1].endswith(os.path.join("runners", "smoke.py")))
        self.assertTrue(os.path.isfile(cmd[1]))
        self.assertEqual(kw["env"]["HF_HUB_OFFLINE"], "1")
        self.assertTrue(kw["env"]["FILM_GEO3D_SHIMS_DIR"].endswith("shims"))
        self.assertTrue(kw["env"]["TMP"].startswith(str(self.tmp / "cache")))
        self.assertEqual(kw["scan"][0], str(self.src / "Hunyuan3D-Part"))
        self.assertTrue(kw["scan"][1].endswith("shims"))
        self.assertTrue(kw["cwd"].startswith(str(self.tmp / "cache")))

    def test_failed_smoke_is_exit_1(self):
        self.status = "timeout"
        code, _, err = self.run_job("--smoke-only", "--watched")
        self.assertEqual(code, 1)
        self.assertIn("timeout", err)

    def test_model_run_requires_the_check_with_the_scan(self):
        code, _, err = self.run_job()
        self.assertEqual(code, 2)
        self.assertIn("R5: test", err)
        kind, _py, exts, kw = self.calls[0]
        self.assertEqual(kind, "require")
        self.assertIn("spconv", exts)
        self.assertEqual(kw["scan"][0], str(self.src / "Hunyuan3D-Part"))


class TestRestoredFiles(Case):
    def test_files_exist(self):
        for rel in ("runners/smoke.py", "runners/unirig_run.py", "runners/omni_run.py", "bones_dump.py",
                    "shims/flash_attn/__init__.py", "shims/flash_attn/modules/mha.py", "shims/torch_scatter/__init__.py",
                    "shims/torch_cluster/__init__.py", "README.md"):
            self.assertTrue((GEO3D / rel).is_file(), rel)

    def test_runner_help_needs_no_torch(self):
        for name in ("smoke.py", "unirig_run.py", "omni_run.py"):
            r = subprocess.run([sys.executable, str(RUNNERS / name), "--help"], capture_output=True, text=True,
                               timeout=60)
            self.assertEqual(r.returncode, 0, name + r.stderr)

    def test_smoke_without_cuda_fails_and_writes_its_report(self):
        fake = self.tmp / "fake"
        (fake / "torch").mkdir(parents=True)
        (fake / "torch" / "__init__.py").write_text(
            "__version__ = 'fake'\nclass _C:\n    @staticmethod\n    def is_available():\n        return False\n"
            "cuda = _C()\n", encoding="utf-8")
        out = self.tmp / "smoke"
        env = dict(os.environ, PYTHONPATH=str(fake))
        r = subprocess.run([sys.executable, str(RUNNERS / "smoke.py"), "--model", "parts", "--src", str(self.tmp),
                            "--weights", str(self.tmp), "--out", str(out)], capture_output=True, text=True,
                           timeout=60, env=env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("SMOKE_FAILED", r.stdout)
        rep = json.loads((out / "smoke.json").read_text(encoding="utf-8"))
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["steps"][0]["name"], "torch")
        self.assertIn("is_available", rep["steps"][0]["detail"])

    def test_unirig_task_points_at_the_local_weights(self):
        ur = helpers.load("geo3d/runners/unirig_run.py", "film_geo3d_unirig_test")
        w = str(self.tmp / "w")
        text = ur.task_yaml(str(self.tmp), w, "skeleton")
        self.assertIn(os.path.join(w, "VAST-AI__UniRig").replace("\\", "/") + "/skeleton/articulation-xl_quantization_256/"
                      "model.ckpt", text)
        a = types.SimpleNamespace(out=str(self.tmp / "o"), stem="m", mesh="m.glb", faces=50000, seed=1, skin=False)
        self.assertEqual([n for n, _ in ur.steps(a)], ["extract", "skeleton"])
        a.skin = True
        self.assertEqual([n for n, _ in ur.steps(a)], ["extract", "skeleton", "extract skeleton", "skin", "merge"])

    @unittest.skipUnless(shutil.which("blender") or os.path.isdir(r"C:\Program Files\Blender Foundation"),
                         "Blender not installed")
    def test_bones_dump_in_blender(self):
        bl = helpers.load("blender/blender.py", "film_geo3d_bl_test")
        exe, why = bl.find()
        if not exe:
            self.skipTest(why)
        glb = self.tmp / "arm.glb"
        make = ("import bpy; bpy.ops.wm.read_factory_settings(use_empty=True); "
                "bpy.ops.object.armature_add(location=(0, 0, 0)); a = bpy.context.object; "
                "bpy.ops.object.mode_set(mode='EDIT'); b = a.data.edit_bones.new('tip'); b.head = (0, 0, 1); "
                "b.tail = (0, 0, 2); b.parent = a.data.edit_bones[0]; bpy.ops.object.mode_set(mode='OBJECT'); "
                f"bpy.ops.export_scene.gltf(filepath={str(glb)!r})")
        r = subprocess.run([exe, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", make],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        out = self.tmp / "bones.json"
        r = subprocess.run([exe, "-b", "--factory-startup", "--python-exit-code", "1", "-P",
                            str(GEO3D / "bones_dump.py"), "--", "--in", str(glb), "--out", str(out)],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        data = json.loads(out.read_text(encoding="utf-8"))
        names = {b["name"]: b for b in data["bones"]}
        self.assertEqual(len(names), 2)
        self.assertEqual(names["tip"]["parent"], "Bone")
        self.assertAlmostEqual(names["tip"]["length"], 1.0, places=3)


if __name__ == "__main__":
    unittest.main()
