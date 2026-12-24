"""The help pages in ``help/``: build the phone's copy, check them, or shorten the list of what has no help yet.

python tools/help_wiki.py build    # write static/help/*.js and the list in help/README.md, then check
python tools/help_wiki.py check    # exit 1 and print each problem
python tools/help_wiki.py gaps     # take what has help now out of help/gaps.json, then check
python tools/help_wiki.py links    # ask the outside addresses whether they still work (network; no pull request runs it)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.help_wiki import build, checks, gaps, links  # noqa: E402
from src.help_wiki.pages import load_pages  # noqa: E402


def _links() -> int:
    broken, unsure = links.check(load_pages())
    for line in unsure:
        print(f"could not be checked: {line}")
    for line in broken:
        print(f"broken: {line}")
    print(f"outside links: {len(broken)} broken, {len(unsure)} not checked")
    return 1 if broken else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build or check the help pages in help/.")
    parser.add_argument("command", choices=("build", "check", "gaps", "links"))
    command = parser.parse_args(argv).command
    if command == "links":
        return _links()
    if command == "build":
        build.build()
    if command == "gaps":
        gaps.rewrite()
    found = checks.all_problems()
    for line in found:
        print(line)
    if note := checks.size_note():
        print(note)
    print(f"help pages: {len(found)} problem(s)" if found else "help pages: OK")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
