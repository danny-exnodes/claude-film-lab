// The TOON camera's keyed moves and focus (tools/toon/project.js move.keys, T.focusOf, toon.js frameState) under
// node --test. The depth-of-field pass itself (tools/toon/dof.js, WebGL) is rendered in tests/test_compose_keys.py.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const REPO = path.resolve(__dirname, '..', '..');
const py = fs.readFileSync(path.join(REPO, 'tools', 'compose', 'inline.py'), 'utf8');
const ORDER = py.match(/^TOON_ORDER = \[([^\]]+)\]/m)[1].split(',').map((s) => s.trim().replace(/^["']|["']$/g, ''));
for (const f of ['tools/compose/core.js', 'tools/compose/keys.js', ...ORDER.map((f) => 'tools/toon/' + f)]) {
  (new Function(fs.readFileSync(path.join(REPO, f), 'utf8')))();
}
const T = globalThis.TOON, C = globalThis.COMPOSE, V = T.v;
const giot = JSON.parse(fs.readFileSync(path.join(REPO, 'tools', 'toon', 'demo', 'giot.json'), 'utf8'));
const near = (a, b, eps = 1e-9, what = '') => assert.ok(Math.abs(a - b) <= eps, `${what} ${a} != ${b}`);
const nearV = (a, b, eps = 1e-9, what = '') => a.forEach((x, i) => near(x, b[i], eps, `${what}[${i}]`));
const reset = () => { T.warnings.length = 0; C.warnings.length = 0; };

// T.camera of TOON v1.2.0 (verbatim): the legacy move must keep these numbers.
function camera120(spec, t, follow) {
  const s = Object.assign({}, T.CAMERA_DEFAULT, spec || {});
  let pos = s.pos.slice(), target = s.target.slice(), fov = s.fov, roll = s.roll || 0;
  const m = s.move;
  if (m && m.t) {
    const k = C.easeOf(m.ease || 'inOut')(C.clamp((t - m.t[0]) / Math.max(1e-3, m.t[1] - m.t[0])));
    if (m.path && m.path.length) {
      const pts = [pos, ...m.path];
      pos = T.pathAt(pts, k);
      if (m.look === 'ahead') {
        const ahead = T.pathAt(pts, Math.min(1, k + (m.lead || 0.08)));
        const d = V.sub(ahead, pos);
        target = V.add(V.len(d) > 1e-6 ? ahead : V.add(pos, V.norm(V.sub(target, pos))), [0, -(m.drop == null ? 0.15 : m.drop), 0]);
      }
    } else if (m.pos) pos = V.lerp(pos, m.pos, k);
    if (m.target && m.look !== 'ahead') target = V.lerp(target, m.target, k);
    if (m.fov) fov = C.lerp(fov, m.fov, k);
    if (m.orbit) {
      const a = (m.orbit * Math.PI / 180) * k, dx = pos[0] - target[0], dz = pos[2] - target[2];
      pos = [target[0] + dx * Math.cos(a) + dz * Math.sin(a), pos[1], target[2] - dx * Math.sin(a) + dz * Math.cos(a)];
    }
  }
  if (s.follow && follow) {
    const f = s.follow, dx = follow[0] * f, dz = follow[2] * f;
    pos = [pos[0] + dx, pos[1], pos[2] + dz];
    target = [target[0] + dx, target[1], target[2] + dz];
  }
  if (s.shake) {
    const seed = s.seed || 5;
    pos = [pos[0] + s.shake * (C.fbm(seed, t * 0.6, 1) - 0.5), pos[1] + s.shake * (C.fbm(seed, t * 0.6, 2) - 0.5), pos[2]];
  }
  return { pos, target, fov, roll, near: 0.05, far: 200 };
}

test('legacy camera specs give exactly the v1.2.0 numbers (focus and aperture null)', () => {
  const specs = [{}, { pos: [0, 0.78, 4.2], target: [0, 0.56, 0], fov: 32, move: { t: [0, 4.5], pos: [0.2, 0.74, 3.7], target: [0.1, 0.56, 0], ease: 'inOut' } },
    { move: { t: [1, 5], orbit: 70, fov: 24 }, follow: 1, shake: 0.004 },
    { pos: [-3, 1.2, 5], move: { t: [0, 6], path: [[-1, 1.5, 3], [1, 1, 2], [3, 0.8, 0.5]], look: 'ahead', lead: 0.1 } }];
  for (const s of specs) for (let f = -3; f < 7 * 24; f += 7) {
    const t = f / 24, a = T.camera(s, t, [0.3, 0, -0.2]), b = camera120(s, t, [0.3, 0, -0.2]);
    for (const k of Object.keys(b)) assert.deepEqual(a[k], b[k], `${JSON.stringify(s)} t=${t} ${k}`);
    assert.equal(a.focus, null); assert.equal(a.aperture, null);
  }
});

test('move.keys: pos / target / fov / roll / orbit by key, each waypoint reached at its own time', () => {
  reset();
  const keys = { pos: [{ t: 0, v: [0, 1, 5], ease: 'spline' }, { t: 0.8, v: [1, 1.2, 4], ease: 'spline' }, { t: 3.1, v: [2, 0.9, 2], ease: 'hold' },
                       { t: 3.6, v: [2, 0.9, 2], ease: 'out' }, { t: 4.4, v: [0, 0.6, 1.5] }],
                 target: [{ t: 0, v: [0, 0.5, 0], ease: 'linear' }, { t: 4.4, v: [0.4, 0.5, 0] }],
                 fov: [{ t: 0, v: 40, ease: 'bezier:[.2,0,.1,1]' }, { t: 2, v: 30 }], roll: [{ t: 0, v: 0 }, { t: 4, v: 0.05 }],
                 orbit: [{ t: 3.6, v: 0, ease: 'inOut' }, { t: 4.4, v: 30 }] };
  const cam = (t) => T.camera({ move: { keys } }, t);
  for (const k of keys.pos.slice(0, 4)) nearV(cam(k.t).pos, k.v, 1e-9, `pos at ${k.t}`);
  nearV(cam(3.3).pos, [2, 0.9, 2], 1e-12, 'hold');
  near(cam(2).fov, 30); near(cam(0).fov, 40); near(cam(4).roll, 0.05);
  nearV(cam(2.2).target, [0.2, 0.5, 0]);
  // orbit at the end: the last pos rotated 30 degrees about the target
  const end = cam(4.4), d0 = V.sub([0, 0.6, 1.5], end.target), d1 = V.sub(end.pos, end.target);
  near(Math.hypot(d0[0], d0[2]), Math.hypot(d1[0], d1[2]), 1e-9, 'same radius');
  near(Math.acos((d0[0] * d1[0] + d0[2] * d1[2]) / (Math.hypot(d0[0], d0[2]) ** 2)) * 180 / Math.PI, 30, 1e-6, 'orbit angle');
  // between key times the path flows through (no stop): the speed at an inner key is not zero
  const v = V.len(V.sub(cam(0.81).pos, cam(0.79).pos)) / 0.02;
  assert.ok(v > 0.5, `speed at the inner key ${v}`);
  assert.deepEqual(T.warnings, []); assert.deepEqual(C.warnings, []);
  // keys + a legacy t: one warning, the keys win
  T.camera({ move: { keys, t: [0, 1], pos: [9, 9, 9] } }, 1);
  assert.match(T.warnings[0], /camera\.move has keys and t, pos: t, pos ignored/);
});

test("move.look 'ahead' with keys aims along the path (lead seconds ahead), also on the last stretch", () => {
  reset();
  const keys = { pos: [{ t: 0, v: [0, 1, 6], ease: 'linear' }, { t: 4, v: [0, 1, 2] }] };
  for (const t of [0, 1, 3.9, 4, 5]) {
    const c = T.camera({ move: { keys, look: 'ahead', drop: 0 } }, t);
    nearV(V.norm(V.sub(c.target, c.pos)), [0, 0, -1], 1e-9, `t=${t}`);
  }
});

test('focus: a distance, a point, the walking subject; the rack resolves each key at the frame', () => {
  reset();
  const cam = T.camera({ pos: [0, 1, 5], target: [0, 1, 0], focus: 3.5, aperture: 4 }, 0);
  assert.deepEqual(T.focusOf(cam, 0, null), { dist: 3.5, aperture: 4 });
  near(T.focusOf(Object.assign({}, cam, { focus: [2, 0, -1] }), 0, null).dist, 6);
  near(T.focusOf(Object.assign({}, cam, { focus: 'subject' }), 0, [0.5, 0.8, 1]).dist, 4);
  // a rack from the subject (walking toward the camera) to a far point: halfway it is halfway between the two distances
  const keyed = T.camera({ pos: [0, 1, 5], target: [0, 1, 0], move: { keys: { focus: [{ t: 0, v: 'subject', ease: 'linear' }, { t: 2, v: [0, 0, -10] }] } } }, 1);
  near(T.focusOf(keyed, 1, [0, 0.5, 2]).dist, (3 + 15) / 2);
  near(T.focusOf(keyed, 1, [0, 0.5, 0]).dist, (5 + 15) / 2, 1e-9, 'the subject moved: the rack follows');
  assert.equal(T.focusOf(T.camera({}, 0), 0, null), null, 'no focus: null');
  assert.equal(T.focusOf(Object.assign({}, cam, { focus: 'subject' }), 0, null), null);
  assert.match(T.warnings[0], /focus 'subject': the shot has no cast member/);
  near(T.focusOf(Object.assign({}, cam, { aperture: null }), 0, null).aperture, 6, 0, 'default aperture');
});

test('frameState: focus on a 3D look; a 2D look warns once and ignores it; forward == reverse', () => {
  reset();
  const scene = (look) => ({ look, seed: 7, cast: [{ character: giot, timeline: { start: { at: [-2, 0], face: 'right' }, clips: [{ do: 'walk', t: [0, 3], to: [0, 0] }] } }],
    camera: { pos: [0, 0.8, 4.2], target: [0, 0.55, 0], move: { keys: { pos: [{ t: 0, v: [0, 0.8, 4.2], ease: 'spline' }, { t: 1.5, v: [0.4, 0.75, 3.6], ease: 'spline' }, { t: 3, v: [0.2, 0.7, 3.2] }],
                                                                     focus: [{ t: 0, v: 'subject', ease: 'hold' }, { t: 1.5, v: 'subject', ease: 'inOut' }, { t: 2.5, v: [0, 1, -12] }] } }, aperture: 5 } });
  const clay = T.frameState(480, 270, scene('clay-3d'), 0.5);
  assert.ok(clay.focus && clay.focus.dist > 3 && clay.focus.dist < 5, JSON.stringify(clay.focus));
  assert.equal(clay.focus.aperture, 5);
  const late = T.frameState(480, 270, scene('clay-3d'), 2.9);
  assert.ok(late.focus.dist > 14, 'racked to the far point');
  assert.deepEqual(T.warnings, []);
  for (let i = 0; i < 3; i++) assert.equal(T.frameState(480, 270, scene('flat-toon'), 0.5 + i).focus, null);
  assert.equal(T.warnings.length, 1);
  assert.match(T.warnings[0], /look 'flat-toon' draws no depth of field \(focus is drawn by clay-3d, lowpoly-90s, cardboard, popup-paper, ink-wash-3d\)/);
  const times = Array.from({ length: 73 }, (_, i) => i / 24);
  const pick = (f) => JSON.stringify({ cam: f.P.cam, focus: f.focus, root: f.chars[0].J.rootPos });
  const fwd = times.map((t) => pick(T.frameState(480, 270, scene('clay-3d'), t)));
  const rev = times.slice().reverse().map((t) => pick(T.frameState(480, 270, scene('clay-3d'), t))).reverse();
  assert.deepEqual(fwd, rev);
});

test('dof.js: registered after look3d.js, the CoC formula, and every 3D look draws through L3.present', () => {
  assert.ok(ORDER.indexOf('look3d.js') < ORDER.indexOf('dof.js') && ORDER.indexOf('dof.js') < ORDER.indexOf('toon.js'));
  near(T.dof.coc(5, 6, 1080, 1e9), 6, 1e-6, 'infinity');
  near(T.dof.coc(5, 6, 1080, 5), 0, 1e-12, 'in focus');
  near(T.dof.coc(5, 6, 540, 2.5), 3, 1e-12, 'half the distance, half the height');
  near(T.dof.coc(5, 6, 1080, 0.5), 12, 1e-12, 'capped at 2x');
  for (const f of ['look3d.js', 'ink3d.js']) {
    const src = fs.readFileSync(path.join(REPO, 'tools', 'toon', f), 'utf8');
    assert.ok(!/r\.render\(S\.scene/.test(src), `${f}: a render site does not go through L3.present`);
  }
  const html = fs.readFileSync(path.join(REPO, 'tools', 'toon', 'page.html'), 'utf8');
  assert.ok(html.indexOf('../compose/keys.js') > html.indexOf('../compose/core.js') && html.indexOf('dof.js') > html.indexOf('look3d.js'));
});
