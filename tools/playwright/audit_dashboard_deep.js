const { chromium } = require('playwright');
const fs = require('fs');

const URL = 'http://localhost:8501';
const OUT = 'audit-output';

(async () => {
  if (!fs.existsSync(OUT)) fs.mkdirSync(OUT, { recursive: true });

  const browser = await chromium.launch({ headless: false });
  const page = await browser.newPage({
    viewport: { width: 1600, height: 1000 },
    deviceScaleFactor: 1,
  });

  const errors = [];
  page.on('console', msg => {
    if (msg.type() === 'error') errors.push(msg.text());
  });

  await page.goto(URL, { waitUntil: 'networkidle' });
  await page.waitForTimeout(4000);

  // Full page
  await page.screenshot({
    path: `${OUT}/01-full-page.png`,
    fullPage: true,
  });

  // Scroll slices of the full app
  const totalHeight = await page.evaluate(() => document.body.scrollHeight);
  const viewportHeight = 1000;

  for (let y = 0, i = 1; y < totalHeight; y += viewportHeight, i++) {
    await page.evaluate((_y) => window.scrollTo(0, _y), y);
    await page.waitForTimeout(1200);
    await page.screenshot({
      path: `${OUT}/scroll-${String(i).padStart(2, '0')}-${y}.png`,
    });
  }

  // Reset to top
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(1000);

  // Try to capture main layout blocks
  const selectors = [
    ['sidebar', '[data-testid="stSidebar"]'],
    ['main', '[data-testid="stAppViewContainer"]'],
    ['header', 'h1'],
    ['selectbox', '[data-testid="stSelectbox"]'],
    ['buttons', '[data-testid="stButton"]'],
    ['dataframe', '[data-testid="stDataFrame"]'],
  ];

  for (const [name, selector] of selectors) {
    const loc = page.locator(selector).first();
    if (await loc.count()) {
      try {
        await loc.screenshot({ path: `${OUT}/block-${name}.png` });
      } catch {}
    }
  }

  // Dump basic DOM stats
  const stats = {
    buttons: await page.locator('button').count(),
    links: await page.locator('a').count(),
    inputs: await page.locator('input, textarea, select').count(),
    expanders: await page.locator('[data-testid="stExpander"]').count(),
    selectboxes: await page.locator('[data-testid="stSelectbox"]').count(),
    dataframes: await page.locator('[data-testid="stDataFrame"]').count(),
    consoleErrors: errors,
    totalHeight,
  };

  fs.writeFileSync(`${OUT}/audit-stats.json`, JSON.stringify(stats, null, 2));

  await browser.close();
})();
