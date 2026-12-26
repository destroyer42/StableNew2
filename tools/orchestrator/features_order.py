"""After merging main: does the health feature list in test_sync_api still match phone_contract's order?

python tools/orchestrator/features_order.py <branch> [<branch> ...]
"""

from __future__ import annotations

import argparse
import ast
import subprocess
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "services/review_gateway/review_gateway/phone_contract.py"
TEST = "tests/review_gateway_service/test_sync_api.py"
TEST_NAME = "test_health_names_the_contract_version_and_its_features"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, encoding="utf-8"
    ).stdout


def features(source: str) -> list[str]:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if any(getattr(target, "id", "") == "FEATURES" for target in targets):
            return [str(i.value) for i in ast.walk(value) if isinstance(i, ast.Constant)]
    raise SystemExit("no FEATURES")


def expected(source: str) -> list[str]:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == TEST_NAME:
            for part in ast.walk(node):
                if not isinstance(part, ast.Dict):
                    continue
                for key, value in zip(part.keys, part.values, strict=True):
                    if getattr(key, "value", "") == "features" and isinstance(value, ast.List):
                        return [str(getattr(item, "value", "")) for item in value.elts]
    raise SystemExit("no list")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("branches", nargs="*")
    parser.add_argument("--repo-dir", type=Path, default=ROOT)
    parser.add_argument("--base", default="origin/main")
    args = parser.parse_args(argv)
    if not args.branches:
        parser.print_help()
        return 0
    different = 0
    for branch in args.branches:
        merged = _git(args.repo_dir, "merge-tree", "--write-tree", args.base, branch)
        if not merged:
            raise SystemExit(f"cannot merge {branch}: does it exist?")
        tree = merged.splitlines()[0]
        have = features(_git(args.repo_dir, "show", f"{tree}:{CONTRACT}"))
        want = expected(_git(args.repo_dir, "show", f"{tree}:{TEST}"))
        if have == want:
            print("same     ", branch, len(have))
            continue
        different += 1
        pairs = zip(have, want, strict=False)
        first = next((i for i, (a, b) in enumerate(pairs) if a != b), min(len(have), len(want)))
        print("DIFFERENT", branch, "code", have[first : first + 4], "test", want[first : first + 4])
    return 1 if different else 0


if __name__ == "__main__":
    raise SystemExit(main())
