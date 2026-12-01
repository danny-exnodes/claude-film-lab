"""Rig maths of the sample rigs (issue #86): pure Python (stdlib only), used inside Blender by tools/blender/rigs/*.py
and by any agent rig script (load it by path, like scene.py loads spec.py), unit-tested outside Blender.

    bspline_weights(u, n)            cubic B-spline skin weights along a chain of n bones (<= 4 bones, sum 1)
    wave_angles(n, t, ...)           travelling wave head -> tail (snake, dragon, eel, tail)
    wing_pose(phase, p)              one flap: short downstroke, elbow/wrist/feathers lag the shoulder (overlapping
                                     action), the wing folds and the feathers supinate on the upstroke, the body bobs
    foot_cycle(phase, ...)           a foot locked on the ground in stance, a C1 swing with a sin^2 lift
    pelvis(phase, ...), toe_curl(phase, ...)
    spring_follow(drive, fps, ...)   damped spring follow-through (lag, bounded overshoot), stable at 12/24/60 fps
    spring_chain(drive, n, ...)      lag grows down a chain (whisker, mane, tail tip)
    two_bone_ik(root, target, l1, l2, pole), min_jerk(k)

Angles are degrees unless a name says otherwise; phase runs 0..1 over one cycle and every cyclic function is C1 at
the seam (phase 1 = phase 0).
"""
import math


# ------------------------------------------------------------------ skinning
def bspline_kernel(x):
    """Uniform cubic B-spline kernel (support -2..2, C2, sums to 1 over integer shifts)."""
    x = abs(x)
    if x < 1.0:
        return (4.0 - 6.0 * x * x + 3.0 * x ** 3) / 6.0
    if x < 2.0:
        return (2.0 - x) ** 3 / 6.0
    return 0.0


def bspline_weights(u, n_bones):
    """Skin weights of a point at u (0 = chain start, 1 = chain end) on a chain of n_bones equal bones: cubic
    B-spline basis centred on the bones, at most 4 influences, renormalised at the ends so they always sum to 1.
    -> [(bone index, weight)] sorted by bone. Rigid (one bone per point) skinning breaks the body into hinged
    segments ("gãy khúc"); 3-4 overlapping bones make it bend along its length."""
    n = int(n_bones)
    if n < 1:
        raise ValueError("n_bones must be >= 1")
    s = min(1.0, max(0.0, float(u))) * n
    out = []
    for i in range(max(0, int(math.floor(s - 2.5))), min(n, int(math.ceil(s + 2.5)))):
        w = bspline_kernel(s - (i + 0.5))
        if w > 1e-9:
            out.append((i, w))
    total = sum(w for _, w in out) or 1.0
    return [(i, w / total) for i, w in out]


def rigid_weights(u, n_bones):
    """The broken variant: one bone per point (the bone the point lies in)."""
    n = int(n_bones)
    return [(min(n - 1, int(min(1.0, max(0.0, float(u))) * n)), 1.0)]


# ------------------------------------------------------------------ waves (serpent, dragon, tail)
def wave_angles(n, t, amp_deg=18.0, wavelength_bones=12.0, period_s=1.6, envelope=(0.5, 1.0), phase=0.0):
    """Bend (degrees) of each of n bones at t seconds for a wave travelling head (bone 0) -> tail: amplitude
    eased from envelope[0] at the head to envelope[1] at the tail, wavelength in bones. A bend per bone of
    amp * 2 pi / wavelength keeps the body curve smooth when the skin weights are B-spline."""
    out = []
    for i in range(n):
        k = i / max(1, n - 1)
        env = envelope[0] + (envelope[1] - envelope[0]) * (0.5 - 0.5 * math.cos(math.pi * k))
        out.append(amp_deg * env * math.sin(2.0 * math.pi * (t / period_s - i / wavelength_bones) + phase))
    return out


# ------------------------------------------------------------------ wings
WING = {"amp": 48.0, "down": 0.42, "elbow_lag": 0.06, "wrist_lag": 0.11, "feather_lag": 0.16, "elbow_amp": 14.0,
        "wrist_amp": 16.0, "fold": 38.0, "twist": 22.0, "feather_amp": 10.0, "bob": 0.04, "offset": 6.0}


def stroke_phase(phase, down=0.42):
    """Warped phase: the wing goes down (warped 0 -> 0.5) in `down` of the cycle and up in the rest, smoothly:
    w(p) = p + k (1 - cos 2 pi p) / 2 pi, monotone and C-infinity at the seam (k < 1)."""
    p = phase % 1.0
    k = (0.5 - down) * 2.0 * math.pi / (1.0 - math.cos(2.0 * math.pi * down))
    if not -1.0 < k < 1.0:
        raise ValueError("down must keep the warp monotone (about 0.35..0.65)")
    return p + k * (1.0 - math.cos(2.0 * math.pi * p)) / (2.0 * math.pi)


def _up(w):
    """0 on the downstroke (warped phase 0..0.5), a C1 hump sin^2 on the upstroke (0.5..1)."""
    w = w % 1.0
    return math.sin(math.pi * (w - 0.5) / 0.5) ** 2 if w >= 0.5 else 0.0


def wing_pose(phase, p=None):
    """Pose of one wing at `phase` (0 = wing up, start of the downstroke). -> {joint: (x, y, z) degrees in the
    bone's own axes (x = flap up/down, y = twist about the bone, z = sweep fore/aft), "body_z": metres}.
    shoulder flaps; elbow, wrist and the feather groups follow with growing lag (overlapping action) and fold
    (elbow/wrist sweep back) on the upstroke; feathers pronate on the downstroke and supinate on the upstroke;
    the body bobs against the wing (up while the wing beats down)."""
    q = dict(WING, **(p or {}))

    def flap(lag):
        return math.cos(2.0 * math.pi * stroke_phase(phase - lag, q["down"]))

    def fold(lag):
        return _up(stroke_phase(phase - lag, q["down"]))

    def twist(lag):
        return math.sin(2.0 * math.pi * stroke_phase(phase - lag, q["down"]))

    sh = q["amp"] * flap(0.0) + q["offset"]
    return {      # left wing axes (bone along +X, z up): +z sweeps back toward the tail; mirror y, z for the right
        "shoulder": (sh, 0.0, 0.0),
        "elbow": (q["elbow_amp"] * flap(q["elbow_lag"]), 0.0, q["fold"] * fold(q["elbow_lag"])),
        "wrist": (q["wrist_amp"] * flap(q["wrist_lag"]), 0.0, -q["fold"] * 1.3 * fold(q["wrist_lag"])),
        "primaries": (q["feather_amp"] * flap(q["feather_lag"]), q["twist"] * twist(q["feather_lag"]),
                      0.4 * q["fold"] * fold(q["feather_lag"])),
        "secondaries": (0.6 * q["feather_amp"] * flap(q["feather_lag"]), 0.7 * q["twist"] * twist(q["feather_lag"]),
                        0.0),
        "body_z": -q["bob"] * flap(-0.05),
    }


# ------------------------------------------------------------------ legs
def foot_cycle(phase, duty=0.6, stride=0.6, lift=0.12):
    """Foot of a walk cycle in the world, one cycle = the body moving `stride` forward. Stance (phase 0..duty): the
    foot stays planted at x = 0 (no slide); swing (duty..1): it travels to x = stride along a cubic Hermite with zero
    end slopes (the stance velocity in the world: C1 at lift-off and touch-down) and lifts by sin^2 (zero vertical
    speed at both ends). -> (x, z, in_contact)."""
    p = phase % 1.0
    if p < duty:
        return 0.0, 0.0, True
    s = (p - duty) / (1.0 - duty)
    x = stride * (3.0 * s * s - 2.0 * s ** 3)
    z = lift * math.sin(math.pi * s) ** 2
    return x, z, False


def foot_world(phase_total, duty=0.6, stride=0.6, lift=0.12):
    """foot_cycle over many cycles: the planted spot moves `stride` per cycle. -> (x, z, in_contact)."""
    n = math.floor(phase_total)
    x, z, c = foot_cycle(phase_total - n, duty, stride, lift)
    return n * stride + x, z, c


def pelvis(phase, bob=0.02, sway=0.015):
    """Pelvis offsets of a biped walk: dips twice a cycle (lowest at each contact), sways toward the stance leg.
    -> (z, x)."""
    return -bob * math.cos(4.0 * math.pi * phase), sway * math.sin(2.0 * math.pi * phase)


def toe_curl(phase, duty=0.6, curl=35.0):
    """Toes curl while the foot swings (sin^2, zero at lift-off and touch-down) and lie flat in stance. Degrees."""
    p = phase % 1.0
    if p < duty:
        return 0.0
    return curl * math.sin(math.pi * (p - duty) / (1.0 - duty)) ** 2


# ------------------------------------------------------------------ secondary motion
def spring_follow(drive, fps, freq_hz=2.0, damping=0.45):
    """A damped spring that follows `drive` (one value per frame): x'' = w^2 (d - x) - 2 z w x', semi-implicit
    Euler with enough substeps per frame to stay stable at any fps. Starts at rest on drive[0]. -> list."""
    if not drive:
        return []
    w = 2.0 * math.pi * freq_hz
    dt = 1.0 / float(fps)
    sub = max(1, int(math.ceil(w * dt / 0.2)))
    h = dt / sub
    x, v = float(drive[0]), 0.0
    out = []
    prev = float(drive[0])
    for d in drive:
        d = float(d)
        for k in range(sub):
            target = prev + (d - prev) * (k + 1) / sub      # the drive moves smoothly inside the frame
            v += h * (w * w * (target - x) - 2.0 * damping * w * v)
            x += h * v
        prev = d
        out.append(x)
    return out


def spring_chain(drive, n, fps, freq_hz=2.5, damping=0.5, falloff=0.85):
    """n springs in a row, each following the one before (the first follows drive), each a bit softer: the lag
    grows toward the tip. -> [list per link]."""
    out, src = [], list(drive)
    f = freq_hz
    for _ in range(n):
        src = spring_follow(src, fps, f, damping)
        out.append(src)
        f *= falloff
    return out


# ------------------------------------------------------------------ IK and easing
def two_bone_ik(root, target, l1, l2, pole):
    """Joint (knee/elbow) position of a two-bone chain from `root` reaching for `target`, bending toward `pole`
    (all [x, y, z]). Out of reach: the chain points straight at the target. -> (joint, reached)."""
    d = [t - r for t, r in zip(target, root)]
    dist = math.sqrt(sum(x * x for x in d)) or 1e-9
    u = [x / dist for x in d]
    reach = min(dist, l1 + l2 - 1e-9)
    reached = dist <= l1 + l2 + 1e-9
    a = (l1 * l1 - l2 * l2 + reach * reach) / (2.0 * reach)
    h = math.sqrt(max(0.0, l1 * l1 - a * a))
    pv = [p - r for p, r in zip(pole, root)]
    along = sum(x * y for x, y in zip(pv, u))
    perp = [x - along * y for x, y in zip(pv, u)]
    pn = math.sqrt(sum(x * x for x in perp))
    if pn < 1e-9:
        perp = [0.0, 0.0, 1.0] if abs(u[2]) < 0.9 else [1.0, 0.0, 0.0]
        along = sum(x * y for x, y in zip(perp, u))
        perp = [x - along * y for x, y in zip(perp, u)]
        pn = math.sqrt(sum(x * x for x in perp))
    perp = [x / pn for x in perp]
    joint = [r + a * x + h * y for r, x, y in zip(root, u, perp)]
    return joint, reached


def min_jerk(k):
    """Minimum-jerk ease 10k^3 - 15k^4 + 6k^5: zero velocity and acceleration at both ends (human reaching)."""
    k = min(1.0, max(0.0, k))
    return k ** 3 * (10.0 - 15.0 * k + 6.0 * k * k)
