#!/bin/sh
# Once the site has a home, set its URL here: adds the canonical link and absolute og:url / og:image /
# twitter:image (share previews need absolute image URLs), and writes sitemap.xml and robots.txt.
# The JSON-LD in index.html and llms.txt also name the URL: update those by hand if it changes.
#   tools/set-domain.sh https://saarthi.example.org/
# Run it again with a new URL to change it.
set -eu
cd "$(dirname "$0")/.."
url="${1:?usage: tools/set-domain.sh https://your.domain/}"
case "$url" in */) ;; *) url="$url/" ;; esac
python3 - "$url" <<'PY'
import re, sys
url = sys.argv[1]
p = "index.html"; s = open(p).read()
s = re.sub(r'\n<link rel="canonical"[^>]*>|\n<meta property="og:url"[^>]*>', "", s)
s = s.replace('<!-- SITE_URL: tools/set-domain.sh adds the canonical link and absolute og:url/og:image here -->',
              '<!-- SITE_URL: tools/set-domain.sh adds the canonical link and absolute og:url/og:image here -->\n'
              f'<link rel="canonical" href="{url}">\n<meta property="og:url" content="{url}">')
# Share previews need an absolute image URL; keep whichever image the page names.
s = re.sub(r'(<meta (?:property="og:image"|name="twitter:image") content=")(?:https?://[^"]*?/)?(assets/[^"]+)"',
           lambda m: f'{m[1]}{url}{m[2]}"', s)
open(p, "w").write(s)
# lastmod is today's date: run this (or edit sitemap.xml) on the day you publish a content change.
import datetime
today = datetime.date.today().isoformat()
open("sitemap.xml", "w").write(f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  <url><loc>{url}</loc><lastmod>{today}</lastmod></url>\n</urlset>\n')
# Every crawler is welcome, AI search crawlers included; they're named so a later edit can't drop them by accident.
bots = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User", "PerplexityBot", "Google-Extended", "Applebot-Extended"]
open("robots.txt", "w").write("User-agent: *\nAllow: /\n\n" + "".join(f"User-agent: {b}\n" for b in bots) + f"Allow: /\n\nSitemap: {url}sitemap.xml\n")
print("set to", url)
PY
