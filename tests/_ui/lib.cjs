const { chromium } = require('playwright');
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
async function launch(w, h) {
  const browser = await chromium.launch({
    executablePath: CHROME, headless: true,
    args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--hide-scrollbars']
  });
  const page = await browser.newPage({ viewport: { width: w || 1440, height: h || 960 }, deviceScaleFactor: 1 });
  return { browser, page };
}
module.exports = { chromium, launch };
