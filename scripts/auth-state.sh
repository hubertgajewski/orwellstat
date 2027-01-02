#!/usr/bin/env bash
# Shares the saved login state between CI jobs in encrypted form and masks its cookies in logs.
#
# Usage: scripts/auth-state.sh encrypt|decrypt|mask
# encrypt and decrypt read the key from AUTH_STATE_KEY.
set -euo pipefail

cd "$(dirname "$0")/../playwright/typescript"

archive=auth-state.enc
files=(populated.json empty.json metadata.json)
cipher=(openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -pass env:AUTH_STATE_KEY)

case "${1:-}" in
  encrypt)
    rm -f "$archive"
    if [ -z "${AUTH_STATE_KEY:-}" ]; then
      echo "::warning title=Login state not shared::AUTH_STATE_KEY is not set, so every test job logs in by itself. See docs/CONFIGURATION.md."
      exit 0
    fi
    tar -cf - -C .auth "${files[@]}" | "${cipher[@]}" -salt -out "$archive"
    ;;

  decrypt)
    # Always succeeds: without .auth, the workflow's next step makes the job log in by itself.
    partial=.auth.partial
    rm -rf .auth "$partial"
    if [ ! -f "$archive" ]; then
      echo "No shared login state was downloaded."
      exit 0
    fi
    mkdir "$partial"
    # A wrong key can occasionally decrypt to garbage without an error, so check the files too.
    if "${cipher[@]}" -d -in "$archive" 2>/dev/null | tar -xf - -C "$partial" "${files[@]}" 2>/dev/null &&
      (cd "$partial" && jq -e . "${files[@]}" >/dev/null 2>&1); then
      mv "$partial" .auth
    else
      rm -rf "$partial"
      echo "::warning title=Login state not usable::Could not decrypt the shared login state, so this job logs in by itself. Check AUTH_STATE_KEY."
    fi
    ;;

  mask)
    # Playwright prints request headers when an API request fails.
    for file in .auth/populated.json .auth/empty.json; do
      if ! jq -er '.cookies[] | select(.name == "PHPSESSID" and (.value // "") != "") | "::add-mask::" + .value' "$file" 2>/dev/null; then
        echo "::error title=Cannot mask session cookie::No PHPSESSID cookie found in ${file}."
        exit 1
      fi
    done
    ;;

  *)
    echo "Usage: $0 encrypt|decrypt|mask" >&2
    exit 2
    ;;
esac
