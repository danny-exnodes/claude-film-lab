"""env.py demo: a sample sa ban built without GPU or downloads (numpy + scipy only), so the whole tool chain can be
seen and tested on any machine: procedural terrain (hills, a river valley) + regions, a kit of 3 kinds (tree, rock,
house: lathe meshes, LOD1 by env.py's own vertex clustering), scatter rules, a route flight high over the map, the
flight-aware scatter and the detail-corridor check (PASS expected).
Rewritten 2026-12-01 (#153: the round-4 file was lost, `env.py demo` failed on its import); same contract as
env.py cmd_demo reads: build(out, seed, say) -> {"corridor", "terrain", "regions", "kit_json", "rules", "flight",
"scatter", "corridor_json"}. Files (all new in an empty --out): terrain.npz, region.npz, kit/ (assets, kit.json,
KIT-INDEX.md), rules.json, flight.json, flight_samples.json, scatter_v01.npz + .json, corridor.json, demo.json.
"""
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import flight as fl  # noqa: E402
import glb  # noqa: E402
import kit as kitmod  # noqa: E402
import scatter as sc  # noqa: E402
import terrain as tr  # noqa: E402

SIZE_M = 3000.0
GRID = 256
NEAR, MID, FAR = 60.0, 400.0, 2500.0
# kind -> (id, height m, lathe profile [(radius, y)] in units of the height, segments)
ASSETS = {
    "tree": ("demo-cay-01", 12.0, [(0, 0), (0.05, 0), (0.05, 0.25), (0.28, 0.25), (0.18, 0.55), (0.1, 0.8), (0, 1)], 16),
    "rock": ("demo-da-01", 2.5, [(0, 0), (0.7, 0), (0.85, 0.3), (0.7, 0.7), (0.35, 0.95), (0, 1)], 12),
    "house": ("demo-nha-01", 6.0, [(0, 0), (0.9, 0), (0.9, 0.55), (1.0, 0.55), (0, 1)], 4),
}
RULES = {"version": 1, "rules": [
    {"kind": "tree", "regions": ["forest"], "density_per_ha": 6, "min_spacing_m": 9, "slope_deg": [0, 40],
     "scale": [0.8, 1.25]},
    {"kind": "rock", "regions": ["rock", "grass"], "density_per_ha": 1.5, "min_spacing_m": 12, "scale": [0.7, 1.6]},
    {"kind": "house", "regions": ["village"], "density_per_ha": 2, "min_spacing_m": 25, "slope_deg": [0, 12],
     "river_dist_m": [60, 600]},
]}
ROUTE = {"fps": 24, "fov_x": 65, "min_clear": 60, "smooth_s": 0.6, "segments": [
    {"type": "fly", "dur": 6, "pts": [[0.15, 0.8, 180], [0.35, 0.6, 170], [0.55, 0.5, 170], [0.75, 0.35, 180]],
     "look": "ahead"},
    {"type": "orbit", "dur": 4, "centre": [0.6, 0.45], "radius": 400, "a0": 120, "a1": 240, "agl": 200,
     "look_h": 0.8},
]}


def lathe(profile, height, segs):
    """A closed surface of revolution around Y (glTF up): profile [(r, y)] from the bottom centre to the top centre,
    in units of `height` -> (V, F)."""
    V, rings = [], []
    for r, y in profile:
        if r == 0:
            rings.append([len(V)])
            V.append([0.0, y * height, 0.0])
            continue
        ring = []
        for k in range(segs):
            a = 2 * math.pi * (k + 0.5) / segs
            ring.append(len(V))
            V.append([r * height * math.cos(a), y * height, r * height * math.sin(a)])
        rings.append(ring)
    F = []
    for lo, hi in zip(rings[:-1], rings[1:]):
        if len(lo) == 1 and len(hi) == 1:
            continue
        for k in range(segs):
            k1 = (k + 1) % segs
            if len(lo) == 1:
                F.append([lo[0], hi[k1], hi[k]])
            elif len(hi) == 1:
                F.append([lo[k], lo[k1], hi[0]])
            else:
                F += [[lo[k], lo[k1], hi[k1]], [lo[k], hi[k1], hi[k]]]
    return np.array(V, np.float64), np.array(F, np.int64)


def make_terrain(seed):
    """-> (height (n, n) metres, river mask, region classes) of a 3 km square: hills, a winding river valley."""
    rng = np.random.default_rng(seed)
    X, Y = tr.cell_xy(GRID, SIZE_M)
    h = np.zeros_like(X)
    for _ in range(14):
        cx, cy = rng.uniform(-1300, 1300, 2)
        s = rng.uniform(180, 520)
        h += rng.uniform(40, 240) * np.exp(-((X - cx) ** 2 + (Y - cy) ** 2) / (2 * s * s))
    phase = rng.uniform(0, math.pi)
    river_y = 380 * np.sin(X / 700.0 + phase)
    d = np.abs(Y - river_y)
    h *= np.clip(d / 500.0, 0.15, 1.0)                       # a valley along the river
    h += 8.0
    river = d < 40
    h[river] = np.minimum(h[river], 4.0)
    names = list(tr.REGION_NAMES)
    cls = np.full(h.shape, names.index("grass"), np.uint8)
    cls[h > 60] = names.index("forest")
    slope = tr.slope_deg({"height": h.astype(np.float32), "size_m": SIZE_M})
    cls[(slope > 30) & (h > 40)] = names.index("rock")
    cls[(d >= 40) & (d < 160) & (h < 40)] = names.index("rice")
    vx = 300.0
    vy = 380 * math.sin(vx / 700.0 + phase) + 260.0         # a village on the north bank
    village = ((X - vx) ** 2 + (Y - vy) ** 2 < 260 ** 2) & (d > 70) & (slope < 15)
    cls[village] = names.index("village")
    cls[river] = names.index("river")
    return h.astype(np.float32), river, cls


def make_kit(folder, say):
    kit = os.path.join(folder, "kit")
    src = os.path.join(folder, "_meshes")
    os.makedirs(src, exist_ok=True)
    for kind, (aid, height, prof, segs) in ASSETS.items():
        V, F = lathe(prof, height, segs)
        p = os.path.join(src, f"{aid}.glb")
        glb.write_glb(p, V, F)
        kitmod.add(kit, aid, kind, p, height, "procedural", "CC0 (lab demo, tools/env/demo.py)", tags=["demo"])
        kitmod.lod(kit, aid, 0.5)
        say(f"  kit {kind}: {aid} ({len(F)} triangles)")
    kitmod.index(kit)
    return os.path.join(kit, "kit.json")


def _write_json(path, data):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.write("\n")
    return path


def build(out, seed=1, say=print):
    """The demo sa ban in `out` (new or empty). -> dict of paths + the corridor verdict."""
    os.makedirs(out, exist_ok=True)
    say(f"demo sa ban (seed {seed}) -> {out}")
    h, river, cls = make_terrain(seed)
    terrain = tr.save_terrain(os.path.join(out, "terrain.npz"), h, SIZE_M, river=river, source="tools/env/demo.py")
    regions = tr.save_region(os.path.join(out, "region.npz"), cls)
    T, R = tr.load_terrain(terrain), tr.load_region(regions)
    say(f"  terrain {GRID}x{GRID} over {SIZE_M:g} m, height {h.min():.0f}..{h.max():.0f} m")
    kit_json = make_kit(out, say)
    kit, _base = kitmod.load_kit(kit_json)
    rules_p = _write_json(os.path.join(out, "rules.json"), RULES)
    rules, rsha = sc.load_rules(rules_p)
    flight_p = _write_json(os.path.join(out, "flight.json"), ROUTE)
    F = fl.load_flight(flight_p, T)
    samples_p = _write_json(os.path.join(out, "flight_samples.json"), fl.samples_json(F))
    S = sc.scatter(T, kit, rules, seed, R, None, F, NEAR, MID, FAR)
    scatter_p = os.path.join(out, "scatter_v01.npz")
    sc.save(scatter_p, S, {"tool": "tools/env/demo.py", "terrain": terrain, "kit": kit_json, "rules": rules_p,
                           "rules_sha256": rsha, "seed": seed, "regions": regions, "flight": flight_p})
    info = S["_info"]
    say(f"  scatter: {info['instances']} instances")
    inst = {"xyz": np.stack([S["x"], S["y"], S["z"]], 1), "lod": S["lod"]}
    rep = fl.corridor(F["samples"], F["fps"], T, inst, None, NEAR, 2.0, far=FAR)
    rep.update(tool="tools/env/demo.py corridor", flight=flight_p, terrain=terrain, scatter=scatter_p)
    corridor_p = _write_json(os.path.join(out, "corridor.json"), rep)
    say(f"  corridor: {rep['verdict']} ({rep['counts']['samples']} samples)")
    res = {"corridor": rep["verdict"], "terrain": terrain, "regions": regions, "kit_json": kit_json, "rules": rules_p,
           "flight": flight_p, "flight_samples": samples_p, "scatter": scatter_p, "corridor_json": corridor_p,
           "instances": info["instances"], "seed": seed}
    _write_json(os.path.join(out, "demo.json"), res)
    return res
