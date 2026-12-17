// Renders tools/og.html to assets/img/og.png (1200x630) and hero stills from the running site.
// Needs Playwright (npm i -D playwright, then npx playwright install chromium) and the site served on
// http://127.0.0.1:4173 (python3 -m http.server 4173 in site/). Usage: node tools/render-og.mjs
import { chromium } from 'playwright';
import { fileURLToPath } from 'node:url';
const here = (p) => fileURLToPath(new URL(p, import.meta.url));
const b = await chromium.launch();
const p = await b.newPage({ viewport: { width: 1200, height: 630 } });
await p.goto('file://' + here('./og.html'));
await p.waitForTimeout(400);
await p.screenshot({ path: here('../assets/img/og.png') });
// Still frames of the hero story (also usable as video posters).
const s = await b.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
await s.goto('http://127.0.0.1:4173/');
const t0 = Date.now();
for (const [t, name] of [[4200, 'hero-route'], [10800, 'hero-approve'], [14500, 'hero-sent']]) {
  await s.waitForTimeout(Math.max(0, t - (Date.now() - t0)));
  await s.locator('.hero-demo .stage').screenshot({ path: here(`../assets/img/stills/${name}.png`) });
}
await b.close();
