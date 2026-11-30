#!/usr/bin/env node
// Test helper (tests/test_compose_keys.py): render frames of a page that carries the COMPOSE kit in headless Chromium
// (Playwright, already installed; nothing is downloaded) and write them as PNG files. The page sets window.READY (a
// promise) and window.renderAt(t, opts); opts.sharp draws with aperture 0 (no focus blur).
//   node tests/js/compose_shoot.cjs --page page.html --out DIR --times 0,0.5,1 [--tag fwd] [--sharp]
// Writes DIR/<tag>_<index in --times>.png and prints one JSON line { written, errors }.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

(async () => {
  const a = { tag: 'f', sharp: false };
  const v = process.argv.slice(2);
  for (let i = 0; i < v.length; i++) {
    if (v[i] === '--page') a.page = v[++i];
    else if (v[i] === '--out') a.out = v[++i];
    else if (v[i] === '--times') a.times = v[++i].split(',').map(Number);
    else if (v[i] === '--tag') a.tag = v[++i];
    else if (v[i] === '--sharp') a.sharp = true;
    else { console.error(`compose_shoot: unknown argument ${v[i]}`); process.exit(2); }
  }
  let chromium;
  try { ({ chromium } = require('playwright')); } catch (e) { console.error('compose_shoot: playwright is not installed'); process.exit(3); }
  fs.mkdirSync(a.out, { recursive: true });
  const launch = { args: ['--allow-file-access-from-files', '--disable-background-timer-throttling'] };
  if (process.env.FILM_CHROMIUM) launch.executablePath = process.env.FILM_CHROMIUM;
  const browser = await chromium.launch(launch);
  const errors = [];
  try {
    const page = await browser.newPage({ viewport: { width: 960, height: 540 } });
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
    await page.goto(pathToFileURL(path.resolve(a.page)).href);
    const ready = await page.evaluate(() => window.READY.then(() => 'ok', (e) => String(e)));
    if (ready !== 'ok') { console.error('compose_shoot: READY failed: ' + ready); process.exit(1); }
    for (const [i, t] of a.times.entries()) {
      const url = await page.evaluate(([t, sharp]) => { window.renderAt(t, { sharp }); return document.getElementById('c').toDataURL('image/png'); }, [t, a.sharp]);
      fs.writeFileSync(path.join(a.out, `${a.tag}_${i}.png`), Buffer.from(url.split(',')[1], 'base64'));
    }
    const warnings = await page.evaluate(() => COMPOSE.report());
    console.log(JSON.stringify({ written: a.times.length, errors, warnings }));
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error('compose_shoot: ' + (e && e.stack || e)); process.exit(1); });
