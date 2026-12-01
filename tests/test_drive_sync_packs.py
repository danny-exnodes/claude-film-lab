"""Working-folder packs (#85): tools/packs.py, drive_sync.py pack / unpack / plan with packs, .drivesyncignore,
bundle.py --asset. Temp trees only, synthetic names; the tree has the shape of a long local 3D session (a 3D team's
scripts, hundreds of character work files, 102 narration takes, demo folders)."""
import hashlib, json, os, shutil, unittest, zipfile

from helpers import REPO, TmpDirCase, load, run_main

ds = load("drive_sync.py", "film_drive_sync_packs")
packs = load("packs.py", "film_packs")
bundle = load("bundle.py", "film_bundle_asset")

EP, EID = "q01-t03-nui-mau", "q01t03"
PROJECT_MD = f"""---
project: demo
drive:
  name: Demo
  root: ROOT-ID
  folders:
    00_QuanLy: F-QL
    02_KinhThu: F-KT
    02_KinhThu/NhanVat: F-NV
    02_KinhThu/NhanVat/ky-lan: F-NV-1
    02_KinhThu/NhanVat/ky-lan/_packs: F-NV-1-P
    02_KinhThu/NhanVat/chim-lua: F-NV-2
    02_KinhThu/NhanVat/chim-lua/_packs: F-NV-2-P
    03_KichBan: F-KB
    03_KichBan/{EP}: F-KB-E
    03_KichBan/{EP}/_packs: F-KB-E-P
    04_SanXuat: F-SX
    04_SanXuat/{EP}: F-SX-E
    04_SanXuat/{EP}/_ChuaDuyet: F-SX-E-CD
    04_SanXuat/{EP}/_ChuaDuyet/_packs: F-SX-E-CD-P
    99_LuuTru: F-LT
    99_LuuTru/_packs: F-LT-P
---
"""
ASSETS_MD = """# Model 3D

| id | Nguồn | Tác giả | Giấy phép | Ghi chú |
|---|---|---|---|---|
| ky-lan | **DUYỆT 2026-11-26: v3.1** `out/demo/characters/ky-lan/ky-lan_v3_1.blend` (collection `KyLan`; LOD `ky-lan_v3_1_lod.blend`; actions walk, idle) · trước đó v3 2026-11-25: `out/demo/characters/ky-lan/ky-lan_v3.blend` | lab | theo repo | cao 2 m |
| chim-lua | ~~DUYỆT hình v4.2 2026-11-27~~ RÚT LẠI 2026-11-27 (người dùng: "chưa đạt"): `out/demo/characters/chim-lua/chim-lua_v4_2.blend` | lab | theo repo | |
| ran-nuoc | **DUYỆT giữ v1 2026-11-27**: `out/demo/characters/ran-nuoc/ran-nuoc_v1.blend#RanNuoc` (+ `ran-nuoc_v1_lod1.blend`) | lab | theo repo | |
"""


def write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    (p.write_bytes if isinstance(data, bytes) else p.write_text)(data)
    return p


class PackCase(TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.pd, self.out = self.tmp / "projects" / "demo", self.tmp / "out" / "demo"
        for rel, text in {"PROJECT.md": PROJECT_MD, "SERIES.md": "# s\n", f"{EP}/EPISODE.md": "---\nstage: 3\n---\n",
                          f"{EP}/ASSETS.md": ASSETS_MD, f"{EP}/HANDOFF.md": "# h\n", f"{EP}/budget.yaml": "images: 1\n",
                          f"{EP}/shots.csv": "shot\n", f"{EP}/script.md": "x\n",
                          "characters/ky-lan/CHARACTER.md": "# c\n", "characters/chim-lua/CHARACTER.md": "# c\n"}.items():
            write(self.pd / rel, text)
        for i in range(167):
            write(self.pd / EP / "film3d-blender" / f"team-{i % 4}" / f"step_{i:03d}.py", f"print({i})\n")
        write(self.pd / EP / "film3d-blender" / "__pycache__" / "a.pyc", b"x")
        write(self.pd / EP / "film3d-blender" / "run.log", "log\n")
        for d in ("demo-a", "demo-b"):
            for i in range(20):
                write(self.pd / d / f"f{i}.txt", f"{d}{i}\n")
        ky = self.out / "characters" / "ky-lan"
        for i in range(300):
            write(ky / "wip" / f"w{i:03d}.png", b"png%d" % i)
        for name in ("ky-lan_v3.blend", "ky-lan_v3_1.blend", "ky-lan_v3_1_lod.blend"):
            write(ky / name, name.encode() * 20)
        for i in range(30):
            write(ky / f"bake_{i:02d}.npz", b"npz%d" % i)
        write(ky / "ky-lan_v3_1.blend1", b"backup")
        write(ky / "sculpt.log", "log\n")
        for i in range(139):
            write(self.out / "characters" / "chim-lua" / f"c{i:03d}.png", b"c%d" % i)
        for i in range(102):
            write(self.out / EID / "vo" / f"{EID}_vo_{i:03d}_v01.wav", b"wav%d" % i)
        write(self.out / EID / "ledger.csv", "ts,kind\n")
        self.cwd = os.getcwd()
        os.chdir(self.tmp)

    def tearDown(self):
        os.chdir(self.cwd)
        super().tearDown()

    def ds(self, *argv):
        return run_main(ds.main, list(argv))

    def plan(self, *extra):
        code, out, err = self.ds("plan", "projects/demo", "--json", "--now", "20261130-1200", *extra)
        self.assertIn(code, (0, 1), err)
        return code, json.loads(out)

    def pack(self, *dirs, drive=None, code=0):
        argv = ["pack", "projects/demo"] + [x for d in dirs for x in ("--dir", d)]
        if drive:
            argv += ["--drive-folder", drive]
        c, out, err = self.ds(*argv)
        self.assertEqual(c, code, out + err)
        return out, err

    def pack_all(self):
        self.pack(f"{EP}/film3d-blender")
        self.pack("out/demo/characters/ky-lan", "out/demo/characters/chim-lua", f"out/demo/{EID}/vo")
        self.pack("demo-a", "demo-b", drive="99_LuuTru/_packs")


class TestIgnore(unittest.TestCase):
    def rules(self, text=""):
        return packs.parse_ignore("\n".join(packs.DEFAULT_IGNORE)) + packs.parse_ignore(text)

    def test_patterns(self):
        r = self.rules("wip/\n*.npz\n!keep.npz\nep01-x/film3d-blender/*.tmpdata\n**/renders_tmp/\n# comment\n\n")
        yes = ("a/b.blend1", "x/__pycache__/m.pyc", "characters/huy/wip/a.png", "q.npz", "deep/a/b.npz",
               "ep01-x/film3d-blender/z.tmpdata", "a/renders_tmp/f.png", "renders_tmp/f.png", "x/run.log",
               "a/.work/k.png", "x.blend3")
        no = ("keep.npz", "deep/keep.npz", "wip.png", "characters/huy/huy.blend", "other/film3d-blender/z.tmpdata",
              "a/renders_tmp.png", packs.IGNORE_FILE)
        for p in yes:
            self.assertTrue(packs.ignored_by(p, r), p)
        for p in no:
            self.assertFalse(packs.ignored_by(p, r), p)

    def test_names_and_folders(self):
        self.assertEqual(packs.pack_name("projects/demo/ep01-x/film3d-blender"), "ep01-x__film3d-blender.zip")
        self.assertEqual(packs.pack_name("out/demo/characters/huy"), "out__characters__huy.zip")
        f = lambda k: packs.default_drive_folder(k, lambda eid: {"q01t03": EP}.get(eid))
        self.assertEqual(f(f"projects/demo/{EP}/film3d-blender"), f"03_KichBan/{EP}/_packs")
        self.assertEqual(f("out/demo/characters/huy"), "02_KinhThu/NhanVat/huy/_packs")
        self.assertEqual(f("projects/demo/locations/dan-te/recipes"), "02_KinhThu/BoiCanh/dan-te/_packs")
        self.assertEqual(f("out/demo/q01t03/vo"), f"04_SanXuat/{EP}/_ChuaDuyet/_packs")
        self.assertEqual(f("out/demo/q01t03/renders3d"), f"04_SanXuat/{EP}/assets")
        self.assertIsNone(f("projects/demo/demo-a"))
        self.assertIsNone(f("out/demo/q02t01/vo"))

    def test_safe_member_key(self):
        ok = packs.safe_member_key
        self.assertTrue(ok("out/demo/a/b.png", "demo"))
        for bad in ("out/demo/../x", "/etc/passwd", "projects/other/a", "C:/x/y", "out\\demo\\x", "projects/demo/./a"):
            self.assertFalse(ok(bad, "demo"), bad)


class TestPackAndPlan(PackCase):
    def test_q1t3_sized_tree_fits_in_20_uploads(self):
        code, before = self.plan("--include-out", "out/demo")
        self.assertGreater(len(before["actions"]), 700)
        self.assertEqual(code, 1)
        self.pack_all()
        code, plan = self.plan("--include-out", "out/demo")
        locals_ = [a["local"] for a in plan["actions"]]
        self.assertLessEqual(len(locals_), 20, locals_)       # done-when of #85
        self.assertEqual(plan["unmapped"], [])
        self.assertEqual(plan["create_folders"], [])
        self.assertEqual(code, 0)
        zips = [a for a in plan["actions"] if a["local"].startswith("out/demo/_packs/")]
        self.assertEqual(len(zips), 6)
        film = next(a for a in zips if a["local"].endswith(f"{EP}__film3d-blender.zip"))
        self.assertEqual(film["folder"]["path"], f"03_KichBan/{EP}/_packs")
        self.assertEqual(film["pack"]["files"], 167)                    # __pycache__ and run.log left out
        self.assertEqual(film["create_file"]["contentMimeType"], "application/zip")
        self.assertGreater(plan["counts"]["packed"], 700)
        self.assertTrue(plan["unsaved_media"]["files"])                # vo pack not pushed yet
        vo = next(a for a in zips if a["local"].endswith("out__q01t03__vo.zip"))
        self.assertEqual(vo["folder"]["path"], f"04_SanXuat/{EP}/_ChuaDuyet/_packs")
        code, out, err = self.ds("record", "projects/demo", "--uploaded", vo["local"], "--id", "NEW-VO",
                                 "--sha256", vo["sha256"])
        self.assertEqual(code, 0, err)
        code, plan = self.plan("--include-out", "out/demo")
        self.assertEqual(plan["unsaved_media"]["files"], [])           # no UNSAVED MEDIA after the vo pack upload
        code, text, err = self.ds("plan", "projects/demo", "--include-out", "out/demo")
        self.assertNotIn("UNSAVED MEDIA", text)
        self.assertIn("pack: 167 file(s) of projects/demo/" + EP + "/film3d-blender", text)

    def test_deterministic_zip_and_manifest(self):
        out, _ = self.pack(f"{EP}/film3d-blender")
        z = self.out / "_packs" / f"{EP}__film3d-blender.zip"
        first = hashlib.sha256(z.read_bytes()).hexdigest()
        self.assertIn(f"drive    sha256:{first}:", out)
        self.pack(f"{EP}/film3d-blender")
        self.assertEqual(hashlib.sha256(z.read_bytes()).hexdigest(), first)
        with zipfile.ZipFile(z) as zz:
            names = zz.namelist()
            self.assertEqual(names[0], packs.MANIFEST)
            self.assertEqual(names[1:], sorted(names[1:]))
            man = json.loads(zz.read(packs.MANIFEST))
            self.assertTrue(all(i.date_time == (1980, 1, 1, 0, 0, 0) for i in zz.infolist()))
        self.assertEqual(man["kind"], "dir")
        self.assertEqual(man["source"], f"projects/demo/{EP}/film3d-blender")
        self.assertEqual(man["ignored"], 1)             # run.log (walk never enters __pycache__/)
        f0 = man["files"][0]
        self.assertEqual(set(f0), {"path", "src", "size", "sha256"})
        self.assertTrue(f0["src"].startswith(f"projects/demo/{EP}/film3d-blender/"))
        write(self.pd / EP / "film3d-blender" / "team-0" / "step_000.py", "changed\n")
        self.pack(f"{EP}/film3d-blender")
        self.assertNotEqual(hashlib.sha256(z.read_bytes()).hexdigest(), first)

    def test_stale_pack(self):
        self.pack(f"{EP}/film3d-blender")
        code, plan = self.plan()
        self.assertEqual(plan["stale_packs"], [])
        write(self.pd / EP / "film3d-blender" / "team-0" / "step_000.py", "changed\n")
        write(self.pd / EP / "film3d-blender" / "team-9" / "new.py", "new\n")
        write(self.pd / EP / "film3d-blender" / "team-9" / "x.blend1", b"ignored")
        code, plan = self.plan()
        self.assertEqual(code, 1)
        row = plan["packs"][0]
        self.assertEqual(row["stale"], [f"projects/demo/{EP}/film3d-blender/team-0/step_000.py"])
        self.assertEqual(row["new"], [f"projects/demo/{EP}/film3d-blender/team-9/new.py"])
        code, text, err = self.ds("plan", "projects/demo")
        self.assertIn(f"!!! STALE PACK out/demo/_packs/{EP}__film3d-blender.zip: 1 changed, 1 new file(s) – run "
                      f"python3 tools/drive_sync.py pack projects/demo --dir {EP}/film3d-blender again", text)
        code, plan = self.plan("--state")                # --state hides packs and never blocks on them
        self.assertEqual(code, 0)
        self.assertFalse(any(a["local"].endswith(".zip") for a in plan["actions"]))
        self.pack(f"{EP}/film3d-blender")
        code, plan = self.plan()
        self.assertEqual(plan["stale_packs"], [])

    def test_out_packs_need_include_out(self):
        self.pack("out/demo/characters/chim-lua")
        code, plan = self.plan()
        self.assertFalse(any(a["local"].endswith(".zip") for a in plan["actions"]))
        code, plan = self.plan("--include-out", "out/demo")
        self.assertTrue(any(a["local"].endswith("out__characters__chim-lua.zip") for a in plan["actions"]))

    def test_refusals(self):
        out, err = self.pack(EP, code=2)
        self.assertIn("holds state/core files", err)
        out, err = self.pack("demo-a", code=2)
        self.assertIn("no default Drive folder", err)
        self.assertIn("--drive-folder", err)
        out, err = self.pack(".", code=2)
        self.assertIn("whole working copy", err)
        os.makedirs(self.tmp / "elsewhere")
        out, err = self.pack(str(self.tmp / "elsewhere"), code=2)
        self.assertIn("not a folder of this project", err)
        self.pack(f"{EP}/film3d-blender")
        out, err = self.pack(f"{EP}/film3d-blender/team-0", code=2)
        self.assertIn("overlaps the pack", err)
        out, err = self.pack("nope", code=2)
        self.assertIn("no such folder", err)

    def test_dry_run_and_json(self):
        c, out, err = self.ds("pack", "projects/demo", "--dir", f"{EP}/film3d-blender", "--dry-run", "--json")
        self.assertEqual(c, 0, err)
        d = json.loads(out)
        self.assertEqual(d["packs"][0]["files"], 167)
        self.assertEqual(d["packs"][0]["folder_id"], "F-KB-E-P")
        self.assertFalse((self.out / "_packs").exists())

    def test_unmapped_suggestion_and_grouping(self):
        code, text, err = self.ds("plan", "projects/demo")
        self.assertIn("UNMAPPED projects/demo/demo-a/ (20 files)", text)
        self.assertIn("suggest: python3 tools/drive_sync.py pack projects/demo --dir demo-a --drive-folder "
                      "99_LuuTru/_packs", text)

    def test_drivesyncignore(self):
        write(self.pd / packs.IGNORE_FILE, "demo-*/\n*.npz\n")
        code, plan = self.plan("--include-out", "out/demo")
        x = next(a for a in plan["actions"] if a["local"] == "projects/demo/.drivesyncignore")
        self.assertEqual(x["folder"]["path"], "00_QuanLy")
        self.assertFalse(any(a["local"].endswith(".npz") or "/demo-a/" in a["local"] for a in plan["actions"]))
        self.assertEqual(plan["unmapped"], [])
        self.assertGreaterEqual(plan["counts"]["ignored_patterns"], 70)
        code, out, err = self.ds("snapshot", "projects/demo")
        self.assertEqual(code, 0, err)
        self.assertIn("projects/demo/.drivesyncignore", (self.pd / ".pulled.sha256").read_text())
        code, out, err = self.ds("record", "projects/demo", "--uploaded", "projects/demo/.drivesyncignore",
                                 "--id", "X1")
        self.assertEqual(code, 0, err)

    def test_template_drivesyncignore(self):
        text = (REPO / "templates" / "project" / packs.IGNORE_FILE).read_text(encoding="utf-8")
        rules = packs.parse_ignore(text)
        self.assertTrue(packs.ignored_by("characters/huy/wip/a.png", rules))
        self.assertTrue(packs.ignored_by("q01t03/renders3d/s01/x.exr", rules))


class TestUnpack(PackCase):
    def test_round_trip_refusal_and_force(self):
        self.pack(f"{EP}/film3d-blender")
        z = self.out / "_packs" / f"{EP}__film3d-blender.zip"
        fresh = self.tmp / "fresh"
        write(fresh / "projects" / "demo" / "PROJECT.md", PROJECT_MD)
        write(fresh / "out" / "demo" / "_packs" / z.name, z.read_bytes())
        os.chdir(fresh)
        code, out, err = self.ds("snapshot", "projects/demo")
        self.assertEqual(code, 0, err)
        code, out, err = self.ds("unpack", "projects/demo", f"out/demo/_packs/{z.name}")
        self.assertEqual(code, 0, err)
        self.assertIn("167 file(s) written", out)
        self.assertIn("marked pulled", out)
        f = fresh / "projects" / "demo" / EP / "film3d-blender" / "team-0" / "step_000.py"
        self.assertEqual(f.read_text(), "print(0)\n")
        snap = (fresh / "projects" / "demo" / ".pulled.sha256").read_text()
        self.assertIn(f"projects/demo/{EP}/film3d-blender/team-0/step_000.py", snap)
        code, plan = self.plan()
        self.assertEqual(plan["actions"], [])           # restored files and the zip count as pulled
        code, out, err = self.ds("unpack", "projects/demo", f"out/demo/_packs/{z.name}")
        self.assertIn("0 file(s) written, 167 identical", out)
        f.write_text("local edit\n")
        code, out, err = self.ds("unpack", "projects/demo", f"out/demo/_packs/{z.name}")
        self.assertEqual(code, 1)
        self.assertIn("differ from the pack", err)
        self.assertEqual(f.read_text(), "local edit\n")
        code, out, err = self.ds("unpack", "projects/demo", f"out/demo/_packs/{z.name}", "--force")
        self.assertEqual(code, 0, err)
        self.assertEqual(f.read_text(), "print(0)\n")

    def test_zip_slip_and_damage(self):
        bad = self.tmp / "bad.zip"
        man = {"version": 1, "kind": "dir", "source": None, "drive_folder": "x",
               "files": [{"path": "a.txt", "src": "projects/demo/../../evil.txt", "size": 1,
                          "sha256": hashlib.sha256(b"x").hexdigest()}]}
        with zipfile.ZipFile(bad, "w") as zz:
            zz.writestr(packs.MANIFEST, json.dumps(man))
            zz.writestr("a.txt", b"x")
        code, out, err = self.ds("unpack", "projects/demo", str(bad))
        self.assertEqual(code, 2)
        self.assertIn("would leave", err)
        self.assertFalse((self.tmp / "evil.txt").exists())
        man["files"][0]["src"] = "projects/demo/ok.txt"
        man["files"][0]["sha256"] = "0" * 64
        with zipfile.ZipFile(bad, "w") as zz:
            zz.writestr(packs.MANIFEST, json.dumps(man))
            zz.writestr("a.txt", b"x")
        code, out, err = self.ds("unpack", "projects/demo", str(bad))
        self.assertEqual(code, 2)
        self.assertIn("does not match its sha256", err)
        self.assertFalse((self.pd / "ok.txt").exists())


class TestAssetBundle(PackCase):
    def setUp(self):
        super().setUp()
        tt = self.out / EID / "renders3d" / "turntable-ky-lan"
        write(tt / "still_front.png", b"front")
        write(tt / "render.json", "{}")
        write(tt / "frames" / "0001.png", b"f")
        write(self.out / EID / "renders3d" / "motion-ky-lan_walk" / "clip.mp4", b"mp4")
        write(self.out / EID / "renders3d" / "turntable-ky-lanh" / "still_front.png", b"other asset")
        write(self.pd / "characters" / "ky-lan" / "NOTES.md", "# notes\n")

    def run_bundle(self, *argv):
        return run_main(bundle.main, ["out/demo", *argv])

    def test_approved_model_pack(self):
        code, out, err = self.run_bundle("--asset", "ky-lan")
        self.assertEqual(code, 0, err)
        z = self.out / "_packs" / "asset-ky-lan_v3-1.zip"
        self.assertTrue(z.is_file())
        self.assertIn(f"drive  sha256:{hashlib.sha256(z.read_bytes()).hexdigest()}:", out)
        man = packs.read_manifest(str(z))
        srcs = sorted(f["src"] for f in man["files"])
        self.assertEqual(srcs, sorted([
            "out/demo/characters/ky-lan/ky-lan_v3_1.blend", "out/demo/characters/ky-lan/ky-lan_v3_1_lod.blend",
            f"out/demo/{EID}/renders3d/turntable-ky-lan/still_front.png",
            f"out/demo/{EID}/renders3d/turntable-ky-lan/render.json",
            f"out/demo/{EID}/renders3d/motion-ky-lan_walk/clip.mp4", "projects/demo/characters/ky-lan/NOTES.md"]))
        self.assertEqual(man["kind"], "asset")
        self.assertEqual(man["drive_folder"], "02_KinhThu/NhanVat/ky-lan")
        code, plan = self.plan("--include-out", "out/demo")
        keys = {a["local"] for a in plan["actions"]}
        self.assertIn("out/demo/_packs/asset-ky-lan_v3-1.zip", keys)
        self.assertNotIn("out/demo/characters/ky-lan/ky-lan_v3_1.blend", keys)     # travels in the asset pack
        self.assertIn("out/demo/characters/ky-lan/ky-lan_v3.blend", keys)          # not approved: on its own
        self.assertIn("projects/demo/characters/ky-lan/NOTES.md", keys)            # state files stay single
        write(self.out / "characters" / "ky-lan" / "ky-lan_v3_1.blend", b"edited after approval")
        code, plan = self.plan("--include-out", "out/demo")
        self.assertIn("out/demo/characters/ky-lan/ky-lan_v3_1.blend", {a["local"] for a in plan["actions"]})
        self.assertEqual(plan["stale_packs"], [])                                  # asset packs never block

    def test_bare_name_and_collection_suffix(self):
        for n in ("ran-nuoc_v1.blend", "ran-nuoc_v1_lod1.blend"):
            write(self.out / "characters" / "ran-nuoc" / n, n.encode())
        code, out, err = self.run_bundle("--asset", "ran-nuoc", "--with-wip")
        self.assertEqual(code, 0, err)
        man = packs.read_manifest(str(self.out / "_packs" / "asset-ran-nuoc_v1.zip"))
        self.assertEqual(sorted(f["src"] for f in man["files"]),
                         ["out/demo/characters/ran-nuoc/ran-nuoc_v1.blend",
                          "out/demo/characters/ran-nuoc/ran-nuoc_v1_lod1.blend"])

    def test_refusals(self):
        code, out, err = self.run_bundle("--asset", "chim-lua")
        self.assertEqual(code, 2)
        self.assertIn("chim-lua: no approval line in ASSETS.md", err)
        code, out, err = self.run_bundle("--asset", "ran-nuoc")
        self.assertEqual(code, 2)
        self.assertIn("approved file(s) missing: out/demo/characters/ran-nuoc/ran-nuoc_v1.blend, ran-nuoc_v1_lod1.blend",
                      err)
        code, out, err = self.run_bundle("--asset", "phuong")
        self.assertEqual(code, 2)
        self.assertIn("phuong: no row", err)
        write(self.pd / "ASSETS.md", ASSETS_MD)
        code, out, err = self.run_bundle("--asset", "ky-lan")
        self.assertEqual(code, 2)
        self.assertIn("several rows", err)
        code, out, err = self.run_bundle("--asset", "ky-lan", "--assets-md", str(self.pd / "ASSETS.md"))
        self.assertEqual(code, 0, err)
        code, out, err = run_main(bundle.main, ["out/demo", "--asset", "ky-lan", "--shot", "s01"])
        self.assertEqual(code, 2)                       # argparse: mutually exclusive


if __name__ == "__main__":
    unittest.main()
