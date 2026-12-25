const { launch } = require('./lib.cjs');
const path = require('path');
const fs = require('fs');

const ROOT = path.resolve(__dirname, '../..');
const SHOT_DIR = path.join(ROOT, 'docs', 'screenshots');
fs.mkdirSync(SHOT_DIR, { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
function check(name, ok, detail) {
  results.push({ name, pass: !!ok, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'} | ${name} | ${detail}`);
}

(async () => {
  const { browser, page } = await launch(1440, 900);
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error' || m.type() === 'warning') errors.push(`[${m.type()}] ${m.text()}`); });
  page.on('pageerror', (e) => errors.push('[pageerror] ' + e.message));

  const lib = await (await fetch('http://127.0.0.1:8765/api/library')).json();
  const items = lib.items;
  const partial = items.find((x) => x.is_partial) || items[0];
  const sphere = items.find((x) => !x.is_partial && x.title.includes('100_0640')) || items.find((x) => !x.is_partial) || items[0];
  const hideCond = () => {
    const el = document.getElementById('v-loading');
    return el && el.classList.contains('hide') && getComputedStyle(el).opacity === '0';
  };

  // 1. Pages load cleanly & HTML has zero comments in DOM
  for (const r of ['#/stitch', '#/library', '#/guide']) {
    await page.goto('http://127.0.0.1:8765/' + r, { waitUntil: 'networkidle' });
    await sleep(300);
  }
  const htmlInfo = await page.evaluate(() => ({
    commentsInDom: document.documentElement.outerHTML.includes('<!--'),
    selectCount: document.querySelectorAll('select').length,
  }));
  check('HTML/DOM no comments & selects valid', !htmlInfo.commentsInDom && htmlInfo.selectCount === 2, JSON.stringify(htmlInfo));

  // Also verify served static files contain no HTML/CSS comments and JS has no block comments header
  const assetCheck = await page.evaluate(async () => {
    const html = await (await fetch('/')).text();
    const css = await (await fetch('/static/css/app.css')).text();
    const js = await (await fetch('/static/js/viewer.js')).text();
    return { htmlHasComment: html.includes('<!--'), cssHasComment: css.includes('/*'), jsHasComment: js.includes('/*') };
  });
  check('Served HTML/CSS/JS comment-free', !assetCheck.htmlHasComment && !assetCheck.cssHasComment && !assetCheck.jsHasComment, JSON.stringify(assetCheck));

  // 2. Image loading progress tracking works
  const prog = await page.evaluate(async () => {
    const arr = [];
    const im = await PanoApp.viewer._loadImageTracked('/media/outputs/' + (await (await fetch('/api/library')).json()).items[0].file.split('/').pop(), (p) => arr.push(p));
    return { count: arr.length, last: arr.length ? arr[arr.length - 1] : 0, w: im.naturalWidth };
  });
  check('XHR progress tracking', prog.count >= 1 && prog.last > 0.95 && prog.w > 100, JSON.stringify(prog));

  // 3. Partial panorama bounds (Pannellum haov/vaov style)
  await page.goto('http://127.0.0.1:8765/#/view/' + partial.id, { waitUntil: 'load' });
  await page.waitForFunction(hideCond, null, { timeout: 30000 });
  await sleep(700);
  const pInit = await page.evaluate(() => ({
    partial: !!(PanoApp.viewer.bounds && PanoApp.viewer.bounds.partial),
    fovDeg: PanoApp.viewer.fov * 180 / Math.PI,
    maxFovDeg: PanoApp.viewer._maxFovRad() * 180 / Math.PI,
  }));
  check('Partial initial framing & FOV cap', pInit.partial && pInit.fovDeg < pInit.maxFovDeg, JSON.stringify(pInit));

  // Try dragging far right/up to force beyond coverage
  await page.mouse.move(720, 450);
  await page.mouse.down();
  for (let i = 0; i < 30; i++) { await page.mouse.move(720 + i * 45, 450 - i * 18); await sleep(10); }
  await page.mouse.up();
  await page.waitForTimeout(1600);
  const pAfter = await page.evaluate(() => {
    const v = PanoApp.viewer;
    const fovDeg = v.fov * 180 / Math.PI;
    const hfovDeg = 2 * Math.atan(Math.tan(v.fov / 2) * v.aspect) * 180 / Math.PI;
    const limY = Math.max(0, v.bounds.halfYawDeg - hfovDeg * 0.5);
    const limP = Math.max(0, v.bounds.halfPitchDeg - fovDeg * 0.5);
    return { yawOffDeg: (v.yaw - v.bounds.yawC) * 180 / Math.PI, pitchOffDeg: (v.pitch - v.bounds.pitchC) * 180 / Math.PI, limY, limP };
  });
  const withinBounds = Math.abs(pAfter.yawOffDeg) <= pAfter.limY + 0.5 && Math.abs(pAfter.pitchOffDeg) <= pAfter.limP + 0.5;
  check('Partial pan clamp keeps view in coverage', withinBounds, JSON.stringify(pAfter));
  await page.screenshot({ path: path.join(SHOT_DIR, 'viewer_partial_constrained.png') });

  // 4. Switch scenes via next/prev buttons and keyboard
  const multi = items.length > 1;
  const prevHidden = await page.evaluate(() => document.getElementById('v-next').hidden);
  check('Scene switch buttons visible when library>1', multi ? !prevHidden : prevHidden, `hidden=${prevHidden}, lib=${items.length}`);

  await page.goto('http://127.0.0.1:8765/#/view/' + sphere.id, { waitUntil: 'load' });
  await page.waitForFunction(hideCond, null, { timeout: 30000 });
  await sleep(600);
  const t0title = await page.locator('#v-title').innerText();
  const yawBeforeSwitch = await page.evaluate(() => PanoApp.viewer.yaw);
  await page.evaluate(() => { PanoApp.viewer.yaw = 0.1; });
  await page.click('#v-next');
  await page.waitForFunction(hideCond, null, { timeout: 30000 });
  await sleep(600);
  const t1title = await page.locator('#v-title').innerText();
  const yawAfterSwitch = await page.evaluate(() => PanoApp.viewer.yaw);
  check('Next button switches to another panorama and keeps view angle', t0title !== t1title && Math.abs(yawAfterSwitch - 0.1) < 0.05, `title "${t0title}" -> "${t1title}", yaw=${yawAfterSwitch.toFixed(3)}`);

  await page.keyboard.press('PageDown');
  await page.waitForFunction(hideCond, null, { timeout: 30000 }).catch(() => {});
  await sleep(500);
  const t2title = await page.locator('#v-title').innerText();
  check('PageDown keyboard switches scene', t2title !== t1title, `"${t1title}" -> "${t2title}"`);

  // return to full sphere for remaining tests
  await page.goto('http://127.0.0.1:8765/#/view/' + sphere.id, { waitUntil: 'load' });
  await page.waitForFunction(hideCond, null, { timeout: 30000 });
  await sleep(500);

  // 5. Auto-rotate delay after drag (Pannellum autoRotateInactivityDelay)
  await page.evaluate(() => { PanoApp.viewer._lastInteract = performance.now() - 5000; PanoApp.viewer.toggleAuto(true); });
  await sleep(2300);
  const a0 = await page.evaluate(() => PanoApp.viewer.yaw);
  await sleep(1500);
  const a1 = await page.evaluate(() => PanoApp.viewer.yaw);
  const dyAuto = Math.abs((a1 - a0) * 180 / Math.PI);

  // perform a drag and release; measure yaw change during the 2s pause vs after resume
  await page.mouse.move(720, 380);
  await page.mouse.down();
  for (let i = 1; i <= 8; i++) { await page.mouse.move(720 + i * 18, 380); await sleep(25); }
  await page.mouse.up();
  await page.evaluate(() => { PanoApp.viewer.velYaw = 0; PanoApp.viewer.velPitch = 0; });
  await sleep(200);
  const b0 = await page.evaluate(() => PanoApp.viewer.yaw);
  await sleep(1000);
  const b1 = await page.evaluate(() => PanoApp.viewer.yaw);
  const dyPause = Math.abs((b1 - b0) * 180 / Math.PI);
  await sleep(1800);
  const c0 = await page.evaluate(() => PanoApp.viewer.yaw);
  await sleep(1000);
  const c1 = await page.evaluate(() => PanoApp.viewer.yaw);
  const dyResume = Math.abs((c1 - c0) * 180 / Math.PI);
  await page.evaluate(() => PanoApp.viewer.toggleAuto(false));
  check('Auto-rotate active normally & pauses 2s after drag then resumes', dyAuto > 0.5 && dyPause < 0.15 && dyResume > 0.4, `autoΔ=${dyAuto.toFixed(2)}° pauseΔ=${dyPause.toFixed(2)}° resumeΔ=${dyResume.toFixed(2)}°`);

  // 6. Idle HUD auto-hide and instant wake
  await page.evaluate(() => { PanoApp.viewer._hoverUI = false; });
  await page.mouse.move(720, 360);
  await sleep(4300);
  const hid = await page.evaluate(() => ({
    cls: document.getElementById('viewer').classList.contains('hud-hidden'),
    op: getComputedStyle(document.getElementById('v-dock')).opacity,
  }));
  await page.screenshot({ path: path.join(SHOT_DIR, 'viewer_hud_hidden.png') });
  await page.mouse.move(725, 362);
  await sleep(120);
  const woke = await page.evaluate(() => document.getElementById('viewer').classList.contains('hud-hidden'));
  check('HUD auto-hides when idle & reappears on move', hid.cls && !woke, `hid=${hid.cls} opacity=${hid.op}, woke_hud-hidden=${woke}`);

  // 7. Gyroscope non-jump + smoothing (PSV alphaOffset + EMA)
  const gBefore = await page.evaluate(() => ({ yaw: PanoApp.viewer.yaw, hasDOE: typeof window.DeviceOrientationEvent !== 'undefined' }));
  await page.evaluate(() => { PanoApp.viewer.toggleGyro(); });
  const yawOnEnable = await page.evaluate(() => PanoApp.viewer.yaw);
  await page.evaluate(() => {
    for (let i = 0; i < 20; i++) window.dispatchEvent(new DeviceOrientationEvent('deviceorientation', { alpha: 40, beta: 75, gamma: 0 }));
  });
  const g1 = await page.evaluate(() => {
    const v = PanoApp.viewer;
    if (!v._gyro) return { ok: false };
    const f = v._gyro.fwd;
    return { ok: true, heading: Math.atan2(f[0], f[2]), pitch: Math.asin(f[1]), gyroOn: v.gyroOn };
  });
  const wrap = (a) => { a = (a + Math.PI) % (2 * Math.PI); if (a < 0) a += 2 * Math.PI; return a - Math.PI; };
  const jumpDeg = g1.ok ? Math.abs(wrap(g1.heading - gBefore.yaw)) * 180 / Math.PI : 999;

  await page.evaluate(() => {
    for (let i = 0; i < 80; i++) window.dispatchEvent(new DeviceOrientationEvent('deviceorientation', { alpha: 60, beta: 75, gamma: 0 }));
  });
  const g2 = await page.evaluate(() => {
    const f = PanoApp.viewer._gyro.fwd;
    return { heading: Math.atan2(f[0], f[2]), pitch: Math.asin(f[1]) };
  });
  const rotDeg = (wrap(g2.heading - g1.heading)) * 180 / Math.PI;
  const isFiniteGood = Number.isFinite(g2.heading) && Number.isFinite(g2.pitch) && g1.ok;
  await page.evaluate(() => { PanoApp.viewer.toggleGyro(); });
  check('Gyro starts aligned (no jump) and tracks smoothly when turning', gBefore.hasDOE && isFiniteGood && jumpDeg < 8 && Math.abs(rotDeg) > 8 && Math.abs(rotDeg) < 24,
    `jumpOnEnable=${jumpDeg.toFixed(2)}° (alpha 40->60) turn=${rotDeg.toFixed(2)}°`);

  // 8. Quick UI stitch with default options on partial 7-frame real folder, verify new BA defaults (k2)
  await page.goto('http://127.0.0.1:8765/#/stitch', { waitUntil: 'networkidle' });
  await page.evaluate(() => { if (window.PanoStitch) PanoStitch.clearSource(); });
  await page.fill('#path-input', 'C:\\Users\\Administrator\\Desktop\\PANORAMA\\100_0641');
  await page.click('#btn-read-path');
  await page.waitForSelector('.frame-tile', { timeout: 30000 });
  await page.click('#btn-start');
  await page.waitForSelector('#job-result:not([hidden])', { timeout: 120000 });
  const jobRes = await page.evaluate(async () => {
    const j = await (await fetch('/api/jobs/' + (PanoApp.state.lastJob && PanoApp.state.lastJob.id))).json();
    return { status: j.status, blend: j.result && j.result.blend, k2: j.result && j.result.alignment && j.result.alignment.k2, rms: j.result && j.result.alignment && j.result.alignment.rms_after_px, itemId: j.result && j.result.item_id };
  });
  check('UI stitch job runs new k2+IRLS seam engine', jobRes.status === 'done' && jobRes.blend === 'seam' && Math.abs(jobRes.k2) > 0.001, JSON.stringify(jobRes));
  if (jobRes.itemId) {
    await fetch('http://127.0.0.1:8765/api/library/' + jobRes.itemId, { method: 'DELETE' });
    await page.evaluate(() => window.PanoLibrary.refresh());
  }

  const errsFiltered = errors.filter((e) => !e.includes('GPU stall due to ReadPixels'));
  check('Zero console/page errors & warnings across all tests', errsFiltered.length === 0, errsFiltered.length ? errsFiltered.join(' || ').slice(0, 500) : 'clean');

  fs.writeFileSync(path.join(ROOT, 'docs', 'viewer_iter_test_results.json'), JSON.stringify(results, null, 2));
  const failed = results.filter((r) => !r.pass).length;
  console.log(`SUMMARY: ${results.length - failed}/${results.length} passed`);
  await browser.close();
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error('SCRIPT ERROR:', e.message); process.exit(2); });
