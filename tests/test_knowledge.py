"""tools/knowledge.py: the failure DB stays consistent (#241). The real docs/knowledge/failures.jsonl must pass, and
each rule must catch a deliberately broken copy."""
import contextlib, io, json, unittest

from helpers import REPO, TmpDirCase, load

kn = load("knowledge.py", "film_knowledge")
DB = REPO / "docs" / "knowledge" / "failures.jsonl"
README = REPO / "docs" / "knowledge" / "README.md"


def row(**kw):
    r = {"id": "F-001", "date": "2026-12-01", "symptom": "s", "cause": "c", "cause_verified": True, "fix": "f",
         "auto_detectable": False, "check": "none", "check_note": None, "source": "#1", "tags": ["ht"]}
    r.update(kw)
    return r


def errs(*rows):
    return kn.validate([dict(r, _line=i) for i, r in enumerate(rows, 1)], str(REPO))


class RealDbTest(unittest.TestCase):
    def test_the_real_db_passes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = kn.main(["check"])
        self.assertEqual(rc, 0, out.getvalue())

    def test_every_line_has_a_check_and_three_groups_add_up(self):
        rows, load_errs = kn.load(str(DB))
        self.assertEqual(load_errs, [])
        self.assertGreaterEqual(len(rows), 167)
        self.assertTrue(all(isinstance(r["check"], str) and r["check"] for r in rows))
        st = kn.stats(rows)
        self.assertEqual(st["covered"] + st["eye-only"] + st["none"], st["total"])
        self.assertGreater(st["covered"], 0)

    def test_every_eye_only_has_a_reason(self):
        rows, _ = kn.load(str(DB))
        self.assertEqual([r["id"] for r in rows if r["check"] == "eye-only" and not r["check_note"]], [])

    def test_readme_documents_the_field_and_holds_the_table(self):
        text = README.read_text(encoding="utf-8")
        for word in ("`check_note`", "`eye-only`", "`none`", "tools/knowledge.py check"):
            self.assertIn(word, text)
        rows, _ = kn.load(str(DB))
        self.assertEqual(kn.readme_block(text), kn.markdown(kn.stats(rows)))


class RulesTest(unittest.TestCase):
    def test_a_good_row(self):
        self.assertEqual(errs(row()), [])

    def test_duplicate_and_descending_ids(self):
        self.assertTrue(any("already used" in e for e in errs(row(), row())))
        self.assertTrue(any("ascend" in e for e in errs(row(id="F-002"), row(id="F-001"))))
        self.assertTrue(any("F-<NNN>" in e for e in errs(row(id="X-1"))))

    def test_missing_and_unknown_keys(self):
        r = row()
        del r["fix"]
        self.assertTrue(any("missing key(s) fix" in e for e in errs(r)))
        self.assertTrue(any("unknown key(s) score" in e for e in errs(row(score=9))))

    def test_null_check_is_refused(self):
        self.assertTrue(any("null is not allowed" in e for e in errs(row(check=None))))

    def test_eye_only_needs_a_reason_and_is_not_auto_detectable(self):
        self.assertTrue(any("needs the reason" in e for e in errs(row(check="eye-only"))))
        self.assertEqual(errs(row(check="eye-only", check_note="chỉ thấy trên ảnh")), [])
        self.assertTrue(any("auto_detectable true" in e
                            for e in errs(row(check="eye-only", check_note="x", auto_detectable=True))))

    def test_types(self):
        self.assertTrue(any("date" in e for e in errs(row(date="1/12"))))
        self.assertTrue(any("tags" in e for e in errs(row(tags=[]))))
        self.assertTrue(any("cause_verified" in e for e in errs(row(cause_verified="yes"))))
        self.assertEqual(errs(row(date=None)), [])


class RefTest(unittest.TestCase):
    def ok(self, ref):
        self.assertIsNone(kn.check_ref(ref, str(REPO)), ref)

    def bad(self, ref, part):
        self.assertIn(part, kn.check_ref(ref, str(REPO)) or "", ref)

    def test_real_references(self):
        for ref in ("tests/test_knowledge.py", "tests/test_knowledge.py::RefTest",
                    "python tools/blender/blender.py motion-check", "python tools/blender/blender.py lod-check",
                    "python tools/blender/blender.py mesh-check <mesh>.glb --concept <concept>.png",
                    "python3 tools/check_episode.py episode <tập>", "python tools/storage.py preflight",
                    "python tools/compose/grade.py --check", "python tools/gpu_run.py status",
                    "python tools/comfy/comfy.py models --inventory --suggest-clean", "bash tools/doctor.sh"):
            self.ok(ref)

    def test_invented_references(self):
        self.bad("tests/test_no_such_thing.py", "does not exist")
        self.bad("tests/test_knowledge.py::NoSuch" + "Case", "has no")
        self.bad("python tools/no_such_tool.py check", "does not exist")
        self.bad("python tools/blender/blender.py no-such-check", "no subcommand")
        self.bad("python tools/storage.py preflight --no-such-flag", "no flag")
        self.bad("nvidia-smi khi hàng đợi đứng", "not `eye-only`")
        self.bad("blender.py check", "not `eye-only`")

    def test_a_row_with_two_references_one_wrong(self):
        e = errs(row(check="tests/test_knowledge.py ; python tools/storage.py no-such"))
        self.assertEqual(len(e), 1)
        self.assertIn("no-such", e[0])


class CliTest(TmpDirCase, unittest.TestCase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = kn.main(list(argv))
        return rc, out.getvalue()

    def write(self, rows):
        p = self.tmp / "failures.jsonl"
        p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="")
        return p

    def test_check_fails_on_a_broken_copy_and_names_the_line(self):
        p = self.write([row(), row(id="F-002", check="python tools/blender/blender.py imaginary")])
        rc, out = self.run_cli("check", "--file", str(p), "--no-readme")
        self.assertEqual(rc, 1)
        self.assertIn("ERROR line 2 F-002", out)

    def test_bad_json_and_crlf(self):
        p = self.tmp / "failures.jsonl"
        p.write_bytes(json.dumps(row()).encode() + b"\r\n{not json}\n")
        rc, out = self.run_cli("check", "--file", str(p), "--no-readme")
        self.assertEqual(rc, 1)
        self.assertIn("CRLF", out)
        self.assertIn("not JSON", out)

    def test_stale_readme_table_is_an_error_and_write_readme_fixes_it(self):
        p = self.write([row(), row(id="F-002", check="eye-only", check_note="mắt"),
                        row(id="F-003", check="tests/test_knowledge.py", auto_detectable=True)])
        readme = self.tmp / "README.md"
        readme.write_text(f"# x\n\n{kn.MARK_BEGIN}\nold\n{kn.MARK_END}\n\ntail\n", encoding="utf-8", newline="")
        rc, out = self.run_cli("check", "--file", str(p), "--readme", str(readme))
        self.assertEqual(rc, 1)
        self.assertIn("stale", out)
        self.assertEqual(self.run_cli("stats", "--file", str(p), "--readme", str(readme), "--write-readme")[0], 0)
        self.assertEqual(self.run_cli("check", "--file", str(p), "--readme", str(readme))[0], 0)
        text = readme.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# x\n") and text.endswith("\ntail\n"))
        self.assertIn("| Chỉ mắt | `eye-only` + lý do | 1 | 33 % |", text)

    def test_stats_json(self):
        p = self.write([row(auto_detectable=True), row(id="F-002", check="python tools/storage.py preflight")])
        rc, out = self.run_cli("stats", "--file", str(p), "--json")
        st = json.loads(out)
        self.assertEqual((rc, st["covered"], st["none"], st["candidates"]), (0, 1, 1, ["F-001"]))
        self.assertEqual(st["by_check"], {"tools/storage.py preflight": 1})


if __name__ == "__main__":
    unittest.main()
