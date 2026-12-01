"""Rule-based scatter of kit assets over a sa ban (env.py scatter), with the LOD of every instance chosen once per
shot from its distance to the whole flight path (static within the shot: no per-frame camera LOD, no popping).

rules.json: {"version": 1, "rules": [{"kind": "tree", "variants": "cay-*" (glob of kit ids, default every id of the
kind), "regions": ["forest"], "density_per_ha": 40, "min_spacing_m": 6, "slope_deg": [0, 35], "height_m": [lo, hi],
"river_dist_m": [lo, hi], "road_dist_m": [lo, hi], "scale": [0.8, 1.2]}, ...]} (every filter optional).
Sampling: a jittered grid (cell = sqrt(10000 / density) m) per rule, filtered by the rules, then a minimum spacing
per kind on a hash grid; deterministic per --seed, and a rule's instances do not change when another rule changes.
Every instance gets a stable id (hash of kind, cell, seed) and tint_rand = hash(id) in [0, 1): the colour variation
the materials read (Attribute node, type INSTANCER, tint_rand) instead of Object Info > Random, which would change
when the LOD swaps the object.
With --flight: distance to the path < near -> lod0, < mid -> lod1, < far -> impostor (lod1 when the asset has none),
beyond far or outside every sampled frustum (+ margin) -> culled (kept in the file, lod 3, for the corridor check).
Without a flight every instance is lod0.
Output S_v<NN>.npz: x y z yaw (rad) scl (n,3) kind variant lod (int indexes) tint_rand id, kinds variants lods
(names) + S_v<NN>.json (counts per kind and LOD, rules sha256, seed, inputs).
"""
import fnmatch
import hashlib
import json
import math
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:                      # siblings when loaded by path
    sys.path.insert(0, _HERE)
import flight as fl  # noqa: E402
import terrain as tr  # noqa: E402

LODS = ("lod0", "lod1", "impostor", "culled")
RULE_KEYS = {"kind", "variants", "regions", "density_per_ha", "min_spacing_m", "slope_deg", "height_m",
             "river_dist_m", "road_dist_m", "scale"}
M64 = (1 << 64) - 1


class ScatterError(Exception):
    """A refusal (exit 2)."""


def h64(*parts):
    """Stable 64-bit hash of the parts (blake2b), as a Python int."""
    return int.from_bytes(hashlib.blake2b("|".join(map(str, parts)).encode(), digest_size=8).digest(), "little")


def unit(x):
    """A 64-bit hash -> [0, 1)."""
    return (x & ((1 << 53) - 1)) / float(1 << 53)


def load_rules(path):
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    data = json.loads(raw)
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list) or not rules:
        raise ScatterError(f"{path}: {{\"rules\": [...]}} with at least one rule")
    for i, r in enumerate(rules):
        bad = set(r) - RULE_KEYS
        if bad:
            raise ScatterError(f"{path}: rule {i}: unknown key(s) {sorted(bad)} (known: {sorted(RULE_KEYS)})")
        if not r.get("kind") or not r.get("density_per_ha") or r["density_per_ha"] <= 0:
            raise ScatterError(f"{path}: rule {i}: kind and density_per_ha > 0 are required")
        for k in ("slope_deg", "height_m", "river_dist_m", "road_dist_m", "scale"):
            if k in r and (not isinstance(r[k], list) or len(r[k]) != 2 or r[k][0] > r[k][1]):
                raise ScatterError(f"{path}: rule {i}: {k} must be [lo, hi]")
        for name in r.get("regions") or []:
            if name not in tr.REGION_NAMES:
                raise ScatterError(f"{path}: rule {i}: region {name!r} is not one of {list(tr.REGION_NAMES)}")
    return rules, hashlib.sha256(raw.encode()).hexdigest()


def distance_raster(mask, size_m):
    """Metres from every cell to the nearest True cell of mask (inf when there is none)."""
    from scipy.ndimage import distance_transform_edt
    if mask is None or not np.any(mask):
        return None
    step = size_m / (mask.shape[0] - 1)
    return distance_transform_edt(~np.asarray(mask, bool)) * step


def roads_mask(layout, n, size_m, width_m=4.0):
    """Cells within width_m / 2 of a road polyline of layout.json (local metres)."""
    roads = (layout or {}).get("roads") or []
    if not roads:
        return None
    X, Y = tr.cell_xy(n, size_m)
    P = np.stack([X.ravel(), Y.ravel()], 1)
    d = np.full(len(P), np.inf)
    for line in roads:
        L = np.asarray(line, float)
        for a, b in zip(L[:-1], L[1:]):
            ab = b - a
            t = np.clip(((P - a) @ ab) / max(ab @ ab, 1e-9), 0, 1)
            d = np.minimum(d, np.linalg.norm(P - (a + t[:, None] * ab), axis=1))
    return (d <= width_m / 2).reshape(n, n)


def spacing_filter(xy, min_d):
    """Greedy minimum spacing (in the given order) on a hash grid. -> kept boolean."""
    if not min_d or min_d <= 0 or not len(xy):
        return np.ones(len(xy), bool)
    cell = min_d / math.sqrt(2)
    grid, keep = {}, np.zeros(len(xy), bool)
    for i, (x, y) in enumerate(xy):
        gx, gy = int(math.floor(x / cell)), int(math.floor(y / cell))
        ok = True
        for dx in (-2, -1, 0, 1, 2):
            for dy in (-2, -1, 0, 1, 2):
                j = grid.get((gx + dx, gy + dy))
                if j is not None and (xy[j][0] - x) ** 2 + (xy[j][1] - y) ** 2 < min_d * min_d:
                    ok = False
                    break
            if not ok:
                break
        if ok:
            grid[(gx, gy)] = i
            keep[i] = True
    return keep


def variants_of(kit, rule):
    pat = rule.get("variants") or "*"
    ids = [a["id"] for a in kit["assets"] if a["kind"] == rule["kind"] and fnmatch.fnmatchcase(a["id"], pat)]
    if not ids:
        raise ScatterError(f"rule {rule['kind']}: no kit asset of kind {rule['kind']!r} matches {pat!r}")
    return ids


def scatter(T, kit, rules, seed=1, R=None, layout=None, flight=None, near=60.0, mid=400.0, far=2500.0,
            margin=0.15, every=1):
    """-> dict of arrays + names + counts."""
    n = T["height"].shape[0]
    size = T["size_m"]
    slope = tr.slope_deg(T)
    river = (T.get("river") > 0) if T.get("river") is not None else (
        (R["cls"] == tr.REGION_NAMES.index("river")) if R is not None else None)
    rdist = distance_raster(river, size)
    roads = roads_mask(layout, n, size)
    road_d = distance_raster(roads, size)
    kinds, variants = [], []
    cols = {k: [] for k in ("x", "y", "z", "yaw", "scl", "kind", "variant", "tint_rand", "id")}
    per_rule = []
    for ri, rule in enumerate(rules):
        ids = variants_of(kit, rule)
        if rule["kind"] not in kinds:
            kinds.append(rule["kind"])
        spacing = math.sqrt(10000.0 / rule["density_per_ha"])
        m = int(math.floor(size / spacing))
        rs = np.random.default_rng(h64("scatter", rule["kind"], rule.get("variants", "*"), seed) & M64)
        gi, gj = np.mgrid[0:m, 0:m]
        gi, gj = gi.ravel(), gj.ravel()
        jit = rs.random((len(gi), 2))
        x = -size / 2 + (gj + jit[:, 0]) * spacing
        y = size / 2 - (gi + jit[:, 1]) * spacing
        keep = np.ones(len(x), bool)
        if rule.get("regions"):
            if R is None:
                raise ScatterError(f"rule {rule['kind']}: regions {rule['regions']} need --regions R.npz")
            want = [tr.REGION_NAMES.index(r) for r in rule["regions"]]
            keep &= np.isin(tr.sample_grid(R["cls"], T, x, y), want)
        if "slope_deg" in rule:
            s = tr.sample_grid(slope, T, x, y)
            keep &= (s >= rule["slope_deg"][0]) & (s <= rule["slope_deg"][1])
        z = tr.height_at(T, x, y)
        if "height_m" in rule:
            keep &= (z >= rule["height_m"][0]) & (z <= rule["height_m"][1])
        if "river_dist_m" in rule:
            if rdist is None:
                raise ScatterError(f"rule {rule['kind']}: river_dist_m needs a river (terrain 'river' or --regions)")
            d = tr.sample_grid(rdist, T, x, y)
            keep &= (d >= rule["river_dist_m"][0]) & (d <= rule["river_dist_m"][1])
        if "road_dist_m" in rule:
            if road_d is None:
                raise ScatterError(f"rule {rule['kind']}: road_dist_m needs roads (--layout layout.json)")
            d = tr.sample_grid(road_d, T, x, y)
            keep &= (d >= rule["road_dist_m"][0]) & (d <= rule["road_dist_m"][1])
        idx = np.nonzero(keep)[0]
        sp = spacing_filter(np.stack([x[idx], y[idx]], 1), rule.get("min_spacing_m"))
        idx = idx[sp]
        lo, hi = rule.get("scale", [1.0, 1.0])
        for k in idx:
            iid = h64("inst", rule["kind"], ri, int(gi[k]), int(gj[k]), seed) & ((1 << 63) - 1)
            v = ids[h64("variant", iid) % len(ids)]
            if v not in variants:
                variants.append(v)
            s = lo + (hi - lo) * unit(h64("scale", iid))
            cols["x"].append(x[k])
            cols["y"].append(y[k])
            cols["z"].append(z[k])
            cols["yaw"].append(2 * math.pi * unit(h64("yaw", iid)))
            cols["scl"].append([s, s, s])
            cols["kind"].append(kinds.index(rule["kind"]))
            cols["variant"].append(variants.index(v))
            cols["tint_rand"].append(unit(h64("tint", iid)))
            cols["id"].append(iid)
        per_rule.append({"kind": rule["kind"], "candidates": int(len(x)), "after_rules": int(keep.sum()),
                         "placed": int(len(idx)), "cell_m": round(spacing, 2)})
    N = len(cols["x"])
    out = {"x": np.asarray(cols["x"], np.float32), "y": np.asarray(cols["y"], np.float32),
           "z": np.asarray(cols["z"], np.float32), "yaw": np.asarray(cols["yaw"], np.float32),
           "scl": np.asarray(cols["scl"], np.float32).reshape(N, 3), "kind": np.asarray(cols["kind"], np.int32),
           "variant": np.asarray(cols["variant"], np.int32), "tint_rand": np.asarray(cols["tint_rand"], np.float32),
           "id": np.asarray(cols["id"], np.int64), "kinds": np.array(kinds), "variants": np.array(variants),
           "lods": np.array(LODS)}
    lod = np.zeros(N, np.int32)
    lod_info = {"mode": "none (no flight): every instance lod0"}
    if flight is not None and N:
        S = flight["samples"]
        xyz = np.stack([out["x"], out["y"], out["z"]], 1).astype(float)
        d = fl.path_distance(xyz, S)
        lod = np.where(d < near, 0, np.where(d < mid, 1, np.where(d < far, 2, 3))).astype(np.int32)
        maybe = lod < 3
        vis = np.zeros(N, bool)
        vis[maybe] = fl.visible_any(xyz[maybe], S, margin=margin, every=every)
        lod[maybe & ~vis & (d >= near)] = 3
        has_imp = {a["id"]: bool((a.get("lod") or {}).get("impostor")) for a in kit["assets"]}
        no_imp = np.array([not has_imp.get(str(variants[v]), False) for v in out["variant"]], bool)
        fell = (lod == 2) & no_imp
        lod[fell] = 1
        lod_info = {"mode": "path", "near_m": near, "mid_m": mid, "far_m": far, "margin": margin,
                    "impostor_fallback_to_lod1": int(fell.sum()), "samples": int(len(S))}
    out["lod"] = lod
    counts = {}
    for ki, kname in enumerate(kinds):
        sel = out["kind"] == ki
        counts[kname] = {LODS[i]: int(((lod == i) & sel).sum()) for i in range(4)}
        counts[kname]["total"] = int(sel.sum())
    out["_info"] = {"instances": N, "per_rule": per_rule, "counts": counts, "lod": lod_info}
    return out


def save(path, S, meta):
    if os.path.exists(path):
        raise FileExistsError(path)
    arrays = {k: v for k, v in S.items() if not k.startswith("_")}
    np.savez_compressed(path, **arrays)
    side = os.path.splitext(path)[0] + ".json"
    info = dict(meta, **S["_info"])
    with open(side, "w", encoding="utf-8", newline="\n") as f:
        json.dump(info, f, indent=1, ensure_ascii=False)
        f.write("\n")
    return side


def load(path):
    z = np.load(path, allow_pickle=False)
    return {k: z[k] for k in z.files}
