# Sourced by the shell scripts here. Sets REPO, and GH_TOKEN for this process only when
# STABLENEW_GH_ACCOUNT names a logged-in gh account (never printed, never switches accounts).
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="${STABLENEW_REPO:-$(git -C "$here" remote get-url origin | sed -E 's#^.*github\.com[:/]##; s#\.git$##')}"
if [ -n "${STABLENEW_GH_ACCOUNT:-}" ]; then
  GH_TOKEN="$(gh auth token --user "$STABLENEW_GH_ACCOUNT")" || exit 1
  export GH_TOKEN
fi
