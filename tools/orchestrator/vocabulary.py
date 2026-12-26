"""Words the phone page may no longer use, found without a pytest run.

python tools/orchestrator/vocabulary.py <worktree>
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path


def check(root: Path) -> int:
    """Print every retired word and return how many tests or files hold one."""

    sys.path.insert(0, str(root))
    sys.dont_write_bytecode = True
    import tests.review_gateway_service.test_vocabulary as words

    found = 0
    for name in dir(words):
        if name.startswith("test_"):
            try:
                getattr(words, name)()
            except AssertionError:
                print("FAIL", name)
                found += 1
    drafts = words._draft_words(words.load_pages())
    for path in sorted(words.STATIC_DIR.rglob("*.js")):
        if path.name == "labels.js" or words.AREA_DIR in path.parents:
            continue
        source = path.read_text(encoding="utf-8")
        for line, text in [*words._module_texts(source), *words._helper_nouns(source)]:
            word = words.retired_word(text)
            if word and not (path.parent == words.STATIC_DIR / "help" and text in drafts):
                print(path.relative_to(words.STATIC_DIR).as_posix(), line, word, "|", text[:200])
                found += 1
    for key, text in words._label_values(words.labels()):
        if words.retired_word(text):
            print("label", key, text[:160])
            found += 1
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("worktree", nargs="?", type=Path)
    args = parser.parse_args(argv)
    if args.worktree is None:
        parser.print_help()
        return 0
    return 1 if check(args.worktree.resolve()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
