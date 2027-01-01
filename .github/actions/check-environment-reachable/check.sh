#!/usr/bin/env bash
# Fails when no HTTP response arrives from the environment named by TARGET_ENV.
set -euo pipefail

# Keep these URLs identical to playwright.config.ts and bruno/environments/*.bru.
case "${TARGET_ENV:-}" in
  staging) target_url="https://stage.orwellstat.hubertgajewski.com" ;;
  production) target_url="https://orwellstat.hubertgajewski.com" ;;
  *)
    echo "::error title=Unknown environment::ENV is '${TARGET_ENV:-}'; expected staging or production."
    exit 1
    ;;
esac

# Worst case: 3 attempts x 15 s + 2 pauses x 5 s = 55 s.
for attempt in 1 2 3; do
  # --disable and --noproxy ignore a self-hosted runner's ~/.curlrc and proxy variables, which
  # could add credentials or output, or send the request to another host.
  # A received status counts as reachable even if curl then fails, e.g. on a stalled body.
  status=$(curl --disable --noproxy '*' --silent --show-error --output /dev/null \
    --write-out '%{http_code}' --connect-timeout 10 --max-time 15 "$target_url") || true
  if [[ "$status" =~ ^[1-5][0-9][0-9]$ ]]; then
    echo "${target_url} answered with HTTP ${status}."
    exit 0
  fi
  echo "Attempt ${attempt} of 3: no response from ${target_url}."
  if [ "$attempt" -lt 3 ]; then sleep 5; fi
done

echo "::error title=Environment unreachable::No response from ${target_url}. Re-run the failed jobs to get a new runner."
exit 1
