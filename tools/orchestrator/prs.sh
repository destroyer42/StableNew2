#!/bin/bash
usage() {
  cat <<'TXT'
usage: prs.sh [<pull request number> ...]
One line for each number (state, mergeable, head, merge commit, auto-merge, unfinished and failed checks),
then the list of open pull requests. Read only.
Environment: STABLENEW_REPO, STABLENEW_GH_ACCOUNT.
TXT
}
[ "${1:-}" != "--help" ] || { usage; exit 0; }
. "$(dirname "${BASH_SOURCE[0]}")/gh_env.sh"
for n in "$@"; do
  gh pr view "$n" --repo "$REPO" --json number,state,mergeable,headRefOid,mergeCommit,autoMergeRequest,statusCheckRollup \
    --jq '"\(.number) \(.state) \(.mergeable) \(.headRefOid[0:9]) m=\(.mergeCommit.oid[0:9]) auto=\(.autoMergeRequest!=null) open=\([.statusCheckRollup[]|select(.status!="COMPLETED")|.name]|join("/")) red=\([.statusCheckRollup[]|select(.conclusion=="FAILURE")|"\(.name) \(.detailsUrl)"]|join(","))"' &
done
wait
gh pr list --repo "$REPO" --state open --limit 50 --json number,headRefName --jq '.[]|"\(.number) \(.headRefName)"'
date
