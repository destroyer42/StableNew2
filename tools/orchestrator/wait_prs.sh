#!/bin/bash
usage() {
  cat <<'TXT'
usage: wait_prs.sh <pull request number> [...]
Ends when one of them is merged, closed, conflicting or has a failed check, or after 55 minutes.
Run it as a background command. Environment: STABLENEW_REPO, STABLENEW_GH_ACCOUNT.
TXT
}
[ $# -gt 0 ] && [ "$1" != "--help" ] || { usage; exit 0; }
. "$(dirname "${BASH_SOURCE[0]}")/gh_env.sh"
end=$((SECONDS+3300))
while [ $SECONDS -lt $end ]; do
  out=""
  for n in "$@"; do
    l=$(gh pr view "$n" --repo "$REPO" --json number,state,mergeable,statusCheckRollup --jq '"\(.number) \(.state) \(.mergeable) bad=\([.statusCheckRollup[]|select(.name!="pr-evidence")|select((.conclusion//"")|test("FAILURE|TIMED_OUT"))|.name]|join(","))"' 2>/dev/null)
    case "$l" in *MERGED*|*CLOSED*|*CONFLICTING*|*bad=?*) out="$out$l
";; esac
  done
  [ -n "$out" ] && { printf "%s" "$out"; exit 0; }
  sleep 60
done
echo "nothing changed in 55 minutes"
