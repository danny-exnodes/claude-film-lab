#!/usr/bin/env python3
"""Geo-reference mode: build a sa bàn from real geography with open data (issue #104).

  python3 tools/georef.py plan    --center LAT,LON --size-km 6 --out out/<project>/georef/<slug> [--bbox S,W,N,E] [--layers dem,worldcover,s2,osm] [--ring-km 12] [--probe] [--json]
  python3 tools/georef.py fetch   --center LAT,LON --size-km 6 --out out/<project>/georef/<slug> [--layers ...] [--dem-file <tile.tif>] [--worldcover-file <tile.tif>] [--max-cloud 20] [--s2-dates 2023-01-01/2025-12-31] [--s2-item ID] --yes
  python3 tools/georef.py build   --out out/<project>/georef/<slug> [--grid 1280] [--cliff 0.85] [--steep 1.6] [--erosion 12] [--detail-amp 7] [--rot-deg 0] [--proj local|utm] [--version NN] [--preview]
  python3 tools/georef.py credits --out out/<project>/georef/<slug> [--markdown]

Sources (tools/geo/sources.py, licences in tools/geo/README.md): Copernicus DEM GLO-30 (height), ESA WorldCover 10 m
v200 (land cover), Sentinel-2 L2A visual (colour reference, least cloudy scene found through STAC earth-search),
OpenStreetMap through Overpass (rivers, water, roads, places, buildings). Only open data usable commercially with a
credit; imagery of commercial map providers is never build input (mood reference for people only). The data decides
the LAYOUT; the lab's tools decide cliffs and peaks (--steep, --cliff, ridged detail, --erosion, Hunyuan).

plan     offline: tiles, window pixels and estimated bytes per layer, total, free disk, the credit lines. Writes
         nothing. --probe: light calls only (COG headers, one STAC search; never Overpass) for exact byte counts and
         the chosen Sentinel-2 scene – it contacts the hosts, so ask the owner first as for fetch.
fetch    prints the plan; without --yes nothing is downloaded (exit 2). With --yes: windows read by HTTP Range requests
         (only the internal tiles needed) into <out>/raw/{dem,worldcover,s2_visual}.npz + raw/osm.json, a meta
         raw/<layer>.json each, one line per source in <out>/_credits.jsonl (no duplicates), <out>/request.json (the
         area). An existing raw file is kept (never overwritten). --dem-file / --worldcover-file read a tile already on
         the PC (no network and no --yes for that layer).
build    from <out>/raw/ (dem required, other layers optional) into <out>/build_v<NN>/ (next free version; an existing
         --version is refused): terrain.npz (+ terrain.json stats), region/region.npz, region/layout.json,
         region/region_map.{json,png}, region/detail_{rgb,mask,aux}.png, vectors.json, s2_rgb.png + palette.json (with
         Sentinel-2), preview.png + quarry_mask.png (--preview), georef.json (also <out>/georef.json the first time).
         Frame: local metres, x east, y north, origin = the centre (route.json of the flycam uses the same), row 0 =
         north; --rot-deg turns the grid CCW about the centre.
credits  the _credits.jsonl lines as text (--markdown: a list for ASSETS.md / publish notes).

Exit codes: 0 ok · 1 a layer failed (fetch; the others are kept) · 2 usage, refused, missing input.
Standard library + numpy (+ scipy and Pillow for build); no GDAL.
"""
import argparse, datetime, json, math, os, shutil, sys, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from textio import utf8_stdio  # noqa: E402

import numpy as np  # noqa: E402

from geo import proj as gproj, sources as src, tiff as gtiff  # noqa: E402

RAW = "raw"
CREDITS_FILE = "_credits.jsonl"
REQUEST = "request.json"
AXES = "x east, y north, metres, origin = centre (same frame as route.json of the flycam), row 0 = north"
WATERWAY_WIDTH = {"river": 25.0, "canal": 12.0, "stream": 6.0, "ditch": 3.0}


class Refused(Exception):
    """Exit 2 with the message."""


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- area -----------------------------------------------------------------------------------------------------

def parse_pair(v, what):
    try:
        a, b = [float(x) for x in v.split(",")]
    except (ValueError, AttributeError):
        raise Refused(f"{what} {v!r}: expected LAT,LON")
    if not (-80 <= a <= 84 and -180 <= b <= 180):
        raise Refused(f"{what} {v!r}: latitude -80..84 and longitude -180..180 (UTM range)")
    return a, b


def area_of(a):
    """{"center": [lat, lon], "size_m", "bbox", "ring_m", "ring_bbox"} from --center/--size-km or --bbox."""
    if getattr(a, "bbox", None):
        try:
            s, w, n, e = [float(x) for x in a.bbox.split(",")]
        except ValueError:
            raise Refused(f"--bbox {a.bbox!r}: expected S,W,N,E")
        if not (s < n and w < e):
            raise Refused("--bbox: south < north and west < east")
        lat, lon = (s + n) / 2, (w + e) / 2
        mlat, mlon = gproj.m_per_deg(lat)
        size_m = max((n - s) * mlat, (e - w) * mlon)
    elif getattr(a, "center", None):
        lat, lon = parse_pair(a.center, "--center")
        if not a.size_km or a.size_km <= 0:
            raise Refused("--size-km must be > 0")
        size_m = a.size_km * 1000.0
    else:
        raise Refused("give --center LAT,LON with --size-km, or --bbox S,W,N,E")
    if size_m > 40000:
        raise Refused(f"area {size_m / 1000:.1f} km: at most 40 km (local frame; split a larger area)")
    ring_m = max(getattr(a, "ring_km", 12.0) * 1000.0, size_m)
    return {"center": [round(lat, 7), round(lon, 7)], "size_m": round(size_m, 2),
            "bbox": [round(v, 7) for v in src.bbox_of(lat, lon, size_m)], "ring_m": ring_m,
            "ring_bbox": [round(v, 7) for v in src.bbox_of(lat, lon, ring_m)]}


def layer_list(v):
    layers = [x.strip() for x in (v or ",".join(src.LAYERS)).split(",") if x.strip()]
    bad = [x for x in layers if x not in src.LAYERS]
    if bad:
        raise Refused(f"--layers: unknown {', '.join(bad)} (dem, worldcover, s2, osm)")
    if "dem" not in layers:
        raise Refused("--layers: dem is required (the heightfield)")
    return layers


def layer_bbox(layer, area):
    return area["ring_bbox"] if layer == "dem" else area["bbox"]


def free_bytes(path):
    p = os.path.abspath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


# --- plan -----------------------------------------------------------------------------------------------------

def build_plan(a, area, layers):
    rows = []
    for layer in layers:
        est = src.estimate(layer, layer_bbox(layer, area), area["size_m"])
        local = getattr(a, f"{layer}_file", None) if layer in ("dem", "worldcover") else None
        rows.append(dict(layer=layer, bbox=layer_bbox(layer, area), local=local,
                         bytes=0 if local else est["bytes"], estimate=True, **{k: est[k] for k in ("tiles", "px", "how")}))
    return {"area": area, "layers": rows, "total_bytes": sum(r["bytes"] for r in rows), "out": a.out,
            "free_bytes": free_bytes(a.out),
            "credits": [src.credit_line(l, "", year="<year of the scene>" if l == "s2" else None) for l in layers]}


def probe(plan, a):
    """Exact sizes (COG headers, one STAC search). Contacts the hosts."""
    client = make_client()
    for r in plan["layers"]:
        if r["local"] or r["layer"] == "osm":
            continue
        try:
            if r["layer"] in ("dem", "worldcover"):
                total = 0
                for url in tile_urls(r["layer"], r["bbox"]):
                    t = gtiff.Tiff(gtiff.RangeSource(url, client))
                    total += t.bytes_for_window(*window_in(t, r["bbox"], 4326))
                r.update(bytes=total, estimate=False)
            elif r["layer"] == "s2":
                item = choose_s2(client, plan["area"], a)
                href = src.check_asset_href(item["assets"]["visual"]["href"])
                t = gtiff.Tiff(gtiff.RangeSource(href, client))
                r.update(bytes=t.bytes_for_window(*window_in(t, r["bbox"], s2_epsg(item, t))), estimate=False,
                         scene=item["id"], cloud=item["properties"].get("eo:cloud_cover"))
        except Exception as e:                       # report, keep the estimate
            r["probe_error"] = f"{type(e).__name__}: {e}"
    plan["total_bytes"] = sum(r["bytes"] for r in plan["layers"])


def mb(n):
    return f"{n / 1e6:.1f} MB"


def print_plan(plan, a):
    ar = plan["area"]
    print(f"georef plan  center {ar['center'][0]},{ar['center'][1]} · {ar['size_m'] / 1000:g} km square · ring "
          f"{ar['ring_m'] / 1000:g} km · out {a.out}")
    print(f"  bbox {','.join(f'{v:.5f}' for v in ar['bbox'])} (S,W,N,E WGS84) · ring "
          f"{','.join(f'{v:.5f}' for v in ar['ring_bbox'])}")
    for r in plan["layers"]:
        where = f"local file {r['local']}" if r["local"] else ", ".join(r["tiles"])
        size = "0 MB (local)" if r["local"] else ("~" if r["estimate"] else "") + mb(r["bytes"]) + \
            (" (estimate)" if r["estimate"] else " (probed)")
        px = f" · window {r['px'][0]}x{r['px'][1]} px" if r.get("px") else ""
        extra = f" · scene {r['scene']} ({r.get('cloud')} % cloud)" if r.get("scene") else ""
        print(f"  {r['layer']:<11} {where}{px} · {size}{extra} · {r['how']}")
        if r.get("probe_error"):
            print(f"              probe failed: {r['probe_error']}")
    free = plan["free_bytes"]
    print(f"  total {'~' if any(r['estimate'] for r in plan['layers']) else ''}{mb(plan['total_bytes'])}"
          + (f" · free there: {free / 1e9:.1f} GB" if free is not None else ""))
    print(f"credits (fetch writes them to {os.path.join(a.out, CREDITS_FILE)}):")
    for c in plan["credits"]:
        print(f"  {c['layer']}: {c['credit']} [{c['licence']}]")


# --- fetch ----------------------------------------------------------------------------------------------------

def make_client(min_interval=0.0):
    import netfetch
    return netfetch.Client(min_interval=min_interval, retries=3, max_wait=60, timeout=120,
                           log=lambda m: print(m, file=sys.stderr))


def tile_urls(layer, bbox):
    if layer == "dem":
        return [src.dem_url(t[2]) for t in src.dem_tiles(bbox)]
    return [src.wc_url(t) for t in src.wc_tiles(bbox)]


def window_in(t, bbox, epsg):
    """(col0, row0, w, h) of a WGS84 bbox in a tiff (EPSG:4326 or a UTM zone)."""
    s, w, n, e = bbox
    if epsg in (None, 4326):
        return gtiff.window_for_bounds(t, w, s, e, n)
    u = utm_of_epsg(epsg)
    lats = np.array([s, s, n, n, (s + n) / 2, (s + n) / 2, s, n])
    lons = np.array([w, e, w, e, w, e, (w + e) / 2, (w + e) / 2])
    xs, ys = u.to_en(lats, lons)
    return gtiff.window_for_bounds(t, float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max()))


def utm_of_epsg(epsg):
    epsg = int(epsg)
    if 32601 <= epsg <= 32660:
        return gproj.UTM(epsg - 32600, True)
    if 32701 <= epsg <= 32760:
        return gproj.UTM(epsg - 32700, False)
    raise Refused(f"EPSG:{epsg}: only WGS84 lat/lon (4326) and UTM (326xx/327xx) are read")


def read_mosaic(tifs, bbox, fill):
    """Read the bbox from one or more lat/lon tiles on the same lattice. -> (array, x0, y0, dx, dy) with x0/y0 the
    lon/lat of the centre of pixel (0, 0)."""
    s, w, n, e = bbox
    x0t, y0t, dx, dy = tifs[0].centre_transform()
    c0 = int(math.floor((w - x0t) / dx)) - 2
    c1 = int(math.ceil((e - x0t) / dx)) + 3
    r0 = int(math.floor((y0t - n) / dy)) - 2
    r1 = int(math.ceil((y0t - s) / dy)) + 3
    dtype = np.float32 if tifs[0].dtype.kind == "f" else tifs[0].dtype.newbyteorder("=")
    out = np.full((r1 - r0, c1 - c0), fill, dtype=dtype)
    for t in tifs:
        tx, ty, tdx, tdy = t.centre_transform()
        if abs(tdx - dx) > 1e-12 or abs(tdy - dy) > 1e-12:
            raise Refused(f"{t.src.name}: pixel size differs from the first tile (tiles above 50° latitude have "
                          "other widths: not supported)")
        oc, orow = int(round((tx - x0t) / dx)), int(round((y0t - ty) / dy))
        lc0, lr0 = max(c0 - oc, 0), max(r0 - orow, 0)
        lc1, lr1 = min(c1 - oc, t.width), min(r1 - orow, t.height)
        if lc1 <= lc0 or lr1 <= lr0:
            continue
        a = t.read_window(lc0, lr0, lc1 - lc0, lr1 - lr0).astype(dtype)
        if t.nodata is not None and dtype == np.float32:
            a = np.where(a == t.nodata, np.nan, a)
        out[lr0 + orow - r0:lr1 + orow - r0, lc0 + oc - c0:lc1 + oc - c0] = a
    return out, x0t + c0 * dx, y0t - r0 * dy, dx, dy


def s2_epsg(item, t=None):
    p = item.get("properties", {})
    e = p.get("proj:epsg") or (item.get("assets", {}).get("visual", {}) or {}).get("proj:epsg")
    if not e and p.get("proj:code"):
        e = str(p["proj:code"]).split(":")[-1]
    if not e and t is not None:
        e = t.epsg
    return int(e) if e else None


def covers(item, bbox):
    s, w, n, e = bbox
    b = item.get("bbox")
    if b and not (b[0] <= w and b[1] <= s and b[2] >= e and b[3] >= n):
        return False
    g = item.get("geometry") or {}
    polys = g.get("coordinates", []) if g.get("type") == "Polygon" else \
        [p[0] for p in g.get("coordinates", [])] if g.get("type") == "MultiPolygon" else []
    if g.get("type") == "Polygon":
        polys = [polys[0]] if polys else []
    if not polys:
        return bool(b)
    corners = [(w, s), (e, s), (w, n), (e, n)]

    def inside(x, y, ring):
        c = False
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                c = not c
        return c
    return all(any(inside(x, y, [tuple(p[:2]) for p in ring]) for ring in polys) for x, y in corners)


def choose_s2(client, area, a):
    """The Sentinel-2 L2A item to use: --s2-item, else the least cloudy item whose footprint covers the bbox."""
    stac = src.base("stac")
    if a.s2_item:
        return client.get_json(f"{stac}/collections/{src.S2_COLLECTION}/items/{urllib.parse.quote(a.s2_item)}")
    s, w, n, e = area["bbox"]
    d0, _, d1 = (a.s2_dates or "2023-01-01/2025-12-31").partition("/")
    q = urllib.parse.urlencode({"collections": src.S2_COLLECTION, "bbox": f"{w},{s},{e},{n}", "limit": 100,
                                "datetime": f"{d0}T00:00:00Z/{d1 or d0}T23:59:59Z"})
    data = client.get_json(f"{stac}/search?{q}")
    items = [it for it in data.get("features", [])
             if (it.get("properties", {}).get("eo:cloud_cover") is not None
                 and it["properties"]["eo:cloud_cover"] <= a.max_cloud and "visual" in it.get("assets", {})
                 and covers(it, area["bbox"]))]
    if not items:
        raise Refused(f"no Sentinel-2 scene with <= {a.max_cloud} % cloud covering the area in {d0}/{d1}: raise "
                      "--max-cloud, widen --s2-dates or pin one with --s2-item")
    return sorted(items, key=lambda it: (it["properties"]["eo:cloud_cover"], it.get("id", "")))[0]


def add_credit(out, row):
    path = os.path.join(out, CREDITS_FILE)
    old = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            old = [json.loads(l) for l in f if l.strip()]
    if any(o.get("layer") == row["layer"] and o.get("url") == row["url"] for o in old):
        return False
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return True


def save_npz(path, **arrays):
    tmp = path + ".part.npz"
    np.savez_compressed(tmp, **arrays)
    os.replace(tmp, path)


def write_json(path, data):
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def fetch_layer(layer, a, area, client, raw):
    """Download one layer into raw/. -> (bytes, url text, extra credit fields)."""
    bbox = layer_bbox(layer, area)
    if layer in ("dem", "worldcover"):
        local = getattr(a, f"{layer}_file")
        if local:
            if not os.path.isfile(local):
                raise Refused(f"--{layer}-file {local}: not found")
            tifs = [gtiff.Tiff(gtiff.FileSource(local))]
            urls = tile_urls(layer, bbox)            # the credit names the public dataset, not the local copy
        else:
            urls = tile_urls(layer, bbox)
            tifs = [gtiff.Tiff(gtiff.RangeSource(u, client)) for u in urls]
        arr, x0, y0, dx, dy = read_mosaic(tifs, bbox, np.nan if layer == "dem" else 0)
        if layer == "dem" and np.isnan(arr).all():
            raise Refused("the DEM window holds no data (wrong tile for the area?)")
        name = "dem" if layer == "dem" else "worldcover"
        save_npz(os.path.join(raw, f"{name}.npz"), data=arr, x0=x0, y0=y0, dx=dx, dy=dy, epsg=4326)
        nbytes = sum(t.src.bytes_read for t in tifs)
        missing = float(np.isnan(arr).mean()) if layer == "dem" else float((arr == 0).mean())
        write_json(os.path.join(raw, f"{name}.json"), {"layer": layer, "urls": urls, "bytes": nbytes,
                                                       "local_file": os.path.abspath(local) if local else None,
                                                       "shape": list(arr.shape), "missing_frac": round(missing, 4),
                                                       "local": bool(local), "fetched_utc": now_utc()})
        return nbytes, " ".join(urls), ({"local_file": os.path.basename(local)} if local else {})
    if layer == "s2":
        item = choose_s2(client, area, a)
        href = src.check_asset_href(item["assets"]["visual"]["href"])
        t = gtiff.Tiff(gtiff.RangeSource(href, client))
        epsg = s2_epsg(item, t)
        col0, row0, w, h = window_in(t, bbox, epsg)
        arr = t.read_window(col0, row0, w, h, fill=0)
        if arr.ndim == 2:
            arr = np.stack([arr] * 3, -1)
        x0t, y0t, dx, dy = t.centre_transform()
        save_npz(os.path.join(raw, "s2_visual.npz"), data=arr[..., :3].astype(np.uint8), x0=x0t + col0 * dx,
                 y0=y0t - row0 * dy, dx=dx, dy=dy, epsg=epsg)
        props = item.get("properties", {})
        year = str(props.get("datetime", ""))[:4] or None
        write_json(os.path.join(raw, "s2_visual.json"), {"layer": "s2", "item": item.get("id"), "url": href,
                                                         "cloud": props.get("eo:cloud_cover"),
                                                         "datetime": props.get("datetime"), "epsg": epsg,
                                                         "bytes": t.src.bytes_read, "fetched_utc": now_utc()})
        return t.src.bytes_read, href, {"year": year, "item": item.get("id"), "cloud": props.get("eo:cloud_cover")}
    if layer == "osm":
        q = src.overpass_query(bbox)
        url = f"{src.base('osm')}?{urllib.parse.urlencode({'data': q})}"
        data = make_client(1.0).get(url)
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            raise Refused(f"Overpass answer is not JSON ({e}): busy server? run again later")
        write_json(os.path.join(raw, "osm.json"), parsed)
        write_json(os.path.join(raw, "osm_meta.json"), {"layer": "osm", "url": src.base("osm"), "query": q,
                                                       "elements": len(parsed.get("elements", [])),
                                                       "bytes": len(data), "fetched_utc": now_utc()})
        return len(data), src.base("osm"), {}
    raise Refused(layer)


RAW_FILE = {"dem": "dem.npz", "worldcover": "worldcover.npz", "s2": "s2_visual.npz", "osm": "osm.json"}


def cmd_fetch(a):
    area, layers = area_of(a), layer_list(a.layers)
    plan = build_plan(a, area, layers)
    print_plan(plan, a)
    raw = os.path.join(a.out, RAW)
    todo = [l for l in layers if not os.path.isfile(os.path.join(raw, RAW_FILE[l]))]
    net = [l for l in todo if not (l in ("dem", "worldcover") and getattr(a, f"{l}_file"))]
    if net and not a.yes:
        print(f"not downloaded: {', '.join(net)} need the network – ask the owner, then add --yes "
              "(nothing was written)", file=sys.stderr)
        return 2
    req_path = os.path.join(a.out, REQUEST)
    if os.path.isfile(req_path):
        with open(req_path, encoding="utf-8") as f:
            old = json.load(f)
        if old.get("center") != area["center"] or old.get("size_m") != area["size_m"]:
            raise Refused(f"{req_path} holds another area ({old.get('center')}, {old.get('size_m')} m): use another "
                          "--out for a new area")
    os.makedirs(raw, exist_ok=True)
    write_json(req_path, dict(area, layers=layers, max_cloud=a.max_cloud, s2_dates=a.s2_dates, s2_item=a.s2_item))
    client = make_client()
    failed = []
    for layer in layers:
        if layer not in todo:
            print(f"skip    {layer}: {os.path.join(raw, RAW_FILE[layer])} exists (never overwritten)")
            continue
        try:
            nbytes, url, extra = fetch_layer(layer, a, area, client, raw)
        except Exception as e:                       # one layer failing keeps the others
            failed.append(layer)
            msg = str(e) if isinstance(e, (Refused, gtiff.TiffError)) else f"{type(e).__name__}: {e}"
            print(f"FAILED  {layer}: {msg}", file=sys.stderr)
            continue
        row = src.credit_line(layer, url, year=extra.pop("year", None), extra=extra)
        row.update(fetched_utc=now_utc(), bytes=nbytes)
        add_credit(a.out, row)
        print(f"ok      {layer}: {mb(nbytes)} -> {os.path.join(raw, RAW_FILE[layer])}")
    print(f"credits {os.path.join(a.out, CREDITS_FILE)}")
    return 1 if failed else 0


# --- build ----------------------------------------------------------------------------------------------------

class GridFrame:
    """Projection frame turned by rot_deg: to_xy gives grid-frame metres (the grid of terrain.npz)."""

    def __init__(self, p, rot_deg):
        self.p, self.t = p, math.radians(rot_deg)

    def to_xy(self, lat, lon):
        x, y = self.p.to_xy(lat, lon)
        c, s = math.cos(self.t), math.sin(self.t)
        return x * c + y * s, -x * s + y * c


def load_raw(path):
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def latlon_sampler(r, p, order=3):
    """sample(x, y) at projection-frame metres from a lat/lon raster dict (data, x0, y0, dx, dy)."""
    from scipy import ndimage as ndi
    data = r["data"].astype(np.float32)
    if np.isnan(data).any():
        data = np.where(np.isnan(data), np.nanmedian(data), data)

    def sample(x, y):
        lat, lon = p.to_latlon(x, y)
        col = (lon - float(r["x0"])) / float(r["dx"])
        row = (float(r["y0"]) - lat) / float(r["dy"])
        return ndi.map_coordinates(data, [row, col], order=order, mode="nearest")
    return sample


def nearest_grid(r, p, Xr, Yr):
    lat, lon = p.to_latlon(Xr, Yr)
    col = np.clip(np.round((lon - float(r["x0"])) / float(r["dx"])).astype(int), 0, r["data"].shape[1] - 1)
    row = np.clip(np.round((float(r["y0"]) - lat) / float(r["dy"])).astype(int), 0, r["data"].shape[0] - 1)
    return r["data"][row, col]


def s2_grid(r, p, Xr, Yr):
    """Sentinel-2 RGB resampled (bilinear) onto the grid."""
    from scipy import ndimage as ndi
    lat, lon = p.to_latlon(Xr, Yr)
    u = utm_of_epsg(int(r["epsg"]))
    e, n = u.to_en(lat, lon)
    col = (e - float(r["x0"])) / float(r["dx"])
    row = (float(r["y0"]) - n) / float(r["dy"])
    return np.stack([ndi.map_coordinates(r["data"][..., k].astype(np.float32), [row, col], order=1, mode="nearest")
                     for k in range(3)], -1).clip(0, 255).astype(np.uint8)


def next_version(out):
    n = 1
    while os.path.exists(os.path.join(out, f"build_v{n:02d}")):
        n += 1
    return f"{n:02d}"


def save_png(path, arr):
    from PIL import Image
    Image.fromarray(arr).save(path)


def palette(rgb, n=8):
    from PIL import Image
    im = Image.fromarray(rgb)
    im.thumbnail((256, 256))
    q = im.quantize(colors=n)
    pal = q.getpalette()
    counts = sorted(q.getcolors(maxcolors=256) or [], reverse=True)
    total = sum(c for c, _ in counts) or 1
    return [{"hex": "#%02X%02X%02X" % tuple(pal[3 * i:3 * i + 3]), "share": round(c / total, 3)} for c, i in counts[:n]]


def cmd_build(a):
    from geo import erosion as geros, osm as gosm, region as greg, terrain as gter
    req_path = os.path.join(a.out, REQUEST)
    raw = os.path.join(a.out, RAW)
    if not os.path.isfile(req_path) or not os.path.isfile(os.path.join(raw, RAW_FILE["dem"])):
        raise Refused(f"{a.out}: no {REQUEST} / {RAW}/dem.npz – run georef.py fetch first")
    if a.grid < 32 or a.grid > 4096:
        raise Refused("--grid 32-4096")
    if not 0 <= a.cliff <= 1:
        raise Refused("--cliff 0..1")
    with open(req_path, encoding="utf-8") as f:
        area = json.load(f)
    ver = a.version or next_version(a.out)
    if not ver.isdigit():
        raise Refused(f"--version {ver!r}: digits (01, 02 ...)")
    ver = f"{int(ver):02d}"
    bdir = os.path.join(a.out, f"build_v{ver}")
    if os.path.exists(bdir):
        raise Refused(f"{bdir} exists: never overwritten, take --version {next_version(a.out)}")
    lat0, lon0 = area["center"]
    p = gproj.make(a.proj, lat0, lon0)
    frame = GridFrame(p, a.rot_deg)
    n, size_m, ring_m = a.grid, float(area["size_m"]), float(area["ring_m"])
    dem = load_raw(os.path.join(raw, RAW_FILE["dem"]))
    sample = latlon_sampler(dem, p)
    _, _, Xr, Yr = gter.grid_xy(n, size_m, a.rot_deg)
    layers = {"dem": True}
    wc = None
    if os.path.isfile(os.path.join(raw, RAW_FILE["worldcover"])):
        wc = nearest_grid(load_raw(os.path.join(raw, RAW_FILE["worldcover"])), p, Xr, Yr).astype(np.uint8)
        layers["worldcover"] = True
    vec = {}
    river_extra = None
    if os.path.isfile(os.path.join(raw, RAW_FILE["osm"])):
        with open(os.path.join(raw, RAW_FILE["osm"]), encoding="utf-8") as f:
            vec = gosm.vectors(json.load(f), frame)
        layers["osm"] = True
        masks = [gosm.rasterize_lines([r["pts"]], n, size_m, WATERWAY_WIDTH.get(r["kind"], 6.0) * a.river_width)
                 for r in vec["rivers"]]
        if vec["water"]:
            masks.append(gosm.rasterize_polygons([w["pts"] for w in vec["water"]], n, size_m))
        if masks:
            river_extra = np.logical_or.reduce(masks)
    arrays, stats = gter.heightfield(sample, n, size_m, ring_m, a.rot_deg, wc=wc, river_extra=river_extra,
                                     steep=a.steep, cliff=a.cliff, detail_amp=a.detail_amp,
                                     water_level=a.water_level, river_depth=a.river_depth, vscale=a.vscale,
                                     seed=a.seed, floor_window=a.floor_window)
    cell = size_m / (n - 1)
    if a.erosion > 0:
        prot = geros.protect_mask(arrays["plain_w"], arrays["river"])
        d, _ridge, _m = geros.erosion_delta(arrays["height"], cell, amp0=a.erosion, octaves=a.erosion_octaves,
                                            seed=a.seed, protect=prot)
        arrays["height"] = (arrays["height"] + d).astype(np.float32)
        arrays["erosion_delta"] = d
        stats["erosion_delta_std_m"] = round(float(d.std()), 2)
        stats.update(gter.slope_stats(arrays["height"], cell, arrays["river"] > 127))
    arrays["source"] = np.array("georef")
    reg = greg.region_map(arrays, vec, seed=a.seed + 4, quarry_radius=a.quarry_radius, keep_quarries=a.keep_quarries)
    stats["wc_pct"] = {str(int(k)): round(float((arrays["wc"] == k).mean() * 100), 1) for k in np.unique(arrays["wc"])}
    stats["quarry_px"] = reg["meta"]["quarry_px"]
    os.makedirs(os.path.join(bdir, "region"))
    save_npz(os.path.join(bdir, "terrain.npz"), **arrays)
    write_json(os.path.join(bdir, "terrain.json"), stats)
    save_npz(os.path.join(bdir, "region", "region.npz"), **reg["npz"])
    write_json(os.path.join(bdir, "region", "layout.json"), reg["layout"])
    write_json(os.path.join(bdir, "region", "region_map.json"), dict(reg["meta"], terrain="../terrain.npz"))
    for name, img in reg["images"].items():
        save_png(os.path.join(bdir, "region", f"{name}.png"), img)
    write_json(os.path.join(bdir, "vectors.json"), dict(vec, frame=AXES, credit=src.CREDITS["osm"]["credit"])
               if vec else {"frame": AXES})
    outputs = ["terrain.npz", "terrain.json", "region/region.npz", "region/layout.json", "region/region_map.json",
               "region/region_map.png", "vectors.json"]
    if os.path.isfile(os.path.join(raw, RAW_FILE["s2"])):
        rgb = s2_grid(load_raw(os.path.join(raw, RAW_FILE["s2"])), p, Xr, Yr)
        save_png(os.path.join(bdir, "s2_rgb.png"), rgb)
        write_json(os.path.join(bdir, "palette.json"), {"colors": palette(rgb), "note": "colour reference only"})
        layers["s2"] = True
        outputs += ["s2_rgb.png", "palette.json"]
    if a.preview:
        save_png(os.path.join(bdir, "preview.png"), gter.hillshade_preview(arrays["height"], cell, arrays["river"]))
        save_png(os.path.join(bdir, "quarry_mask.png"), reg["npz"]["quarry"])
        outputs += ["preview.png", "quarry_mask.png"]
    gj = {"version": 1, "build": f"build_v{ver}", "center": area["center"], "bbox_wgs84": area["bbox"],
          "size_m": size_m, "grid": n, "m_per_px": round(cell, 4), "projection": p.describe(), "rot_deg": a.rot_deg,
          "axes": AXES, "ring_m": ring_m, "layers": layers,
          "params": {k: getattr(a, k) for k in ("steep", "cliff", "detail_amp", "erosion", "erosion_octaves",
                                                "water_level", "river_depth", "vscale", "seed", "quarry_radius",
                                                "keep_quarries")},
          "credits": f"../{CREDITS_FILE}", "outputs": outputs, "built_utc": now_utc()}
    write_json(os.path.join(bdir, "georef.json"), gj)
    top = os.path.join(a.out, "georef.json")
    if not os.path.exists(top):
        write_json(top, dict(gj, credits=CREDITS_FILE))
    print(f"build   {bdir}  grid {n} · {cell:.2f} m/px · {p.kind} · layers {', '.join(layers)}")
    print(f"terrain h {stats['h_min']}..{stats['h_max']} m · slope >45° {stats['slope_gt45_pct']} % · >30° "
          f"{stats['slope_gt30_pct']} % · river {stats.get('river_pct', 0)} % · quarry px {stats['quarry_px']}")
    print("region  " + " · ".join(f"{k} {v}%" for k, v in reg["meta"]["area_pct"].items()))
    print(f"credits python3 tools/georef.py credits --out {a.out} --markdown  (into ASSETS.md / publish notes)")
    return 0


# --- credits --------------------------------------------------------------------------------------------------

def cmd_credits(a):
    path = os.path.join(a.out, CREDITS_FILE)
    if not os.path.isfile(path):
        raise Refused(f"{path}: not found (fetch writes it)")
    with open(path, encoding="utf-8") as f:
        rows = [json.loads(l) for l in f if l.strip()]
    seen = set()
    for r in rows:
        key = (r.get("layer"), r.get("credit"))
        if key in seen:
            continue
        seen.add(key)
        if a.markdown:
            print(f"- {r['credit']} – {r['source']} ({r['licence']}, {r['licence_url']})")
        else:
            print(f"{r['layer']:<11} {r['credit']} [{r['licence']}] {r.get('url', '')}")
    return 0


def cmd_plan(a):
    area, layers = area_of(a), layer_list(a.layers)
    plan = build_plan(a, area, layers)
    if a.probe:
        probe(plan, a)
    if a.json:
        print(json.dumps(plan, ensure_ascii=False, indent=1))
    else:
        print_plan(plan, a)
        print(f"next    python3 tools/georef.py fetch {' '.join(location_args(a))} --out {a.out} --yes   "
              "(downloads: ask the owner first)")
    return 0


def location_args(a):
    return ["--bbox", a.bbox] if a.bbox else ["--center", a.center, "--size-km", f"{a.size_km:g}"]


def main(argv=None):
    utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 1)[1])
    sp = ap.add_subparsers(dest="cmd", required=True)

    def where(p):
        p.add_argument("--center", help="LAT,LON of the centre (WGS84)")
        p.add_argument("--size-km", type=float, default=6.0, help="side of the square (default 6)")
        p.add_argument("--bbox", help="S,W,N,E instead of --center/--size-km")
        p.add_argument("--ring-km", type=float, default=12.0, help="DEM ring window for the cliff shaping (default 12)")
        p.add_argument("--layers", help="dem,worldcover,s2,osm (default all; dem required)")
        p.add_argument("--out", required=True, help="out/<project>/georef/<slug>")
        p.add_argument("--dem-file", help="a Copernicus DEM tile already on the PC (no download)")
        p.add_argument("--worldcover-file", help="a WorldCover tile already on the PC (no download)")
        p.add_argument("--max-cloud", type=float, default=20.0, help="Sentinel-2: highest cloud cover %% (default 20)")
        p.add_argument("--s2-dates", default="2023-01-01/2025-12-31", help="Sentinel-2 date range START/END")
        p.add_argument("--s2-item", help="pin one Sentinel-2 L2A item id")
    p = sp.add_parser("plan", help="what fetch would download (offline; --probe asks the hosts)")
    where(p)
    p.add_argument("--probe", action="store_true", help="exact sizes from COG headers + one STAC search (contacts the hosts)")
    p.add_argument("--json", action="store_true")
    p = sp.add_parser("fetch", help="download the windows (needs --yes)")
    where(p)
    p.add_argument("--yes", action="store_true", help="the owner agreed to the download")
    p = sp.add_parser("build", help="heightfield, region map, vectors from raw/")
    p.add_argument("--out", required=True)
    p.add_argument("--grid", type=int, default=1280, help="grid side in pixels (default 1280)")
    p.add_argument("--proj", choices=("local", "utm"), default="local", help="local equirectangular (default) or UTM")
    p.add_argument("--rot-deg", type=float, default=0.0, help="turn the grid CCW about the centre")
    p.add_argument("--steep", type=float, default=1.6, help="steep transfer t^(1/steep) (default 1.6)")
    p.add_argument("--cliff", type=float, default=0.0, help="0..1 cliff step blend (0.85 = strong cliffs)")
    p.add_argument("--detail-amp", type=float, default=7.0, help="ridged detail amplitude, m (default 7)")
    p.add_argument("--erosion", type=float, default=0.0, help="erosion filter amplitude, m (0 = off; e.g. 12)")
    p.add_argument("--erosion-octaves", type=int, default=3)
    p.add_argument("--water-level", type=float, default=1.9, help="water surface, m (default 1.9)")
    p.add_argument("--river-depth", type=float, default=1.2, help="river bed below the water level, m (default 1.2)")
    p.add_argument("--river-width", type=float, default=1.0, help="multiply the OSM waterway widths (default 1)")
    p.add_argument("--vscale", type=float, default=1.0, help="vertical scale (default 1)")
    p.add_argument("--floor-window", action="store_true", help="no water: floor = p3 of the whole ring window")
    p.add_argument("--quarry-radius", type=float, default=150.0, help="quarry filter radius around slopes > 35°, m")
    p.add_argument("--keep-quarries", action="store_true", help="do not replace quarries / industrial land")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--version", help="build_v<NN> (default: next free)")
    p.add_argument("--preview", action="store_true", help="also preview.png (hillshade) and quarry_mask.png")
    p = sp.add_parser("credits", help="print _credits.jsonl")
    p.add_argument("--out", required=True)
    p.add_argument("--markdown", action="store_true")
    a = ap.parse_args(argv)
    try:
        return {"plan": cmd_plan, "fetch": cmd_fetch, "build": cmd_build, "credits": cmd_credits}[a.cmd](a)
    except (Refused, gtiff.TiffError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
