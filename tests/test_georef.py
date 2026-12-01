"""tools/georef.py + tools/geo/ (#104): projections, the GeoTIFF/COG window reader, plan (offline), fetch against a
local fake server (never the real hosts), build (terrain.npz / region.npz / layout.json schemas, layer alignment,
cliff, erosion, quarry filter), credits, and a grep that no commercial map host appears in the code."""
import io, json, math, os, re, socket, struct, threading, unittest, urllib.parse, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

import helpers
from helpers import TmpDirCase, load, run_main

georef = load("georef.py", "film_georef")
from geo import proj, tiff as gtiff, sources as gsrc  # noqa: E402  (georef.py put tools/ on sys.path)

try:
    from PIL import Image, features
    LIBTIFF = features.check("libtiff")
except ImportError:            # tools/ci.sh --install brings Pillow
    Image, LIBTIFF = None, False
try:
    import scipy  # noqa: F401
except ImportError:
    scipy = None

LAT0, LON0 = 20.43, 105.85
SIZE_KM = 3.0


# --- a tiny GeoTIFF writer (test side) ---------------------------------------------------------------------------

def write_tiff(path, arr, tile=(32, 32), predictor=1, compress=True, scale=None, tie=None, epsg=4326, point=False,
               nodata=None, magic=42):
    a = np.asarray(arr)
    spp = 1 if a.ndim == 2 else a.shape[2]
    h, w = a.shape[:2]
    a3 = a.reshape(h, w, spp)
    dt = a.dtype
    bps = dt.itemsize
    fmt = 3 if dt.kind == "f" else 2 if dt.kind == "i" else 1
    tw, th = tile
    ta, td = -(-w // tw), -(-h // th)
    chunks = []
    for tr in range(td):
        for tc in range(ta):
            blk = np.zeros((th, tw, spp), dt)
            sub = a3[tr * th:(tr + 1) * th, tc * tw:(tc + 1) * tw]
            blk[:sub.shape[0], :sub.shape[1]] = sub
            if predictor == 2:
                d = blk.copy()
                d[:, 1:] = blk[:, 1:] - blk[:, :-1]
                raw = d.astype(dt.newbyteorder("<")).tobytes()
            elif predictor == 3:
                be = np.frombuffer(blk.astype(dt.newbyteorder(">")).tobytes(), np.uint8)
                planes = be.reshape(th, tw * spp, bps).transpose(0, 2, 1).reshape(th, -1, spp).astype(np.int16)
                d = planes.copy()
                d[:, 1:] = (planes[:, 1:] - planes[:, :-1]) % 256
                raw = d.astype(np.uint8).tobytes()
            else:
                raw = blk.astype(dt.newbyteorder("<")).tobytes()
            chunks.append(zlib.compress(raw) if compress else raw)
    n = len(chunks)
    tags = {256: (4, [w]), 257: (4, [h]), 258: (3, [bps * 8] * spp), 259: (3, [8 if compress else 1]),
            262: (3, [2 if spp == 3 else 1]), 277: (3, [spp]), 284: (3, [1]), 317: (3, [predictor]),
            322: (3, [tw]), 323: (3, [th]), 324: (4, [0] * n), 325: (4, [len(c) for c in chunks]), 339: (3, [fmt] * spp)}
    if scale:
        tags[33550] = (12, [scale[0], scale[1], 0.0])
        tags[33922] = (12, [0.0, 0.0, 0.0, tie[0], tie[1], 0.0])
        keys = [1, 1, 0, 3, 1024, 0, 1, 2 if epsg == 4326 else 1, 1025, 0, 1, 2 if point else 1,
                2048 if epsg == 4326 else 3072, 0, 1, epsg]
        tags[34735] = (3, keys)
    if nodata is not None:
        tags[42113] = (2, list(f"{nodata}\0".encode()))
    fmtc = {3: "H", 4: "I", 12: "d", 2: "B"}
    size = {3: 2, 4: 4, 12: 8, 2: 1}
    ifd_off = 8
    data_off = ifd_off + 2 + 12 * len(tags) + 4
    extra = bytearray()

    def build(chunk_base):
        ex = bytearray()
        entries = []
        for tag in sorted(tags):
            typ, vals = tags[tag]
            if tag == 324:
                offs, o = [], chunk_base
                for c in chunks:
                    offs.append(o)
                    o += len(c)
                vals = offs
            payload = struct.pack("<" + fmtc[typ] * len(vals), *vals)
            if len(payload) <= 4:
                entries.append(struct.pack("<HHI", tag, typ, len(vals)) + payload.ljust(4, b"\0"))
            else:
                entries.append(struct.pack("<HHII", tag, typ, len(vals), data_off + len(ex)))
                ex += payload
                if len(ex) % 2:
                    ex += b"\0"
        return entries, ex
    entries, extra = build(0)
    chunk_base = data_off + len(extra)
    entries, extra = build(chunk_base)
    out = struct.pack("<2sHI", b"II", magic, ifd_off) + struct.pack("<H", len(tags)) + b"".join(entries) + \
        struct.pack("<I", 0) + bytes(extra) + b"".join(chunks)
    Path(path).write_bytes(out)
    return [len(c) for c in chunks]


# --- fake hosts ---------------------------------------------------------------------------------------------------

class FakeHosts:
    """Serves files with HTTP Range, a STAC API and an Overpass endpoint on 127.0.0.1."""

    def __init__(self):
        self.files, self.json, self.log, self.bytes = {}, {}, [], 0
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                me.log.append(self.path)
                if u.path in me.files:
                    data = me.files[u.path]
                    rng = self.headers.get("Range")
                    if rng:
                        a, b = rng.split("=")[1].split("-")
                        a, b = int(a), min(int(b), len(data) - 1)
                        body = data[a:b + 1]
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}")
                    else:
                        body = data
                        self.send_response(200)
                    me.bytes += len(body)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if u.path in me.json:
                    obj = me.json[u.path]
                    body = json.dumps(obj(u) if callable(obj) else obj).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# --- synthetic area -------------------------------------------------------------------------------------------------

EQ = proj.LocalEquirect(LAT0, LON0)


def dem_height(x, y):
    """Two soft N-S ridges (250 m, at most ~46° like a 30 m DEM) either side of a wide valley at 5 m, plus a little
    noise (an incompressible file)."""
    noise = np.random.default_rng(5).uniform(-0.5, 0.5, np.shape(x))
    return 5.0 + 250.0 * np.exp(-((x - 900.0) / 220.0) ** 2) + 250.0 * np.exp(-((x + 900.0) / 220.0) ** 2) + noise


def wc_class(x, y):
    c = np.where(np.abs(x) < 700, 40, 10).astype(np.uint8)            # cropland in the valley, trees on the ridges
    c[np.abs(x) < 40] = 80                                              # river
    c[(x > -360) & (x < -240) & (np.abs(y) < 200)] = 50                 # village on the plain
    c[(x > 560) & (x < 660) & (y > 300) & (y < 600)] = 60               # bare quarry floor at the foot of the cliff
    return c


def latlon_raster(fn, step_deg, dtype, extent=0.1):
    lats = LAT0 + extent / 2 - np.arange(int(extent / step_deg)) * step_deg       # pixel centres, row 0 = north
    lons = LON0 - extent / 2 + np.arange(int(extent / step_deg)) * step_deg
    LON, LAT = np.meshgrid(lons, lats)
    x, y = EQ.to_xy(LAT, LON)
    return fn(x, y).astype(dtype), float(lons[0]), float(lats[0])


def osm_json():
    def ll(x, y):
        lat, lon = EQ.to_latlon(x, y)
        return {"lat": float(lat), "lon": float(lon)}
    lat_v, lon_v = EQ.to_latlon(-300.0, 0.0)
    return {"elements": [
        {"type": "way", "tags": {"waterway": "river", "name": "Sông Thử"},
         "geometry": [ll(500.0, y) for y in range(-1700, 1701, 200)]},
        {"type": "node", "tags": {"place": "village", "name": "Làng"}, "lat": float(lat_v), "lon": float(lon_v)},
        {"type": "way", "tags": {"highway": "track"}, "geometry": [ll(x, -500.0) for x in range(-500, 501, 100)]},
        {"type": "way", "tags": {"building": "yes"},
         "geometry": [ll(-310, 40), ll(-290, 40), ll(-290, 50), ll(-310, 50), ll(-310, 40)]},
    ]}


class GeoCase(TmpDirCase, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hosts = FakeHosts()
        cls.fix = Path(__import__("tempfile").mkdtemp(prefix="film-georef-"))
        dem, lon0, lat0 = latlon_raster(dem_height, 1 / 3600, np.float32)
        cls.dem_file = cls.fix / "dem.tif"
        write_tiff(cls.dem_file, dem, tile=(64, 64), predictor=3, scale=(1 / 3600, 1 / 3600), tie=(lon0, lat0),
                   point=True, nodata=-32767.0)
        wc, lon0w, lat0w = latlon_raster(wc_class, 1 / 3600, np.uint8)
        cls.wc_file = cls.fix / "wc.tif"
        write_tiff(cls.wc_file, wc, tile=(64, 64), predictor=2, scale=(1 / 3600, 1 / 3600),
                   tie=(lon0w - 0.5 / 3600, lat0w + 0.5 / 3600))
        u = proj.UTM(48, True)
        e0, n0 = [float(v) for v in u.to_en(LAT0, LON0)]
        ex = np.arange(400) * 10.0 + e0 - 2000
        ny = n0 + 2000 - np.arange(400) * 10.0
        E, N = np.meshgrid(ex, ny)
        rgb = np.stack([(E - E.min()) / 4000 * 200, (N - N.min()) / 4000 * 200, np.full(E.shape, 90.0)], -1)
        cls.s2_file = cls.fix / "s2.tif"
        write_tiff(cls.s2_file, rgb.astype(np.uint8), tile=(64, 64), predictor=2, scale=(10.0, 10.0),
                   tie=(e0 - 2005, n0 + 2005), epsg=32648)
        dem_name = gsrc.dem_tile(20, 105)
        cls.hosts.files[f"/dem/{dem_name}/{dem_name}.tif"] = cls.dem_file.read_bytes()
        cls.hosts.files["/wc/ESA_WorldCover_10m_2021_v200_N18E105_Map.tif"] = cls.wc_file.read_bytes()
        cls.hosts.files["/s2/visual.tif"] = cls.s2_file.read_bytes()
        s, w, n, e = gsrc.bbox_of(LAT0, LON0, SIZE_KM * 1000)
        big = [w - 0.05, s - 0.05, e + 0.05, n + 0.05]
        poly = [[[big[0], big[1]], [big[2], big[1]], [big[2], big[3]], [big[0], big[3]], [big[0], big[1]]]]

        def item(i, cloud, bbox=big, geom=poly):
            return {"id": i, "bbox": bbox, "geometry": {"type": "Polygon", "coordinates": geom},
                    "properties": {"eo:cloud_cover": cloud, "datetime": "2024-12-03T03:30:00Z", "proj:epsg": 32648},
                    "assets": {"visual": {"href": cls.hosts.url + "/s2/visual.tif"}}}
        small = [w + 0.001, s + 0.001, e - 0.001, n - 0.001]
        cls.items = [item("S2B_CLOUDY", 55.0), item("S2A_PARTIAL", 2.0, small,
                                                    [[[small[0], small[1]], [small[2], small[1]], [small[2], small[3]],
                                                      [small[0], small[3]], [small[0], small[1]]]]),
                     item("S2A_GOOD", 8.0)]
        cls.hosts.json["/stac/search"] = {"type": "FeatureCollection", "features": cls.items}
        cls.hosts.json["/stac/collections/sentinel-2-l2a/items/S2B_CLOUDY"] = cls.items[0]
        cls.hosts.json["/overpass"] = osm_json()

    @classmethod
    def tearDownClass(cls):
        cls.hosts.close()
        import shutil
        shutil.rmtree(cls.fix, ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {"FILM_GEOREF_DEM_URL": self.hosts.url + "/dem",
                                                "FILM_GEOREF_WORLDCOVER_URL": self.hosts.url + "/wc",
                                                "FILM_GEOREF_STAC_URL": self.hosts.url + "/stac",
                                                "FILM_GEOREF_OVERPASS_URL": self.hosts.url + "/overpass"})
        self.env.start()
        self.out = self.tmp / "georef" / "test-area"
        self.hosts.log.clear()

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def cli(self, *argv):
        return run_main(georef.main, [str(a) for a in argv])

    def where(self):
        return ["--center", f"{LAT0},{LON0}", "--size-km", SIZE_KM, "--ring-km", 6, "--out", self.out]

    def fetch_all(self):
        code, out, err = self.cli("fetch", *self.where(), "--yes")
        self.assertEqual(code, 0, out + err)
        return out

    def build(self, *extra):
        code, out, err = self.cli("build", "--out", self.out, "--grid", 64, *extra)
        self.assertEqual(code, 0, out + err)
        return out


def no_network():
    def refuse(*a, **k):
        raise AssertionError("network used")
    return mock.patch.object(socket.socket, "connect", refuse)


# --- tests ------------------------------------------------------------------------------------------------------

class TestProj(unittest.TestCase):
    def test_equirect_round_trip(self):
        p = proj.LocalEquirect(LAT0, LON0)
        x, y = p.to_xy(20.45, 105.83)
        lat, lon = p.to_latlon(x, y)
        self.assertAlmostEqual(float(lat), 20.45, places=10)
        self.assertAlmostEqual(float(lon), 105.83, places=10)
        self.assertEqual(p.to_xy(LAT0, LON0), (0.0, 0.0))

    def test_utm(self):
        self.assertEqual([proj.utm_zone(LAT0, LON0), proj.utm_zone(0, -0.1), proj.utm_zone(0, 0.0),
                          proj.utm_zone(0, 179.9)], [48, 30, 31, 60])
        u = proj.UTM(31)
        e, n = u.to_en(45.0, 3.0)
        self.assertAlmostEqual(float(e), 500000.0, places=6)               # central meridian
        self.assertAlmostEqual(float(n), 4982950.40, places=1)
        e, n = u.to_en(48.8582, 2.2945)                                     # a well-known landmark: 31U 448252 5411933
        self.assertLess(abs(float(e) - 448252) + abs(float(n) - 5411933), 2.0)
        v = proj.UTM.for_point(LAT0, LON0)
        self.assertEqual(v.epsg, 32648)
        for lat, lon in ((20.40, 105.80), (20.47, 105.92), (-33.9, 18.4)):
            w = proj.UTM.for_point(lat, lon)
            x, y = w.to_xy(lat + 0.01, lon - 0.013)
            la, lo = w.to_latlon(x, y)
            x2, y2 = w.to_xy(la, lo)
            self.assertLess(abs(float(x2 - x)) + abs(float(y2 - y)), 0.001)   # < 1 mm round trip

    def test_equirect_and_utm_agree_over_3_km(self):
        eq, u = proj.LocalEquirect(LAT0, LON0), proj.UTM.for_point(LAT0, LON0)
        lat, lon = LAT0 + 0.012, LON0 - 0.017
        d_eq = math.hypot(*[float(v) for v in eq.to_xy(lat, lon)])
        d_u = math.hypot(*[float(v) for v in u.to_xy(lat, lon)]) / 0.9996 / 1.0001   # UTM scale factor ~88 km from the meridian
        self.assertLess(abs(d_eq - d_u) / d_eq, 0.002)


class TestTiff(GeoCase):
    def test_windows_equal_the_source(self):
        rng = np.random.default_rng(3)
        f = (rng.standard_normal((90, 130)) * 50).astype(np.float32)
        rgb = rng.integers(0, 256, (70, 100, 3)).astype(np.uint8)
        i16 = rng.integers(-3000, 3000, (50, 60)).astype(np.int16)
        cases = [(f, 1), (f, 3), (rgb, 1), (rgb, 2), (i16, 2), (rgb, 3)]
        for k, (arr, pred) in enumerate(cases):
            p = self.tmp / f"t{k}.tif"
            write_tiff(p, arr, tile=(32, 16), predictor=pred)
            t = gtiff.Tiff(gtiff.FileSource(str(p)))
            self.assertEqual((t.width, t.height, t.predictor), (arr.shape[1], arr.shape[0], pred))
            np.testing.assert_array_equal(t.read_window(0, 0, arr.shape[1], arr.shape[0]), arr)
            np.testing.assert_array_equal(t.read_window(10, 7, 40, 30), arr[7:37, 10:50])
            w = t.read_window(-5, -3, 20, 10, fill=0)                  # outside the image: fill
            self.assertTrue((w[:3] == 0).all() and (w[:, :5] == 0).all())
            np.testing.assert_array_equal(w[3:, 5:], arr[:7, :15])

    def test_geo_tags(self):
        t = gtiff.Tiff(gtiff.FileSource(str(self.dem_file)))
        self.assertTrue(t.pixel_is_point)
        self.assertEqual(t.epsg, 4326)
        self.assertEqual(t.nodata, -32767.0)
        x0, y0, dx, dy = t.centre_transform()
        c, r = t.pixel_of(x0 + 5 * dx, y0 - 7 * dy)
        self.assertAlmostEqual(float(c), 5.0)
        self.assertAlmostEqual(float(r), 7.0)
        s = gtiff.Tiff(gtiff.FileSource(str(self.s2_file)))
        self.assertEqual((s.epsg, s.pixel_is_point, s.spp), (32648, False, 3))

    def test_range_reads_only_the_window_tiles(self):
        client = georef.make_client()
        dem_name = gsrc.dem_tile(20, 105)
        src = gtiff.RangeSource(f"{self.hosts.url}/dem/{dem_name}/{dem_name}.tif", client)
        t = gtiff.Tiff(src)
        head = src.bytes_read
        win = (50, 50, 40, 40)
        a = t.read_window(*win)
        local = gtiff.Tiff(gtiff.FileSource(str(self.dem_file)))
        np.testing.assert_array_equal(a, local.read_window(*win))
        self.assertEqual(src.bytes_read - head, t.bytes_for_window(*win))
        self.assertEqual(len(t.chunks_for_window(*win)), 4)            # 64 px tiles: a 40 px window at 50 spans 2 x 2
        self.assertLess(src.bytes_read, len(self.dem_file.read_bytes()))

    def test_refusals(self):
        p = self.tmp / "big.tif"
        write_tiff(p, np.zeros((8, 8), np.uint8), magic=43)
        with self.assertRaisesRegex(gtiff.TiffError, "BigTIFF"):
            gtiff.Tiff(gtiff.FileSource(str(p)))
        (self.tmp / "x.tif").write_bytes(b"GIF89a....")
        with self.assertRaisesRegex(gtiff.TiffError, "not a TIFF"):
            gtiff.Tiff(gtiff.FileSource(str(self.tmp / "x.tif")))

    @unittest.skipUnless(LIBTIFF, "Pillow without libtiff")
    def test_cross_check_with_pillow(self):
        rng = np.random.default_rng(1)
        a = rng.integers(0, 40, (300, 257)).astype(np.uint8)          # > 512 LZW codes: the code width grows
        Image.fromarray(a).save(self.tmp / "lzw.tif", compression="tiff_lzw")
        t = gtiff.Tiff(gtiff.FileSource(str(self.tmp / "lzw.tif")))
        self.assertEqual(t.compression, 5)
        np.testing.assert_array_equal(t.read_window(0, 0, 257, 300), a)
        f = (rng.standard_normal((60, 90)) * 100).astype(np.float32)
        Image.fromarray(f, mode="F").save(self.tmp / "p3.tif", compression="tiff_adobe_deflate", tiffinfo={317: 3})
        t = gtiff.Tiff(gtiff.FileSource(str(self.tmp / "p3.tif")))
        if t.predictor == 3:
            np.testing.assert_array_equal(t.read_window(0, 0, 90, 60), f)


class TestPlan(GeoCase):
    def test_offline_plan(self):
        with no_network():
            code, out, err = self.cli("plan", *self.where())
        self.assertEqual(code, 0, err)
        for layer in ("dem ", "worldcover ", "s2 ", "osm "):
            self.assertIn("  " + layer, out)
        self.assertIn(gsrc.dem_tile(20, 105), out)
        self.assertIn("N18E105", out)
        self.assertRegex(out, r"total ~\d+\.\d MB")
        self.assertIn("Produced using Copernicus WorldDEM-30", out)
        self.assertIn("© OpenStreetMap contributors", out)
        self.assertIn("fetch --center", out)
        self.assertFalse(self.out.exists())                           # writes nothing
        self.assertEqual(self.hosts.log, [])

    def test_json_and_errors(self):
        with no_network():
            code, out, err = self.cli("plan", "--bbox", "20.42,105.84,20.44,105.86", "--out", self.out, "--json",
                                      "--layers", "dem,osm")
        self.assertEqual(code, 0, err)
        d = json.loads(out)
        self.assertEqual([r["layer"] for r in d["layers"]], ["dem", "osm"])
        self.assertTrue(all(r["estimate"] for r in d["layers"]))
        self.assertGreater(d["total_bytes"], 0)
        code, out, err = self.cli("plan", "--out", self.out)
        self.assertEqual(code, 2)
        code, out, err = self.cli("plan", *self.where(), "--layers", "osm")
        self.assertEqual(code, 2)
        self.assertIn("dem is required", err)
        code, out, err = self.cli("plan", "--center", "95,10", "--out", self.out)
        self.assertEqual(code, 2)

    def test_probe_against_the_fake_hosts(self):
        code, out, err = self.cli("plan", *self.where(), "--layers", "dem,s2", "--probe")
        self.assertEqual(code, 0, out + err)
        self.assertIn("(probed)", out)
        self.assertIn("scene S2A_GOOD (8.0 % cloud)", out)


class TestFetch(GeoCase):
    def test_refused_without_yes(self):
        code, out, err = self.cli("fetch", *self.where())
        self.assertEqual(code, 2)
        self.assertIn("--yes", err)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.hosts.log, [])

    def test_fetch_all_layers(self):
        out = self.fetch_all()
        raw = self.out / "raw"
        for f in ("dem.npz", "worldcover.npz", "s2_visual.npz", "osm.json", "dem.json", "s2_visual.json"):
            self.assertTrue((raw / f).is_file(), f)
        meta = json.loads((raw / "s2_visual.json").read_text())
        self.assertEqual(meta["item"], "S2A_GOOD")                    # least cloudy scene that covers the area
        rows = [json.loads(l) for l in (self.out / "_credits.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["layer"] for r in rows], ["dem", "worldcover", "s2", "osm"])
        text = " ".join(r["credit"] for r in rows)
        for must in ("Produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH",
                     "© ESA WorldCover project 2021", "Contains modified Copernicus Sentinel data 2024",
                     "© OpenStreetMap contributors"):
            self.assertIn(must, text)
        for r in rows:
            self.assertEqual(set(r) >= {"layer", "source", "url", "licence", "licence_url", "credit", "year",
                                        "fetched_utc", "bytes", "note"}, True, r)
        dem = np.load(raw / "dem.npz")
        self.assertGreater(float(np.nanmax(dem["data"])), 250)
        n_req = len(self.hosts.log)
        out = self.fetch_all()                                          # second run: everything kept
        self.assertIn("skip    dem", out)
        self.assertEqual(len(self.hosts.log), n_req)
        self.assertEqual(len((self.out / "_credits.jsonl").read_text(encoding="utf-8").splitlines()), 4)

    def test_local_dem_file_needs_no_network(self):
        with no_network():
            code, out, err = self.cli("fetch", *self.where(), "--layers", "dem", "--dem-file", self.dem_file)
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.out / "raw" / "dem.npz").is_file())
        row = json.loads((self.out / "_credits.jsonl").read_text(encoding="utf-8"))
        self.assertIn("copernicus", row["url"].lower())                # the public dataset is credited
        self.assertEqual(row["local_file"], "dem.tif")

    def test_a_failing_layer_keeps_the_others(self):
        with mock.patch.dict(os.environ, {"FILM_GEOREF_OVERPASS_URL": self.hosts.url + "/missing"}):
            code, out, err = self.cli("fetch", *self.where(), "--layers", "dem,osm", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("FAILED  osm", err)
        self.assertTrue((self.out / "raw" / "dem.npz").is_file())

    def test_other_area_in_the_same_folder_is_refused(self):
        self.cli("fetch", *self.where(), "--layers", "dem", "--dem-file", self.dem_file)
        code, out, err = self.cli("fetch", "--center", "20.44,105.85", "--size-km", 3, "--out", self.out,
                                  "--layers", "dem", "--dem-file", self.dem_file)
        self.assertEqual(code, 2)
        self.assertIn("another area", err)


@unittest.skipIf(scipy is None or Image is None, "scipy / Pillow not installed")
class TestBuild(GeoCase):
    def test_outputs_and_schemas(self):
        self.fetch_all()
        out = self.build("--preview", "--cliff", "0.85")
        self.assertIn("build   ", out)
        b = self.out / "build_v01"
        z = np.load(b / "terrain.npz")
        self.assertEqual(z["height"].dtype, np.float32)
        self.assertEqual(z["height"].shape, (64, 64))
        self.assertEqual(z["river"].dtype, np.uint8)
        self.assertEqual(set(np.unique(z["river"])) <= {0, 255}, True)
        self.assertAlmostEqual(float(z["size_m"]), SIZE_KM * 1000, places=1)
        self.assertIn("water_level", z.files)
        r = np.load(b / "region" / "region.npz")
        self.assertEqual(r["cls"].dtype, np.uint8)
        self.assertEqual([str(x) for x in r["names"]], ["forest", "rice", "village", "river", "sand", "rock", "grass"])
        lay = json.loads((b / "region" / "layout.json").read_text())
        self.assertGreaterEqual(len(lay["villages"]), 1)
        self.assertEqual(set(lay["villages"][0]), {"x", "y", "r"})
        self.assertTrue(lay["roads"] and all(len(p) == 2 for road in lay["roads"] for p in road))
        self.assertEqual(len(lay["houses"]), 1)
        self.assertEqual(set(lay["houses"][0]), {"x", "y", "yaw", "type", "scale"})
        gj = json.loads((b / "georef.json").read_text())
        for k in ("center", "bbox_wgs84", "size_m", "grid", "m_per_px", "projection", "rot_deg", "axes", "layers",
                  "credits"):
            self.assertIn(k, gj)
        self.assertEqual(gj["layers"], {"dem": True, "worldcover": True, "osm": True, "s2": True})
        self.assertTrue((self.out / "georef.json").is_file())
        for f in ("s2_rgb.png", "palette.json", "preview.png", "quarry_mask.png", "vectors.json", "terrain.json",
                  "region/region_map.png", "region/detail_rgb.png", "region/region_map.json"):
            self.assertTrue((b / f).is_file(), f)
        vec = json.loads((b / "vectors.json").read_text(encoding="utf-8"))
        self.assertEqual(vec["rivers"][0]["name"], "Sông Thử")
        with Image.open(b / "s2_rgb.png") as im:
            self.assertEqual(im.size, (64, 64))

    def test_layers_align(self):
        self.fetch_all()
        self.build()
        z = np.load(self.out / "build_v01" / "terrain.npz")
        cell = SIZE_KM * 1000 / 63
        col_osm = round((500 + SIZE_KM * 500) / cell)                 # OSM river at x = +500 m
        rows = range(5, 59)
        hit = [z["river"][r, col_osm - 1:col_osm + 2].any() for r in rows]
        self.assertGreater(sum(hit) / len(hit), 0.9)
        col_wc = (0 + SIZE_KM * 500) / cell                            # WorldCover water band at x = 0
        cols = np.nonzero((z["wc"] == 80).any(axis=0))[0]
        self.assertLessEqual(abs(cols.mean() - col_wc), 1.0)
        rows_v = np.nonzero((z["wc"] == 50).any(axis=1))[0]            # village patch |y| < 200 m about row 31.5
        self.assertLessEqual(abs(rows_v.mean() - 31.5), 1.0)

    def test_cliff_erosion_quarry(self):
        self.fetch_all()
        self.build("--cliff", "0", "--version", "01", "--grid", "128")
        self.build("--cliff", "0.85", "--version", "02", "--grid", "128")
        s0 = json.loads((self.out / "build_v01" / "terrain.json").read_text())
        s1 = json.loads((self.out / "build_v02" / "terrain.json").read_text())
        self.assertGreater(s1["slope_gt45_pct"], s0["slope_gt45_pct"])
        self.build("--erosion", "8", "--version", "03")
        self.build("--erosion", "8", "--version", "04")
        h1 = np.load(self.out / "build_v03" / "terrain.npz")
        h2 = np.load(self.out / "build_v04" / "terrain.npz")
        np.testing.assert_array_equal(h1["height"], h2["height"])     # deterministic per seed
        d = h1["erosion_delta"]
        self.assertGreater(float(np.abs(d).max()), 0.1)
        self.assertLess(float(np.abs(d).max()), 8 * 3)
        reg = np.load(self.out / "build_v01" / "region" / "region.npz")
        q = reg["quarry"] > 0
        self.assertTrue(q.any())
        self.assertFalse((reg["cls"][q] == 2).any())                   # never a village
        self.assertTrue(set(np.unique(reg["cls"][q])) <= {0, 5})       # forest or rock
        self.assertGreater(s0["quarry_px"], 0)
        self.build("--keep-quarries", "--version", "05")
        reg5 = np.load(self.out / "build_v05" / "region" / "region.npz")
        self.assertFalse((reg5["quarry"] > 0).any())

    def test_versions_and_utm(self):
        self.fetch_all()
        self.build()
        code, out, err = self.cli("build", "--out", self.out, "--grid", 64, "--version", "01")
        self.assertEqual(code, 2)
        self.assertIn("never overwritten", err)
        out = self.build("--proj", "utm", "--rot-deg", "15")
        self.assertIn("build_v02", out)
        gj = json.loads((self.out / "build_v02" / "georef.json").read_text())
        self.assertEqual((gj["projection"]["kind"], gj["projection"]["epsg"], gj["rot_deg"]), ("utm", 32648, 15.0))
        code, out, err = self.cli("build", "--out", self.tmp / "empty", "--grid", 64)
        self.assertEqual(code, 2)
        self.assertIn("run georef.py fetch first", err)

    def test_credits(self):
        self.fetch_all()
        code, out, err = self.cli("credits", "--out", self.out, "--markdown")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out.strip().splitlines()), 4)
        self.assertTrue(out.startswith("- Produced using Copernicus WorldDEM-30"))
        self.assertIn("(ODbL 1.0, https://www.openstreetmap.org/copyright)", out)


class TestHygiene(unittest.TestCase):
    FORBIDDEN = re.compile(r"(google|googleapis|gstatic|bing|virtualearth|arcgis|arcgisonline|esri|mapbox)\.(com|net|org)",
                           re.I)

    def test_no_commercial_map_hosts(self):
        files = [helpers.TOOLS / "georef.py"] + sorted((helpers.TOOLS / "geo").glob("*.py"))
        for f in files:
            self.assertIsNone(self.FORBIDDEN.search(f.read_text(encoding="utf-8")), f)

    def test_plan_never_touches_overpass_with_probe(self):
        src = (helpers.TOOLS / "georef.py").read_text(encoding="utf-8")
        body = src[src.index("def probe("):src.index("def mb(")]
        self.assertIn('r["layer"] == "osm"', body)


class TestUntrustedInput(unittest.TestCase):
    """Security review 2026-11-30 (#104): STAC hrefs and TIFF headers come from remote hosts."""

    def test_asset_href_allowlist(self):
        from geo import sources
        ok = "https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs/48/Q/WH/2024/1/x/TCI.tif"
        self.assertEqual(sources.check_asset_href(ok), ok)
        for bad in ("http://sentinel-cogs.s3.us-west-2.amazonaws.com/x.tif", "file:///etc/passwd",
                    "https://169.254.169.254/latest/meta-data", "https://evil.example/x.tif", "http://127.0.0.1:8790/x"):
            with self.assertRaises(ValueError, msg=bad):
                sources.check_asset_href(bad)
        with mock.patch.dict(os.environ, {"FILM_GEOREF_STAC_URL": "http://127.0.0.1:5555/stac"}):
            sources.check_asset_href("http://127.0.0.1:5555/s2/visual.tif")      # the configured (test) host

    def test_deflate_and_lzw_are_bounded(self):
        import zlib
        from geo import tiff
        bomb = zlib.compress(bytes(8 << 20))
        t = tiff.Tiff.__new__(tiff.Tiff)
        t.compression, t.bits, t.tw, t.spp, t.predictor = 8, 8, 16, 1, 1
        t.dtype = np.dtype("u1")
        t.src = type("S", (), {"name": "bomb"})()
        self.assertEqual(t._decode(bomb, 4).shape, (4, 16, 1))
        codes = [256, 0] + list(range(258, 500))          # each code = the next table entry: output grows ~n^2/2
        bits = "".join(format(c, "09b") for c in codes)
        bits += "0" * (-len(bits) % 8)
        stream = int(bits, 2).to_bytes(len(bits) // 8, "big")
        self.assertGreater(len(tiff.lzw_decode(stream, 10 ** 7)), 20000)
        self.assertEqual(len(tiff.lzw_decode(stream, 100)), 100)



if __name__ == "__main__":
    unittest.main()
