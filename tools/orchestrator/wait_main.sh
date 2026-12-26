#!/bin/bash
usage() {
  cat <<'TXT'
usage: wait_main.sh <run id>
Ends when a CI run on main newer than <run id> has succeeded or failed (a replaced run does not count),
or after 5 hours. Run it as a background command.
Environment: STABLENEW_REPO, STABLENEW_GH_ACCOUNT, STABLENEW_WORKFLOW (default "StableNew CI").
TXT
}
[ $# -eq 1 ] && [ "$1" != "--help" ] || { usage; exit 0; }
case "$1" in *[!0-9]*) usage; exit 2;; esac
. "$(dirname "${BASH_SOURCE[0]}")/gh_env.sh"
end=$((SECONDS+18000))
while [ $SECONDS -lt $end ]; do
  out=$(gh run list --repo "$REPO" --branch main --workflow "${STABLENEW_WORKFLOW:-StableNew CI}" --limit 12 --json databaseId,conclusion,headSha \
    --jq ".[]|select(.databaseId>$1)|select(.conclusion==\"success\" or .conclusion==\"failure\")|\"\(.databaseId) \(.conclusion) \(.headSha)\"" 2>/dev/null)
  [ -n "$out" ] && { echo "$out"; exit 0; }
  sleep 60
done
echo "nothing finished in 5 hours"
