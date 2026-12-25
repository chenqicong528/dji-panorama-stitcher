const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const CHROME = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const BASE = process.env.PAGES_URL || 'http://127.0.0.1:8910/';
const OUT = process.env.PAGES_SHOTS_DIR || 'C:/WorkBuddyShared/cache/pages_test_shots';
const SAMPLE_PARTIAL = process.env.PAGES_SAMPLE_PARTIAL || 'C:/WorkBuddyShared/cache/pages_test_shots/test_partial_gpano.jpg';

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const launchArgs = ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--hide-scrollbars'];
  if (process.env.PAGES_PROXY) launchArgs.push('--disable-http2');
  const browser = await chromium.launch({
    executablePath: CHROME, headless: true,
    args: launchArgs
  });
  const results = [];
  const errors = [];
  const check = (name, cond, detail) => {
    results.push({ name, pass: !!cond, detail });
    console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${detail !== undefined ? ' | ' + JSON.stringify(detail) : ''}`);
  };

  const proxyOpt = process.env.PAGES_PROXY ? { proxy: { server: process.env.PAGES_PROXY } } : {};
  const ctx = await browser.newContext(Object.assign({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1, acceptDownloads: true }, proxyOpt));
  const page = await ctx.newPage();
  page.on('pageerror', e => errors.push('[pageerror] ' + e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push('[console.error] ' + m.text()); });
  page.on('requestfailed', r => {
    const err = r.failure() && r.failure().errorText;
    if (err && !/ERR_ABORTED/i.test(err)) errors.push('[reqfail] ' + r.url() + ' ' + err);
  });

  const waitLoaded = async (sceneId) => {
    await page.waitForFunction((id) => {
      const d = window.AeroPanoDemo;
      if (!d) return false;
      const s = d.getState();
      return s.hasTexture && !s.loading && (!id || s.sceneId === id);
    }, sceneId || null, { timeout: 90000 });
    await page.waitForTimeout(450);
  };

  await page.goto(BASE, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await waitLoaded('valley');
  check('initial valley scene loaded', true);

  const abHidden = await page.locator('#ab-controls').evaluate(el => el.hidden);
  check('single panorama hides A/B controls', abHidden === true);

  const glStats = await page.evaluate(() => {
    const v = window.AeroPanoDemo.viewer;
    v._draw();
    const gl = v.gl;
    const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight;
    const px = new Uint8Array(w * h * 4);
    gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
    let sum = 0, sum2 = 0, n = 0;
    for (let i = 0; i < px.length; i += 400) {
      const lum = (px[i] + px[i + 1] + px[i + 2]) / 3;
      sum += lum; sum2 += lum * lum; n++;
    }
    const mean = sum / n;
    return { mean: +mean.toFixed(2), variance: +(sum2 / n - mean * mean).toFixed(2), w, h };
  });
  check('WebGL renders real non-blank image', glStats.variance > 100, glStats);

  await page.locator('#experience').screenshot({ path: path.join(OUT, '01_experience_valley.png') });
  await page.screenshot({ path: path.join(OUT, '01_hero_top.png') });

  const canvasBox = await page.locator('#pano-canvas').boundingBox();
  const cx = canvasBox.x + canvasBox.width * 0.5, cy = canvasBox.y + canvasBox.height * 0.48;
  const yaw0 = await page.evaluate(() => window.AeroPanoDemo.getState().yawDeg);
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  await page.mouse.move(cx - 220, cy + 30, { steps: 12 });
  await page.mouse.up();
  await page.waitForTimeout(350);
  const yaw1 = await page.evaluate(() => window.AeroPanoDemo.getState().yawDeg);
  const dyaw = Math.min(Math.abs(yaw1 - yaw0), 360 - Math.abs(yaw1 - yaw0));
  check('pointer drag rotates panorama yaw', dyaw > 5, { yaw0, yaw1, dyaw: +dyaw.toFixed(2) });

  const fov0 = await page.evaluate(() => window.AeroPanoDemo.getState().fovDeg);
  await page.mouse.move(cx, cy);
  await page.mouse.wheel(0, -320);
  await page.waitForTimeout(400);
  const fov1 = await page.evaluate(() => window.AeroPanoDemo.getState().fovDeg);
  check('mouse wheel zooms FOV in', fov1 < fov0 - 2, { fov0, fov1 });

  await page.click('#btn-planet');
  await page.waitForTimeout(1400);
  const ps = await page.evaluate(() => window.AeroPanoDemo.getState());
  check('little planet projection activates', ps.planet === true && ps.planetT > 0.95, { planet: ps.planet, planetT: ps.planetT });
  await page.locator('#experience').screenshot({ path: path.join(OUT, '02_valley_planet.png') });
  await page.click('#btn-planet');
  await page.waitForTimeout(1100);
  check('little planet toggles back off', (await page.evaluate(() => window.AeroPanoDemo.getState().planet)) === false);
  await page.click('#btn-reset');

  await page.click('.scene-card[data-scene="deghost"]');
  await waitLoaded('deghost');
  const ds = await page.evaluate(() => window.AeroPanoDemo.getState());
  const splitVisible = await page.locator('#split-line').isVisible();
  check('deghost scene defaults to split view', ds.hasB === true && ds.viewMode === 'split' && splitVisible, { viewMode: ds.viewMode, split: ds.split });
  await page.locator('#experience').screenshot({ path: path.join(OUT, '03_deghost_split.png') });

  const hb = await page.locator('#split-handle').boundingBox();
  const sBefore = await page.evaluate(() => window.AeroPanoDemo.getState().split);
  await page.mouse.move(hb.x + hb.width / 2, hb.y + hb.height / 2);
  await page.mouse.down();
  await page.mouse.move(hb.x + hb.width / 2 - 180, hb.y + hb.height / 2, { steps: 10 });
  await page.mouse.up();
  await page.waitForTimeout(250);
  const sAfter = await page.evaluate(() => window.AeroPanoDemo.getState().split);
  check('split divider handle drag changes split ratio', Math.abs(sAfter - sBefore) > 0.08, { sBefore, sAfter });

  await page.click('.seg-btn[data-mode="b"]');
  await page.waitForTimeout(450);
  check('click "新版修复" switches to B only', (await page.evaluate(() => window.AeroPanoDemo.getState().viewMode)) === 'b');
  await page.keyboard.press('b');
  await page.waitForTimeout(120);
  await page.keyboard.press('b');
  await page.waitForTimeout(120);
  check('B keyboard shortcut cycles view mode to old version A', (await page.evaluate(() => window.AeroPanoDemo.getState().viewMode)) === 'a');

  await page.click('.scene-card[data-scene="color"]');
  await waitLoaded('color');
  check('color comparison scene loads with split', (await page.evaluate(() => window.AeroPanoDemo.getState().viewMode)) === 'split');
  await page.locator('#experience').screenshot({ path: path.join(OUT, '05_color_split.png') });

  const ay0 = await page.evaluate(() => window.AeroPanoDemo.getState().yawDeg);
  await page.click('#btn-auto');
  await page.waitForTimeout(1900);
  const ay1 = await page.evaluate(() => window.AeroPanoDemo.getState().yawDeg);
  await page.click('#btn-auto');
  const adiff = Math.min(Math.abs(ay1 - ay0), 360 - Math.abs(ay1 - ay0));
  check('auto-rotate advances heading', adiff > 2, { ay0, ay1 });

  if (fs.existsSync(SAMPLE_PARTIAL)) {
    await page.setInputFiles('#file-input', SAMPLE_PARTIAL);
    await waitLoaded('custom');
    const cs = await page.evaluate(() => window.AeroPanoDemo.getState());
    const badge = await page.locator('#hud-badge').textContent();
    check('uploaded GPano JPEG recognized as partial panorama', cs.partial === true && badge.includes('局部全景'), { partial: cs.partial, badge });

    const limits = await page.evaluate(() => {
      const b = window.AeroPanoDemo.viewer.bounds;
      return b ? { yawC: b.yawC * 180 / Math.PI, halfYawDeg: b.halfYawDeg, pitchC: b.pitchC * 180 / Math.PI, halfPitchDeg: b.halfPitchDeg } : null;
    });
    for (let i = 0; i < 4; i++) {
      await page.mouse.move(cx, cy);
      await page.mouse.down();
      await page.mouse.move(cx + (i % 2 ? -600 : 600), cy + (i < 2 ? -500 : 500), { steps: 10 });
      await page.mouse.up();
    }
    await page.waitForTimeout(300);
    const endP = await page.evaluate(() => {
      const s = window.AeroPanoDemo.viewer;
      let y = s.yaw * 180 / Math.PI;
      return { yaw: y, pitch: s.pitch * 180 / Math.PI };
    });
    const yawErr = Math.abs(((endP.yaw - limits.yawC + 540) % 360) - 180);
    const inYaw = yawErr <= limits.halfYawDeg + 2.5;
    const inPitch = Math.abs(endP.pitch - limits.pitchC) <= limits.halfPitchDeg + 2.5;
    check('partial panorama constrains camera to GPano coverage', inYaw && inPitch, { endP, limits });
    await page.locator('#experience').screenshot({ path: path.join(OUT, '06_local_partial_gpano.png') });
  }

  await page.click('.scene-card[data-scene="valley"]');
  await waitLoaded('valley');
  await page.click('#btn-info');
  check('info panel opens', await page.locator('#info-panel').isVisible());
  await page.keyboard.press('Escape');
  check('Escape closes info panel', !(await page.locator('#info-panel').isVisible()));

  try {
    const [download] = await Promise.all([
      page.waitForEvent('download', { timeout: 20000 }),
      page.click('#btn-shot')
    ]);
    const dlPath = path.join(OUT, download.suggestedFilename());
    await download.saveAs(dlPath);
    const size = fs.statSync(dlPath).size;
    check('save snapshot downloads valid high-res JPG', /\.jpg$/i.test(download.suggestedFilename()) && size > 100000, { name: download.suggestedFilename(), bytes: size });
  } catch (e) {
    check('save snapshot downloads valid high-res JPG', false, e.message);
  }

  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(OUT, '07_fullpage.png'), fullPage: true });

  const mctx = await browser.newContext(Object.assign({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true }, proxyOpt));
  const mp = await mctx.newPage();
  mp.on('pageerror', e => errors.push('[mobile pageerror] ' + e.message));
  await mp.goto(BASE, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await mp.waitForFunction(() => window.AeroPanoDemo && window.AeroPanoDemo.getState().hasTexture, null, { timeout: 90000 });
  await mp.waitForTimeout(500);
  const overflow = await mp.evaluate(() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth }));
  check('mobile layout has no horizontal overflow', overflow.sw <= overflow.iw + 2, overflow);
  await mp.screenshot({ path: path.join(OUT, '08_mobile_top.png') });
  await mp.locator('.exp-layout').scrollIntoViewIfNeeded();
  await mp.waitForTimeout(300);
  await mp.screenshot({ path: path.join(OUT, '09_mobile_experience.png') });
  await mctx.close();

  check('zero page errors and console errors', errors.length === 0, errors);

  const failed = results.filter(r => !r.pass);
  console.log(`SUMMARY: ${results.length - failed.length}/${results.length} passed`);
  fs.writeFileSync(path.join(OUT, 'pages_test_results.json'), JSON.stringify({ results, errors }, null, 2), 'utf-8');
  await browser.close();
  process.exit(failed.length ? 1 : 0);
})().catch(e => { console.error('FATAL', e); process.exit(2); });
