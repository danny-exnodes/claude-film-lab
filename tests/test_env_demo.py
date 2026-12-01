"""tools/env/demo.py (#153: restored after the round-4 loss): `env.py demo` builds a sample sa ban without GPU or
downloads and its detail corridor passes."""
import json, os, unittest
from unittest import mock

import helpers

try:
    import scipy  # noqa: F401
    HAVE_SCIPY = True
except ImportError:
    HAVE_SCIPY = False


@unittest.skipUnless(HAVE_SCIPY, "scipy not installed")
class TestDemo(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"FILM_OUT_ROOTS": str(self.tmp)})    # the temp folder may be on C:
        p.start()
        self.addCleanup(p.stop)

    def test_demo_builds_and_the_corridor_passes(self):
        env = helpers.load("env/env.py", "film_env_demo_test")
        out = self.tmp / "demo"
        code, stdout, err = helpers.run_main(env.main, ["demo", "--out", str(out), "--seed", "3"])
        self.assertEqual(code, 0, stdout + err)
        info = json.loads((out / "demo.json").read_text(encoding="utf-8"))
        self.assertEqual(info["corridor"], "PASS")
        for k in ("terrain", "regions", "kit_json", "rules", "flight", "scatter", "corridor_json"):
            self.assertTrue(os.path.isfile(info[k]), k)
        kit = json.loads((out / "kit" / "kit.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(a["kind"] for a in kit["assets"]), ["house", "rock", "tree"])
        self.assertTrue(all(a["lod"]["lod1"] for a in kit["assets"]))
        self.assertGreater(info["instances"], 100)

    def test_same_seed_same_scatter_and_refuses_a_full_folder(self):
        dm = helpers.load("env/demo.py", "film_env_demo_mod")
        a = dm.build(str(self.tmp / "a"), 5, say=lambda *x: None)
        b = dm.build(str(self.tmp / "b"), 5, say=lambda *x: None)
        self.assertEqual(a["instances"], b["instances"])
        env = helpers.load("env/env.py", "film_env_demo_test2")
        code, _, err = helpers.run_main(env.main, ["demo", "--out", str(self.tmp / "a")])
        self.assertEqual(code, 2, err)
        self.assertIn("not empty", err)


if __name__ == "__main__":
    unittest.main()
