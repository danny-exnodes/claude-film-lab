"""A fake Blender for blender.py mesh-clean / auto-rig (issue #97): answers -P meshclean.py and -P autorig.py like the
real scripts (files + json), records its argv and env; anything else goes to test_blender.FAKE (scene.py renders)."""
import json, os

from unittest import mock

import helpers
from test_blender import FAKE, make_exe

CREATURE_FAKE = r'''
import json, os, shutil, sys
_argv = sys.argv[1:]
_script = _argv[_argv.index("-P") + 1] if "-P" in _argv else ""
if _script.endswith(("meshclean.py", "autorig.py")):
    with open(os.environ["FAKE_BLENDER_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps(_argv) + "\n")
    if os.environ.get("FAKE_BLENDER_FAIL") == "early":
        print("Error: Python: Traceback ... bmesh exploded", flush=True)
        sys.exit(1)
    rest = _argv[_argv.index("--") + 1:]
    opt, i = {}, 0
    while i < len(rest):
        if i + 1 < len(rest) and not rest[i + 1].startswith("--"):
            opt[rest[i]] = rest[i + 1]; i += 2
        else:
            opt[rest[i]] = True; i += 1
    out, name = opt["--out"], opt["--name"]
    if _script.endswith("meshclean.py"):
        files = {"glb": name + "_clean.glb", "blend": name + "_clean.blend", "json": "clean.json"}
        shutil.copyfile(os.environ.get("FAKE_CLEAN_GLB") or opt["--glb"], os.path.join(out, files["glb"]))
        open(os.path.join(out, files["blend"]), "wb").write(b"BLENDER-fake")
        print("film-blender: clean: 12 tris", flush=True)
        removed = int(os.environ.get("FAKE_REMOVED", "0"))
        rep = {"tool": "tools/blender/meshclean.py", "blender": "5.3.0", "name": name, "files": files,
               "stages": {"import": {"verts": 100}, "islands": {"removed_verts": removed, "removed": 1 if removed else 0},
                          "final": {"tris": 12, "non_manifold_edges": 0}},
               "max_shift": float(os.environ.get("FAKE_SHIFT", "0")), "notes": [],
               "params": {k: opt.get(k) for k in ("--min-island", "--merge-dist", "--hole-sides")},
               "env_gpu_held": os.environ.get("FILM_GPU_HELD")}
        json.dump(rep, open(os.path.join(out, "clean.json"), "w"))
        sys.exit(0)
    plan = json.load(open(opt["--plan-json"], encoding="utf-8"))
    files = {"blend": name + "_rig.blend", "json": "rig_report.json"}
    open(os.path.join(out, files["blend"]), "wb").write(b"BLENDER-fake")
    test = "--no-test-actions" not in rest
    acts = {}
    if test:
        for a, lab in (("test_walk_cycle", "Đi thử"), ("test_spine_wave", "Uốn sống lưng"),
                       ("test_head_turn", "Quay đầu"), ("test_spring_shake", "Rung chuỗi")):
            acts[a] = {"label_vi": lab, "frames": [1, int(opt["--frames"])], "fps": 24, "fcurves": 3,
                       "metrics": {"slide_mm": 0.0 if a == "test_walk_cycle" else None, "max_bend_deg": 4.2,
                                   "edge_stretch_p99": 1.05, "edge_stretch_max": 1.2}}
    rep = {"tool": "tools/blender/autorig.py", "blender": "5.3.0", "files": files, "bones": {"total": len(plan["bones"])},
           "actions": acts, "metrics": {k: v["metrics"] for k, v in acts.items()}, "warnings": [],
           "env_gpu_held": os.environ.get("FILM_GPU_HELD")}
    json.dump(rep, open(os.path.join(out, "rig_report.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("film-blender: done", flush=True)
    sys.exit(0)
'''


class CreatureCliMixin:
    """Fake Blender + env for blender.py creature commands (use with helpers.TmpDirCase, unittest.TestCase)."""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "argv.log"
        self.exe = make_exe(self.bin, "blender", CREATURE_FAKE + FAKE)
        env = {"FILM_BLENDER": str(self.exe), "FAKE_BLENDER_LOG": str(self.log),
               "FAKE_BLENDER_SPEC_PY": str(helpers.TOOLS / "blender" / "spec.py"),
               "FILM_GPU_LOCK": str(self.tmp / "gpu" / "gpu.lock")}
        self.env = mock.patch.dict(os.environ, env)
        self.env.start()
        for k in ("FAKE_BLENDER_FAIL", "FILM_GPU_HELD", "FILM_GPU_QUEUE", "FILM_GPU_WAIT", "FILM_AGENT",
                  "FILM_REVIEW_BUILD", "FAKE_CLEAN_GLB", "FAKE_REMOVED", "FAKE_SHIFT"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text(encoding="utf-8").splitlines() if l.strip()]
