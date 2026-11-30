// COMPOSE.camera with keys, lens and a rack focus (tools/compose/stage.js), without a browser:
// `node --test tests/js/camera.test.cjs` (tests/test_compose_js.py runs it).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { loadKit, loadSection, REPO } = require('./harness.cjs');

const near = (a, b, eps = 1e-12, what = '') => assert.ok(Math.abs(a - b) <= eps, `${what} ${a} != ${b}`);
const SAMPLE = path.join(REPO, '.claude', 'skills', 'film-compose-shot', 'templates', 'plates-keys-section.js');
const DEMO_ANCHORS = { 'ep00_s01_L4_demo-thu_v01.png': {
  subject: [540, 995], feet: [900, 1720], tail_root: [1310, 1195], tail_tip: [1985, 880],
  tail_tl: [1290, 760], tail_br: [2044, 1330], eye_tl: [466, 946], eye_br: [614, 1044] } };
const DEMO_SIZES = { L1: [2400, 1350], L2: [2400, 1350], L3: [2400, 1350], L4: [2048, 2048] };

// COMPOSE.camera of kit v1.4.0, copied verbatim: the legacy options must keep giving these numbers.
function camera140(C, t, o = {}) {
  const CX = () => C.STAGE.W / 2, CY = () => C.STAGE.H / 2;
  const wobble = (seed, x, salt) => C.clamp((C.fbm(seed, x, salt, 3) - 0.5) * 2.8, -1, 1);
  const seed = o.seed ?? C.seed, from = o.from ?? 0, to = o.to ?? from + 1;
  const e = C.easeOf(o.ease)((t - from) / Math.max(1e-6, to - from));
  let z = o.zoom ? C.lerp(o.zoom[0], o.zoom[1], e) : 1, kick = 0;
  for (const ev of o.events || []) {
    const dt = t - ev.at;
    if (dt <= 0) continue;
    z *= 1 + (ev.zoom ?? 0.04) * C.ease.out(dt / (ev.dur ?? 0.6));
    if (ev.kick) kick += ev.kick * Math.exp(-dt / (ev.decay ?? 0.45));
  }
  const P = o.toward || [CX(), CY()], c = (o.center ?? 0.35) * e;
  const tx = C.lerp(P[0], CX(), c), ty = C.lerp(P[1], CY(), c);
  let x = P[0] - CX() - (tx - CX()) / z, y = P[1] - CY() - (ty - CY()) / z;
  if (o.pan) { x += C.lerp(o.pan[0][0], o.pan[1][0], e); y += C.lerp(o.pan[0][1], o.pan[1][1], e); }
  let sx = 0, sy = 0, roll = 0;
  const sh = o.shake;
  if (sh || kick) {
    const amp = ((sh && sh.amp) || 0) + kick, f = (sh && sh.freq) || 0.7, salt = (sh && sh.salt) || 17;
    sx = amp * wobble(seed, t * f, salt);
    sy = 0.7 * amp * wobble(seed, t * f, salt + 50);
    if (kick) { sx += kick * wobble(seed, t * 9, salt + 7); sy += kick * wobble(seed, t * 9, salt + 9); }
    roll = (((sh && sh.roll) || 0) * Math.PI / 180) * wobble(seed, t * f * 0.7, salt + 90);
  }
  return { t, z, x, y, sx, sy, roll, seed };
}

async function platesKit(plates) {
  const kit = loadKit({ sizeOf: (src) => (/l4/.test(src) ? [800, 1200] : [2400, 1350]) });
  await kit.C.load({ seed: 7, plates: plates || {
    L1: { src: 'p/l1.png', depth: 0.12, overscan: 1.1 },
    L3: { src: 'p/l3.png', depth: 1.3, cover: false },
    L4: { src: 'p/l4.png', depth: 1.0, place: { x: 960, y: 1000, h: 700, pivot: 'bottom' } } } });
  return kit;
}
const blur = (px) => `blur(${px.toFixed(2)}px)`;

test('the legacy options give exactly the v1.4.0 numbers (and lens 1, no focus)', () => {
  const { C } = loadKit();
  const opts = [{}, { from: 0, to: 8, ease: 'out', zoom: [1, 1.1], toward: [1300, 600], center: 0.25 },
    { from: 2, to: 5, ease: 'linear', pan: [[0, 0], [80, -20]], shake: { amp: 2.2, freq: 0.55, roll: 0.06 } },
    { shake: { amp: 0, roll: 0.3 } }, { events: [{ at: 1, zoom: 0.03, dur: 0.5, kick: 2.5 }], shake: { amp: 1 } },
    { from: 0, to: 4, ease: (k) => k * k, zoom: [1.1, 1], seed: 99 }];
  for (const o of opts) for (let f = -6; f <= 9 * 24; f += 5) {
    const t = f / 24, a = C.camera(t, o), b = camera140(C, t, o);
    for (const k of Object.keys(b)) assert.equal(a[k], b[k], `${JSON.stringify(o)} t=${t} ${k}`);
    assert.equal(a.lens, 1); assert.equal(a.focus, null);
  }
});

test('two inOut keys equal the legacy move (zoom, pan, center); keys with legacy options warn', () => {
  const { C } = loadKit();
  const legacy = { from: 1, to: 6, zoom: [1, 1.12], pan: [[0, 0], [60, -30]], toward: [1400, 500], center: 0.3, shake: { amp: 1.5 } };
  const keyed = { keys: { zoom: [{ t: 1, v: 1, ease: 'inOut' }, { t: 6, v: 1.12 }], pan: [{ t: 1, v: [0, 0] }, { t: 6, v: [60, -30] }] },
                  toward: [1400, 500], center: 0.3, shake: { amp: 1.5 } };
  for (let f = 0; f <= 7 * 24; f++) {
    const t = f / 24, a = C.camera(t, legacy), b = C.camera(t, keyed);
    for (const k of ['z', 'x', 'y', 'sx', 'sy', 'roll']) near(a[k], b[k], 1e-9, `t=${t} ${k}`);
  }
  assert.deepEqual(C.warnings, []);
  C.camera(1, { ...keyed, from: 0, zoom: [1, 2] });
  assert.match(C.warnings[0], /keys and from, zoom together: from, zoom ignored/);
});

test('keyed toward, center, shake, lens, aperture; frame 0 of a keyed push is not shifted', () => {
  const { C } = loadKit();
  const cam = (t) => C.camera(t, { keys: { zoom: [{ t: 0, v: 1, ease: 'linear' }, { t: 4, v: 1.2 }],
    lens: [{ t: 0, v: 1, ease: 'hold' }, { t: 2, v: 0.9 }], shake: [{ t: 0, v: 0, ease: 'linear' }, { t: 4, v: 2 }],
    aperture: [{ t: 0, v: 4, ease: 'linear' }, { t: 4, v: 12 }] }, toward: [1500, 400], shake: { freq: 0.6 } });
  const c0 = cam(0);
  near(c0.x, 0); near(c0.y, 0); near(c0.sx, 0); assert.equal(c0.lens, 1);
  assert.equal(cam(2).lens, 0.9); near(cam(2).aperture, 8); near(cam(2).z, 1.1);
  assert.ok(cam(3).sx !== 0, 'the keyed shake moves');
  const fixed = C.camera(2, { keys: { zoom: [{ t: 0, v: 1, ease: 'linear' }, { t: 4, v: 1.2 }], center: [{ t: 0, v: 0, ease: 'linear' }, { t: 4, v: 1 }] }, toward: [1500, 400] });
  near(fixed.x, 1500 - 960 - (C.lerp(1500, 960, 0.5) - 960) / 1.1, 1e-9);
  const toward = C.camera(1, { keys: { zoom: [{ t: 0, v: 1.1 }], toward: [{ t: 0, v: [960, 540], ease: 'linear' }, { t: 2, v: [1360, 540] }], center: [{ t: 0, v: 0 }] } });
  near(toward.x, 200 - 200 / 1.1, 1e-9, 'toward moves halfway');
});

test('rack focus: plate ids or depths; blur = aperture x |d - focus| per layer, none on the focus plane', async () => {
  const kit = await platesKit(), { C } = kit, { g, S } = kit.screen(960, 540);
  const focus = [{ t: 0, v: 'L3', ease: 'hold' }, { t: 2, v: 'L3', ease: 'inOut' }, { t: 3, v: 'L4', ease: 'hold' },
                 { t: 5, v: 'L4', ease: 'inOut' }, { t: 6, v: 'L1' }];
  // what lands on the frame: a blurred layer is drawn sharp into a scratch canvas, which goes on the frame blurred
  const draw = (t) => kit.record(() => C.stage(g, S, C.camera(t, { keys: { focus }, aperture: 8 }), (st) => {
    st.plate('L1'); st.plate('L4'); st.plate('L3');
  })).filter((c) => c.on === 'screen').map((c) => c.filter);
  const k = 0.5;                                          // 960x540: half the stage
  assert.deepEqual(draw(1), [blur(8 * (1.3 - 0.12) * k), blur(8 * 0.3 * k), 'none']);
  assert.deepEqual(draw(4), [blur(8 * 0.88 * k), 'none', blur(8 * 0.3 * k)]);
  assert.deepEqual(draw(7), ['none', blur(8 * 0.88 * k), blur(8 * 1.18 * k)]);
  near(C.camera(2.5, { keys: { focus } }).focus, (1.3 + 1.0) / 2, 1e-12, 'halfway through the eased pull');
  assert.equal(C.camera(0, { focus: 0.45 }).focus, 0.45);
  near(C.camera(1, { from: 0, to: 2, ease: 'linear', focus: ['L1', 'L4'] }).focus, 0.56);
  assert.throws(() => C.camera(0, { focus: 'L9' }), /no plate "L9"/);
  // focus: false keeps a layer sharp; o.filter adds to the blur; under 0.3 device px nothing is set
  const calls = kit.record(() => C.stage(g, S, C.camera(0, { focus: 1 }), (st) => {
    st.layer(0.12, (q) => q.drawImage({ label: 'x' }, 0, 0), null, { focus: false });
    st.plate('L1', { filter: 'brightness(0.9)' });
    st.layer(1.05, (q) => q.drawImage({ label: 'y' }, 0, 0));
  }));
  assert.deepEqual(calls.filter((c) => c.on === 'screen').map((c) => c.filter), ['none', blur(8 * 0.88 * k), 'none']);
  assert.deepEqual(calls.filter((c) => c.on !== 'screen').map((c) => c.filter), ['brightness(0.9)'], 'the plate filter, sharp, on the scratch');
  assert.deepEqual(C.warnings, []);
});

test('a rigged plate off focus goes on the frame in one blurred draw (the rig strips are not blurred apart)', async () => {
  const kit = loadKit({ sizeOf: () => [800, 1200] });
  const { C } = kit;
  C.ANCHORS = { 'l4.png': { tail_tl: [100, 100], tail_br: [300, 400], tail_root: [300, 250], tail_tip: [100, 250] } };
  await C.load({ seed: 7, plates: { L4: { src: 'p/l4.png', depth: 1, place: { x: 960, y: 1000, h: 700, pivot: 'bottom' },
                                          rig: { warp: { tail: { amp: 20 } } } } } });
  const { g, S } = kit.screen();
  const sharp = kit.record(() => C.stage(g, S, C.camera(1, { focus: 1 }), (st) => st.plate('L4')));
  const soft = kit.record(() => C.stage(g, S, C.camera(1, { focus: 0.12 }), (st) => st.plate('L4')));
  assert.ok(sharp.filter((c) => c.on === 'screen').length > 1, 'in focus: body and strips straight onto the frame');
  const onScreen = soft.filter((c) => c.on === 'screen');
  assert.equal(onScreen.length, 1, 'off focus: one drawImage of the layer, blurred');
  assert.match(onScreen[0].filter, /^blur\(/);
  assert.ok(soft.filter((c) => c.on !== 'screen').every((c) => c.filter === 'none'), 'the strips themselves are not blurred');
});

test('lens scales every depth the same (no parallax), zoom does not; a blurred cover plate needs more overscan', async () => {
  const kit = await platesKit(), { C } = kit, { g, S } = kit.screen();
  const scaleOf = (cam, id) => kit.record(() => C.stage(g, S, cam, (st) => st.plate(id)))[0].m[0];
  const base = C.camera(0, {}), lens = C.camera(1, { keys: { lens: [{ t: 0, v: 1.2 }] } });
  const dolly = C.camera(1, { keys: { zoom: [{ t: 0, v: 1.2 }] } });
  for (const id of ['L1', 'L4']) near(scaleOf(lens, id) / scaleOf(base, id), 1.2, 1e-5, `lens on ${id}`);   // the log rounds to 1e-6
  assert.ok(scaleOf(dolly, 'L4') / scaleOf(base, 'L4') > scaleOf(dolly, 'L1') / scaleOf(base, 'L1') + 0.1, 'zoom is parallax');
  const tight = await platesKit({ L1: { src: 'p/l1.png', depth: 0.12, overscan: 1.004 } });   // 3.8 px past each side
  const s2 = tight.screen();
  tight.record(() => tight.C.stage(s2.g, s2.S, tight.C.camera(0, {}), (st) => st.plate('L1')));
  assert.deepEqual(tight.C.warnings, [], 'sharp: a hair of overscan is enough');
  tight.record(() => tight.C.stage(s2.g, s2.S, tight.C.camera(0, { focus: 1, aperture: 8 }), (st) => st.plate('L1')));
  assert.equal(tight.C.warnings.filter((w) => /L1 shows its edge/.test(w)).length, 1, 'blurred: its soft fringe would show');
});

test('the keys sample section: same draw log forward, in reverse and twice at one t; a pull blurs, no kit warning', async () => {
  const kit = loadKit({ sizeOf: (src) => DEMO_SIZES[(src.match(/_(L\d)_/) || [])[1]] });
  kit.C.ANCHORS = DEMO_ANCHORS;
  const film = loadSection(kit.C, SAMPLE, { duration: 8 });
  await film.loadPlates();
  const { g, S } = kit.screen(960, 540);
  const frame = (t) => JSON.stringify(kit.record(() => film.SCENES[0].draw(g, 0, t, S)));
  const times = Array.from({ length: 8 * 12 }, (_, i) => i / 12);
  const fwd = times.map(frame), rev = times.slice().reverse().map(frame).reverse();
  assert.deepEqual(fwd, rev);
  assert.equal(frame(3.25 + 1 / 96), frame(3.25 + 1 / 96), 'a sub-frame time twice');
  const filters = (t) => JSON.parse(frame(t)).filter((c) => c.on === 'screen').map((c) => c.filter);
  assert.ok(filters(1).some((f) => /^blur\(/.test(f)) && filters(1).includes('none'), 'rocks sharp, the rest soft');
  assert.notDeepEqual(filters(1), filters(4), 'the focus moved to the beast');
  assert.notDeepEqual(filters(4), filters(7.9), 'and on to the far peaks');
  assert.deepEqual(kit.C.warnings, [], 'the sample draws without a kit warning');
  assert.equal(g.stack.length, 0, 'save/restore balanced');
});

test('blurred layers share one blur when blur and blend match; a sharp layer or a new blend flushes in order', async () => {
  const kit = await platesKit(), { C } = kit, { g, S } = kit.screen(960, 540);
  const sprite = { label: 'sprite' };
  const calls = kit.record(() => C.stage(g, S, C.camera(0, { focus: 1 }), (st) => {
    st.plate('L1');                                                    // 0.12: blurred
    st.layer(0.12, (q) => q.drawImage(sprite, 0, 0));                  // same blur, same blend: same scratch
    st.layer(0.12, (q) => { q.globalCompositeOperation = 'screen'; q.drawImage(sprite, 0, 0); });   // a new blend
    st.plate('L4');                                                    // sharp: flushes first
    st.layer(1.7, (q) => q.drawImage(sprite, 0, 0));                   // near: blurred, flushed at the end
  }));
  const screen = calls.filter((c) => c.on === 'screen').map((c) => [c.filter, c.comp]);
  const b = (d) => `blur(${(8 * Math.abs(d - 1) * 0.5).toFixed(2)}px)`;
  assert.deepEqual(screen, [[b(0.12), 'source-over'], [b(0.12), 'screen'], ['none', 'source-over'], [b(1.7), 'source-over']]);
  const scratches = C.blurScratch.map((c) => c.label);
  assert.equal(calls.filter((c) => scratches.includes(c.on) && scratches.includes(c.img)).length, 1, 'one merge of a scratch into the group');
  // the scene's alpha (a fade) reaches the blurred layers through their scratch
  const faded = kit.record(() => { g.globalAlpha = 0.5; C.stage(g, S, C.camera(0, { focus: 1 }), (st) => st.plate('L1')); g.globalAlpha = 1; });
  assert.equal(faded.find((c) => c.on !== 'screen').alpha, 0.5, 'the plate goes onto its scratch at the scene alpha');
  assert.equal(faded.filter((c) => c.on === 'screen')[0].alpha, 1);
});
