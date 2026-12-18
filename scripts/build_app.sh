#!/usr/bin/env bash
# Build dist/Saarthi.app and dist/Saarthi.dmg from a clean checkout.
#
#   scripts/build_app.sh                      sign with a stable keychain identity if there is one
#                                             (scripts/signing.sh picks it), else ad hoc
#   scripts/build_app.sh --identity NAME      sign with another keychain identity (name or SHA-1)
#   scripts/build_app.sh --adhoc              force ad-hoc signing (permissions reset every build)
#   scripts/build_app.sh --skip-dmg           only the .app
#
# Later, for public distribution (TODO, untested: needs a paid Apple Developer account):
#   scripts/build_app.sh --developer-id "Developer ID Application: Your Name (TEAMID)" \
#                        --notarize PROFILE
# where PROFILE was saved once with:
#   xcrun notarytool store-credentials PROFILE --apple-id you@example.com --team-id TEAMID
#
# Needs: Apple Silicon, Xcode or the Command Line Tools (swift), curl, and internet access the
# first time (CPython download, PyPI). See docs/mac-app.md.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build/app"
DIST="$ROOT/dist"
APP="$DIST/Saarthi.app"
BUNDLE_ID="dev.saarthi.app"
PY_ID="dev.saarthi.python"   # the bundled interpreter's own identifier
DEV_IDENTITY_NAME="saarthi-dev"
# shellcheck source=scripts/signing.sh
source "$ROOT/scripts/signing.sh"

# Pinned relocatable CPython (https://github.com/astral-sh/python-build-standalone).
PY_RELEASE="20261215"
PY_VERSION="3.12.16"
PY_ASSET="cpython-${PY_VERSION}+${PY_RELEASE}-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_SHA256="608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_RELEASE}/${PY_ASSET}"

IDENTITY=""
DEVELOPER_ID=""
NOTARY_PROFILE=""
FORCE_ADHOC=0
SKIP_DMG=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --identity) IDENTITY="$2"; shift 2 ;;
    --adhoc) FORCE_ADHOC=1; shift ;;
    --developer-id) DEVELOPER_ID="$2"; shift 2 ;;
    --notarize) NOTARY_PROFILE="$2"; shift 2 ;;
    --skip-dmg) SKIP_DMG=1; shift ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
done

step() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

[[ "$(uname -s)" == "Darwin" ]] || die "This builds a macOS app; run it on a Mac."
[[ "$(uname -m)" == "arm64" ]] || die "Only Apple Silicon is supported for now (the bundled Python is arm64)."
command -v swift >/dev/null || die "swift not found. Install Xcode or run: xcode-select --install"
[[ -z "$NOTARY_PROFILE" || -n "$DEVELOPER_ID" ]] || die "--notarize needs --developer-id"

VERSION="$(sed -n 's/^__version__ *= *"\(.*\)"/\1/p' "$ROOT/saarthi/__init__.py")"
[[ -n "$VERSION" ]] || die "Couldn't read __version__ from saarthi/__init__.py"
BUILD_NUMBER="$(date +%Y%m%d%H%M)"

# ---------------------------------------------------------------------------- signing choice
TIMESTAMP="--timestamp=none"
if [[ -n "$DEVELOPER_ID" ]]; then
  IDENTITY="$DEVELOPER_ID"
  TIMESTAMP="--timestamp"
  SIGN_KIND="Developer ID"
elif [[ $FORCE_ADHOC -eq 1 ]]; then
  IDENTITY="-"
  SIGN_KIND="ad hoc"
elif [[ -n "$IDENTITY" ]]; then
  SIGN_KIND="identity \"$IDENTITY\""
else
  PICKED="$(pick_identity)"
  if [[ "$PICKED" != "-" ]]; then
    IDENTITY="${PICKED%%$'\t'*}"          # the SHA-1: unambiguous when two certificates share a name
    IDENTITY_NAME="${PICKED#*$'\t'}"
    SIGN_KIND="\"$IDENTITY_NAME\" ($IDENTITY)"
  elif security find-identity -p codesigning 2>/dev/null | grep -q "\"$DEV_IDENTITY_NAME\""; then
    # codesign refuses a certificate macOS doesn't trust ("no identity found").
    die "The \"$DEV_IDENTITY_NAME\" certificate exists but isn't trusted for code signing. In Keychain Access,
double-click it > Trust > Code Signing: Always Trust (docs/mac-app.md, step 4). Or build with --adhoc."
  else
    IDENTITY="-"
    SIGN_KIND="ad hoc"
  fi
fi
IDENTITY_NAME="${IDENTITY_NAME:-$IDENTITY}"
if [[ "$IDENTITY" == "-" ]]; then
  cat >&2 <<'WARN'

############################################################################################
#  WARNING: no stable signing identity, so this build is signed AD HOC.                    #
#  macOS will treat it as a brand-new app: Accessibility, Screen Recording, Automation and  #
#  Calendar permissions RESET and get asked again after every rebuild.                     #
#  Fix: an Apple Development certificate (Xcode > Settings > Accounts) or the self-signed  #
#  "saarthi-dev" one (docs/mac-app.md). docs/troubleshooting.md has the one-time cleanup.  #
############################################################################################
WARN
fi

# ---------------------------------------------------------------------------- 1. Swift
step "Building the Swift app (release, arm64)"
swift build -c release --arch arm64 --package-path "$ROOT/macapp"
BIN_DIR="$(swift build -c release --arch arm64 --package-path "$ROOT/macapp" --show-bin-path)"

step "Assembling $APP"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN_DIR/Saarthi" "$APP/Contents/MacOS/Saarthi"
printf 'APPL????' > "$APP/Contents/PkgInfo"
cp "$ROOT/macapp/Resources/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
cp -R "$ROOT/macapp/Resources/Mascot" "$APP/Contents/Resources/Mascot"   # one pose per state
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleDevelopmentRegion</key><string>en</string>
	<key>CFBundleExecutable</key><string>Saarthi</string>
	<key>CFBundleIconFile</key><string>AppIcon</string>
	<key>CFBundleIdentifier</key><string>${BUNDLE_ID}</string>
	<key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
	<key>CFBundleName</key><string>Saarthi</string>
	<key>CFBundleDisplayName</key><string>Saarthi</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>CFBundleShortVersionString</key><string>${VERSION}</string>
	<key>CFBundleVersion</key><string>${BUILD_NUMBER}</string>
	<key>LSMinimumSystemVersion</key><string>13.0</string>
	<key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
	<key>LSUIElement</key><true/>
	<key>NSHighResolutionCapable</key><true/>
	<key>NSAppleEventsUsageDescription</key>
	<string>Saarthi does the tasks you ask for in apps like Mail, Notes and Finder. Allow this once per app so it can work there without asking again.</string>
	<key>NSCalendarsFullAccessUsageDescription</key>
	<string>Saarthi adds, moves and finds calendar events when you ask it to, then shows them to you in Calendar.</string>
	<key>NSCalendarsUsageDescription</key>
	<string>Saarthi adds, moves and finds calendar events when you ask it to, then shows them to you in Calendar.</string>
	<key>NSMicrophoneUsageDescription</key>
	<string>Saarthi listens only while you hold its shortcut or mic button, or during a live call you start, so you can say a task, answer a safe approval, or say stop. Nothing is recorded to disk.</string>
	<key>NSDesktopFolderUsageDescription</key>
	<string>Saarthi finds and works with files on your Desktop when a task needs them.</string>
	<key>NSDocumentsFolderUsageDescription</key>
	<string>Saarthi finds and works with files in Documents when a task needs them.</string>
	<key>NSDownloadsFolderUsageDescription</key>
	<string>Saarthi finds and works with files in Downloads when a task needs them.</string>
	<key>NSSpeechRecognitionUsageDescription</key>
	<string>If you choose Apple's recognizer in Settings > Voice, Saarthi turns your speech into text on this Mac.</string>
	<key>NSHumanReadableCopyright</key><string>Saarthi ${VERSION}</string>
</dict>
</plist>
PLIST
plutil -lint "$APP/Contents/Info.plist" >/dev/null

# ---------------------------------------------------------------------------- 2. Python
step "Bundling CPython $PY_VERSION"
mkdir -p "$BUILD/cache"
TARBALL="$BUILD/cache/$PY_ASSET"
if [[ ! -f "$TARBALL" ]] || ! shasum -a 256 "$TARBALL" | grep -q "^$PY_SHA256 "; then
  rm -f "$TARBALL"
  curl -fL --retry 3 --progress-bar -o "$TARBALL.part" "$PY_URL"
  mv "$TARBALL.part" "$TARBALL"
fi
echo "$PY_SHA256  $TARBALL" | shasum -a 256 -c - >/dev/null || die "Checksum mismatch for $PY_ASSET"
RES="$APP/Contents/Resources"
tar -xzf "$TARBALL" -C "$RES"          # creates $RES/python
PY="$RES/python/bin/python3"
"$PY" -c 'import sys; assert sys.version_info[:2] == (3, 12)' || die "The bundled Python doesn't run."

step "Installing the Saarthi engine and its dependencies into the bundle"
# Install from a copy, so the checkout gets no build/ or egg-info directories.
SRC="$BUILD/src"
rm -rf "$SRC" && mkdir -p "$SRC"
cp -R "$ROOT/saarthi" "$ROOT/pyproject.toml" "$ROOT/README.md" "$SRC/"
find "$SRC" -name __pycache__ -type d -prune -exec rm -rf {} +
PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONNOUSERSITE=1 \
  "$PY" -I -m pip install --no-cache-dir --no-warn-script-location --quiet "$SRC" >"$BUILD/pip.log" 2>&1 \
  || { tail -30 "$BUILD/pip.log" >&2; die "pip install failed (full log: build/app/pip.log)."; }

step "Trimming and precompiling"
PYLIB="$RES/python/lib/python3.12"
rm -rf "$PYLIB/test" "$PYLIB/idlelib" "$PYLIB/turtledemo" "$PYLIB/ensurepip" \
       "$PYLIB/tkinter" "$PYLIB"/lib-dynload/_tkinter*.so \
       "$RES"/python/lib/tcl* "$RES"/python/lib/tk* "$RES"/python/lib/itcl* "$RES"/python/lib/thread* \
       "$RES/python/share" "$RES/python/include"
"$PY" -I -m pip uninstall -y --quiet pip >/dev/null 2>&1 || true
# PyAutoGUI pulls in MouseInfo (GPLv3+). Saarthi never uses it and PyAutoGUI runs without it,
# so leave it out: the app ships only permissively licensed code (THIRD_PARTY_NOTICES.md).
rm -rf "$PYLIB"/site-packages/mouseinfo "$PYLIB"/site-packages/mouseinfo-*.dist-info "$PYLIB"/site-packages/MouseInfo-*.dist-info
# The licences travel with the app.
cp "$ROOT/LICENSE" "$ROOT/THIRD_PARTY_NOTICES.md" "$RES/"
# Console scripts carry this build machine's absolute path in their #! line; the app doesn't use them.
find "$RES/python/bin" ! -type d ! -name 'python3*' ! -name python -delete
find "$RES/python/bin" -name 'python3*-config' -delete
find -L "$RES/python" -type l -delete   # links left pointing at removed files break strict signing
find "$RES/python" -name __pycache__ -type d -prune -exec rm -rf {} +
# unchecked-hash: the .pyc files stay valid whatever happens to file dates when the app is copied.
"$PY" -I -m compileall -q -j 0 --invalidation-mode unchecked-hash "$RES/python/lib" >/dev/null 2>&1

step "Checking the bundled engine imports"
"$PY" -I -B -c 'import saarthi.bridge, saarthi.pipeline, saarthi.overlay_client, saarthi.remote.server, openai, mss, pyautogui, AppKit, Quartz, ApplicationServices; import importlib.util as u; assert u.find_spec("mouseinfo") is None, "GPL MouseInfo still bundled"; print("imports ok")'

# ---------------------------------------------------------------------------- 3. sign
step "Signing ($SIGN_KIND)"
# Inside out: every Mach-O file in the bundled Python, then the app. (codesign --deep doesn't
# reach code under Contents/Resources, and can't give the Python binary its own entitlements.)
SIGN=(codesign --force --options runtime $TIMESTAMP -s "$IDENTITY")
# A requirement that every build of ours meets (bundle id + team), so macOS keeps the grants.
APP_REQ="$( [[ "$IDENTITY" == "-" ]] || designated_requirement "$BUNDLE_ID" "$IDENTITY_NAME")"
PY_REQ="$( [[ "$IDENTITY" == "-" ]] || designated_requirement "$PY_ID" "$IDENTITY_NAME")"
EXES=()
while IFS= read -r -d '' f; do
  if file -b "$f" | grep -q 'Mach-O'; then
    if file -b "$f" | grep -q 'executable'; then EXES+=("$f"); else "${SIGN[@]}" "$f" 2>/dev/null; fi
  fi
done < <(find "$RES/python" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -u+x \) -print0)
for f in "${EXES[@]}"; do
  "${SIGN[@]}" --identifier "$PY_ID" ${PY_REQ:+--requirements "$PY_REQ"} \
    --entitlements "$ROOT/macapp/Resources/python.entitlements" "$f"
done
"${SIGN[@]}" --identifier "$BUNDLE_ID" ${APP_REQ:+--requirements "$APP_REQ"} \
  --entitlements "$ROOT/macapp/Resources/app.entitlements" "$APP"
codesign --verify --strict --deep "$APP" || die "Signature check failed."

step "Smoke test: the signed engine starts and answers"
OUT="$(printf '{"cmd":"ping"}\n{"cmd":"quit"}\n' | env -i HOME="$HOME" SAARTHI_APP=1 SAARTHI_OVERLAY=0 \
        SAARTHI_RUNS="$BUILD/smoke-runs" "$PY" -I -B -m saarthi bridge 2>"$BUILD/smoke-stderr.txt" || true)"
echo "$OUT" | grep -q '"type": "ready"' && echo "$OUT" | grep -q '"type": "pong"' \
  || { cat "$BUILD/smoke-stderr.txt" >&2; die "The bundled engine didn't start."; }
echo "engine ok"

# ---------------------------------------------------------------------------- 4. dmg
if [[ $SKIP_DMG -eq 0 ]]; then
  step "Making dist/Saarthi.dmg"
  # Staged under the temp folder: macOS 15 blocks apps without "App Management" permission (your
  # terminal, VS Code) from writing into a signed .app bundle elsewhere in your home folder.
  STAGE="$(mktemp -d "${TMPDIR:-/tmp}/saarthi-dmg.XXXXXX")"
  trap 'rm -rf "$STAGE"' EXIT
  rm -f "$DIST/Saarthi.dmg"
  ditto "$APP" "$STAGE/Saarthi.app"
  ln -s /Applications "$STAGE/Applications"
  hdiutil create -quiet -volname "Saarthi" -srcfolder "$STAGE" -ov -format UDZO "$DIST/Saarthi.dmg"
  [[ "$IDENTITY" == "-" ]] || codesign --force $TIMESTAMP -s "$IDENTITY" "$DIST/Saarthi.dmg"
fi

# ---------------------------------------------------------------------------- 5. notarize (later)
if [[ -n "$NOTARY_PROFILE" ]]; then
  # TODO(developer-id): untested until there is an Apple Developer account. Notarization needs
  # Developer ID signing with a secure timestamp (done above) and the hardened runtime (on).
  step "Notarizing with notarytool (profile $NOTARY_PROFILE)"
  xcrun notarytool submit "$DIST/Saarthi.dmg" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$DIST/Saarthi.dmg"
  xcrun stapler staple "$APP"
fi

step "Done"
du -sh "$APP" | awk '{print "  " $2 "  (" $1 ")"}'
[[ $SKIP_DMG -eq 1 ]] || du -sh "$DIST/Saarthi.dmg" | awk '{print "  " $2 "  (" $1 ")"}'
if [[ "$IDENTITY" == "-" ]]; then
  cat <<'WARN'

WARNING: signed AD HOC. Every permission (Accessibility, Screen Recording, Automation, Calendar)
resets with each rebuild. See the warning at the top of this build and docs/troubleshooting.md.
WARN
else
  echo
  echo "Signed with $SIGN_KIND. Permissions you already gave carry over to this build."
  codesign -d -r- "$APP" 2>&1 | sed -n 's/^designated => /  requirement: /p'
fi
