const { launch } = require('./lib.cjs');
const fs = require('fs');
const path = require('path');
const OUT = path.resolve(__dirname);
(async () => {
  const { browser, page } = await launch(1440, 900);
  const logs = [];
  page.on('console', m => logs.push(`[${m.type()}] ${m.text()}`));
  page.on('pageerror', e => logs.push(`[pageerror] ${e.message}`));
  page.on('requestfailed', r => logs.push(`[reqfail] ${r.url()} ${r.failure() && r.failure().errorText}`));

  const lib = await (await fetch('http://127.0.0.1:8765/api/library')).json();
  const stitched = lib.items.find(it => it.kind === 'stitched');
  const imported = lib.items.find(it => it.kind === 'imported');
  console.log('items', lib.items.map(i => `${i.id}:${i.kind}`).join(', '));

  await page.goto(`http://127.0.0.1:8765/#/view/${stitched.id}`, { waitUntil: 'load' });
  await page.waitForSelector('.v-loading.hide', { timeout: 30000 }).catch(e => logs.push('loading never hid: ' + e.message));
  await page.waitForTimeout(1200);
  await page.screenshot({ path: path.join(OUT, '03_viewer_stitched.png') });
  const st0 = await page.evaluate(() => ({ yaw: PanoApp.viewer.yaw, pitch: PanoApp.viewer.pitch, fov: PanoApp.viewer.fov, texW: PanoApp.viewer.texW, texH: PanoApp.viewer.texH, lon0: PanoApp.viewer.lon0, crop: PanoApp.viewer.crop, heading: document.getElementById('v-heading-deg').textContent }));
  console.log('state0', JSON.stringify(st0));

  // drag right 320px
  await page.mouse.move(720, 450);
  await page.mouse.down();
  for (let i = 1; i <= 16; i++) { await page.mouse.move(720 + i * 20, 450 - i * 6); await page.waitForTimeout(16); }
  await page.mouse.up();
  await page.waitForTimeout(700);
  await page.screenshot({ path: path.join(OUT, '04_viewer_dragged.png') });
  const st1 = await page.evaluate(() => ({ yaw: PanoApp.viewer.yaw, pitch: PanoApp.viewer.pitch, heading: document.getElementById('v-heading-deg').textContent }));
  console.log('state1 (after drag)', JSON.stringify(st1));

  // planet mode
  await page.click('#v-planet');
  await page.waitForTimeout(1500);
  await page.screenshot({ path: path.join(OUT, '05_viewer_planet.png') });
  const st2 = await page.evaluate(() => ({ planet: PanoApp.viewer.planet, planetT: PanoApp.viewer.planetT, k: PanoApp.viewer.planetK }));
  console.log('state2 (planet)', JSON.stringify(st2));

  // exit planet, auto-rotate, info
  await page.click('#v-planet');
  await page.waitForTimeout(1200);
  await page.click('#v-auto');
  const h1 = await page.evaluate(() => PanoApp.viewer.yaw);
  await page.waitForTimeout(1500);
  const h2 = await page.evaluate(() => PanoApp.viewer.yaw);
  console.log('auto-rotate delta deg', ((h2 - h1) * 180 / Math.PI).toFixed(2));
  await page.click('#v-info-btn');
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, '06_viewer_info.png') });

  // imported sky pano
  await page.goto(`http://127.0.0.1:8765/#/view/${imported.id}`, { waitUntil: 'load' });
  await page.waitForSelector('.v-loading.hide', { timeout: 30000 }).catch(e => logs.push('loading never hid (sky): ' + e.message));
  await page.waitForTimeout(1400);
  await page.screenshot({ path: path.join(OUT, '07_viewer_sky.png') });
  const st3 = await page.evaluate(() => ({ texW: PanoApp.viewer.texW, texH: PanoApp.viewer.texH, lon0: PanoApp.viewer.lon0 }));
  console.log('state3 (sky)', JSON.stringify(st3));

  console.log('--- console ---');
  console.log(logs.slice(0, 40).join('\n'));
  await browser.close();
})();
