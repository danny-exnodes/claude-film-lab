"""tools/pathsafe.py (#99): no lab tool writes to the root of the system drive through a relative or drive-relative
path. The Windows rules are checked through ntpath (nt=True) on any OS."""
import os, unittest
from unittest import mock

import helpers

ps = helpers.load("pathsafe.py", "film_pathsafe")
LAB = r"D:\Projects\Danny\claude-film-lab"
WT = r"D:\Projects\Danny\claude-film-lab-wt\r4-x"
ROOTS = [LAB, WT]


def nt(path, cwd=r"C:\Users\ADMIN", **kw):
    return ps.check_output(path, cwd, nt=True, env={"SystemDrive": "C:"}, roots=ROOTS, **kw)


class TestWindowsRules(unittest.TestCase):
    def test_relative_path_from_a_folder_outside_the_lab_is_refused(self):
        why = nt(r"out\x.png")
        self.assertIn("relative path", why)
        self.assertIn(r"C:\Users\ADMIN", why)
        self.assertIn("D:", why)
        self.assertIn("--still", nt("rel/x.png", what="--still"))

    def test_drive_relative_paths_are_refused_anywhere(self):
        for p in (r"\out\x.png", "/out/x.png", "C:out\\x.png", "D:x.png"):
            with self.subTest(p=p):
                self.assertIn("drive-relative", nt(p, cwd=LAB))

    def test_system_drive_outside_the_lab_is_refused(self):
        self.assertIn("system drive C:", nt(r"C:\Users\x\a.png", cwd=LAB))
        self.assertIn("system drive C:", nt(r"c:\out\a.png", cwd=LAB))
        # a relative path that climbs out of a lab root on C: is judged where it lands
        why = ps.check_output(r"..\..\Windows\Temp\x.png", r"C:\lab\a", nt=True, env={"SystemDrive": "C:"},
                              roots=[r"C:\lab"])
        self.assertIn("system drive C:", why)

    def test_allowed(self):
        self.assertIsNone(nt(r"D:\Projects\Danny\out\x.png"))          # the data drive: anywhere
        self.assertIsNone(nt(r"E:\renders\x.png"))
        self.assertIsNone(nt(r"out\x.png", cwd=LAB))                   # relative inside the lab
        self.assertIsNone(nt(r"out\x.png", cwd=WT + r"\tools"))
        self.assertIsNone(nt(r"\\nas\share\x.png"))                    # UNC is absolute
        self.assertIsNone(nt(None))
        self.assertIsNone(nt(""))
        # a lab root on C: (FILM_OUT_ROOTS) is allowed there
        self.assertIsNone(ps.check_output(r"C:\lab\out\x.png", r"C:\Users", nt=True, env={"SystemDrive": "C:"},
                                          roots=[r"C:\lab"]))
        # another system drive letter
        self.assertIsNone(ps.check_output(r"C:\Users\x\a.png", LAB, nt=True, env={"SystemDrive": "E:"}, roots=ROOTS))
        self.assertIn("system drive E:", ps.check_output(r"e:\x.png", LAB, nt=True, env={"SystemDrive": "E:"},
                                                         roots=ROOTS))

    def test_case_insensitive_roots(self):
        self.assertIsNone(nt(r"x.png", cwd=LAB.lower()))
        self.assertTrue(ps.inside(r"d:\PROJECTS\danny\claude-film-lab\out", ROOTS, nt=True))
        self.assertFalse(ps.inside(r"D:\Projects\Danny\claude-film-lab-old", [LAB], nt=True))


class TestPosixRules(unittest.TestCase):
    def test_relative_outside_the_lab_refused_inside_allowed(self):
        roots = ["/lab", "/wt/a"]
        self.assertIn("relative path", ps.check_output("rel/x.png", "/tmp/elsewhere", nt=False, env={}, roots=roots))
        self.assertIsNone(ps.check_output("rel/x.png", "/lab/tools", nt=False, env={}, roots=roots))
        self.assertIsNone(ps.check_output("/tmp/x.png", "/anywhere", nt=False, env={}, roots=roots))
        self.assertFalse(ps.drive_relative("/x", nt=False))
        self.assertIsNone(ps.system_drive(nt=False))

    def test_lab_roots_has_this_checkout_and_env(self):
        roots = ps.lab_roots({"FILM_OUT_ROOTS": os.pathsep.join(["/extra/a", "", "/extra/b"])})
        self.assertEqual(roots[0], ps.REPO)
        self.assertIn(ps.main_checkout(), roots)
        self.assertEqual(roots[-2:], ["/extra/a", "/extra/b"])


class TestHelpers(helpers.TmpDirCase, unittest.TestCase):
    def test_is_blender(self):
        for exe in ("blender", "Blender.exe", r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe",
                    "/usr/bin/blender", "blender-launcher.exe"):
            self.assertTrue(ps.is_blender(exe), exe)
        for exe in ("python", "blender.py", "blenderkit", "", None, "bash"):
            self.assertFalse(ps.is_blender(exe), exe)

    def test_relative_path_args(self):
        args = ["-b", "scene.blend", "--python-exit-code", "1", "-P", "script.py", "--", "--out", "renders/s01",
                "//render/", "D:/abs/x.png", "/abs/y.png", "-o", r"C:\abs\z.png", "--frames", "1:24", "16/9",
                "--out=rel/x.png", "import os; print(1)", "http://127.0.0.1:8188/x", "64"]
        self.assertEqual(ps.relative_path_args(args, nt=True),
                         ["scene.blend", "script.py", "renders/s01", "/abs/y.png", "rel/x.png"])
        self.assertEqual(ps.relative_path_args(args, nt=False),
                         ["scene.blend", "script.py", "renders/s01", "D:/abs/x.png", r"C:\abs\z.png", "rel/x.png"])
        self.assertEqual(ps.relative_path_args([r"out\x.png", r"\tmp\y"], nt=True), [r"out\x.png", r"\tmp\y"])
        self.assertEqual(ps.relative_path_args([], nt=True), [])

    def test_blender_cwd(self):
        d = self.tmp / "bl" / "cwd"
        with mock.patch.dict(os.environ, {"FILM_BLENDER_CWD": str(d)}):
            self.assertEqual(ps.blender_cwd(), str(d))
        self.assertTrue(d.is_dir())
        with mock.patch.dict(os.environ, {"FILM_BLENDER_CWD": ""}):
            with mock.patch.object(ps.os, "makedirs") as mk:
                path = ps.blender_cwd()
        self.assertEqual(path, os.path.join(ps.REPO, "out", "_blender", "cwd"))
        mk.assert_called_once()


if __name__ == "__main__":
    unittest.main()
