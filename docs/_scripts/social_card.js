// Draws social-card.html as docs/_images/social.png (1200x630). Needs Playwright with Chromium.
const { chromium } = require('playwright');
const path = require('path');

(async () => {
	const browser = await chromium.launch();
	const page = await browser.newPage({ viewport: { width: 1200, height: 630 } });
	await page.goto('file://' + path.join(__dirname, 'social-card.html'));
	await page.evaluate(() => document.fonts.ready);
	await page.screenshot({ path: path.join(__dirname, '..', '_images', 'social.png') });
	await browser.close();
})();
