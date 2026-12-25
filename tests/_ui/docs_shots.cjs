const { launch } = require('./lib.cjs');
const path = require('path');
const DOCS = path.resolve(__dirname, '../../docs/screenshots');
const ROOT = path.resolve(__dirname, '../..');
const waitHidden = (page) => page.waitForFunction(() => { const el = document.getElementById('v-loading'); return el && el.classList.contains('hide') && getComputedStyle(el).opacity === '0'; }, null, { timeout: 30000 });
(async () => {
  // 1. stitch page with a loaded source
  {
    const { browser, page } = await launch(1440, 960);
    await page.goto('http://127.0.0.1:8765/#/stitch', { waitUntil: 'networkidle' });
    await page.fill('#path-input', path.join(ROOT, 'tests/_data/room25_jitter'));
    await page.click('#btn-read-path');
    await page.waitForSelector('.frame-tile', { timeout: 20000 });
    await page.waitForTimeout(900);
    await page.screenshot({ path: path.join(DOCS, 'stitch.png') });
    await browser.close();
    console.log('stitch.png ok');
  }
  // 2. viewer + planet on the 6K room demo
  {
    const { browser, page } = await launch(1440, 900);
    await page.goto('http://127.0.0.1:8765/#/view/e588000fe2', { waitUntil: 'load' });
    await waitHidden(page);
    await page.waitForTimeout(700);
    await page.screenshot({ path: path.join(DOCS, 'viewer.png') });
    await page.click('#v-planet');
    await page.waitForTimeout(1400);
    await page.screenshot({ path: path.join(DOCS, 'planet.png') });
    await browser.close();
    console.log('viewer.png + planet.png ok');
  }
  // 3. library
  {
    const { browser, page } = await launch(1440, 960);
    await page.goto('http://127.0.0.1:8765/#/library', { waitUntil: 'networkidle' });
    await page.waitForTimeout(1400);
    await page.screenshot({ path: path.join(DOCS, 'library.png') });
    await browser.close();
    console.log('library.png ok');
  }
})();
