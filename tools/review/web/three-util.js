// three.js helpers shared by the blueprint build view and the model viewer.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

export { THREE, OrbitControls };

const loader = new GLTFLoader();
const cache = new Map();
const VENDOR = './vendor/three/examples/jsm/';
let decoders = null;

// Optional decoders (tools/review/vendor_three.py OPTIONAL): Draco (WebAssembly when the page may compile it, else the
// JS build), meshopt and KTX2 (WebAssembly only). A missing file leaves that decoder out: a compressed GLB then fails
// to load and the viewer opens the uncompressed full GLB instead. -> Promise {draco, meshopt, ktx2, wasm}.
// KTX2 needs a renderer (detectSupport): loadGLB sets the decoders up without one, so a later call with a renderer
// still adds KTX2 (each step runs once).
let ktx2Setup = null;
export function setupDecoders(renderer = null) {
  if (!decoders) decoders = baseDecoders();
  if (renderer && !ktx2Setup) ktx2Setup = decoders.then((out) => addKTX2(out, renderer));
  return ktx2Setup || decoders;
}

function baseDecoders() {
  return (async () => {
    const out = { draco: false, meshopt: false, ktx2: false, wasm: false };
    try { await WebAssembly.compile(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0])); out.wasm = true; } catch (e) { /* CSP without 'wasm-unsafe-eval' */ }
    try {
      const { DRACOLoader } = await import('three/addons/loaders/DRACOLoader.js');
      const d = new DRACOLoader();
      d.setDecoderPath(`${VENDOR}libs/draco/`);
      d.setDecoderConfig({ type: out.wasm ? 'wasm' : 'js' });
      loader.setDRACOLoader(d);
      out.draco = true;
    } catch (e) { /* not vendored */ }
    if (out.wasm) {
      try {
        const { MeshoptDecoder } = await import('three/addons/libs/meshopt_decoder.module.js');
        loader.setMeshoptDecoder(MeshoptDecoder);
        out.meshopt = true;
      } catch (e) { /* not vendored */ }
    }
    return out;
  })();
}

async function addKTX2(out, renderer) {
  if (!out.wasm || out.ktx2) return out;
  try {
    const { KTX2Loader } = await import('three/addons/loaders/KTX2Loader.js');
    loader.setKTX2Loader(new KTX2Loader().setTranscoderPath(`${VENDOR}libs/basis/`).detectSupport(renderer));
    out.ktx2 = true;
  } catch (e) { /* not vendored */ }
  return out;
}

// The parsed glTF of a URL (cached: steps are replayed many times). Callers clone gltf.scene before changing it.
// The decoders are set up on first use (the blueprint view gets Draco previews too). onProgress(loaded, total) reports the download of the first load (the byte progress bar of the viewer).
export function loadGLB(url, { onProgress = null } = {}) {
  if (!cache.has(url)) {
    const p = setupDecoders().then(() => loader.loadAsync(url, onProgress
      ? (e) => { try { onProgress(e.loaded, e.lengthComputable ? e.total : 0); } catch (err) { /* view gone */ } }
      : undefined));
    p.catch(() => cache.delete(url));
    cache.set(url, p);
  }
  return cache.get(url);
}

// A renderer + camera that follow the size of `stage` (a positioned element). -> {renderer, camera, resize(), dispose()}
export function makeStage(stage, { alpha = true, fov = 35, onResize = null } = {}) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha, preserveDrawingBuffer: false });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.0;
  stage.prepend(renderer.domElement);
  const camera = new THREE.PerspectiveCamera(fov, 1, 0.01, 200);
  const resize = () => {
    const w = stage.clientWidth || 1, hgt = stage.clientHeight || 1;
    renderer.setSize(w, hgt, false);
    camera.aspect = w / hgt;
    camera.updateProjectionMatrix();
    if (onResize) onResize(w, hgt);
  };
  const ro = new ResizeObserver(resize);
  ro.observe(stage);
  resize();
  return {
    renderer, camera, resize,
    dispose() { ro.disconnect(); renderer.dispose(); renderer.domElement.remove(); },
  };
}

// Place the camera so the box fills the view; keeps the current viewing direction.
export function frameBox(camera, controls, box, pad = 1.4, dir = null) {
  if (box.isEmpty()) return;
  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const radius = Math.max(size.length() / 2, 0.05);
  const d = (dir || camera.position.clone().sub(controls.target)).normalize();
  if (!isFinite(d.x) || d.lengthSq() === 0) d.set(0.55, 0.35, 1).normalize();
  let dist;
  if (camera.isOrthographicCamera) {                 // an orthographic camera frames by its frustum, not its distance
    const aspect = Math.max(1e-3, (camera.right - camera.left) / Math.max(1e-6, camera.top - camera.bottom));
    const half = Math.max(radius * pad * 0.75, 0.05);
    camera.top = half; camera.bottom = -half; camera.left = -half * aspect; camera.right = half * aspect;
    camera.zoom = 1;
    dist = radius * 4;
  } else {
    const fov = THREE.MathUtils.degToRad(camera.fov);
    const fit = Math.min(fov, 2 * Math.atan(Math.tan(fov / 2) * camera.aspect));
    dist = (radius * pad) / Math.sin(fit / 2);
  }
  controls.target.copy(center);
  camera.position.copy(center).addScaledVector(d, dist);
  camera.near = Math.max(dist / 200, 0.005);
  camera.far = dist * 50;
  camera.updateProjectionMatrix();
  controls.update();
}

// meshes, verts, tris (unique geometry), renderedTris (an InstancedMesh draws its triangles .count times; a geometry
// used by several meshes counts each time), instances, materials, size (Box3 of the scene).
export function sceneStats(root) {
  let meshes = 0, verts = 0, tris = 0, rendered = 0, instances = 0;
  const mats = new Set();
  const geos = new Set();
  root.traverse((o) => {
    if (!o.isMesh) return;
    meshes += 1;
    const g = o.geometry;
    const pos = g.attributes.position;
    const t = g.index ? g.index.count / 3 : (pos ? pos.count / 3 : 0);
    if (!geos.has(g)) { geos.add(g); verts += pos ? pos.count : 0; tris += t; }
    const k = o.isInstancedMesh ? o.count : 1;
    if (o.isInstancedMesh) instances += o.count;
    rendered += t * k;
    (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => mats.add(m));
  });
  const box = new THREE.Box3().setFromObject(root);
  return { meshes, verts, tris: Math.round(tris), renderedTris: Math.round(rendered), instances, materials: mats.size,
    size: box.isEmpty() ? null : box.getSize(new THREE.Vector3()) };
}

// World positions sampled from every mesh (<= max points; an InstancedMesh gives each instance's position and its
// bounding-box corners): the input of the robust framing box. -> Float32Array (flat xyz)
export function samplePoints(root, max = 200000) {
  root.updateMatrixWorld(true);
  const meshes = [];
  let total = 0;
  root.traverse((o) => {
    if (o.isMesh && o.geometry.attributes.position) { meshes.push(o); total += o.isInstancedMesh ? o.count * 9 : o.geometry.attributes.position.count; }
  });
  const out = [];
  const v = new THREE.Vector3(), m = new THREE.Matrix4();
  for (const o of meshes) {
    const pos = o.geometry.attributes.position;
    if (o.isInstancedMesh) {
      if (!o.geometry.boundingBox) o.geometry.computeBoundingBox();
      const bb = o.geometry.boundingBox;
      const step = Math.max(1, Math.floor(o.count / 4000));
      for (let i = 0; i < o.count; i += step) {
        o.getMatrixAt(i, m);
        m.premultiply(o.matrixWorld);
        v.set(0, 0, 0).applyMatrix4(m); out.push(v.x, v.y, v.z);
        for (const x of [bb.min.x, bb.max.x]) for (const y of [bb.min.y, bb.max.y]) for (const z of [bb.min.z, bb.max.z]) {
          v.set(x, y, z).applyMatrix4(m); out.push(v.x, v.y, v.z);
        }
      }
      continue;
    }
    const share = Math.max(32, Math.floor(max * pos.count / Math.max(1, total)));
    const step = Math.max(1, Math.floor(pos.count / share));
    for (let i = 0; i < pos.count; i += step) {
      v.fromBufferAttribute(pos, i).applyMatrix4(o.matrixWorld);
      out.push(v.x, v.y, v.z);
    }
  }
  return new Float32Array(out);
}

// Frame the camera on the robust box of the model (1-99 % of sampled points, grown to near parts: robustBox of
// mesh-util.js) instead of min/max, so 8 sentinel vertices 50 km below a terrain do not turn the model into a speck.
// -> {robust: Box3, full: Box3, ratio, stray}
export function frameRobust(camera, controls, root, { pad = 1.35, dir = null, robustBox = null } = {}) {
  const full = new THREE.Box3().setFromObject(root);
  const rb = robustBox ? robustBox(samplePoints(root)) : null;
  const robust = rb ? new THREE.Box3(new THREE.Vector3(...rb.min), new THREE.Vector3(...rb.max)).intersect(full) : full.clone();
  if (robust.isEmpty()) robust.copy(full);
  const fd = full.getSize(new THREE.Vector3()).length(), rd = robust.getSize(new THREE.Vector3()).length();
  const ratio = rd > 1e-9 ? fd / rd : 1;
  frameBox(camera, controls, robust, pad, dir);
  return { robust, full, ratio, stray: ratio > 3 };
}

// A soft round sprite texture drawn on a canvas (no image file, no data: URL).
export function glowTexture(color = '#5ef2ff') {
  const c = document.createElement('canvas');
  c.width = c.height = 64;
  const g = c.getContext('2d');
  const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, '#ffffff');
  grad.addColorStop(0.25, color);
  grad.addColorStop(1, 'rgba(0,0,0,0)');
  g.fillStyle = grad;
  g.fillRect(0, 0, 64, 64);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

export function disposeTree(root, { geometry = true, material = true } = {}) {
  root.traverse((o) => {
    if (geometry && o.geometry) o.geometry.dispose();
    if (material && o.material) (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => m.dispose());
  });
}
