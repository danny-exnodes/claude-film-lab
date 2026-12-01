"""Locations compared with their style frame before they are presented (#94): the `## Bối cảnh đối chiếu` table of
STYLE-FRAMES.md (check_episode.read_location_checks / location_check_gaps / check_style_frames) and status.py's
'locations vs style frame' line. Synthetic slugs, temp copies of the fixture episode."""
import json, re, shutil, unittest
from pathlib import Path

from helpers import EPISODE_FIX, REPO, TmpDirCase, load, run_main

ce = load("check_episode.py", "film_check_episode_loc")
status = load("status.py", "film_status_loc")

SHOTS = ("shot,from_s,to_s,shot_size,camera,action,layers,code_motion,ai_motion,sound,reuse_of\n"
         "s01,0,8,wide,static,a,E-dan-te;A-ky-lan;FX-mist,,,,\n"
         "s02,8,15,wide,static,b,E-da-troc;A-ky-lan,,,,\n"
         "s03,15,20,wide,static,c,E-ke-son;T,,,,\n"
         "s04,20,25,wide,static,d,E-dan-te,,,,\n")
HEAD = ("# SF\n\n## Khung\n\n| id | Chương | Shot | File | Cách làm | Ghi chú |\n|---|---|---|---|---|---|\n"
        "| sf01 | 1 | s01 | sf01.png | render | |\n\n## Bối cảnh đối chiếu\n\n<!-- | not | a | row | -->\n"
        "| Bối cảnh | Style frame | Bảng so | Kết quả | Lý do (khi DRIFT) | Ngày |\n|---|---|---|---|---|---|\n")


class LocationCase(TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.ep = self.tmp / "ep01-test-ep"
        shutil.copytree(EPISODE_FIX, self.ep)
        (self.ep / "shots.csv").write_text(SHOTS, encoding="utf-8")
        (self.ep / "review" / "styleframes").mkdir(parents=True)
        for n in ("ep01_dan-te_vs-sf_v01.png", "ep01_da-troc_vs-sf_v01.png"):
            (self.ep / "review" / "styleframes" / n).write_bytes(b"png")

    def table(self, *rows, head=HEAD):
        (self.ep / ce.STYLEFRAMES_FILE).write_text(head + "".join(r + "\n" for r in rows), encoding="utf-8")

    def check(self, method="blender", stage=5):
        rep = ce.Report()
        ce.check_location_frames(str(self.ep), {}, method, stage, rep)
        return rep


class TestReadTable(LocationCase):
    def test_rows_and_problems(self):
        self.table("| E-dan-te | sf01 | ep01_dan-te_vs-sf_v01.png | ok | | 2026-11-30 |",
                   "| `da-troc` | sf01 | ep01_da-troc_vs-sf_v01.png | DRIFT | | 2026-11-30 |",
                   "| ke-son | không có sf | ep01_ke-son_vs-sf_v01.png | ok | | |",
                   "| hang | sf01 | - | maybe | | |",
                   "|  |  |  |  |  |  |")
        t = ce.read_location_checks(str(self.ep))
        self.assertEqual([r["slug"] for r in t["rows"]], ["dan-te", "da-troc", "ke-son", "hang"])
        self.assertEqual(t["rows"][1]["result"], "drift")
        probs = t["problems"]
        self.assertEqual(len(probs), 5, probs)
        self.assertIn("row 2 (da-troc): DRIFT without a reason", probs[0])
        self.assertIn("row 3 (ke-son): board 'ep01_ke-son_vs-sf_v01.png' not found in review/styleframes/", probs[1])
        self.assertIn("row 3 (ke-son): built without a style frame: say why in Lý do", probs[2])
        self.assertIn("row 4 (hang): no comparison board", probs[3])
        self.assertIn("row 4 (hang): Kết quả 'maybe' is neither ok nor DRIFT", probs[4])

    def test_missing_file_section_or_columns(self):
        self.assertIsNone(ce.read_location_checks(str(self.ep)))
        (self.ep / ce.STYLEFRAMES_FILE).write_text("# SF\n\n## Khung\n", encoding="utf-8")
        self.assertIsNone(ce.read_location_checks(str(self.ep)))
        self.table("| a | b |", head="## Bối cảnh đối chiếu\n\n| Bối cảnh | Style frame |\n|---|---|\n")
        self.assertIn("column(s) board, result missing", ce.read_location_checks(str(self.ep))["problems"][0])

    def test_template_parses_empty(self):
        shutil.copy(Path(REPO, "templates/episode", ce.STYLEFRAMES_FILE), self.ep / ce.STYLEFRAMES_FILE)
        self.assertEqual(ce.read_location_checks(str(self.ep)), {"rows": [], "problems": []})

    def test_settings_and_gaps(self):
        self.assertEqual(ce.location_settings(str(self.ep)), ["da-troc", "dan-te", "ke-son"])
        self.table("| dan-te | sf01 | ep01_dan-te_vs-sf_v01.png | ok | | |")
        t = ce.read_location_checks(str(self.ep))
        self.assertEqual(ce.location_check_gaps(t, ce.location_settings(str(self.ep))), ["da-troc", "ke-son"])
        self.assertEqual(ce.location_check_gaps(None, ["x"]), ["x"])


class TestRules(LocationCase):
    def test_warn_never_error(self):
        self.table("| dan-te | sf01 | ep01_dan-te_vs-sf_v01.png | ok | | |",
                   "| da-troc | sf01 | ep01_da-troc_vs-sf_v01.png | DRIFT | | |")
        rep = self.check()
        self.assertEqual((rep.errors, rep.warns), (0, 2), rep.lines)
        self.assertIn("DRIFT without a reason", rep.lines[0])
        self.assertIn("location(s) not compared with their style frame: ke-son", rep.lines[1])
        self.table("| dan-te | sf01 | ep01_dan-te_vs-sf_v01.png | ok | | |",
                   "| da-troc | sf01 | ep01_da-troc_vs-sf_v01.png | DRIFT | đá ướt sau mưa, cố ý tối hơn | |",
                   "| ke-son | không có sf | ep01_dan-te_vs-sf_v01.png | ok | không có khung: dựng từ ảnh tham chiếu | |")
        self.assertEqual(self.check().lines, [])

    def test_stage_and_method(self):
        self.table("| dan-te | sf01 | ep01_dan-te_vs-sf_v01.png | ok | | |")
        self.assertEqual(self.check(stage=3).lines, [])                 # locations still being built
        self.assertEqual(self.check(method="code", stage=6).lines, [])  # other methods: rows only
        self.assertEqual(self.check(stage=4).warns, 1)

    def test_older_episode_without_table_is_info(self):
        (self.ep / ce.STYLEFRAMES_FILE).write_text("# SF\n\n## Khung\n", encoding="utf-8")
        rep = self.check(stage=7)
        self.assertEqual((rep.errors, rep.warns), (0, 0), rep.lines)
        self.assertTrue(rep.lines[0].startswith("INFO  STYLE-FRAMES.md: location(s) not compared"), rep.lines)
        self.assertIn("(no ## Bối cảnh đối chiếu table yet)", rep.lines[0])

    def test_hooked_into_check_style_frames(self):
        self.table("| da-troc | sf01 | ep01_da-troc_vs-sf_v01.png | DRIFT | | |")
        rep = ce.Report()
        ce.check_style_frames(str(self.ep), {"method": "layers", "stage": 6, "gates": {}}, rep)
        self.assertTrue(any("DRIFT without a reason" in l for l in rep.lines), rep.lines)


class TestStatusLine(LocationCase):
    def blender(self):
        md = self.ep / "EPISODE.md"
        md.write_text(md.read_text(encoding="utf-8").replace("method: seedance", "method: blender"), encoding="utf-8")

    def test_line_and_json(self):
        self.blender()
        self.table("| dan-te | sf01 | ep01_dan-te_vs-sf_v01.png | ok | | |",
                   "| da-troc | sf01 | ep01_da-troc_vs-sf_v01.png | DRIFT | | |")
        code, out, err = run_main(status.main, [str(self.ep)])
        self.assertIn("  locations vs style frame: 2/3 compared (missing: ke-son) (DRIFT: da-troc) (to fix: da-troc)",
                      out)
        code, out, err = run_main(status.main, [str(self.ep), "--json"])
        loc = json.loads(out)["style_frames"]["locations"]
        self.assertEqual((loc["compared"], loc["settings"], loc["missing"], loc["drift"]), (2, 3, ["ke-son"], ["da-troc"]))
        gate = json.loads(run_main(status.main, [str(self.ep), "--json", "--gate", "G2"])[1])["gate"]
        self.assertFalse(any("location" in r["text"] for r in gate["requirements"]))   # never a gate item

    def test_no_table_yet(self):
        self.blender()
        (self.ep / ce.STYLEFRAMES_FILE).write_text("# SF\n\n## Khung\n", encoding="utf-8")
        code, out, err = run_main(status.main, [str(self.ep)])
        self.assertIn("locations vs style frame: 0/3 compared (missing: da-troc, dan-te, ke-son) – no "
                      "'## Bối cảnh đối chiếu' table in STYLE-FRAMES.md", out)

    def test_seedance_without_table_says_nothing(self):
        code, out, err = run_main(status.main, [str(self.ep), "--json"])
        self.assertIsNone(json.loads(out)["style_frames"]["locations"])


if __name__ == "__main__":
    unittest.main()
