// Project tree (#80): #/p (project cards) -> #/p/<project> (episodes, Dùng chung, Lưu trữ) -> #/p/<project>/<episode>
// (section tiles + the asset x step grid of #81) -> #/p/<project>/<episode>/<section> (the node's builds as cards, tag
// chips limited to the node) -> .../<item> (asset page, the Video table of a shot, or the item's builds). Breadcrumb,
// a collapsible tree sidebar with counts and status dots, live updates (SSE, refetch at most every 2 s).
// Data: /api/tree (server.py tree_of) and /api/builds (each build carries `place`). Only the pure functions below run
// at import time (tests/test_review_tree.py imports them under node).
import { h, api, ago, mediaUrl } from './lib.js';
import { loadTags, tagChip, groupLabel, groupColor, matches, facets, parseState, stateQuery, own,
         emptySel } from './tags.js';
import { buildCard, fillCard, tickCard, ACTIVE } from './cards.js';

export const ARCHIVE = '_luu-tru';                 // #/p/<project>/_luu-tru: the project's archived builds
const ASSET_SECTIONS = new Set(['sinh-vat', 'boi-canh']);
const SHARED = '_chung';
const NO_PROJECT = '_khac';

// ------------------------------------------------------------------ pure functions
export function placeFromArgs(args) {
  const [project = null, episode = null, section = null, item = null] = args || [];
  return { project, episode, section, item };
}

export function nodeHref(place) {
  const parts = ['p', place.project, place.episode, place.section, place.item].filter((x) => x != null && x !== '');
  return '#/' + parts.map((x, i) => (i ? encodeURIComponent(x) : x)).join('/');
}

function episodesOf(project) {
  return [...((project && project.episodes) || []), ...(project && project.shared ? [project.shared] : [])];
}

// The deepest node of the tree the place names (project, episode, section or item), else null.
export function findNode(tree, place) {
  const p = ((tree && tree.projects) || []).find((x) => x.id === place.project);
  if (!p || !place.episode) return p || null;
  const e = episodesOf(p).find((x) => x.id === place.episode);
  if (!e || !place.section) return e || null;
  const s = (e.sections || []).find((x) => x.id === place.section);
  if (!s || !place.item) return s || null;
  return (s.items || []).find((x) => x.id === place.item) || null;
}

const SECTION_VI = { 'sinh-vat': 'Sinh vật', 'boi-canh': 'Bối cảnh', concept: 'Concept / 2D', shot: 'Shot',
  video: 'Video', 'am-thanh': 'Âm thanh', khac: 'Khác' };

// Breadcrumb [{label, href}] from 'Dự án' down to the place.
export function crumbs(tree, place) {
  const out = [{ label: 'Dự án', href: '#/p' }];
  if (!place.project) return out;
  const p = findNode(tree, { project: place.project });
  out.push({ label: (p && p.label) || place.project, href: nodeHref({ project: place.project }) });
  if (!place.episode) return out;
  if (place.episode === ARCHIVE) {
    out.push({ label: 'Lưu trữ', href: nodeHref({ project: place.project, episode: ARCHIVE }) });
    return out;
  }
  const e = findNode(tree, { project: place.project, episode: place.episode });
  out.push({ label: (e && e.label) || (place.episode === SHARED ? 'Dùng chung' : place.episode),
             href: nodeHref({ project: place.project, episode: place.episode }) });
  if (!place.section) return out;
  const s = findNode(tree, { ...place, item: null });
  out.push({ label: (s && s.label) || SECTION_VI[place.section] || place.section, href: nodeHref({ ...place, item: null }) });
  if (!place.item) return out;
  const it = findNode(tree, place);
  out.push({ label: (it && it.label) || place.item, href: nodeHref(place) });
  return out;
}

// The builds under a place (prefix match on build.place). archived: the archive node (archived builds only);
// otherwise archived builds are left out.
export function scopeBuilds(builds, place, { archived = false } = {}) {
  return (builds || []).filter((b) => {
    const pl = b.place || {};
    if (archived !== Boolean(b.archived)) return false;
    if (place.project && pl.project !== place.project) return false;
    if (place.episode && place.episode !== ARCHIVE && pl.episode !== place.episode) return false;
    if (place.section && pl.section !== place.section) return false;
    if (place.item && pl.item !== place.item) return false;
    return true;
  });
}

export function nodeCounts(builds) {
  const c = { builds: 0, active: 0, failed: 0, done: 0 };
  for (const b of builds || []) {
    c.builds += 1;
    if (ACTIVE.has(b.status)) c.active += 1;
    if (b.status === 'failed') c.failed += 1;
    if (b.status === 'done') c.done += 1;
  }
  return c;
}

function dotClass(c) {
  if (!c) return 'dot';
  if (c.active) return 'dot d-active';
  if (c.failed) return 'dot d-failed';
  return c.builds ? 'dot d-done' : 'dot';
}

function countText(c) {
  if (!c) return '';
  const parts = [`${c.builds} build`];
  if (c.active) parts.push(`${c.active} đang chạy`);
  if (c.failed) parts.push(`${c.failed} lỗi`);
  if (c.videos) parts.push(`${c.videos} video`);
  return parts.join(' · ');
}

// ------------------------------------------------------------------ view
export default async function mount(root, args, live, alive = () => true) {
  const place = placeFromArgs(args);
  const query = String(location.hash).split('?')[1] || '';
  let tree = { projects: [], sections: [] };
  let builds = [];
  try {
    [tree, builds] = await Promise.all([api('tree'), api('builds').then((d) => d.builds), loadTags()]);
  } catch (e) {
    if (alive()) root.append(h('p', { class: 'empty', text: `Không tải được cây dự án: ${e.message}` }));
    return {};
  }
  if (!alive()) return {};
  let sub = null;                                  // an embedded view (asset page, Video table)
  const nav = h('nav', { class: 'crumbs', 'aria-label': 'Đường dẫn' });
  const side = h('aside', { class: 'ptree', 'aria-label': 'Cây dự án' });
  const main = h('div', { class: 'pmain' });
  root.append(h('section', { class: 'proj' + (place.project ? ' with-side' : '') }, nav,
    h('div', { class: 'pbody' }, place.project ? side : null, main)));

  function paintCrumbs() {
    const cs = crumbs(tree, place);
    nav.replaceChildren(...cs.flatMap((c, i) => [i ? h('span', { class: 'sep', text: '›' }) : null,
      i === cs.length - 1 ? h('b', { text: c.label }) : h('a', { href: c.href, text: c.label })]));
  }

  function paintSide() {
    if (!place.project) return;
    const p = findNode(tree, { project: place.project });
    if (!p) { side.replaceChildren(h('p', { class: 'muted', text: 'Không có dự án này.' })); return; }
    const link = (pl, label, c) => h('a', { href: nodeHref(pl), class: nodeHref(pl) === nodeHref(place) ? 'on' : '' },
      h('i', { class: dotClass(c) }), h('span', { text: label }), c ? h('small', { text: String(c.builds) }) : null);
    side.replaceChildren(link({ project: p.id }, p.label, p.counts),
      ...episodesOf(p).map((e) => h('details', { open: e.id === place.episode || null },
        h('summary', {}, link({ project: p.id, episode: e.id }, e.label, e.counts)),
        ...(e.sections || []).map((s) => h('div', { class: 'tsec' },
          link({ project: p.id, episode: e.id, section: s.id }, s.label, s.counts),
          s.id === place.section && e.id === place.episode ? h('div', { class: 'titems' },
            (s.items || []).slice(0, 60).map((it) => link({ project: p.id, episode: e.id, section: s.id, item: it.id },
              it.label, it.counts))) : null)))),
      link({ project: p.id, episode: ARCHIVE }, `Lưu trữ (${p.archive ? p.archive.count : 0})`, null));
  }

  // --- pages
  function projectsPage() {
    const ps = tree.projects || [];
    if (!ps.length) return [h('p', { class: 'empty', text: 'Chưa có build nào. Chạy review.py up rồi một bản dựng có --review.' })];
    return [h('h1', { text: 'Dự án' }), h('div', { class: 'tiles' }, ps.map((p) => {
      const eps = (p.episodes || []).length;
      return h('a', { class: 'ptile' + (p.id === NO_PROJECT ? ' other' : ''), href: nodeHref({ project: p.id }) },
        p.cover ? h('img', { src: mediaUrl(p.cover), alt: '', loading: 'lazy' }) : h('div', { class: 'ph', text: p.label.slice(0, 2) }),
        h('div', { class: 'pt-body' }, h('h3', {}, h('i', { class: dotClass(p.counts) }), p.label),
          h('div', { class: 'muted', text: [eps ? `${eps} tập` : null, countText(p.counts)].filter(Boolean).join(' · ') }),
          h('div', { class: 'small muted', text: `cập nhật ${ago(p.updated)}` + (p.archive.count ? ` · lưu trữ ${p.archive.count}` : '') })));
    }))];
  }

  function projectPage(p) {
    const tiles = episodesOf(p).map((e) => h('a', { class: 'etile', href: nodeHref({ project: p.id, episode: e.id }) },
      h('h3', {}, h('i', { class: dotClass(e.counts) }), e.label),
      h('div', { class: 'muted', text: countText(e.counts) }),
      h('div', { class: 'small muted', text: (e.sections || []).map((s) => `${s.label} ${s.counts.builds}`).join(' · ') })));
    tiles.push(h('a', { class: 'etile arch', href: nodeHref({ project: p.id, episode: ARCHIVE }) },
      h('h3', { text: 'Lưu trữ' }), h('div', { class: 'muted', text: `${p.archive.count} build (review.py archive)` })));
    return [h('h1', { text: p.label }), h('div', { class: 'tiles' }, tiles)];
  }

  async function episodePage(p, e) {
    const out = [h('h1', { text: `${p.label} · ${e.label}` }), h('div', { class: 'tiles' }, (e.sections || []).map((s) =>
      h('a', { class: 'stile', href: nodeHref({ project: p.id, episode: e.id, section: s.id }) },
        h('h3', {}, h('i', { class: dotClass(s.counts) }), s.label), h('div', { class: 'muted', text: countText(s.counts) }),
        h('div', { class: 'small muted', text: (s.items || []).slice(0, 6).map((x) => x.label).join(' · ') }))))];
    const box = h('div', { class: 'agrid-box' });
    out.push(box);
    try {
      const mod = await import('./asset.js');
      const grid = await api(`assets?project=${encodeURIComponent(p.id)}` + (e.id === SHARED ? '' : `&episode=${encodeURIComponent(e.id)}`));
      if (alive() && grid.assets.length) box.replaceChildren(h('h2', { text: 'Tài sản × bước' }), mod.assetGrid(grid, p.id));
    } catch (err) { console.error(err); }
    return out;
  }

  // the node's builds as cards, tag chips limited to the node (state in the hash query, as on the board)
  function cardsPage(list, title) {
    const state = parseState(query);
    const tagbar = h('div', { class: 'tagbar' });
    const grid = h('div', { class: 'grid' });
    const head = h('div', { class: 'dash-head' }, h('h1', { text: title }), h('span', { class: 'count' }));
    const cards = new Map();
    function apply() {
      const q = stateQuery(state);
      history.replaceState(null, '', nodeHref(place) + (q ? '?' + q : ''));      // shareable, no re-render
      paint();
    }
    function toggle(g, v) {
      const s = own(state.sel, g) || (state.sel[g] = new Set());
      if (s.has(v)) s.delete(v); else s.add(v);
      if (!s.size) delete state.sel[g];
      apply();
    }
    function paint() {
      const shown = list.filter((b) => matches(b, state.sel));
      tagbar.replaceChildren(...facets(list).map(([g, vals]) => h('div', { class: 'tg', style: `--c:${groupColor(g)}` },
        h('span', { class: 'tgl', text: groupLabel(g) }),
        vals.map(([v, n]) => tagChip(g, v, { button: true, on: (own(state.sel, g) || new Set()).has(v), count: n,
                                             onclick: () => toggle(g, v) })))),
        Object.keys(state.sel).length ? h('button', { class: 'clear', type: 'button', text: '✕ Bỏ lọc chip',
          onclick: () => { state.sel = emptySel(); apply(); } }) : null);
      grid.replaceChildren(...shown.map((b) => { let c = cards.get(b.id); if (!c) { c = buildCard(b); cards.set(b.id, c); } else fillCard(c, b); return c; }));
      head.querySelector('.count').textContent = `${shown.length}/${list.length} build`;
    }
    paint();
    const timer = setInterval(() => { for (const b of list) if (ACTIVE.has(b.status) && cards.get(b.id)) tickCard(cards.get(b.id), b); }, 1000);
    cleanup.push(() => clearInterval(timer));
    return [head, tagbar, list.length ? grid : h('p', { class: 'empty', text: 'Chưa có build nào ở đây.' })];
  }

  // A paint superseded while it awaited (an SSE refresh 2 s later) gives up: the view it mounted is destroyed, never
  // left running with its live handler (overlapping paints leaked embedded videos.js/asset.js views).
  let paintGen = 0;
  async function embed(modName, fnArgs, gen) {
    const mod = await import(modName);
    const box = h('div', { class: 'embed' });
    const m = await mod.default(box, fnArgs, live, alive, { embedded: true });
    if (gen !== paintGen) { try { m && m.destroy && m.destroy(); } catch (e) { console.error(e); } return null; }
    sub = m;
    return [box];
  }

  const cleanup = [];
  async function paint() {
    const gen = ++paintGen;
    for (const f of cleanup.splice(0)) f();
    try { sub && sub.destroy && sub.destroy(); } catch (e) { console.error(e); }
    sub = null;
    paintCrumbs();
    paintSide();
    let kids;
    const p = place.project ? findNode(tree, { project: place.project }) : null;
    if (!place.project) kids = projectsPage();
    else if (!p) kids = [h('p', { class: 'empty', text: `Không có dự án "${place.project}".` })];
    else if (!place.episode) kids = projectPage(p);
    else if (place.episode === ARCHIVE) {
      kids = cardsPage(scopeBuilds(builds, { project: p.id }, { archived: true }), `Lưu trữ · ${p.label}`);
      kids.splice(1, 0, h('p', { class: 'muted', text: 'Build đã lưu trữ (ẩn khỏi bảng, file vẫn còn). Khôi phục: python tools/review/review.py unarchive <build>' }));
    } else if (!place.section) {
      const e = findNode(tree, place);
      kids = e ? await episodePage(p, e) : [h('p', { class: 'empty', text: 'Tập này chưa có build.' })];
      if (gen !== paintGen) return;
    } else if (place.section === 'video') {
      kids = await embed('./videos.js', [{ project: p.id, episode: place.episode === SHARED ? '' : place.episode,
                                           shot: place.item || '' }], gen);
    } else if (place.item && ASSET_SECTIONS.has(place.section)) {
      kids = await embed('./asset.js', [p.id, place.item], gen);
    } else {
      const list = scopeBuilds(builds, place);
      const node = findNode(tree, place);
      kids = cardsPage(list, (node && node.label) || place.item || place.section);
      if (place.section === 'shot' && place.item) {
        const vids = await embed('./videos.js', [{ project: p.id,
          episode: place.episode === SHARED ? '' : place.episode, shot: place.item }], gen);
        if (!vids) return;
        kids.push(h('h2', { text: 'Video của shot' }), ...vids);
      }
    }
    if (!kids || !alive() || gen !== paintGen) return;
    main.replaceChildren(...kids.filter(Boolean));
  }

  // --- live: refetch the tree and the builds at most every 2 s
  let pending = null;
  let last = 0;
  async function refresh() {
    pending = null;
    last = Date.now();
    try {
      const [t, d] = await Promise.all([api('tree'), api('builds')]);
      if (!alive()) return;
      tree = t;
      builds = d.builds;
      if (sub) { paintCrumbs(); paintSide(); } else await paint();
    } catch (e) { console.error(e); }
  }
  const off = live.on('*', () => {
    if (pending) return;
    pending = setTimeout(refresh, Math.max(0, 2000 - (Date.now() - last)));
  });
  await paint();
  return { destroy() { off(); clearTimeout(pending); for (const f of cleanup.splice(0)) f(); try { sub && sub.destroy && sub.destroy(); } catch (e) { /* gone */ } } };
}
