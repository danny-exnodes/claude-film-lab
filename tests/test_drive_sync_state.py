"""drive_sync.py on the lab PC (#103): plan --state / --core / --episode, save never pulls an older Drive copy over newer
local work (--modified, .pushed.log), the HANDOFF.md template and status.py's HANDOFF line. Temp trees only; the
project, episode and asset names are synthetic."""
import datetime, json, os, shutil, time, unittest

from helpers import EPISODE_FIX, REPO, TmpDirCase, load, run_main
from test_drive_sync import EP2, SaveCase

ds = load("drive_sync.py", "film_drive_sync_state")
status = load("status.py", "film_status_handoff")

EP = "q01-t03-nui-mau"          # synthetic episode folder (id q01t03)
EP_OTHER = "q01-t02-song-xa"

PROJECT_MD = f"""---
project: demo
drive:
  name: Demo
  root: ROOT-ID
  folders:
    00_QuanLy: F-QL
    01_TaiLieuGoc: F-TLG
    02_KinhThu: F-KT
    02_KinhThu/NhanVat: F-NV
    02_KinhThu/NhanVat/ky-lan: F-NV-1
    02_KinhThu/NhanVat/chim-lua: F-NV-2
    02_KinhThu/NhanVat/ran-nuoc: F-NV-3
    03_KichBan: F-KB
    03_KichBan/{EP}: F-KB-E3
    03_KichBan/{EP_OTHER}: F-KB-E2
    04_SanXuat: F-SX
    04_SanXuat/{EP}: F-SX-E3
    99_LuuTru: F-LT
---
"""


def make_tree(root, scripts=167):
    """A working copy shaped like a long local 3D session: state files, core documents, a 3D team's scripts, asset
    records, demo folders, a ledger and lots of character work files."""
    pd, out = root / "projects" / "demo", root / "out" / "demo"
    files = {
        "PROJECT.md": PROJECT_MD, "SERIES.md": "# s\n", "pronunciation.csv": "term,doc\n",
        "TienDo_SanXuat.csv": "tap,khau\n",
        f"{EP}/EPISODE.md": "---\nstage: 3\n---\n", f"{EP}/ASSETS.md": "# a\n", f"{EP}/HANDOFF.md": "# HANDOFF\n",
        f"{EP}/HANDOFF_2026-11-27.md": "# old\n", f"{EP}/budget.yaml": "images: 1\n", f"{EP}/prompts.csv": "id\n",
        f"{EP}/shots.csv": "shot\n", f"{EP}/script.md": "x\n", f"{EP}/CAMERA-BIBLE.md": "x\n",
        f"{EP}/research.md": "x\n", f"{EP}/TEAM-3d.md": "x\n", f"{EP}/review/check-v1.txt": "x\n",
        f"{EP}/review/notes-g2.md": "x\n", f"{EP}/shots3d/s01.json": "{}\n", f"{EP}/shots_old.csv": "x\n",
        f"{EP_OTHER}/EPISODE.md": "---\nstage: 1\n---\n",
        "sources/DanhMuc.csv": "file\n",
    }
    for slug in ("ky-lan", "chim-lua", "ran-nuoc"):
        files[f"characters/{slug}/CHARACTER.md"] = "# c\n"
        files[f"characters/{slug}/NOTES.md"] = "# n\n"
        files[f"characters/{slug}/DESIGN-OPTIONS.md"] = "# d\n"
    for i in range(scripts):
        files[f"{EP}/film3d-blender/team-{i % 5}/step_{i:03d}.py"] = f"print({i})\n"
    files[f"{EP}/film3d-blender/__pycache__/step_000.cpython-312.pyc"] = "x"
    for d in ("demo-a", "demo-b"):
        for i in range(8):
            files[f"{d}/f{i}.txt"] = "x\n"
    for rel, text in files.items():
        p = pd / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (out / "q01t03").mkdir(parents=True)
    (out / "q01t03" / "ledger.csv").write_text("ts,kind\n")
    for i in range(40):
        p = out / "characters" / "ky-lan" / "wip" / f"w{i:02d}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"png%d" % i)
    return pd, out


class StateCase(TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.pd, self.out = make_tree(self.tmp)
        self.cwd = os.getcwd()
        os.chdir(self.tmp)

    def tearDown(self):
        os.chdir(self.cwd)
        super().tearDown()

    def plan(self, *extra, text=False):
        code, out, err = run_main(ds.main, ["plan", "projects/demo", "--now", "20261130-1200"]
                                  + ([] if text else ["--json"]) + list(extra))
        self.assertIn(code, (0, 1), err)
        return code, (out if text else json.loads(out))


class TestStateMode(StateCase):
    def test_full_plan_is_unusable(self):
        code, plan = self.plan("--include-out", "out/demo")
        self.assertGreater(len(plan["actions"]), 200)
        self.assertEqual(code, 1)                        # demo-* folders are UNMAPPED

    def test_state_lists_only_state_files(self):
        code, plan = self.plan("--state")
        keys = [a["local"] for a in plan["actions"]] + ([plan["sheet"]["local"]] if plan["sheet"] else [])
        self.assertLessEqual(len(keys), 20)              # done-when of #103
        self.assertEqual(code, 0, plan["create_folders"])
        for k in keys:
            self.assertEqual(ds.file_class(k), "state", k)
        self.assertIn("out/demo/q01t03/ledger.csv", keys)               # without --include-out
        self.assertIn(f"projects/demo/{EP}/HANDOFF.md", keys)
        self.assertIn(f"projects/demo/{EP}/HANDOFF_2026-11-27.md", keys)
        self.assertIn("projects/demo/characters/ky-lan/CHARACTER.md", keys)
        self.assertNotIn(f"projects/demo/{EP}/script.md", keys)
        self.assertEqual(plan["unmapped"], [])
        f = plan["filtered"]
        self.assertEqual(f["mode"], "state")
        self.assertGreater(f["not_checked"], 167)
        self.assertEqual(next(iter(f["not_checked_by_top"])), f"{EP}/film3d-blender")
        ledger = next(a for a in plan["actions"] if a["local"].endswith("ledger.csv"))
        self.assertIn("pre", ledger)                     # the ledger-merge block is kept

    def test_state_text(self):
        code, text = self.plan("--state", text=True)
        self.assertIn("--state: only state files", text)
        self.assertRegex(text, r"--state: \d+ other file\(s\) not checked \(" + EP + r"/film3d-blender 167")
        self.assertIn("drive_sync.py pack projects/demo --dir <folder>", text)
        self.assertNotIn("UNMAPPED", text)

    def test_core_adds_documents(self):
        code, plan = self.plan("--core")
        keys = {a["local"] for a in plan["actions"]}
        for k in (f"{EP}/script.md", f"{EP}/CAMERA-BIBLE.md", f"{EP}/TEAM-3d.md", f"{EP}/review/notes-g2.md",
                  f"{EP}/shots3d/s01.json", "sources/DanhMuc.csv", "characters/chim-lua/DESIGN-OPTIONS.md",
                  f"{EP}/EPISODE.md"):
            self.assertIn("projects/demo/" + k, keys)
        self.assertNotIn(f"projects/demo/{EP}/review/check-v1.txt", keys)
        self.assertNotIn(f"projects/demo/{EP}/shots_old.csv", keys)
        self.assertFalse(any("film3d-blender" in k for k in keys))

    def test_episode_filter(self):
        code, plan = self.plan("--state", "--episode", "q01t03")
        keys = {a["local"] for a in plan["actions"]}
        self.assertIn(f"projects/demo/{EP}/EPISODE.md", keys)
        self.assertNotIn(f"projects/demo/{EP_OTHER}/EPISODE.md", keys)
        self.assertIn("projects/demo/PROJECT.md", keys)  # project files stay
        code, plan2 = self.plan("--state", "--episode", EP_OTHER)
        keys2 = {a["local"] for a in plan2["actions"]}
        self.assertIn(f"projects/demo/{EP_OTHER}/EPISODE.md", keys2)
        self.assertNotIn("out/demo/q01t03/ledger.csv", keys2)
        code, out, err = run_main(ds.main, ["plan", "projects/demo", "--episode", "q01t03"])
        self.assertEqual(code, 2)
        self.assertIn("--episode narrows --state", err)
        code, out, err = run_main(ds.main, ["plan", "projects/demo", "--state", "--episode", "bad"])
        self.assertEqual(code, 2)

    def test_state_after_push_is_empty(self):
        code, out, err = run_main(ds.main, ["snapshot", "projects/demo", "--include-out", "out/demo"])
        self.assertEqual(code, 0, err)
        code, plan = self.plan("--state")
        self.assertEqual(plan["actions"], [])
        (self.pd / EP / "EPISODE.md").write_text("---\nstage: 4\n---\n")
        (self.pd / EP / "film3d-blender" / "team-0" / "step_000.py").write_text("changed\n")
        code, plan = self.plan("--state")
        self.assertEqual([a["local"] for a in plan["actions"]], [f"projects/demo/{EP}/EPISODE.md"])

    def test_file_class(self):
        c = ds.file_class
        self.assertEqual(c("projects/demo/PROJECT.md"), "state")
        self.assertEqual(c("projects/demo/.drivesyncignore"), "core")
        self.assertEqual(c("projects/demo/locations/dan-te/LOCATION.md"), "state")
        self.assertEqual(c(f"projects/demo/{EP}/review/styleframes/q01t03_contact_v01.png"), "core")
        self.assertIsNone(c(f"projects/demo/{EP}/review/styleframes/sub/x.png"))
        self.assertIsNone(c("projects/demo/characters/ky-lan/wip/a.png"))
        self.assertEqual(c("out/demo/ep01/ledger.csv"), "state")
        self.assertIsNone(c("out/demo/ep01/renders/x.mp4"))
        self.assertIsNone(c("projects/demo/demo-a/EPISODE.md"))


class TestSaveNewerLocal(SaveCase):
    """save --modified / .pushed.log: a local session keeps newer work than Drive (#103 item 3)."""

    def local(self):
        return self.pd / "SERIES.md"

    def iso(self, epoch):
        return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def refused(self, *argv, why):
        before, snap = self.local().read_bytes(), self.snap_text()
        code, out, err = self.save("--id", "FAKE-EP-0001", "--to", "SERIES.md", *argv)
        self.assertEqual(code, 1, out + err)
        self.assertIn(why, err)
        self.assertIn("Nothing was written", err)
        self.assertEqual(self.local().read_bytes(), before)
        self.assertEqual(self.snap_text(), snap)

    def test_drive_copy_older_than_local_is_refused(self):
        self.snapshot()
        now = time.time()
        os.utime(self.local(), (now, now))
        self.refused("--modified", self.iso(now - 86400), why="local copy is newer than the Drive file")
        code, out, err = self.save("--id", "FAKE-EP-0001", "--to", "SERIES.md", "--modified", self.iso(now - 86400),
                                   "--force")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.local().read_bytes(), EP2)

    def test_newer_drive_copy_is_accepted(self):
        self.snapshot()
        code, out, err = self.save("--id", "FAKE-EP-0001", "--to", "SERIES.md", "--modified",
                                   self.iso(time.time() + 3600))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.local().read_bytes(), EP2)

    def test_not_modified_since_the_pull(self):
        self.snapshot()
        old = time.time() - 10 * 86400
        os.utime(self.local(), (old, old))              # local file older than the Drive copy...
        self.refused("--modified", self.iso(old + 3600), why="Drive file not modified since the last pull")

    def test_pushed_from_here_under_another_id(self):
        self.snapshot()
        (self.pd / ".pushed.log").write_text("2026-11-29T10:00:00Z projects/demo/SERIES.md NEWER-ID\n")
        self.refused(why="this file was pushed from here as NEWER-ID")
        code, out, err = self.save("--id", "FAKE-EP-0001", "--to", "SERIES.md", "--modified",
                                   self.iso(time.time() + 3600))
        self.assertEqual(code, 0, err)                   # a newer copy is accepted with --modified

    def test_same_id_as_pushed_is_accepted(self):
        self.snapshot()
        (self.pd / ".pushed.log").write_text("2026-11-29T10:00:00Z projects/demo/SERIES.md FAKE-EP-0001\n")
        code, out, err = self.save("--id", "FAKE-EP-0001", "--to", "SERIES.md")
        self.assertEqual(code, 0, err)

    def test_bad_modified(self):
        self.snapshot()
        code, out, err = self.save("--id", "FAKE-EP-0001", "--to", "SERIES.md", "--modified", "yesterday")
        self.assertEqual(code, 2)
        self.assertIn("--modified 'yesterday'", err)

    def test_pushed_log_helper(self):
        (self.pd / ".pushed.log").write_text("t1 projects/demo/a.md ID1\nt2 projects/demo/a.md ID2\nbad\n")
        self.assertEqual(ds.pushed_log(str(self.pd)), {"projects/demo/a.md": ("t2", "ID2")})


class TestHandoff(TmpDirCase, unittest.TestCase):
    def test_template_sections(self):
        text = (REPO / "templates" / "episode" / "HANDOFF.md").read_text(encoding="utf-8")
        heads = [l for l in text.splitlines() if l.startswith("## ")]
        self.assertEqual([h.split(".")[0] for h in heads], [f"## {i}" for i in range(8)])
        for word in ("Trạng thái máy", "Quyết định của chủ lab", "Việc dở", "Việc tay của chủ lab", "Quyết định chờ",
                     "Issue liên quan", "Repo và Drive", "--state", "review.py up", "gpu_run.py status"):
            self.assertIn(word, text)

    def test_status_names_the_handoff(self):
        ep = self.tmp / "ep01-test-ep"
        shutil.copytree(EPISODE_FIX, ep)
        code, out, err = run_main(status.main, [str(ep), "--json"])
        self.assertIsNone(json.loads(out)["handoff"])
        (ep / "HANDOFF.md").write_text("# HANDOFF – tập thử, phiên 2026-11-30\n\n## 0. Trạng thái máy\n",
                                       encoding="utf-8")
        code, out, err = run_main(status.main, [str(ep), "--json"])
        self.assertEqual(json.loads(out)["handoff"], {"file": "HANDOFF.md",
                                                      "heading": "HANDOFF – tập thử, phiên 2026-11-30"})
        code, out, err = run_main(status.main, [str(ep)])
        self.assertIn("  HANDOFF  HANDOFF.md (HANDOFF – tập thử, phiên 2026-11-30) – read it before anything else", out)
        self.assertLess(out.index("NEXT"), out.index("HANDOFF  HANDOFF.md"))


if __name__ == "__main__":
    unittest.main()
