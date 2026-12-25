const { launch } = require('./lib.cjs');
const path = require('path');
const fs = require('fs');
const OUT = path.resolve(__dirname);
const ROOT = path.resolve(__dirname, '../..');
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
(async () => {
  const { browser, page } = await launch(1440, 960);
  const logs = [];
  page.on('console', m => { if (m.type() === 'error') logs.push(`[console.error] ${m.text()}`); });
  page.on('pageerror', e => logs.push(`[pageerror] ${e.message}`));
  page.on('requestfailed', r => logs.push(`[reqfail] ${r.url()} ${r.failure() && r.failure().errorText}`));
  const step = async (name, fn) => { try { await fn(); console.log('OK', name); } catch (e) { console.log('FAIL', name, '-', e.message.split('\n')[0]); await page.screenshot({ path: path.join(OUT, 'fail_' + name + '.png') }); throw e; } };

  await page.goto('http://127.0.0.1:8765/#/stitch', { waitUntil: 'networkidle' });
  await step('read local path', async () => {
    await page.fill('#path-input', path.join(ROOT, 'tests/_data/room25_jitter'));
    await page.click('#btn-read-path');
    await page.waitForSelector('#source-result:not([hidden])', { timeout: 20000 });
    await page.waitForSelector('.frame-tile', { timeout: 10000 });
    const n = await page.locator('.frame-tile').count();
    console.log('   frame tiles:', n, '| chips:', (await page.locator('#source-chips').innerText()).replace(/\n/g, ' | '));
  });
  await page.waitForTimeout(600);
  await page.screenshot({ path: path.join(OUT, '10_stitch_source.png') });

  await step('start job', async () => {
    await page.click('#seg-width button[data-width="4096"]');
    await page.click('#btn-start');
    await page.waitForSelector('#progress-card:not([hidden])', { timeout: 10000 });
  });
  await page.waitForTimeout(3500);
  await page.screenshot({ path: path.join(OUT, '11_stitch_progress.png') });
  console.log('   mid:', (await page.locator('#job-msg').innerText()), '|', (await page.locator('#job-pct').innerText()), '| side job hidden:', await page.locator('#side-job').isHidden());

  await step('wait done', async () => {
    await page.waitForSelector('#job-result:not([hidden])', { timeout: 150000 });
    await page.waitForTimeout(500);
  });
  await page.screenshot({ path: path.join(OUT, '12_stitch_done.png') });
  console.log('   done:', (await page.locator('#job-msg').innerText()), '| stats:', (await page.locator('#result-stats').innerText()).replace(/\n/g, ' '));

  await step('open result in viewer', async () => {
    await page.click('#btn-open-result');
    await page.waitForSelector('.v-loading.hide', { timeout: 30000 });
    await page.waitForTimeout(1000);
    const h = await page.evaluate(() => location.hash);
    console.log('   hash:', h);
  });
  await page.screenshot({ path: path.join(OUT, '13_viewer_result.png') });

  await step('back to library', async () => {
    await page.click('#v-back');
    await page.waitForTimeout(700);
    await page.click('.nav-item[data-nav="library"]');
    await page.waitForTimeout(1200);
    const n = await page.locator('.lib-card').count();
    console.log('   library cards:', n, 'hash:', await page.evaluate(() => location.hash));
  });
  await page.screenshot({ path: path.join(OUT, '14_library_after.png') });

  await step('upload equirect single file', async () => {
    await page.click('.nav-item[data-nav="stitch"]');
    await page.waitForTimeout(400);
    await page.setInputFiles('#file-photos', 'C:/WorkBuddyShared/data/pano-samples/sky_preview.jpg');
    await page.waitForSelector('#equirect-box:not([hidden])', { timeout: 20000 });
    await page.waitForTimeout(500);
  });
  await page.screenshot({ path: path.join(OUT, '15_equirect_source.png') });

  await step('import equirect and view', async () => {
    await page.click('#btn-import-equirect');
    await page.waitForSelector('.v-loading.hide', { timeout: 30000 });
    await page.waitForTimeout(900);
    console.log('   hash:', await page.evaluate(() => location.hash), '| title:', await page.locator('#v-title').innerText());
  });
  await page.screenshot({ path: path.join(OUT, '16_viewer_imported_small.png') });
  await step('close viewer', async () => { await page.click('#v-back'); await page.waitForTimeout(500); });

  await step('upload frames via file input (folder-like)', async () => {
    await page.click('.nav-item[data-nav="stitch"]');
    await page.waitForTimeout(300);
    await page.evaluate(() => { PanoStitch.clearSource(); });
    const files = fs.readdirSync(path.join(ROOT, 'tests/_data/room25_exact')).filter(f => f.startsWith('PANO_')).map(f => path.join(ROOT, 'tests/_data/room25_exact', f));
    await page.setInputFiles('#file-photos', files);
    await page.waitForSelector('#source-result:not([hidden])', { timeout: 30000 });
    await page.waitForSelector('.frame-tile', { timeout: 10000 });
    console.log('   uploaded frames tiles:', await page.locator('.frame-tile').count());
    console.log('   chips:', (await page.locator('#source-chips').innerText()).replace(/\n/g, ' | '));
  });
  await page.waitForTimeout(600);
  await page.screenshot({ path: path.join(OUT, '17_stitch_uploaded_frames.png') });

  console.log('--- errors ---');
  console.log(logs.length ? logs.join('\n') : '(none)');
  await browser.close();
})().catch(e => { console.error('SCENARIO ABORTED:', e.message); process.exit(1); });
