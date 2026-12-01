"""The four open-data sources of the geo-reference mode: URLs, windows, size estimates and the mandatory credit lines.

Only open data that may be used commercially with a credit. Never satellite or map imagery of commercial map
providers (their terms forbid automated collection and derived content): they are mood references for people only.

Base URLs are constants overridable by environment variables (the tests point them at a local fake server):
  FILM_GEOREF_DEM_URL, FILM_GEOREF_WORLDCOVER_URL, FILM_GEOREF_STAC_URL, FILM_GEOREF_OVERPASS_URL
"""
import math, os, urllib.parse

from geo.proj import m_per_deg

DEM_URL = "https://copernicus-dem-30m.s3.amazonaws.com"
WORLDCOVER_URL = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map"
STAC_URL = "https://earth-search.aws.element84.com/v1"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
S2_COLLECTION = "sentinel-2-l2a"
LAYERS = ("dem", "worldcover", "s2", "osm")

CREDITS = {
    "dem": {"source": "Copernicus DEM GLO-30 (AWS Open Data copernicus-dem-30m)",
            "licence": "Copernicus DEM licence (free, commercial use with credit)",
            "licence_url": "https://registry.opendata.aws/copernicus-dem/",
            "credit": "Produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH "
                      "2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved",
            "note": "check the licence PDF linked from the registry page before release"},
    "worldcover": {"source": "ESA WorldCover 10 m 2021 v200",
                   "licence": "CC BY 4.0", "licence_url": "https://creativecommons.org/licenses/by/4.0/",
                   "credit": "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed "
                             "by ESA WorldCover consortium", "note": ""},
    "s2": {"source": "Sentinel-2 L2A (AWS Open Data sentinel-cogs, STAC earth-search)",
           "licence": "Copernicus Sentinel data terms (free, commercial use with credit)",
           "licence_url": "https://registry.opendata.aws/sentinel-2-l2a-cogs/",
           "credit": "Contains modified Copernicus Sentinel data {year}", "note": "colour/palette reference only"},
    "osm": {"source": "OpenStreetMap (Overpass API)", "licence": "ODbL 1.0",
            "licence_url": "https://www.openstreetmap.org/copyright",
            "credit": "© OpenStreetMap contributors", "note": "derived database: keep the credit with the layout"},
}
WC_CLASSES = {10: "tree cover", 20: "shrubland", 30: "grassland", 40: "cropland", 50: "built-up", 60: "bare / sparse",
              70: "snow and ice", 80: "permanent water", 90: "herbaceous wetland", 95: "mangroves", 100: "moss and lichen"}

# Typical internal tiling and compression, for the offline size estimate (plan without --probe).
DEM_TILE_PX, DEM_BYTES_PER_PX = 1024, 3.9            # float32, deflate + predictor 3: hardly smaller than raw
WC_TILE_PX, WC_BYTES_PER_PX = 1024, 0.12              # uint8 classes compress well
S2_TILE_PX, S2_BYTES_PER_PX = 1024, 1.6               # 8-bit RGB visual, deflate
OSM_BYTES_PER_KM2 = 60_000                            # out geom JSON, rural to small-town density


def base(name):
    env = {"dem": "FILM_GEOREF_DEM_URL", "worldcover": "FILM_GEOREF_WORLDCOVER_URL", "stac": "FILM_GEOREF_STAC_URL",
           "osm": "FILM_GEOREF_OVERPASS_URL"}[name]
    default = {"dem": DEM_URL, "worldcover": WORLDCOVER_URL, "stac": STAC_URL, "osm": OVERPASS_URL}[name]
    return os.environ.get(env, "").strip().rstrip("/") or default


S2_ASSET_ORIGINS = ("https://sentinel-cogs.s3.us-west-2.amazonaws.com",)    # where earth-search's COGs live


def _origin(url):
    u = urllib.parse.urlsplit(str(url))
    return f"{u.scheme.lower()}://{(u.netloc or '').lower()}"


def check_asset_href(href):
    """A STAC asset href (it comes from a remote JSON answer) before any byte is fetched: only the known COG origin
    (https), or the origin of the configured STAC base (FILM_GEOREF_STAC_URL, a local fake server in the tests).
    Anything else (another host, http, file:, a private address) raises ValueError: no SSRF, no local file read."""
    origin = _origin(href)
    allowed = set(S2_ASSET_ORIGINS) | {_origin(base("stac"))}
    if origin not in allowed or not urllib.parse.urlsplit(str(href)).path:
        raise ValueError(f"STAC asset href {str(href)[:120]!r} is not on an allowed host ({', '.join(sorted(allowed))})")
    return href


def bbox_of(lat, lon, size_m):
    """(south, west, north, east) of a square of side size_m about (lat, lon)."""
    mlat, mlon = m_per_deg(lat)
    dlat, dlon = size_m / 2 / mlat, size_m / 2 / mlon
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def dem_tile(lat_floor, lon_floor):
    ns = "N" if lat_floor >= 0 else "S"
    ew = "E" if lon_floor >= 0 else "W"
    return f"Copernicus_DSM_COG_10_{ns}{abs(lat_floor):02d}_00_{ew}{abs(lon_floor):03d}_00_DEM"


def dem_tiles(bbox):
    s, w, n, e = bbox
    return [(la, lo, dem_tile(la, lo)) for la in range(math.floor(s), math.floor(n - 1e-12) + 1)
            for lo in range(math.floor(w), math.floor(e - 1e-12) + 1)]


def dem_url(name):
    return f"{base('dem')}/{name}/{name}.tif"


def wc_tile(lat, lon):
    la, lo = int(math.floor(lat / 3) * 3), int(math.floor(lon / 3) * 3)
    return la, lo, f"{'N' if la >= 0 else 'S'}{abs(la):02d}{'E' if lo >= 0 else 'W'}{abs(lo):03d}"


def wc_tiles(bbox):
    s, w, n, e = bbox
    out = {}
    for la in range(int(math.floor(s / 3) * 3), int(math.floor((n - 1e-12) / 3) * 3) + 1, 3):
        for lo in range(int(math.floor(w / 3) * 3), int(math.floor((e - 1e-12) / 3) * 3) + 1, 3):
            out[(la, lo)] = wc_tile(la, lo)[2]
    return list(out.values())


def wc_url(name):
    return f"{base('worldcover')}/ESA_WorldCover_10m_2021_v200_{name}_Map.tif"


def internal_tiles(px_w, px_h, tile_px):
    """Internal COG tiles a window of px_w x px_h touches, worst case (window not aligned to the tile grid)."""
    return (math.ceil(px_w / tile_px) + 1) * (math.ceil(px_h / tile_px) + 1) if px_w and px_h else 0


def estimate(layer, bbox, size_m):
    """{"tiles", "px", "bytes", "how"} offline estimate of one layer's download."""
    s, w, n, e = bbox
    mlat, mlon = m_per_deg((s + n) / 2)
    if layer == "dem":
        pw, ph = int((e - w) * 3600) + 4, int((n - s) * 3600) + 4
        tiles = [t[2] for t in dem_tiles(bbox)]
        b = min(internal_tiles(pw, ph, DEM_TILE_PX) * DEM_TILE_PX ** 2, (pw + DEM_TILE_PX) * (ph + DEM_TILE_PX)) \
            * DEM_BYTES_PER_PX
        return {"tiles": tiles, "px": [pw, ph], "bytes": int(b), "how": "1 arcsec float32, internal 1024 px tiles"}
    if layer == "worldcover":
        pw, ph = int((e - w) * 12000) + 4, int((n - s) * 12000) + 4
        b = internal_tiles(pw, ph, WC_TILE_PX) * WC_TILE_PX ** 2 * WC_BYTES_PER_PX
        return {"tiles": wc_tiles(bbox), "px": [pw, ph], "bytes": int(b), "how": "10 m uint8 classes"}
    if layer == "s2":
        pw, ph = int((e - w) * mlon / 10) + 4, int((n - s) * mlat / 10) + 4
        b = internal_tiles(pw, ph, S2_TILE_PX) * S2_TILE_PX ** 2 * S2_BYTES_PER_PX + 200_000
        return {"tiles": ["(one scene, chosen by the STAC search)"], "px": [pw, ph], "bytes": int(b),
                "how": "10 m RGB visual (TCI) of the least cloudy scene + one STAC search"}
    if layer == "osm":
        km2 = (e - w) * mlon * (n - s) * mlat / 1e6
        return {"tiles": ["(one Overpass query)"], "px": None, "bytes": int(km2 * OSM_BYTES_PER_KM2),
                "how": f"rivers, water, roads, places, buildings over {km2:.0f} km²"}
    raise ValueError(layer)


def overpass_query(bbox, timeout=90):
    s, w, n, e = bbox
    b = f"({s:.6f},{w:.6f},{n:.6f},{e:.6f})"
    return (f"[out:json][timeout:{timeout}];("
            f'way["waterway"~"^(river|stream|canal|ditch)$"]{b};'
            f'way["natural"="water"]{b};relation["natural"="water"]{b};'
            f'way["highway"~"^(primary|secondary|tertiary|unclassified|residential|track|path)$"]{b};'
            f'node["place"~"^(town|village|hamlet)$"]{b};'
            f'way["building"]{b};'
            f');out geom;')


def credit_line(layer, url, year=None, extra=None):
    c = dict(CREDITS[layer])
    c["credit"] = c["credit"].format(year=year or "")
    row = {"layer": layer, "source": c["source"], "url": url, "licence": c["licence"],
           "licence_url": c["licence_url"], "credit": c["credit"].strip(), "year": year, "note": c["note"]}
    row.update(extra or {})
    return row
