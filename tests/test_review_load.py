"""tools/review/ under load and with a server that goes away (#156): the cache of the heavy read APIs (one computation
per data revision, invalidated by every stored event and by the hand-edited tables), the limit on concurrent
computations (503 + Retry-After, the ingest port keeps answering), idempotency keys (X-Film-Review-Key: a re-sent
event is stored once, across a server restart too), the client's key= and its kept poster/proxy, and the watcher
with the server down (no ffmpeg for nothing, no doubled step). Servers run in threads on 127.0.0.1; no Docker."""
import json, os, sys, threading, time, unittest
from unittest import mock

from helpers import REPO, TmpDirCase, load
from test_review import FakeIngest, ServerCase, client, free_port, server
from test_review_video import synth_mp4

sys.path.insert(0, str(REPO / "tools" / "review"))
watch = load("review/watch.py", "film_review_watch_load")
KEY = "X-Film-Review-Key"


class TestApiCache(ServerCase):
    def stats(self):
        return self.get_json("/api/health")["api_cache"]

    def test_one_computation_per_revision(self):
        self.ok({"type": "build", "build": "shk-huy", "title": "Huy", "project": "shk", "asset": "huy"})
        first = self.get("/api/tree")[2]
        for _ in range(5):
            self.assertEqual(self.get("/api/tree")[2], first)
        st = self.stats()
        self.assertEqual((st["misses"], st["hits"]), (1, 5))
        self.get("/api/tree?_=1")                    # an unknown parameter is not part of the key
        self.get("/api/tree?_=2&x=y")
        self.assertEqual(self.stats()["size"], 1)
        self.get("/api/tree?archived=1")
        self.assertEqual(self.stats()["size"], 2)
        # a stored event invalidates everything: the next answer is fresh
        self.ok({"type": "build", "build": "shk-ke-son", "title": "Kê Sơn", "project": "shk"})
        fresh = self.get("/api/tree")[2]
        self.assertNotEqual(fresh, first)
        self.assertIn(b"shk-ke-son", self.get("/api/builds")[2])
        self.ok({"type": "step", "build": "shk-huy", "label": "mesh", "glb": "shk-huy/a.glb"})
        self.assertEqual(self.get_json("/api/builds")["builds"][0]["steps"], 1)

    def test_every_cached_route_keeps_its_answer_and_codes(self):
        self.ok({"type": "build", "build": "shk-huy", "title": "Huy", "project": "shk", "asset": "huy",
                 "pipeline": "creature-blender"})
        self.ok({"type": "video", "build": "shk-huy", "label": "tt", "video": "shk-huy/tt.mp4"})
        self.ok({"type": "step", "build": "shk-huy", "label": "mesh", "glb": "shk-huy/a.glb", "pipeline_step": "mesh"})
        for path in ("/api/builds", "/api/tree", "/api/renders", "/api/videos", "/api/videos?build=shk-huy",
                     "/api/assets?project=shk", "/api/assets/shk/huy"):
            a = self.get(path)
            b = self.get(path)
            self.assertEqual((a[0], a[2]), (200, b[2]), path)
            self.assertEqual(a[1]["cache-control"], "no-store", "browsers and tunnels never keep API answers")
            self.assertEqual(a[1]["content-type"], "application/json; charset=utf-8")
            self.assertEqual(a[2], json.dumps(json.loads(a[2]), ensure_ascii=False, separators=(",", ":")).encode())
        self.assertEqual(self.get("/api/assets?project=NOT%20A%20SLUG")[0], 400)
        self.assertEqual(self.get("/api/assets/shk/nobody")[0], 404)
        self.assertEqual(self.get("/api/assets/shk/nobody")[0], 404, "a cached 404 stays a 404")
        self.assertEqual(self.get("/api/videos?shot=..%2F..")[0], 400)
        self.assertEqual(self.get("/api/builds/shk-huy")[0], 200)
        self.assertEqual(self.get("/api/builds/none")[0], 404)
        self.assertEqual(self.request("HEAD", "/api/tree")[2], b"")
        self.assertEqual(self.get("/api/videos?" + "project=" + "a" * 700)[0], 400)

    def test_a_parameter_the_route_does_not_read_is_no_new_entry(self):
        # /api/builds reads no parameter and /api/tree only `archived`: ?kind=<random> must not fill the cache
        # or keep the compute slots busy
        self.ok({"type": "build", "build": "shk-huy", "title": "Huy", "project": "shk"})
        self.get("/api/builds")
        self.get("/api/tree")
        size, misses = self.stats()["size"], self.stats()["misses"]
        for i in range(6):
            self.assertEqual(self.get(f"/api/builds?kind=x{i}&project=p{i}")[0], 200)
            self.assertEqual(self.get(f"/api/tree?kind=x{i}&shot=s{i}")[0], 200)
        st = self.stats()
        self.assertEqual((st["size"], st["misses"]), (size, misses))

    def test_an_encoded_slash_cannot_poison_another_path(self):
        """/api/assets/shk%2Fhuy decodes to one segment 'shk/huy': it is refused before the cache and never shares
        an entry with the real page /api/assets/shk/huy; the key is canonical in its query."""
        self.ok({"type": "build", "build": "shk-huy", "title": "Huy", "project": "shk", "asset": "huy",
                 "pipeline": "creature-blender"})
        self.ok({"type": "step", "build": "shk-huy", "label": "mesh", "glb": "shk-huy/a.glb", "pipeline_step": "mesh"})
        for bad in ("/api/assets/shk%2Fhuy", "/api/assets/shk%5Chuy", "/api/assets%2Fshk/huy", "/api/tree%2Fx",
                    "/api/assets/shk%2Fhuy/x"):
            self.assertEqual(self.get(bad)[0], 404, bad)
        self.assertEqual(self.stats()["size"], 0, "a refused path makes no cache entry")
        code, _, body = self.get("/api/assets/shk/huy")                 # asked after the poisoning attempt
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(body)["asset"]["id"], "huy")
        self.assertEqual(self.get("/api/assets/shk%2Fhuy")[0], 404, "and the real page's entry is not served for it")
        # distinct paths and queries are distinct entries; the same query in another order is the same entry
        cache = self.app.api_cache
        keys = set(cache.items)
        self.assertEqual(len(keys), 1)
        self.get("/api/videos?project=shk&episode=q01t03")
        self.get("/api/videos?episode=q01t03&project=shk")
        self.get("/api/videos?episode=q01t03&project=shk&junk=1")
        self.assertEqual(len(cache.items), 2)
        good = self.get("/api/videos?project=shk&episode=q01t03")
        # one value that looks like two parameters: its own entry (a 400), never the entry of the real query
        self.assertEqual(self.get("/api/videos?project=shk%26episode%3Dq01t03")[0], 400)
        self.assertEqual(len(cache.items), 3)
        again = self.get("/api/videos?project=shk&episode=q01t03")
        self.assertEqual((again[0], again[2]), (200, good[2]))
        self.assertEqual(self.get("/api/assets?project=shk")[0], 200)
        self.assertEqual(self.get("/api/assets/shk")[0], 404)
        self.assertEqual(self.get("/api/assets?project=shk")[0], 200, "a two-part path has its own entry")
        self.assertEqual(len(set(cache.items)), len(cache.items))
        for key in cache.items:                       # every key decodes back to exactly one (parts, query)
            parts, query = json.loads(key)
            self.assertFalse([x for x in parts if "/" in x or "\\" in x])
            self.assertEqual([k for k, _ in query], sorted(k for k, _ in query))

    def test_a_hand_edited_table_invalidates(self):
        self.ok({"type": "build", "build": "shk-huy", "title": "Huy", "project": "shk"})
        self.assertNotIn("Sơn Hải Kinh", self.get("/api/tree")[2].decode())
        (self.media / "_projects.json").write_text(json.dumps({"projects": {"shk": {"label": "Sơn Hải Kinh"}}}),
                                                   encoding="utf-8")
        self.assertIn("Sơn Hải Kinh", self.get("/api/tree")[2].decode())

    def test_busy_answers_503_and_ingest_is_not_starved(self):
        self.ok({"type": "build", "build": "b1", "title": "x"})
        self.app.api_cache = server.ApiCache(heavy=1, wait=0.2)
        entered, release = threading.Event(), threading.Event()
        real = server.tree_of

        def slow(*a, **kw):
            entered.set()
            release.wait(10)
            return real(*a, **kw)
        out = {}
        with mock.patch.object(server, "tree_of", slow):
            t = threading.Thread(target=lambda: out.update(first=self.get("/api/tree")))
            t.start()
            self.assertTrue(entered.wait(5))
            code, hdr, body = self.get("/api/videos")            # another key while the one slot is taken
            self.assertEqual((code, hdr.get("retry-after")), (503, "2"), body)
            self.assertEqual(self.get("/api/health")[0], 200, "light routes never wait")
            self.assertEqual(self.get("/api/builds/b1")[0], 200)
            t0 = time.monotonic()
            self.ok({"type": "progress", "build": "b1", "progress": 0.5})
            self.assertLess(time.monotonic() - t0, 2.0, "the ingest port answers while a public request computes")
            release.set()
            t.join(10)
        self.assertEqual(out["first"][0], 200)
        self.assertEqual(self.stats()["busy"], 1)
        self.assertEqual(self.get("/api/videos")[0], 200)

    def test_waiters_of_one_key_share_one_computation(self):
        cache = server.ApiCache(heavy=1, wait=5)
        calls, gate = [], threading.Event()

        def compute():
            calls.append(1)
            gate.wait(5)
            return 200, {"n": len(calls)}
        got = []
        ts = [threading.Thread(target=lambda: got.append(cache.get(("r", 1), "tree?", compute))) for _ in range(6)]
        for t in ts:
            t.start()
        time.sleep(0.2)
        gate.set()
        for t in ts:
            t.join(10)
        self.assertEqual(len(calls), 1)
        self.assertEqual(set(got), {(200, b'{"n":1}')})
        self.assertEqual(cache.get(("r", 2), "tree?", lambda: (200, {"n": "new"})), (200, b'{"n":"new"}'))
        self.assertEqual(cache.stats()["size"], 1, "a new revision drops the old bodies")

    def test_bounded(self):
        cache = server.ApiCache(most=3)
        for i in range(10):
            cache.get(1, f"k{i}", lambda: (200, {}))
        self.assertEqual(cache.stats()["size"], 3)
        with mock.patch.object(server, "API_CACHE_BODY", 10):
            cache.get(1, "big", lambda: (200, {"x": "y" * 100}))
            cache.get(1, "big", lambda: (200, {"x": "y" * 100}))
        self.assertEqual(cache.stats()["misses"], 12, "a body over the limit is computed every time")


class TestIdempotencyKey(ServerCase):
    def steps(self, bid="b1"):
        return self.get_json(f"/api/builds/{bid}/steps")["steps"]

    def test_a_resent_step_is_stored_once(self):
        ev = {"type": "step", "build": "b1", "label": "wip"}             # no n: the server numbers it (a watcher)
        code, a = self.post(ev, headers={KEY: "k-0123456789abcdef"})
        self.assertEqual((code, a.get("duplicate")), (200, None))
        seq = self.app.hub.seq
        code, b = self.post(ev, headers={KEY: "k-0123456789abcdef"})
        self.assertEqual((code, b["ok"], b["duplicate"], b["build"]["id"]), (200, True, True, "b1"))
        self.assertEqual(self.app.hub.seq, seq, "nothing is sent to the viewers for a duplicate")
        self.assertEqual(len(self.steps()), 1)
        self.post(ev, headers={KEY: "k-another-key"})
        self.post(ev)                                                     # no key: stored as before
        self.assertEqual([s["n"] for s in self.steps()], [1, 2, 3])
        # the key belongs to one build and one event type
        self.post({"type": "step", "build": "b2", "label": "wip"}, headers={KEY: "k-0123456789abcdef"})
        self.assertEqual(len(self.steps("b2")), 1)
        code, r = self.post({"type": "render", "build": "b1", "label": "r", "video": "b1/a.mp4"},
                            headers={KEY: "k-0123456789abcdef"})
        self.assertEqual((code, r.get("duplicate")), (200, None))

    def test_a_restarted_build_takes_the_same_keys_again(self):
        # a new run of a build re-publishes the same files: its old keys must not answer "duplicate"
        ev = {"type": "step", "build": "b1", "label": "wip"}
        self.post(ev, headers={KEY: "k-file-0123456789"})
        self.post({"type": "step", "build": "b9", "label": "other"}, headers={KEY: "k-file-0123456789"})
        code, r = self.post({"type": "build", "build": "b1", "restart": True}, headers={KEY: "k-restart-000001"})
        self.assertEqual((code, r.get("duplicate")), (200, None))
        self.assertEqual(self.steps(), [])
        code, r = self.post(ev, headers={KEY: "k-file-0123456789"})
        self.assertEqual((code, r.get("duplicate")), (200, None), "stored again after the restart")
        self.assertEqual(len(self.steps()), 1)
        code, r = self.post({"type": "step", "build": "b9", "label": "other"}, headers={KEY: "k-file-0123456789"})
        self.assertTrue(r.get("duplicate"), "another build's keys are untouched")
        code, r = self.post({"type": "build", "build": "b1", "restart": True}, headers={KEY: "k-restart-000001"})
        self.assertTrue(r.get("duplicate"), "the restart event itself is still stored once")
        self.assertEqual(len(self.steps()), 1)

    def test_bad_key_and_bad_event(self):
        ev = {"type": "step", "build": "b1", "label": "wip"}
        for bad in ("short", "has space in it", "x" * 129, "a/b/c/d/e/f"):
            code, body = self.post(ev, headers={KEY: bad})
            self.assertEqual(code, 400, bad)
            self.assertIn(KEY, body["error"])
        self.assertEqual(self.get("/api/builds/b1")[0], 404, "nothing was stored")
        # a refused event does not use its key up
        code, _ = self.post({"type": "step", "build": "b1"}, headers={KEY: "k-refused-then-fixed"})
        self.assertEqual(code, 400)
        code, body = self.post(ev, headers={KEY: "k-refused-then-fixed"})
        self.assertEqual((code, body.get("duplicate")), (200, None))
        self.assertEqual(len(self.steps()), 1)

    def test_keys_survive_a_restart_and_are_pruned(self):
        ev = {"type": "step", "build": "b1", "label": "wip"}
        self.post(ev, headers={KEY: "k-before-restart"})
        st = server.Store(str(self.tmp / "keys.db"))
        self.addCleanup(st.close)
        self.assertIsNot(st.apply("step", "b1", {"label": "a"}, now=1000.0, key="k-11111111"), server.DUPLICATE)
        st.close()
        st = server.Store(str(self.tmp / "keys.db"))                      # the same file again: the key is there
        self.assertIs(st.apply("step", "b1", {"label": "a"}, now=1001.0, key="k-11111111"), server.DUPLICATE)
        self.assertEqual(st.rev, 0, "a duplicate is no new revision")
        with mock.patch.object(server, "MAX_KEYS", 3):
            for i in range(6):
                st.apply("step", "b1", {"label": "a"}, now=2000.0 + i, key=f"k-2222222{i}")
        self.assertEqual(st.db.execute("SELECT COUNT(*) FROM ingest_keys").fetchone()[0], 3)
        st.apply("step", "b1", {"label": "a"}, now=2000.0 + 8 * 24 * 3600, key="k-33333333")
        self.assertEqual([r[0] for r in st.db.execute("SELECT key FROM ingest_keys")], ["b1\nstep\nk-33333333"])
        self.assertEqual(len(st.rows("steps", "b1")), 8)
        st.close()

    def test_the_client_sends_the_key(self):
        img = self.tmp / "a.jpg"
        img.write_bytes(b"\xff\xd8\xff\xd9")
        key = client.event_key("b1", "wip/a.jpg", 4, 123)
        self.assertEqual(key, client.event_key("b1", "wip/a.jpg", 4, 123))
        self.assertNotEqual(key, client.event_key("b1", "wip/a.jpg", 5, 123))
        self.assertTrue(server.INGEST_KEY.match(key))
        rv = client.Review("b1", "B", url=self.ingest_url, media=str(self.media), append=True)
        self.assertTrue(rv.step("wip", image=str(img), key=key))
        self.assertTrue(rv.step("wip", image=str(img), key=key), "a duplicate is delivered, not an error")
        self.assertTrue(rv.step("wip", image=str(img), key="bad key"), "a malformed key is left out, the step goes")
        self.assertEqual(len(self.steps()), 2)
        fake = FakeIngest()
        self.addCleanup(fake.stop)
        rv = client.Review("b9", "B", url=fake.url, media=str(self.media), append=True)
        rv.step("wip", image=str(img), key=key)
        rv.step("wip", image=str(img))
        rv.render("r", image=str(img), key="k-render-1")
        got = [{k.lower(): v for k, v in h.items()}.get(KEY.lower()) for h in fake.headers]
        self.assertEqual(got, [None, key, None, "k-render-1"], "build, keyed step, plain step, keyed render")


class TestServerUp(TmpDirCase, unittest.TestCase):
    def test_probe(self):
        self.assertFalse(client.server_up(f"http://127.0.0.1:{free_port()}", timeout=0.5))
        self.assertFalse(client.server_up("off"))
        fake = FakeIngest()                            # answers POST only: GET is an HTTP error, but it is up
        self.addCleanup(fake.stop)
        self.assertTrue(client.server_up(fake.url))


class TestVideoRetryKeepsTheProxy(ServerCase):
    def patch_ffmpeg(self):
        made = []

        def fake(kind):
            def run(src, out, *a):
                made.append(kind)
                with open(out, "wb") as f:
                    f.write(kind.encode() + b"-bytes")
                return out
            return run
        for name, kind in (("make_video_poster", "poster"), ("make_video_proxy", "proxy")):
            p = mock.patch.object(client, name, fake(kind))
            p.start()
            self.addCleanup(p.stop)
        return made

    def test_a_failed_post_does_not_encode_again(self):
        made = self.patch_ffmpeg()
        mp4 = self.tmp / "q01t03_s21_v01.mp4"
        mp4.write_bytes(synth_mp4(1920, 1080))
        dead = f"http://127.0.0.1:{free_port()}"
        rv = client.Review("vid", "V", "clip", url=dead, media=str(self.media), announce=False)
        self.assertFalse(rv.video(str(mp4), "s21"))
        self.assertFalse(rv.video(str(mp4), "s21"))
        self.assertFalse(rv.video(str(mp4), "s21"))
        self.assertEqual(sorted(made), ["poster", "proxy"], "server down: ffmpeg ran once, not once per retry")
        names = sorted(os.listdir(self.media / "vid"))
        self.assertEqual(names, ["q01t03_s21_v01.mp4", "q01t03_s21_v01_720p.mp4", "q01t03_s21_v01_poster.jpg"],
                         "no -2/-3 copies pile up")
        rv.url = client.ingest_url(self.ingest_url)            # the server is back
        rv._quiet_until = 0.0
        self.assertTrue(rv.video(str(mp4), "s21", key=client.event_key("vid", "a", 1, 2)))
        self.assertEqual(len(made), 2)
        v = self.get_json("/api/builds/vid/videos")["videos"][0]
        self.assertEqual((v["proxy"], v["poster"]), ("vid/q01t03_s21_v01_720p.mp4", "vid/q01t03_s21_v01_poster.jpg"))
        # the file is rendered again: a new poster and proxy
        mp4.write_bytes(synth_mp4(1920, 1080, frames=96))
        self.assertTrue(rv.video(str(mp4), "s21"))
        self.assertEqual(len(made), 4)
        # a kept file that was removed from the media folder is made again
        os.remove(self.media / "vid" / "q01t03_s21_v01_720p.mp4")
        self.assertTrue(rv.video(str(mp4), "s21"))
        self.assertEqual(made.count("proxy"), 3)
        self.assertEqual(made.count("poster"), 2)


class TestWatcherServerDown(ServerCase):
    def make(self, up):
        out = self.tmp / "out" / "shk"
        now = time.time()
        for rel, data in (("q01t03/clips/q01t03_s21_h3_v01.mp4", synth_mp4(1920, 1080)),
                          ("characters/huy/wip/a.jpg", b"\xff\xd8\xff\xd9")):
            p = out / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            os.utime(p, (now - 100, now - 100))
        return watch.Watcher("shk", out_root=str(out), state_file=str(self.tmp / "st.json"), glb=False,
                             clock=lambda: now, registry={}, probe=lambda: up[0])

    def test_no_ffmpeg_while_the_server_is_down_and_no_doubled_step(self):
        made = []

        def fake(kind):
            def run(src, out, *a):
                made.append(kind)
                with open(out, "wb") as f:
                    f.write(b"x")
                return out
            return run
        up = [False]
        env = {"FILM_REVIEW_URL": f"http://127.0.0.1:{free_port()}", "FILM_REVIEW_MEDIA": str(self.media)}
        with mock.patch.dict(os.environ, env), mock.patch.object(watch.client, "make_video_poster", fake("poster")), \
                mock.patch.object(watch.client, "make_video_proxy", fake("proxy")), \
                mock.patch.object(watch.client, "TIMEOUT", 0.5), mock.patch.object(watch, "say", lambda m: None):
            w = self.make(up)
            for _ in range(4):
                r = w.scan()
            self.assertEqual(made, [], "server down: the mp4 waits, nothing is encoded")
            self.assertEqual((r["published"], r["pending"]), (0, 2))
            self.assertFalse((self.media / "shk-q01t03-video").exists(), "and nothing is copied for it")
            # the server comes up: both files go, the proxy is made once
            up[0] = True
            for rv in w.reviews.values():
                rv.url = client.ingest_url(self.ingest_url)
                rv._quiet_until = 0.0
            with mock.patch.dict(os.environ, {"FILM_REVIEW_URL": self.ingest_url}):
                r = w.scan()
                self.assertEqual((r["published"], r["pending"]), (2, 0))
                self.assertEqual(sorted(made), ["poster", "proxy"])
                # the answer of a POST was lost (state says "not published"): the retry is the same event
                for k in w.state["files"]:
                    w.state["files"][k][2] = False
                r = w.scan()
                self.assertEqual(r["published"], 2, "the retry is delivered ...")
        steps = self.get_json("/api/builds/shk-huy/steps")["steps"]
        self.assertEqual(len(steps), 1, "... and stored once (idempotency key)")
        self.assertEqual(len(self.get_json("/api/builds/shk-q01t03-video/videos")["videos"]), 1)
        self.assertEqual(sorted(made), ["poster", "proxy"], "and the proxy was not encoded again")

    def test_fake_reviews_get_no_key_and_count_as_up(self):
        log = []

        class RV:
            def step(self, label, **kw):
                log.append(kw)
                return True

            def video(self, path, label=None, **kw):
                log.append(kw)
                return True

            def done(self, m=None):
                return True
        up = [False]
        w = self.make(up)
        w.probe = None
        w.make_review = lambda *a: RV()
        w.scan()
        w.scan()
        self.assertEqual(len(log), 2)
        self.assertFalse([kw for kw in log if "key" in kw])


if __name__ == "__main__":
    unittest.main()
