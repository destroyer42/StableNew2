"""The merge base of this checkout, for the checks that compare with it (as ``tools/ci/doc_budget.py`` does)."""

from __future__ import annotations

import io
import subprocess
import tarfile
from collections.abc import Iterable
from pathlib import Path


def _git(root: Path, *args: str) -> bytes | None:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    return done.stdout if done.returncode == 0 else None


def _line(root: Path, *args: str) -> str:
    return (_git(root, *args) or b"").decode("utf-8", "replace").strip()


def merge_base(root: Path) -> str:
    """The commit to compare with. Empty outside a checkout and in a shallow one: there is nothing to compare."""

    top = _line(root, "rev-parse", "--show-toplevel")
    if not top or Path(top).resolve() != root.resolve():
        return ""
    refs = (_line(root, "merge-base", "HEAD", ref) for ref in ("origin/main", "main"))
    found = next(filter(None, refs), "")
    if found and found == _line(root, "rev-parse", "HEAD"):
        if not _line(root, "status", "--porcelain"):
            # On main itself the last commit is the change.
            return _line(root, "rev-parse", "--verify", "--quiet", "HEAD^")
    return found


def text_at(root: Path, commit: str, name: str) -> str | None:
    found = _git(root, "show", f"{commit}:{name}")
    return None if found is None else found.decode("utf-8")


def sizes_at(root: Path, commit: str, folder: str) -> dict[str, int]:
    found = {}
    for row in _line(root, "ls-tree", "-r", "-l", commit, "--", folder).splitlines():
        about, name = row.split("\t", 1)
        found[name] = int(about.split()[3])
    return found


def unpack(root: Path, commit: str, folders: Iterable[str], target: Path) -> None:
    """Writes these folders as they were at ``commit`` under ``target``."""

    there = [one for one in folders if _git(root, "cat-file", "-e", f"{commit}:{one}") is not None]
    packed = _git(root, "archive", "--format=tar", commit, "--", *there) if there else None
    if packed:
        with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
            archive.extractall(target, filter="data")
