const { chromium } = require('playwright');

const URL = 'http://localhost:8501';

(async () => {
  const browser = await chromium.launch({ headless: false });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

  await page.goto(URL, { waitUntil: 'networkidle' });
  await page.waitForTimeout(3000);

  await page.screenshot({ path: 'dashboard-full.png', fullPage: true });

  const totalHeight = await page.evaluate(() => document.body.scrollHeight);

  for (let y = 0; y < totalHeight; y += 900) {
    await page.evaluate((_y) => window.scrollTo(0, _y), y);
    await page.waitForTimeout(1200);
    await page.screenshot({ path: `dashboard-scroll-${y}.png` });
  }

  await browser.close();
})();