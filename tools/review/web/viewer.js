// Model viewer (#78): the latest GLB of a build (or any step), orbit/zoom/pan, auto-rotate, background and lighting
// presets, stats with the mesh sidecar's numbers, the GLB's own animations, and the modes for reviewing a MESH:
//   display     solid, wireframe, wire over shaded, normals, clay, UV checker, mesh errors (open edges red,
//               over-shared edges orange, loose parts coloured), texture channels (base colour, roughness, normal
//               map, vertex colours)
//   helpers     skeleton (rigged GLB), ruler with a 1.7 m figure, clipping plane (axis + slider), orthographic
//               camera, named views (front / side / top / 3/4), mesh list (hide, isolate)
//   compare     A/B of two steps with one camera and a split slider; the approved concept image over the view
// A light preview is the step's GLB; the full file (stats.full_glb) loads on request. Deep link:
// #/model/<id>?step=<n>&ab=<n>&cam=front&mode=errors&ortho=1 (mesh-util.js parseViewQuery).
// Pure logic lives in mesh-util.js (tests/test_review_viewer.py runs it under node); this file needs a browser.
import { THREE, OrbitControls, loadGLB, makeStage, frameBox, frameRobust, sceneStats } from './three-util.js';
import { h, api, mediaUrl, fmtNum, store } from './lib.js';
import { safeMediaPath, meshEdges, islandColors, robustBox, VIEW_MODES, channelMap, uvCheckerColor, clipPlane,
         splitRects, rulerTicks, meshRows, visibleSet, parseViewQuery, cameraDir, actionLabel, fmtMB,
         fmtLen } from './mesh-util.js';

const BACKGROUNDS = [['blueprint', 'Bản vẽ'], ['plain', 'Tối'], ['grey', 'Xám'], ['white', 'Trắng']];
const LIGHTS = [['studio', 'Studio'], ['soft', 'Mềm'], ['drama', 'Kịch tính']];
const VIEWS = [['front', 'Trước'], ['side', 'Bên'], ['top', 'Trên'], ['34', '3/4']];
const AXES = [['0', 'X'], ['1', 'Y'], ['2', 'Z']];
const ERRORS_MAX_TRIS = 1500000;          // the mesh-error mode welds every vertex in the browser: not above this
const TREE_MAX = 200;
const HUMAN = 1.7;

// stats.full_glb of a step (glbstep.publish_glb with a preview) when it is a safe media path in the step's folder.
function fullGlb(step) {
  const glb = typeof step.glb === 'string' ? step.glb : '';
  const folder = glb.includes('/') ? glb.slice(0, glb.indexOf('/')) : '';
  return folder ? safeMediaPath(folder, step.stats && step.stats.full_glb, ['.glb']) : null;
}

// stats.concept of a step: the approved concept image published beside the GLB.
function conceptOf(step) {
  const glb = typeof step.glb === 'string' ? step.glb : '';
  const folder = glb.includes('/') ? glb.slice(0, glb.indexOf('/')) : '';
  return folder ? safeMediaPath(folder, step.stats && step.stats.concept, ['.png', '.jpg', '.jpeg', '.webp']) : null;
}

function checkerTexture(cells = 8, size = 512) {
  const c = document.createElement('canvas');
  c.width = c.height = size;
  const g = c.getContext('2d');
  const px = size / cells;
  g.font = `${Math.round(px * 0.3)}px monospace`;
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  for (let cv = 0; cv < cells; cv++) for (let cu = 0; cu < cells; cu++) {
    const [r, gr, b] = uvCheckerColor((cu + 0.5) / cells, (cv + 0.5) / cells, cells);
    g.fillStyle = `rgb(${r},${gr},${b})`;
    g.fillRect(cu * px, cv * px, px, px);                       // glTF: v = 0 is the top row of the image
    g.fillStyle = 'rgba(0,0,0,.55)';
    g.fillText(`${String.fromCharCode(65 + (cu % 26))}${cv + 1}`, (cu + 0.5) * px, (cv + 0.5) * px);
  }
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.flipY = false;                                               // glTF UVs: v down, like the GLB's own textures
  t.anisotropy = 4;
  return t;
}

export default async function mount(root, [id], live, alive = () => true) {
  if (!id) { location.hash = '#/'; return {}; }
  let data;
  try { data = await api(`builds/${encodeURIComponent(id)}`); } catch (e) {
    if (alive()) root.append(h('p', { class: 'empty', text: `Không có build "${id}".` }));
    return {};
  }
  if (!alive()) return {};                 // the user already left: build nothing, load no GLB
  let destroyed = false;
  let loadToken = 0, loadTokenB = 0;      // one per model: an A/B pick must not drop a step that is still loading
  let steps = data.steps.filter((s) => s.glb);
  const query = parseViewQuery((location.hash.split('?')[1] || ''));
  const prefs = Object.assign({ bg: 'blueprint', mode: 'solid', light: 'studio', spin: true, grid: true, ruler: false,
    bones: false, ortho: false }, store('viewer') || {});
  if (!VIEW_MODES.some(([m]) => m === prefs.mode)) prefs.mode = 'solid';
  if (query.mode) prefs.mode = query.mode;
  if (query.ortho) prefs.ortho = true;
  if (query.cam || query.ab) prefs.spin = false;
  const save = () => store('viewer', prefs);
  const view = { clip: false, axis: 0, clipT: 0.5, flip: false, split: 0.5, ab: null, full: new Set(), hidden: new Set(),
    solo: null, concept: false, conceptOpacity: 0.5 };

  // ---------------------------------------------------------------- DOM
  const hint = h('div', { class: 'hint', text: 'Kéo: xoay · cuộn/chụm: phóng · chuột phải/hai ngón: dời' });
  const loadBar = h('div', { class: 'loadbar', hidden: true }, h('i'), h('span'));
  const splitLine = h('div', { class: 'mv-split', hidden: true }, h('b', { text: 'A' }), h('b', { text: 'B' }));
  const conceptImg = h('img', { class: 'mv-concept', alt: 'concept đã duyệt', hidden: true });
  const rulerTag = h('div', { class: 'mv-ruler', hidden: true });
  const stage = h('div', { class: 'stage', 'aria-label': 'Xem model 3D' }, conceptImg, splitLine, rulerTag, loadBar, hint);
  const stepSel = h('select', { 'aria-label': 'Bước', onchange: () => load(Number(stepSel.value)) });
  const abSel = h('select', { 'aria-label': 'So sánh với bước', onchange: () => loadB(abSel.value === '' ? null : Number(abSel.value)) });
  const splitRange = h('input', { type: 'range', min: '0', max: '1', step: '0.01', value: '0.5', 'aria-label': 'Vạch chia A/B',
    oninput: () => { view.split = Number(splitRange.value); placeSplit(); } });
  const abBox = h('div', { class: 'mv-row', hidden: true }, h('span', { class: 'muted', text: 'A ◂ ▸ B' }), splitRange);
  const fullBtn = h('button', { hidden: true, onclick: () => { const s = steps[Number(stepSel.value)]; if (s) { view.full.add(s.n); load(Number(stepSel.value)); } } });
  const seg = (items, keyName, onPick, state = prefs, persist = true) => h('div', { class: 'seg' }, items.map(([k, label]) => h('button', {
    class: String(state[keyName]) === k ? 'on' : '', dataset: { k }, text: label,
    onclick: (e) => {
      state[keyName] = k;
      if (persist) save();
      for (const b of e.currentTarget.parentNode.children) b.classList.toggle('on', b.dataset.k === k);
      onPick(k);
    },
  })));
  const toggle = (label, get, set) => {
    const b = h('button', { class: get() ? 'on' : '', text: label, onclick: () => { set(!get()); b.classList.toggle('on', get()); } });
    return b;
  };
  const btnSpin = toggle('⟳ Tự xoay', () => prefs.spin, (v) => { prefs.spin = v; save(); controls.autoRotate = v; });
  const btnGrid = toggle('▦ Lưới sàn', () => prefs.grid, (v) => { prefs.grid = v; save(); grid.visible = v; });
  const btnReset = h('button', { text: '⌖ Khung lại', onclick: () => fit(true) });
  const btnOrtho = toggle('▭ Trực giao', () => prefs.ortho, (v) => { prefs.ortho = v; save(); useCamera(v); });
  const btnRuler = toggle('📏 Thước + người 1,7 m', () => prefs.ruler, (v) => { prefs.ruler = v; save(); buildRuler(); });
  const btnBones = toggle('🦴 Xương', () => prefs.bones, (v) => { prefs.bones = v; save(); buildSkeleton(); });
  const btnClip = toggle('✂ Mặt cắt', () => view.clip, (v) => { view.clip = v; clipBox.hidden = !v; applyClip(); });
  const clipRange = h('input', { type: 'range', min: '0', max: '1', step: '0.005', value: '0.5', 'aria-label': 'Vị trí mặt cắt',
    oninput: () => { view.clipT = Number(clipRange.value); applyClip(); } });
  const clipBox = h('div', { class: 'mv-col', hidden: true },
    h('div', { class: 'mv-row' }, seg(AXES, 'axis', (k) => { view.axis = Number(k); applyClip(); }, view, false),
      toggle('⇄ Lật', () => view.flip, (v) => { view.flip = v; applyClip(); })), clipRange);
  const conceptRange = h('input', { type: 'range', min: '0', max: '1', step: '0.05', value: '0.5', 'aria-label': 'Độ mờ concept',
    oninput: () => { view.conceptOpacity = Number(conceptRange.value); conceptImg.style.opacity = String(view.conceptOpacity); } });
  const btnConcept = toggle('🖼 Phủ concept', () => view.concept, (v) => {
    view.concept = v; conceptImg.hidden = !v; conceptRange.hidden = !v;
    if (v) { if (!prefs.ortho) btnOrtho.click(); setView('front'); }
  });
  conceptRange.hidden = true;
  const conceptBox = h('section', { hidden: true }, h('h2', { text: 'Concept' }), h('div', { class: 'mv-col' }, h('div', { class: 'seg' }, btnConcept), conceptRange));
  const modeNote = h('p', { class: 'muted small mv-note', hidden: true });
  const statsDl = h('dl', { class: 'kv' });
  const animBox = h('div', { class: 'anims' });
  const treeBox = h('div', { class: 'mv-tree' });
  root.append(h('section', { class: 'mv' }, stage, h('aside', { class: 'panel' },
    h('section', {}, h('h2', { text: data.build.title }), h('div', { class: 'seg' }, h('a', { class: 'btn', href: '#/', text: '← Bảng' }),
      h('a', { class: 'btn', href: `#/build/${encodeURIComponent(id)}`, text: 'Bản vẽ dựng' }))),
    h('section', {}, h('h2', { text: 'Bước' }), stepSel, fullBtn),
    h('section', {}, h('h2', { text: 'So sánh A/B' }), abSel, abBox),
    h('section', {}, h('h2', { text: 'Điều khiển' }), h('div', { class: 'seg' }, btnSpin, btnGrid, btnReset)),
    h('section', {}, h('h2', { text: 'Góc nhìn' }), h('div', { class: 'seg' },
      VIEWS.map(([k, label]) => h('button', { text: label, onclick: () => setView(k) })), btnOrtho)),
    h('section', {}, h('h2', { text: 'Hiển thị' }), seg(VIEW_MODES, 'mode', applyModeAll), modeNote),
    h('section', {}, h('h2', { text: 'Công cụ duyệt lưới' }), h('div', { class: 'seg' }, btnClip, btnRuler, btnBones), clipBox),
    conceptBox,
    h('section', {}, h('h2', { text: 'Nền' }), seg(BACKGROUNDS, 'bg', applyBg)),
    h('section', {}, h('h2', { text: 'Ánh sáng' }), seg(LIGHTS, 'light', applyLight)),
    h('section', {}, h('h2', { text: 'Thống kê' }), statsDl),
    h('section', {}, h('h2', { text: 'Các phần (mesh)' }), treeBox),
    h('section', {}, h('h2', { text: 'Hoạt hình' }), animBox))));

  // ---------------------------------------------------------------- three.js
  const ortho = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.01, 200);
  const { renderer, camera: persp, dispose: disposeStage } = makeStage(stage, { alpha: true, fov: 35, onResize: (w, hgt) => {
    const half = (ortho.top - ortho.bottom) / 2, aspect = w / Math.max(1, hgt);
    ortho.left = -half * aspect; ortho.right = half * aspect;
    ortho.updateProjectionMatrix();
    placeSplit();
  } });
  renderer.autoClear = false;
  let camera = persp;
  const scene = new THREE.Scene();
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.autoRotate = prefs.spin;
  controls.autoRotateSpeed = 1.2;
  controls.screenSpacePanning = true;
  const helpers = new THREE.Group();                 // grid, ruler, skeleton: hidden in the wire pass
  scene.add(helpers);
  const grid = new THREE.GridHelper(4, 40, 0x5ef2ff, 0x2b5f8f);
  grid.material.transparent = true;
  grid.material.opacity = 0.3;
  grid.material.depthWrite = false;
  grid.visible = prefs.grid;
  helpers.add(grid);
  const rigs = {
    studio: [new THREE.HemisphereLight(0xffffff, 0x445066, 1.3), dir(0xffffff, 2.4, [2.5, 4, 3]), dir(0xbcd7ff, 0.9, [-3, 2, -2]), dir(0xffffff, 0.6, [0, 1, -4])],
    soft: [new THREE.HemisphereLight(0xffffff, 0x8890a0, 2.4), new THREE.AmbientLight(0xffffff, 0.6)],
    drama: [new THREE.HemisphereLight(0x223355, 0x000000, 0.4), dir(0xffe2c0, 3.4, [3, 2.5, 1.5]), dir(0x5ef2ff, 2.2, [-2.5, 1.5, -3])],
  };
  for (const list of Object.values(rigs)) for (const l of list) { l.visible = false; scene.add(l); }
  function dir(color, intensity, pos) { const d = new THREE.DirectionalLight(color, intensity); d.position.set(...pos); return d; }
  const DS = THREE.DoubleSide;
  const mats = {
    normals: new THREE.MeshNormalMaterial({ side: DS }),
    clay: new THREE.MeshStandardMaterial({ color: 0xd8cbb8, roughness: 0.85, metalness: 0, side: DS }),
    wirePass: new THREE.MeshBasicMaterial({ color: 0x0b1220, wireframe: true, transparent: true, opacity: 0.55 }),
    uv: new THREE.MeshBasicMaterial({ map: checkerTexture(), side: DS }),
    noUv: new THREE.MeshBasicMaterial({ color: 0xff3df2, side: DS }),
    errors: new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.9, metalness: 0, side: DS }),
    vcol: new THREE.MeshBasicMaterial({ vertexColors: true, side: DS }),
    flat: new THREE.MeshBasicMaterial({ color: 0x8a8f99, side: DS }),
    flatNormal: new THREE.MeshBasicMaterial({ color: 0x8080ff, side: DS }),
    open: new THREE.LineBasicMaterial({ color: 0xff2d2d, depthTest: false, transparent: true }),
    over: new THREE.LineBasicMaterial({ color: 0xff9d1e, depthTest: false, transparent: true }),
    ruler: new THREE.LineBasicMaterial({ color: 0xffc857 }),
    human: new THREE.MeshBasicMaterial({ color: 0x5ef2ff, wireframe: true, transparent: true, opacity: 0.45 }),
  };
  const plane = new THREE.Plane(new THREE.Vector3(-1, 0, 0), 0);
  let A = null, B = null;                            // {root, originals: Map, derived: [], mixer, actions, clips, step}
  let fitted = false, ruler = null, skeleton = null, wireOver = false;
  let lastT = performance.now();
  let raf = 0;

  function applyBg(k) {
    stage.classList.remove('plain', 'grey', 'white');
    if (k !== 'blueprint') stage.classList.add(k);
    grid.material.opacity = k === 'white' ? 0.5 : 0.3;
    mats.wirePass.color.set(k === 'white' ? 0x1b2a44 : 0x0b1220);
  }

  function applyLight(k) {
    for (const [name, list] of Object.entries(rigs)) for (const l of list) l.visible = name === k;
  }

  // ---------------------------------------------------------------- display modes
  function channelMaterial(k, sink, orig) {
    // a texture channel of one original material as an unlit material (what the map holds, not how it is lit)
    const prop = channelMap(k);
    const tex = orig && prop ? orig[prop] : null;
    if (tex) return sink.derived(new THREE.MeshBasicMaterial({ map: tex, side: DS }));
    if (prop === 'map' && orig && orig.color) {
      return sink.derived(new THREE.MeshBasicMaterial({ color: orig.color.clone(), vertexColors: Boolean(orig.vertexColors), side: DS }));
    }
    if (prop === 'roughnessMap' && orig && typeof orig.roughness === 'number') {
      return sink.derived(new THREE.MeshBasicMaterial({ color: new THREE.Color().setScalar(orig.roughness), side: DS }));
    }
    return prop === 'normalMap' ? mats.flatNormal : mats.flat;
  }

  function errorParts(o, model) {
    // the mesh-error overlay of one mesh, computed once: island colours + open / over-shared edge segments
    if (o.userData.err !== undefined) return o.userData.err;
    const g = o.geometry, pos = g.attributes.position;
    if (!pos) { o.userData.err = null; return null; }
    const flat = pos.isInterleavedBufferAttribute || pos.itemSize !== 3 ? Float32Array.from({ length: pos.count * 3 }, (_, i) => pos.getComponent(Math.floor(i / 3), i % 3)) : pos.array;
    const res = meshEdges(flat, g.index ? g.index.array : null);
    const geo = g.clone();
    // loose parts are numbered across the whole model (two meshes never share a colour); 0 would be red like the open edges
    const base = model.islands + 1;
    model.islands += res.counts.islands;
    geo.setAttribute('color', new THREE.BufferAttribute(islandColors(Array.from(res.islands, (i) => i + base)), 3));
    const lines = new THREE.Group();
    for (const [arr, mat] of [[res.boundary, mats.open], [res.overshared, mats.over]]) {
      if (!arr.length) continue;
      const lg = new THREE.BufferGeometry();
      lg.setAttribute('position', new THREE.BufferAttribute(arr, 3));
      const ls = new THREE.LineSegments(lg, mat);
      ls.renderOrder = 5;
      lines.add(ls);
      model.derived.push(lg);
    }
    lines.visible = false;
    o.add(lines);
    model.derived.push(geo);
    o.userData.err = { geo, lines, counts: res.counts, base: g };
    return o.userData.err;
  }

  function applyMode(model, k) {
    if (!model) return null;
    const total = { boundary: 0, overshared: 0, degenerate: 0, islands: 0, noUv: 0, skipped: false };
    const tris = k === 'errors' ? sceneStats(model.root).tris : 0;
    const tooBig = tris > ERRORS_MAX_TRIS;
    model.root.traverse((o) => {
      if (!o.isMesh || !model.originals.has(o)) return;
      const orig = model.originals.get(o);
      const each = (fn) => (Array.isArray(orig) ? orig.map(fn) : fn(orig));
      const err = o.userData.err;
      if (err) { o.geometry = err.base; err.lines.visible = false; }
      each((m) => { m.polygonOffset = k === 'wireover'; m.polygonOffsetFactor = 1; m.polygonOffsetUnits = 1; });
      if (k === 'solid' || k === 'wireover') o.material = orig;
      else if (k === 'normals') o.material = mats.normals;
      else if (k === 'clay') o.material = mats.clay;
      else if (k === 'wire') {
        if (!o.userData.wire) {
          o.userData.wire = (Array.isArray(orig) ? orig : [orig]).map((m) => { const c = m.clone(); c.wireframe = true; model.derived.push(c); return c; });
        }
        o.material = Array.isArray(orig) ? o.userData.wire : o.userData.wire[0];
      } else if (k === 'uv') {
        const has = Boolean(o.geometry.attributes.uv);
        if (!has) total.noUv++;
        o.material = has ? mats.uv : mats.noUv;
      } else if (k === 'vcol') {
        o.material = o.geometry.attributes.color ? mats.vcol : mats.flat;
      } else if (k === 'errors') {
        if (tooBig) { total.skipped = true; o.material = mats.clay; return; }
        const e = errorParts(o, model);
        if (!e) { o.material = mats.clay; return; }
        o.geometry = e.geo;
        e.lines.visible = true;
        o.material = mats.errors;
        total.boundary += e.counts.boundary; total.overshared += e.counts.overshared;
        total.degenerate += e.counts.degenerate; total.islands += e.counts.islands;
      } else {
        const key = `ch_${k}`;
        if (!o.userData[key]) o.userData[key] = each((m) => channelMaterial(k, derivedOf(model), m));
        o.material = o.userData[key];
      }
    });
    return total;
  }

  function applyModeAll(k) {
    wireOver = k === 'wireover';
    const t = applyMode(A, k);
    applyMode(B, k);
    let note = '';
    if (t && k === 'errors') {
      note = t.skipped ? `Model trên ${fmtNum(ERRORS_MAX_TRIS)} tam giác: không tính lỗi lưới trong trình duyệt (xem số của sidecar ở Thống kê).`
        : `Đỏ: cạnh hở ${fmtNum(t.boundary)} · cam: cạnh dùng chung > 2 mặt ${fmtNum(t.overshared)} · suy biến ${fmtNum(t.degenerate)} · khối rời ${fmtNum(t.islands)} (mỗi khối một màu; tính trên GLB đang xem, đỉnh hàn theo vị trí).`;
    } else if (t && k === 'uv' && t.noUv) note = `${fmtNum(t.noUv)} mesh không có UV (màu hồng).`;
    else if (k === 'rough') note = 'Ảnh roughness của glTF là ảnh gộp (G = độ nhám, B = kim loại).';
    modeNote.textContent = note;
    modeNote.hidden = !note;
  }

  // channelMaterial's first argument: where a new material is recorded for disposal with its model
  function derivedOf(model) { return { derived: (x) => { model.derived.push(x); return x; } }; }

  // ---------------------------------------------------------------- camera, clip, ruler, skeleton
  function useCamera(wantOrtho) {
    const next = wantOrtho ? ortho : persp;
    if (next === camera) return;
    next.position.copy(camera.position);
    next.quaternion.copy(camera.quaternion);
    camera = next;
    controls.object = camera;
    fit(true);
  }

  function modelBox() {
    const box = new THREE.Box3();
    if (A) box.union(new THREE.Box3().setFromObject(A.root));
    return box;
  }

  function fit(force, dirName = null) {
    if (!A) return;
    if (fitted && !force) return;
    const d = dirName ? new THREE.Vector3(...cameraDir(dirName)) : (fitted ? null : new THREE.Vector3(0.6, 0.35, 1));
    const r = frameRobust(camera, controls, A.root, { pad: 1.35, dir: d, robustBox });
    A.stray = r.stray;
    fitted = true;
  }

  function setView(name) {
    if (prefs.spin) btnSpin.click();
    fit(true, name);
  }

  function applyClip() {
    const box = modelBox();
    if (!view.clip || box.isEmpty()) { renderer.clippingPlanes = []; return; }
    const p = clipPlane({ min: box.min.toArray(), max: box.max.toArray() }, view.axis, view.clipT, view.flip);
    plane.normal.set(...p.normal);
    plane.constant = p.constant;
    renderer.clippingPlanes = [plane];
  }

  function dropHelper(obj) {
    if (!obj) return;
    helpers.remove(obj);
    obj.traverse((o) => { if (o.geometry) o.geometry.dispose(); });
    if (obj.dispose) obj.dispose();
  }

  function buildRuler() {
    dropHelper(ruler);
    ruler = null;
    rulerTag.hidden = true;
    const box = modelBox();
    if (!prefs.ruler || box.isEmpty()) return;
    const size = box.getSize(new THREE.Vector3());
    const hgt = size.y, x = box.max.x + Math.max(0.05, size.x * 0.08), z = box.getCenter(new THREE.Vector3()).z;
    const { step, ticks } = rulerTicks(hgt);
    const tick = Math.max(0.01, hgt * 0.02);
    const pts = [x, box.min.y, z, x, box.max.y, z];
    for (const t of ticks) pts.push(x, box.min.y + t, z, x + tick, box.min.y + t, z);
    pts.push(x - tick, box.max.y, z, x + tick, box.max.y, z);
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
    ruler = new THREE.Group();
    ruler.add(new THREE.LineSegments(g, mats.ruler));
    // the 1.7 m figure: body + head, standing on the model's ground level, beside the ruler
    const body = new THREE.Mesh(new THREE.CylinderGeometry(0.16, 0.2, HUMAN - 0.26, 10, 4), mats.human);
    const head = new THREE.Mesh(new THREE.SphereGeometry(0.12, 10, 8), mats.human);
    const hx = x + tick + 0.35;
    body.position.set(hx, box.min.y + (HUMAN - 0.26) / 2, z);
    head.position.set(hx, box.min.y + HUMAN - 0.12, z);
    ruler.add(body, head);
    helpers.add(ruler);
    rulerTag.textContent = `Cao ${fmtLen(hgt)} · rộng ${fmtLen(size.x)} · sâu ${fmtLen(size.z)} · vạch ${fmtLen(step)} · người ${HUMAN} m (${(hgt / HUMAN).toFixed(2)}× người)`;
    rulerTag.hidden = false;
  }

  function buildSkeleton() {
    dropHelper(skeleton);
    skeleton = null;
    let bones = 0;
    if (A) A.root.traverse((o) => { if (o.isBone) bones++; });
    btnBones.disabled = !bones;
    btnBones.title = bones ? `${bones} xương` : 'GLB này không có xương';
    if (!prefs.bones || !bones) return;
    skeleton = new THREE.SkeletonHelper(A.root);
    skeleton.material.depthTest = false;
    skeleton.material.transparent = true;
    skeleton.renderOrder = 6;
    helpers.add(skeleton);
  }

  // ---------------------------------------------------------------- panels
  function paintStats() {
    if (!A) { statsDl.replaceChildren(); return; }
    const s = sceneStats(A.root);
    const st = (A.step && A.step.stats) || {};
    const rows = [['Mesh', fmtNum(s.meshes), ''], ['Đỉnh', fmtNum(s.verts), ''], ['Tam giác', fmtNum(s.tris), ''], ['Vật liệu', fmtNum(s.materials), ''],
      ['Kích thước', s.size ? `${s.size.x.toFixed(2)} × ${s.size.y.toFixed(2)} × ${s.size.z.toFixed(2)} m` : '–', ''],
      ['Hoạt hình', fmtNum(A.actions.length), '']];
    for (const r of meshRows(Object.assign({}, st, st.rendered_tris == null ? { rendered_tris: s.renderedTris } : {}, A.stray ? { stray: true } : {}))) rows.push([r.label, r.text, r.cls]);
    statsDl.replaceChildren(...rows.flatMap(([k, v, cls]) => [h('dt', { text: k }), h('dd', { class: cls || null, text: v })]));
  }

  function paintAnims() {
    const clips = A ? A.clips : [];
    if (!clips.length) { animBox.replaceChildren(h('span', { class: 'muted', text: 'File GLB này không có hoạt hình.' })); return; }
    animBox.replaceChildren(...clips.map((clip, i) => {
      const btn = h('button', { text: '▶', 'aria-label': `Phát ${clip.name}` });
      btn.onclick = () => {
        const a = A.actions[i];
        const playing = a.isRunning();
        A.actions.forEach((x, j) => { x.stop(); animBox.querySelectorAll('button')[j].textContent = '▶'; });
        if (!playing) { a.reset().play(); btn.textContent = '❚❚'; }
      };
      return h('div', { class: 'a' }, h('span', { text: `${actionLabel(clip.name || `clip ${i + 1}`)} · ${clip.duration.toFixed(1)} s` }), btn);
    }));
  }

  function meshList() {
    const list = [];
    if (A) A.root.traverse((o) => { if (o.isMesh && A.originals.has(o)) list.push(o); });
    return list;
  }

  function applyVisible() {
    const list = meshList();
    const vis = visibleSet(list.map((_, i) => i), view.hidden, view.solo);
    list.forEach((o, i) => { o.visible = vis.has(i); });
  }

  function paintTree() {
    const list = meshList();
    if (!list.length) { treeBox.replaceChildren(h('span', { class: 'muted', text: '–' })); return; }
    const rows = list.slice(0, TREE_MAX).map((o, i) => {
      const g = o.geometry, pos = g.attributes.position;
      const tris = g.index ? g.index.count / 3 : (pos ? pos.count / 3 : 0);
      const cb = h('input', { type: 'checkbox', 'aria-label': `Hiện ${o.name || i + 1}` });
      cb.checked = !view.hidden.has(i);
      cb.onchange = () => { if (cb.checked) view.hidden.delete(i); else view.hidden.add(i); applyVisible(); };
      const solo = h('button', { class: view.solo === i ? 'on' : '', text: '◎', title: 'Cô lập phần này', onclick: () => { view.solo = view.solo === i ? null : i; applyVisible(); paintTree(); } });
      return h('label', { class: 'mv-part' }, cb, h('span', { class: 'nm', text: o.name || `mesh ${i + 1}`, title: o.name || '' }),
        h('span', { class: 'muted mono', text: fmtNum(Math.round(tris * (o.isInstancedMesh ? o.count : 1))) }), solo);
    });
    const all = h('button', { text: 'Hiện tất cả', onclick: () => { view.hidden.clear(); view.solo = null; applyVisible(); paintTree(); } });
    const more = list.length > TREE_MAX ? [h('span', { class: 'muted small', text: `… và ${fmtNum(list.length - TREE_MAX)} mesh nữa` })] : [];
    treeBox.replaceChildren(h('div', { class: 'seg' }, all), ...rows, ...more);   // never null: the DOM would print "null"
  }

  // ---------------------------------------------------------------- loading
  function progress(loaded, total) {
    if (destroyed) return;
    loadBar.hidden = false;
    loadBar.firstChild.style.width = total ? `${Math.min(100, Math.round(100 * loaded / total))}%` : '35%';
    loadBar.lastChild.textContent = total ? `Đang tải ${fmtMB(loaded)} / ${fmtMB(total)}` : `Đang tải ${fmtMB(loaded)}`;
  }

  async function fetchModel(s, wantFull) {
    const full = fullGlb(s);
    const first = wantFull && full ? full : s.glb;
    let gltf = null, shown = first;
    try { gltf = await loadGLB(mediaUrl(first), { onProgress: progress }); } catch (e) {
      // a compressed preview the browser cannot decode (decoder not vendored): open the full GLB of the step instead
      if (full && full !== first) { try { gltf = await loadGLB(mediaUrl(full), { onProgress: progress }); shown = full; } catch (e2) { gltf = null; } }
    }
    return gltf ? { gltf, shown, isFull: shown === full || !full } : null;
  }

  function makeModel(gltf, step) {
    const m = { root: gltf.scene.clone(true), originals: new Map(), derived: [], mixer: null, actions: [], clips: gltf.animations, step, stray: false, islands: 0 };
    m.root.traverse((o) => { if (o.isMesh) m.originals.set(o, o.material); });
    m.mixer = new THREE.AnimationMixer(m.root);
    m.actions = gltf.animations.map((c) => m.mixer.clipAction(c));
    return m;
  }

  function dropModel(m) {
    if (!m) return;
    scene.remove(m.root);
    m.mixer?.stopAllAction();
    for (const x of m.derived) x.dispose();
  }

  async function load(index) {
    const s = steps[index];
    if (!s) return;
    const my = ++loadToken;
    const got = await fetchModel(s, view.full.has(s.n));
    loadBar.hidden = true;
    // A newer pick or a closed view: drop the result (loadGLB's parse is cached and shared; nothing was cloned yet).
    if (destroyed || !alive() || my !== loadToken) return;
    if (!got) { hint.textContent = `Không đọc được ${s.glb}`; return; }
    dropModel(A);
    A = makeModel(got.gltf, s);
    scene.add(A.root);
    view.hidden.clear();
    view.solo = null;
    const box = new THREE.Box3().setFromObject(A.root);
    grid.position.y = box.isEmpty() ? 0 : box.min.y;
    const full = fullGlb(s);
    fullBtn.hidden = !full || got.isFull;
    fullBtn.textContent = full ? `⤓ Tải bản đầy đủ${s.stats && s.stats.full_bytes ? ` (${fmtMB(s.stats.full_bytes)})` : ''}` : '';
    const concept = conceptOf(s);
    conceptBox.hidden = !concept;
    if (concept) conceptImg.src = mediaUrl(concept); else { conceptImg.hidden = true; view.concept = false; btnConcept.classList.remove('on'); conceptRange.hidden = true; }
    applyModeAll(prefs.mode);
    fit(false);
    applyClip();
    buildRuler();
    buildSkeleton();
    paintStats();
    paintAnims();
    paintTree();
  }

  async function loadB(index) {
    const s = index == null ? null : steps[index];
    view.ab = s ? s.n : null;
    const my = ++loadTokenB;
    dropModel(B);
    B = null;
    abBox.hidden = splitLine.hidden = !s;
    if (!s) return;
    const got = await fetchModel(s, false);
    loadBar.hidden = true;
    if (destroyed || !alive() || my !== loadTokenB) return;
    if (!got) { hint.textContent = `Không đọc được ${s.glb}`; abSel.value = ''; abBox.hidden = splitLine.hidden = true; return; }
    B = makeModel(got.gltf, s);
    scene.add(B.root);
    applyMode(B, prefs.mode);
    placeSplit();
  }

  function placeSplit() {
    splitLine.style.left = `${Math.round(view.split * 1000) / 10}%`;
  }

  function paintSteps() {
    const opt = (s, i) => h('option', { value: i, text: `${i + 1}. ${s.label}${i === steps.length - 1 ? ' (mới nhất)' : ''}` });
    stepSel.replaceChildren(...steps.map(opt));
    stepSel.value = String(steps.length - 1);
    const keep = view.ab;
    abSel.replaceChildren(h('option', { value: '', text: '— không so sánh —' }), ...steps.map(opt));
    const bi = keep == null ? -1 : steps.findIndex((x) => x.n === keep);
    abSel.value = bi < 0 ? '' : String(bi);
  }

  // ---------------------------------------------------------------- render
  function draw() {
    renderer.render(scene, camera);
    if (wireOver) {                                  // the same triangles again as lines (skinned meshes follow)
      helpers.visible = false;
      scene.overrideMaterial = mats.wirePass;
      renderer.render(scene, camera);
      scene.overrideMaterial = null;
      helpers.visible = true;
    }
  }

  function frame(now) {
    raf = requestAnimationFrame(frame);
    const dt = Math.min(1, ((now || performance.now()) - lastT) / 1000);
    lastT = now || performance.now();
    A?.mixer.update(dt);
    B?.mixer.update(dt);
    controls.update(Math.min(dt, 1));
    renderer.setScissorTest(false);
    renderer.clear();
    if (A && B) {
      const size = renderer.getSize(new THREE.Vector2());
      const r = splitRects(size.x, size.y, view.split);
      renderer.setScissorTest(true);
      A.root.visible = true; B.root.visible = false;
      renderer.setScissor(...r.a);
      draw();
      A.root.visible = false; B.root.visible = true;
      renderer.setScissor(...r.b);
      draw();
      A.root.visible = true;
      renderer.setScissorTest(false);
    } else {
      draw();
    }
  }

  applyBg(prefs.bg);
  applyLight(prefs.light);
  if (prefs.ortho) { camera = ortho; controls.object = ortho; }
  if (!steps.length) {
    stage.append(h('div', { class: 'note', text: 'Build này chưa có file GLB.' }));
    paintSteps();
  } else {
    paintSteps();
    let first = steps.length - 1;
    if (query.step) { const i = steps.findIndex((x) => x.n === query.step); if (i >= 0) first = i; }
    stepSel.value = String(first);
    await load(first);
    if (query.cam && !destroyed) fit(true, query.cam);
    if (query.ab && !destroyed) {
      const i = steps.findIndex((x) => x.n === query.ab);
      if (i >= 0) { abSel.value = String(i); await loadB(i); }
    }
  }
  if (destroyed) return {};
  raf = requestAnimationFrame(frame);

  const off = live.on('step', (msg) => {
    if (!msg.build || msg.build.id !== id || !msg.data || !msg.data.glb) return;
    stage.querySelector('.note')?.remove();
    const following = !steps.length || Number(stepSel.value) === steps.length - 1;
    const selN = steps[Number(stepSel.value)]?.n;
    steps = steps.filter((x) => x.n !== msg.data.n).concat([msg.data]).sort((a, b) => a.n - b.n);
    paintSteps();
    if (following) load(steps.length - 1); else stepSel.value = String(steps.findIndex((x) => x.n === selN));
  });

  return {
    destroy() {
      if (destroyed) return;
      destroyed = true;
      off();
      cancelAnimationFrame(raf);
      controls.dispose();
      dropModel(A);
      dropModel(B);
      dropHelper(ruler);
      dropHelper(skeleton);
      mats.uv.map.dispose();
      for (const m of Object.values(mats)) m.dispose();
      renderer.clippingPlanes = [];
      disposeStage();
    },
  };
}
