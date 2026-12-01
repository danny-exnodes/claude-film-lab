#!/usr/bin/env python3
"""Keyframe tracks in Python: the mirror of tools/compose/keys.js (COMPOSE.keys). Standard library only.

A track is a list of keys {"t": seconds, "v": number | [numbers], "ease": ...}; t strictly increasing; the ease of a
key shapes the segment to the NEXT key. Eases: linear, in, out, inOut (also "inout"), sine, hold (a step),
spline (Hermite through the keys, tangents from the neighbours, flat at both ends), "bezier:[x1,y1,x2,y2]" or a list
[x1, y1, x2, y2] (CSS cubic-bezier), the CSS names ease, ease-in, ease-out, ease-in-out. Before the first key: the
first value; after the last: the last value. The same numbers as keys.js (tests/fixtures/keys/vectors.json pins both).

  from keys import evaluate, check, sample
  evaluate(track, t)                         -> value (a number or a list), None for no usable key
  check(track, start=None, end=None, name="keys", strings=None, time=None) -> list of problems (empty = good)
  sample(track, t0, t1, fps)                 -> [(t, value), ...]: bake a track for an engine that cannot express
                                                its ease (a Blender fcurve per frame)

  python3 tools/compose/keys.py check <track.json> [--from A --to B]   # problems of a track file, exit 1 if any
"""
import json
import math
import re
import sys

CSS = {"ease": (0.25, 0.1, 0.25, 1.0), "ease-in": (0.42, 0.0, 1.0, 1.0), "ease-out": (0.0, 0.0, 0.58, 1.0),
       "ease-in-out": (0.42, 0.0, 0.58, 1.0)}
ALIAS = {"inout": "inOut"}
NAMES = ("linear", "in", "out", "inOut", "sine", "hold", "spline", "ease", "ease-in", "ease-out", "ease-in-out")


def _clamp(k):
    return min(1.0, max(0.0, k))


def _in_out(k):
    k = _clamp(k)
    return 4 * k * k * k if k < 0.5 else 1 - math.pow(-2 * k + 2, 3) / 2


PRESETS = {
    "linear": _clamp,
    "in": lambda k: _clamp(k) ** 3,
    "out": lambda k: 1 - (1 - _clamp(k)) ** 3,
    "inOut": _in_out,
    "sine": lambda k: 0.5 - 0.5 * math.cos(math.pi * _clamp(k)),
}


def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def bezier(x1, y1, x2, y2):
    """CSS cubic-bezier as u -> share; the same Newton + bisection steps as keys.js."""
    cx = 3 * x1
    bx = 3 * (x2 - x1) - cx
    ax = 1 - cx - bx
    cy = 3 * y1
    by = 3 * (y2 - y1) - cy
    ay = 1 - cy - by

    def X(s):
        return ((ax * s + bx) * s + cx) * s

    def Y(s):
        return ((ay * s + by) * s + cy) * s

    def dX(s):
        return (3 * ax * s + 2 * bx) * s + cx

    def f(u):
        if not u > 0:
            return 0.0
        if u >= 1:
            return 1.0
        s = u
        for _ in range(8):
            e, d = X(s) - u, dX(s)
            if abs(e) < 1e-12:
                return Y(s)
            if abs(d) < 1e-9:
                break
            s -= e / d
        if not (0 <= s <= 1) or abs(X(s) - u) > 1e-9:
            lo, hi = 0.0, 1.0
            for _ in range(60):
                s = (lo + hi) / 2
                if X(s) < u:
                    lo = s
                else:
                    hi = s
        return Y(s)
    return f


def ease_of(spec):
    """An ease spec -> a function, "hold", "spline", or None when it is not one."""
    if spec is None:
        return PRESETS["inOut"]
    if callable(spec):
        return spec
    p = None
    if isinstance(spec, (list, tuple)):
        p = list(spec)
    elif isinstance(spec, str):
        name = ALIAS.get(spec, spec)
        if name in ("hold", "spline"):
            return name
        if name in PRESETS:
            return PRESETS[name]
        if name in CSS:
            p = list(CSS[name])
        else:
            m = re.fullmatch(r"bezier:\s*\[([^\]]*)\]", name)
            if not m:
                return None
            try:
                p = [float(x) if x.strip() else float("nan") for x in m[1].split(",")]
            except ValueError:
                return None
    else:
        return None
    if len(p) != 4 or not all(_finite(x) for x in p) or not (0 <= p[0] <= 1) or not (0 <= p[2] <= 1):
        return None
    return bezier(*p)


def _kind(v):
    if _finite(v):
        return 1
    if isinstance(v, (list, tuple)) and v and all(_finite(x) for x in v):
        return "a%d" % len(v)
    return None


def _clean(track):
    """Usable keys [(t, v, ease)], sorted; bad keys dropped, unknown eases -> inOut (keys.js warns the same way)."""
    out, kind = [], None
    if not isinstance(track, (list, tuple)):
        return out
    for i, k in enumerate(track):
        if not isinstance(k, dict) or not _finite(k.get("t")):
            continue
        kv = _kind(k.get("v"))
        if not kv or (kind and kv != kind):
            continue
        kind = kind or kv
        e = ease_of(k.get("ease"))
        out.append((float(k["t"]), k["v"] if kv == 1 else [float(x) for x in k["v"]], e or PRESETS["inOut"], i))
    out.sort(key=lambda x: (x[0], x[3]))
    return out


def _slope(K, j, c):
    if j <= 0 or j >= len(K) - 1:
        return 0.0
    a, b = K[j - 1], K[j + 1]
    dt = b[0] - a[0]
    if not dt > 0:
        return 0.0
    return ((b[1] if c is None else b[1][c]) - (a[1] if c is None else a[1][c])) / dt


def _hermite(K, i, u):
    a, b = K[i], K[i + 1]
    dt, u2 = b[0] - a[0], u * u
    u3 = u2 * u
    h00, h10, h01, h11 = 2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, -2 * u3 + 3 * u2, u3 - u2

    def one(c):
        return (h00 * (a[1] if c is None else a[1][c]) + h10 * dt * _slope(K, i, c)
                + h01 * (b[1] if c is None else b[1][c]) + h11 * dt * _slope(K, i + 1, c))
    return one(None) if not isinstance(a[1], list) else [one(c) for c in range(len(a[1]))]


def _lerp(a, b, s):
    if isinstance(a, list):
        return [x + (y - x) * s for x, y in zip(a, b)]
    return a + (b - a) * s


def _at(K, t):
    n = len(K)
    if t <= K[0][0]:
        return K[0][1]
    if t >= K[-1][0]:
        return K[-1][1]
    lo, hi = 0, n - 1
    while hi - lo > 1:
        mid = (lo + hi) >> 1
        if K[mid][0] <= t:
            lo = mid
        else:
            hi = mid
    a, b = K[lo], K[lo + 1]
    dt = b[0] - a[0]
    if not dt > 0 or a[2] == "hold":
        return a[1]
    u = (t - a[0]) / dt
    if a[2] == "spline":
        return _hermite(K, lo, u)
    s = a[2](u)
    if not _finite(s):
        s = u
    return _lerp(a[1], b[1], s)


def evaluate(track, t):
    """The value of a track at time t (a dict of channels -> a dict of values); None when nothing is usable."""
    if isinstance(track, dict):
        return {ch: evaluate(tr, t) for ch, tr in track.items()}
    K = _clean(track)
    if not K:
        return None
    v = K[0][1] if not _finite(t) else _at(K, float(t))
    return list(v) if isinstance(v, list) else v


def check(track, start=None, end=None, name="keys", strings=None, time=None):
    """Problems of a track (the same messages as COMPOSE.keys.check). start/end: the shot in film seconds; the keys
    must all lie in [start, end] (film time) or in [0, end - start] (shot time); time="film"|"shot" accepts only that
    one. strings(v) -> True for a symbolic value the caller resolves (an asset name, a plate id)."""
    symbolic = strings if callable(strings) else (lambda v: False)
    if not isinstance(track, (list, tuple)):
        return [f"keys {name}: not a list of keys [{{ t, v, ease }}]"]
    if not track:
        return [f"keys {name}: no keys"]
    bad, kind, prev = [], None, None
    for i, k in enumerate(track):
        at = f"keys {name}: key {i}"
        if not isinstance(k, dict):
            bad.append(f"{at} is not {{ t, v, ease }}")
            continue
        for f in k:
            if f not in ("t", "v", "ease"):
                bad.append(f'{at}: unknown field "{f}" (a key has t, v, ease)')
        t = k.get("t")
        if not _finite(t):
            bad.append(f"{at}: t {t!r} is not a finite number")
        else:
            if prev is not None and not t > prev:
                bad.append(f"{at}: t={t} does not come after t={prev} (times must increase)")
            prev = t
        v = k.get("v")
        kv = "s" if isinstance(v, str) and symbolic(v) else _kind(v)
        if not kv:
            bad.append(f"{at}: v {v!r} is not a finite number or a list of finite numbers")
        elif kv != "s":
            if kind and kv != kind:
                bad.append(f"{at}: v {v!r} is not the same kind as the first key's")
            kind = kind or kv
        e = k.get("ease")
        if e is not None and not callable(e) and ease_of(e) is None:
            bad.append(f"{at}: unknown ease {e!r} (linear, in, out, inOut, sine, hold, spline, bezier:[x1,y1,x2,y2], ease-in, ...)")
        if e == "spline" and kv == "s":
            bad.append(f"{at}: a symbolic value {v!r} cannot be a spline key")
    if _finite(start) and _finite(end) and end > start:
        eps = 1e-9
        ts = [k["t"] for k in track if isinstance(k, dict) and _finite(k.get("t"))]
        length = round(end - start, 6)

        def in_film(x):
            return start - eps <= x <= end + eps

        def in_shot(x):
            return -eps <= x <= length + eps
        film, shot = all(in_film(x) for x in ts), all(in_shot(x) for x in ts)
        ok = film if time == "film" else shot if time == "shot" else (film or shot)
        if not ok:
            inside = in_film if time == "film" else in_shot if time == "shot" else (lambda x: in_film(x) or in_shot(x))
            where = (f"[{start:g}, {end:g}] (film time)" if time == "film" else f"[0, {length:g}] (shot time)" if time == "shot"
                     else f"[{start:g}, {end:g}] (film time) and [0, {length:g}] (shot time)")
            outside = [x for x in ts if not inside(x)]
            for x in outside:
                bad.append(f"keys {name}: key t={x:g} is outside the shot {where}")
            if not outside:
                bad.append(f"keys {name}: some keys are in film time [{start:g}, {end:g}], others in shot time [0, {length:g}]: use one")
    return bad


def sample(track, t0, t1, fps):
    """[(t, value)] every 1/fps from t0 to t1 (both ends included when t1 - t0 is a whole number of frames)."""
    if not (_finite(t0) and _finite(t1) and _finite(fps) and fps > 0 and t1 >= t0):
        raise ValueError(f"sample: needs t0 <= t1 and fps > 0 (got {t0}, {t1}, {fps})")
    n = int(math.floor((t1 - t0) * fps + 1e-9))
    return [(t0 + i / fps, evaluate(track, t0 + i / fps)) for i in range(n + 1)]


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    q = sp.add_parser("check", help="problems of a track file (JSON list of keys, or an object of channels)")
    q.add_argument("track", help="a JSON file")
    q.add_argument("--from", dest="start", type=float, help="shot start, film seconds")
    q.add_argument("--to", dest="end", type=float, help="shot end, film seconds")
    a = ap.parse_args(argv)
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    try:
        with open(a.track, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        print(f"ERROR {a.track}: {e}", file=sys.stderr)
        return 2
    tracks = data.items() if isinstance(data, dict) else [("track", data)]
    bad = [p for ch, tr in tracks for p in check(tr, a.start, a.end, name=ch)]
    for p in bad:
        print("ERROR " + p)
    print(f"keys: {len(bad)} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
