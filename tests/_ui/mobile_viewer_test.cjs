const { launch } = require('./lib.cjs');
const path = require('path');
const fs = require('fs');
(async () => {
  const { browser, page } = await launch(390, 844);
  const logs = [];
  page.on('pageerror', e => logs.push('[pageerror] ' + e.message));
  const lib = await (await fetch('http://127.0.0.1:8765/api/library')).json();
  const item = lib.items.find(i => i.kind === 'imported' && !i.is_partial) || lib.items[0];
  await page.goto('http://127.0.0.1:8765/#/view/' + item.id, { waitUntil: 'load' });
  await page.waitForFunction(() => { const el = document.getElementById('v-loading'); return el.classList.contains('hide') && getComputedStyle(el).opacity === '0'; }, null, { timeout: 25000 }).catch(e => logs.push('wait fail'));
  await page.waitForTimeout(700);
  await page.screenshot({ path: path.join(__dirname, '23_mobile_viewer.png') });

  // desktop-size save test in a separate desktop page
  const p2 = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  await p2.goto('http://127.0.0.1:8765/#/view/' + item.id, { waitUntil: 'load' });
  await p2.waitForFunction(() => { const el = document.getElementById('v-loading'); return el.classList.contains('hide') && getComputedStyle(el).opacity === '0'; }, null, { timeout: 25000 }).catch(e => logs.push('wait fail 2'));
  await p2.waitForTimeout(500);
  const [download] = await Promise.all([
    p2.waitForEvent('download', { timeout: 20000 }),
    p2.click('#v-save'),
  ]);
  const out = path.join(__dirname, '24_saved_view.jpg');
  await download.saveAs(out);
  console.log('download suggested:', download.suggestedFilename(), 'size:', fs.statSync(out).size);
  // keyboard test
  const y0 = await p2.evaluate(() => PanoApp.viewer.yaw);
  await p2.keyboard.press('ArrowRight'); await p2.keyboard.press('ArrowRight');
  const y1 = await p2.evaluate(() => PanoApp.viewer.yaw);
  console.log('keyboard delta deg:', ((y1 - y0) * 180 / Math.PI).toFixed(2));
  // gyro click on desktop should auto-disable with toast
  await p2.click('#v-gyro');
  await p2.waitForTimeout(1900);
  const gyro = await p2.evaluate(() => ({ on: PanoApp.viewer.gyroOn, active: document.getElementById('v-gyro').classList.contains('active') }));
  console.log('gyro after 1.9s:', JSON.stringify(gyro));
  console.log(logs.join('\n') || 'no errors');
  await browser.close();
})();
