"""tools/review/watch.py GLB side (#78, #84, #87): one Blender run -> full + light preview + mesh sidecar as one step
(glbstep), the content fingerprint skip (--skip-if), identical GLB bytes not published twice, --no-preview / --no-full,
--animations auto in the argv, <blend stem>_motion.json picked up, watch.json (dirs, glb keys, unknown keys, bad values,
links and paths outside the project refused), a routed .glb through Watcher.publish_glb, review.py watch pass-through."""
import json, os, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

import numpy as np

import helpers
from helpers import REPO, TmpDirCase, load, run_main
from test_review_watch import FakeReview, WatchCase, glb_bytes, watch
from test_review import review
from test_web_glb import Glb, box


class GlbWatchCase(WatchCase):
    def setUp(self):
        super().setUp()
        self.fp = "fp1"
        self.same_bytes = False

    def fake_blender(self, cmd, **kw):
        """Writes the full GLB (positional after '--'), --preview, --mesh-report and <out>.json; with --skip-if equal
        to self.fp only the unchanged note."""
        self.blender_calls.append(cmd)
        self.cwds = getattr(self, "cwds", []) + [kw.get("cwd")]
        rest = cmd[cmd.index("--") + 1:]
        out = rest[0]
        opt = lambda k: rest[rest.index(k) + 1] if k in rest else None
        if opt("--skip-if") == self.fp:
            Path(out + ".json").write_text(json.dumps({"unchanged": True, "fingerprint": self.fp}), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        pad = 0 if self.same_bytes else len(self.blender_calls)
        Path(out).write_bytes(glb_bytes(pad=pad * 4))
        if opt("--preview"):
            Path(opt("--preview")).write_bytes(glb_bytes(verts=12))
        if opt("--mesh-report"):
            Path(opt("--mesh-report")).write_text(json.dumps({"version": 1, "totals": {
                "boundary_edges": 4, "non_manifold_edges": 4, "islands": 1, "watertight": False, "has_uv": True}}),
                encoding="utf-8")
        Path(out + ".json").write_text(json.dumps({"verts": 30, "faces": 10, "decimate": 1.0, "fingerprint": self.fp,
                                                   "dropped": {"hair_curves": 2}}), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    def glb_steps(self):
        return [e for e in self.of("step") if str(e[3]).endswith(".glb")]


class TestBlendExport(GlbWatchCase):
    def test_one_run_full_preview_sidecar_one_step(self):
        self.touch("characters/huy/huy.blend", age=60)
        self.touch("characters/huy/huy_motion.json", b'{"version": 1, "actions": {}}', age=60)
        self.watcher().scan()
        (cmd,) = self.blender_calls
        rest = cmd[cmd.index("--") + 1:]
        self.assertEqual(rest[rest.index("--animations") + 1], "auto")
        self.assertEqual(rest[rest.index("--max-tris") + 1], "300000")
        self.assertIn("--draco", rest)
        self.assertTrue(rest[rest.index("--preview") + 1].endswith("_preview.glb"))
        self.assertTrue(rest[rest.index("--mesh-report") + 1].endswith("_mesh.json"))
        self.assertTrue(rest[rest.index("--motion") + 1].endswith("huy_motion.json"))
        self.assertNotIn("--skip-if", rest, "no fingerprint yet")
        self.assertEqual(Path(self.cwds[0]), self.tmp / "media" / "shk-huy", "Blender runs in the output folder")
        (step,) = self.glb_steps()
        self.assertTrue(step[3].endswith("_preview.glb"), "the step shows the light copy")
        st = step[4]
        self.assertTrue(st["preview"])
        self.assertRegex(st["full_glb"], r"^shk-huy/huy-\d{8}-\d{6}\.glb$")
        self.assertRegex(st["mesh"], r"^shk-huy/huy-\d{8}-\d{6}_mesh\.json$")
        self.assertEqual(st["mesh_summary"]["boundary_edges"], 4)
        self.assertEqual((st["verts"], st["faces"], st["fingerprint"], st["dropped"]), (30, 10, "fp1", {"hair_curves": 2}))
        rec = json.loads((self.tmp / "state.json").read_text(encoding="utf-8"))["blends"]["characters/huy/huy.blend"]
        self.assertEqual(rec["fingerprint"], "fp1")

    def test_same_fingerprint_is_not_exported_again(self):
        b = self.touch("characters/huy/huy.blend", age=60)
        self.watcher().scan()
        self.log.clear()
        os.utime(b, (self.now - 30, self.now - 30))                     # saved again, nothing changed
        w = self.watcher()
        r = w.scan()
        self.assertEqual(len(self.blender_calls), 2)
        rest = self.blender_calls[1][self.blender_calls[1].index("--") + 1:]
        self.assertEqual(rest[rest.index("--skip-if") + 1], "fp1")
        self.assertEqual((self.glb_steps(), r["exported"]), ([], 0))
        self.assertEqual([e[3] for e in self.of("job")], ["running", "done"])
        media = sorted(p.name for p in (self.tmp / "media" / "shk-huy").iterdir())
        self.assertEqual(len([m for m in media if m.endswith(".json") and ".glb" in m]), 1, "unchanged note removed")
        w.scan()
        self.assertEqual(len(self.blender_calls), 2, "the state remembers the new mtime")

    def test_identical_glb_bytes_are_removed(self):
        self.same_bytes = True
        b = self.touch("characters/huy/huy.blend", age=60)
        self.watcher().scan()
        before = sorted(p.name for p in (self.tmp / "media" / "shk-huy").iterdir())
        self.log.clear()
        self.fp = "fp-other"                                            # the skip test fails, the bytes are the same
        os.utime(b, (self.now - 30, self.now - 30))
        self.watcher().scan()
        self.assertEqual(self.glb_steps(), [])
        after = sorted(p.name for p in (self.tmp / "media" / "shk-huy").iterdir())
        self.assertEqual(after, before, "the files of the duplicate export are removed")

    def test_no_preview_and_no_full(self):
        self.touch("characters/huy/huy.blend", age=60)
        w = self.watcher()
        w.glb_opts = dict(watch.GLB_DEFAULTS, preview=False)
        w.scan()
        rest = self.blender_calls[-1][self.blender_calls[-1].index("--") + 1:]
        self.assertNotIn("--preview", rest)
        (step,) = self.glb_steps()
        self.assertFalse(step[3].endswith("_preview.glb"))
        self.assertNotIn("full_glb", step[4])
        self.touch("characters/te/te.blend", age=60)
        w2 = self.watcher()
        w2.glb_opts = dict(watch.GLB_DEFAULTS, full=False, draco=False, preview_tris=50000, animations="on")
        w2.scan()
        rest = self.blender_calls[-1][self.blender_calls[-1].index("--") + 1:]
        self.assertEqual((rest[rest.index("--max-tris") + 1], rest[rest.index("--animations") + 1]), ("50000", "on"))
        self.assertIn("--no-draco", rest)
        te = [e for e in self.glb_steps() if e[1] == "shk-te"]
        self.assertTrue(te[0][3].endswith("_preview.glb"))
        self.assertNotIn("full_glb", te[0][4])
        self.assertEqual([p.name for p in (self.tmp / "media" / "shk-te").glob("te-*[0-9].glb")], [],
                         "--no-full: the full GLB was only needed for the sidecar")

    def test_a_routed_glb_goes_through_glbstep(self):
        g = Glb()
        V, F = box()
        g.node(g.mesh(V, F[2:], uv=True, name="phoi"))
        src = g.write(self.tmp / "phoi_raw_v01.glb")
        w = self.watcher()
        unit = watch.Unit("shk-huy", "Huy", "model", str(self.out), [str(self.out)], {}, slug="huy")
        rv = w.review(unit)
        rv.publish_file = lambda p: f"shk-huy/{os.path.basename(p)}"        # the real client copies; enough here
        self.assertTrue(w.publish_glb(unit, src, "hunyuan3d · phôi v01"))
        (step,) = self.glb_steps()
        self.assertEqual(step[2], "hunyuan3d · phôi v01")
        self.assertEqual(step[4]["mesh"], "shk-huy/phoi_raw_v01_mesh.json")
        self.assertEqual(step[4]["mesh_summary"]["boundary_edges"], 4)
        self.assertEqual(self.blender_calls, [], "small: no preview, no Blender")


class TestWatchConfig(TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "out" / "shk"
        self.root.mkdir(parents=True)

    def cfg(self, data, name="watch.json"):
        (self.root / name).write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")

    def test_keys_unknown_and_missing(self):
        self.assertEqual(watch.load_config(str(self.root)), {}, "no watch.json: defaults")
        with self.assertRaises(watch.ConfigError):
            watch.load_config(str(self.root), "other.json", explicit=True)
        self.cfg({"dirs": ["characters", "q01t03/renders3d"], "glb": {"preview_tris": 200000, "draco": False,
                                                                       "animations": "on", "zoom": 1},
                  "since": 2, "interval": 3, "colour": "red"})
        with mock.patch("sys.stdout") as so:
            c = watch.load_config(str(self.root))
        printed = "".join(str(x.args[0]) for x in so.write.call_args_list)
        self.assertIn("unknown key 'colour'", printed)
        self.assertIn("unknown glb key 'zoom'", printed)
        self.assertEqual(c["dirs"], ["characters", "q01t03/renders3d"])
        self.assertEqual(c["glb"], {"preview_tris": 200000, "draco": False, "animations": "on"})
        self.assertEqual((c["since"], c["interval"]), (2.0, 3.0))

    def test_bad_values_are_refused(self):
        for bad in ({"dirs": ["/etc"]}, {"dirs": "characters"}, {"dirs": ["../x"]}, {"glb": {"preview_tris": 10}},
                    {"glb": {"animations": "maybe"}}, {"glb": {"draco": "yes"}}, {"glb": {"decimate": 3}},
                    {"glb": {"full": False, "preview": False}}, {"since": -1}, {"rules": {"a": 1}}, "[1, 2]", "{bad"):
            with self.subTest(bad=bad):
                self.cfg(bad)
                with self.assertRaises(watch.ConfigError), mock.patch("sys.stdout"):
                    watch.load_config(str(self.root))
        for rel in ("../x.json", "/etc/passwd", "C:\\x.json"):
            with self.assertRaises(watch.ConfigError):
                watch.load_config(str(self.root), rel, explicit=True)

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_a_link_is_never_followed(self):
        outside = self.tmp / "secret.json"
        outside.write_text('{"since": 1}', encoding="utf-8")
        os.symlink(outside, self.root / "watch.json")
        with self.assertRaises(watch.ConfigError):
            watch.load_config(str(self.root))

    def test_cli_wins_and_main_refuses_bad_files(self):
        self.cfg({"glb": {"preview_tris": 200000, "full": False}, "since": 2, "dirs": ["characters"]})
        p = watch.argparse.Namespace(dir=None, since=None, interval=None, max_glb_mb=None, decimate=None,
                                     no_preview=False, no_full=False, no_draco=True, preview_tris=150000)
        glb = watch.apply_config(p, watch.load_config(str(self.root)))
        self.assertEqual((glb["preview_tris"], glb["full"], glb["draco"], p.since, p.dir, p.interval),
                         (150000, False, False, 2.0, ["characters"], 5.0))
        with self.assertRaises(watch.ConfigError):
            watch.apply_config(watch.argparse.Namespace(dir=None, since=None, interval=None, max_glb_mb=None,
                                                        decimate=None, no_preview=True, no_full=True, no_draco=False,
                                                        preview_tris=None), {})
        self.cfg({"glb": {"preview_tris": 5}})
        with mock.patch.object(watch.client, "lab_out", lambda *a: str(self.tmp / "out" / "/".join(a))), \
                mock.patch("sys.stderr"):
            self.assertEqual(watch.main(["shk", "--once"]), 2)
            self.assertEqual(watch.main(["shk", "--config", "../x.json", "--once"]), 2)

    def test_rules_merge_through_load_rules_when_present(self):
        self.cfg({"rules": [{"match": "x/(?P<asset>[a-z]+)/", "build": "{project}-{asset}"}]})
        seen = []
        fake = lambda extra=None: seen.append(extra) or ["merged"]
        with mock.patch.object(watch.client, "lab_out", lambda *a: str(self.tmp / "out" / "/".join(a))), \
                mock.patch.object(watch.Watcher, "scan", lambda self: {"published": 0, "exported": 0, "pending": 0}), \
                mock.patch.object(watch.time, "sleep", lambda s: None), mock.patch("sys.stdout"):
            with mock.patch.dict(watch.__dict__, {"load_rules": fake}):
                self.assertEqual(watch.main(["shk", "--once"]), 0)
            # Watcher() loads the default rules first (review-core), then main() merges watch.json's rules
            self.assertEqual(seen[-1], [{"match": "x/(?P<asset>[a-z]+)/", "build": "{project}-{asset}"}])
            self.assertTrue(all(x is None for x in seen[:-1]), seen)
            if "load_rules" not in watch.__dict__:
                self.assertEqual(watch.main(["shk", "--once"]), 0, "without the rule engine: a warning, no route")


class TestWatchCliFlags(TmpDirCase, unittest.TestCase):
    def test_review_watch_passes_the_glb_flags(self):
        code, out, _ = run_main(review.main, ["watch", "shk", "--config", "watch.json", "--no-preview", "--no-full",
                                              "--preview-tris", "200000", "--no-draco", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("--config watch.json --preview-tris 200000 --no-preview --no-full --no-draco",
                      out.replace("\\", "/"))

    def test_example_config_parses(self):
        root = self.tmp / "p"
        root.mkdir()
        (root / "watch.json").write_bytes((REPO / "tools" / "review" / "watch.example.json").read_bytes())
        c = watch.load_config(str(root))
        self.assertEqual(set(c["glb"]), set(watch.GLB_DEFAULTS))


if __name__ == "__main__":
    unittest.main()
