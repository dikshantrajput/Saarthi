#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
repo=https://github.com/dikshantrajput/saarthi-site.git
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
git -c credential.helper= -c 'credential.helper=!gh auth git-credential' clone --quiet "$repo" "$stage"
git -C "$stage" checkout -B main
rsync -a --delete --exclude=.DS_Store assets/ "$stage/assets/"
cp index.html 404.html robots.txt sitemap.xml llms.txt favicon.ico site.webmanifest "$stage/"
# GitHub Pages needs CNAME for the custom domain: refuse to publish without it.
grep -qx 'saarthi.run' "$stage/CNAME" || { echo "CNAME missing or changed in saarthi-site; not publishing" >&2; exit 1; }
touch "$stage/.nojekyll"
git -C "$stage" add --all
if ! git -C "$stage" diff --cached --quiet; then
  git -C "$stage" commit -qm 'Publish Saarthi landing page'
  git -C "$stage" -c credential.helper= -c 'credential.helper=!gh auth git-credential' push origin main
fi
