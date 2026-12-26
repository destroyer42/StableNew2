"""Two rules that are cheap to check before a push: who may build an NJR, and no model family in the compiler.

python tools/orchestrator/guard.py <worktree>
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
from collections.abc import Sequence
from pathlib import Path

GUARD_TEST = "tests/system/test_njr_construction_guard.py"
COMPILER = "src/pipeline/njr_compiler.py"
FAMILY_WORDS = re.compile(r"(?i)z_?image|klein|flux|sdxl|sd15|animatediff|qwen|hunyuan|wan2|ltx")


def check(root: Path) -> int:
    sys.path.insert(0, str(root))
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("njr_guard", root / GUARD_TEST)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["njr_guard"] = module
    spec.loader.exec_module(module)
    module.test_no_unlisted_njr_construction_or_re_identification_site()
    print("guard ok")
    words = FAMILY_WORDS.findall((root / COMPILER).read_text(encoding="utf-8"))
    print("family words in the compiler:", words or "none")
    return 1 if words else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("worktree", nargs="?", type=Path)
    args = parser.parse_args(argv)
    if args.worktree is None:
        parser.print_help()
        return 0
    return check(args.worktree.resolve())


if __name__ == "__main__":
    raise SystemExit(main())
