// Tests of COMPOSE.preflight (tools/compose/preflight.js) without a browser: `node --test tests/js/preflight.test.cjs`
// (tests/test_compose_js.py runs this file; tests/test_compose_preflight.py runs the CLI on a whole film).
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { loadKit, KIT_DIR } = require('./harness.cjs');

function kitWithPreflight(opts) {
  const kit = loadKit(opts);
  const src = fs.readFileSync(path.join(KIT_DIR, 'preflight.js'), 'utf8');
  new Function('window', `${src}\n//# sourceURL=tools/compose/preflight.js`)(kit.env.window);
  return kit;
}
// The option names a module's source reads as o.<name> (and o?.<name>).
const reads = (file) => new Set([...fs.readFileSync(path.join(KIT_DIR, file), 'utf8').matchAll(/\bo\??\.([a-zA-Z]+)\b/g)].map((m) => m[1]));

test('the key lists name every option the modules read (an unknown-key line is never a false alarm)', () => {
  const { C } = kitWithPreflight();
  const K = C.preflight.KEYS;
  const want = {
    'smoke.js': K['smoke.plume'], 'fire.js': [...K['fire.flames'], ...K['fire.glow']], 'embers.js': K['embers.draw'],
    'glow.js': K['glow.sun'], 'mist.js': [...K['mist.band'], ...K['mist.open']],
    'figure.js': [...K['figure.draw'], ...K['figure.crowd'], 'pose', 'view', 'facing', 'arm', 'dur'],
    'stage.js': [...K.camera, ...K['st.plate']],
  };
  for (const [file, keys] of Object.entries(want)) {
    for (const k of reads(file)) assert.ok(keys.includes(k), `${file} reads o.${k}, which the preflight does not know`);
  }
  // and the PLATES table keys plates.js reads from a spec
  const plates = fs.readFileSync(path.join(KIT_DIR, 'plates.js'), 'utf8');
  for (const m of plates.matchAll(/\bspec\.([a-zA-Z]+)\b/g)) assert.ok(K.spec.includes(m[1]) || ['plates', 'seed', 'anchors'].includes(m[1]), `plates.js reads spec.${m[1]}`);
});

test('plates(): unknown keys, the anchors every rig needs, poses frames; no files asked without exists', () => {
  const { C } = kitWithPreflight();
  C.ANCHORS = { 'a.png': { feet: [1, 2], tail_tl: [0, 0], tail_br: [9, 9] }, 'b.png': { plates: 1 } };
  const r = C.preflight.plates({
    L4: { src: 'p/a.png', place: { x: 1, y: 2, h: 3, pivot: 'feet', pivoot: 1 }, overscan: 3,
          rig: { warp: { tail: {}, mane: { root: 'mane_root' } }, eyes: { eye: {} }, breath: { pivot: 'hips' },
                 cloth: [{ box: 'cloak', root: 'top' }], sway: { tree: { amp: 0.2 } }, poses: { frames: ['L4', 'L9', 'B'] }, wobble: {} } },
    B: { src: 'p/b.png' },
    E: { depth: 1 },
  });
  const all = r.errors.join('\n');
  for (const re of [/plate L4 place: unknown key "pivoot"/, /plate L4 rig: unknown key "wobble"/,
                    /rig\.warp\.mane needs anchor box "mane"/, /rig\.warp\.mane\.root needs anchor point "mane_root"/,
                    /rig\.eyes\.eye needs anchor box "eye"/, /rig\.breath\.pivot needs anchor point "hips"/,
                    /rig\.cloth\[0\] needs anchor box "cloak"/, /rig\.sway\.tree needs anchor box "tree"/,
                    /rig\.poses: frame 1 "L9" is not a plate of PLATES/, /rig\.poses: frame 2 \(plate B\) has no anchor point "feet"/,
                    /plate E: needs src or seq/]) {
    assert.match(all, re);
  }
  assert.doesNotMatch(all, /needs anchor box "tail"/, 'tail_tl + tail_br is the box tail');
  assert.doesNotMatch(all, /not found/, 'files are only checked with exists');
  assert.match(r.warnings.join('\n'), /plate L4: overscan 3 is outside the documented 1\.\.1\.5/);
  assert.match(r.warnings.join('\n'), /rig\.sway\.tree: amp 0\.2 is outside the documented 0\.005\.\.0\.04/);
  // no anchors entry at all
  const none = C.preflight.plates({ L4: { src: 'p/zz.png', place: { pivot: 'feet' } } });
  assert.match(none.errors[0], /needs anchors \(point "feet" for place\.pivot\) but anchors\.json has no entry "zz\.png"/);
  // files, with exists
  const f = C.preflight.plates({ L1: { src: 'x.png' }, K: { seq: { pattern: 'k/{n}.png', count: 3 } } }, { exists: (p) => p === 'k/000002.png' });
  assert.match(f.errors.join('\n'), /plate L1: file x\.png not found/);
  assert.match(f.errors.join('\n'), /plate K seq: 2 of 3 frames missing \(first k\/000001\.png, last k\/000003\.png\)/);
});

test('run(): needs the plates loaded; draws every frame; classifies kit warnings; restores the kit after', async () => {
  const kit = kitWithPreflight({ sizeOf: () => [1920, 1080] });
  const { C } = kit;
  assert.match(C.preflight.run({ scenes: [], duration: 1 }).errors[0], /not loaded/);
  await C.load({ seed: 7, plates: { L1: { src: 'p/l1.png', depth: 0.12 } } });
  const camera = C.camera, drawPlate = C.drawPlate;
  const shot = (g, k, t, S) => C.stage(g, S, C.camera(t, { from: 0, to: 2, pan: [[-300, 0], [300, 0]], zoom: [1, 1.5] }),
    (st) => { st.plate('L1', { warpp: 1 }); C.figure.draw(st, { x: 900, y: 900, height: 250 }); });
  const r = C.preflight.run({ scenes: [{ from: 0, to: 2, draw: shot }], duration: 2, fps: 6, canvas: kit.env.makeCanvas(1920, 1080) });
  assert.equal(r.frames, 12);
  assert.equal(C.camera, camera, 'the kit is put back');
  assert.equal(C.drawPlate, drawPlate);
  assert.match(r.errors.join('\n'), /^ERROR plate L1 shows its edge under the camera move \(up to \+[\d.]+ % extra zoom, first at [\d.]+ s\): overscan >= [\d.]+/m);
  assert.match(r.warnings.join('\n'), /st\.plate\('L1'\): unknown key "warpp"/);
  assert.match(r.warnings.join('\n'), /COMPOSE\.camera: zoom 1\.5 is outside the documented 0\.9\.\.1\.25/);
  assert.match(r.warnings.join('\n'), /figure 0 is \d+ % of the frame height on screen/);
  // a scene that throws: one line, with its time
  const bad = C.preflight.run({ scenes: [{ from: 0, to: 1, draw: function boom() { throw new Error('nope'); } }], duration: 1, fps: 4 });
  assert.deepEqual(bad.errors.filter((e) => /throws/.test(e)), ['ERROR shot boom throws at 0.00 s: nope']);
  assert.match(C.preflight.run({ scenes: [{ from: 1, to: 0, draw() {} }], duration: 1 }).errors.join('\n'), /SCENES\[0\] \(draw\): from 1 \/ to 0 is not a time span/);
});

test('run(): camera keys outside the shot, a NaN value, an unknown ease are ERRORs; a function ease and ranges WARN', async () => {
  let C;                                               // a fresh kit per run: kit warnings are kept for the whole page
  const run = async (keys, o = {}) => {
    C = kitWithPreflight({ sizeOf: () => [2400, 1350] }).C;
    await C.load({ seed: 7, plates: { L1: { src: 'p/l1.png', depth: 0.12, overscan: 1.2 }, L4: { src: 'p/l4.png', depth: 1, cover: false } } });
    const s02 = function s02(g, k, t, S) { C.stage(g, S, C.camera(t, { keys, ...o }), (st) => { st.plate('L1'); st.plate('L4'); }); };
    const keysFn = C.keys;
    const r = C.preflight.run({ scenes: [{ from: 0, to: 4.5, draw() {} }, { from: 4.5, to: 9, draw: s02 }], duration: 9, fps: 4 });
      return r;
  };
  const r = await run({ zoom: [{ t: 4.5, v: 1, ease: 'spline' }, { t: 9.2, v: 1.1 }], pan: [{ t: 4.5, v: [0, NaN] }, { t: 9, v: [10, 0] }],
                  shake: [{ t: 4.5, v: 1, ease: 'bouncy' }, { t: 9, v: 2 }], center: [{ t: 0, v: 0.1 }, { t: 4.5, v: 0.2 }],
                  lens: [{ t: 4.5, v: 1, ease: (u) => u }, { t: 9, v: 1.5 }] });
  const errors = r.errors.join('\n'), warnings = r.warnings.join('\n');
  assert.match(errors, /ERROR keys camera\.keys\.zoom: key t=9\.2 is outside shot s02 \[4\.5, 9\] \(film time\)/);
  assert.match(errors, /ERROR keys camera\.keys\.pan: key 0: v \[2 values\] is not a finite number or a list of finite numbers/);
  assert.match(errors, /ERROR keys camera\.keys\.shake: key 0: unknown ease "bouncy"/);
  assert.match(errors, /ERROR keys camera\.keys\.center: key t=0 is outside shot s02 \[4\.5, 9\] \(film time\)/, 'the COMPOSE camera reads film time');
  assert.match(errors, /ERROR kit: keys camera\.keys\.pan: key 0 \(t=4\.5\): v \[2 values\] is not a finite number/, 'the kit warning too');
  assert.match(warnings, /WARN keys camera\.keys\.lens: key 0 has a function ease: not checked/);
  assert.match(warnings, /WARN COMPOSE\.camera keys\.lens: 1\.5 at t=9 is outside the documented 0\.8\.\.1\.3/);
  // a clean keyed shot, unknown channels warn, keys with a legacy option is an ERROR (the legacy part is ignored)
  const clean = await run({ zoom: [{ t: 4.5, v: 1, ease: 'spline' }, { t: 9, v: 1.1 }], focus: [{ t: 4.5, v: 'L4', ease: 'hold' }, { t: 7, v: 'L1' }] });
  assert.deepEqual(clean.errors, []);
  assert.deepEqual(clean.warnings, []);
  const typo = await run({ zom: [{ t: 4.5, v: 1 }] });
  assert.match(typo.warnings.join('\n'), /COMPOSE\.camera keys: unknown key "zom"/);
  const both = await run({ zoom: [{ t: 4.5, v: 1 }] }, { from: 4.5, zoom: [1, 1.1] });
  assert.match(both.errors.join('\n'), /ERROR kit: COMPOSE\.camera: keys and from, zoom together/);
  const ghost = await run({ focus: [{ t: 4.5, v: 'L9' }] });
  assert.match(ghost.errors.join('\n'), /ERROR shot s02 throws at 4\.50 s: COMPOSE: no plate "L9"/);
});

test('run({ toon: true }): frame states only; bad look, keys outside the shot, a NaN fov are ERRORs; 2D focus WARN', () => {
  const REPO = path.resolve(KIT_DIR, '..', '..');
  const py = fs.readFileSync(path.join(KIT_DIR, 'inline.py'), 'utf8');
  const ORDER = py.match(/^TOON_ORDER = \[([^\]]+)\]/m)[1].split(',').map((s) => s.trim().replace(/^["']|["']$/g, ''));
  let C, T, drawn = 0;
  const fresh = () => {                                // COMPOSE + TOON + preflight in a fresh fake window
    const env = loadKit().env;
    for (const f of ORDER) new Function('window', fs.readFileSync(path.join(REPO, 'tools', 'toon', f), 'utf8'))(env.window);
    new Function('window', fs.readFileSync(path.join(KIT_DIR, 'preflight.js'), 'utf8'))(env.window);
    C = env.window.COMPOSE; T = env.window.TOON;
    T.render = () => { drawn++; };                     // a real render needs a canvas: never called in a dry run
  };
  const giot = JSON.parse(fs.readFileSync(path.join(REPO, 'tools', 'toon', 'demo', 'giot.json'), 'utf8'));
  const scene = (look, camera) => ({ look, seed: 7, cast: [{ character: giot, timeline: { clips: [{ do: 'wave', t: [0.5, 1.5] }] } }], camera });
  const run = (sc) => {
    fresh();
    const render = T.render, s01 = function s01(g, k, t, S) { T.render(g, S.W, S.H, sc, t - 2); };
    const r = C.preflight.run({ toon: true, scenes: [{ from: 2, to: 5, draw: s01 }], duration: 5, fps: 4 });
    assert.equal(T.render, render, 'TOON.render is put back');
    return r;
  };
  const good = run(scene('clay-3d', { move: { keys: { pos: [{ t: 0, v: [0, 0.8, 4], ease: 'spline' }, { t: 3, v: [0.3, 0.7, 3.4] }],
                                                       focus: [{ t: 0, v: 'subject', ease: 'hold' }, { t: 2, v: 'subject' }, { t: 3, v: [0, 1, -9] }] } }, aperture: 5 }));
  assert.deepEqual(good.errors, []);
  assert.deepEqual(good.warnings, []);
  assert.equal(drawn, 0, 'nothing drawn');
  const bad = run(scene('clay-4d', { pos: [0, 1, 4], fovv: 30, move: { keys: { pos: [{ t: 0, v: [0, 1, 4] }, { t: 3.5, v: [0, 1, 3] }], fov: [{ t: 0, v: NaN }] } } }));
  const e = bad.errors.join('\n');
  assert.match(e, /ERROR shot s01: look 'clay-4d' is not registered/);
  assert.match(e, /ERROR keys toon\.camera\.move\.keys\.pos: key t=3\.5 is outside shot s01 \[0, 3\] \(shot time\)/);
  assert.match(e, /ERROR keys toon\.camera\.move\.keys\.fov: key 0: v NaN is not a finite number/);
  assert.match(bad.warnings.join('\n'), /WARN shot s01 camera: unknown key "fovv"/);
  const nanCam = run(scene('flat-toon', { pos: [0, NaN, 4] }));
  assert.match(nanCam.errors.join('\n'), /ERROR shot s01: the camera is not finite at/);
  const flat = run(scene('flat-toon', { focus: 3 }));
  assert.deepEqual(flat.errors, []);
  assert.match(flat.warnings.join('\n'), /WARN toon: look 'flat-toon' draws no depth of field/);
  const late = run(scene('flat-toon', { move: { t: [0, 6], pos: [0, 1, 3] } }));
  assert.match(late.warnings.join('\n'), /camera\.move\.t \[0, 6\] goes outside the shot \[0, 3\]/);
});
