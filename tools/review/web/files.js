// Files of a build (#106): #/files/<id> lists every media file under <media>/<id>/ (GET /api/builds/<id>/files) with
// its type, size and a download link (?dl=1: saved, not played), plus "Tải cả build (zip)" (GET
// /api/builds/<id>/zip: streamed, stored, at most REVIEW_ZIP_MAX_MB). No three.js.
import { h, api, ago, mediaUrl, dlLink, fmtBytes } from './lib.js';

const TYPE_VI = { image: 'ảnh', video: 'video', model: 'model 3D', audio: 'âm thanh', data: 'dữ liệu' };

export default async function mount(root, [id], live, alive = () => true) {
  if (!id) { location.hash = '#/p'; return {}; }
  let data, build;
  try {
    [data, build] = await Promise.all([api(`builds/${encodeURIComponent(id)}/files`), api(`builds/${encodeURIComponent(id)}`)]);
  } catch (e) {
    if (alive()) root.append(h('p', { class: 'empty', text: `Không có build "${id}".` }));
    return {};
  }
  if (!alive()) return {};
  const b = build.build;
  const tooBig = data.total > data.zip_max;
  const zip = tooBig ? h('span', { class: 'muted', text: `Build ${fmtBytes(data.total)} > giới hạn zip ${fmtBytes(data.zip_max)}: tải từng file.` })
    : h('a', { class: 'btn', href: `/api/builds/${encodeURIComponent(id)}/zip`, download: `${id}.zip`,
      text: `⤓ Tải cả build (zip, ${fmtBytes(data.total)})` });
  root.append(h('section', { class: 'files' },
    h('div', { class: 'bp-head' }, h('a', { href: '#/p', text: '← Dự án' }), h('h1', { text: b.name || b.title }),
      h('span', { class: 'muted mono', text: id }), h('span', { class: 'grow' }), zip),
    data.files.length ? h('div', { class: 'vscroll' }, h('table', { class: 'vtab ftab' },
      h('thead', {}, h('tr', {}, ['', 'Tệp', 'Loại', 'Cỡ', 'Sửa lúc', ''].map((x) => h('th', { text: x })))),
      h('tbody', {}, data.files.map((f) => h('tr', {},
        h('td', { class: 'fthumb' }, f.type === 'image' ? h('img', { src: mediaUrl(f.path), alt: '', loading: 'lazy' }) : h('span', { class: 'ph', text: TYPE_VI[f.type] || f.type })),
        h('td', {}, h('a', { href: mediaUrl(f.path), target: '_blank', rel: 'noopener', text: f.path.slice(id.length + 1) })),
        h('td', { text: TYPE_VI[f.type] || f.type }),
        h('td', { class: 'mono', text: fmtBytes(f.size) }),
        h('td', { class: 'small muted', text: ago(f.t) }),
        h('td', {}, dlLink(f.path, '⤓ Tải')))))))
      : h('p', { class: 'empty', text: 'Build này chưa có file media.' })));
  return {};
}
