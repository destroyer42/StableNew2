"""The help pages in ``help/``: build the phone's copy, or check them.

python tools/help_wiki.py build    # write static/help/*.js and the list in help/README.md, then check
python tools/help_wiki.py check    # exit 1 and print each problem
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.help_wiki import build, checks  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build or check the help pages in help/.")
    parser.add_argument("command", choices=("build", "check"))
    if parser.parse_args(argv).command == "build":
        build.build()
    found = checks.all_problems()
    for line in found:
        print(line)
    print(f"help pages: {len(found)} problem(s)" if found else "help pages: OK")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
