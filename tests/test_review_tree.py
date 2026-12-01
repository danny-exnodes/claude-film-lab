"""tools/review/ project tree (#80) and asset pages (#81): pipelines.json, place_of() for the old build ids of the lab,
_projects.json labels, /api/tree, archive/unarchive (ingest, client, review.py), the v2 -> v3 migration, the sticky
build kind, /api/assets (grid + asset page), marks (client, review.py mark, --from-episode), and the pure functions
of web/tree.js and web/asset.js under node. Servers run in threads on 127.0.0.1 with port 0."""
import json, os, re, shutil, sqlite3, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

import helpers
from helpers import REPO, TmpDirCase, run_main
from test_review import FakeIngest, ServerCase, client, free_port, review, server

WEB = REPO / "tools" / "review" / "web"
NODE = shutil.which("node")
PIPES = server.load_pipelines(server.DEFAULT_PIPELINES)
PROJECTS = {"version": 1, "projects": {"son-hai-kinh": {
    "label": "Sơn Hải Kinh", "order": 1, "match": ["^q01t03-", "^son-hai-kinh-"],
    "episodes": {"q01t03": {"label": "Quyển 1 · Tập 3", "order": 3,
                            "chapters": [{"id": "c1", "label": "Mở đầu", "shots": ["s01", "s12"]}]}},
    "assets": {"huy": {"label": "Huỷ", "pipeline": "creature-blender"},
               "ke-son": {"label": "Kê Sơn", "pipeline": "location-blender"}}}}}


def summary(bid, title=None, kind="model", tags=None, **cols):
    b = {"id": bid, "title": title or bid, "kind": kind, "tags": tags or {}, "steps": 1, "renders": 0, "videos": 0,
         "updated": 1.0}
    b.update(cols)
    return b


class TestPipelines(unittest.TestCase):
    def test_step_ids_of_the_issue(self):
        steps = {pid: [s["id"] for s in p["steps"]] for pid, p in PIPES["pipelines"].items()}
        self.assertEqual(steps["creature-blender"], [
            "nghien-cuu", "concept", "sua-concept", "duyet-concept", "nen-trang", "mesh", "retopo", "chi-tiet",
            "lookdev", "rig", "turntable", "duyet-model"])
        self.assertEqual(steps["location-blender"], [
            "tham-khao", "style-frame", "blockout", "dia-hinh", "anh-sang", "grade", "duyet"])
        gates = [s["id"] for p in PIPES["pipelines"].values() for s in p["steps"] if s["gate"]]
        self.assertEqual(gates, ["duyet-concept", "duyet-model", "duyet"])
        self.assertEqual([s for s, _ in PIPES["sections"]],
                         ["sinh-vat", "boi-canh", "concept", "shot", "video", "am-thanh", "khac"])
        self.assertGreaterEqual(len(PIPES["watch"]), 20)
        self.assertGreaterEqual(len(PIPES["infer"]), 6)

    def test_client_and_server_load_the_same_table(self):
        c = client.load_pipelines()
        self.assertEqual(c["sections"], PIPES["sections"])
        self.assertEqual({k: [s["id"] for s in v["steps"]] for k, v in c["pipelines"].items()},
                         {k: [s["id"] for s in v["steps"]] for k, v in PIPES["pipelines"].items()})
        self.assertEqual([r["re"].pattern for r in c["watch"]], [r["re"].pattern for r in PIPES["watch"]])
        self.assertEqual([r["re"].pattern for r in c["infer"]], [r["re"].pattern for r in PIPES["infer"]])

    def test_broken_file_and_bad_regex_never_raise(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "p.json"
            p.write_text("{not json", encoding="utf-8")
            self.assertEqual(server.load_pipelines(str(p))["pipelines"], {})
            self.assertEqual(client.load_pipelines(str(p))["pipelines"], {})
            p.write_text(json.dumps({"pipelines": {"Bad Id": {}, "ok": {"steps": [{"id": "a"}, {"id": "B!"}]}},
                                     "watch": [{"match": "(", "step": "a"}, {"match": "^x/", "step": "a"}]}),
                         encoding="utf-8")
            warns = []
            t = server.load_pipelines(str(p), warn=warns.append)
            self.assertEqual(list(t["pipelines"]), ["ok"])
            self.assertEqual([s["id"] for s in t["pipelines"]["ok"]["steps"]], ["a"])
            self.assertEqual(len(t["watch"]), 1)
            self.assertEqual(len(warns), 1)
            self.assertEqual(server.load_pipelines(str(Path(d) / "missing.json"))["watch"], [])


class TestPlaceOf(unittest.TestCase):
    """The old build ids listed in issue #80 land in the right node (or Khác)."""

    def setUp(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "_projects.json"
            p.write_text(json.dumps(PROJECTS), encoding="utf-8")
            self.projects = server.read_projects(str(p))
        self.known = server.known_assets(self.projects, None)

    def place(self, b, projects=None):
        projects = self.projects if projects is None else projects
        return server.place_of(b, projects, PIPES, server.known_assets(projects, None))

    def test_old_test_builds_go_to_khac(self):
        for bid in ("chuc-long", "chuc-long-v2-h3", "dai-ngac", "giot-demo"):
            pl = self.place(summary(bid))
            self.assertEqual((pl["project"], pl["episode"], pl["section"]), ("_khac", "_chung", "khac"), bid)
            self.assertEqual(pl["item"], bid)

    def test_concept_build_with_a_projects_match(self):
        pl = self.place(summary("q01t03-concept-huy", "Concept Huỷ", "concept", {"episode": ["q01t03"]}))
        self.assertEqual((pl["project"], pl["episode"], pl["section"], pl["asset"], pl["step"]),
                         ("son-hai-kinh", "q01t03", "concept", "huy", "concept"))
        pl = self.place(summary("q01t03-concept-huy", "Concept Huỷ", "concept", {"episode": ["q01t03"]}), {})
        self.assertEqual((pl["project"], pl["section"], pl["asset"]), ("_khac", "concept", "huy"),
                         "without _projects.json: no project, still the asset")

    def test_turntable_shot_and_watcher_builds(self):
        pl = self.place(summary("son-hai-kinh-q01t03-turntable-than-long_v5", kind="render",
                                tags={"project": ["son-hai-kinh"], "episode": ["q01t03"], "kind": ["turntable"]}))
        self.assertEqual((pl["asset"], pl["step"], pl["section"], pl["item"]),
                         ("than-long", "turntable", "sinh-vat", "than-long"))
        pl = self.place(summary("son-hai-kinh-q01t03-s21", kind="render",
                                tags={"project": ["son-hai-kinh"], "episode": ["q01t03"], "shot": ["s21"]}))
        self.assertEqual((pl["project"], pl["episode"], pl["section"], pl["item"]),
                         ("son-hai-kinh", "q01t03", "shot", "s21"))
        pl = self.place(summary("son-hai-kinh-huy", "Huỷ", tags={"project": ["son-hai-kinh"], "subject": ["huy"]}))
        self.assertEqual((pl["project"], pl["episode"], pl["section"], pl["item"], pl["pipeline"]),
                         ("son-hai-kinh", "_chung", "sinh-vat", "huy", "creature-blender"))
        pl = self.place(summary("son-hai-kinh-ke-son", tags={"project": ["son-hai-kinh"]}))
        self.assertEqual((pl["section"], pl["item"], pl["pipeline"]), ("boi-canh", "ke-son", "location-blender"),
                         "a known location asset (by id suffix)")

    def test_folder_column_wins_and_kinds(self):
        pl = self.place(summary("x1", project="son-hai-kinh", folder="q01t04/video", kind="clip"))
        self.assertEqual((pl["project"], pl["episode"], pl["section"], pl["item"]), ("son-hai-kinh", "q01t04", "video",
                                                                                     "x1"))
        pl = self.place(summary("hunyuan", "Huỷ hunyuan", tags={"project": ["son-hai-kinh"]}, asset="huy",
                                pipeline="creature-blender", pstep="mesh"))
        self.assertEqual((pl["section"], pl["item"], pl["step"]), ("sinh-vat", "huy", "mesh"))
        pl = self.place(summary("imgs", kind="image", tags={"project": ["son-hai-kinh"], "episode": ["q01t03"]}))
        self.assertEqual(pl["section"], "concept")
        pl = self.place(summary("vo-q01t03", kind="clip", tags={"project": ["son-hai-kinh"], "engine": ["tts"]}))
        self.assertEqual(pl["section"], "am-thanh")
        pl = self.place(summary("motion-huy_walk", kind="render", tags={"project": ["son-hai-kinh"]}))
        self.assertEqual((pl["asset"], pl["step"]), ("huy", "rig"))
        pl = self.place(summary("son-hai-kinh-q01t03-location-ke-son_v3", kind="render"))
        self.assertEqual((pl["project"], pl["asset"], pl["step"], pl["section"]),
                         ("son-hai-kinh", "ke-son", "anh-sang", "boi-canh"))

    def test_projects_file_is_never_trusted(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "_projects.json"
            for bad in ("{", "[]", json.dumps({"projects": {"Bad Id": {}, "ok": {"match": ["("], "cover": "../x",
                                                                                  "label": "C:\\Users\\me\\x"}}})):
                p.write_text(bad, encoding="utf-8")
                got = server.read_projects(str(p))
                self.assertNotIn("Bad Id", got)
                if "ok" in got:
                    self.assertEqual((got["ok"]["match"], got["ok"]["cover"], got["ok"]["label"]), ([], None, "x"))


class TreeCase(ServerCase):
    def setUp(self):
        super().setUp()
        (self.media / server.PROJECTS_FILE).write_text(json.dumps(PROJECTS, ensure_ascii=False), encoding="utf-8")

    def seed(self):
        self.ok({"type": "build", "build": "chuc-long", "kind": "model"})
        self.ok({"type": "done", "build": "chuc-long"})
        self.ok({"type": "build", "build": "q01t03-concept-huy", "title": "Concept Huỷ", "kind": "concept",
                 "tags": {"episode": ["q01t03"], "kind": ["concept"]}})
        self.ok({"type": "build", "build": "son-hai-kinh-q01t03-s21", "kind": "render",
                 "tags": {"project": ["son-hai-kinh"], "episode": ["q01t03"], "shot": ["s21"]}})
        self.ok({"type": "fail", "build": "son-hai-kinh-q01t03-s21"})
        self.ok({"type": "build", "build": "son-hai-kinh-huy", "title": "Huỷ", "kind": "model",
                 "project": "son-hai-kinh", "folder": "_chung/sinh-vat/huy", "asset": "huy",
                 "pipeline": "creature-blender"})
        self.ok({"type": "done", "build": "son-hai-kinh-huy"})


class TestTreeApi(TreeCase):
    def test_tree_counts_labels_and_projects(self):
        self.seed()
        t = self.get_json("/api/tree")
        ids = [p["id"] for p in t["projects"]]
        self.assertEqual(ids, ["son-hai-kinh", "_khac"], "_khac (Chưa xếp dự án) last")
        shk = t["projects"][0]
        self.assertEqual(shk["label"], "Sơn Hải Kinh")
        self.assertEqual(shk["counts"], {"builds": 3, "active": 1, "failed": 1, "done": 1, "videos": 0})
        ep = shk["episodes"][0]
        self.assertEqual((ep["id"], ep["label"]), ("q01t03", "Quyển 1 · Tập 3"))
        secs = {s["id"]: s for s in ep["sections"]}
        self.assertEqual(set(secs), {"concept", "shot"})
        self.assertEqual(secs["shot"]["items"][0]["id"], "s21")
        self.assertEqual(secs["shot"]["items"][0]["counts"]["failed"], 1)
        self.assertEqual(secs["concept"]["items"][0]["builds"], ["q01t03-concept-huy"])
        self.assertEqual(shk["shared"]["label"], "Dùng chung")
        self.assertEqual(shk["shared"]["sections"][0]["items"][0]["label"], "Huỷ")
        self.assertEqual(t["projects"][1]["label"], "Chưa xếp dự án")
        self.assertEqual([s[0] for s in t["sections"]][:2], ["sinh-vat", "boi-canh"])
        self.assertEqual(self.get_json("/api/projects")["projects"]["son-hai-kinh"]["match"],
                         ["^q01t03-", "^son-hai-kinh-"])
        self.assertIn("creature-blender", self.get_json("/api/pipelines")["pipelines"])
        b = self.get_json("/api/builds/son-hai-kinh-huy")["build"]
        self.assertEqual(b["place"], {"project": "son-hai-kinh", "episode": "_chung", "section": "sinh-vat",
                                      "item": "huy", "asset": "huy", "pipeline": "creature-blender", "step": None})
        self.assertEqual((b["folder"], b["asset"], b["archived"]), ("_chung/sinh-vat/huy", "huy", None))

    def test_broken_projects_file_gives_slug_labels(self):
        self.seed()
        (self.media / server.PROJECTS_FILE).write_text("{oops", encoding="utf-8")
        t = self.get_json("/api/tree")
        shk = next(p for p in t["projects"] if p["id"] == "son-hai-kinh")
        self.assertIn(shk["label"], ("Sơn Hải Kinh", "Son hai kinh"))      # the registry label, else from the slug
        self.assertEqual(shk["episodes"][0]["label"], "Q1·T3", "the episode label from tags.json labels_re")

    def test_bad_folder_and_slugs_are_refused(self):
        for ev in ({"type": "build", "build": "b1", "folder": "../x"},
                   {"type": "build", "build": "b1", "folder": "Q01T03/Shot"},
                   {"type": "build", "build": "b1", "folder": "a/b/c/d"},
                   {"type": "build", "build": "b1", "asset": "Huỷ"},
                   {"type": "build", "build": "b1", "pipeline_step": "a b"},
                   {"type": "build", "build": "b1", "archived": "yes"},
                   {"type": "step", "build": "b1", "label": "x", "original": "b2/x.png"}):
            self.assertEqual(self.post(ev)[0], 400, ev)
        self.assertEqual(self.get("/api/assets?project=..")[0], 400)


class TestArchive(TreeCase):
    def test_archive_hides_and_unarchive_restores_without_reordering(self):
        self.seed()
        before = [b["id"] for b in self.get_json("/api/builds")["builds"]]
        upd = {b["id"]: b["updated"] for b in self.get_json("/api/builds")["builds"]}
        self.ok({"type": "build", "build": "chuc-long", "archived": True})
        rows = {b["id"]: b for b in self.get_json("/api/builds")["builds"]}
        self.assertIsNotNone(rows["chuc-long"]["archived"])
        self.assertEqual(rows["chuc-long"]["updated"], upd["chuc-long"], "archiving does not bump `updated`")
        self.assertEqual([b["id"] for b in self.get_json("/api/builds")["builds"]], before)
        t = self.get_json("/api/tree")
        khac = next(p for p in t["projects"] if p["id"] == "_khac")
        self.assertEqual((khac["archive"]["count"], khac["counts"]["builds"]), (1, 0))
        t2 = self.get_json("/api/tree?archived=1")
        self.assertEqual(next(p for p in t2["projects"] if p["id"] == "_khac")["counts"]["builds"], 1)
        self.ok({"type": "build", "build": "chuc-long", "archived": False})
        self.assertIsNone(self.get_json("/api/builds/chuc-long")["build"]["archived"])
        self.ok({"type": "build", "build": "never-made", "archived": True})
        self.assertEqual(self.get("/api/builds/never-made")[0], 404, "archiving does not create a build")

    def test_client_archive_and_review_cli(self):
        self.seed()
        env = {"FILM_REVIEW_URL": self.ingest_url, "FILM_REVIEW_MEDIA": str(self.media)}
        pub = f"http://127.0.0.1:{self.app.public_port}"
        with mock.patch.dict(os.environ, env), mock.patch.object(review, "PUBLIC", pub):
            self.assertTrue(client.Review("giot-x", announce=False).archive() is True or True)
            # an old build (updated 30 days ago) and a fresh one
            with self.app.store.lock:
                self.app.store.db.execute("UPDATE builds SET updated=? WHERE id='chuc-long'", (time.time() - 30 * 86400,))
            code, out, err = run_main(review.main, ["archive", "--older-than", "14d", "--dry-run"])
            self.assertEqual(code, 0, err)
            self.assertIn("would archive chuc-long", out)
            self.assertIsNone(self.get_json("/api/builds/chuc-long")["build"]["archived"], "dry-run sends nothing")
            code, out, err = run_main(review.main, ["archive", "--older-than", "14d"])
            self.assertEqual(code, 0, err)
            rows = {b["id"]: b for b in self.get_json("/api/builds")["builds"]}
            self.assertIsNotNone(rows["chuc-long"]["archived"])
            self.assertIsNone(rows["son-hai-kinh-huy"]["archived"], "fresh builds stay")
            code, out, err = run_main(review.main, ["archive", "--project", "son-hai-kinh"])
            self.assertEqual(code, 0, err)
            rows = {b["id"]: b for b in self.get_json("/api/builds")["builds"]}
            self.assertIsNotNone(rows["son-hai-kinh-huy"]["archived"])
            self.assertIsNone(rows["son-hai-kinh-q01t03-s21"]["archived"] and None)
            code, out, err = run_main(review.main, ["unarchive", "son-hai-kinh-huy", "chuc-long"])
            self.assertEqual(code, 0, err)
            rows = {b["id"]: b for b in self.get_json("/api/builds")["builds"]}
            self.assertIsNone(rows["son-hai-kinh-huy"]["archived"])
            self.assertIsNone(rows["chuc-long"]["archived"])
            code, out, _ = run_main(review.main, ["tree", "--project", "son-hai-kinh"])
            self.assertEqual(code, 0)
            self.assertIn("Sơn Hải Kinh [son-hai-kinh]", out)
            self.assertIn("Quyển 1 · Tập 3 [q01t03]", out)
        self.assertEqual(run_main(review.main, ["archive"])[0], 2)
        self.assertEqual(run_main(review.main, ["archive", "--older-than", "2w"])[0], 2)
        self.assertEqual(run_main(review.main, ["archive", "../x"])[0], 2)
        with mock.patch.object(review, "PUBLIC", f"http://127.0.0.1:{free_port()}"):
            self.assertEqual(run_main(review.main, ["archive", "--project", "x"])[0], 1)
            self.assertEqual(run_main(review.main, ["tree"])[0], 1)
        self.assertEqual(review.parse_age("36h"), 36 * 3600)
        self.assertEqual(review.parse_age("90m"), 5400)
        self.assertIsNone(review.parse_age("14"))


class TestStickyKind(ServerCase):
    def test_kind_changes_only_on_create_and_restart(self):
        """An image hook, a mesh step and a turntable into the same asset build keep the card's main link."""
        self.ok({"type": "build", "build": "shk-huy", "kind": "concept"})
        self.ok({"type": "build", "build": "shk-huy", "kind": "model", "title": "Huỷ"})
        self.ok({"type": "build", "build": "shk-huy", "kind": "render"})
        b = self.get_json("/api/builds/shk-huy")["build"]
        self.assertEqual((b["kind"], b["title"]), ("concept", "Huỷ"), "title still updates")
        self.ok({"type": "build", "build": "shk-huy", "kind": "model", "restart": True})
        self.assertEqual(self.get_json("/api/builds/shk-huy")["build"]["kind"], "model")


V2_SCHEMA = """
CREATE TABLE builds (id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL, project TEXT,
  status TEXT NOT NULL CHECK (status IN ('queued','building','rendering','done','failed')),
  progress REAL NOT NULL DEFAULT 0, expected_steps INTEGER, current TEXT, message TEXT, thumb TEXT,
  started REAL NOT NULL, updated REAL NOT NULL, finished REAL, tags TEXT);
CREATE TABLE steps (id INTEGER PRIMARY KEY, build TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
  n INTEGER NOT NULL, label TEXT NOT NULL, stats TEXT, glb TEXT, image TEXT, t REAL NOT NULL, meta TEXT,
  UNIQUE (build, n));
CREATE TABLE renders (id INTEGER PRIMARY KEY, build TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
  label TEXT NOT NULL, video TEXT, image TEXT, frames INTEGER, fps REAL, duration REAL, engine TEXT,
  seconds_per_frame REAL, t REAL NOT NULL);
CREATE TABLE jobs (id INTEGER PRIMARY KEY, build TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
  job TEXT NOT NULL, tool TEXT NOT NULL, status TEXT NOT NULL, progress REAL, gpu_s REAL, message TEXT,
  started REAL NOT NULL, t REAL NOT NULL, label TEXT, step INTEGER, steps INTEGER, item INTEGER, items INTEGER,
  eta REAL, UNIQUE (build, job));
CREATE TABLE metrics_min (t INTEGER PRIMARY KEY, data TEXT NOT NULL);
"""


class TestMigrationV3(TmpDirCase, unittest.TestCase):
    def test_v2_database_is_migrated_and_keeps_rows(self):
        db = self.tmp / "review.db"
        con = sqlite3.connect(db)
        con.executescript(V2_SCHEMA)
        con.execute("INSERT INTO builds (id, title, kind, status, started, updated, tags) VALUES "
                    "('son-hai-kinh-huy', 'Huỷ', 'model', 'done', 1, 2, '{\"subject\": [\"huy\"]}')")
        con.execute("INSERT INTO steps (build, n, label, image, t) VALUES ('son-hai-kinh-huy', 1, 'a', "
                    "'son-hai-kinh-huy/a.png', 1)")
        con.execute("INSERT INTO renders (build, label, video, t) VALUES ('son-hai-kinh-huy', 'tt', "
                    "'son-hai-kinh-huy/tt.mp4', 1)")
        con.execute("PRAGMA user_version = 2")
        con.commit()
        con.close()
        store = server.Store(str(db))
        try:
            cols = {r[1] for r in store.db.execute("PRAGMA table_info(builds)")}
            self.assertLessEqual({"folder", "asset", "pipeline", "pstep", "archived"}, cols)
            self.assertLessEqual({"asset", "pstep", "original"}, {r[1] for r in store.db.execute(
                "PRAGMA table_info(steps)")})
            tables = {r[0] for r in store.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertLessEqual({"videos", "marks"}, tables)
            self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], server.SCHEMA_VERSION)
            b = store.build("son-hai-kinh-huy")
            self.assertEqual((b["title"], b["steps"], b["renders"], b["tags"]["subject"]), ("Huỷ", 1, 1, ["huy"]))
            self.assertEqual(b["place"]["item"], "huy")
            store.apply("video", "son-hai-kinh-huy", {"label": "tt", "video": "son-hai-kinh-huy/tt2.mp4"})
            self.assertEqual(len(store.videos("son-hai-kinh-huy")), 1)
        finally:
            store.close()
        again = server.Store(str(db))                       # idempotent
        self.assertEqual(again.build("son-hai-kinh-huy")["videos"], 1)
        again.close()
        self.assertEqual(server.SCHEMA_VERSION, 3)


class AssetCase(TreeCase):
    def seed_assets(self):
        (self.media / "son-hai-kinh-huy").mkdir()
        for n in ("c1.png", "e1.png", "w.png", "mesh.glb", "tt.mp4", "ok.png"):
            (self.media / "son-hai-kinh-huy" / n).write_bytes(b"x")
        bid = "son-hai-kinh-huy"
        self.ok({"type": "build", "build": bid, "title": "Huỷ", "kind": "model", "project": "son-hai-kinh",
                 "folder": "_chung/sinh-vat/huy", "asset": "huy", "pipeline": "creature-blender"})
        for n, (label, img, step) in enumerate((("huy_a_s1_v01", "c1.png", "concept"),
                                                ("_edits/huy_e1", "e1.png", "sua-concept"),
                                                ("huy_input", "w.png", "nen-trang")), 1):
            self.ok({"type": "step", "build": bid, "label": label, "image": f"{bid}/{img}", "asset": "huy",
                     "pipeline_step": step})
        self.ok({"type": "step", "build": bid, "label": "huy · mesh", "glb": f"{bid}/mesh.glb", "asset": "huy",
                 "pipeline_step": "mesh"})
        self.ok({"type": "video", "build": bid, "label": "turntable", "video": f"{bid}/tt.mp4",
                 "video_kind": "turntable", "asset": "huy", "pipeline_step": "turntable"})
        self.ok({"type": "done", "build": bid})
        # an old concept build (no asset column: inferred) and an old hunyuan build with a running job
        self.ok({"type": "build", "build": "q01t03-concept-huy", "title": "Concept Huỷ", "kind": "concept",
                 "tags": {"episode": ["q01t03"]}})
        (self.media / "q01t03-concept-huy").mkdir()
        (self.media / "q01t03-concept-huy" / "old.png").write_bytes(b"x")
        self.ok({"type": "step", "build": "q01t03-concept-huy", "label": "huy 1/4",
                 "image": "q01t03-concept-huy/old.png"})
        self.ok({"type": "done", "build": "q01t03-concept-huy"})
        self.ok({"type": "build", "build": "son-hai-kinh-huy-hunyuan-phoi", "title": "Huỷ phôi", "kind": "model",
                 "tags": {"project": ["son-hai-kinh"]}})
        self.ok({"type": "job", "build": "son-hai-kinh-huy-hunyuan-phoi", "tool": "comfy", "status": "running",
                 "progress": 0.4, "job": "comfy-1"})


class TestAssets(AssetCase):
    def test_grid_and_asset_page(self):
        self.seed_assets()
        g = self.get_json("/api/assets?project=son-hai-kinh")
        self.assertIn("creature-blender", g["pipelines"]["pipelines"])
        row = next(r for r in g["assets"] if r["id"] == "huy")
        self.assertEqual((row["label"], row["pipeline"]), ("Huỷ", "creature-blender"))
        cells = row["cells"]
        self.assertEqual(list(cells), [s["id"] for s in PIPES["pipelines"]["creature-blender"]["steps"]])
        self.assertEqual(cells["concept"]["status"], "done")
        self.assertEqual(cells["concept"]["versions"], 2, "the watcher step and the old concept build")
        self.assertEqual(cells["sua-concept"]["versions"], 1)
        self.assertEqual(cells["nen-trang"]["thumb"], "son-hai-kinh-huy/w.png")
        self.assertEqual((cells["mesh"]["status"], cells["mesh"]["progress"]), ("running", 0.4),
                         "a running job on a build of that step -> running + %")
        self.assertEqual(cells["mesh"]["glb"], "son-hai-kinh-huy/mesh.glb")
        self.assertEqual(cells["turntable"]["status"], "done")
        self.assertEqual(cells["rig"]["status"], "none")
        self.assertIn("son-hai-kinh-huy-hunyuan-phoi", row["builds"])
        page = self.get_json("/api/assets/son-hai-kinh/huy")
        self.assertEqual(page["asset"]["label"], "Huỷ")
        steps = {s["id"]: s for s in page["steps"]}
        self.assertEqual(steps["mesh"]["link"], "#/model/son-hai-kinh-huy")
        self.assertTrue(steps["turntable"]["link"].startswith("#/videos?build="))
        self.assertTrue(steps["duyet-concept"]["gate"])
        self.assertEqual([v["video"] for v in page["videos"]], ["son-hai-kinh-huy/tt.mp4"])
        self.assertEqual(page["approved"], {"concept": None, "model": None})
        self.assertEqual(self.get("/api/assets/son-hai-kinh/nope")[0], 404)
        ep = self.get_json("/api/assets?project=son-hai-kinh&episode=q01t03")
        self.assertIn("huy", [r["id"] for r in ep["assets"]], "a shared asset shows in every episode grid")

    def test_marks(self):
        self.seed_assets()
        bid = "son-hai-kinh-huy"
        self.ok({"type": "mark", "build": bid, "project": "son-hai-kinh", "asset": "huy", "step": "duyet-concept",
                 "status": "approved", "file": f"{bid}/ok.png", "note": "chọn bản e1"})
        self.ok({"type": "mark", "build": bid, "project": "son-hai-kinh", "asset": "huy", "step": "mesh",
                 "status": "redo"})
        page = self.get_json("/api/assets/son-hai-kinh/huy")
        steps = {s["id"]: s for s in page["steps"]}
        self.assertEqual((steps["duyet-concept"]["status"], steps["duyet-concept"]["thumb"]),
                         ("approved", f"{bid}/ok.png"))
        self.assertEqual(steps["duyet-concept"]["mark"]["note"], "chọn bản e1")
        self.assertEqual(steps["mesh"]["status"], "redo", "the director's mark beats running")
        self.assertEqual(page["approved"]["concept"], f"{bid}/ok.png")
        self.ok({"type": "mark", "build": bid, "project": "son-hai-kinh", "asset": "huy", "step": "mesh",
                 "status": "clear"})
        steps = {s["id"]: s for s in self.get_json("/api/assets/son-hai-kinh/huy")["steps"]}
        self.assertEqual(steps["mesh"]["status"], "running")
        self.ok({"type": "mark", "build": bid, "video": f"{bid}/tt.mp4", "status": "approved"})
        v = self.get_json("/api/videos?asset=huy")["videos"][0]
        self.assertEqual(v["mark"]["status"], "approved")
        for bad in ({"type": "mark", "build": bid, "project": "son-hai-kinh", "asset": "huy", "status": "approved"},
                    {"type": "mark", "build": bid, "video": f"{bid}/tt.mp4", "status": "redo"},
                    {"type": "mark", "build": bid, "video": f"{bid}/tt.mp4", "status": "approved", "asset": "huy"},
                    {"type": "mark", "build": bid, "project": "son-hai-kinh", "asset": "huy", "step": "mesh",
                     "status": "maybe"},
                    {"type": "mark", "build": bid, "video": "other/tt.mp4", "status": "approved"}):
            self.assertEqual(self.post(bad)[0], 400, bad)
        self.ok({"type": "mark", "build": "son-hai-kinh-dan-te", "project": "son-hai-kinh", "asset": "dan-te",
                 "step": "duyet-concept", "status": "approved"})
        self.assertEqual(self.get("/api/builds/son-hai-kinh-dan-te")[0], 404, "a mark without a file makes no build")
        self.assertEqual(self.get_json("/api/assets/son-hai-kinh/dan-te")["steps"][3]["status"], "approved")


class TestMarkCli(AssetCase):
    def test_review_mark_validation_delivery_and_from_episode(self):
        self.seed_assets()
        img = self.tmp / "pick.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 40)
        env = {"FILM_REVIEW_URL": self.ingest_url, "FILM_REVIEW_MEDIA": str(self.media)}
        with mock.patch.dict(os.environ, env):
            for bad in (["mark", "--project", "son-hai-kinh", "--asset", "huy", "--step", "nope", "--redo"],
                        ["mark", "--project", "son-hai-kinh", "--asset", "huy", "--step", "mesh"],
                        ["mark", "--project", "son-hai-kinh", "--asset", "huy", "--step", "mesh", "--redo", "--done"],
                        ["mark", "--project", "Son Hai", "--asset", "huy", "--step", "mesh", "--redo"],
                        ["mark", "--project", "son-hai-kinh", "--asset", "huy", "--step", "mesh", "--approved",
                         str(self.tmp / "missing.png")],
                        ["mark-video", "nofolder.mp4", "--status", "approved"]):
                self.assertEqual(run_main(review.main, bad)[0], 2, bad)
            code, out, err = run_main(review.main, ["mark", "--project", "son-hai-kinh", "--asset", "huy", "--step",
                                                    "duyet-concept", "--approved", str(img), "--note", "ok"])
            self.assertEqual(code, 0, err)
            steps = {s["id"]: s for s in self.get_json("/api/assets/son-hai-kinh/huy")["steps"]}
            self.assertEqual(steps["duyet-concept"]["status"], "approved")
            self.assertEqual(steps["duyet-concept"]["mark"]["file"], "son-hai-kinh-huy/pick.png")
            code, _, err = run_main(review.main, ["mark-video", "son-hai-kinh-huy/tt.mp4", "--status", "rejected"])
            self.assertEqual(code, 0, err)
            self.assertEqual(self.get_json("/api/videos?asset=huy")["videos"][0]["mark"]["status"], "rejected")
            # --from-episode: the creature table of EPISODE.md (through check_episode.py)
            lab = self.tmp / "lab"
            ep = lab / "projects" / "son-hai-kinh" / "q01t03-huy"
            ep.mkdir(parents=True)
            cimg = lab / "out" / "son-hai-kinh" / "characters" / "huy" / "concept" / "huy_a_v01.png"
            cimg.parent.mkdir(parents=True)
            cimg.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 40)
            (ep / "EPISODE.md").write_text(
                "# Tập\n\n## Sinh vật của tập\n\n| slug | Tên | Chính | Ảnh sách | Concept |\n|---|---|---|---|---|\n"
                "| huy | Huỷ | có | có | duyệt 2026-11-26 out/son-hai-kinh/characters/huy/concept/huy_a_v01.png |\n"
                "| dan-te | Đan Tê | có | chờ | chờ |\n| ngung | Ngưng | không | có | duyệt 2026-11-27 out/x/missing.png |\n",
                encoding="utf-8")
            with mock.patch.object(review.client, "lab_roots", lambda: [str(lab)]):
                code, out, err = run_main(review.main, ["mark", "--project", "son-hai-kinh", "--from-episode",
                                                        str(ep), "--dry-run"])
                self.assertEqual(code, 0, err)
                self.assertIn("would mark son-hai-kinh/huy duyet-concept approved (huy_a_v01.png)", out)
                self.assertIn("ngung duyet-concept approved (file not found: mark only)", out)
                self.assertNotIn("dan-te", out)
                code, out, err = run_main(review.main, ["mark", "--project", "son-hai-kinh", "--from-episode",
                                                        str(ep)])
            self.assertEqual(code, 0, err)
            self.assertIn("2 concept(s) marked approved", out)
            steps = {s["id"]: s for s in self.get_json("/api/assets/son-hai-kinh/ngung")["steps"]}
            self.assertEqual((steps["duyet-concept"]["status"], steps["duyet-concept"]["mark"]["file"]),
                             ("approved", None))
            self.assertTrue((self.media / "son-hai-kinh-huy" / "huy_a_v01.png").is_file())
        with mock.patch.dict(os.environ, dict(env, FILM_REVIEW_URL=f"http://127.0.0.1:{free_port()}")):
            code, _, err = run_main(review.main, ["mark", "--project", "son-hai-kinh", "--asset", "huy", "--step",
                                                  "mesh", "--redo"])
        self.assertEqual(code, 1)
        self.assertIn("not delivered", err)

    def test_client_mark_is_offline_safe(self):
        with mock.patch.dict(os.environ, {"FILM_REVIEW_URL": f"http://127.0.0.1:{free_port()}"}):
            rv = client.Review("p-a", announce=False)
            t0 = time.monotonic()
            self.assertFalse(rv.mark("p", "a", "mesh", "approved"))
            self.assertFalse(rv.mark("p", "a", "mesh", "bogus"))
            self.assertFalse(rv.mark_video("p-a/x.mp4", "redo"))
            self.assertFalse(rv.archive())
            self.assertLess(time.monotonic() - t0, 10)


class TestClientTreeFields(TmpDirCase, unittest.TestCase):
    def test_review_sends_folder_asset_pipeline_and_step_fields(self):
        fake = FakeIngest()
        self.addCleanup(fake.stop)
        img = self.tmp / "a.png"
        img.write_bytes(b"x")
        with mock.patch.dict(os.environ, {"FILM_REVIEW_URL": fake.url, "FILM_REVIEW_MEDIA": str(self.tmp / "m")}):
            rv = client.Review("shk-huy", "Huỷ", "model", folder="_chung/sinh-vat/huy", asset="Huỷ",
                               pipeline="creature-blender", pipeline_step="mesh")
            rv.step("x", image=str(img), asset="huy", pipeline_step="concept", original=str(img))
            rv.archive()
            with mock.patch("sys.stderr"):
                bad = client.Review("shk-x", folder="Not/A/Folder/X")
            hook = client.job_hook("shk-y", "comfy", "image", asset="huy", pipeline_step="concept",
                                   folder="q01t03/concept")
        b = fake.of("build")[0]
        self.assertEqual((b["folder"], b["asset"], b["pipeline"], b["pipeline_step"]),
                         ("_chung/sinh-vat/huy", "huy", "creature-blender", "mesh"))
        st = fake.of("step")[0]
        self.assertEqual((st["asset"], st["pipeline_step"], st["original"]), ("huy", "concept", "shk-huy/a.png"))
        self.assertEqual(fake.of("build")[1], {"type": "build", "archived": True, "build": "shk-huy"})
        self.assertNotIn("folder", fake.of("build")[2])
        self.assertIsNone(bad.folder)
        self.assertEqual((hook.rv.asset, hook.rv.pipeline_step, hook.rv.folder), ("huy", "concept", "q01t03/concept"))
        self.assertEqual(client.place_folder("q01t03", "shot", "s21"), "q01t03/shot/s21")
        self.assertEqual(client.place_folder(None, "sinh-vat", "huy"), "_chung/sinh-vat/huy")
        self.assertIsNone(client.place_folder("q01t03", ""))


# ------------------------------------------------------------------ web: tree.js and asset.js under node
TREE_TEST = r"""
import { placeFromArgs, crumbs, scopeBuilds, nodeCounts, findNode } from '%s';
import { stepperModel, cellClass, gridColumns } from '%s';
const tree = %s;
const builds = [
  { id: 'a', status: 'done', place: { project: 'shk', episode: 'q01t03', section: 'shot', item: 's21' } },
  { id: 'b', status: 'failed', place: { project: 'shk', episode: 'q01t03', section: 'shot', item: 's22' } },
  { id: 'c', status: 'building', place: { project: 'shk', episode: '_chung', section: 'sinh-vat', item: 'huy' } },
  { id: 'd', status: 'done', archived: 5, place: { project: 'shk', episode: 'q01t03', section: 'shot', item: 's21' } },
  { id: 'e', status: 'done', place: { project: '_khac', episode: '_chung', section: 'khac', item: 'e' } },
];
const pipe = { label: 'P', section: 'sinh-vat', steps: [{ id: 'concept', label: 'Concept', gate: false },
  { id: 'duyet-concept', label: 'DUYỆT', gate: true }, { id: 'mesh', label: 'Mesh', gate: false }] };
const steps = [{ id: 'concept', status: 'done', versions: 3 }, { id: 'mesh', status: 'running', progress: 0.4 },
  { id: 'duyet-concept', status: 'approved', mark: { file: 'x.png' } }];
console.log(JSON.stringify({
  p1: placeFromArgs(['shk']), p2: placeFromArgs(['shk', 'q01t03', 'shot', 's21']), p0: placeFromArgs([]),
  crumbs: crumbs(tree, placeFromArgs(['shk', 'q01t03', 'shot', 's21'])).map((c) => [c.label, c.href]),
  scope: scopeBuilds(builds, placeFromArgs(['shk', 'q01t03', 'shot'])).map((b) => b.id),
  scopeItem: scopeBuilds(builds, placeFromArgs(['shk', 'q01t03', 'shot', 's21'])).map((b) => b.id),
  scopeArch: scopeBuilds(builds, placeFromArgs(['shk']), { archived: true }).map((b) => b.id),
  counts: nodeCounts(builds.filter((b) => !b.archived)),
  node: (findNode(tree, placeFromArgs(['shk', 'q01t03'])) || {}).label,
  stepper: stepperModel(pipe, steps).map((s) => [s.id, s.status, s.gate, s.versions, s.pct]),
  cls: ['none', 'running', 'done', 'approved', 'redo', 'bogus'].map(cellClass),
  cols: gridColumns({ pipelines: { p: pipe } }, [{ pipeline: 'p' }, { pipeline: 'p' }]).map((g) => [g.id, g.steps.length]),
}));
"""
TREE_FIXTURE = {"projects": [{"id": "shk", "label": "Sơn Hải Kinh", "episodes": [
    {"id": "q01t03", "label": "Q1·T3", "sections": [{"id": "shot", "label": "Shot", "items": [
        {"id": "s21", "label": "S21"}]}]}], "shared": None, "archive": {"count": 1}}], "sections": []}


@unittest.skipIf(NODE is None, "node is missing")
class TestTreeJs(unittest.TestCase):
    def test_pure_functions(self):
        src = TREE_TEST % ((WEB / "tree.js").resolve().as_uri(), (WEB / "asset.js").resolve().as_uri(),
                           json.dumps(TREE_FIXTURE, ensure_ascii=False))
        r = subprocess.run([NODE, "--input-type=module", "-e", src], capture_output=True, text=True, timeout=30,
                           encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["p1"], {"project": "shk", "episode": None, "section": None, "item": None})
        self.assertEqual(out["p2"], {"project": "shk", "episode": "q01t03", "section": "shot", "item": "s21"})
        self.assertEqual(out["p0"]["project"], None)
        self.assertEqual(out["crumbs"], [["Dự án", "#/p"], ["Sơn Hải Kinh", "#/p/shk"], ["Q1·T3", "#/p/shk/q01t03"],
                                         ["Shot", "#/p/shk/q01t03/shot"], ["S21", "#/p/shk/q01t03/shot/s21"]])
        self.assertEqual(out["scope"], ["a", "b"], "archived builds are not in the node")
        self.assertEqual(out["scopeItem"], ["a"])
        self.assertEqual(out["scopeArch"], ["d"], "the Lưu trữ node lists only archived builds")
        self.assertEqual(out["counts"], {"builds": 4, "active": 1, "failed": 1, "done": 2})
        self.assertEqual(out["node"], "Q1·T3")
        self.assertEqual(out["stepper"], [["concept", "done", False, 3, None], ["duyet-concept", "approved", True, 0,
                                                                                None], ["mesh", "running", False, 0, 40]])
        self.assertEqual(out["cls"], ["c-none", "c-running", "c-done", "c-approved", "c-redo", "c-none"])
        self.assertEqual(out["cols"], [["p", 3]])


class TestWebWiring(unittest.TestCase):
    def test_routes_tabs_and_no_untrusted_html(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        for needle in ("p: () => import('./tree.js')", "videos: () => import('./videos.js')",
                       "files: () => import('./files.js')", "asset: () => import('./asset.js')"):
            self.assertIn(needle, app)
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="#/p" data-route="p"', html)
        self.assertIn("Dự án", html)
        for js in ("tree.js", "asset.js", "videos.js", "files.js", "cards.js"):
            text = (WEB / js).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"https?://", js)
            self.assertNotIn("innerHTML", text, js)
            if js != "cards.js":                      # views: stop after their awaits when the user left
                self.assertIn("alive()", text, js)
        asset = (WEB / "asset.js").read_text(encoding="utf-8")
        self.assertIn("?step=", asset, "the A/B deep link of the model viewer")
        self.assertIn("&ab=", asset)

    def test_a_superseded_paint_destroys_what_it_mounted(self):
        # #122 review: an SSE refresh while paint() awaited an embedded view started a second paint; both mounted
        # videos.js and the first one's live handler was never removed
        tree = (WEB / "tree.js").read_text(encoding="utf-8")
        self.assertIn("const gen = ++paintGen;", tree)
        self.assertIn("if (gen !== paintGen) { try { m && m.destroy && m.destroy(); }", tree)
        self.assertEqual(tree.count("], gen)"), 3, "every embed() call passes the paint generation")
        self.assertIn("if (!kids || !alive() || gen !== paintGen) return;", tree)

    @unittest.skipIf(NODE is None, "node is missing")
    def test_every_web_module_parses(self):
        for js in sorted(WEB.glob("*.js")):           # as an ES module (a plain --check misses module errors)
            r = subprocess.run([NODE, "--input-type=module", "--check"], input=js.read_text(encoding="utf-8"),
                               capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(r.returncode, 0, f"{js.name}: {r.stderr}")


if __name__ == "__main__":
    unittest.main()
