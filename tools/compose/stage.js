// COMPOSE stage: a 1920x1080 stage drawn into any canvas size (draft 960x540, final 1920x1080, a 1:1 variant crops),
// a 2.5D camera (push-in toward a subject point, pan, seeded noise shake, event pushes, or keyed moves) and depth-based
// parallax, with an optional focus depth (rack focus: layers off the focus depth are blurred).
//
//   const cam = COMPOSE.camera(t, { from: 0, to: 7, zoom: [1, 1.1], toward: COMPOSE.anchor('L4', 'subject'),
//                                   center: 0.3, ease: 'out', shake: { amp: 2, freq: 0.6, roll: 0.08 },
//                                   events: [{ at: 4.2, zoom: 0.035, dur: 0.5, kick: 3 }] });
//   const cam = COMPOSE.camera(t, { keys: { zoom: [{ t: 0, v: 1, ease: 'spline' }, { t: 3, v: 1.06, ease: 'spline' },
//                                                  { t: 8, v: 1.12 }],
//                                           focus: [{ t: 0, v: 'L3', ease: 'hold' }, { t: 2, v: 'L3', ease: 'inOut' },
//                                                   { t: 3, v: 'L4' }] },
//                                   toward: COMPOSE.anchor('L4', 'subject'), aperture: 8 });
//   COMPOSE.stage(g, S, cam, (st) => { st.plate('L1'); COMPOSE.mist.band(st, {...}); st.plate('L4'); ... });
//
// A layer at depth d sees the camera scaled by d: zoom (1 + (z - 1) * d) * lens and offset pos * d. Far plates (0.1)
// barely move, the subject plane (1.0) moves with the camera, front mist (1.25) and near particles (1.7) move faster.
// With a focus depth f, a layer at depth d is blurred by aperture * |d - f| stage px: parallax depth goes as 1/distance
// and a lens's circle of confusion as |1/z - 1/z_focus|, so the blur grows with |d - f| (the idea of cinecode's
// plane(), github.com/sarpstar/cinecode, THIRD_PARTY.md: written anew here, no code copied).
(function (root) {
  'use strict';
  const C = root.COMPOSE = root.COMPOSE || {};
  const CX = () => C.STAGE.W / 2, CY = () => C.STAGE.H / 2;
  const fin = (v) => typeof v === 'number' && Number.isFinite(v);

  // Normalised fractal noise around 0 (about -1..1) for shake.
  const wobble = (seed, x, salt) => C.clamp((C.fbm(seed, x, salt, 3) - 0.5) * 2.8, -1, 1);

  // Camera at film time t. All options are optional:
  //   from, to   the move's window in film seconds (the ease runs across it; held outside)
  //   ease       'inOut' (default) | 'out' (fastest at the start: an opening shot, the hook rule) | 'in' | 'linear' | fn
  //   zoom       [z0, z1] push-in (z1 > z0) or pull-out
  //   toward     [x, y] stage px the push goes toward (COMPOSE.anchor('L4', 'subject')); default the stage centre
  //   center     0 keeps the subject where it is on screen, 1 brings it to the centre by the end (default 0.35)
  //   pan        [[dx0, dy0], [dx1, dy1]] extra camera offset in stage px at depth 1, eased across the window
  //   shake      { amp: px at depth 1, freq: Hz (0.5-1 handheld breath), roll: degrees, salt }
  //   events     [{ at, dur: 0.6, zoom: 0.04, kick: px of extra shake, decay: s }] a small push on the main event
  //   seed       defaults to COMPOSE.seed (SEED from film.html)
  //   focus      the depth in focus (COMPOSE.DEPTH scale: 0.12 far .. 1 subject .. 1.7 near) or a plate id (its depth);
  //              [f0, f1] racks across from/to with the ease. Omitted: nothing is blurred
  //   aperture   blur in stage px per unit of depth off the focus (default 8)
  //   keys       keyed moves instead of from/to/ease/zoom/pan (COMPOSE.keys tracks in film seconds, each key with its
  //              own t and ease; a channel left out keeps its static value):
  //              { zoom: dolly through the planes (parallax) · lens: a true zoom (every depth scaled the same, no
  //                parallax; dolly-zoom = zoom up + lens down) · pan: [dx, dy] stage px at depth 1 (truck, crane: with
  //                parallax) · toward: [x, y] · center: 0..1 · shake: amp · focus: depth or plate id · aperture }
  //              Without keys.center, `center` is scaled by how far the zoom has gone from its first key.
  // Returns { t, z, x, y, sx, sy, roll, seed, lens, focus (a depth, or null: nothing blurred), aperture }.
  const LEGACY_MOVE = ['from', 'to', 'ease', 'zoom', 'pan'];
  const depthOf = (v) => (typeof v === 'string' ? C.get(v).depth : v);   // a plate id -> its depth (an unknown id throws)
  C.camera = (t, o = {}) => {
    const seed = o.seed ?? C.seed;
    const K = o.keys && typeof o.keys === 'object' && !Array.isArray(o.keys) ? o.keys : null;
    let z, e, lens = 1, kick = 0, amp = o.shake ? o.shake.amp : 0;
    if (!K) {
      const from = o.from ?? 0, to = o.to ?? from + 1;
      e = C.easeOf(o.ease)((t - from) / Math.max(1e-6, to - from));
      z = o.zoom ? C.lerp(o.zoom[0], o.zoom[1], e) : 1;
    } else {
      const legacy = LEGACY_MOVE.filter((k) => o[k] !== undefined);
      if (legacy.length) C.warn(`COMPOSE.camera: keys and ${legacy.join(', ')} together: ${legacy.join(', ')} ignored (a keyed camera moves by its keys only)`, 'camera:keys+legacy');
      const ch = (name) => (K[name] == null ? null : C.keys(K[name], t, 'camera.keys.' + name));
      const zk = ch('zoom');
      z = fin(zk) ? zk : 1;
      // how far the zoom has gone from its first key (0 there, 1 at the key farthest from it): scales `center`
      e = 0;
      const span = C.keys.isTrack(K.zoom) ? C.keys.span(K.zoom) : null;
      if (span) {
        const z0 = C.keys(K.zoom, span[0], 'camera.keys.zoom');
        const far = fin(z0) ? Math.max(0, ...K.zoom.map((k) => (k && fin(k.v) ? Math.abs(k.v - z0) : 0))) : 0;
        if (far > 1e-9) e = C.clamp(Math.abs(z - z0) / far);
      }
      const lk = ch('lens');
      if (fin(lk) && lk > 0) lens = lk;
      const sk = ch('shake');
      if (fin(sk)) amp = sk;
    }
    for (const ev of o.events || []) {
      const dt = t - ev.at;
      if (dt <= 0) continue;
      z *= 1 + (ev.zoom ?? 0.04) * C.ease.out(dt / (ev.dur ?? 0.6));
      if (ev.kick) kick += ev.kick * Math.exp(-dt / (ev.decay ?? 0.45));
    }
    const tw = K && K.toward != null ? C.keys(K.toward, t, 'camera.keys.toward') : null;
    const P = Array.isArray(tw) && tw.length === 2 ? tw : o.toward || [CX(), CY()];
    const ck = K && K.center != null ? C.keys(K.center, t, 'camera.keys.center') : null;
    const c = fin(ck) ? ck : (o.center ?? 0.35) * e;
    const tx = C.lerp(P[0], CX(), c), ty = C.lerp(P[1], CY(), c);        // where the subject sits on screen
    let x = P[0] - CX() - (tx - CX()) / z, y = P[1] - CY() - (ty - CY()) / z;
    if (!K && o.pan) { x += C.lerp(o.pan[0][0], o.pan[1][0], e); y += C.lerp(o.pan[0][1], o.pan[1][1], e); }
    if (K && K.pan != null) {
      const pk = C.keys(K.pan, t, 'camera.keys.pan');
      if (Array.isArray(pk) && pk.length === 2) { x += pk[0]; y += pk[1]; }
    }
    let sx = 0, sy = 0, roll = 0;
    const sh = o.shake;
    if (sh || amp || kick) {
      const a = (fin(amp) ? amp : 0) + kick, f = (sh && sh.freq) || 0.7, salt = (sh && sh.salt) || 17;
      sx = a * wobble(seed, t * f, salt);
      sy = 0.7 * a * wobble(seed, t * f, salt + 50);
      if (kick) { sx += kick * wobble(seed, t * 9, salt + 7); sy += kick * wobble(seed, t * 9, salt + 9); }
      roll = (((sh && sh.roll) || 0) * Math.PI / 180) * wobble(seed, t * f * 0.7, salt + 90);
    }
    // focus: a key track, a static depth / plate id, or (legacy window) [f0, f1] racked with the move's ease
    let focus = null;
    if (K && K.focus != null) focus = C.keys(C.keys.map(K.focus, depthOf), t, 'camera.keys.focus');
    else if (Array.isArray(o.focus) && o.focus.length === 2) focus = C.lerp(depthOf(o.focus[0]), depthOf(o.focus[1]), e);
    else if (o.focus != null) focus = depthOf(o.focus);
    if (!fin(focus)) focus = null;
    const ak = K && K.aperture != null ? C.keys(K.aperture, t, 'camera.keys.aperture') : null;
    const aperture = Math.max(0, fin(ak) ? ak : fin(o.aperture) ? o.aperture : 8);
    return { t, z, x, y, sx, sy, roll, seed, lens, focus, aperture };
  };

  // The extra zoom (>= 1) a cover plate needs so its edge never shows; continuous in t, so it never pops.
  // blur (stage px): a blurred plate fades out over about 2 x blur inside its edge, so that much more must be off frame.
  function coverFactor(cam, d, zd, p, blur = 0) {
    const W = C.STAGE.W, H = C.STAGE.H, sr = Math.abs(Math.sin(cam.roll || 0));
    const mx = sr * CY() + 1 + 2 * blur, my = sr * CX() + 1 + 2 * blur;
    const x0 = p.place.ox, y0 = p.place.oy, x1 = x0 + p.w * p.place.s, y1 = y0 + p.h * p.place.s;
    const L = -(x0 - CX() - cam.x * d) * zd, R = (x1 - CX() - cam.x * d) * zd;
    const T = -(y0 - CY() - cam.y * d) * zd, B = (y1 - CY() - cam.y * d) * zd;
    if (L <= 0 || R <= 0 || T <= 0 || B <= 0) return 1;
    return Math.max(1, (CX() + cam.sx + mx) / L, (W - CX() - cam.sx + mx) / R, (CY() + cam.sy + my) / T, (H - CY() - cam.sy + my) / B);
  }

  // Draws one frame of the stage into g (sized S.W x S.H). fn(st) draws the layers far to near.
  C.stage = (g, S, cam, fn) => {
    const W = (S && S.W) || g.canvas.width, H = (S && S.H) || g.canvas.height;
    const k = Math.max(W / C.STAGE.W, H / C.STAGE.H);                   // cover: another aspect crops, never letterboxes
    const st = { g, cam, t: cam.t, k, W, H, base: [k, 0, 0, k, W / 2 - CX() * k, H / 2 - CY() * k] };
    const lens = fin(cam.lens) && cam.lens > 0 ? cam.lens : 1;
    // st.zoomAt(depth): the zoom a layer at that depth sees (modules that cull to the visible area use it too)
    st.zoomAt = (d) => (1 + (cam.z - 1) * d) * lens;
    // st.blurAt(depth): the focus blur of a layer at that depth in stage px (0 without a focus, or under 0.3 device px)
    st.blurAt = (d) => {
      if (!fin(cam.focus) || !fin(d)) return 0;
      const b = (fin(cam.aperture) ? cam.aperture : 8) * Math.abs(d - cam.focus);
      return b * k >= 0.3 ? b : 0;
    };
    // st.layer(depth, draw, plateForCover?, { focus: false }?) draws in stage px through the camera at that depth.
    // With a camera focus, a layer off the focus depth is drawn sharp into a scratch canvas of the frame's size and
    // that canvas is drawn once, blurred by st.blurAt(depth) (a canvas blur costs about the same for a whole frame
    // as for one small sprite, so the blur is never set per draw). Consecutive layers with the same blur and the same
    // composite operation share one scratch, so they cost one blur. focus: false keeps the layer sharp.
    const zoomFor = (cover, d, blur) => {
      const zd = st.zoomAt(d);
      let f = 1;
      if (cover) {
        f = coverFactor(cam, d, zd, cover, blur);
        // keyed per plate: one entry that keeps the worst zoom (fix: more overscan, or a smaller move)
        if (f > 1.0005) C.warn(`plate ${cover.id} shows its edge: up to +${((f - 1) * 100).toFixed(1)} % extra zoom`, 'edge:' + cover.id, f);
      }
      return zd * f;
    };
    const place = (q, d, z) => {
      q.setTransform(...st.base);
      q.translate(CX() + cam.sx, CY() + cam.sy);
      if (cam.roll) q.rotate(cam.roll);
      q.scale(z, z);
      q.translate(-CX() - cam.x * d, -CY() - cam.y * d);
    };
    let pending = null;                          // { canvas, blur (device px, 2 decimals), op }
    const scratch = (i) => {
      const list = C.blurScratch = C.blurScratch || [];
      if (!list[i] || list[i].width !== W || list[i].height !== H) list[i] = C.canvas(W, H);
      return list[i];
    };
    const flush = () => {
      if (!pending) return;
      const p = pending;
      pending = null;
      g.save();
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.globalAlpha = 1;
      g.globalCompositeOperation = p.op;
      g.filter = `blur(${p.blur}px)`;              // device px: a canvas filter ignores the transform
      g.drawImage(p.canvas, 0, 0);
      g.restore();
    };
    st.layer = (d, draw, coverPlate, lo) => {
      const blur = lo && lo.focus === false ? 0 : st.blurAt(d);
      const z = zoomFor(coverPlate, d, blur);
      if (!blur) {
        flush();
        g.save();
        place(g, d, z);
        draw(g);
        g.restore();
        return;
      }
      const px = (blur * k).toFixed(2);
      const cur = scratch(pending && pending.canvas === scratch(0) ? 1 : 0), q = cur.getContext('2d');
      q.setTransform(1, 0, 0, 1, 0, 0);
      q.globalAlpha = 1; q.globalCompositeOperation = 'source-over'; q.filter = 'none';
      q.clearRect(0, 0, W, H);                   // redrawn whole on every call: nothing is carried between frames
      q.save();
      q.globalAlpha = g.globalAlpha;             // a film fading its scene fades the blurred layers too
      place(q, d, z);
      draw(q);
      const op = q.globalCompositeOperation;     // the blend the layer drew with: used when it goes onto the frame
      q.restore();
      if (pending && pending.blur === px && pending.op === op) {
        const pq = pending.canvas.getContext('2d');
        pq.save();
        pq.setTransform(1, 0, 0, 1, 0, 0);
        pq.globalAlpha = 1; pq.globalCompositeOperation = op; pq.filter = 'none';
        pq.drawImage(cur, 0, 0);
        pq.restore();
        return;
      }
      flush();
      pending = { canvas: cur, blur: px, op };
    };
    // st.screen(draw) draws in stage px without the camera (a title, a fixed veil).
    st.screen = (draw) => { flush(); g.save(); g.setTransform(...st.base); draw(g); g.restore(); };
    st.plate = (id, o) => C.drawPlate(st, id, o);
    const before = C.time;
    C.time = cam.t;                              // only read by C.warn (the film time a warning first appeared)
    g.save();
    try { fn(st); flush(); } finally { g.restore(); C.time = before; }
    return st;
  };

  // One plate through the camera at its depth, with its rigs at film time t, all in ONE st.layer pass:
  //   body -> strip-warp / foliage strips -> cloth -> eyelids (an eyelid on a cloth box stays on top of the cloth).
  //   o: { t, depth, alpha, blend, filter, dx, dy, breath: false | {...}, warp: false | { <name>: {...} | false },
  //        sway: false | { <name>: {...} | false }, eyes: { <name>: { blinks, keys } | false },
  //        cloth: false | { <name>: {...} | false }, wind: {...}, poses: false | {...} }
  // A plate with a pose rig (pose.js) draws the pose plate(s) of the moment instead, each through this function.
  // When the plate is drawn in more than one pass (a rig) AND with alpha < 1, a filter or a blend, the passes are first
  // put together on a scratch canvas of the plate's size, which is then drawn once: the overlap at a rig's joint is
  // not composited twice and a blur is applied to the whole plate, not to the body and the cloth apart. (A focus blur
  // applies to the whole layer at once in st.layer: no seam either.)
  const FLAT_BLENDS = new Set([undefined, null, '', 'source-over']);
  C.drawPlate = (st, id, o = {}) => {
    const p = C.get(id);
    if (C.pose && C.pose.route && C.pose.route(st, p, o)) return;
    const t = o.t ?? st.t, d = o.depth ?? p.depth;
    const warp = !p.seq && C.stripWarp ? C.stripWarp.active(p, o.warp, o.sway) : false;
    const cloth = !p.seq && C.cloth && C.cloth.active ? C.cloth.active(p, o) : false;
    const img = p.seq ? C.frameOf(p, t) : warp ? p.body : p.canvas;
    if (!img) return;
    const eyes = !!(C.eyelid && !p.seq && p.eyes && p.eyes.length);
    const passes = (warp ? 1 : 0) + (cloth ? 1 : 0) + (eyes ? 1 : 0);
    const alpha = o.alpha != null && Number.isFinite(+o.alpha) ? C.clamp(+o.alpha) : null;
    const filter = o.filter && o.filter !== 'none' ? o.filter : null;
    const flat = passes > 0 && ((alpha != null && alpha < 1) || filter || !FLAT_BLENDS.has(o.blend));
    const paint = (g) => {
      g.drawImage(img, 0, 0);
      if (warp) C.stripWarp.draw(g, p, t, o.warp, o.sway);
      if (cloth) C.cloth.draw(g, p, t, o.cloth, { ...(st.wind || {}), ...(o.wind || {}) });
      if (eyes) C.eyelid.draw(g, p, t, o.eyes);
    };
    st.layer(d, (g) => {
      g.translate(p.place.ox + (o.dx || 0), p.place.oy + (o.dy || 0));
      g.scale(p.place.s, p.place.s);
      if (alpha != null) g.globalAlpha *= alpha;
      if (o.blend) g.globalCompositeOperation = o.blend;
      if (filter) g.filter = g.filter && g.filter !== 'none' ? `${g.filter} ${filter}` : filter;
      if (C.breath && !p.seq) C.breath.apply(g, p, t, o.breath);
      if (!flat) { paint(g); return; }
      if (!p.flat || p.flat.width !== p.w || p.flat.height !== p.h) p.flat = C.canvas(p.w, p.h);
      const f = p.flat.getContext('2d');
      f.setTransform(1, 0, 0, 1, 0, 0);
      f.globalAlpha = 1; f.globalCompositeOperation = 'source-over'; f.filter = 'none';
      f.clearRect(0, 0, p.w, p.h);                // redrawn whole on every call: nothing is carried between frames
      paint(f);
      g.drawImage(p.flat, 0, 0);
    }, p.cover ? p : null);
  };
})(typeof window !== 'undefined' ? window : globalThis);
