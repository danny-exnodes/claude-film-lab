// COMPOSE.keys (tools/compose/keys.js): the shared keyframe format of the COMPOSE and TOON cameras.
// `node --test tests/js/keys.test.cjs` (tests/test_compose_js.py runs it from `python3 -m unittest discover -s tests`).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { loadKit, REPO } = require('./harness.cjs');

const VECTORS = JSON.parse(fs.readFileSync(path.join(REPO, 'tests', 'fixtures', 'keys', 'vectors.json'), 'utf8'));
const near = (a, b, eps = 1e-12, what = '') => assert.ok(Math.abs(a - b) <= eps, `${what} ${a} != ${b}`);
function same(a, b, eps, what) {
  if (b && typeof b === 'object' && !Array.isArray(b)) { for (const k of Object.keys(b)) same(a[k], b[k], eps, `${what}.${k}`); return; }
  if (Array.isArray(b)) { assert.equal(a.length, b.length, what); b.forEach((x, i) => near(a[i], x, eps, `${what}[${i}]`)); return; }
  near(a, b, eps, what);
}

test('shared vectors (tests/fixtures/keys/vectors.json, also checked against keys.py)', () => {
  const { C } = loadKit();
  for (const c of VECTORS.cases) same(C.keys(c.track, c.t, c.name), c.v, c.tol, c.name);
  assert.deepEqual(C.warnings, [], 'the vectors are all good tracks: no warning');
  for (const c of VECTORS.check) {
    const p = C.keys.check(c.track, { from: c.from, to: c.to, name: c.name });
    if (!c.problems.length) assert.deepEqual(p, [], c.name);
    else for (const want of c.problems) assert.ok(p.some((x) => x.includes(want)), `${c.name}: ${JSON.stringify(p)} has no "${want}"`);
  }
});

test('every ease at u = 0, 0.5 and 1 gives the end values and a share in between', () => {
  const { C } = loadKit();
  const eases = ['linear', 'in', 'out', 'inOut', 'inout', 'sine', 'ease', 'ease-in', 'ease-out', 'ease-in-out',
                 'bezier:[0.2,0.7,0.4,1]', [0.1, 0.2, 0.3, 0.9], 'spline', (u) => u * u];
  for (const e of eases) {
    const tr = [{ t: 2, v: 10, ease: e }, { t: 4, v: 20 }];
    near(C.keys(tr, 2), 10, 1e-12, `${e} at 0`);
    near(C.keys(tr, 4), 20, 1e-12, `${e} at 1`);
    const mid = C.keys(tr, 3);
    assert.ok(mid > 10 && mid < 20, `${e} at 0.5: ${mid}`);
  }
  // a two-key spline is the smoothstep (flat at both ends)
  near(C.keys([{ t: 0, v: 0, ease: 'spline' }, { t: 1, v: 1 }], 0.25), C.smooth(0.25));
  assert.deepEqual(C.warnings, []);
});

test('hold: the value until the next key, the jump exactly at it (right-continuous), also between frames', () => {
  const { C } = loadKit();
  const tr = [{ t: 1, v: [0, 0], ease: 'hold' }, { t: 2.5, v: [10, -5], ease: 'linear' }, { t: 3.5, v: [20, -5] }];
  assert.deepEqual(C.keys(tr, 0), [0, 0]);
  assert.deepEqual(C.keys(tr, 2.5 - 1e-9), [0, 0]);
  assert.deepEqual(C.keys(tr, 2.5), [10, -5]);
  assert.deepEqual(C.keys(tr, 3), [15, -5]);
  for (let f = 0; f < 4 * 96; f++) {                       // 1/96 s sub-samples of a 24 fps film (motion blur)
    const t = f / 96, v = C.keys(tr, t);
    assert.ok(v.every(Number.isFinite), `t=${t}`);
    if (t < 2.5) assert.deepEqual(v, [0, 0]);
  }
});

test('bezier: the CSS curves at their ends, ease ~ 0.8024 at 0.5, an overshooting curve leaves [v0, v1]', () => {
  const { C } = loadKit();
  const ease = C.keys.ease('ease');
  near(ease(0), 0); near(ease(1), 1); near(ease(0.5), 0.802403387584857, 1e-10);
  const over = [{ t: 0, v: 0, ease: 'bezier:[.3,-0.4,.7,1.4]' }, { t: 1, v: 1 }];
  let lo = 0, hi = 1;
  for (let i = 0; i <= 200; i++) { const v = C.keys(over, i / 200); lo = Math.min(lo, v); hi = Math.max(hi, v); }
  assert.ok(lo < -0.01 && hi > 1.01, `overshoot ${lo} .. ${hi}`);
  // flat x slope at the start (x1 = 0): bisection fallback, still exact at the ends and monotone in x
  const flat = C.keys.ease([0, 0.5, 1, 0.5]);
  let prev = -1;
  for (let i = 0; i <= 100; i++) { const v = flat(i / 100); assert.ok(Number.isFinite(v) && v >= prev - 1e-12); prev = v; }
});

test('spline: through every key, the slope continuous at the inner keys, flat at both ends', () => {
  const { C } = loadKit();
  const tr = [{ t: 0, v: [0, 1], ease: 'spline' }, { t: 0.7, v: [2, 0], ease: 'spline' }, { t: 2.4, v: [1, 3], ease: 'spline' },
              { t: 3, v: [4, 4] }];
  for (const k of tr) assert.deepEqual(C.keys(tr, k.t).map((x) => +x.toFixed(12)), k.v);
  for (const k of tr.slice(1, -1)) {
    const left = C.keys(tr, k.t).map((x, i) => (x - C.keys(tr, k.t - 1e-6)[i]) / 1e-6);
    const right = C.keys(tr, k.t + 1e-6).map((x, i) => (x - C.keys(tr, k.t)[i]) / 1e-6);
    left.forEach((s, i) => near(s, right[i], 1e-4, `slope at t=${k.t}`));
  }
  C.keys(tr, 1e-7).map((x, i) => (x - tr[0].v[i]) / 1e-7).forEach((s) => near(s, 0, 1e-4, 'flat start'));
  C.keys(tr, 3 - 1e-7).map((x, i) => (tr[3].v[i] - x) / 1e-7).forEach((s) => near(s, 0, 1e-4, 'flat end'));
});

test('object tracks, missing channels and value() for a plain value or a track', () => {
  const { C } = loadKit();
  const v = C.keys({ zoom: [{ t: 0, v: 1 }, { t: 2, v: 1.1 }], none: [] }, 1);
  near(v.zoom, 1.05); assert.equal(v.none, null);
  assert.equal(C.keys(undefined, 1), null);
  assert.equal(C.keys.value(0.4, 9), 0.4);
  near(C.keys.value([{ t: 0, v: 0, ease: 'linear' }, { t: 1, v: 2 }], 0.5), 1);
  assert.deepEqual(C.keys.span({ a: [{ t: 3, v: 0 }], b: [{ t: 1, v: 0 }, { t: 5, v: 1 }] }), [1, 5]);
  const m = C.keys.map([{ t: 0, v: 'L1', ease: 'hold' }, { t: 1, v: 'L4' }], (x) => ({ L1: 0.12, L4: 1 })[x]);
  assert.deepEqual(m, [{ t: 0, v: 0.12, ease: 'hold' }, { t: 1, v: 1 }]);
});

test('the value is a copy: changing it never changes the track or the next frame', () => {
  const { C } = loadKit();
  const tr = [{ t: 0, v: [1, 2] }];
  const a = C.keys(tr, 0); a[0] = 99;
  assert.deepEqual(C.keys(tr, 0), [1, 2]);
  assert.deepEqual(tr[0].v, [1, 2]);
});

test('bad input warns once per key and never yields NaN or throws', () => {
  const { C } = loadKit();
  const tr = [{ t: 0, v: 1 }, { t: NaN, v: 2 }, { t: 1, v: 'x' }, { t: 2, v: [1, 2] }, { t: 3, v: 4, ease: 'bouncy' }, null, { t: 4, v: 2 }];
  for (let i = 0; i < 3; i++) for (const t of [-1, 0.5, 2.5, 3.5, 9, NaN, Infinity]) {
    const v = C.keys(tr, t, 'cam.zoom');
    assert.ok(Number.isFinite(v), `t=${t}: ${v}`);
  }
  assert.equal(C.warnings.length, 6, C.warnings.join('\n'));
  for (const w of C.warnings) assert.match(w, /^keys cam\.zoom: /);
  assert.ok(C.warnings.some((w) => /unknown ease "bouncy": inOut used/.test(w)));
  // unsorted keys are sorted (with one warning)
  const kit2 = loadKit();
  near(kit2.C.keys([{ t: 2, v: 2, ease: 'linear' }, { t: 0, v: 0, ease: 'linear' }], 1, 'x'), 1);
  assert.match(kit2.C.warnings[0], /not in time order: sorted/);
  // an ease function returning NaN falls back to linear
  const kit3 = loadKit();
  near(kit3.C.keys([{ t: 0, v: 0, ease: () => NaN }, { t: 2, v: 2 }], 1), 1);
  assert.equal(kit3.C.warnings.length, 1);
  // names like constructor / toString are not eases
  assert.equal(kit3.C.keys.ease('constructor'), null);
  assert.equal(kit3.C.keys.ease('toString'), null);
});

test('check: every message kind, both windows, symbolic values, function eases noted', () => {
  const { C } = loadKit();
  const notes = [];
  assert.deepEqual(C.keys.check([{ t: 0, v: 'L1', ease: 'hold' }, { t: 2, v: 0.5 }], { strings: (s) => s === 'L1', notes }), []);
  assert.match(C.keys.check([{ t: 0, v: 'L9' }], { strings: (s) => s === 'L1' })[0], /v "L9" is not a finite number/);
  assert.deepEqual(C.keys.check([{ t: 0, v: 1, ease: (u) => u }, { t: 1, v: 2 }], { notes }), []);
  assert.match(notes[0], /function ease: not checked/);
  const film = C.keys.check([{ t: 0, v: 1 }, { t: 2, v: 2 }], { from: 4.5, to: 9, time: 'film', name: 'camera.keys.zoom', shot: 's02' });
  assert.deepEqual(film, ['keys camera.keys.zoom: key t=0 is outside shot s02 [4.5, 9] (film time)',
                          'keys camera.keys.zoom: key t=2 is outside shot s02 [4.5, 9] (film time)']);
  assert.deepEqual(C.keys.check([{ t: 0, v: 1 }, { t: 2, v: 2 }], { from: 4.5, to: 9, time: 'shot' }), []);
  assert.match(C.keys.check([{ t: 0, v: [NaN, 1] }])[0], /not a finite number or a list of finite numbers/);
  assert.match(C.keys.check([{ t: 0, v: 'subject', ease: 'spline' }, { t: 1, v: 2 }], { strings: () => true })[0], /cannot be a spline key/);
});

test('frames in any order and at repeated t are identical (no state between calls)', () => {
  const { C } = loadKit();
  const tr = { zoom: [{ t: 0, v: 1, ease: 'spline' }, { t: 3, v: 1.08, ease: 'spline' }, { t: 5, v: 1.1, ease: 'hold' }, { t: 6, v: 1.0 }],
               pan: [{ t: 0, v: [0, 0], ease: 'bezier:[.2,.8,.3,1]' }, { t: 6, v: [-60, 10] }] };
  const times = Array.from({ length: 6 * 24 + 1 }, (_, i) => i / 24);
  const fwd = times.map((t) => JSON.stringify(C.keys(tr, t)));
  const rev = times.slice().reverse().map((t) => JSON.stringify(C.keys(tr, t))).reverse();
  assert.deepEqual(fwd, rev);
  assert.deepEqual(times.map((t) => JSON.stringify(C.keys(tr, t))), fwd);
});
