# Saarthi's website

A single static page: plain HTML, CSS and JavaScript, with no build step and no dependencies. Fonts are
self-hosted, and there are no trackers or third-party requests.

## Preview

```bash
cd site
python3 -m http.server 4173        # then open http://127.0.0.1:4173
```

Python's server doesn't compress files, so Lighthouse scores Performance a little lower locally than a
real host would. To see real-host numbers, serve with compression: `npx serve -l 4173 site`.

## What's where

```
index.html              the page: every section, in order
assets/css/site.css     palette (light and dark), layout, the mock-ups, reduced motion
assets/js/site.js       theme toggle, tabs, copy button, VIDEOS (the video slots), the animated demos
assets/fonts/           Geist (text, headings), Geist Mono (labels, code), Fraunces (the italic accent); OFL. Atkinson is kept for tools/og.html
assets/img/mascot/      the pony's seven states, from macapp/Resources/Mascot (AVIF + WebP)
assets/img/shots/       real screenshots of the phone page (tools/phone-shots.mjs)
assets/img/stills/      frames of the hero mock-up (tools/render-og.mjs)
assets/img/og.png       the 1200×630 share image (tools/og.html)
assets/video/           empty until the recordings exist: see VIDEOS.md
tools/                  set-domain.sh, phone-shots.mjs, render-og.mjs, og.html
VIDEOS.md               the shot list, recording setup and ffmpeg commands
```

## Editing

- **Copy:** everything is in `index.html`. Keep it true to the docs (`README.md`, `docs/*.md`). Anything not
  built yet goes in the "Coming" box in the Install section.
- **The demos** are scripted in `site.js` (`hero`, `phone`, `ladder`, `talk`, `charge`). Each has `run`
  (the animation), `reset` and `final` (the still frame shown before it starts and for reduced motion).
  They play only while on screen, and each has a Pause button.
- **Swapping in a video:** see VIDEOS.md. It's one line in `VIDEOS` at the top of `site.js`.
- **Colours** are CSS variables at the top of `site.css`. Dark mode is in the same file twice, once for
  the system setting and once for the toggle, so change both.

## Before it goes live

1. **Domain.** Run `tools/set-domain.sh https://your.domain/`. It adds the canonical URL, makes the share
   image URL absolute (X, LinkedIn and others need that), and writes `sitemap.xml` and `robots.txt`.
2. **Repository.** The GitHub links assume github.com/dikshantrajput/Saarthi is public.
3. **Download.** The buttons point to
   `https://github.com/dikshantrajput/Saarthi/releases/latest/download/Saarthi.dmg`. That works once a
   GitHub release has an asset named exactly `Saarthi.dmg` (what `scripts/build_app.sh` makes):
   `gh release create v0.1.0 dist/Saarthi.dmg --title "Saarthi 0.1.0" --notes "..."`.

## Deploy

The `site/` folder is the whole site: no build step, about 11 MB, largest file 3.2 MB. Any static host
works. The two that fit best, both free:

**Cloudflare Pages (recommended).** Free with no bandwidth cap (the films are most of the traffic),
a fast CDN in India, and it reads `_headers` for caching and security headers.
1. dash.cloudflare.com → Workers & Pages → Create → Pages → **Connect to Git** → pick the repo.
2. Framework preset **None**, build command empty, **build output directory `site`**.
3. Every push to `main` deploys; pull requests get preview URLs. The site is live at
   `https://<project>.pages.dev` straight away.
4. Custom domain: the project → Custom domains → Set up a domain. If the domain is registered at (or
   moved to) Cloudflare, DNS and HTTPS are set up for you.

**GitHub Pages.** Fine too, and the simplest once the repo is public. It ignores `_headers`, so
caching is GitHub's default (10 minutes). Add `.github/workflows/pages.yml`:

```yaml
name: Pages
on:
  push: { branches: [main], paths: ["site/**"] }
  workflow_dispatch:
permissions: { contents: read, pages: write, id-token: write }
jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: { name: github-pages, url: "${{ steps.d.outputs.page_url }}" }
    steps:
      - uses: actions/checkout@v4
      - uses: actions/upload-pages-artifact@v3
        with: { path: site }
      - id: d
        uses: actions/deploy-pages@v4
```

Then Settings → Pages → Source: GitHub Actions. All paths are relative, so it works at
`https://dikshantrajput.github.io/Saarthi/` and on a custom domain.

**After the domain is live**, run `tools/set-domain.sh https://your.domain/` once and commit: share
previews need the absolute image URL it writes.

Vercel and Netlify work as well, but Vercel's free plan is for non-commercial use only, and Netlify's
free plan has a monthly usage allowance.

## Regenerating images

The tools use Playwright. Install it just for this, without adding it to the project:

```bash
cd site
npm i --no-save playwright && npx playwright install chromium
node tools/phone-shots.mjs       # phone page screenshots → assets/img/shots/ (needs python3 + Pillow)
python3 -m http.server 4173 &    # render-og also grabs stills from the running page
node tools/render-og.mjs         # og.png and the hero stills (PNG; convert the stills to WebP/JPEG after)
```

## Checks before publishing

- Lighthouse, mobile: `npx lighthouse http://localhost:4173/ --view` (serve with `npx serve` for real
  compression). Last run: Performance 99, Accessibility 100, Best Practices 100, SEO 100, LCP 2.0 s.
- Look at 390×844, 768×1024 and 1440×900, light and dark.
- macOS: System Settings → Accessibility → Display → Reduce motion. Every demo should show a finished
  still frame with a Play button, and nothing should move by itself.
- Keyboard: Tab from the top (the skip link is first), the use-case tabs with ← → Home End, the FAQ with Enter.
