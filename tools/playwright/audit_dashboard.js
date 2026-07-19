const { chromium } = require('playwright');

const URL = 'http://localhost:8501';

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();

  const errors = [];
  page.on('console', msg => {
    if (msg.type() === 'error') errors.push(msg.text());
  });

  await page.goto(URL, { waitUntil: 'networkidle' });

  const buttons = await page.locator('button').count();
  const links = await page.locator('a').count();
  const inputs = await page.locator('input, textarea, select').count();

  console.log('\n=== DASHBOARD AUDIT ===');
  console.log('Buttons:', buttons);
  console.log('Links:', links);
  console.log('Inputs:', inputs);

  console.log('\n=== CONSOLE ERRORS ===');
  console.log(errors.length ? errors : 'none');

  await browser.close();
})();