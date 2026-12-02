// Pure helpers of the model viewer (no three.js import: tests/test_review_viewer.py runs them under node).
// Boxes are {min: [x, y, z], max: [x, y, z]} in glTF axes (Y up), like the mesh sidecar <stem>_mesh.json v1.

// Mesh errors of one geometry: vertices welded by quantised position (glTF splits them at UV/normal seams), then the
// edge map gives boundary edges (one face: holes) and over-shared edges (more than two faces), union-find gives the
// loose parts. positions: flat xyz array; index: flat triangle indices or null (non-indexed triplets).
// -> {boundary: Float32Array (6 per edge), overshared: Float32Array, islands: Int32Array (part id per input vertex),
//     counts: {tris, verts, boundary, overshared, degenerate, islands}}
export function meshEdges(positions, index, { eps = 1e-6 } = {}) {
  const n = Math.floor(positions.length / 3);
  const weld = new Int32Array(n);
  const seen = new Map();
  const inv = 1 / eps;
  let w = 0;
  const wx = [];
  for (let i = 0; i < n; i++) {
    const k = `${Math.round(positions[3 * i] * inv)},${Math.round(positions[3 * i + 1] * inv)},${Math.round(positions[3 * i + 2] * inv)}`;
    let id = seen.get(k);
    if (id === undefined) { id = w++; seen.set(k, id); wx.push(i); }
    weld[i] = id;
  }
  const triCount = index ? Math.floor(index.length / 3) : Math.floor(n / 3);
  const vid = (t, c) => weld[index ? index[3 * t + c] : 3 * t + c];
  const edges = new Map();
  let degenerate = 0;
  const parent = new Int32Array(w);
  for (let i = 0; i < w; i++) parent[i] = i;
  const find = (x) => { while (parent[x] !== x) { parent[x] = parent[parent[x]]; x = parent[x]; } return x; };
  const unite = (a, b) => { a = find(a); b = find(b); if (a !== b) parent[Math.max(a, b)] = Math.min(a, b); };
  for (let t = 0; t < triCount; t++) {
    const a = vid(t, 0), b = vid(t, 1), c = vid(t, 2);
    if (a === b || b === c || a === c) { degenerate++; continue; }
    for (const [p, q] of [[a, b], [b, c], [c, a]]) {
      const lo = Math.min(p, q), hi = Math.max(p, q);
      const key = lo * w + hi;
      edges.set(key, (edges.get(key) || 0) + 1);
      unite(lo, hi);
    }
  }
  const bnd = [], over = [];
  for (const [key, cnt] of edges) {
    if (cnt === 2) continue;
    const lo = Math.floor(key / w), hi = key - lo * w;
    const a = wx[lo], b = wx[hi];
    const seg = [positions[3 * a], positions[3 * a + 1], positions[3 * a + 2], positions[3 * b], positions[3 * b + 1], positions[3 * b + 2]];
    (cnt === 1 ? bnd : over).push(...seg);
  }
  const used = new Uint8Array(w);
  for (let t = 0; t < triCount; t++) for (let c = 0; c < 3; c++) used[vid(t, c)] = 1;
  const roots = new Map();
  const islands = new Int32Array(n);
  for (let i = 0; i < n; i++) {
    const r = find(weld[i]);
    if (!roots.has(r)) roots.set(r, roots.size);
    islands[i] = roots.get(r);
  }
  let parts = 0;
  const counted = new Set();
  for (let i = 0; i < w; i++) if (used[i]) { const r = find(i); if (!counted.has(r)) { counted.add(r); parts++; } }
  return {
    boundary: new Float32Array(bnd), overshared: new Float32Array(over), islands,
    counts: { tris: triCount, verts: w, boundary: bnd.length / 6, overshared: over.length / 6, degenerate, islands: parts },
  };
}

// An RGB colour per vertex from its island id (golden-ratio hues: neighbouring ids look different).
export function islandColors(labels) {
  const out = new Float32Array(labels.length * 3);
  for (let i = 0; i < labels.length; i++) {
    const h = (labels[i] * 0.618033988749895) % 1;
    const [r, g, b] = hsl(h, 0.65, 0.58);
    out[3 * i] = r; out[3 * i + 1] = g; out[3 * i + 2] = b;
  }
  return out;
}

function hsl(h, s, l) {
  const f = (n) => { const k = (n + h * 12) % 12; const a = s * Math.min(l, 1 - l); return l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)); };
  return [f(0), f(8), f(4)];
}

function quantile(sorted, q) {
  if (!sorted.length) return 0;
  const pos = (sorted.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
}

// Robust box of flat xyz points: start from the per-axis quantiles lo..hi, then grow to the points within `near` x
// its size until it stops growing (a small dense part does not hide a wide sparse terrain; sentinel vertices 50 km
// away stay out). Same rule as tools/blender/web_glb.py robust_box. -> box or null.
export function robustBox(points, lo = 0.01, hi = 0.99, near = 1) {
  points = finitePoints(points);                       // like web_glb.robust_box: a NaN/Infinity vertex is dropped
  const n = Math.floor(points.length / 3);
  if (!n) return null;
  let min = [0, 0, 0], max = [0, 0, 0];
  for (let a = 0; a < 3; a++) {
    const v = new Float64Array(n);
    for (let i = 0; i < n; i++) v[i] = points[3 * i + a];
    v.sort();
    min[a] = quantile(v, lo); max[a] = quantile(v, hi);
  }
  for (let iter = 0; iter < 12; iter++) {
    const size = Math.max(max[0] - min[0], max[1] - min[1], max[2] - min[2], 1e-9);
    const nmin = [Infinity, Infinity, Infinity], nmax = [-Infinity, -Infinity, -Infinity];
    let k = 0;
    for (let i = 0; i < n; i++) {
      let d = 0;
      for (let a = 0; a < 3; a++) { const x = points[3 * i + a]; d = Math.max(d, min[a] - x, x - max[a]); }
      if (d <= near * size) {
        k++;
        for (let a = 0; a < 3; a++) { const x = points[3 * i + a]; if (x < nmin[a]) nmin[a] = x; if (x > nmax[a]) nmax[a] = x; }
      }
    }
    if (!k) break;
    const same = [0, 1, 2].every((a) => Math.abs(nmin[a] - min[a]) < 1e-9 && Math.abs(nmax[a] - max[a]) < 1e-9);
    min = nmin; max = nmax;
    if (same) break;
  }
  return { min, max };
}

// Flat xyz points without the points that have a non-finite coordinate (the input itself when all are finite).
function finitePoints(points) {
  const n = Math.floor(points.length / 3);
  let bad = 0;
  for (let i = 0; i < 3 * n; i++) if (!Number.isFinite(points[i])) { bad++; break; }
  if (!bad) return points;
  const out = [];
  for (let i = 0; i < n; i++) {
    const x = points[3 * i], y = points[3 * i + 1], z = points[3 * i + 2];
    if (Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(z)) out.push(x, y, z);
  }
  return new Float64Array(out);
}

export function boxSize(b) { return b ? [0, 1, 2].map((a) => b.max[a] - b.min[a]) : [0, 0, 0]; }
export function boxDiag(b) { const s = boxSize(b); return Math.hypot(s[0], s[1], s[2]); }

// {ratio: full diagonal / robust diagonal, stray: ratio > factor}
export function strayInfo(full, robust, factor = 3) {
  const rd = boxDiag(robust), fd = boxDiag(full);
  const ratio = rd > 1e-12 ? fd / rd : 1;
  return { ratio, stray: ratio > factor };
}

// [{tris, count}] -> what the GPU draws each frame (an InstancedMesh draws its triangles count times).
export function renderedTris(meshes) {
  return (meshes || []).reduce((s, m) => s + (m.tris || 0) * Math.max(1, m.count || 1), 0);
}

export function budgetClass(tris, warn = 5e6, refuse = 15e6) {
  return tris > refuse ? 'refuse' : tris > warn ? 'warn' : 'ok';
}

// Button label of an action: the sidecar/glTF `label_vi`, else the prettified name ("flap_wings" -> "Flap wings").
export function actionLabel(name, labels = {}) {
  const l = labels && typeof labels[name] === 'string' && labels[name].trim();
  if (l) return l;
  const s = String(name || '').replace(/[|.]/g, ' ').replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim();
  return s ? s[0].toUpperCase() + s.slice(1) : 'Chuyển động';
}

const VIEW_KEYS = ['action', 'speed', 'cam', 'mode', 'step', 'ab', 'loop', 'ortho'];
const CAMS = ['front', 'side', 'top', '34'];
const LOOPS = ['repeat', 'once', 'pingpong'];

// 'action=flap&speed=0.25&cam=side' -> {action: 'flap', speed: 0.25, cam: 'side'} (unknown keys/values dropped).
export function parseViewQuery(query) {
  const out = {};
  const q = String(query || '').replace(/^[?#]/, '');
  for (const part of q.split('&')) {
    if (!part) continue;
    const i = part.indexOf('=');
    let k, v;
    try { k = decodeURIComponent(i < 0 ? part : part.slice(0, i)); v = decodeURIComponent(i < 0 ? '' : part.slice(i + 1)); } catch (e) { continue; }
    if (!VIEW_KEYS.includes(k)) continue;
    if (k === 'speed') { const x = Number(v); if (x > 0 && x <= 4) out.speed = x; }
    else if (k === 'step' || k === 'ab') { const x = Number(v); if (Number.isInteger(x) && x > 0) out[k] = x; }
    else if (k === 'cam') { if (CAMS.includes(v)) out.cam = v; }
    else if (k === 'loop') { if (LOOPS.includes(v)) out.loop = v; }
    else if (k === 'ortho') { if (v === '1') out.ortho = 1; }
    else if (k === 'mode') { if (VIEW_MODES.some(([m]) => m === v)) out.mode = v; }
    else if (v && v.length <= 120) out[k] = v;
  }
  return out;
}

export function buildViewQuery(state) {
  const parts = [];
  for (const k of VIEW_KEYS) {
    const v = state ? state[k] : undefined;
    if (v === undefined || v === null || v === '' || (k === 'speed' && Number(v) === 1)) continue;
    parts.push(`${k}=${encodeURIComponent(String(v))}`);
  }
  return parts.join('&');
}

// A media path from step stats is only fetched when it is a string under '<build>/', without '..', backslash or a
// leading '/', with an allowed extension. -> the path or null.
export function safeMediaPath(build, p, exts = ['.glb', '.json', '.png', '.jpg', '.jpeg', '.webp']) {
  if (typeof p !== 'string' || !build || p.length > 500) return null;
  if (!p.startsWith(`${build}/`) || p.includes('\\') || p.startsWith('/') || p.includes('\0')) return null;
  if (p.split('/').some((s) => s === '..' || s === '.' || s === '')) return null;
  const dot = p.lastIndexOf('.');
  const ext = dot < 0 ? '' : p.slice(dot).toLowerCase();
  return exts.includes(ext) ? p : null;
}

// Next/previous frame time on the grid of `fps`, clamped to [0, duration].
export function frameStep(t, fps = 24, dir = 1, duration = Infinity) {
  const f = Math.max(1, fps || 24);
  const cur = Math.round((t || 0) * f);
  const n = Math.max(0, cur + (dir < 0 ? -1 : 1));
  return Math.min(Math.max(0, duration), n / f);
}

// motion_check.json v1 metrics of one action -> rows for the panel (Vietnamese labels, red when ok === false).
export const MOTION_LABELS = {
  slide_mm: 'Trượt chân (mm)', kink_deg: 'Gãy khúc (°)', pop_deg: 'Nhảy độ cong (°/khung)',
  penetration: 'Xuyên thân (cặp mặt)', linear_ratio: 'Key LINEAR (%)', jerk_ratio: 'Giật (lần trung vị)',
  rot_step_deg: 'Bước quay (°/khung)',
};

export function motionRows(action) {
  const metrics = (action && action.metrics) || {};
  const rows = [];
  for (const [key, label] of Object.entries(MOTION_LABELS)) {
    const m = metrics[key];
    if (!m || typeof m !== 'object') continue;
    const pct = key === 'linear_ratio';
    const fmt = (x) => (x == null || !isFinite(x) ? 'n/a' : pct ? `${(100 * x).toFixed(1)}` : `${Math.round(x * 100) / 100}`);
    const hasValue = m.value !== null && m.value !== undefined;
    rows.push({
      key, label, value: hasValue ? m.value : null, limit: m.limit ?? null, ok: m.ok ?? null,
      bad: m.ok === false,
      text: hasValue ? `${fmt(m.value)}${m.limit != null ? ` / ${fmt(m.limit)}` : ''}` : `n/a${m.why ? ` (${m.why})` : ''}`,
      note: m.where || m.why || '',
    });
  }
  return rows;
}

// Bones whose path shows how a motion reads: wing tips, feet/toes/claws, tail tip, head (at most `max`).
export function pickTrailBones(names, max = 6) {
  const list = (names || []).map(String);
  const score = (n) => {
    const s = n.toLowerCase();
    if (/(wing|canh).*(tip|end|dau)|tip.*(wing|canh)/.test(s)) return 6;
    if (/(toe|claw|foot|feet|paw|mong|chan)/.test(s)) return 5;
    if (/(tail|duoi)/.test(s)) return /(tip|end|\d{2}|_0*[5-9]$)/.test(s) ? 4.5 : 3;
    if (/(head|dau)$|^head|skull/.test(s)) return 3.5;
    if (/tip|end/.test(s)) return 2;
    return 0;
  };
  const scored = list.map((n, i) => ({ n, i, s: score(n) })).filter((x) => x.s > 0);
  scored.sort((a, b) => b.s - a.s || a.i - b.i);
  // a chain (tail_01 .. tail_09) keeps only its last bone
  const out = [];
  for (const x of scored) {
    const stem = x.n.replace(/[._-]?\d+$/, '');
    const dup = out.findIndex((o) => o.replace(/[._-]?\d+$/, '') === stem && /\d$/.test(o) && /\d$/.test(x.n));
    // the highest number, not the last string: tail_11 is after tail_9
    if (dup >= 0) { if (chainIndex(x.n) > chainIndex(out[dup])) out[dup] = x.n; continue; }
    out.push(x.n);
    if (out.length >= max) break;
  }
  return out;
}

function chainIndex(name) {
  const m = /(\d+)$/.exec(name);
  return m ? Number(m[1]) : -1;
}

export function fmtMB(bytes) {
  if (bytes == null || !isFinite(bytes)) return '–';
  return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function fmtLen(m) {
  const a = Math.abs(m);
  return a >= 1000 ? `${(a / 1000).toPrecision(3)} km` : a >= 1 ? `${a.toPrecision(3)} m` : `${(a * 100).toPrecision(3)} cm`;
}

// Camera direction of a named view, from the target towards the camera (glTF: +Z is the front of a Hunyuan blank).
export function cameraDir(name) {
  return { front: [0, 0, 1], side: [1, 0, 0], top: [0, 1, 0.0001], '34': [0.65, 0.35, 0.75] }[name] || [0.6, 0.35, 1];
}

// ------------------------------------------------------------------ viewer modes of #78 (pure parts)
// [key, Vietnamese label] of every display mode of the model viewer, in button order.
export const VIEW_MODES = [
  ['solid', 'Đặc'], ['wire', 'Khung dây'], ['wireover', 'Dây trên khối'], ['normals', 'Pháp tuyến'], ['clay', 'Đất sét'],
  ['uv', 'UV checker'], ['errors', 'Lỗi lưới'], ['base', 'Màu gốc'], ['rough', 'Độ nhám'], ['nmap', 'Normal map'],
  ['vcol', 'Màu đỉnh'],
];

// The material property that holds the texture a channel mode shows.
export function channelMap(mode) {
  return { base: 'map', rough: 'roughnessMap', nmap: 'normalMap' }[mode] || null;
}

// Colour [r, g, b] (0..255) of the UV checker at (u, v): `cells` x `cells` squares, light/dark alternating, the hue
// follows u (red -> blue) and the brightness v, so a flipped, stretched or tiled UV island is seen at once.
export function uvCheckerColor(u, v, cells = 8) {
  const cu = Math.min(cells - 1, Math.max(0, Math.floor(u * cells)));
  const cv = Math.min(cells - 1, Math.max(0, Math.floor(v * cells)));
  const dark = (cu + cv) % 2 === 1;
  const [r, g, b] = hsl((cu / cells) * 0.66, 0.55, (dark ? 0.3 : 0.62) + 0.12 * (cv / Math.max(1, cells - 1)));
  return [Math.round(r * 255), Math.round(g * 255), Math.round(b * 255)];
}

// Clipping plane across a box: axis 0|1|2, t in 0..1 from min to max, flip keeps the other side.
// -> {normal: [x, y, z], constant, at}: a point p is KEPT when normal . p + constant >= 0 (three.js Plane).
export function clipPlane(box, axis = 0, t = 0.5, flip = false) {
  const a = [0, 1, 2].includes(axis) ? axis : 0;
  const k = Math.min(1, Math.max(0, Number.isFinite(t) ? t : 0.5));
  const at = box.min[a] + (box.max[a] - box.min[a]) * k;
  const normal = [0, 0, 0];
  normal[a] = flip ? 1 : -1;
  return { normal, constant: flip ? -at : at, at };
}

// Scissor rectangles [x, y, w, h] (pixels, origin bottom-left) of an A/B split at t (0..1 of the width): A left, B right.
export function splitRects(width, height, t = 0.5) {
  const w = Math.max(1, Math.round(width)), hgt = Math.max(1, Math.round(height));
  const x = Math.min(w - 1, Math.max(1, Math.round(w * Math.min(1, Math.max(0, t)))));
  return { a: [0, 0, x, hgt], b: [x, 0, w - x, hgt], x };
}

// Ticks of a height ruler: a step of 1, 2 or 5 x 10^k that gives at most `most` ticks. -> {step, ticks: [heights]}
export function rulerTicks(height, most = 10) {
  const hgt = Math.max(0, Number(height) || 0);
  if (hgt <= 0) return { step: 0, ticks: [] };
  let step = Math.pow(10, Math.floor(Math.log10(hgt / most)));
  for (const m of [1, 2, 5, 10]) { if (hgt / (step * m) <= most) { step *= m; break; } }
  const ticks = [];
  for (let i = 0; i * step <= hgt + 1e-9; i++) ticks.push(Math.round(i * step * 1e6) / 1e6);
  return { step, ticks };
}

// Rows of the Thống kê panel from a step's stats (glbstep.py: mesh_summary of the sidecar, budget, stray, iou):
// [{label, text, cls}] with cls '' | 'warn' | 'bad'.
export function meshRows(stats) {
  const s = stats || {};
  const rows = [];
  const num = (x) => Number(x).toLocaleString('vi-VN');
  if (s.rendered_tris != null) {
    const b = s.budget || budgetClass(s.rendered_tris);
    rows.push({ label: 'Tam giác vẽ', text: num(s.rendered_tris), cls: b === 'refuse' ? 'bad' : b === 'warn' ? 'warn' : '' });
  }
  if (s.instances) rows.push({ label: 'Instance', text: num(s.instances), cls: '' });
  if (s.glb_bytes != null) rows.push({ label: s.preview ? 'File (bản nhẹ)' : 'File', text: fmtMB(s.glb_bytes), cls: '' });
  if (s.full_bytes != null) rows.push({ label: 'Bản đầy đủ', text: fmtMB(s.full_bytes), cls: '' });
  if (s.stray) rows.push({ label: 'Đỉnh lạc', text: 'có (khung theo phần chính)', cls: 'warn' });
  const m = s.mesh_summary;
  if (m && typeof m === 'object') {
    const cnt = (label, v, cls) => { if (v != null) rows.push({ label, text: num(v), cls: v > 0 ? cls : '' }); };
    cnt('Cạnh hở', m.boundary_edges, 'bad');
    cnt('Cạnh non-manifold', m.non_manifold_edges != null ? m.non_manifold_edges : m.overshared_edges, 'bad');
    cnt('Tam giác suy biến', m.degenerate_tris, 'warn');
    if (m.islands != null) rows.push({ label: 'Khối rời', text: num(m.islands), cls: m.islands > 1 ? 'warn' : '' });
    if (m.watertight != null) rows.push({ label: 'Kín', text: m.watertight ? 'có' : 'không', cls: m.watertight ? '' : 'warn' });
    if (m.has_uv != null) rows.push({ label: 'UV', text: m.has_uv ? 'có' : 'không', cls: m.has_uv ? '' : 'warn' });
  }
  if (typeof s.iou === 'number') rows.push({ label: 'IoU bóng ↔ concept', text: s.iou.toFixed(3), cls: s.iou < 0.5 ? 'warn' : '' });
  if (typeof s.mesh_note === 'string' && s.mesh_note) rows.push({ label: 'Ghi chú lưới', text: s.mesh_note.slice(0, 80), cls: '' });
  return rows;
}

// Isolate: which meshes stay visible. ids: all mesh ids; hidden: Set of ids switched off; solo: one id or null.
export function visibleSet(ids, hidden, solo) {
  if (solo != null && ids.includes(solo)) return new Set([solo]);
  return new Set(ids.filter((i) => !(hidden && hidden.has(i))));
}
