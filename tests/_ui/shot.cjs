const { launch } = require('./lib.cjs');
(async () => {
  const [url, out, w, h, waitMs, evalJs] = process.argv.slice(2);
  const { browser, page } = await launch(Number(w) || 1440, Number(h) || 960);
  const logs = [];
  page.on('console', m => logs.push(`[${m.type()}] ${m.text()}`));
  page.on('pageerror', e => logs.push(`[pageerror] ${e.message}`));
  page.on('requestfailed', r => logs.push(`[reqfail] ${r.url()} ${r.failure() && r.failure().errorText}`));
  await page.goto(url, { waitUntil: 'networkidle', timeout: 60000 }).catch(e => logs.push('[goto] ' + e.message));
  if (waitMs) await page.waitForTimeout(Number(waitMs));
  if (evalJs) { try { const r = await page.evaluate(evalJs); console.log('EVAL:', typeof r === 'string' ? r : JSON.stringify(r)); } catch (e) { console.log('EVAL_ERR:', e.message); } }
  await page.screenshot({ path: out, fullPage: process.env.FULL === '1' });
  console.log(logs.join('\n'));
  await browser.close();
})();
