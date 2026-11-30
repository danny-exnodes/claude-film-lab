// COMPOSE keys: one keyframe format for the COMPOSE camera (layers / seedance) and the TOON camera (method: code).
// Plain script, pure functions of (track, t): nothing is carried between calls, so frames can be drawn in any order
// (reverse, several workers, motion-blur sub-samples) and give the same bytes. tools/compose/keys.py is the Python
// mirror (same values, pinned by tests/fixtures/keys/vectors.json).
//
//   track = [{ t: 0, v: 1.0, ease: 'out' }, { t: 2.5, v: 1.08, ease: 'hold' }, { t: 4, v: 1.12 }]
//   COMPOSE.keys(track, 1.3)                          -> 1.04...      (a number, or an array: [x, y], [x, y, z])
//   COMPOSE.keys({ zoom: track, pan: [...] }, 1.3)     -> { zoom, pan } (an object of channels)
//
// A key: t (seconds, strictly increasing), v (a number or an array of numbers, the same length in every key) and ease,
// which shapes the segment from this key to the NEXT one (Theatre.js / CSS convention; the last key's ease is unused):
//   'linear' · 'in' · 'out' · 'inOut' (default; 'inout' also) · 'sine'   the COMPOSE.ease presets
//   'hold'                                     a step: the value stays until the next key's t, where it jumps
//   'bezier:[x1,y1,x2,y2]' or [x1, y1, x2, y2] CSS cubic-bezier (x1, x2 in 0..1; y may overshoot)
//   'ease' · 'ease-in' · 'ease-out' · 'ease-in-out'   the CSS names, as their standard beziers
//   'spline'                                   through the keys with tangents from the neighbours (no stop on a key;
//                                              zero slope at the first and last key)
//   a function u -> share (programmatic use; the preflight cannot check it)
// Before the first key: the first value; after the last: the last value.
// The 'spline' rule (Hermite, tangents from the neighbours over their time span, flat at both ends) is the idea of
// cinecode's CAM.path (github.com/sarpstar/cinecode, templates/quick/film.html; THIRD_PARTY.md): written anew here,
// no code copied.
(function (root) {
  'use strict';
  const C = root.COMPOSE = root.COMPOSE || {};
  const fin = (x) => typeof x === 'number' && Number.isFinite(x);
  const CSS = { ease: [0.25, 0.1, 0.25, 1], 'ease-in': [0.42, 0, 1, 1], 'ease-out': [0, 0, 0.58, 1], 'ease-in-out': [0.42, 0, 0.58, 1] };
  const ALIAS = { inout: 'inOut' };
  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);

  // CSS cubic-bezier(x1, y1, x2, y2) as u -> share. x(s) is solved by Newton steps from s = u, then bisection when
  // Newton does not converge (a flat slope): a fixed number of steps, the same in keys.py.
  function bezier(x1, y1, x2, y2) {
    const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
    const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
    const X = (s) => ((ax * s + bx) * s + cx) * s, Y = (s) => ((ay * s + by) * s + cy) * s;
    const dX = (s) => (3 * ax * s + 2 * bx) * s + cx;
    return (u) => {
      if (!(u > 0)) return 0;
      if (u >= 1) return 1;
      let s = u;
      for (let i = 0; i < 8; i++) {
        const e = X(s) - u, d = dX(s);
        if (Math.abs(e) < 1e-12) return Y(s);
        if (Math.abs(d) < 1e-9) break;
        s -= e / d;
      }
      if (!(s >= 0 && s <= 1) || Math.abs(X(s) - u) > 1e-9) {
        let lo = 0, hi = 1;
        s = u;
        for (let i = 0; i < 60; i++) {
          s = (lo + hi) / 2;
          if (X(s) < u) lo = s; else hi = s;
        }
      }
      return Y(s);
    };
  }

  // An ease spec -> a function u -> share, the string 'hold' or 'spline', or null when it is not one.
  const bezierCache = new Map();
  function easeOf(spec) {
    if (spec == null) return C.ease.inOut;
    if (typeof spec === 'function') return spec;
    let p = null;
    if (Array.isArray(spec)) p = spec;
    else if (typeof spec === 'string') {
      const name = own(ALIAS, spec) ? ALIAS[spec] : spec;
      if (name === 'hold' || name === 'spline') return name;
      if (own(C.ease, name)) return C.ease[name];
      if (own(CSS, name)) p = CSS[name];
      else {
        const m = name.match(/^bezier:\s*\[([^\]]*)\]$/);
        if (!m) return null;
        p = m[1].split(',').map((x) => (x.trim() === '' ? NaN : Number(x)));
      }
    } else return null;
    if (p.length !== 4 || !p.every(fin) || p[0] < 0 || p[0] > 1 || p[2] < 0 || p[2] > 1) return null;
    const key = p.join(',');
    if (!bezierCache.has(key)) bezierCache.set(key, bezier(p[0], p[1], p[2], p[3]));
    return bezierCache.get(key);
  }

  const kindOf = (v) => (fin(v) ? 1 : Array.isArray(v) && v.length && v.every(fin) ? 'a' + v.length : null);
  const describe = (v) => (Array.isArray(v) ? `[${v.length} values]` : typeof v === 'string' ? JSON.stringify(v) : String(v));

  // The keys a track can be evaluated with: bad keys dropped, unsorted keys sorted, unknown eases -> inOut, each with
  // one kit warning (COMPOSE.warn, once per key). -> [{ t, v, e }] (e = resolved ease), possibly empty.
  function clean(track, name) {
    const out = [];
    if (!Array.isArray(track)) return out;
    let kind = null;
    track.forEach((k, i) => {
      const at = `keys ${name}: key ${i}`;
      if (!k || typeof k !== 'object' || Array.isArray(k)) { C.warn(`${at} is not { t, v, ease }: dropped`, `keys:${name}:${i}:shape`); return; }
      if (!fin(k.t)) { C.warn(`${at}: t ${describe(k.t)} is not a finite number: dropped`, `keys:${name}:${i}:t`); return; }
      const kv = kindOf(k.v);
      if (!kv) { C.warn(`${at} (t=${k.t}): v ${describe(k.v)} is not a finite number or array of numbers: dropped`, `keys:${name}:${i}:v`); return; }
      if (kind && kv !== kind) { C.warn(`${at} (t=${k.t}): v ${describe(k.v)} is not the same kind as the first key: dropped`, `keys:${name}:${i}:kind`); return; }
      kind = kind || kv;
      let e = easeOf(k.ease);
      if (!e) { C.warn(`${at} (t=${k.t}): unknown ease ${describe(k.ease)}: inOut used`, `keys:${name}:${i}:ease`); e = C.ease.inOut; }
      out.push({ t: k.t, v: k.v, e, i });
    });
    for (let j = 1; j < out.length; j++) {
      if (out[j].t < out[j - 1].t) {
        C.warn(`keys ${name}: keys are not in time order: sorted`, `keys:${name}:order`);
        out.sort((a, b) => a.t - b.t || a.i - b.i);
        break;
      }
    }
    return out;
  }

  const lerpV = (a, b, s) => (typeof a === 'number' ? a + (b - a) * s : a.map((x, j) => x + (b[j] - x) * s));
  // Hermite slope at key j (value units per second): from its neighbours, 0 at the first and last key.
  const slope = (K, j, c) => {
    if (j <= 0 || j >= K.length - 1) return 0;
    const a = K[j - 1], b = K[j + 1], dt = b.t - a.t;
    if (!(dt > 0)) return 0;
    return ((c == null ? b.v : b.v[c]) - (c == null ? a.v : a.v[c])) / dt;
  };
  function hermite(K, i, u) {
    const a = K[i], b = K[i + 1], dt = b.t - a.t, u2 = u * u, u3 = u2 * u;
    const h00 = 2 * u3 - 3 * u2 + 1, h10 = u3 - 2 * u2 + u, h01 = -2 * u3 + 3 * u2, h11 = u3 - u2;
    const one = (c) => h00 * (c == null ? a.v : a.v[c]) + h10 * dt * slope(K, i, c)
      + h01 * (c == null ? b.v : b.v[c]) + h11 * dt * slope(K, i + 1, c);
    return typeof a.v === 'number' ? one(null) : a.v.map((_, c) => one(c));
  }

  // The value of cleaned keys K at t.
  function at(K, t) {
    const n = K.length;
    if (t <= K[0].t) return K[0].v;
    if (t >= K[n - 1].t) return K[n - 1].v;
    let lo = 0, hi = n - 1;                  // the last key with K[i].t <= t (two keys at one t: the later one wins)
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (K[mid].t <= t) lo = mid; else hi = mid; }
    const a = K[lo], b = K[lo + 1], dt = b.t - a.t;
    if (!(dt > 0) || a.e === 'hold') return a.v;
    const u = (t - a.t) / dt;
    if (a.e === 'spline') return hermite(K, lo, u);
    let s = a.e(u);
    if (!fin(s)) { C.warn(`keys: an ease function returned ${s} at u=${u.toFixed(3)}: linear used`, 'keys:fn-nan'); s = u; }
    return lerpV(a.v, b.v, s);
  }
  const copy = (v) => (Array.isArray(v) ? v.slice() : v);
  const isTrack = (x) => Array.isArray(x);
  const isChannels = (x) => !!x && typeof x === 'object' && !Array.isArray(x);

  // COMPOSE.keys(track, t, name?) -> value; an object of channels -> { channel: value } (a channel with no usable key
  // is null); no track or no usable key -> null.
  C.keys = (track, t, name = 'track') => {
    if (isChannels(track)) {
      const out = {};
      for (const [ch, tr] of Object.entries(track)) out[ch] = C.keys(tr, t, `${name}.${ch}`);
      return out;
    }
    if (!isTrack(track)) return null;
    const K = clean(track, name);
    if (!K.length) {
      if (track.length) C.warn(`keys ${name}: no usable key`, `keys:${name}:empty`);
      return null;
    }
    if (!fin(t)) { C.warn(`keys ${name}: time ${t} is not a finite number: the first key used`, `keys:${name}:time`); return copy(K[0].v); }
    return copy(at(K, t));
  };

  // Problems of a track as strings (empty = good). opts: { from, to } the shot in film seconds: a track is accepted
  // when all its keys lie in [from, to] (film time) or in [0, to - from] (shot time); time: 'film' | 'shot' accepts
  // only that one. name: for the messages. strings(v) -> true for a symbolic value the caller resolves (a plate id,
  // 'subject'). fn: 'warn' (default) lists a function ease in opts.notes instead of the problems.
  C.keys.check = (track, opts = {}) => {
    const name = opts.name || 'track', bad = [];
    const symbolic = typeof opts.strings === 'function' ? opts.strings : () => false;
    if (!isTrack(track)) return [`keys ${name}: not a list of keys [{ t, v, ease }]`];
    if (!track.length) return [`keys ${name}: no keys`];
    let kind = null, prev = null;
    track.forEach((k, i) => {
      const at = `keys ${name}: key ${i}`;
      if (!k || typeof k !== 'object' || Array.isArray(k)) { bad.push(`${at} is not { t, v, ease }`); return; }
      for (const f of Object.keys(k)) if (!['t', 'v', 'ease'].includes(f)) bad.push(`${at}: unknown field "${f}" (a key has t, v, ease)`);
      if (!fin(k.t)) bad.push(`${at}: t ${describe(k.t)} is not a finite number`);
      else {
        if (prev != null && !(k.t > prev)) bad.push(`${at}: t=${k.t} does not come after t=${prev} (times must increase)`);
        prev = k.t;
      }
      const kv = typeof k.v === 'string' && symbolic(k.v) ? 's' : kindOf(k.v);
      if (!kv) bad.push(`${at}: v ${describe(k.v)} is not a finite number or a list of finite numbers`);
      else if (kv !== 's') {
        if (kind && kv !== kind) bad.push(`${at}: v ${describe(k.v)} is not the same kind as the first key's`);
        kind = kind || kv;
      }
      if (typeof k.ease === 'function') { if (opts.notes) opts.notes.push(`keys ${name}: key ${i} has a function ease: not checked`); }
      else if (k.ease != null && !easeOf(k.ease)) bad.push(`${at}: unknown ease ${describe(k.ease)} (linear, in, out, inOut, sine, hold, spline, bezier:[x1,y1,x2,y2], ease-in, ...)`);
      if (k.ease === 'spline' && kv === 's') bad.push(`${at}: a symbolic value ${describe(k.v)} cannot be a spline key`);
    });
    const from = opts.from, to = opts.to;
    if (fin(from) && fin(to) && to > from) {
      const ts = track.map((k) => (k && fin(k.t) ? k.t : null)).filter((t) => t != null), eps = 1e-9;
      const film = ts.every((t) => t >= from - eps && t <= to + eps), shot = ts.every((t) => t >= -eps && t <= to - from + eps);
      const ok = opts.time === 'film' ? film : opts.time === 'shot' ? shot : film || shot;
      if (!ok) {
        const len = +(to - from).toFixed(6), shotName = opts.shot ? `shot ${opts.shot}` : 'the shot';
        const inFilm = (t) => t >= from - eps && t <= to + eps, inShot = (t) => t >= -eps && t <= len + eps;
        const inside = opts.time === 'film' ? inFilm : opts.time === 'shot' ? inShot : (t) => inFilm(t) || inShot(t);
        const where = opts.time === 'film' ? `[${from}, ${to}] (film time)` : opts.time === 'shot' ? `[0, ${len}] (shot time)`
          : `[${from}, ${to}] (film time) and [0, ${len}] (shot time)`;
        const outside = ts.filter((t) => !inside(t));
        for (const t of outside) bad.push(`keys ${name}: key t=${t} is outside ${shotName} ${where}`);
        if (!outside.length) bad.push(`keys ${name}: some keys are in film time [${from}, ${to}], others in shot time [0, ${len}]: use one`);
      }
    }
    return bad;
  };

  C.keys.ease = (spec) => easeOf(spec);
  C.keys.bezier = bezier;
  C.keys.CSS = CSS;
  // [first t, last t] of a track or of every channel together; null when there is no key with a finite t.
  C.keys.span = (track) => {
    const ts = [];
    const add = (tr) => { if (isTrack(tr)) for (const k of tr) if (k && fin(k.t)) ts.push(k.t); };
    if (isChannels(track)) Object.values(track).forEach(add); else add(track);
    return ts.length ? [Math.min(...ts), Math.max(...ts)] : null;
  };
  // A copy of the track with every value mapped: fn(v, key, channel) -> new v (resolve a plate id to its depth, a
  // point to a distance). Times and eases are kept.
  C.keys.map = (track, fn, channel) => {
    if (isChannels(track)) {
      const out = {};
      for (const [ch, tr] of Object.entries(track)) out[ch] = C.keys.map(tr, fn, ch);
      return out;
    }
    if (!isTrack(track)) return track;
    return track.map((k) => (k && typeof k === 'object' && !Array.isArray(k) ? Object.assign({}, k, { v: fn(k.v, k, channel) }) : k));
  };
  // A list of keys (its first item is a { t, v } object), as opposed to a plain value that is also an array ([x, y, z]).
  const looksKeyed = (x) => Array.isArray(x) && x.length > 0 && !!x[0] && typeof x[0] === 'object' && !Array.isArray(x[0]);
  C.keys.isTrack = looksKeyed;
  // A track of one value, or a plain value, both read the same way: keys(track) at t, or the value itself.
  C.keys.value = (x, t, name) => (looksKeyed(x) ? C.keys(x, t, name) : x);
})(typeof window !== 'undefined' ? window : globalThis);
