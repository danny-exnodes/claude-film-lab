"""Motion quality maths for method: blender (issues #86, #111). Pure Python (stdlib only): imported by
tools/blender/blender.py (motion-check, motion-test), tools/blender/scene.py and motion_bpy.py inside Blender, and the
unit tests.

Rotation keys (#111): an angle keyed from atan2 jumps -pi -> +pi between two frames; Blender then turns the object
360 degrees in one frame and motion blur smears it.

    unwrap([-3.14156, 3.14081])            # [-3.14156, -3.14237...]: continuous, the 0.05 degree step it really is
    yaw = unwrap_to(prev_yaw, yaw)          # one step, for scripts that key frame by frame
    rotation_jumps([(973, -3.14156), (974, 3.14081)])   # [{"level": "error", "step_deg": 359.96, ...}]

Motion metrics (#86) from the samples tools/blender/motion_probe.py writes inside Blender (motion_check.json v1):
    slide_mm      foot drift while it stands on the ground (mm)
    kink_deg      the body centreline bends in one place instead of along the body (degrees, "gãy khúc")
    pop_deg       the centreline's bend jumps from one frame to the next (degrees per frame)
    penetration   new intersecting face pairs between body parts against the rest pose (pairs)
    linear_ratio  LINEAR/CONSTANT keys among the keys of sparse transform curves (share 0..1)
    jerk_ratio    largest third difference of a main bone's path against its own typical one (times the median)
    rot_step_deg  largest rotation step of a rotation channel (degrees per frame; errors as rotation_jumps)
"""
import hashlib
import math
import statistics

VERSION = 1
TOOL = "tools/blender/blender.py motion-check"

# Limits a correct rig passes with margin and a deliberately broken one fails (calibrated on tools/blender/rigs/
# rig-demo: blender-method.md "Chuẩn chuyển động"). Flags --max-* override them per run.
THRESHOLDS = {"slide_mm": 5.0, "kink_deg": 6.0, "pop_deg": 6.0, "penetration": 0, "linear_ratio": 0.05,
              "jerk_ratio": 12.0, "rot_step_deg": 90.0}
METRICS = tuple(THRESHOLDS)
LABELS_VI = {"slide_mm": "Trượt chân (mm)", "kink_deg": "Gãy khúc (°)", "pop_deg": "Nhảy độ cong (°/khung)",
             "penetration": "Xuyên thân (cặp mặt)", "linear_ratio": "Key LINEAR (%)",
             "jerk_ratio": "Giật (lần trung vị)", "rot_step_deg": "Bước quay (°/khung)"}

# rotation_jumps defaults (DECISIONS 2.2): an ERROR needs a step > 90 deg/frame that is also a spike (> 10x the
# channel's median step) or a whole number of turns (360 k +- 20 deg); a constant fast spin keyed every frame is not one
MAX_STEP_DEG = 90.0
SPIKE_FACTOR = 10.0
TURN_TOL_DEG = 20.0
WARN_SPIKE_DEG = 20.0


# ------------------------------------------------------------------ angles (#111)
def unwrap_to(prev, value, period=2.0 * math.pi):
    """`value` shifted by whole periods to the one nearest `prev` (radians by default; period=360 for degrees)."""
    if prev is None:
        return float(value)
    return float(value) + period * round((float(prev) - float(value)) / period)


def unwrap(values, period=2.0 * math.pi):
    """A continuous copy of an angle series: each value moved by whole periods to the nearest of the previous one
    (numpy.unwrap for plain Python lists). Long spins keep winding past +-pi."""
    out, prev = [], None
    for v in values:
        prev = unwrap_to(prev, v, period)
        out.append(prev)
    return out


def _median(xs):
    return statistics.median(xs) if xs else 0.0


def rotation_jumps(keys, max_step_deg=MAX_STEP_DEG, spike_factor=SPIKE_FACTOR, turn_tol_deg=TURN_TOL_DEG,
                   warn_spike_deg=WARN_SPIKE_DEG, degrees=False):
    """Rotation steps of one Euler channel that a viewer sees as a flash. keys = [(frame, value)] (radians, or
    degrees with degrees=True), any order. -> [{"frame_a", "frame_b", "step_deg", "deg_per_frame", "level", "why"}]:
      error  a step > max_step_deg per frame that is also a spike (> spike_factor x the channel's median step per
             frame) or a whole number of turns (360 k +- turn_tol_deg): the -pi -> +pi wrap of an atan2 angle
      warn   any other step > max_step_deg per frame (a fast spin keyed every frame: wagon-wheel risk), or a spike
             > warn_spike_deg per frame in otherwise slow motion."""
    pts = sorted((float(f), float(v) if degrees else math.degrees(float(v))) for f, v in keys)
    steps = []
    for (fa, va), (fb, vb) in zip(pts, pts[1:]):
        df = fb - fa
        if df <= 0:
            continue
        d = abs(vb - va)
        steps.append((fa, fb, d, d / df))
    med = _median([s[3] for s in steps])
    out = []
    for fa, fb, d, per in steps:
        turns = round(d / 360.0)
        whole = turns >= 1 and abs(d - 360.0 * turns) <= turn_tol_deg
        spike = per > spike_factor * med
        level = why = None
        if per > max_step_deg and (spike or whole):
            level = "error"
            why = (f"{d:.1f}° in {fb - fa:g} frame(s): a whole turn (angle wrapped -180°/+180°; unwrap it)" if whole
                   else f"{per:.1f}°/frame, {per / med:.0f}x the channel's median step" if med > 0
                   else f"{per:.1f}°/frame in a channel that otherwise stands still")
        elif per > max_step_deg:
            level, why = "warn", f"{per:.1f}°/frame: fast spin (wagon-wheel risk under motion blur)"
        elif spike and per > warn_spike_deg:
            level, why = "warn", f"{per:.1f}°/frame, {per / med:.0f}x the channel's median step" if med > 0 else \
                f"{per:.1f}°/frame in a channel that otherwise stands still"
        if level:
            out.append({"frame_a": _num(fa), "frame_b": _num(fb), "step_deg": round(d, 3),
                        "deg_per_frame": round(per, 3), "level": level, "why": why})
    return out


def quaternion_flips(keys4):
    """Sign flips of a quaternion channel: keys4 = [(frame, w, x, y, z)]. Blender interpolates each component, so
    a key whose dot product with the previous one is negative swings the long way round through a near-zero
    quaternion. -> [{"frame_a", "frame_b", "dot", "level": "error", "why"}]."""
    pts = sorted((float(k[0]), [float(x) for x in k[1:5]]) for k in keys4)
    out = []
    for (fa, qa), (fb, qb) in zip(pts, pts[1:]):
        dot = sum(a * b for a, b in zip(qa, qb))
        if dot < 0:
            out.append({"frame_a": _num(fa), "frame_b": _num(fb), "dot": round(dot, 4), "level": "error",
                        "why": "quaternion sign flip (the rotation swings the long way round): negate the key"})
    return out


def channel_label(owner, data_path, index=None):
    """'boat rotation_euler[2]' / 'rig: pose.bones["neck"].rotation_euler[0]'."""
    idx = f"[{index}]" if index is not None and index >= 0 else ""
    return f"{owner} {data_path}{idx}" if not data_path.startswith("pose.") else f"{owner}: {data_path}{idx}"


def scan_channels(channels, **kw):
    """Rotation findings of many channels: [{"label", "kind": "euler"|"quat", "keys"}] -> findings with "channel"."""
    out = []
    for ch in channels:
        found = (quaternion_flips(ch["keys"]) if ch.get("kind") == "quat" else rotation_jumps(ch["keys"], **kw))
        for f in found:
            out.append(dict(f, channel=ch["label"]))
    return out


def finding_text(f):
    """'ERROR boat rotation_euler[2] frames 973-974: 360.0° in 1 frame(s): a whole turn ...'."""
    return f"{f['level'].upper()} {f.get('channel', '?')} frames {f['frame_a']}-{f['frame_b']}: {f['why']}"


def _num(x):
    return int(x) if float(x).is_integer() else round(float(x), 3)


# ------------------------------------------------------------------ vectors
def _sub(a, b):
    return [x - y for x, y in zip(a, b)]


def _norm(a):
    return math.sqrt(sum(x * x for x in a))


def _angle(u, v):
    nu, nv = _norm(u), _norm(v)
    if nu < 1e-12 or nv < 1e-12:
        return 0.0
    c = sum(x * y for x, y in zip(u, v)) / (nu * nv)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


# ------------------------------------------------------------------ metrics (#86)
def _metric(value, limit, ok, where=None, why=None, digits=3):
    m = {"value": None if value is None else round(float(value), digits), "limit": limit, "ok": ok}
    if value is None:
        m["why"] = why or "n/a"
    elif where:
        m["where"] = where
    return m


def contact_spans(track, height, min_frames=3):
    """Samples a foot stands on the ground: track = [(frame, x, y, z)] of its contact point. Contact = within
    max(5 mm, 0.75 % of the rig height) of the foot's lowest z over the action and slow vertically (less than the
    same tolerance per sample), runs of at least min_frames samples. The first and last sample of a run of 4+ are
    dropped: a foot rolling off or onto the ground is still inside the height band while it already moves.
    -> [[index, ...], ...]."""
    if len(track) < 2:
        return []
    tol = max(0.005, 0.0075 * float(height or 1.0))
    zmin = min(p[3] for p in track)
    on = []
    for i, p in enumerate(track):
        dz = abs(track[i][3] - track[i - 1][3]) if i else abs(track[1][3] - track[0][3])
        on.append(p[3] - zmin <= tol and dz <= tol)
    spans, cur = [], []
    for i, flag in enumerate(on + [False]):
        if flag:
            cur.append(i)
            continue
        if len(cur) >= min_frames:
            spans.append(cur[1:-1] if len(cur) >= 4 else cur)
        cur = []
    return spans


def ground_velocity(feet, height, root=None, mode="auto"):
    """Ground motion (metres per frame, [vx, vy]) removed from the foot positions before measuring slide.
    mode 0: none (feet must stay fixed in the world). A number M: the common stance direction at M metres per second
    is not known here, so a number is read as metres per FRAME along the median stance direction. auto: an in-place
    cycle (the root does not travel) walks on a treadmill = the median foot velocity over every contact frame; a
    rig whose root travels = 0."""
    if mode in (0, "0", 0.0):
        return [0.0, 0.0]
    if root and len(root) >= 2 and mode == "auto":
        travel = math.hypot(root[-1][1] - root[0][1], root[-1][2] - root[0][2])
        if travel > max(0.05, 0.1 * float(height or 1.0)):
            return [0.0, 0.0]
    vx, vy = [], []
    for track in feet.values():
        for span in contact_spans(track, height):
            for i, j in zip(span, span[1:]):
                df = track[j][0] - track[i][0]
                if df > 0:
                    vx.append((track[j][1] - track[i][1]) / df)
                    vy.append((track[j][2] - track[i][2]) / df)
    if not vx:
        return [0.0, 0.0]
    v = [_median(vx), _median(vy)]
    if mode not in ("auto", None):
        n = math.hypot(*v)
        speed = float(mode)
        return [v[0] / n * speed, v[1] / n * speed] if n > 1e-12 else [0.0, 0.0]
    return v


def slide_mm(feet, height, root=None, ground="auto"):
    """(mm, where) of the worst foot drift during a contact, the ground motion removed; (None, why) without
    contacts (a flying or swimming action)."""
    if not feet:
        return None, "no foot bones (film_feet, --feet, or bones named foot/toe/paw/hoof/claw/talon)"
    v = ground_velocity(feet, height, root, ground)
    worst, where = -1.0, None
    for name, track in sorted(feet.items()):
        for span in contact_spans(track, height):
            f0 = track[span[0]]
            for i in span:
                p = track[i]
                df = p[0] - f0[0]
                dx = p[1] - f0[1] - v[0] * df
                dy = p[2] - f0[2] - v[1] * df
                d = math.hypot(dx, dy)
                if d > worst:
                    worst, where = d, f"{name} frames {_num(f0[0])}-{_num(track[span[-1]][0])}"
    if worst < 0:
        return None, "no ground contact (flying, swimming or the feet never rest)"
    return worst * 1000.0, where


def turning_angles(points):
    """Turning angle (degrees) at each inner point of a polyline: 0 = straight on."""
    return [_angle(_sub(points[i], points[i - 1]), _sub(points[i + 1], points[i])) for i in range(1, len(points) - 1)]


def kink_pop(centrelines):
    """(kink_deg, kink_where, pop_deg, pop_where) of the body centreline over an action. centrelines = [(frame,
    [[x, y, z], ...])] (bin centroids along the spine, head to tail, same count every frame).
    kink: the largest change of the turning angle between neighbouring points (a bend concentrated at one joint).
    pop: the largest change of the turning angle at one point between consecutive samples (a bend that jumps)."""
    kink, kw, pop, pw, prev = 0.0, None, 0.0, None, None
    for frame, pts in centrelines:
        if len(pts) < 4:
            continue
        th = turning_angles(pts)
        for i in range(1, len(th)):
            d = abs(th[i] - th[i - 1])
            if d > kink:
                kink, kw = d, f"frame {_num(frame)} point {i + 1}/{len(pts)}"
        if prev is not None and len(prev[1]) == len(th):
            df = max(1e-9, frame - prev[0])
            for i, (a, b) in enumerate(zip(prev[1], th)):
                d = abs(b - a) / df
                if d > pop:
                    pop, pw = d, f"frames {_num(prev[0])}-{_num(frame)} point {i + 2}/{len(pts)}"
        prev = (frame, th)
    return kink, kw, pop, pw


def linear_ratio(fcurves):
    """(share, where, counted curves, dense curves) of LINEAR/CONSTANT keys on sparse transform curves (mean key
    spacing > 1.5 frames). Dense curves (baked, a key every frame) are reported but not counted. fcurves =
    [{"label", "keys": [[frame, value], ...], "interp": {"LINEAR": n, "BEZIER": n, "CONSTANT": n, ...}}]."""
    lin = tot = 0
    worst, wshare, counted, dense = None, -1.0, 0, 0
    for fc in fcurves:
        keys = fc.get("keys") or []
        n = len(keys)
        if n < 2:
            continue
        span = keys[-1][0] - keys[0][0]
        if span / (n - 1) <= 1.5:
            dense += 1
            continue
        counted += 1
        it = fc.get("interp") or {}
        k = int(it.get("LINEAR", 0)) + int(it.get("CONSTANT", 0))
        t = sum(int(v) for v in it.values()) or n
        lin, tot = lin + k, tot + t
        if t and k / t > wshare:
            wshare, worst = k / t, fc.get("label")
    if not tot:
        return None, None, counted, dense
    return lin / tot, (f"{worst} ({wshare:.0%} linear)" if worst and wshare > 0 else None), counted, dense


def jerk_ratio(tracks, fps=24.0):
    """(ratio, where, absolute m/s^3) of the main bones: largest |third difference| of a bone's world path over its
    median one. A floor (10 % of the jerk of a sine through the path's extent at the action's own length) keeps a
    still or uniformly moving bone from dividing by ~0. tracks = {bone: [(frame, x, y, z), ...]} every frame."""
    best, where, absolute = None, None, 0.0
    for name, tr in sorted(tracks.items()):
        if len(tr) < 5:
            continue
        p = [t[1:4] for t in tr]
        j = []
        for i in range(3, len(p)):
            d3 = [p[i][k] - 3 * p[i - 1][k] + 3 * p[i - 2][k] - p[i - 3][k] for k in range(3)]
            j.append(_norm(d3))
        ext = max(max(q[k] for q in p) - min(q[k] for q in p) for k in range(3))
        n = len(p)
        floor = 0.1 * max(ext, 1e-4) * (2 * math.pi / n) ** 3
        med = max(_median(j), floor)
        mx = max(j)
        i = j.index(mx)
        r = mx / med
        absolute = max(absolute, mx * fps ** 3)
        if best is None or r > best:
            best, where = r, f"{name} frame {_num(tr[i + 3][0])}"
    return best, where, absolute


def rot_step(fcurves_rot, **kw):
    """(largest deg/frame of any rotation step, findings, ok) over rotation channels [{"label", "kind", "keys"}]."""
    findings = scan_channels(fcurves_rot, **kw)
    worst = 0.0
    for ch in fcurves_rot:
        if ch.get("kind") == "quat":
            continue
        pts = sorted((float(f), math.degrees(float(v))) for f, v in ch["keys"])
        for (fa, va), (fb, vb) in zip(pts, pts[1:]):
            if fb > fa:
                worst = max(worst, abs(vb - va) / (fb - fa))
    errors = [f for f in findings if f["level"] == "error"]
    if errors:
        worst = max(worst, max(f.get("deg_per_frame", 0.0) for f in errors))
    return worst, findings, not errors


def action_metrics(sample, limits=None, ground="auto", skip=()):
    """motion_check.json `actions.<name>` from one action's samples (motion_probe.py). -> dict with metrics, ok."""
    lim = dict(THRESHOLDS, **(limits or {}))
    h = float(sample.get("height") or 1.0)
    m = {}
    if "slide_mm" in skip:
        m["slide_mm"] = _metric(None, lim["slide_mm"], None, why="skipped")
    else:
        v, w = slide_mm({k: [tuple(p) for p in tr] for k, tr in (sample.get("feet") or {}).items()}, h,
                        [tuple(p) for p in sample.get("root") or []], ground)
        m["slide_mm"] = _metric(v, lim["slide_mm"], None if v is None else v <= lim["slide_mm"],
                                where=w, why=w if v is None else None, digits=2)
    spine = sample.get("spine") or {}
    cl = [(c[0], c[1]) for c in spine.get("centrelines") or []]
    if cl and len(spine.get("bones") or []) >= 6:
        kink, kw, pop, pw = kink_pop(cl)
        m["kink_deg"] = _metric(kink, lim["kink_deg"], kink <= lim["kink_deg"], where=kw, digits=2)
        m["pop_deg"] = _metric(pop, lim["pop_deg"], pop <= lim["pop_deg"], where=pw, digits=2)
    else:
        why = spine.get("why") or "no chain of 6+ bones (film_spine, --spine)"
        m["kink_deg"] = _metric(None, lim["kink_deg"], None, why=why)
        m["pop_deg"] = _metric(None, lim["pop_deg"], None, why=why)
    pen = sample.get("penetration")
    if "penetration" in skip or not pen:
        m["penetration"] = _metric(None, lim["penetration"], None,
                                   why="skipped (--no-penetration)" if "penetration" in skip
                                   else (sample.get("penetration_why") or "no mesh deformed by the action"))
    else:
        counts = pen.get("counts") or []
        new = [max(0, c - int(pen.get("rest", 0))) for c in counts]
        worst = max(new) if new else 0
        fr = (pen.get("frames") or [None])[new.index(worst)] if new else None
        m["penetration"] = _metric(worst, lim["penetration"], worst <= lim["penetration"],
                                   where=f"frame {_num(fr)} ({pen.get('rest', 0)} pairs at rest)" if worst else None,
                                   digits=0)
        m["penetration"]["value"] = int(worst)
    v, w, counted, dense = linear_ratio(sample.get("fcurves") or [])
    if v is None:
        m["linear_ratio"] = _metric(None, lim["linear_ratio"], None,
                                    why=f"no sparse transform curves ({dense} baked curve(s))" if dense
                                    else "no transform curves")
    else:
        m["linear_ratio"] = _metric(v, lim["linear_ratio"], v <= lim["linear_ratio"], where=w, digits=4)
    v, w, absolute = jerk_ratio({k: [tuple(p) for p in tr] for k, tr in (sample.get("main") or {}).items()},
                                float(sample.get("fps") or 24))
    if v is None:
        m["jerk_ratio"] = _metric(None, lim["jerk_ratio"], None, why="no main bone with 5+ samples")
    else:
        m["jerk_ratio"] = _metric(v, lim["jerk_ratio"], v <= lim["jerk_ratio"], where=w, digits=2)
        m["jerk_ratio"]["abs_m_s3"] = round(absolute, 3)
    rot = sample.get("rotations") or []
    worst, findings, ok = rot_step(rot, max_step_deg=float(lim["rot_step_deg"]))
    if not rot:
        m["rot_step_deg"] = _metric(None, lim["rot_step_deg"], None, why="no keyed rotation channel")
    else:
        bad = next((f for f in findings if f["level"] == "error"), None)
        m["rot_step_deg"] = _metric(worst, lim["rot_step_deg"], ok, where=finding_text(bad) if bad else None)
    warnings = list(sample.get("warnings") or [])
    warnings += [finding_text(f) for f in findings if f["level"] == "warn"]
    ok_all = all(x["ok"] is not False for x in m.values())
    return {"fps": sample.get("fps"), "frames": sample.get("frames"), "owner": sample.get("owner"),
            "label_vi": sample.get("label_vi"), "bones": sample.get("bones") or {}, "metrics": m,
            "warnings": warnings, "ok": ok_all}


def report(samples, src, limits=None, ground="auto", skip=()):
    """motion_check.json v1 of a probe's samples document."""
    lim = dict(THRESHOLDS, **(limits or {}))
    actions = {name: action_metrics(s, lim, ground, skip) for name, s in (samples.get("actions") or {}).items()}
    sha = None
    try:
        with open(src, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        pass
    return {"tool": TOOL, "version": VERSION, "src": src, "src_sha256": sha, "collection": samples.get("collection"),
            "blender": samples.get("blender"), "thresholds": lim, "actions": actions,
            "ok": bool(actions) and all(a["ok"] for a in actions.values())}


def table(rep):
    """Printable lines: one block per action, `metric value limit OK|FAIL|n/a  where`."""
    lines = []
    for name, a in rep["actions"].items():
        head = f"{name} ({a.get('owner') or '?'}, frames {a['frames'][0]}-{a['frames'][1]} @ {a.get('fps')} fps)" \
            if a.get("frames") else name
        lines.append(f"{head}: {'OK' if a['ok'] else 'FAIL'}")
        for key in METRICS:
            mt = a["metrics"].get(key)
            if not mt:
                continue
            state = "n/a" if mt["ok"] is None else ("OK" if mt["ok"] else "FAIL")
            val = "-" if mt["value"] is None else f"{mt['value']:g}"
            note = mt.get("where") or mt.get("why") or ""
            lines.append(f"  {key:<13} {val:>10}  limit {mt['limit']:<6g} {state:<4}  {note}".rstrip())
        for w in a.get("warnings") or []:
            lines.append(f"  WARN {w}")
    return lines
