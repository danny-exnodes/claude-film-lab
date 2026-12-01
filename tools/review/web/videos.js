// The Video section (#82): every mp4 of a project/episode in one table (Blender renders, turntables, H3/Seedance
// clips, drafts and finals of the episode; legacy renders published before #82 too), grouped by shot (default) or by
// chapter (<media>/_projects.json), chip filters (engine, kind, shot, asset), a player (the 720p proxy when there is
// one; ⤓ downloads the original), the source panel (shot3d, keyframe, workflow, seed, model, request, cost) and a
// synchronised side-by-side compare of two rows (play/pause/seek/rate locked together; requestVideoFrameCallback keeps
// them on the same frame when the browser has it).
// Routes: #/videos?project=&episode=&shot=&asset=&build= and #/p/<project>/<episode>/video[/<shot>] (tree.js embeds
// it). Only pure functions run at import time (tests/test_review_video.py imports them under node).
import { h, api, ago, mediaUrl, dlLink, fmtDur, store } from './lib.js';

const KIND_VI = { render: 'render', clip: 'clip AI', turntable: 'turntable', preview: 'preview', motion: 'motion test',
  draft: 'nháp', final: 'bản cuối', other: 'khác' };
const STATUS_VI = { rendering: 'đang render', done: 'xong', approved: 'duyệt', rejected: 'loại' };
const FILTER_KEYS = [['engine', 'Engine'], ['kind', 'Loại'], ['shot', 'Shot'], ['asset', 'Tài sản']];
const LOCAL = new Set(['blender', 'comfy-h3', 'comfy-qwen', 'comfy-hunyuan3d', 'toon']);

// ------------------------------------------------------------------ pure functions
export function videoTags(v) {
  return { engine: v.engine ? [v.engine] : [], kind: v.video_kind ? [v.video_kind] : [],
           shot: v.shot ? [v.shot] : [], asset: v.asset ? [v.asset] : [] };
}

const shotNum = (s) => { const m = /^s(\d{2,3})$/.exec(s || ''); return m ? Number(m[1]) : null; };

// The chapter of a shot: chapters = [{id, label, shots: [first, last]}] (last optional).
export function chapterOf(shot, chapters) {
  const n = shotNum(shot);
  if (n == null) return null;
  for (const c of chapters || []) {
    const a = shotNum((c.shots || [])[0]);
    const b = shotNum((c.shots || [])[1]) ?? a;
    if (a != null && n >= a && n <= b) return c;
  }
  return null;
}

// -> [[key, label, rows]]: by 'shot' (shot order, no shot last), 'chapter' or 'none'.
export function groupVideos(rows, by = 'shot', chapters = []) {
  if (by === 'none') return [['', 'Tất cả', rows]];
  const m = new Map();
  for (const v of rows) {
    let key, label;
    if (by === 'chapter') {
      const c = chapterOf(v.shot, chapters);
      key = c ? c.id : '~';
      label = c ? c.label : 'Ngoài chương';
    } else {
      key = v.shot || '~';
      label = v.shot ? v.shot.toUpperCase() : 'Không có shot';
    }
    if (!m.has(key)) m.set(key, [key, label, []]);
    m.get(key)[2].push(v);
  }
  const order = by === 'chapter' ? (chapters || []).map((c) => c.id) : null;
  return [...m.values()].sort((a, b) => {
    if (a[0] === '~' || b[0] === '~') return (a[0] === '~') - (b[0] === '~');
    if (order) return order.indexOf(a[0]) - order.indexOf(b[0]);
    return (shotNum(a[0]) ?? 0) - (shotNum(b[0]) ?? 0) || (a[0] < b[0] ? -1 : 1);
  });
}

export function matchesFilters(v, sel) {
  const tags = videoTags(v);
  for (const [k, set] of Object.entries(sel || {})) if (set && set.size && !tags[k].some((x) => set.has(x))) return false;
  return true;
}

export function parseVideoQuery(query) {
  const f = { project: '', episode: '', shot: '', asset: '', build: '', kind: '' };
  for (const part of String(query || '').split('&')) {
    const [k, v = ''] = part.split('=');
    try { if (k in f) f[k] = decodeURIComponent(v); } catch (e) { /* a bad escape: ignored */ }
  }
  return f;
}

function sourceRows(v) {
  const s = v.source || {};
  const rows = [];
  for (const [k, label] of [['shot3d', 'shot3d'], ['keyframe', 'Khung khoá'], ['workflow', 'Workflow'], ['model', 'Model'],
    ['seed', 'Seed'], ['req', 'Request'], ['prompt_id', 'Prompt id'], ['gpu_seconds', 'GPU s'], ['ledger', 'Ledger'],
    ['vo', 'Lời bình']]) {
    if (s[k] != null && s[k] !== '') rows.push([label, String(s[k])]);
  }
  rows.push(['Chi phí', s.cost != null ? String(s.cost) : (LOCAL.has(v.engine) ? '0 đ (local)' : '–')]);
  return rows;
}

// ------------------------------------------------------------------ view
export default async function mount(root, args, live, alive = () => true) {
  const f = args && typeof args[0] === 'object' && args[0] ? { ...parseVideoQuery(''), ...args[0] }
    : parseVideoQuery(String(location.hash).split('?')[1] || '');
  const qs = Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&');
  let rows = [];
  let projects = {};
  try {
    [rows, projects] = await Promise.all([api('videos' + (qs ? '?' + qs : '')).then((d) => d.videos),
      api('projects').then((d) => d.projects).catch(() => ({}))]);
  } catch (e) {
    if (alive()) root.append(h('p', { class: 'empty', text: `Không tải được danh sách video: ${e.message}` }));
    return {};
  }
  if (!alive()) return {};
  const chapters = (((projects[f.project] || {}).episodes || {})[f.episode] || {}).chapters || [];
  let by = store('videosGroup') || 'shot';
  if (by === 'chapter' && !chapters.length) by = 'shot';
  const sel = {};
  const ticked = new Set();
  let playing = null;

  const head = h('div', { class: 'dash-head' }, h('h1', { text: 'Video' + [f.episode, f.shot && f.shot.toUpperCase(), f.build]
    .filter(Boolean).map((x) => ` · ${x}`).join('') }), h('span', { class: 'count' }));
  const groupSel = h('select', { 'aria-label': 'Gom theo', onchange: () => { by = groupSel.value; store('videosGroup', by); paint(); } },
    h('option', { value: 'shot', text: 'shot' }), chapters.length ? h('option', { value: 'chapter', text: 'chương' }) : null,
    h('option', { value: 'none', text: '(không)' }));
  groupSel.value = by;
  const chips = h('div', { class: 'tagbar' });
  const cmpBtn = h('button', { type: 'button', text: '⇄ So sánh 2 bản', onclick: () => showCompare() });
  const table = h('div', { class: 'vtable' });
  const player = h('section', { class: 'vplayer', hidden: true });
  root.append(h('section', { class: 'videos' }, head,
    h('div', { class: 'gtools' }, h('label', {}, 'Gom theo ', groupSel), cmpBtn,
      f.build ? h('a', { class: 'btn', href: `#/timeline/${encodeURIComponent(f.build)}`, text: 'Dòng thời gian' }) : null,
      f.build ? h('a', { class: 'btn', href: `#/files/${encodeURIComponent(f.build)}`, text: 'Tệp ⤓' }) : null),
    chips, player, table));

  function paintChips() {
    const counts = {};
    for (const v of rows) for (const [k, vals] of Object.entries(videoTags(v))) for (const x of vals) {
      counts[k] = counts[k] || new Map();
      counts[k].set(x, (counts[k].get(x) || 0) + 1);
    }
    chips.replaceChildren(...FILTER_KEYS.filter(([k]) => counts[k] && counts[k].size > 1).map(([k, label]) =>
      h('div', { class: 'tg' }, h('span', { class: 'tgl', text: label }), [...counts[k].entries()].sort().map(([x, n]) => {
        const on = sel[k] && sel[k].has(x);
        return h('button', { type: 'button', class: 'tag' + (on ? ' on' : ''), 'aria-pressed': on ? 'true' : 'false',
          onclick: () => { sel[k] = sel[k] || new Set(); if (on) sel[k].delete(x); else sel[k].add(x); paint(); } },
        k === 'kind' ? (KIND_VI[x] || x) : k === 'shot' ? x.toUpperCase() : x, h('small', { text: String(n) }));
      }))));
  }

  function statusCell(v) {
    const m = v.mark && v.mark.status;
    const st = m || v.status || 'done';
    return h('span', { class: `chip v-${st}`, title: (v.mark && v.mark.note) || '' },
      st === 'rendering' && v.progress != null ? `${Math.round(v.progress * 100)}%` : (STATUS_VI[st] || st));
  }

  function row(v) {
    const cb = h('input', { type: 'checkbox', 'aria-label': 'So sánh', checked: ticked.has(v.video),
      onchange: () => { if (cb.checked) ticked.add(v.video); else ticked.delete(v.video); if (ticked.size > 2) { ticked.delete([...ticked][0]); paint(); } paintTools(); } });
    return h('tr', { class: playing === v ? 'on' : '' },
      h('td', {}, cb),
      h('td', { class: 'vposter' }, h('button', { type: 'button', class: 'plain', 'aria-label': `Phát ${v.label}`, onclick: () => play(v) },
        v.poster ? h('img', { src: mediaUrl(v.poster), alt: '', loading: 'lazy' }) : h('span', { class: 'ph', text: '▶' }))),
      h('td', { class: 'mono', text: v.shot ? v.shot.toUpperCase() : '–' }),
      h('td', {}, h('div', { text: v.label, title: v.build_title ? `${v.build_title} · ${v.build}` : v.build }),
        h('div', { class: 'small muted', text: [KIND_VI[v.video_kind] || v.video_kind, v.asset, v.legacy ? 'cũ' : null].filter(Boolean).join(' · ') })),
      h('td', { class: 'mono', text: v.engine || '–' }),
      h('td', { class: 'mono', text: v.version != null ? `v${String(v.version).padStart(2, '0')}` : '–' }),
      h('td', { class: 'mono', text: v.duration ? fmtDur(v.duration) : '–' }),
      h('td', { class: 'mono', text: v.width && v.height ? `${v.width}×${v.height}` : '–' }),
      h('td', { class: 'mono', text: v.fps ? `${Math.round(v.fps * 100) / 100}` : '–' }),
      h('td', {}, statusCell(v)),
      h('td', { class: 'small muted', text: ago(v.t) }),
      h('td', { class: 'acts' }, h('button', { type: 'button', text: '▶', title: 'Phát', onclick: () => play(v) }), dlLink(v.video, '⤓')));
  }

  function paintTools() {
    cmpBtn.disabled = ticked.size !== 2;
    cmpBtn.textContent = `⇄ So sánh 2 bản (${ticked.size}/2)`;
  }

  function paint() {
    const shown = rows.filter((v) => matchesFilters(v, sel));
    head.querySelector('.count').textContent = `${shown.length}/${rows.length} video`;
    paintChips();
    paintTools();
    if (!rows.length) { table.replaceChildren(h('p', { class: 'empty', text: 'Chưa có video nào. comfy.py run --review, blender.py render --review, review.py publish-video, hoặc watcher (review.py up).' })); return; }
    table.replaceChildren(...groupVideos(shown, by, chapters).map(([, label, list]) => h('section', { class: 'vgroup' },
      by !== 'none' ? h('h2', {}, label, h('span', { class: 'count', text: String(list.length) })) : null,
      h('div', { class: 'vscroll' }, h('table', { class: 'vtab' },
        h('thead', {}, h('tr', {}, ['', 'Poster', 'Shot', 'Tên', 'Engine', 'Bản', 'Dài', 'Độ phân giải', 'fps', 'Trạng thái', 'Ngày', '']
          .map((x) => h('th', { text: x })))),
        h('tbody', {}, list.map(row)))))));
  }

  function srcPanel(v) {
    return h('dl', { class: 'kv vsrc' }, sourceRows(v).flatMap(([k, val]) => [h('dt', { text: k }), h('dd', { text: val })]),
      h('dt', { text: 'File' }), h('dd', {}, dlLink(v.video, '⤓ Bản gốc'), v.proxy ? dlLink(v.proxy, '⤓ Proxy 720p') : null));
  }

  function play(v) {
    playing = v;
    const vid = h('video', { src: mediaUrl(v.proxy || v.video), controls: true, autoplay: true, playsinline: true, preload: 'metadata' });
    player.replaceChildren(h('div', { class: 'lbtools' }, h('b', { text: v.label }),
      v.proxy ? h('span', { class: 'muted', text: 'đang phát proxy 720p' }) : null, h('span', { class: 'grow' }),
      h('button', { type: 'button', text: '✕', 'aria-label': 'Đóng', onclick: closePlayer })),
    h('div', { class: 'vpbody' }, vid, srcPanel(v)));
    player.hidden = false;
    player.scrollIntoView({ block: 'nearest' });
    paint();
  }

  function closePlayer() {
    for (const el of player.querySelectorAll('video')) { el.pause(); el.removeAttribute('src'); el.load(); }
    player.hidden = true;
    player.replaceChildren();
    playing = null;
    paint();
  }

  function showCompare() {
    const pair = rows.filter((v) => ticked.has(v.video)).slice(0, 2);
    if (pair.length !== 2) return;
    const vids = pair.map((v) => h('video', { src: mediaUrl(v.proxy || v.video), playsinline: true, preload: 'auto', muted: true }));
    const [A, B] = vids;
    const seek = h('input', { type: 'range', min: 0, max: 1000, value: 0, 'aria-label': 'Tua' });
    const rate = h('select', { 'aria-label': 'Tốc độ' }, ['0.25', '0.5', '1', '2'].map((r) => h('option', { value: r, text: `${r}×` })));
    rate.value = '1';
    const tc = h('span', { class: 'mono' });
    const playBtn = h('button', { type: 'button', text: '▶ Phát', onclick: () => (A.paused ? both('play') : both('pause')) });
    function both(what) {
      for (const el of vids) { const r = el[what](); if (r && r.catch) r.catch(() => {}); }
      playBtn.textContent = what === 'play' ? '⏸ Dừng' : '▶ Phát';
    }
    function dur() { return Math.min(A.duration || 0, B.duration || 0) || A.duration || 0; }
    seek.addEventListener('input', () => { const t = (seek.value / 1000) * dur(); A.currentTime = t; B.currentTime = t; });
    rate.addEventListener('change', () => { for (const el of vids) el.playbackRate = Number(rate.value); });
    function step(dir) { both('pause'); const t = Math.max(0, A.currentTime + dir / (pair[0].fps || 24)); A.currentTime = t; B.currentTime = t; }
    // keep B on A's frame: requestVideoFrameCallback when the browser has it, else timeupdate
    function sync() {
      if (!A.paused && Math.abs(B.currentTime - A.currentTime) > 1 / (pair[0].fps || 24)) B.currentTime = A.currentTime;
      if (dur()) seek.value = String(Math.round((A.currentTime / dur()) * 1000));
      tc.textContent = `${fmtDur(A.currentTime)} / ${fmtDur(dur())}`;
      if (A.requestVideoFrameCallback && !player.hidden) A.requestVideoFrameCallback(sync);
    }
    if (A.requestVideoFrameCallback) A.requestVideoFrameCallback(sync); else A.addEventListener('timeupdate', sync);
    A.addEventListener('ended', () => both('pause'));
    player.replaceChildren(h('div', { class: 'lbtools' }, h('b', { text: 'So sánh' }), playBtn,
      h('button', { type: 'button', text: '◀ khung', onclick: () => step(-1) }), h('button', { type: 'button', text: 'khung ▶', onclick: () => step(1) }),
      rate, tc, h('span', { class: 'grow' }), h('button', { type: 'button', text: '✕', 'aria-label': 'Đóng', onclick: closePlayer })),
    seek,
    h('div', { class: 'vcmp' }, pair.map((v, i) => h('figure', {}, vids[i],
      h('figcaption', {}, h('b', { text: v.label }), h('span', { class: 'muted', text: ` ${v.engine || ''} ${v.version != null ? 'v' + v.version : ''}` }),
        srcPanel(v))))));
    player.hidden = false;
    player.scrollIntoView({ block: 'nearest' });
  }

  paint();
  let pending = null;
  async function reload() {
    pending = null;
    try { const d = await api('videos' + (qs ? '?' + qs : '')); if (alive()) { rows = d.videos; paint(); } } catch (e) { /* keep */ }
  }
  const off = live.on('*', (msg, name) => {
    if (!['video', 'render', 'mark'].includes(name) || pending) return;
    pending = setTimeout(reload, 1500);
  });
  return { destroy() { off(); clearTimeout(pending); for (const el of player.querySelectorAll('video')) { el.pause(); el.removeAttribute('src'); } } };
}
