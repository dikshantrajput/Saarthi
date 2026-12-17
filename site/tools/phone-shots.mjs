// Screenshots of the real phone page (saarthi/remote/static) with a faked API and event stream, so
// the site shows the actual UI with made-up data. Writes PNGs, then WebP and AVIF via Pillow (python3).
// Usage (from site/): npm i -D playwright && npx playwright install chromium && node tools/phone-shots.mjs
import { chromium } from 'playwright';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
const STATIC = fileURLToPath(new URL('../../saarthi/remote/static', import.meta.url));
const OUT = fileURLToPath(new URL('../assets/img/shots', import.meta.url));
const now = () => Date.now() / 1000;
const STATE = { version: '0.9', default_auto: false, talk: 'normal', followups: 'on', live_view: true, frontmost: 'Google Chrome',
  locked: false, running: false, conversation: [], memory: [], voice: true, live: { available: true } };

const scenes = {
  ask: { events: [], typed: 'read my first 3 unread emails and tell me' },
  result: { events: [
    { type: 'task_start', task: 'read my first 3 unread emails and tell me', ts: now() },
    ...['Opening your unread emails', 'Reading the first email', 'Reading the second email', 'Reading the third email']
      .map((text, i) => ({ type: 'step', n: i + 1, state: 'ok', text, ts: now() })),
    { type: 'task_end', task: 'read my first 3 unread emails and tell me', ts: now(),
      summary: { outcome: 'finished', route: 'planner', screenshots: 0, final_text: 'Your 3 unread emails',
        answer: '- **City Library:** your renewal is due Friday.\n- **Priya Shah:** dinner on Friday? She asks if 8 works.\n- **Kabir:** photos from the trip.' },
      followup: { text: 'Want me to reply to Priya?', task: 'reply to Priya Shah saying 8 works' } },
  ] },
  approve: { events: [
    { type: 'task_start', task: 'find the project report and email it to Rahul', ts: now() },
    { type: 'step', n: 1, state: 'ok', text: 'Finding the project report', ts: now() },
    { type: 'step', n: 2, state: 'ok', text: 'Writing the email to Rahul', ts: now() },
    { type: 'step', n: 3, state: 'run', text: 'Sending the email', ts: now() },
    { type: 'confirm', pending: 'p1', ts: now(), timeout: 120, risk: 'send',
      intent: 'Send the email to Rahul with Project-Report.pdf attached?', label: "press [14] button 'Send'" },
  ] },
};

const browser = await chromium.launch();
for (const [name, sc] of Object.entries(scenes)) {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
  const page = await ctx.newPage();
  await page.route('http://localhost:8765/**', async (route) => {
    const u = new URL(route.request().url());
    if (u.pathname === '/api/state') return route.fulfill({ json: STATE });
    if (u.pathname === '/api/events') {
      const body = sc.events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('') + 'retry: 600000\n\n';
      return route.fulfill({ status: 200, headers: { 'content-type': 'text/event-stream' }, body });
    }
    if (u.pathname.startsWith('/api/')) return route.fulfill({ json: {} });
    const file = path.join(STATIC, u.pathname === '/' ? 'index.html' : u.pathname);
    try { return route.fulfill({ body: await readFile(file), contentType: file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : file.endsWith('.svg') ? 'image/svg+xml' : 'text/html' }); }
    catch { return route.fulfill({ status: 404, body: '' }); }
  });
  await page.goto('http://localhost:8765/');
  await page.waitForSelector('#main:not([hidden])');
  if (sc.typed) await page.fill('#task', sc.typed);
  await page.waitForTimeout(900);
  await page.evaluate(() => { document.getElementById('dot').className = 'dot on'; });
  if (name === 'approve') await page.evaluate(() => document.querySelector('.prompt')?.scrollIntoView({ block: 'start' }));
  else await page.evaluate(() => scrollTo(0, 0));
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${OUT}/phone-${name}.png`, clip: { x: 0, y: name === 'approve' ? await page.evaluate(() => scrollY) : 0, width: 390, height: 520 } });
  console.log(name, await page.evaluate(() => document.body.innerText.slice(0, 300).replace(/\n+/g, ' | ')));
  await ctx.close();
}
await browser.close();
// PNG (390x520 at 2x) -> 600x800 WebP and AVIF, as the page expects.
execFileSync('python3', ['-c', `
from PIL import Image
import os
for n in ['ask', 'result', 'approve']:
    p = os.path.join(${JSON.stringify(OUT)}, f'phone-{n}.png')
    im = Image.open(p).convert('RGB').resize((600, 800), Image.LANCZOS)
    im.save(p[:-4] + '.webp', quality=80, method=6); im.save(p[:-4] + '.avif', quality=55); os.remove(p)
`]);
