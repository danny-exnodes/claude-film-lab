"""tools/review/ Video section (#82) and downloads (#106): the video event, legacy renders listed once, /api/videos,
/api/renders compatibility, client.video_meta / mp4_info / poster+proxy (fake ffmpeg; the real one when present on
POSIX), the fallback to `render` on an older server, ?dl=1 / ?download=1, the whole-build ZIP and the files API,
review.py publish-video / publish-image, up/down/status of the monitor and watchers (dry-run, fake process tables),
and the watcher's path rules (pipelines.json `watch`) with mp4s as video events. No Docker, no network."""
import io, json, os, shutil, struct, subprocess, sys, time, unittest, urllib.parse, zipfile
from pathlib import Path
from unittest import mock

import helpers
from helpers import REPO, TmpDirCase, load, run_main
from test_review import FakeIngest, ServerCase, client, free_port, review, server

sys.path.insert(0, str(REPO / "tools" / "review"))
watch = load("review/watch.py", "film_review_watch_v")
FFMPEG = shutil.which("ffmpeg") if os.name != "nt" else None


def box(typ, payload):
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def synth_mp4(width=1920, height=1080, fps=24, frames=48, moov_last=False):
    """A minimal mp4: ftyp, moov (mvhd, one video trak: tkhd, mdia: mdhd, hdlr vide, minf/stbl/stts), mdat."""
    scale = fps * 1000
    mvhd = box(b"mvhd", b"\0" * 4 + struct.pack(">IIII", 0, 0, 1000, int(frames / fps * 1000)) + b"\0" * 80)
    tkhd = box(b"tkhd", b"\0" * 4 + b"\0" * 72 + struct.pack(">II", width << 16, height << 16))
    mdhd = box(b"mdhd", b"\0" * 4 + struct.pack(">IIII", 0, 0, scale, frames * 1000) + b"\0" * 4)
    hdlr = box(b"hdlr", b"\0" * 4 + b"\0" * 4 + b"vide" + b"\0" * 12 + b"Video\0")
    stts = box(b"stts", b"\0" * 4 + struct.pack(">III", 1, frames, 1000))
    minf = box(b"minf", box(b"stbl", stts))
    trak = box(b"trak", tkhd + box(b"mdia", mdhd + hdlr + minf))
    moov = box(b"moov", mvhd + trak)
    ftyp = box(b"ftyp", b"isom\0\0\0\0isom")
    mdat = box(b"mdat", b"\0" * 64)
    return ftyp + (mdat + moov if moov_last else moov + mdat)


class TestVideoMeta(unittest.TestCase):
    def test_names_of_the_issue(self):
        m = client.video_meta("out/son-hai-kinh/q01t03/clips/q01t03_s64_h3_v05.mp4")
        self.assertEqual({k: m.get(k) for k in ("shot", "version", "engine", "video_kind")},
                         {"shot": "s64", "version": 5, "engine": "comfy-h3", "video_kind": "clip"})
        m = client.video_meta("out/son-hai-kinh/q01t03/renders3d/s21_v02/beauty.mp4")
        self.assertEqual({k: m.get(k) for k in ("shot", "version", "engine", "video_kind")},
                         {"shot": "s21", "version": 2, "engine": "blender", "video_kind": "render"})
        m = client.video_meta("out/son-hai-kinh/q01t03/renders3d/turntable-huy_v3/turntable.mp4")
        self.assertEqual({k: m.get(k) for k in ("asset", "version", "video_kind")},
                         {"asset": "huy", "version": 3, "video_kind": "turntable"})
        m = client.video_meta("out/son-hai-kinh/q01t03/renders/q01t03_draft_v03.mp4")
        self.assertEqual((m.get("video_kind"), m.get("version")), ("draft", 3))
        self.assertEqual(client.video_meta("renders/q01t03_final_v01.mp4")["video_kind"], "final")
        m = client.video_meta("out/shk/q01t03/renders3d/motion-than-long/walk.mp4")
        self.assertEqual((m.get("video_kind"), m.get("asset")), ("motion", "than-long"))
        m = client.video_meta("out/shk/q01t03/renders3d/motion-huy_v2/flap.mp4")
        self.assertEqual((m.get("video_kind"), m.get("asset"), m.get("version")), ("motion", "huy", 2))
        m = client.video_meta("out/shk/q01t03/renders3d/s05_v01/s05_playblast.mp4")
        self.assertEqual(m.get("video_kind"), "preview")
        self.assertEqual(client.video_meta("x/ep01_s03_seedance_v02.mp4")["engine"], "seedance")
        self.assertEqual(client.video_meta(None), {})

    def test_mp4_info(self):
        with helpers_tmp() as d:
            for last in (False, True):
                p = Path(d) / f"c{int(last)}.mp4"
                p.write_bytes(synth_mp4(1920, 1080, 24, 48, moov_last=last))
                self.assertEqual(client.mp4_info(str(p)), {"duration": 2.0, "width": 1920, "height": 1080,
                                                           "fps": 24.0, "frames": 48})
            p = Path(d) / "bad.mp4"
            p.write_bytes(b"not an mp4")
            self.assertIsNone(client.mp4_info(str(p)))
            self.assertIsNone(client.mp4_info(str(Path(d) / "missing.mp4")))

    def test_engine_slug_and_source(self):
        self.assertEqual(client._engine_slug("comfy:h3-i2v"), "comfy-h3")
        self.assertEqual(client._engine_slug("blender CYCLES"), "blender")
        self.assertEqual(client._engine_slug("My Engine"), "my-engine")
        with helpers_tmp() as d:
            mp4 = Path(d) / "a.mp4"
            mp4.write_bytes(b"x")
            (Path(d) / "a.mp4.json").write_text(json.dumps({
                "workflow": "h3-i2v", "model": "minimax_h3.safetensors", "seed": 7, "req": "r-1", "prompt_id": "p1",
                "gpu_seconds": 151.2, "prompt": "secret prompt", "output": "D:\\lab\\out\\a.mp4",
                "graph": {"1": {}}}), encoding="utf-8")
            src = client.video_source(str(mp4), {"shot3d": "D:\\lab\\projects\\p\\shots3d\\s21.json", "vo": "lời",
                                                 "Bad Key": 1, "obj": {"x": 1}})
        self.assertEqual(src, {"workflow": "h3-i2v", "model": "minimax_h3.safetensors", "seed": 7, "req": "r-1",
                               "prompt_id": "p1", "gpu_seconds": 151.2, "shot3d": "s21.json", "vo": "lời"})


class helpers_tmp:
    def __enter__(self):
        import tempfile
        self.d = tempfile.mkdtemp(prefix="film-test-")
        return self.d

    def __exit__(self, *a):
        shutil.rmtree(self.d, ignore_errors=True)


@unittest.skipIf(os.name == "nt", "the fake ffmpeg is a POSIX script")
class TestPosterProxy(TmpDirCase, unittest.TestCase):
    def fake_ffmpeg(self):
        script = self.tmp / "ffmpeg"
        log = self.tmp / "ffmpeg.log"
        script.write_text("#!" + sys.executable + "\nimport sys, json\n"
                          f"open({str(log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                          "open(sys.argv[-1], 'wb').write(b'out')\n", encoding="utf-8")
        script.chmod(0o755)
        return script, log

    def test_poster_and_proxy_with_a_fake_ffmpeg(self):
        script, log = self.fake_ffmpeg()
        fake = FakeIngest()
        self.addCleanup(fake.stop)
        mp4 = self.tmp / "q01t03_s21_h3_v02.mp4"
        mp4.write_bytes(synth_mp4(1920, 1080))
        env = {"FILM_REVIEW_URL": fake.url, "FILM_REVIEW_MEDIA": str(self.tmp / "media"), "FILM_FFMPEG": str(script)}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("FILM_REVIEW_PROXY", None)
            self.assertTrue(client.Review("v1", announce=False).video(str(mp4), "H3"))
            with mock.patch.dict(os.environ, {"FILM_REVIEW_PROXY": "off"}):
                self.assertTrue(client.Review("v2", announce=False).video(str(mp4), "H3"))
        calls = [json.loads(x) for x in log.read_text().splitlines()]
        self.assertEqual(len(calls), 3, "poster + proxy, then a poster only")
        poster, proxy = calls[0], calls[1]
        self.assertIn("scale=640:-2", poster)
        self.assertEqual(poster[poster.index("-ss") + 1], "1.000", "the middle frame")
        self.assertIn("scale=-2:720", proxy)
        self.assertEqual(proxy[proxy.index("-c:v") + 1], "libx264", "CPU encoder")
        self.assertFalse([a for a in proxy if "nvenc" in a or "hwaccel" in a or "cuda" in a])
        ev = fake.of("video")[0]
        self.assertEqual((ev["poster"], ev["proxy"]), ("v1/q01t03_s21_h3_v02_poster.jpg",
                                                       "v1/q01t03_s21_h3_v02_720p.mp4"))
        self.assertEqual((ev["width"], ev["height"], ev["fps"], ev["frames"], ev["duration"]),
                         (1920, 1080, 24.0, 48, 2.0))
        self.assertEqual((ev["shot"], ev["version"], ev["engine"], ev["video_kind"]), ("s21", 2, "comfy-h3", "clip"))
        self.assertNotIn("proxy", fake.of("video")[1])

    def test_without_ffmpeg_the_video_still_goes(self):
        fake = FakeIngest()
        self.addCleanup(fake.stop)
        mp4 = self.tmp / "a.mp4"
        mp4.write_bytes(synth_mp4())
        with mock.patch.dict(os.environ, {"FILM_REVIEW_URL": fake.url, "FILM_REVIEW_MEDIA": str(self.tmp / "m"),
                                          "FILM_FFMPEG": "off"}):
            self.assertTrue(client.Review("v", announce=False).video(str(mp4)))
        self.assertNotIn("poster", fake.of("video")[0])

    @unittest.skipIf(FFMPEG is None, "no ffmpeg on PATH")
    def test_real_ffmpeg_makes_a_720p_proxy_and_a_poster(self):
        src = self.tmp / "tall.mp4"
        r = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "testsrc=size=1280x1080:rate=24", "-t", "2", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                            "-preset", "ultrafast", str(src)], capture_output=True, timeout=120)
        if r.returncode:
            self.skipTest("this ffmpeg cannot encode libx264")
        info = client.mp4_info(str(src))
        self.assertEqual((info["width"], info["height"]), (1280, 1080))
        with mock.patch.dict(os.environ, {"FILM_FFMPEG": FFMPEG}):
            out = client.make_video_proxy(str(src), str(self.tmp / "p.mp4"))
            poster = client.make_video_poster(str(src), str(self.tmp / "p.jpg"), info["duration"])
        self.assertEqual(client.mp4_info(out)["height"], 720)
        self.assertEqual(client.image_size(poster)[0], 640)


class TestFallbackAndHook(TmpDirCase, unittest.TestCase):
    def test_an_old_server_gets_a_render(self):
        """A v1.2 server answers 400 unknown event type 'video': the same file goes as a render."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        events = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                ev = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                events.append(ev)
                bad = ev["type"] in ("video", "mark")
                body = json.dumps({"error": f"unknown event type {ev['type']!r}"} if bad else {"ok": True}).encode()
                self.send_response(400 if bad else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        mp4 = self.tmp / "s21.mp4"
        mp4.write_bytes(synth_mp4(640, 360))
        with mock.patch.dict(os.environ, {"FILM_REVIEW_URL": f"http://127.0.0.1:{httpd.server_address[1]}",
                                          "FILM_REVIEW_MEDIA": str(self.tmp / "m"), "FILM_FFMPEG": "off"}), \
                mock.patch("sys.stderr"):
            self.assertTrue(client.Review("old", "Old", "clip").video(str(mp4), "s21 v1"))
        self.assertEqual([e["type"] for e in events], ["build", "video", "render"])
        self.assertEqual((events[2]["video"], events[2]["label"], events[2]["duration"]),
                         ("old/s21.mp4", "s21 v1", 2.0))

    def test_job_hook_routes_mp4_to_video_and_images_to_render(self):
        fake = FakeIngest()
        self.addCleanup(fake.stop)
        mp4 = self.tmp / "renders3d" / "turntable-huy_v3" / "turntable.mp4"
        mp4.parent.mkdir(parents=True)
        mp4.write_bytes(synth_mp4(1280, 720))
        png = self.tmp / "first.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 30)
        with mock.patch.dict(os.environ, {"FILM_REVIEW_URL": fake.url, "FILM_REVIEW_MEDIA": str(self.tmp / "m"),
                                          "FILM_FFMPEG": "off"}):
            hook = client.job_hook("shk-huy", "blender", "render", tags={"kind": "turntable", "subject": "huy"})
            hook.start("tt")
            hook.finish([{"label": "turntable", "video": str(mp4), "image": str(png), "fps": 24, "frames": 48,
                          "engine": "blender EEVEE"}, {"label": "still", "image": str(png)}])
        self.assertEqual([e["type"] for e in fake.events if e["type"] != "job"], ["build", "video", "render", "done"])
        v = fake.of("video")[0]
        self.assertEqual((v["video"], v["label"], v["poster"], v["video_kind"], v["asset"], v["engine"]),
                         ("shk-huy/turntable.mp4", "turntable", "shk-huy/first.png", "turntable", "huy", "blender"))
        self.assertEqual(fake.of("render")[0]["image"], "shk-huy/first.png")


class VideoServerCase(ServerCase):
    def seed_videos(self):
        d = self.media / "shk-q01t03-video"
        d.mkdir()
        for n in ("q01t03_s21_h3_v01.mp4", "q01t03_s21_h3_v02.mp4", "p.jpg", "q01t03_s22_h3_v01.mp4"):
            (d / n).write_bytes(b"x")
        bid = "shk-q01t03-video"
        self.ok({"type": "build", "build": bid, "kind": "clip", "project": "shk",
                 "tags": {"project": ["shk"], "episode": ["q01t03"]}, "folder": "q01t03/video"})
        for name, ver in (("q01t03_s21_h3_v01.mp4", 1), ("q01t03_s21_h3_v02.mp4", 2)):
            self.ok({"type": "video", "build": bid, "label": name[:-4], "video": f"{bid}/{name}", "shot": "s21",
                     "version": ver, "engine": "comfy-h3", "video_kind": "clip", "poster": f"{bid}/p.jpg",
                     "width": 1280, "height": 720, "fps": 24, "duration": 5.1, "status": "done",
                     "source": {"workflow": "h3-i2v", "seed": 7}})
        # a legacy render (published before #82) and the same file once more as a video row: listed once
        self.ok({"type": "render", "build": bid, "label": "old s22", "video": f"{bid}/q01t03_s22_h3_v01.mp4",
                 "engine": "comfy:h3-i2v", "duration": 5.0})
        old = self.media / "turntable-huy"
        old.mkdir()
        (old / "tt.mp4").write_bytes(b"x")
        self.ok({"type": "build", "build": "turntable-huy", "kind": "render", "tags": {"kind": ["turntable"]}})
        self.ok({"type": "render", "build": "turntable-huy", "label": "turntable", "video": "turntable-huy/tt.mp4"})


class TestVideoApi(VideoServerCase):
    def test_video_event_validation_and_upsert(self):
        self.seed_videos()
        bid = "shk-q01t03-video"
        for bad in ({"type": "video", "build": bid, "label": "x"},
                    {"type": "video", "build": bid, "label": "x", "video": "other/x.mp4"},
                    {"type": "video", "build": bid, "label": "x", "video": f"{bid}/x.mp4", "video_kind": "movie"},
                    {"type": "video", "build": bid, "label": "x", "video": f"{bid}/x.mp4", "shot": "21"},
                    {"type": "video", "build": bid, "label": "x", "video": f"{bid}/x.mp4", "status": "ok"},
                    {"type": "video", "build": bid, "label": "x", "video": f"{bid}/x.mp4", "progress": 2},
                    {"type": "video", "build": bid, "label": "x", "video": f"{bid}/x.mp4", "version": 10000},
                    {"type": "video", "build": bid, "label": "x", "video": f"{bid}/x.mp4", "engine": "Comfy H3"},
                    {"type": "video", "build": bid, "label": "x", "video": f"{bid}/x.mp4", "source": {f"k{i}": "y" * 150 for i in range(40)}},
                    {"type": "video", "build": bid, "label": "x", "video": f"{bid}/x.mp4", "fps": -1},
                    {"type": "video", "build": bid, "label": "x", "video": f"{bid}/x.mp4", "colour": "red"}):
            self.assertEqual(self.post(bad)[0], 400, bad)
        self.ok({"type": "video", "build": bid, "label": "v2 again", "video": f"{bid}/q01t03_s21_h3_v02.mp4",
                 "status": "approved", "source": {"prompt": "C:\\Users\\me\\secret\\p.txt"}})
        rows = [v for v in self.get_json(f"/api/builds/{bid}")["videos"] if v["version"] is None or True]
        same = [v for v in rows if v["video"].endswith("_v02.mp4")]
        self.assertEqual(len(same), 1, "the same file again: one row")
        self.assertEqual((same[0]["label"], same[0]["status"]), ("v2 again", "approved"))
        self.assertEqual(same[0]["source"], {"prompt": "p.txt"}, "source text is scrubbed")
        b = self.get_json(f"/api/builds/{bid}")["build"]
        self.assertEqual((b["videos"], b["renders"], b["thumb"]), (2, 1, f"{bid}/p.jpg"))

    def test_videos_api_filters_and_legacy_rows(self):
        self.seed_videos()
        rows = self.get_json("/api/videos")["videos"]
        files = [r["video"] for r in rows]
        self.assertEqual(len(files), len(set(files)), "a file is listed once")
        self.assertEqual(len(rows), 4)
        legacy = {r["video"]: r for r in rows if r["legacy"]}
        self.assertEqual(set(legacy), {"shk-q01t03-video/q01t03_s22_h3_v01.mp4", "turntable-huy/tt.mp4"})
        s22 = legacy["shk-q01t03-video/q01t03_s22_h3_v01.mp4"]
        self.assertEqual((s22["shot"], s22["version"], s22["engine"], s22["video_kind"], s22["episode"]),
                         ("s22", 1, "comfy-h3", "clip", "q01t03"))
        self.assertEqual(legacy["turntable-huy/tt.mp4"]["video_kind"], "turntable")
        self.assertEqual([r["version"] for r in self.get_json("/api/videos?shot=s21")["videos"]], [2, 1],
                         "newest version first within a shot")
        self.assertEqual(len(self.get_json("/api/videos?project=shk&episode=q01t03")["videos"]), 3)
        self.assertEqual(len(self.get_json("/api/videos?build=turntable-huy")["videos"]), 1)
        self.assertEqual(len(self.get_json("/api/videos?kind=turntable")["videos"]), 1)
        self.assertEqual(self.get("/api/videos?shot=%3Cs%3E")[0], 400)
        lib = self.get_json("/api/renders")["renders"]
        vids = [r for r in lib if r.get("video_row")]
        self.assertEqual(len(vids), 2, "video rows in the render shape (the timeline library)")
        self.assertTrue(all(str(r["id"]).startswith("v") and r["video"] for r in vids))
        self.assertEqual(len([r for r in lib if r["video"] == "shk-q01t03-video/q01t03_s22_h3_v01.mp4"]), 1)


class TestDownloadsAndZip(VideoServerCase):
    def test_dl_and_download_give_an_attachment(self):
        name = "Huỷ bản 1.mp4" if os.name == "nt" else 'Huỷ "bản" 1.mp4'
        d = self.media / "b1"
        (d / name).write_bytes(b"0123456789")
        url = "/media/b1/" + urllib.parse.quote(name)
        code, h, _ = self.get(url)
        self.assertEqual(code, 200)
        self.assertNotIn("content-disposition", h, "plain links play inline")
        for q in ("?dl=1", "?download=1", "?dl"):
            code, h, body = self.get(url + q)
            self.assertEqual((code, body), (200, b"0123456789"), q)
            cd = h["content-disposition"]
            self.assertTrue(cd.startswith('attachment; filename="'), cd)
            ascii_name = cd.split('filename="', 1)[1].split('"', 1)[0]
            self.assertRegex(ascii_name, r"^[A-Za-z0-9._-]+$")
            self.assertIn("filename*=UTF-8''" + urllib.parse.quote(name, safe=""), cd)
            self.assertNotRegex(cd, r"[\r\n]")
            self.assertEqual(cd.count('"'), 2)
        self.assertNotIn("content-disposition", self.get(url + "?dl=0")[1])
        code, h, body = self.get(url + "?dl=1", headers={"Range": "bytes=2-4"})
        self.assertEqual((code, body), (206, b"234"))
        self.assertIn("attachment", h["content-disposition"])
        code, h, _ = self.request("HEAD", url + "?download=1")
        self.assertEqual(code, 200)
        self.assertIn("attachment", h["content-disposition"])

    def test_files_api_and_zip(self):
        self.seed_videos()
        bid = "shk-q01t03-video"
        (self.media / bid / ".hidden.png").write_bytes(b"x")
        (self.media / bid / "notes.txt").write_bytes(b"x")
        (self.media / bid / "sub").mkdir()
        (self.media / bid / "sub" / "a.glb").write_bytes(b"glb")
        f = self.get_json(f"/api/builds/{bid}/files")
        paths = [x["path"] for x in f["files"]]
        self.assertEqual(paths, [f"{bid}/p.jpg", f"{bid}/q01t03_s21_h3_v01.mp4", f"{bid}/q01t03_s21_h3_v02.mp4",
                                 f"{bid}/q01t03_s22_h3_v01.mp4", f"{bid}/sub/a.glb"])
        self.assertEqual({x["type"] for x in f["files"]}, {"image", "video", "model"})
        self.assertEqual(f["total"], 7)
        code, h, body = self.get(f"/api/builds/{bid}/zip")
        self.assertEqual(code, 200)
        self.assertEqual(h["content-type"], "application/zip")
        self.assertIn(f'filename="{bid}.zip"', h["content-disposition"])
        names = zipfile.ZipFile(io.BytesIO(body)).namelist()
        self.assertEqual(names, paths, "exactly the media files, no dot files, no other types")
        self.assertEqual(zipfile.ZipFile(io.BytesIO(body)).read(f"{bid}/sub/a.glb"), b"glb")
        self.assertEqual(self.get("/api/builds/nope/zip")[0], 404)
        self.assertEqual(self.get("/api/builds/nope/files")[0], 404)
        self.app.zip_max = 3
        code, _, body = self.get(f"/api/builds/{bid}/zip")
        self.assertEqual(code, 413)
        self.assertEqual(json.loads(body)["total"], 7)
        self.app.zip_max = 10 ** 9
        for _ in range(server.MAX_ZIPS):
            self.app.zips.acquire()
        try:
            code, h, _ = self.get(f"/api/builds/{bid}/zip")
            self.assertEqual((code, h["retry-after"]), (503, "30"))
        finally:
            for _ in range(server.MAX_ZIPS):
                self.app.zips.release()
        self.assertEqual(self.request("POST", f"/api/builds/{bid}/zip", b"")[0], 405)

    def raw_get(self, path):
        """Every byte the server sends for a GET (headers + body) until it closes or resets the connection."""
        import socket
        s = socket.create_connection(("127.0.0.1", self.app.public_port), timeout=5)
        data = b""
        try:
            s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
            while True:
                try:
                    chunk = s.recv(65536)
                except (ConnectionResetError, ConnectionAbortedError):
                    break
                if not chunk:
                    break
                data += chunk
        finally:
            s.close()
        return data

    def test_zip_with_an_unreadable_file_or_a_broken_read(self):
        # #122: a file locked/deleted after the listing must not append a JSON 500 inside the 200 zip stream
        bid = "b1"
        for n in ("a.png", "b.png", "c.png"):
            (self.media / bid / n).write_bytes(n.encode() * 10)
        self.ok({"type": "build", "build": bid})
        real_open = open

        def locked(path, *a, **k):
            if str(path).endswith("b.png"):
                raise PermissionError(13, "locked", str(path))
            return real_open(path, *a, **k)
        with mock.patch("builtins.open", locked):
            code, _, body = self.get(f"/api/builds/{bid}/zip")
        self.assertEqual(code, 200)
        z = zipfile.ZipFile(io.BytesIO(body))
        self.assertEqual(z.namelist(), [f"{bid}/a.png", f"{bid}/c.png", f"{bid}/_MISSING.txt"])
        self.assertIn(f"{bid}/b.png", z.read(f"{bid}/_MISSING.txt").decode())

        class Broken(io.BytesIO):
            def read(self, *a):
                raise OSError(5, "I/O error")

        def broken(path, *a, **k):
            return Broken() if str(path).endswith("b.png") else real_open(path, *a, **k)
        with mock.patch("builtins.open", broken):
            raw = self.raw_get(f"/api/builds/{bid}/zip")
        self.assertTrue(raw.startswith(b"HTTP/1.") and b" 200 " in raw.split(b"\r\n", 1)[0], raw[:80])
        self.assertEqual(raw.count(b"HTTP/1."), 1, "no second status line inside the zip")
        self.assertNotIn(b"server error", raw)
        with self.assertRaises(zipfile.BadZipFile, msg="a cut zip never opens as a valid zip missing a file"):
            zipfile.ZipFile(io.BytesIO(raw.split(b"\r\n\r\n", 1)[1]))
        with mock.patch.object(server, "zip_deadline", lambda total: -1.0):     # over the total time limit at once
            raw = self.raw_get(f"/api/builds/{bid}/zip")
        self.assertEqual(raw.count(b"HTTP/1."), 1)
        self.assertNotIn(b"server error", raw)
        with self.assertRaises(zipfile.BadZipFile):
            zipfile.ZipFile(io.BytesIO(raw.split(b"\r\n\r\n", 1)[1]))
        self.assertGreaterEqual(server.zip_deadline(0), server.ZIP_MIN_SECONDS)
        self.assertEqual(server.zip_deadline(10 * server.ZIP_MIN_RATE * server.ZIP_MIN_SECONDS),
                         10 * server.ZIP_MIN_SECONDS)
        self.assertEqual(self.get(f"/api/builds/{bid}/files")[0], 200, "the server still answers")

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_zip_never_follows_links(self):
        bid = "b1"
        (self.media / bid / "ok.png").write_bytes(b"x")
        os.symlink(self.tmp / "secret.txt", self.media / bid / "link.png")
        self.ok({"type": "build", "build": bid})
        names = zipfile.ZipFile(io.BytesIO(self.get(f"/api/builds/{bid}/zip")[2])).namelist()
        self.assertEqual(names, [f"{bid}/ok.png"])


class TestPublishCli(TmpDirCase, unittest.TestCase):
    def test_publish_image_and_video_flags(self):
        fake = FakeIngest()
        self.addCleanup(fake.stop)
        png = self.tmp / "sheet.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 3840, 2160) + b"\0" * 20)
        mp4 = self.tmp / "q01t03_s21_v03.mp4"
        mp4.write_bytes(synth_mp4(1280, 720))
        env = {"FILM_REVIEW_URL": fake.url, "FILM_REVIEW_MEDIA": str(self.tmp / "media"), "FILM_FFMPEG": "off"}
        with mock.patch.dict(os.environ, env):
            code, out, err = run_main(review.main, ["publish-image", str(png), "--build", "sheets", "--label", "Sheet 4K",
                                                    "--asset", "huy", "--pipeline-step", "concept",
                                                    "--folder", "q01t03/concept"])
            self.assertEqual(code, 0, err)
            self.assertIn("3840x2160", out)
            code, out, err = run_main(review.main, ["publish-video", str(mp4), "--build", "vids", "--label", "s21 v3",
                                                    "--engine", "seedance", "--asset", "huy", "--source", "seed=42",
                                                    "--source", "workflow=i2v", "--open"])
            self.assertEqual(code, 0, err)
            for bad in (["publish-image", str(self.tmp / "no.png"), "--build", "x", "--label", "y"],
                        ["publish-image", str(mp4), "--build", "x", "--label", "y"],
                        ["publish-image", str(png), "--build", "x", "--label", "y", "--folder", "A/B"],
                        ["publish-video", str(mp4), "--build", "x", "--label", "y", "--shot", "21"],
                        ["publish-video", str(mp4), "--build", "x", "--label", "y", "--video-kind", "movie"]):
                self.assertEqual(run_main(review.main, bad)[0], 2, bad)
        b = fake.of("build")[0]
        self.assertEqual((b["build"], b["kind"], b["folder"], b["asset"], b["pipeline_step"]),
                         ("sheets", "image", "q01t03/concept", "huy", "concept"))
        st = fake.of("step")[0]
        self.assertEqual((st["image"], st["original"], st["width"], st["height"]),
                         ("sheets/sheet.png", "sheets/sheet.png", 3840, 2160))
        self.assertEqual((st["asset"], st["pipeline_step"]), ("huy", "concept"))
        v = fake.of("video")[0]
        self.assertEqual((v["shot"], v["version"], v["engine"], v["asset"], v["width"], v["source"]),
                         ("s21", 3, "seedance", "huy", 1280, {"seed": 42, "workflow": "i2v"}))
        self.assertEqual(fake.types().count("done"), 1, "--open leaves the video build open")

    def test_publish_video_link_is_a_hard_link(self):
        """#106: --link puts a hard link in the media folder (a 2.8 GB final is not copied); without it a copy."""
        fake = FakeIngest()
        self.addCleanup(fake.stop)
        media = self.tmp / "media"
        a, b = self.tmp / "final_v01.mp4", self.tmp / "final_v02.mp4"
        a.write_bytes(synth_mp4(1280, 720))
        b.write_bytes(synth_mp4(1280, 720, frames=72))
        env = {"FILM_REVIEW_URL": fake.url, "FILM_REVIEW_MEDIA": str(media), "FILM_FFMPEG": "off"}
        with mock.patch.dict(os.environ, env):
            code, out, err = run_main(review.main, ["publish-video", str(a), "--build", "fin", "--label", "v1", "--link"])
            self.assertEqual(code, 0, err)
            self.assertIn("hard link: no extra space", out)
            code, out, err = run_main(review.main, ["publish-video", str(b), "--build", "fin", "--label", "v2"])
            self.assertEqual(code, 0, err)
            self.assertNotIn("hard link", out)
            with mock.patch.object(client.os, "link", side_effect=OSError("EXDEV")):     # another drive: copied
                c = self.tmp / "final_v03.mp4"
                c.write_bytes(synth_mp4(1280, 720, frames=96))
                code, out, err = run_main(review.main, ["publish-video", str(c), "--build", "fin", "--label", "v3",
                                                        "--link"])
            self.assertEqual(code, 0, err)
            self.assertIn("copied: a hard link needs the same drive", out)
        self.assertTrue(os.path.samefile(a, media / "fin" / "final_v01.mp4"))
        self.assertEqual(os.stat(a).st_nlink, 2)
        self.assertFalse(os.path.samefile(b, media / "fin" / "final_v02.mp4"))
        self.assertEqual((media / "fin" / "final_v03.mp4").read_bytes(), c.read_bytes())
        self.assertEqual([v["video"] for v in fake.of("video")],
                         ["fin/final_v01.mp4", "fin/final_v02.mp4", "fin/final_v03.mp4"])

    def test_url_file_prints_a_download_link(self):
        """#106: review.py url --file <media path> -> <public url>/media/<path>?dl=1 (quoted), local without tunnel."""
        media = self.tmp / "media"
        (media / "sa-ban").mkdir(parents=True)
        (media / "sa-ban" / "sa ban_v01.mp4").write_bytes(b"x")
        (media / "_tags.json").write_text("{}")
        (self.tmp / "secret.txt").write_text("s")
        pub = ("https://lab.example.test", "ngrok")
        with mock.patch.dict(os.environ, {"FILM_REVIEW_MEDIA": str(media)}):
            with mock.patch.object(review, "current_url", lambda: pub):
                code, out, err = run_main(review.main, ["url", "--file", "sa-ban/sa ban_v01.mp4"])
                self.assertEqual((code, out.strip()), (0, "https://lab.example.test/media/sa-ban/sa%20ban_v01.mp4?dl=1"), err)
                code, out, _ = run_main(review.main, ["url", "--file", str(media / "sa-ban" / "sa ban_v01.mp4"),
                                                      "--file", "sa-ban\\sa ban_v01.mp4", "--inline"])
                self.assertEqual((code, out.split()), (0, ["https://lab.example.test/media/sa-ban/sa%20ban_v01.mp4"] * 2))
                for bad in ("sa-ban/../../secret.txt", str(self.tmp / "secret.txt"), "_tags.json", "sa-ban",
                            "sa-ban/missing.mp4", ""):
                    code, out, _ = run_main(review.main, ["url", "--file", bad])
                    self.assertEqual((code, out), (2, ""), bad)
                code, out, _ = run_main(review.main, ["url"])
                self.assertEqual((code, out.strip()), (0, pub[0]), "url without --file is unchanged")
            with mock.patch.object(review, "current_url", lambda: (None, None)):
                code, out, err = run_main(review.main, ["url", "--file", "sa-ban/sa ban_v01.mp4"])
                self.assertEqual((code, out.strip()), (1, "http://127.0.0.1:8790/media/sa-ban/sa%20ban_v01.mp4?dl=1"))
                self.assertIn("no public tunnel", err)
                code, out, err = run_main(review.main, ["url", "--file", "sa-ban/sa ban_v01.mp4", "--local"])
                self.assertEqual((code, err), (0, ""))

    def test_image_size(self):
        p = self.tmp / "a.jpg"
        p.write_bytes(b"\xff\xd8\xff\xe0" + struct.pack(">H", 16) + b"JFIF\0" + b"\0" * 9 +
                      b"\xff\xc0" + struct.pack(">HBHH", 17, 8, 1080, 1920) + b"\0" * 10)
        self.assertEqual(client.image_size(str(p)), (1920, 1080))
        w = self.tmp / "a.webp"
        w.write_bytes(b"RIFF\0\0\0\0WEBPVP8X" + b"\0" * 8 + (639).to_bytes(3, "little") + (359).to_bytes(3, "little"))
        self.assertEqual(client.image_size(str(w)), (640, 360))
        self.assertIsNone(client.image_size(str(self.tmp / "missing.png")))


class TestUpDownStatus(TmpDirCase, unittest.TestCase):
    def fake_out(self):
        out = self.tmp / "out"
        for d in ("son-hai-kinh/characters/huy", "demo/q01t03/renders3d/s01", "_review/media", ".git",
                  "empty", "notes/q01t03/docs", "clips-only/ep01/clips"):
            (out / d).mkdir(parents=True)
        (out / "file.txt").write_text("x")
        return out

    def test_watch_projects(self):
        out = self.fake_out()
        self.assertEqual(review.watch_projects(str(out)), ["clips-only", "demo", "son-hai-kinh"])
        self.assertEqual(review.watch_projects(str(self.tmp / "missing")), [])

    def test_up_dry_run_starts_monitor_and_watchers_by_default(self):
        out = self.fake_out()
        with mock.patch.object(review, "OUT", str(out)):
            code, text, err = run_main(review.main, ["up", "--no-ngrok", "--dry-run"])
            self.assertEqual(code, 0, err)
            t = text.replace("\\", "/")
            self.assertIn("tools/review/monitor.py", t)
            for p in ("son-hai-kinh", "demo", "clips-only"):
                self.assertIn(f"tools/review/watch.py {p}   # detached", t)
            code, text, _ = run_main(review.main, ["up", "--no-ngrok", "--dry-run", "--no-monitor", "--no-watch"])
            self.assertNotIn("monitor.py", text)
            self.assertNotIn("watch.py", text)
            code, text, _ = run_main(review.main, ["up", "--no-ngrok", "--dry-run", "--watch", "son-hai-kinh",
                                                   "--watch-episode", "q01t03"])
            t = text.replace("\\", "/")
            self.assertIn("watch.py son-hai-kinh --episode q01t03", t)
            self.assertNotIn("watch.py demo", t)
        self.assertEqual(run_main(review.main, ["up", "--dry-run", "--watch", "../x"])[0], 2)
        self.assertEqual(run_main(review.main, ["up", "--dry-run", "--watch-episode", "a/b"])[0], 2)

    def fake_procs(self):
        self.table = {}
        for p in (mock.patch.object(review, "process_info", lambda pid: self.table.get(int(pid)) if pid else None),
                  mock.patch.object(review, "pid_alive", lambda pid: int(pid) in self.table),
                  mock.patch.object(review, "MONITOR_PID", str(self.tmp / "monitor.pid")),
                  mock.patch.object(review, "NGROK_PID", str(self.tmp / "ngrok.pid")),
                  mock.patch.object(review, "CLOUDFLARED_PID", str(self.tmp / "cloudflared.pid")),
                  mock.patch.object(review, "TUNNEL_STATE", str(self.tmp / "tunnel.json")),
                  mock.patch.object(review, "STATE", str(self.tmp)),
                  mock.patch.object(review, "MONITOR_LOG", str(self.tmp / "monitor.log"))):
            p.start()
            self.addCleanup(p.stop)

    WATCH = {"name": "python3", "cmdline": "python3 /lab/tools/review/watch.py shk"}
    MON = {"name": "python3", "cmdline": "python3 /lab/tools/review/monitor.py"}

    def test_up_starts_watchers_and_down_stops_them(self):
        self.fake_procs()
        out = self.fake_out()
        self.table[300] = self.WATCH
        (self.tmp / "watch-demo.pid").write_text("300")             # already running: left alone
        with mock.patch.object(review, "OUT", str(out)), mock.patch.object(review.subprocess, "Popen") as popen, \
                mock.patch("sys.stdout"):
            popen.return_value.pid = 4242
            for p in review.up_watch_projects(review.argparse.Namespace(no_watch=False, watch=None)):
                review.start_watch(p)
        started = [c.args[0] for c in popen.call_args_list]
        self.assertEqual([c[2] for c in started], ["clips-only", "son-hai-kinh"])
        self.assertEqual((self.tmp / "watch-demo.pid").read_text(), "300")
        self.table.update({301: self.WATCH, 302: {"name": "chrome", "cmdline": "chrome"}})
        (self.tmp / "watch-son-hai-kinh.pid").write_text("301")
        (self.tmp / "watch-clips-only.pid").write_text("302")       # a reused pid: never killed
        with mock.patch.object(review, "kill") as kill, mock.patch.object(review.shutil, "which", return_value=None), \
                mock.patch("sys.stdout"):
            run_main(review.main, ["down", "--keep-watch"])
            kill.assert_not_called()
            run_main(review.main, ["down"])
        self.assertEqual(sorted(c.args[0] for c in kill.call_args_list), [300, 301])
        self.assertFalse(list(self.tmp.glob("watch-*.pid")), "every watcher pid file is gone")

    def test_status_lines(self):
        self.fake_procs()
        self.assertEqual(review.monitor_line(None, None), "monitor: NOT running -> python tools/review/review.py monitor")
        self.assertEqual(review.monitor_line(10, {"age": 1.2, "online": True}),
                         "monitor: running (pid 10) · server: live 1.2 s ago")
        self.assertIn("stale", review.monitor_line(10, {"age": 30, "online": False}))
        self.assertIn("no samples", review.monitor_line(10, {"age": None}))
        with mock.patch.object(review, "PUBLIC", f"http://127.0.0.1:{free_port()}"), \
                mock.patch.object(review, "container_media_mount", lambda: None), \
                mock.patch.object(review, "current_urls", lambda: []):
            code, text, _ = run_main(review.main, ["status"])
        self.assertEqual(code, 1)
        self.assertIn("monitor: NOT running -> python tools/review/review.py monitor", text)
        self.assertIn("watch: none -> python tools/review/review.py watch <project>", text)
        self.assertIn("running: monitor no, watch 0, tunnel none", text)

    def test_sys_js_names_the_fix(self):
        sysjs = (REPO / "tools" / "review" / "web" / "sys.js").read_text(encoding="utf-8")
        self.assertIn("review.py up", sysjs)
        self.assertIn("review.py monitor", sysjs)


class WatchCase(TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.rules = watch.load_rules()

    def cls(self, rel, episode=None):
        return watch.classify(rel, "shk", self.rules, episode)


class TestWatchRules(WatchCase):
    TABLE = [
        # path, build, asset, step, section, folder, video_kind
        ("q01t03/concepts/_edits/cu-nhu_e1_s1717.png", "shk-cu-nhu", "cu-nhu", "sua-concept", "concept",
         "_chung/sinh-vat/cu-nhu", None),
        ("q01t03/concepts/huy/huy_a_s1_v01.png", "shk-huy", "huy", "concept", "concept", "_chung/sinh-vat/huy", None),
        ("q01t03/concepts/huy_b_s2_v01.png", "shk-huy", "huy", "concept", "concept", "_chung/sinh-vat/huy", None),
        ("q01t03/concepts/creatures_c1_sheet.jpg", "shk-q01t03-concept", None, None, "concept", "q01t03/concept", None),
        ("q01t03/hunyuan3d-tests/_inputs/than-long_white.png", "shk-than-long", "than-long", "nen-trang", "sinh-vat",
         "_chung/sinh-vat/than-long", None),
        ("q01t03/hunyuan3d-tests/than-long/v2_input.png", "shk-than-long", "than-long", "nen-trang", "sinh-vat",
         "_chung/sinh-vat/than-long", None),
        ("q01t03/hunyuan3d-tests/than-long/raw_v02.glb", "shk-than-long", "than-long", "mesh", "sinh-vat",
         "_chung/sinh-vat/than-long", None),
        ("q01t03/hunyuan3d-tests/compare_ho-giao.jpg", "shk-q01t03-mesh", None, None, "sinh-vat", "q01t03/sinh-vat",
         None),
        ("q01t03/style-frames/sf01_thien-ngu_aux.png", "shk-thien-ngu", "thien-ngu", "style-frame", "boi-canh",
         "_chung/boi-canh/thien-ngu", None),
        ("q01t03/renders3d/turntable-huy_v3/turntable.mp4", "shk-huy", "huy", "turntable", "sinh-vat",
         "_chung/sinh-vat/huy", "turntable"),
        ("q01t03/renders3d/motion-than-long/walk.mp4", "shk-than-long", "than-long", "rig", "sinh-vat",
         "_chung/sinh-vat/than-long", "motion"),
        ("q01t03/renders3d/motion-huy_v2/flap.mp4", "shk-huy", "huy", "rig", "sinh-vat", "_chung/sinh-vat/huy",
         "motion"),
        ("q01t03/renders3d/location-ke-son_v3/beauty.mp4", "shk-ke-son", "ke-son", "anh-sang", "boi-canh",
         "_chung/boi-canh/ke-son", "render"),
        ("q01t03/renders3d/s21_v02/beauty.mp4", "shk-q01t03-s21", None, None, "shot", "q01t03/shot/s21", "render"),
        ("q01t03/renders3d/demo-than-long-flight/a.png", "shk-q01t03-demo-than-long-flight", None, None, "khac",
         "q01t03/khac/demo-than-long-flight", "render"),
        ("characters/huy/wip/a.png", "shk-huy", "huy", "chi-tiet", "sinh-vat", "_chung/sinh-vat/huy", None),
        ("characters/huy/wip/huy_lookdev_02.png", "shk-huy", "huy", "lookdev", "sinh-vat", "_chung/sinh-vat/huy",
         None),
        ("characters/huy/rig_walk.mp4", "shk-huy", "huy", "rig", "sinh-vat", "_chung/sinh-vat/huy", None),
        ("characters/huy/concept/huy_a_s1_v01.png", "shk-huy", "huy", "concept", "sinh-vat", "_chung/sinh-vat/huy",
         None),
        ("locations/ke-son/blockout_01.png", "shk-ke-son", "ke-son", "blockout", "boi-canh", "_chung/boi-canh/ke-son",
         None),
        ("locations/ke-son/grade_v2.png", "shk-ke-son", "ke-son", "grade", "boi-canh", "_chung/boi-canh/ke-son", None),
        ("q01t03/clips/q01t03_s64_h3_v02.mp4", "shk-q01t03-video", None, None, "video", "q01t03/video", "clip"),
        ("q01t03/renders/q01t03_draft_v03.mp4", "shk-q01t03-video", None, None, "video", "q01t03/video", None),
    ]

    def test_every_rule_row(self):
        for rel, bid, asset, step, section, folder, vk in self.TABLE:
            c = self.cls(rel)
            self.assertIsNotNone(c, rel)
            self.assertEqual((c["build"], c["asset"], c["step"], c["section"], c["folder"], c["video_kind"]),
                             (bid, asset, step, section, folder, vk), rel)
        for rel in ("q01t03/clips/q01t03_s22_contact.jpg", "q01t03/renders/sheet.png", "q01t03/renders3d/_peek.jpg",
                    "q01t03/ledger.csv", "assets/x.png"):
            self.assertIsNone(self.cls(rel), rel)
        self.assertEqual(self.cls("q01t03/hunyuan3d-tests/than-long/raw_v02.glb")["glb"], True)
        self.assertEqual(self.cls("characters/huy/wip/a.png")["label"], "wip/a")
        self.assertEqual(self.cls("q01t03/renders3d/s21_v02/beauty.mp4")["label"], "s21_v02/beauty")
        self.assertEqual(self.cls("q01t03/concepts/_edits/cu-nhu_e1_s1717.png")["label"], "_edits/cu-nhu_e1_s1717")

    def test_extra_rules_come_first(self):
        rules = watch.load_rules([{"match": r"^characters/(?P<asset>[^/]+)/special/", "pipeline": "creature-blender",
                                   "step": "retopo", "section": "sinh-vat", "kind": "model", "slug_folder": True},
                                  {"match": "(", "step": "x"}])
        c = watch.classify("characters/huy/special/a.png", "shk", rules)
        self.assertEqual(c["step"], "retopo")
        self.assertEqual(watch.classify("characters/huy/a.png", "shk", rules)["step"], "chi-tiet")


class FakeRV:
    def __init__(self, log, bid):
        self.log, self.bid = log, bid

    def step(self, label, **kw):
        self.log.append(("step", self.bid, label, kw))
        return True

    def video(self, path, label=None, **kw):
        self.log.append(("video", self.bid, label, kw))
        return True

    def render(self, label, **kw):
        self.log.append(("render", self.bid, label, kw))
        return True

    def done(self, message=None):
        return True

    def job(self, *a, **kw):
        return True


class TestWatcherRouting(WatchCase):
    def test_files_go_to_their_asset_step_and_videos(self):
        out = self.tmp / "out" / "shk"
        now = time.time()

        def touch(rel, data=b"x"):
            p = out / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            os.utime(p, (now - 100, now - 100))
        for rel in ("q01t03/concepts/_edits/huy_e1_s1.png", "q01t03/concepts/huy/huy_a_v01.png",
                    "q01t03/hunyuan3d-tests/huy/raw_v01.glb", "q01t03/hunyuan3d-tests/_inputs/huy_white.png",
                    "q01t03/renders3d/turntable-huy_v2/turntable.mp4", "q01t03/clips/q01t03_s21_h3_v01.mp4",
                    "q01t03/clips/q01t03_s21_contact.jpg", "characters/huy/wip/a.png", "characters/huy/raw.glb"):
            touch(rel)
        log = []
        w = watch.Watcher("shk", out_root=str(out), state_file=str(self.tmp / "st.json"), glb=False,
                          make_review=lambda bid, title, kind, tags: (log.append(("build", bid, kind, tags)),
                                                                      FakeRV(log, bid))[1],
                          clock=lambda: now, registry={})
        w.scan()
        w.scan()
        builds = {e[1]: e for e in log if e[0] == "build"}
        self.assertEqual(set(builds), {"shk-huy", "shk-q01t03-video"})
        self.assertEqual(builds["shk-huy"][2], "model", "the characters folder wins the asset build's kind")
        self.assertEqual(builds["shk-huy"][3]["stage"], "lookdev")
        steps = {(e[2], e[3].get("pipeline_step"), "glb" if "glb" in e[3] else "image") for e in log if e[0] == "step"}
        self.assertEqual(steps, {("_edits/huy_e1_s1", "sua-concept", "image"), ("huy/huy_a_v01", "concept", "image"),
                                 ("huy/raw_v01", "mesh", "glb"), ("_inputs/huy_white", "nen-trang", "image"),
                                 ("wip/a", "chi-tiet", "image")})
        vids = {(e[1], e[2], e[3].get("video_kind"), e[3].get("shot")) for e in log if e[0] == "video"}
        self.assertEqual(vids, {("shk-huy", "turntable-huy_v2/turntable", "turntable", None),
                                ("shk-q01t03-video", "q01t03_s21_h3_v01", "clip", None)})
        self.assertFalse([e for e in log if e[0] == "render"])

    def test_a_publish_glb_method_takes_rule_glbs(self):
        out = self.tmp / "out" / "shk"
        p = out / "q01t03" / "hunyuan3d-tests" / "huy" / "raw_v01.glb"
        p.parent.mkdir(parents=True)
        p.write_bytes(b"glb")
        now = time.time()
        os.utime(p, (now - 100, now - 100))
        got = []

        class W(watch.Watcher):
            def publish_glb(self, unit, path, label):
                got.append((unit.bid, os.path.basename(path), label, unit.cls["step"]))
                return True
        w = W("shk", out_root=str(out), state_file=str(self.tmp / "st.json"), glb=False,
              make_review=lambda *a: FakeRV([], a[0]), clock=lambda: now, registry={})
        w.scan()
        w.scan()
        self.assertEqual(got, [("shk-huy", "raw_v01.glb", "huy/raw_v01", "mesh")])

    def test_default_dirs(self):
        w = watch.Watcher("shk", out_root=str(self.tmp), state_file=str(self.tmp / "s.json"), registry={})
        self.assertEqual(w.dirs, ["characters", "locations", "*/renders3d", "*/concepts", "*/hunyuan3d-tests",
                                  "*/style-frames", "*/clips", "*/renders"])
        w = watch.Watcher("shk", episode="q01t03", out_root=str(self.tmp), state_file=str(self.tmp / "s.json"),
                          registry={})
        self.assertIn("q01t03/clips", w.dirs)


NODE = shutil.which("node")
WEB = REPO / "tools" / "review" / "web"
VIDEOS_TEST = r"""
import { groupVideos, videoTags, chapterOf, matchesFilters, parseVideoQuery } from '%s';
import { dlUrl, mediaUrl, fmtBytes } from '%s';
const rows = [
  { video: 'b/a.mp4', shot: 's21', engine: 'comfy-h3', video_kind: 'clip', version: 2 },
  { video: 'b/b.mp4', shot: 's03', engine: 'blender', video_kind: 'render', asset: 'huy' },
  { video: 'b/c.mp4', engine: 'blender', video_kind: 'turntable', asset: 'huy' },
  { video: 'b/d.mp4', shot: 's21', engine: 'blender', video_kind: 'render' },
];
const chapters = [{ id: 'c1', label: 'Mở đầu', shots: ['s01', 's12'] }, { id: 'c2', label: 'Giữa', shots: ['s13', 's30'] }];
console.log(JSON.stringify({
  byShot: groupVideos(rows, 'shot').map(([k, l, xs]) => [k, l, xs.map((x) => x.video)]),
  byChapter: groupVideos(rows, 'chapter', chapters).map(([k, l, xs]) => [k, l, xs.length]),
  none: groupVideos(rows, 'none')[0][2].length,
  tags: videoTags(rows[1]),
  ch: [chapterOf('s05', chapters)?.id, chapterOf('s21', chapters)?.id, chapterOf('s99', chapters), chapterOf(null, chapters)],
  filt: rows.filter((v) => matchesFilters(v, { engine: new Set(['blender']), shot: new Set(['s21']) })).map((v) => v.video),
  q: parseVideoQuery('project=son-hai-kinh&shot=s21&bad=1&build=b%%201'),
  dl: dlUrl('a b/Huỷ.mp4'), media: mediaUrl('a b/Huỷ.mp4'), bytes: [fmtBytes(512), fmtBytes(1536), fmtBytes(5 * 2 ** 30)],
}));
"""


@unittest.skipIf(NODE is None, "node is missing")
class TestVideosJs(unittest.TestCase):
    def test_pure_functions(self):
        src = VIDEOS_TEST % ((WEB / "videos.js").resolve().as_uri(), (WEB / "lib.js").resolve().as_uri())
        r = subprocess.run([NODE, "--input-type=module", "-e", src], capture_output=True, text=True, timeout=30,
                           encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["byShot"], [["s03", "S03", ["b/b.mp4"]], ["s21", "S21", ["b/a.mp4", "b/d.mp4"]],
                                         ["~", "Không có shot", ["b/c.mp4"]]])
        self.assertEqual(out["byChapter"], [["c1", "Mở đầu", 1], ["c2", "Giữa", 2], ["~", "Ngoài chương", 1]])
        self.assertEqual(out["none"], 4)
        self.assertEqual(out["tags"], {"engine": ["blender"], "kind": ["render"], "shot": ["s03"], "asset": ["huy"]})
        self.assertEqual(out["ch"], ["c1", "c2", None, None])
        self.assertEqual(out["filt"], ["b/d.mp4"])
        self.assertEqual(out["q"], {"project": "son-hai-kinh", "episode": "", "shot": "s21", "asset": "", "build": "b 1",
                                    "kind": ""})
        self.assertEqual(out["dl"], "/media/a%20b/Hu%E1%BB%B7.mp4?dl=1")
        self.assertEqual(out["media"], "/media/a%20b/Hu%E1%BB%B7.mp4")
        self.assertEqual(out["bytes"], ["512 B", "1.5 KB", "5.0 GB"])

    def test_download_buttons_are_wired(self):
        lib = (WEB / "lib.js").read_text(encoding="utf-8")
        self.assertIn("export function dlUrl(rel)", lib)
        self.assertIn("export function dlLink(rel, text", lib)
        self.assertIn("'video', 'mark'", lib)
        for js, needle in (("gallery.js", "⤓ Bản gốc"), ("gallery.js", "⤓ Tải ảnh"), ("timeline.js", "dlLink("),
                           ("videos.js", "dlLink(v.video"), ("files.js", "Tải cả build (zip"), ("asset.js", "dlLink("),
                           ("cards.js", "#/files/")):
            self.assertIn(needle, (WEB / js).read_text(encoding="utf-8"), js)


if __name__ == "__main__":
    unittest.main()
