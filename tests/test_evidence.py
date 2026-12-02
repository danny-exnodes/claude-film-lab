"""tools/evidence.py (#240): one evidence.json for a shot folder and for an asset folder, from the files the lab's
tools write (shapes copied from real outputs, values invented). No GPU, no Blender, no network."""
import contextlib, io, json, unittest

from helpers import REPO, TOOLS, TmpDirCase, load

ev = load("evidence.py", "film_evidence")

RENDER = {"tool": "tools/blender/scene.py", "spec": "D:\\lab\\shots3d\\s03.json", "spec_sha256": "ab" * 32,
          "blender": "5.3.0", "engine": "CYCLES", "device": "OPTIX: Fake GPU", "look": "ink", "size": [1920, 1080],
          "fps": 24, "frame_count": 48, "frames": [1, 48], "preview": False, "samples": 64, "seed": 0,
          "passes": ["depth", "mask"], "seconds_per_frame": [2.0, 4.0, 3.0], "mean_seconds_per_frame": 3.0,
          "total_seconds": 144.0, "mp4": {"file": "beauty.mp4", "encoder": "ffmpeg", "decoded_frames": 48},
          "checks": {"rotation": [], "rotation_jumps_allowed": False}, "preset": "cycles-fast"}
JOURNAL = [{"tool": "tools/blender/blender.py render", "spec": "D:\\lab\\shots3d\\s03.json", "engine": "cycles",
            "frames": [1, 48], "size": [1920, 1080], "fps": 24, "started": "2026-12-01T18:31:28", "journal": 1}] + \
          [{"frame": n, "t": 1796124695.5 + n} for n in range(1, 41)]
FLICKER = {"tex": 3.3164, "smooth": 0.0391, "ratio": 11.0547, "p95": 7.751, "textured_share": 0.3609, "pairs": 47,
           "src": "D:\\lab\\out\\s03\\beauty", "start": 0, "tool": "tools/blender/blender.py flicker"}
COMPARE = {"reference": "sf02.png", "numbers": {"luma": 82.0, "contrast": 40.1, "saturation": 21.0},
           "limits": {"luma": 12.0, "contrast": 10.0, "saturation": 8.0, "palette": 30.0}, "tol": 1.0, "board": None,
           "frames": [{"frame": "beauty/0001.png", "numbers": {"luma": 55.0, "palette": 12.0},
                       "diff": {"luma": -27.0, "contrast": 1.0, "saturation": 2.0, "palette": 12.0}, "drift": ["luma"]},
                      {"frame": "beauty/0024.png", "numbers": {"luma": 80.0, "palette": 4.0},
                       "diff": {"luma": -2.0, "contrast": 0.5, "saturation": 0.1, "palette": 4.0}, "drift": []}]}
LODCHECK = {"tool": "tools/blender/blender.py lod-check",
            "results": [{"pairs": 2, "swaps": 22, "random_id_changed": 98500, "missing": 0, "lod_mode": "camera"}]}
MESHCHECK = {"tool": "tools/blender/blender.py mesh-check", "glb": "D:\\lab\\c_raw_v01.glb", "glb_sha256": "cd" * 32,
             "glb_info": {"primitives": 1, "materials": 1, "textures": 2},
             "stats": {"verts": 83660, "tris": 189518, "non_manifold_edges": 98324, "watertight": False, "islands": 2,
                       "dims": [0.28, 0.72, 0.99]},
             "view": "front", "concept": "D:\\lab\\concept.png",
             "silhouette": {"iou": 0.8915, "iou_mirrored": 0.8808, "mirrored": False, "aspect_drift": 0.0008},
             "warnings": ["not watertight: 67749 boundary edge(s)"]}
MOTION = {"tool": "tools/blender/blender.py motion-check", "version": 1, "src": "D:\\lab\\c_rig_v01.blend",
          "src_sha256": "ef" * 32, "collection": "Creature", "blender": "5.3.0",
          "thresholds": {"slide_mm": 5.0, "rot_step_deg": 90.0},
          "actions": {"walk": {"fps": 24, "frames": [1, 48], "bones": {}, "warnings": [], "ok": False,
                               "metrics": {"slide_mm": {"value": 41.2, "limit": 5.0, "ok": False},
                                           "rot_step_deg": {"value": 3.0, "limit": 90.0, "ok": True}}}},
          "ok": False}
SIDECAR = {"version": 1, "source": "glb", "space": "gltf",
           "totals": {"meshes": 1, "verts": 100, "tris": 180, "rendered_tris": 180, "boundary_edges": 0,
                      "watertight": True, "has_uv": True},
           "meshes": [{"name": "body"}], "segments": {}, "bbox": [[0, 0, 0], [1, 1, 1]], "stray": None, "actions": ["walk"],
           "warnings": []}
GEN = {"tool": "tools/comfy/comfy.py", "workflow": "pixal3d-mv", "model": "comfy:pixal3d-mv", "seed": 7, "steps": 20,
       "req": "0d7e", "input": {"path": "D:/lab/concept.png", "sha256": "12" * 32, "background": {"white": True, "border": 0.99}},
       "plate": {"status": "WARN", "reasons": ["hazy (dark channel 1.00 > 0.25)"], "metrics": {"dark_channel": 1.0}},
       "mesh": {"verts": 234818, "tris": 189518}, "gpu_seconds": 52.9, "wall_seconds": 54.7,
       "created": "2026-12-01T15:02:10Z", "graph": {"1": {"class_type": "X", "inputs": {"prompt": "secret prompt text"}}}}
LEDGER_HEAD = "ts,kind,model,size,seconds,count,status,out,task_id,usage,agent,note\n"


def put(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(doc, list):
        path.write_text("".join(json.dumps(x) + "\n" for x in doc), encoding="utf-8")
    elif isinstance(doc, str):
        path.write_text(doc, encoding="utf-8", newline="")
    else:
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


def kinds(doc, status="found"):
    return [e["kind"] for e in doc["evidence"] if e["status"] == status]


def one(doc, kind):
    got = [e for e in doc["evidence"] if e["kind"] == kind]
    assert len(got) == 1, (kind, [e["kind"] for e in doc["evidence"]])
    return got[0]


class Base(TmpDirCase, unittest.TestCase):
    def shot(self):
        s = self.tmp / "out" / "demo" / "ep01" / "renders3d" / "s03"
        put(s / "render.json", RENDER)
        put(s / "journal.jsonl", JOURNAL)
        put(s / "qa" / "flicker_v01.json", FLICKER)
        put(s / "qa" / "styleframes_compare_v01.json", COMPARE)
        put(s / "qa" / "lodcheck.json", LODCHECK)
        put(s / "notes.json", {"hello": "not a measurement"})
        put(s / "broken.json", "{not json")
        led = LEDGER_HEAD + (
            f"2026-12-01T10:00:00Z,render,blender:cycles,1920x1080,144,48,ok,{s / 'beauty.mp4'},,,film-3d-artist,\n"
            "2026-12-01T11:00:00Z,image,comfy:qwen-edit,1344x768,,1,ok,D:/elsewhere/other.png,,,film-3d-artist,\n")
        put(self.tmp / "out" / "demo" / "ep01" / "ledger.csv", led)
        return s

    def asset(self):
        a = self.tmp / "out" / "demo" / "characters" / "con-thu" / "model"
        put(a / "eval" / "c_raw_v01.meshcheck_front.json", MESHCHECK)
        put(a / "raw" / "c_raw_v01.glb.json", GEN)
        (a / "c_v01.glb").write_bytes(b"glTF")
        return a


class ShotTest(Base):
    def test_a_shot_folder(self):
        s = self.shot()
        doc = ev.gather(str(s))
        self.assertEqual((doc["schema"], doc["version"], doc["tool"]), ("film-lab/evidence", 1, "tools/evidence.py"))
        self.assertEqual(doc["subject"]["kind"], "shot")
        self.assertEqual(sorted(kinds(doc)), ["flicker", "ledger", "lod-check", "render", "render-journal",
                                              "styleframes-compare"])
        self.assertEqual(doc["summary"]["missing"], [])
        r = one(doc, "render")
        self.assertEqual((r["tool"], r["source"], r["time_source"]), ("tools/blender/scene.py", "render.json", "mtime"))
        self.assertEqual(len(r["source_sha256"]), 64)
        self.assertEqual(r["numbers"]["device"], "OPTIX: Fake GPU")
        self.assertEqual(r["numbers"]["mp4"]["decoded_frames"], 48)
        self.assertEqual(r["numbers"]["seconds_per_frame"], {"n": 3, "min": 2.0, "max": 4.0, "mean": 3.0})
        self.assertEqual(r["refs"]["spec_sha256"], "ab" * 32)
        j = one(doc, "render-journal")
        self.assertEqual((j["numbers"]["frames_planned"], j["numbers"]["frames_written"]), (48, 40))
        self.assertEqual((j["time"], j["time_source"]), ("2026-12-01T18:31:28", "content"))
        self.assertEqual(one(doc, "flicker")["numbers"]["tex"], 3.3164)
        c = one(doc, "styleframes-compare")
        self.assertEqual(c["tool"], "tools/styleframes.py compare")
        self.assertEqual(c["verdict"], {"drift_frames": 1})
        self.assertEqual(c["numbers"]["frames"][0]["diff"]["luma"], -27.0)
        self.assertEqual(one(doc, "lod-check")["numbers"]["results"][0]["swaps"], 22)

    def test_ledger_rows_are_only_those_of_the_folder(self):
        doc = ev.gather(str(self.shot()))
        led = one(doc, "ledger")
        self.assertEqual(led["numbers"]["rows"], 1)
        self.assertEqual(led["numbers"]["by_model_status"], {"blender:cycles:ok": 1})
        self.assertEqual(led["numbers"]["lines"][0]["out"], "beauty.mp4")
        self.assertEqual((led["time"], led["time_source"]), ("2026-12-01T10:00:00Z", "content"))

    def test_other_files_are_counted_never_guessed(self):
        doc = ev.gather(str(self.shot()))
        self.assertEqual(doc["unrecognised"], {"count": 1, "files": ["notes.json"]})
        self.assertEqual([s["source"] for s in doc["skipped"]], ["broken.json"])

    def test_missing_inputs_are_recorded_as_missing(self):
        s = self.tmp / "renders3d" / "s07"
        put(s / "render.json", RENDER)
        doc = ev.gather(str(s))
        self.assertEqual(doc["summary"]["missing"], ["flicker", "styleframes-compare", "ledger"])
        for e in doc["evidence"]:
            if e["status"] == "missing":
                self.assertNotIn("numbers", e)
                self.assertNotIn("source", e)
                self.assertTrue(e["how"] and e["what"])

    def test_also_reads_measurements_kept_elsewhere(self):
        s = self.tmp / "renders3d" / "s07"
        put(s / "render.json", RENDER)
        other = put(self.tmp / "review" / "compare.json", COMPARE)
        doc = ev.gather(str(s), also=[str(other)])
        self.assertNotIn("styleframes-compare", doc["summary"]["missing"])
        self.assertTrue(one(doc, "styleframes-compare")["source"].endswith("review/compare.json"))


class AssetTest(Base):
    def test_an_asset_folder(self):
        doc = ev.gather(str(self.asset()))
        self.assertEqual(doc["subject"]["kind"], "asset")
        self.assertEqual(sorted(kinds(doc)), ["generation", "mesh-check"])
        self.assertEqual(doc["summary"]["missing"], ["mesh-sidecar", "motion-check", "ledger"])
        m = one(doc, "mesh-check")
        self.assertEqual(m["numbers"]["silhouette"]["iou"], 0.8915)
        self.assertEqual(m["numbers"]["stats"]["islands"], 2)
        self.assertEqual(m["verdict"]["warnings"], ["not watertight: 67749 boundary edge(s)"])
        self.assertEqual(m["refs"]["concept"], "D:\\lab\\concept.png")
        g = one(doc, "generation")
        self.assertEqual((g["time"], g["time_source"]), ("2026-12-01T15:02:10Z", "content"))
        self.assertEqual(g["verdict"]["plate"]["status"], "WARN")
        self.assertEqual(g["numbers"]["gpu_seconds"], 52.9)
        self.assertNotIn("secret prompt text", json.dumps(doc))       # the graph (prompts) is not copied

    def test_motion_and_sidecar(self):
        a = self.asset()
        put(a / "motion" / "motion_check.json", MOTION)
        put(a / "c_v01_mesh.json", SIDECAR)
        doc = ev.gather(str(a))
        self.assertEqual(doc["summary"]["missing"], ["ledger"])
        mo = one(doc, "motion-check")
        self.assertEqual(mo["verdict"], {"ok": False})
        self.assertEqual(mo["numbers"]["actions"]["walk"]["metrics"]["slide_mm"], {"value": 41.2, "limit": 5.0, "ok": False})
        sc = one(doc, "mesh-sidecar")
        self.assertEqual(sc["tool"], "tools/blender/web_glb.py report")
        self.assertTrue(sc["numbers"]["totals"]["watertight"])

    def test_kind_can_be_forced(self):
        doc = ev.gather(str(self.asset()), kind="shot")
        self.assertEqual(doc["expected"], list(ev.EXPECTED["shot"]))


class PrincipleTest(Base):
    def test_no_score_anywhere(self):
        """Spec 7.1: measured numbers and file references only; no overall score, no opinion field."""
        for doc in (ev.gather(str(self.shot())), ev.gather(str(self.asset()))):
            def walk(o):
                if isinstance(o, dict):
                    for k, v in o.items():
                        self.assertNotRegex(str(k).lower(), r"score|rating|grade|opinion|quality")
                        walk(v)
                elif isinstance(o, list):
                    for v in o:
                        walk(v)
            walk(doc)
            self.assertEqual(set(doc), {"schema", "version", "tool", "created", "subject", "expected", "summary",
                                        "evidence", "unrecognised", "skipped"})

    def test_every_found_entry_names_source_tool_and_time(self):
        doc = ev.gather(str(self.shot()))
        ids = [e["id"] for e in doc["evidence"]]
        self.assertEqual(ids, [f"E{i:03d}" for i in range(1, len(ids) + 1)])
        for e in doc["evidence"]:
            if e["status"] == "found":
                for k in ("tool", "source", "source_sha256", "time", "time_source", "numbers"):
                    self.assertTrue(e.get(k), (e["kind"], k))
                self.assertIn(e["time_source"], ("content", "mtime"))

    def test_an_evidence_file_is_not_read_as_evidence(self):
        s = self.shot()
        doc = ev.gather(str(s))
        put(s / "evidence.json", doc)
        again = ev.gather(str(s))
        self.assertEqual(kinds(again), kinds(doc))
        self.assertEqual(again["unrecognised"]["count"], doc["unrecognised"]["count"])

    def test_the_tool_imports_nothing_heavy(self):
        src = (TOOLS / "evidence.py").read_text(encoding="utf-8")
        for word in ("import bpy", "import torch", "import numpy", "subprocess", "urllib", "socket", "gpu_run"):
            self.assertNotIn(word, src)

    def test_kinds_are_documented(self):
        text = (REPO / "docs" / "CONVENTIONS.md").read_text(encoding="utf-8")
        self.assertIn("film-lab/evidence", text)
        for k in ev.KINDS:
            self.assertIn(f"`{k}`", text, k)


class CliTest(Base):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ev.main([str(x) for x in argv])
        return rc, out.getvalue(), err.getvalue()

    def test_out_is_written_once_and_never_overwritten(self):
        s = self.shot()
        target = s / "evidence.json"
        rc, out, _ = self.run_cli(s, "--out", target)
        self.assertEqual(rc, 0)
        self.assertIn("missing: none", out)
        doc = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(doc["subject"]["name"], "s03")
        rc, _, err = self.run_cli(s, "--out", target)
        self.assertEqual(rc, 2)
        self.assertIn("exists", err)

    def test_prints_without_out_and_strict_fails_on_missing(self):
        a = self.asset()
        rc, out, _ = self.run_cli(a)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["subject"]["kind"], "asset")
        self.assertEqual(self.run_cli(a, "--strict")[0], 1)

    def test_refusals(self):
        self.assertEqual(self.run_cli(self.tmp / "nope")[0], 2)
        self.assertEqual(self.run_cli(self.asset(), "--ledger", self.tmp / "no.csv")[0], 2)
        self.assertEqual(self.run_cli(self.asset(), "--also", self.tmp / "no.json")[0], 2)


if __name__ == "__main__":
    unittest.main()
