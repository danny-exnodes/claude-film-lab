// Film Lab Review: router + dashboard. Views with three.js load on demand (blueprint.js, viewer.js, timeline.js);
// the image gallery (gallery.js), the project tree (tree.js), asset pages (asset.js), the Video section (videos.js)
// and the files page (files.js) need no three.js. A visit without a hash opens the project tree (#/p); #/ stays the
// flat board. The query of a hash (#/model/<id>?step=3&ab=1) is passed to every view untouched (location.hash).
import { h, api, Live, mergeBuilds } from './lib.js';
import { makeRouter, parseRoute } from './route.js';
import { systemPanels } from './sys.js';
import { loadTags, tagChip, groupLabel, groupColor, matches, facets, groupBuilds, parseState,
         stateQuery, own, tagValues, emptySel } from './tags.js';
import { ACTIVE, buildCard, fillCard, tickCard } from './cards.js';

const view = document.getElementById('view');
const live = new Live(document.getElementById('live'));
const router = makeRouter(view, () => h('div', { class: 'route' }), (e, box) => {
  console.error(e);
  if (box) box.replaceChildren(h('p', { class: 'empty', text: `Không mở được trang: ${e.message}` }));
});

const ROUTES = {
  '': () => Promise.resolve({ default: dashboard }),
  build: () => import('./blueprint.js'),
  model: () => import('./viewer.js'),
  timeline: () => import('./timeline.js'),
  images: () => import('./gallery.js'),
  p: () => import('./tree.js'),
  asset: () => import('./asset.js'),
  videos: () => import('./videos.js'),
  files: () => import('./files.js'),
};

function route() {
  if (!location.hash || location.hash === '#') history.replaceState(null, '', '#/p');   // the project tree first
  const r = parseRoute(location.hash, Object.keys(ROUTES));
  const tab = ['asset', 'videos', 'files'].includes(r.key) ? 'p' : r.key;      // pages inside a project
  for (const a of document.querySelectorAll('.tabs a')) a.classList.toggle('on', a.dataset.route === tab);
  return router.go(ROUTES[r.key], r.args, live).then((v) => {
    if (v && r.error && view.firstElementChild) view.firstElementChild.prepend(h('p', { class: 'empty', text: r.error }));
    return v;
  });
}
window.addEventListener('hashchange', route);
route();

// ------------------------------------------------------------------ dashboard
const FILTERS = [['all', 'Tất cả'], ['active', 'Đang chạy'], ['done', 'Xong'], ['failed', 'Lỗi']];
const EMPTY = 'Chưa có build nào. Chạy một bản dựng có --review hoặc review.py publish-video.';

function dashboard(root, _args, live, alive = () => true) {
  // Filters live in the hash (#/?st=active&t=kind:model,episode:q01t03&g=episode&ar=1): a link shares them.
  // Archived builds (review.py archive) are hidden unless ar=1 (button "Lưu trữ (N)").
  const query = parseRoute(location.hash, Object.keys(ROUTES)).query;
  const state = parseState(query);
  let showArchived = /(?:^|&)ar=1(?:&|$)/.test(query);
  const cards = new Map();
  const builds = new Map();
  const count = h('span', { class: 'count' });
  const grid = h('div', { class: 'groups' });
  const empty = h('p', { class: 'empty', text: EMPTY });
  const filters = h('div', { class: 'filters', role: 'group', 'aria-label': 'Lọc theo trạng thái' },
    FILTERS.map(([k, label]) => h('button', {
      class: k === state.status ? 'on' : '', dataset: { f: k }, text: label,
      onclick: () => { state.status = k; for (const b of filters.children) b.classList.toggle('on', b.dataset.f === k); changed(); },
    })));
  const groupSel = h('select', { 'aria-label': 'Gom nhóm theo', onchange: () => { state.group = groupSel.value; changed(); } });
  const tagbar = h('div', { class: 'tagbar', role: 'group', 'aria-label': 'Lọc theo chip' });
  const archBtn = h('button', { type: 'button', class: 'arch-btn', onclick: () => { showArchived = !showArchived; changed(); } });
  const sys = systemPanels(live);
  root.append(h('section', { class: 'dash' }, sys.el,
    h('div', { class: 'dash-head' }, h('h1', { text: 'Bảng theo dõi' }), count, filters,
      h('label', { class: 'groupby' }, 'Gom theo ', groupSel), archBtn),
    tagbar, grid, empty));

  function changed() {
    const q = [stateQuery(state), showArchived ? 'ar=1' : ''].filter(Boolean).join('&');
    history.replaceState(null, '', '#/' + (q ? '?' + q : ''));      // shareable; no hashchange, no re-render
    paint();
  }

  function visibleStatus(b) {
    if (state.status === 'active') return ACTIVE.has(b.status);
    if (state.status === 'done') return b.status === 'done';
    if (state.status === 'failed') return b.status === 'failed';
    return true;
  }

  const card = buildCard;
  const fill = fillCard;
  const tick = tickCard;

  function toggle(g, v) {
    const s = own(state.sel, g) || (state.sel[g] = new Set());
    if (s.has(v)) s.delete(v); else s.add(v);
    if (!s.size) delete state.sel[g];
    changed();
  }

  function paintBar(list) {
    const kids = [];
    const groups = facets(list);
    for (const [g, vals] of groups) {
      const sel = own(state.sel, g) || new Set();
      kids.push(h('div', { class: 'tg', style: `--c:${groupColor(g)}` }, h('span', { class: 'tgl', text: groupLabel(g) }),
        vals.map(([v, n]) => tagChip(g, v, { button: true, on: sel.has(v), count: n, onclick: () => toggle(g, v) }))));
    }
    // a selected value that no build has (any more) stays visible, so it can be removed
    for (const [g, vals] of Object.entries(state.sel)) {
      for (const v of vals) {
        if (!list.some((b) => tagValues(b.tags, g).includes(v))) {
          kids.push(tagChip(g, v, { button: true, on: true, count: 0, onclick: () => toggle(g, v) }));
        }
      }
    }
    if (Object.keys(state.sel).length) {
      kids.push(h('button', { class: 'clear', type: 'button', text: '✕ Bỏ lọc chip', onclick: () => { state.sel = emptySel(); changed(); } }));
    }
    tagbar.replaceChildren(...kids);
    tagbar.hidden = !kids.length;
    const names = [...new Set(groups.map(([g]) => g).concat(state.group ? [state.group] : []))];
    groupSel.replaceChildren(h('option', { value: '', text: '(không)' }),
      ...names.map((g) => h('option', { value: g, text: groupLabel(g) })));
    groupSel.value = state.group;
  }

  function paint() {
    const all = [...builds.values()].sort((a, b) => b.updated - a.updated);
    const archived = all.filter((b) => b.archived).length;
    archBtn.textContent = showArchived ? `Ẩn lưu trữ (${archived})` : `Lưu trữ (${archived})`;
    archBtn.classList.toggle('on', showArchived);
    archBtn.hidden = !archived && !showArchived;
    const list = all.filter((b) => showArchived || !b.archived);
    const shown = list.filter((b) => visibleStatus(b) && matches(b, state.sel));
    const want = new Set(shown.map((b) => b.id));
    for (const [id, el] of cards) if (!want.has(id)) { el.remove(); cards.delete(id); }
    const cardOf = (b) => { let c = cards.get(b.id); if (!c) { c = card(b); cards.set(b.id, c); } return c; };
    const sections = state.group ? groupBuilds(shown, state.group) : [[undefined, shown]];
    grid.replaceChildren(...sections.map(([v, bs]) => {
      const g = h('div', { class: 'grid' }, bs.map(cardOf));
      if (v === undefined) return g;
      return h('section', { class: 'gsec' },
        h('h2', {}, v === null ? h('span', { class: 'muted', text: `Không có ${groupLabel(state.group).toLowerCase()}` })
          : tagChip(state.group, v), h('span', { class: 'count', text: String(bs.length) })), g);
    }));
    paintBar(list);
    const active = list.filter((b) => ACTIVE.has(b.status)).length;
    count.textContent = `${shown.length === list.length ? list.length : `${shown.length}/${list.length}`} build · ${active} đang chạy`;
    empty.textContent = list.length ? 'Không có build nào khớp bộ lọc.' : EMPTY;
    empty.hidden = shown.length > 0;
  }

  function update(msg) {
    const b = msg.build;
    if (!b) return;
    mergeBuilds(builds, [b]);
    if (builds.get(b.id) !== b) return;               // an older row than the one shown
    const el = cards.get(b.id);
    if (el) {
      fill(el, b);
      el.classList.add('flash');
      setTimeout(() => el.classList.remove('flash'), 700);
    }
    paint();
  }

  const off = live.on('*', update);
  const timer = setInterval(() => { for (const [id, el] of cards) { const b = builds.get(id); if (b && ACTIVE.has(b.status)) tick(el, b); } }, 1000);
  paint();
  // The snapshot may be older than SSE updates that arrived while it loaded: merge by `updated`, the newer row wins.
  Promise.all([api('builds'), loadTags()]).then(([d]) => {
    if (!alive()) return;
    mergeBuilds(builds, d.builds);
    for (const [id, b] of builds) { const el = cards.get(id); if (el) fill(el, b); }
    paint();
  })
    .catch((e) => { empty.textContent = `Không tải được danh sách: ${e.message}`; empty.hidden = false; });
  return { destroy() { off(); clearInterval(timer); sys.destroy(); } };
}
