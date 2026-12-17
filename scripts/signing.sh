# Sourced by scripts/build_app.sh (and tests/test_signing.py): which keychain identity signs Saarthi.
#
# macOS ties Accessibility, Screen Recording, Automation and Calendar permission to the app's
# designated requirement. An ad-hoc signature's requirement is the exact code hash, so every
# rebuild looks like a new app and every permission is asked again. A real certificate gives a
# requirement that survives rebuilds ("this bundle id, signed by this team").

# The preferred identity: "Apple Development: Dikshant Rajput (82B8AZUCZ6)". Override with
# SAARTHI_SIGN_SHA1, or pass --identity / --adhoc to build_app.sh.
PREFERRED_SHA1="${SAARTHI_SIGN_SHA1:-9628493BE2C2AA63333D97EFD885E9A7D2D00842}"

# Prints "SHA1<TAB>name" of the identity to sign with, or "-" for ad hoc.
# Only valid identities (security's -v list) count. One whose name holds an email address is
# skipped: Xcode makes those for a personal Apple ID, and they change when it renews them.
pick_identity() {
  local list line sha name
  list="$(security find-identity -v -p codesigning 2>/dev/null || true)"
  # lines look like:   2) 9628...0842 "Apple Development: Dikshant Rajput (82B8AZUCZ6)"
  while IFS= read -r line; do
    [[ "$line" =~ ^[[:space:]]*[0-9]+\)[[:space:]]+([0-9A-Fa-f]{40})[[:space:]]+\"(.*)\"[[:space:]]*$ ]] || continue
    sha="${BASH_REMATCH[1]}"
    name="${BASH_REMATCH[2]}"
    if [[ "$(printf '%s' "$sha" | tr '[:lower:]' '[:upper:]')" == "$(printf '%s' "$PREFERRED_SHA1" | tr '[:lower:]' '[:upper:]')" ]]; then
      printf '%s\t%s\n' "$sha" "$name"
      return 0
    fi
  done <<< "$list"
  while IFS= read -r line; do
    [[ "$line" =~ ^[[:space:]]*[0-9]+\)[[:space:]]+([0-9A-Fa-f]{40})[[:space:]]+\"(.*)\"[[:space:]]*$ ]] || continue
    sha="${BASH_REMATCH[1]}"
    name="${BASH_REMATCH[2]}"
    [[ "$name" =~ [A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]+ ]] && continue
    printf '%s\t%s\n' "$sha" "$name"
    return 0
  done <<< "$list"
  printf -- '-\n'
}

# The team (subject OU) of an Apple-issued certificate, or nothing for a self-signed one.
team_of() {
  local name="$1"
  security find-certificate -c "$name" -p 2>/dev/null \
    | openssl x509 -noout -subject -nameopt multiline 2>/dev/null \
    | sed -n 's/^ *organizationalUnitName *= *//p' | head -1 || true
}

# The designated requirement for code signed as $1 (identifier) by identity $2 (name): bundle id
# plus team, so any build of ours satisfies it. Empty means "codesign's default" (self-signed:
# the certificate itself, which is just as stable while the certificate lasts).
designated_requirement() {
  local ident="$1" name="$2" team
  team="$(team_of "$name")"
  [[ -n "$team" ]] || return 0
  printf '=designated => identifier "%s" and anchor apple generic and certificate leaf[subject.OU] = "%s"' \
    "$ident" "$team"
}
