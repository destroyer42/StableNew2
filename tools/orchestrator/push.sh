#!/bin/bash
usage() {
  cat <<'TXT'
usage: push.sh <worktree> <branch> <message file>
Commits the changed tracked files and pushes HEAD to <branch>. Refuses main; never forces.
Environment: STABLENEW_REPO (owner/name, default: origin), STABLENEW_GH_ACCOUNT (gh account to push as).
TXT
}
[ $# -eq 3 ] && [ "$1" != "--help" ] || { usage; exit 0; }
case "$2" in main|master|*:*|+*|-*|refs/*) echo "refused: branch '$2'"; exit 2;; esac
message="$(realpath "$3")" || exit 1
. "$(dirname "${BASH_SOURCE[0]}")/gh_env.sh"
cd "$1" || exit 1
git add -u && git commit -q -F "$message" || exit 1
if [ -n "${GH_TOKEN:-}" ]; then
  git -c credential.helper= -c credential.helper='!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f' \
    push -q "https://github.com/$REPO.git" "HEAD:refs/heads/$2" || exit 1
else
  git push -q origin "HEAD:refs/heads/$2" || exit 1
fi
git rev-parse HEAD
git status --short | head -3
