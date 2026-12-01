// Build cards, shared by the board (app.js) and the project tree (tree.js): thumbnail, chips, progress, job line and
// the actions (blueprint, model, images, videos, files). No DOM work at import time (tests import it under node).
import { h, chip, bar, mediaUrl, fmtDur, ago, STATUS_VI, JOB_VI } from './lib.js';
import { tagChips } from './tags.js';

export const ACTIVE = new Set(['queued', 'building', 'rendering']);
const IMAGE_KINDS = new Set(['image', 'concept']);

// Where a card's thumbnail leads: the gallery for image builds, the blueprint for models, the Video page for a build
// that only holds videos, else the timeline.
export function mainLink(b) {
  const id = encodeURIComponent(b.id);
  if (IMAGE_KINDS.has(b.kind) && b.images) return `#/images/${id}`;
  if (b.last_glb) return `#/build/${id}`;
  if (b.images && !b.renders && b.images === b.steps) return `#/images/${id}`;
  if (b.steps) return `#/build/${id}`;
  if (b.videos && !b.renders) return `#/videos?build=${id}`;
  return `#/timeline/${id}`;
}

export function videoCount(b) { return (b.renders || 0) + (b.videos || 0); }

export function buildCard(b) {
  const el = h('article', { class: 'card' });
  el.dataset.id = b.id;
  fillCard(el, b);
  return el;
}

export function fillCard(el, b) {
  const name = b.name || b.title;
  const id = encodeURIComponent(b.id);
  const thumb = h('a', { class: 'thumb', href: mainLink(b), 'aria-label': name });
  if (b.thumb) thumb.append(h('img', { src: mediaUrl(b.thumb), alt: '', loading: 'lazy' }));
  else thumb.append(h('div', { class: 'ph', text: b.last_glb ? '3D · GLB' : (videoCount(b) ? 'VIDEO' : (b.images ? 'ẢNH' : 'FILM LAB')) }));
  thumb.append(chip(b.status));
  if (b.archived) thumb.append(h('span', { class: 'kind arch', text: 'lưu trữ' }));
  const steps = b.expected_steps ? `Bước ${b.steps}/${b.expected_steps}` : (b.steps ? `${b.steps} bước` : '');
  const job = b.job;
  const actions = h('nav', { class: 'actions' });
  if (b.last_glb || b.steps > (b.images || 0)) actions.append(h('a', { href: `#/build/${id}`, text: 'Bản vẽ dựng' }));
  if (b.last_glb) actions.append(h('a', { href: `#/model/${id}`, text: 'Xem model' }));
  if (b.images) actions.append(h('a', { href: `#/images/${id}`, text: `Ảnh (${b.images})` }));
  if (videoCount(b)) {
    actions.append(h('a', { href: b.videos ? `#/videos?build=${id}` : `#/timeline/${id}`, text: `Video (${videoCount(b)})` }));
  }
  if (b.steps || videoCount(b)) actions.append(h('a', { href: `#/files/${id}`, text: 'Tệp ⤓' }));
  const running = job && job.status === 'running';
  const detail = running ? (job.items ? ` · ảnh ${job.item || 0}/${job.items}` : '') +
    (job.steps ? ` · bước ${job.step || 0}/${job.steps}` : '') : '';
  el.className = `card st-${b.status}`;
  el.replaceChildren(thumb, h('div', { class: 'body' },
    h('h3', { text: name, title: b.title }),
    tagChips(b.tags),
    h('div', { class: 'meta', text: b.id }),
    bar(b.status, b.progress),
    h('div', { class: 'row' }, h('span', { class: 'cur', text: b.current || b.message || STATUS_VI[b.status] }),
      h('span', { class: 'mono', text: `${Math.round(100 * (b.progress || 0))}%` })),
    h('div', { class: 'row small' }, h('span', { text: steps || ago(b.updated) }),
      h('span', { class: 'mono elapsed', title: 'Thời gian chạy' })),
    job ? h('div', { class: `job ${job.status}`, text: `${job.label || job.tool} · ${JOB_VI[job.status] || job.status}` +
      (running && job.progress != null ? ` · ${Math.round(job.progress * 100)}%` : '') + detail +
      (job.gpu_s ? ` · ${fmtDur(job.gpu_s)} GPU` : '') + (job.message ? ` · ${job.message}` : '') }) : null,
    b.status === 'failed' && b.message ? h('div', { class: 'msg', text: b.message }) : null,
    actions));
  tickCard(el, b);
}

export function tickCard(el, b) {
  const e = el.querySelector('.elapsed');
  if (!e) return;
  const end = b.finished || (ACTIVE.has(b.status) ? Date.now() / 1000 : b.updated);
  e.textContent = '⏱ ' + fmtDur(end - b.started);
}
