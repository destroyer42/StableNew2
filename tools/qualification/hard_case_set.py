"""The fixed set of hard cases for identity, face and motion tests (HARD-CASE-SET).

    python -m tools.qualification.hard_case_set check SET_FOLDER [--picked]
    python -m tools.qualification.hard_case_set sitting SET_FOLDER [--out FOLDER]
    python -m tools.qualification.hard_case_set picks SET_FOLDER [--sitting FOLDER]

The set itself is private: a folder outside the repository with ``manifest.json`` and copies of the pictures.
``check`` verifies it (every file present with its recorded SHA-256). ``sitting`` writes the To Rate ranking folder for
``tools/review_gateway_rating.py ranking``; it registers nothing. ``picks`` reads that sitting's ``ranking.csv`` and
records the owner's start pictures in the manifest: in each case the pictures not rejected, best first.

A test that must use the set calls ``load_hard_case_set(folder).picked(case_id)``, which refuses a case the owner has
not picked yet. No picture, path or prompt is printed.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = "stablenew.hard-case-set/1"
MANIFEST = "manifest.json"
RANKING_ITEMS_SCHEMA = "stablenew.img-bakeoff.ranking-items/1"
#: The cases, in the order the sitting shows them, with the sentence the owner reads.
CASES: Mapping[str, str] = {
    "from-behind": "Start from behind",
    "profile-turn": "The head turns to profile",
    "face-hidden": "The face is hidden for a moment",
    "small-face": "A small face in a wide shot",
    "leave-and-return": "The person leaves the frame and comes back",
    "two-people": "Two people",
    "long-clip": "A long clip (161 frames)",
    "deleted-face-eye": "Deleted before because of the face or eyes",
}
_LETTERS = "ABCDEFGHIJKL"
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class HardCaseError(ValueError):
    """The set cannot be used as it is."""


def _need(condition: object, message: str) -> None:
    if not condition:
        raise HardCaseError(message)


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    case_id: str
    path: Path
    sha256: str
    seed: int | None
    prompt: str


@dataclass(frozen=True)
class HardCaseSet:
    folder: Path
    candidates: tuple[Candidate, ...]
    #: ``case_id -> candidate ids`` the owner picked, best first. A case not in it has not been picked.
    picks: Mapping[str, tuple[str, ...]]

    def candidates_of(self, case_id: str) -> tuple[Candidate, ...]:
        _need(case_id in CASES, f"unknown case {case_id!r}")
        return tuple(c for c in self.candidates if c.case_id == case_id)

    def picked(self, case_id: str) -> tuple[Candidate, ...]:
        """The owner's start pictures for a case, best first. Refused while the case has none."""

        by_id = {c.candidate_id: c for c in self.candidates_of(case_id)}
        chosen = self.picks.get(case_id, ())
        _need(chosen, f"case {case_id}: the owner has not picked a start picture")
        return tuple(by_id[name] for name in chosen)


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read_manifest(folder: Path) -> dict[str, Any]:
    try:
        data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise HardCaseError(f"{MANIFEST} is unreadable ({type(error).__name__})") from None
    _need(isinstance(data, dict) and data.get("schema") == SCHEMA, f"{MANIFEST} is not {SCHEMA}")
    return data


def _candidate(raw: Any, folder: Path) -> Candidate:
    _need(isinstance(raw, dict), "a candidate is an object")
    name = str(raw.get("id") or "")
    _need(_ID.fullmatch(name), "a candidate id is lower-case letters, digits and hyphens")
    case_id = raw.get("case")
    _need(case_id in CASES, f"candidate {name}: unknown case")
    # Pictures of real people are not allowed, so each entry has to say it was generated.
    _need(raw.get("generated") is True, f"candidate {name}: not marked as a generated picture")
    path = (folder / str(raw.get("file") or "")).resolve()
    _need(path.is_relative_to(folder), f"candidate {name}: the file is outside the set folder")
    _need(path.is_file(), f"candidate {name}: the file is missing")
    digest = str(raw.get("sha256") or "")
    _need(file_sha256(path) == digest, f"candidate {name}: the file does not match its SHA-256")
    seed = raw.get("seed")
    return Candidate(
        name,
        str(case_id),
        path,
        digest,
        seed if isinstance(seed, int) else None,
        str(raw.get("prompt") or ""),
    )


def load_hard_case_set(folder: str | Path) -> HardCaseSet:
    folder = Path(folder).resolve()
    data = _read_manifest(folder)
    candidates = tuple(_candidate(raw, folder) for raw in data.get("candidates") or ())
    _need(candidates, "the set has no candidates")
    case_of = {c.candidate_id: c.case_id for c in candidates}
    _need(len(case_of) == len(candidates), "candidate ids repeat")
    picks: dict[str, tuple[str, ...]] = {}
    for case_id, names in (data.get("picks") or {}).items():
        _need(
            all(case_of.get(name) == case_id for name in names) and len(set(names)) == len(names),
            f"case {case_id}: a pick is not one of its candidates",
        )
        picks[case_id] = tuple(names)
    return HardCaseSet(folder, candidates, picks)


def build_sitting(found: HardCaseSet, out: Path) -> Path:
    """Write ``ranking_items.json``, ``ranking_key.json`` and the pictures. One item a case with 2 or more candidates."""

    _need(not out.exists(), "the sitting folder exists already")
    (out / "pictures").mkdir(parents=True)
    items = []
    key: dict[str, dict[str, str]] = {}
    for case_id, title in CASES.items():
        candidates = found.candidates_of(case_id)
        if len(candidates) < 2:  # a ranking needs two; a single one is reported by ``check``
            continue
        _need(len(candidates) <= len(_LETTERS), f"case {case_id}: more than 12 candidates")
        clips = []
        for letter, candidate in zip(_LETTERS, candidates, strict=False):
            name = f"pictures/{case_id}_{letter}{candidate.path.suffix.lower()}"
            shutil.copyfile(candidate.path, out / name)
            clips.append({"clip_id": letter, "path": name})
            key.setdefault(case_id, {})[letter] = candidate.candidate_id
        items.append(
            {
                "item_id": case_id,
                "title": title,
                "context": f"{title}. Reject the pictures you do not want to start from; "
                "put the rest best first.",
                "clips": clips,
            }
        )
    _need(items, "no case has two candidates to choose between")
    document = {"schema": RANKING_ITEMS_SCHEMA, "items": items}
    (out / "ranking_items.json").write_text(json.dumps(document, indent=1), encoding="utf-8")
    (out / "ranking_key.json").write_text(json.dumps(key, indent=1), encoding="utf-8")
    return out


def read_picks(sitting: Path, key: Mapping[str, Mapping[str, str]]) -> dict[str, list[str]]:
    """``case_id -> candidate ids`` of the answered sitting: ``rank_order`` without the rejected pictures."""

    try:
        with (sitting / "ranking.csv").open(newline="", encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
    except OSError:
        raise HardCaseError("the sitting has no ranking.csv: it is not answered yet") from None
    picks: dict[str, list[str]] = {}
    for row in rows:
        case_id = row.get("item_id", "")
        letters = key.get(case_id)
        _need(letters, "ranking.csv has an item the key does not know")
        rejected = {cell.partition(":")[0] for cell in row.get("rank_reject", "").split("|")}
        order = [x for x in row.get("rank_order", "").split(">") if x not in ("", "none")]
        _need(set(order) <= set(letters), f"case {case_id}: an answer names an unknown picture")
        if order or rejected - {""}:  # an untouched row is not an answer
            picks[case_id] = [letters[x] for x in order if x not in rejected]
    return picks


def record_picks(folder: str | Path, sitting: Path) -> dict[str, list[str]]:
    found = load_hard_case_set(folder)
    key = json.loads((sitting / "ranking_key.json").read_text(encoding="utf-8"))
    picks = read_picks(sitting, key)
    _need(picks, "no case is answered yet")
    data = _read_manifest(found.folder)
    data["picks"] = {**(data.get("picks") or {}), **picks}
    temporary = found.folder / f"{MANIFEST}.tmp"
    temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
    temporary.replace(found.folder / MANIFEST)
    return picks


def _summary(found: HardCaseSet) -> str:
    lines = []
    for case_id in CASES:
        count = len(found.candidates_of(case_id))
        picked = len(found.picks.get(case_id, ()))
        lines.append(f"{case_id}: {count} candidate(s), {picked} picked")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hard_case_set", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "sitting", "picks"):
        commands.add_parser(name).add_argument("folder", type=Path)
    commands.choices["check"].add_argument(
        "--picked", action="store_true", help="fail unless every case with candidates is picked"
    )
    commands.choices["sitting"].add_argument("--out", type=Path, help="default: FOLDER/sitting")
    commands.choices["picks"].add_argument("--sitting", type=Path, help="default: FOLDER/sitting")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            found = load_hard_case_set(args.folder)
            print(_summary(found))
            if args.picked:
                for case_id in CASES:
                    if found.candidates_of(case_id):
                        found.picked(case_id)
        elif args.command == "sitting":
            out = build_sitting(
                load_hard_case_set(args.folder), args.out or args.folder / "sitting"
            )
            print(f"sitting folder written: {out.name}")
        else:
            picks = record_picks(args.folder, args.sitting or args.folder / "sitting")
            for case_id, names in picks.items():
                print(f"{case_id}: {len(names)} picked")
    except (HardCaseError, OSError, ValueError) as error:
        print(f"hard_case_set: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
