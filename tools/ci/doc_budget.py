"""Byte budgets for the live documentation, so it is condensed instead of only growing (docs/DOC_BUDGET.md).

Caps, per-file records, frozen files and the total budget live in ``docs/doc_budget.json``; sizes are counted with LF line
endings so every platform agrees. Changes to the records and caps are judged against the merge base with ``origin/main``.
There is no skip flag and no skip label. Standard library only: ``tools/ci/ci_truth.py`` runs it under system Python.

    python tools/ci/doc_budget.py                       # check; exit 1 and print each problem
    python tools/ci/doc_budget.py --record docs/x.md    # record a new, removed or condensed file's real size
    python tools/ci/doc_budget.py --hook                # Claude Code PreToolUse (Edit/Write) JSON on stdin; exit 2 blocks
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
CONFIG = "docs/doc_budget.json"
GUIDE = "docs/DOC_BUDGET.md"
STATUS = "STATUS.md"
TASK_MAP = "docs/CODEX_MAP.md"
ARCHIVE = "docs/archive/"
LISTED = ("docs", "AGENTS.md", STATUS)
PROSE_SUFFIXES = (".md", ".rst", ".txt")
#: A file may grow this much past its record (a quarter, or 8 KB when that is less) before it must be condensed.
GROWTH_DIVISOR = 4
GROWTH_BYTES = 8192
#: A record may rise only after a real condensation: within 70% of the cap and at least 10% smaller than on the base.
CONDENSED_PERCENT = 70
SHRUNK_PERCENT = 90
CAP_KINDS = ("status", "task_map", "subsystem", "work_package", "work_package_done", "runbook")
_STATUS_LINE = re.compile(rb"^Status: (open|closed|parked|retired)[ \t]*$", re.MULTILINE)
_LINK = re.compile(r"\]\(\s*<?([^)#>\s]+)")
_DOC_PATH = re.compile(r"docs/[\w./-]+\.(?:md|rst|txt)")


class Base(NamedTuple):
    """The documentation as it was on the base commit."""

    sizes: dict[str, int]
    blobs: dict[str, str]
    config: dict[str, Any] | None


def normalized(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def is_prose(rel: str) -> bool:
    return rel.lower().endswith(PROSE_SUFFIXES)


def is_live(rel: str) -> bool:
    if rel in ("AGENTS.md", STATUS):
        return True
    return rel.startswith("docs/") and not rel.startswith(ARCHIVE) and is_prose(rel)


def kind_of(rel: str) -> str | None:
    if rel == STATUS:
        return "status"
    if rel == TASK_MAP:
        return "task_map"
    if rel.endswith(".md"):
        for prefix, kind in (
            ("docs/Subsystems/", "subsystem"),
            ("docs/work_packages/", "work_package"),
            ("docs/runbooks/", "runbook"),
        ):
            if rel.startswith(prefix):
                return kind
    return None


def work_package_status(data: bytes) -> str | None:
    """The one ``Status: open|closed|parked|retired`` line, or None when there is not exactly one."""

    found = _STATUS_LINE.findall(data)
    return found[0].decode("ascii") if len(found) == 1 else None


def cap_key(rel: str, data: bytes) -> str | None:
    kind = kind_of(rel)
    if kind == "work_package" and work_package_status(data) not in (None, "open"):
        return "work_package_done"
    return kind


def allowance(record: int) -> int:
    return record + min(record // GROWTH_DIVISOR, GROWTH_BYTES)


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    return result.stdout.decode("utf-8", "replace") if result.returncode == 0 else None


def _is_checkout(root: Path) -> bool:
    top = _git(root, "rev-parse", "--show-toplevel")
    return top is not None and Path(top.strip()).resolve() == root.resolve()


def documentation_files(root: Path) -> list[str]:
    if _is_checkout(root):
        listing = _git(
            root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *LISTED
        )
        names = (listing or "").split("\0")
    else:
        names = [path.relative_to(root).as_posix() for path in (root / "docs").rglob("*")]
        names += ["AGENTS.md", STATUS]
    return sorted({name for name in names if name and (root / name).is_file()})


def load_base(root: Path) -> tuple[Base | None, str | None]:
    """(base, problem). Outside a checkout, or in a shallow CI job, there is nothing to compare and no problem."""

    if not _is_checkout(root):
        return None, None
    shallow = (_git(root, "rev-parse", "--is-shallow-repository") or "").strip() == "true"
    sha = None
    for ref in ("origin/main", "main"):
        found = _git(root, "merge-base", "HEAD", ref)
        if found:
            sha = found.strip()
            break
    if sha is not None and sha == (_git(root, "rev-parse", "HEAD") or "").strip():
        if not (_git(root, "status", "--porcelain", "--", *LISTED) or "").strip():
            parent = _git(root, "rev-parse", "--verify", "--quiet", "HEAD^")
            sha = parent.strip() if parent else (None if shallow else sha)
    tree = _git(root, "ls-tree", "-r", "-l", "-z", sha, "--", *LISTED) if sha else None
    if tree is None:
        if shallow:
            return None, None
        return None, "cannot compare with the base: fetch origin/main (full history)"
    sizes: dict[str, int] = {}
    blobs: dict[str, str] = {}
    for entry in filter(None, tree.split("\0")):
        meta, name = entry.split("\t", 1)
        fields = meta.split()
        if fields[1] == "blob":
            blobs[name], sizes[name] = fields[2], int(fields[3])
    config = None
    if CONFIG in blobs:
        try:
            config = json.loads(_git(root, "cat-file", "blob", blobs[CONFIG]) or "")
        except ValueError:
            return None, f"{CONFIG} on the base is not valid JSON"
    return Base(sizes, blobs, config), None


def _config_shape_problems(config: object) -> list[str]:
    if not isinstance(config, dict):
        return [f"{CONFIG} must be a JSON object"]
    caps, records = config.get("caps"), config.get("records")
    valid = (
        isinstance(caps, dict)
        and all(isinstance(caps.get(key), int) for key in CAP_KINDS)
        and isinstance(records, dict)
        and all(isinstance(value, int) for value in records.values())
        and isinstance(config.get("line_bytes"), int)
        and isinstance(config.get("total_budget"), int)
        and isinstance(config.get("frozen"), list)
        and isinstance(config.get("owner_approved"), list)
    )
    return (
        []
        if valid
        else [
            f"{CONFIG} needs caps {list(CAP_KINDS)}, line_bytes, total_budget, records, frozen, owner_approved"
        ]
    )


def _approved(config: dict[str, Any], before: dict[str, Any], item: str, value: int | None) -> bool:
    """A new owner_approved entry that names this item and value, the PR and the owner's own words."""

    for entry in config["owner_approved"]:
        if (
            isinstance(entry, dict)
            and entry not in before["owner_approved"]
            and entry.get("item") == item
            and (value is None or entry.get("value") == value)
            and re.fullmatch(r"#\d+", str(entry.get("pr", "")))
            and len(str(entry.get("words", "")).strip()) >= 10
        ):
            return True
    return False


def _raise_problems(config: dict[str, Any], before: dict[str, Any]) -> list[str]:
    limits = [(f"caps.{key}", config["caps"][key], before["caps"][key]) for key in CAP_KINDS]
    limits += [(key, config[key], before[key]) for key in ("line_bytes", "total_budget")]
    problems = [
        f"{CONFIG} raises {item} from {old} to {new}: only the owner can (an owner_approved entry with item, value, pr, words)"
        for item, new, old in limits
        if new > old and not _approved(config, before, item, new)
    ]
    problems += [
        f"{CONFIG} freezes {rel}, which was not frozen: condense it, or add the owner's owner_approved entry"
        for rel in sorted(set(config["frozen"]) - set(before["frozen"]))
        if not _approved(config, before, f"frozen:{rel}", None)
    ]
    return problems


def _file_problems(rel: str, data: bytes, config: dict[str, Any], base: Base | None) -> list[str]:
    size = len(data)
    key = cap_key(rel, data)
    assert key is not None
    cap = config["caps"][key]
    record = config["records"].get(rel)
    frozen = rel in config["frozen"]
    problems: list[str] = []
    if kind_of(rel) == "work_package" and work_package_status(data) is None:
        problems.append(
            f"{rel} needs exactly one line `Status: open`, `closed`, `parked` or `retired`"
        )
    if kind_of(rel) in ("status", "task_map"):
        for number, line in enumerate(data.split(b"\n"), start=1):
            if len(line) > config["line_bytes"]:
                problems.append(
                    f"{rel} line {number} is {len(line)} bytes; the cap is {config['line_bytes']}"
                )
    if record is None:
        return [
            *problems,
            f"{rel} has no record in {CONFIG} (run: python tools/ci/doc_budget.py --record {rel})",
        ]

    before = base.config if base else None
    old_record = before["records"].get(rel) if before else None
    old_size = base.sizes.get(rel) if base else None
    if base is not None and old_record != record:
        if record != size:
            problems.append(
                f"{rel} record {record} is not its real size {size}; a record is only written as the real size"
            )
        if old_record is not None and record > old_record:
            shrunk = old_size is not None and size * 100 <= old_size * SHRUNK_PERCENT
            if not shrunk or size * 100 > cap * CONDENSED_PERCENT:
                problems.append(
                    f"{rel} record rose from {old_record} to {record} without a condensation (at least "
                    f"{100 - SHRUNK_PERCENT}% smaller than on the base and within {CONDENSED_PERCENT}% of the {cap} cap)"
                )
    if before and rel in before["frozen"] and not frozen and size * 100 > cap * CONDENSED_PERCENT:
        problems.append(
            f"{rel} may leave the frozen list only at {CONDENSED_PERCENT}% of its {cap} cap or less; it is {size}"
        )

    if frozen:
        limit = record if before is None or old_size is None else min(record, old_size)
        if size > limit:
            problems.append(
                f"{rel} is frozen over its {cap} cap and grew to {size} from {limit}: condense it ({GUIDE})"
            )
    elif size >= cap:
        problems.append(
            f"{rel} is {size} bytes and has reached its {cap} cap: condense it to {cap * CONDENSED_PERCENT // 100} ({GUIDE})"
        )
    elif record >= cap:
        problems.append(f"{rel} record {record} is not under its {cap} cap; record the real size")
    elif size > allowance(record):
        problems.append(
            f"{rel} is {size} bytes, past the {allowance(record)} allowed over its record {record}: "
            f"read the whole file and condense it ({GUIDE})"
        )
    return problems


def _linked(root: Path, files: Sequence[str]) -> set[str]:
    """Every documentation path linked or named by the task map or a subsystem document."""

    linked: set[str] = set()
    for rel in files:
        if rel != TASK_MAP and not (rel.startswith("docs/Subsystems/") and rel.endswith(".md")):
            continue
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
        found = set(_DOC_PATH.findall(text))
        for target in _LINK.findall(text):
            found.add(
                os.path.normpath(os.path.join(os.path.dirname(rel), target)).replace("\\", "/")
            )
        linked |= found - {rel}
    return linked


def problems(root: Path = ROOT, base: Base | None = None) -> list[str]:
    """Every budget violation. ``base`` is looked up from git when it is not given."""

    try:
        config = json.loads((root / CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [f"{CONFIG} is missing or is not valid JSON"]
    found = _config_shape_problems(config)
    if found:
        return found
    if base is None:
        base, unresolved = load_base(root)
        found.extend([unresolved] if unresolved else [])
    before = base.config if base else None
    if before is not None:
        found.extend(_raise_problems(config, before))

    files = documentation_files(root)
    contents = {rel: normalized((root / rel).read_bytes()) for rel in files if is_prose(rel)}
    for rel, data in contents.items():
        if is_live(rel) and kind_of(rel):
            found.extend(_file_problems(rel, data, config, base))
    governed = {rel for rel in contents if is_live(rel) and kind_of(rel)}
    for rel in sorted((set(config["records"]) | set(config["frozen"])) - governed):
        found.append(
            f"{CONFIG} lists {rel}, which is not a governed file (run: python tools/ci/doc_budget.py --record {rel})"
        )

    total = sum(len(data) for rel, data in contents.items() if is_live(rel))
    if total > config["total_budget"]:
        found.append(
            f"live documentation is {total} bytes, over the total budget {config['total_budget']} by "
            f"{total - config['total_budget']}: remove or condense live text; moving it to another live document does not help"
        )
    if base is not None:
        linked = _linked(root, files)
        for rel in contents:
            if is_live(rel) and rel.endswith(".md") and rel not in base.sizes and rel not in linked:
                found.append(
                    f"{rel} is new and orphaned: link it from {TASK_MAP} or its subsystem document"
                )
        known = set(base.blobs.values())
        for rel, data in contents.items():
            if rel.startswith(ARCHIVE) and len(data) > base.sizes.get(rel, 0):
                blob = hashlib.sha1(
                    b"blob %d\0%s" % (len(data), data), usedforsecurity=False
                ).hexdigest()
                if blob not in known:
                    found.append(
                        f"{rel}: {ARCHIVE} is frozen; it only takes unchanged moves of existing documents"
                    )
    return found


def record(root: Path, paths: Sequence[str]) -> None:
    """Write each path's real size into the config, or drop it when the file is gone. The check judges the result."""

    config = json.loads((root / CONFIG).read_text(encoding="utf-8"))
    for name in paths:
        rel = Path(name).as_posix()
        if (root / rel).is_file() and kind_of(rel):
            config["records"][rel] = len(normalized((root / rel).read_bytes()))
        else:
            config["records"].pop(rel, None)
            config["frozen"] = [item for item in config["frozen"] if item != rel]
    config["records"] = dict(sorted(config["records"].items()))
    temporary = root / f"{CONFIG}.tmp"
    temporary.write_bytes((json.dumps(config, indent=2) + "\n").encode("utf-8"))
    os.replace(temporary, root / CONFIG)


def hook_problems(payload: dict[str, Any]) -> list[str]:
    """Why a proposed Edit or Write would cross a budget. Shrinking edits always pass, so a file can be condensed."""

    tool_input = payload.get("tool_input") or {}
    target = Path(str(tool_input.get("file_path") or ""))
    if not target.is_absolute():
        target = Path(str(payload.get("cwd") or os.getcwd())) / target
    target = target.resolve()
    root = next((parent for parent in target.parents if (parent / CONFIG).is_file()), None)
    if root is None:
        return []
    rel = target.relative_to(root).as_posix()
    if not is_live(rel):
        return []
    current = normalized(target.read_bytes()) if target.is_file() else b""
    if "content" in tool_input:
        proposed = normalized(str(tool_input["content"]).encode("utf-8"))
    else:
        old = normalized(str(tool_input.get("old_string") or "").encode("utf-8"))
        new = normalized(str(tool_input.get("new_string") or "").encode("utf-8"))
        if not old or old not in current:
            return []
        proposed = current.replace(old, new, -1 if tool_input.get("replace_all") else 1)
    config = json.loads((root / CONFIG).read_text(encoding="utf-8"))
    if _config_shape_problems(config):
        return []
    found: list[str] = []
    grows = len(proposed) > len(current)
    key = cap_key(rel, proposed)
    if key and grows:
        cap, size, recorded = config["caps"][key], len(proposed), config["records"].get(rel)
        if rel in config["frozen"]:
            if recorded is not None and size > recorded:
                found.append(
                    f"{rel} is frozen over its cap; it would grow to {size}, past {recorded}"
                )
        elif size >= cap:
            found.append(f"{rel} would be {size} bytes and reach its {cap} cap")
        elif recorded is not None and size > allowance(recorded):
            found.append(
                f"{rel} would be {size} bytes, past the {allowance(recorded)} allowed over its record {recorded}"
            )
    if kind_of(rel) in ("status", "task_map"):
        limit = config["line_bytes"]
        added = {line for line in proposed.split(b"\n") if len(line) > limit} - set(
            current.split(b"\n")
        )
        if added:
            found.append(
                f"{rel} would get a line of {max(map(len, added))} bytes; the cap is {limit}"
            )
    if grows:
        total = len(proposed) - len(current)
        total += sum(
            len(normalized((root / name).read_bytes()))
            for name in documentation_files(root)
            if is_live(name)
        )
        if total > config["total_budget"]:
            found.append(
                f"live documentation would be {total} bytes, over the total budget {config['total_budget']}"
            )
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--hook", action="store_true", help="judge a PreToolUse Edit/Write read from stdin"
    )
    mode.add_argument(
        "--record", nargs="+", metavar="PATH", help="record the real size of these governed files"
    )
    args = parser.parse_args(argv)
    if args.hook:
        try:
            found = hook_problems(json.loads(sys.stdin.buffer.read().decode("utf-8")))
        except (OSError, ValueError, AttributeError, TypeError) as error:
            print(f"doc budget hook could not judge this edit: {error}", file=sys.stderr)
            return 0  # the required CI check is the authority; a broken payload must not block all editing
        if not found:
            return 0
        for problem in found:
            print(f"Doc budget: {problem}", file=sys.stderr)
        print(
            f"Condense the file first: read all of it and apply {GUIDE}. Do not move the text elsewhere.",
            file=sys.stderr,
        )
        return 2
    if args.record:
        record(ROOT, args.record)
    found = problems(ROOT)
    for problem in found:
        print(f"Doc budget: {problem}", file=sys.stderr)
    if not found:
        print("Documentation budget OK")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
