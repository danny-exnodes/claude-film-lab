// TOON depth of field for the three.js looks (clay-3d, lowpoly-90s, cardboard, popup-paper, ink-wash-3d): a rack focus
// for `method: code`. The scene is rendered into a render target with a depth texture, then one full-screen pass blurs
// each pixel by its circle of confusion: CoC px = aperture * (H / 1080) * |1 - focus / z| (z = distance along the view
// axis; a point at infinity gets `aperture`, a point at half the focus distance too), capped at 2 x aperture.
// The blur is a fixed 48-tap golden-angle (Vogel) disc gathered with each tap's own CoC (a sharp pixel is not smeared
// by a blurred background behind it; a blurred foreground spills over what is behind it). No random numbers: the same
// frame gives the same bytes on the same machine. Written by the lab; no three.js example code copied.
//
//   T.dof.render(THREE, renderer, scene, camera, fs)   // fs.focus = { dist, aperture } (TOON.frameState); draws into
//                                                      // the renderer's canvas; false (plain render) when it cannot
// Any failure warns once (TOON.report) and falls back to the plain render: never a blank frame.
(function (root) {
  'use strict';
  const T = root.TOON;
  if (!T || !T.look3d) throw new Error('dof.js needs tools/toon/look3d.js first');
  const TAPS = 48;
  const D = T.dof = { TAPS };
  const cache = {};

  const VERT = `varying vec2 vUv;
void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;
  const FRAG = `#include <packing>
uniform sampler2D tColor;
uniform sampler2D tDepth;
uniform vec2 res;
uniform float cNear, cFar, focus, aperture, maxCoc;
varying vec2 vUv;
float distAt(vec2 uv) { return -perspectiveDepthToViewZ(texture2D(tDepth, uv).x, cNear, cFar); }
float cocAt(float z) { return min(maxCoc, aperture * abs(1.0 - focus / max(z, 1e-4))); }
void main() {
  float zc = distAt(vUv), cc = cocAt(zc);
  vec4 sum = vec4(texture2D(tColor, vUv).rgb, 1.0);
  for (int i = 0; i < ${TAPS}; i++) {
    float fi = float(i);
    float r = sqrt((fi + 0.5) / ${TAPS}.0) * maxCoc;
    float a = fi * 2.399963229728653;
    vec2 uv = clamp(vUv + vec2(cos(a), sin(a)) * r / res, vec2(0.0), vec2(1.0));
    float z = distAt(uv), ct = cocAt(z);
    if (z > zc) ct = min(ct, cc);
    float w = clamp(ct - r + 1.0, 0.0, 1.0);
    sum += vec4(texture2D(tColor, uv).rgb * w, w);
  }
  gl_FragColor = vec4(sum.rgb / sum.a, 1.0);
  #include <colorspace_fragment>
}`;

  // The render target (MSAA 4 when the renderer can, with a depth texture) and the full-screen pass, per size.
  function setup(THREE, r, W, H) {
    const key = `${W}x${H}`;
    if (cache.key === key && cache.rt) return cache;
    if (cache.rt) { cache.rt.dispose(); cache.rt.depthTexture.dispose(); }
    const max = (r.capabilities && r.capabilities.maxSamples) || 0, samples = Math.min(4, max);
    if (samples < 4 && !cache.warnedMsaa) { cache.warnedMsaa = true; T.warn(`depth of field: this WebGL gives ${max} MSAA samples (4 asked): edges in the blur pass are not antialiased`); }
    const depthTexture = new THREE.DepthTexture(W, H);
    depthTexture.type = THREE.UnsignedIntType;
    const rt = new THREE.WebGLRenderTarget(W, H, { samples, depthTexture, depthBuffer: true });
    rt.texture.colorSpace = THREE.SRGBColorSpace;     // stored like the canvas (8-bit sRGB), read back as linear
    if (!cache.mat) {
      cache.mat = new THREE.ShaderMaterial({
        vertexShader: VERT, fragmentShader: FRAG, depthTest: false, depthWrite: false,
        uniforms: { tColor: { value: null }, tDepth: { value: null }, res: { value: new THREE.Vector2(W, H) }, cNear: { value: 0.05 },
                    cFar: { value: 400 }, focus: { value: 5 }, aperture: { value: 6 }, maxCoc: { value: 12 } } });
      cache.quad = new THREE.Scene();
      cache.quad.add(new THREE.Mesh(new THREE.PlaneGeometry(2, 2), cache.mat));
      cache.ortho = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    }
    Object.assign(cache, { key, rt });
    return cache;
  }

  // CoC in px of a point at distance z (the shader's formula, for tests and docs).
  D.coc = (focus, aperture, H, z) => Math.min(2 * aperture * (H / 1080), aperture * (H / 1080) * Math.abs(1 - focus / Math.max(z, 1e-4)));

  D.render = (THREE, r, scene, cam, fs) => {
    const f = fs && fs.focus;
    if (!f) { r.render(scene, cam); return false; }
    try {
      const S = setup(THREE, r, fs.W, fs.H), u = S.mat.uniforms, k = fs.H / 1080;
      r.setRenderTarget(S.rt);
      r.render(scene, cam);
      r.setRenderTarget(null);
      u.tColor.value = S.rt.texture; u.tDepth.value = S.rt.depthTexture;
      u.res.value.set(fs.W, fs.H); u.cNear.value = cam.near; u.cFar.value = cam.far;
      u.focus.value = Math.max(cam.near * 1.01, f.dist); u.aperture.value = f.aperture * k; u.maxCoc.value = Math.max(1, 2 * f.aperture * k);
      r.render(S.quad, S.ortho);
      return true;
    } catch (e) {
      if (!cache.failed) { cache.failed = true; T.warn(`depth of field could not run (${e && e.message || e}): frames drawn sharp`); }
      try { r.setRenderTarget(null); } catch (_) { /* the plain render below is what matters */ }
      r.render(scene, cam);
      return false;
    }
  };
  D.cache = cache;
})(typeof window !== 'undefined' ? window : globalThis);
