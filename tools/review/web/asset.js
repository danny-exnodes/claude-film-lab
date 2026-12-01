// Asset page (#81): every build of one creature/location gathered on one page, with the pipeline stepper of
// tools/review/pipelines.json (creature-blender: research -> concept -> Qwen-Edit -> APPROVE concept -> white
// background -> Hunyuan3D mesh -> retopo -> script detail -> lookdev -> rig -> turntable -> APPROVE model; location-blender).
// Each step: status (none / running + % / done / approved / redo), latest image or a 3D tile, versions, time, a link to
// the build, gallery, model or video; the director's approval (review.py mark) as a "Duyệt" chip with the chosen file.
// The approved concept sits beside the newest turntable poster / mesh; the A/B of the model viewer is a deep link
// (#/model/<build>?step=<n>&ab=<n>). Also the episode grid (asset x step, colour = status): assetGrid().
// Routes: #/asset/<project>/<asset>, or embedded by tree.js at #/p/<project>/<episode>/<section>/<asset>.
// Only pure functions run at import time (tests/test_review_tree.py imports them under node).
import { h, api, ago, mediaUrl, dlLink, fmtDur } from './lib.js';

const STATUS_TEXT = { none: 'chưa', running: 'đang chạy', done: 'xong', approved: 'duyệt', redo: 'làm lại' };
const SECTION_OF = { 'creature-blender': 'sinh-vat', 'location-blender': 'boi-canh' };

// ------------------------------------------------------------------ pure functions
// One tile per step of the pipeline, in pipeline order, filled from the API's steps (missing step = none).
export function stepperModel(pipe, steps) {
  const by = new Map((steps || []).map((s) => [s.id, s]));
  return ((pipe && pipe.steps) || []).map((d) => {
    const s = by.get(d.id) || {};
    const status = STATUS_TEXT[s.status] ? s.status : 'none';
    return { id: d.id, label: d.label, gate: Boolean(d.gate), status, versions: s.versions || 0,
             pct: status === 'running' && s.progress != null ? Math.round(100 * s.progress) : null,
             thumb: s.thumb || (s.mark && s.mark.file) || null, glb: s.glb || null, link: s.link || null, t: s.t || null,
             items: s.items || [], mark: s.mark || null };
  });
}

export function cellClass(status) {
  return STATUS_TEXT[status] ? `c-${status}` : 'c-none';
}

// The pipelines used by the grid's assets, in first-use order: [{id, label, steps}].
export function gridColumns(pipelines, assets) {
  const seen = [];
  for (const a of assets || []) if (a.pipeline && !seen.includes(a.pipeline)) seen.push(a.pipeline);
  const all = (pipelines && pipelines.pipelines) || {};
  return seen.filter((id) => all[id]).map((id) => ({ id, label: all[id].label, steps: all[id].steps }));
}

export function assetHref(project, asset, pipeline) {
  return `#/p/${encodeURIComponent(project)}/_chung/${SECTION_OF[pipeline] || 'sinh-vat'}/${encodeURIComponent(asset)}`;
}

// The A/B deep link of the model viewer (review-models #78): the newest model step against the newest mesh step of
// the same build, when both exist.
export function abLink(steps) {
  const items = (steps || []).flatMap((s) => (s.items || []).filter((x) => x.glb && x.n).map((x) => ({ ...x, step: s.id })));
  if (items.length < 2) return null;
  items.sort((a, b) => a.t - b.t);
  const last = items[items.length - 1];
  const mesh = [...items].reverse().find((x) => x.step === 'mesh' && x.build === last.build && x.n !== last.n) ||
    [...items].reverse().find((x) => x.build === last.build && x.n !== last.n);
  return mesh ? `#/model/${encodeURIComponent(last.build)}?step=${last.n}&ab=${mesh.n}` : null;
}

// ------------------------------------------------------------------ DOM
function tileImg(rel, glb) {
  if (rel) return h('img', { src: mediaUrl(rel), alt: '', loading: 'lazy' });
  return h('div', { class: 'ph', text: glb ? '3D' : '–' });
}

export function assetGrid(data, project) {
  const cols = gridColumns(data.pipelines, data.assets);
  return h('div', { class: 'agrids' }, cols.map((col) => h('div', { class: 'agrid-wrap' },
    h('h3', { text: col.label }),
    h('div', { class: 'agrid-scroll' }, h('table', { class: 'agrid' },
      h('thead', {}, h('tr', {}, h('th', { text: 'Tài sản' }), col.steps.map((s) => h('th', { title: s.label, class: s.gate ? 'gate' : '',
        text: s.label.replace(/\s*\(.*\)$/, '') })))),
      h('tbody', {}, data.assets.filter((a) => a.pipeline === col.id).map((a) => h('tr', {},
        h('th', {}, h('a', { href: assetHref(project, a.id, a.pipeline), text: a.label })),
        col.steps.map((s) => {
          const c = a.cells[s.id] || { status: 'none' };
          return h('td', { class: cellClass(c.status), title: `${s.label}: ${STATUS_TEXT[c.status] || c.status}` +
            (c.versions ? ` · ${c.versions} bản` : '') + (c.t ? ` · ${ago(c.t)}` : '') },
          c.status === 'running' && c.progress != null ? `${Math.round(c.progress * 100)}%` :
            c.status === 'approved' ? '✓' : c.status === 'redo' ? '↺' : c.versions ? String(c.versions) : '');
        })))))))));
}

export default async function mount(root, [project, asset], live, alive = () => true) {
  if (!project || !asset) { root.append(h('p', { class: 'empty', text: 'Thiếu dự án hoặc tài sản.' })); return {}; }
  const url = `assets/${encodeURIComponent(project)}/${encodeURIComponent(asset)}`;
  let data;
  try { data = await api(url); } catch (e) {
    if (alive()) root.append(h('p', { class: 'empty', text: `Chưa có gì cho tài sản "${asset}" (${e.message}).` }));
    return {};
  }
  let pipes = { pipelines: {} };
  try { pipes = await api('pipelines'); } catch (e) { /* stepper from the page data only */ }
  if (!alive()) return {};
  const box = h('section', { class: 'asset' });
  root.append(box);

  function paint() {
    const a = data.asset;
    const pipe = pipes.pipelines[a.pipeline] || { steps: data.steps.filter((s) => !s.extra) };
    const model = stepperModel(pipe, data.steps);
    const extra = data.steps.filter((s) => s.extra);
    const ab = abLink(data.steps);
    const approvedConcept = data.approved.concept;
    const newest = [...data.steps].reverse().find((s) => ['turntable', 'lookdev', 'mesh', 'anh-sang', 'grade'].includes(s.id) && s.thumb);
    box.replaceChildren(
      h('header', { class: 'bp-head' }, h('h1', { text: a.label }),
        h('span', { class: 'pill', text: a.pipeline_label || a.pipeline }),
        h('span', { class: 'muted', text: a.project_label || a.project }),
        ...(a.episodes || []).map((e) => h('span', { class: 'pill', text: e }))),
      h('ol', { class: 'stepper' }, model.map((s) => h('li', { class: `step ${cellClass(s.status)}${s.gate ? ' gate' : ''}` },
        h(s.link ? 'a' : 'div', { class: 'sthumb', href: s.link || null }, tileImg(s.thumb, s.glb)),
        h('div', { class: 'sname', text: s.label }),
        h('div', { class: 'sstat' }, h('b', { text: STATUS_TEXT[s.status] }),
          s.pct != null ? h('span', { class: 'mono', text: ` ${s.pct}%` }) : null,
          s.versions ? h('span', { class: 'muted', text: ` · ${s.versions} bản` }) : null),
        s.t ? h('div', { class: 'small muted', text: ago(s.t) }) : null,
        s.gate && s.mark ? h('div', { class: 'gatechip', title: s.mark.note || '', text: s.mark.status === 'approved' ? 'Duyệt ✓' : 'Làm lại' }) : null)))),
      h('section', { class: 'compare2' }, h('h2', { text: 'Concept đã duyệt ↔ bản mới nhất' }),
        h('div', { class: 'pair' },
          h('figure', {}, approvedConcept ? h('img', { src: mediaUrl(approvedConcept), alt: 'concept đã duyệt' })
            : h('div', { class: 'ph', text: 'chưa duyệt concept (review.py mark)' }), h('figcaption', { text: 'Concept đã duyệt' })),
          h('figure', {}, newest ? h('img', { src: mediaUrl(newest.thumb), alt: newest.label }) : h('div', { class: 'ph', text: 'chưa có model' }),
            h('figcaption', { text: newest ? `${newest.label} · ${ago(newest.t)}` : '' }))),
        h('div', { class: 'row' }, ab ? h('a', { class: 'btn', href: ab, text: '⇄ So sánh A/B trong trình xem model' }) : null,
          data.approved.model ? dlLink(data.approved.model, '⤓ Model đã duyệt') : null)),
      h('section', { class: 'strips' }, h('h2', { text: 'Các bản theo bước' }),
        ...[...data.steps.filter((s) => s.items && s.items.length)].map((s) => h('div', { class: 'strip' },
          h('h3', {}, s.label, h('span', { class: 'muted', text: ` · ${s.items.length}` })),
          h('div', { class: 'sitems' }, [...s.items].reverse().slice(0, 24).map((x) => h('figure', { class: 'sitem' },
            h('a', { href: x.glb ? `#/model/${encodeURIComponent(x.build)}` : x.video ? `#/videos?build=${encodeURIComponent(x.build)}`
              : `#/images/${encodeURIComponent(x.build)}` }, tileImg(x.image, x.glb)),
            h('figcaption', {}, h('span', { text: x.label, title: x.label }),
              (x.original || x.glb || x.video || x.image) ? dlLink(x.original || x.glb || x.video || x.image, '⤓') : null))))))),
      extra.length ? h('p', { class: 'muted small', text: `Bước ngoài quy trình: ${extra.map((s) => s.label).join(', ')}` }) : null,
      data.videos.length ? h('section', {}, h('h2', { text: `Video dùng tài sản (${data.videos.length})` }),
        h('ul', { class: 'vlist' }, data.videos.map((v) => h('li', {},
          v.poster ? h('img', { src: mediaUrl(v.poster), alt: '', loading: 'lazy' }) : null,
          h('a', { href: `#/videos?build=${encodeURIComponent(v.build)}`, text: v.label }),
          h('span', { class: 'muted', text: [v.video_kind, v.shot, v.version != null ? `v${v.version}` : null,
            v.duration ? fmtDur(v.duration) : null].filter(Boolean).join(' · ') }), dlLink(v.video, '⤓'))))) : null,
      h('section', {}, h('h2', { text: `Build (${data.builds.length})` }), h('ul', { class: 'blist' }, data.builds.map((b) => h('li', {},
        h('a', { href: `#/build/${encodeURIComponent(b.id)}`, text: b.name || b.title }), h('span', { class: 'muted', text: ` ${b.id} · ${ago(b.updated)}` }),
        h('a', { href: `#/files/${encodeURIComponent(b.id)}`, text: ' · tệp ⤓' })))));
  }
  paint();

  let pending = null;
  const ids = () => new Set(data.builds.map((b) => b.id));
  const off = live.on('*', (msg, name) => {
    const bid = msg.build && msg.build.id;
    if (!bid || pending) return;
    if (!ids().has(bid) && name !== 'mark' && name !== 'build') return;
    pending = setTimeout(async () => {
      pending = null;
      try { const d = await api(url); if (alive()) { data = d; paint(); } } catch (e) { /* keep the page */ }
    }, 2000);
  });
  return { destroy() { off(); clearTimeout(pending); } };
}
