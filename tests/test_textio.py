"""tools/textio.py utf8_stdio(): the lab's CLIs must not crash on a cp1252 console (#103: drive_sync.py plan died on
the arrow of its 'CHANGED file' line on the Windows lab PC). Each tool runs in a subprocess with
PYTHONIOENCODING=cp1252 and prints Vietnamese / arrow text."""
import io, os, shutil, subprocess, sys, unittest

from helpers import EPISODE_FIX, REPO, TOOLS, TmpDirCase, load

textio = load("textio.py", "film_textio")

PROJECT_MD = """---
project: demo
drive:
  name: Demo
  root: ROOT-ID
  folders:
    00_QuanLy: F-QL
    02_KinhThu: F-KT
    03_KichBan: F-KB
    03_KichBan/ep01-bac-thi: F-KB-E1
    99_LuuTru: F-LT
---
"""


class UnitTest(unittest.TestCase):
    def test_reconfigures_a_cp1252_stream(self):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252")
        with self.assertRaises(UnicodeEncodeError):
            stream.write("→ Hoàng hôn núi Đan")
            stream.flush()
        raw2 = io.BytesIO()
        stream = io.TextIOWrapper(raw2, encoding="cp1252")
        textio.utf8_stdio([stream])
        stream.write("→ Hoàng hôn núi Đan")
        stream.flush()
        self.assertEqual(raw2.getvalue().decode("utf-8"), "→ Hoàng hôn núi Đan")

    def test_streams_without_reconfigure_are_left_alone(self):
        s = io.StringIO()
        textio.utf8_stdio([s])                    # no AttributeError
        s.write("→")
        self.assertEqual(s.getvalue(), "→")

    def test_netfetch_keeps_its_name(self):
        nf = load("netfetch.py", "film_netfetch_textio")
        self.assertEqual(nf.utf8_stdio.__module__, "textio")


class Cp1252Console(TmpDirCase, unittest.TestCase):
    def run_tool(self, *argv, cwd=None):
        env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
        env.pop("LC_ALL", None)
        p = subprocess.run([sys.executable, *argv], capture_output=True, cwd=cwd or self.tmp, env=env, timeout=120)
        out, err = p.stdout.decode("utf-8"), p.stderr.decode("utf-8", "replace")
        self.assertNotIn("Traceback", err, err)
        self.assertNotIn("UnicodeEncodeError", out + err)
        return p.returncode, out, err

    def test_drive_sync_plan_changed_file(self):
        pd = self.tmp / "projects" / "demo"
        (pd / "ep01-bac-thi").mkdir(parents=True)
        (pd / "PROJECT.md").write_text(PROJECT_MD, encoding="utf-8")
        (pd / "ep01-bac-thi" / "kịch-bản.md").write_text("[00:00] mở đầu\n", encoding="utf-8")
        code, out, err = self.run_tool(str(TOOLS / "drive_sync.py"), "snapshot", "projects/demo")
        self.assertEqual(code, 0, err)
        (pd / "ep01-bac-thi" / "kịch-bản.md").write_text("[00:00] mở đầu – sửa\n", encoding="utf-8")
        code, out, err = self.run_tool(str(TOOLS / "drive_sync.py"), "plan", "projects/demo")
        self.assertIn(code, (0, 1), err)
        self.assertIn("→ download", out)                 # the line that crashed (#103)
        self.assertIn("kịch-bản.md", out)

    def test_status_and_check_episode(self):
        ep = self.tmp / "ep01-test-ep"
        shutil.copytree(EPISODE_FIX, ep)
        code, out, err = self.run_tool(str(TOOLS / "status.py"), str(ep))
        self.assertIn(code, (0, 1), err)
        self.assertIn("STAGE", out)
        code, out, err = self.run_tool(str(TOOLS / "check_episode.py"), "episode", str(ep))
        self.assertIn(code, (0, 1), err)

    def test_help_of_every_cli(self):
        for tool in ("bundle.py", "styleframes.py", "ark.py", "rename_episode.py", "drive_sync.py", "georef.py"):
            code, out, err = self.run_tool(str(TOOLS / tool), "--help", cwd=REPO)
            self.assertEqual(code, 0, tool + err)


if __name__ == "__main__":
    unittest.main()
