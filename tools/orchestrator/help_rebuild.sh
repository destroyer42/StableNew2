#!/bin/bash
usage() {
  cat <<'TXT'
usage: help_rebuild.sh        (in a worktree in the middle of a merge)
When the only conflicts left are generated help files: keeps ours, rebuilds the help and stages it.
Does nothing when nothing is in conflict. Environment: STABLENEW_PYTHON (default: python).
TXT
}
[ $# -eq 0 ] || { usage; exit 0; }
conflicts="$(git diff --name-only --diff-filter=U 2>/dev/null)"
[ -n "$conflicts" ] || { usage; exit 0; }
export PYTHONPATH=. PYTHONIOENCODING=utf-8
PY="${STABLENEW_PYTHON:-python}"
generated='^(help/README\.md|services/review_gateway/review_gateway/static/help/.*\.js)$'
other="$(grep -vE "$generated" <<<"$conflicts")"
[ -z "$other" ] || { echo "STILL IN CONFLICT:"; echo "$other"; exit 1; }
while read -r f; do git checkout --ours -- "$f"; done <<<"$conflicts"
"$PY" -B tools/help_wiki.py build | tail -1
"$PY" -B tools/help_wiki.py gaps | tail -1
"$PY" -B tools/help_wiki.py check | tail -1
git add -A help services/review_gateway/review_gateway/static/help
