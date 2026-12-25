"""Register rating sittings for the phone review gateway's "To rate" tab (RG-170).

    python -m tools.review_gateway_rating pairs BLIND_FOLDER --task-id ID --title TEXT
    python -m tools.review_gateway_rating scores BLIND_FOLDER --task-id ID --title TEXT [--pick VALUE=LABEL ...]
    python -m tools.review_gateway_rating ranking BLIND_FOLDER --task-id ID --title TEXT
    python -m tools.review_gateway_rating choice --task-id ID --title TEXT --question TEXT --option VALUE=LABEL ...
    python -m tools.review_gateway_rating register RATING_SET.json
    python -m tools.review_gateway_rating register RATING_SET.json --prepared [--order N]
    python -m tools.review_gateway_rating compose OUT.png INPUT.png INPUT.png ...
    python -m tools.review_gateway_rating list
    python -m tools.review_gateway_rating withdraw TASK_ID
    python -m tools.review_gateway_rating record-outcome TASK_ID [TASK_ID ...] [--dry-run] [--supports REF] [--records FILE]

``pairs`` reads a folder with ``pairwise.csv``, ``pairwise_key.json`` and ``HOW_TO_RATE.txt``; ``scores`` reads one
with ``rating_key.json``, ``clips/`` and ``sources/``; ``ranking`` (RG-RANK) reads one with ``ranking_items.json``
(up to 12 pictures an item, each ranked, rejected, flagged and marked against a checklist) and requires the
``ranking_key.json`` beside it, which stays on this PC and is never read into the sitting. A registration is a file in this PC's rating folder; the running
app's sync worker sends it to the gateway. Nothing is queued or generated, no eval file is written here, and prompts
and arm ids are never printed.

A set with pictures or clips is refused unless every item shows its prompt (or ``--no-prompt "WHY"`` says why there is
none) and ``--on-purpose TEXT`` (or ``--on-purpose none``) says what every picture has on purpose.

Rules for set makers (``tools/rating_set_rules.py``):
  * Show every input picture (pose, second person, mask, source): record them as an item's "inputs"; put several in
    one reference with ``compose``.
  * A repair or edit set ("set_type", or ``--type``) shows the original as "reference" and asks "fixed" (did it fix
    it?) first, then which is better.
  * The two pictures of a pair must differ visibly, or ``--near-identical "WHY"``. Clips are not measured.

``--prepared`` (every registering command) holds the set back: the app opens the next one by itself while fewer than
three registered sets are open, lowest ``--order`` first, by default after those already prepared. Its files are checked
now and again when it opens; one whose files are gone or changed is skipped. Registering it again with ``--prepared``
checks it anew, without it opens it at once.

``record-outcome`` runs after a sitting is fully rated and unblinded (LEARN-LOOP LOOP-4, Learning section 3.25): it appends
one ``blind_sitting_outcome`` row to the Learning records file, once per sitting, and refuses an unrated, partly rated or
unkeyed one. Use ``--dry-run`` first. It reads the sitting's files and writes only that row.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.app.review_gateway_ratings import default_rating_folder
from src.video.rating_prepared import SKIPPED, prepared_sets, unmark
from src.video.video_eval_rating_task import (
    SCHEMA,
    OutcomeRefused,
    RatingSpecError,
    _arm_map,
    load_rating_specs,
    register_rating_task,
    validate_spec,
)
from src.video.video_eval_rubric import (
    ACTION_COLUMN,
    ACTION_VALUES,
    BREAK_COLUMN,
    BREAK_VALUES,
    OVERALL_COLUMN,
    SCORE_DIMENSIONS,
)
from tools.rating_inbox import OUTCOME_LIMIT, write_outcome, write_sidecar
from tools.rating_set_rules import SET_TYPES, require_rules, side_by_side, take_declarations

_PAIR_LABELS = {
    "fidelity_better": "Looks like the source",
    "stability_better": "Stable (no warping)",
    "motion_better": "Better motion",
}
#: The wording of the desktop score page for the two required scores.
_SCORE_LABELS = {
    "source_fidelity_1_to_5": "Looks like the source",
    "subject_stability_1_to_5": "Same subject throughout",
}
_PAIR_BLOCK = re.compile(r"(p\d+):\s*")
_PAIR_HELP = "Play both clips, then say which is better on each point. 'Same' means no difference you can see."
_SCORE_HELP = "Score each clip against the source picture, 5 is best. Blinding is partial: arms may differ in frame rate or size."
_BLIND_HELP = (
    " The review tab may show these clips with their model: submit before browsing them there."
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _contexts(text: str) -> dict[str, dict[str, str]]:
    """The ``pNN:`` blocks of ``HOW_TO_RATE.txt``: ``prompt:``, ``source image:`` or a plain line."""

    found: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for line in text.splitlines():
        match = _PAIR_BLOCK.fullmatch(line)
        if match:
            current = found.setdefault(match.group(1), {})
        elif not line.strip():
            current = None
        elif current is not None:
            name, colon, value = line.strip().partition(": ")
            if colon and name == "source image":
                current["reference"] = value.strip()
            else:
                current["context"] = value.strip() if colon and name == "prompt" else line.strip()
    return found


def pairs_set(root: Path, task_id: str, title: str) -> dict[str, Any]:
    root = root.resolve()
    with (root / "pairwise.csv").open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        columns = [name for name in reader.fieldnames or () if name.endswith("_better")]
        rows = list(reader)
    notes = root / "HOW_TO_RATE.txt"
    contexts = _contexts(notes.read_text(encoding="utf-8-sig")) if notes.is_file() else {}
    items = []
    for row in rows:
        pair = row["pair"]
        extra = contexts.get(pair, {})
        item: dict[str, Any] = {
            "item_id": pair,
            "clips": [
                {"clip_id": letter, "label": letter, "path": row[f"clip_{letter.lower()}"]}
                for letter in "AB"
            ],
        }
        if extra.get("context"):
            item["context"] = extra["context"][:2000]
        if extra.get("reference") and Path(extra["reference"]).is_file():
            item["reference"] = extra["reference"]
        items.append(item)
    return {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": title,
        "kind": "pairs",
        "instructions": _PAIR_HELP + _BLIND_HELP,
        "created_at": _now(),
        "root": str(root),
        "criteria": [
            {
                "criterion_id": column,
                "label": _PAIR_LABELS.get(column, column.removesuffix("_better").replace("_", " ")),
                "type": "choice",
                "required": True,
            }
            for column in columns
        ],
        "items": items,
        "result": {"adapter": "pairwise_csv", "sheet": "pairwise.csv", "key": "pairwise_key.json"},
    }


def _score_criteria() -> list[dict[str, Any]]:
    def score(column: str, label: str, required: bool) -> dict[str, Any]:
        return {"criterion_id": column, "label": label, "type": "score", "required": required}

    def enum(column: str, label: str, values: Any) -> dict[str, Any]:
        options = [{"value": value, "label": text} for value, text in values]
        return {
            "criterion_id": column,
            "label": label,
            "type": "enum",
            "required": True,
            "options": options,
        }

    required = [score(column, label, True) for column, label in _SCORE_LABELS.items()]
    optional = [
        score(column, label, False)
        for column, label, _question in SCORE_DIMENSIONS
        if column not in _SCORE_LABELS
    ]
    return [
        *required,
        enum(ACTION_COLUMN, "Did the requested action happen?", ACTION_VALUES),
        enum(BREAK_COLUMN, "Critical identity break?", BREAK_VALUES),
        *optional,
        score(OVERALL_COLUMN, "Overall", False),
    ]


def scores_set(root: Path, task_id: str, title: str) -> dict[str, Any]:
    root = root.resolve()
    key = json.loads((root / "rating_key.json").read_text(encoding="utf-8"))
    run = Path(key["run_dir"])
    manifest = json.loads((run / "run.json").read_text(encoding="utf-8"))
    prompts = {case["case_id"]: str(case.get("prompt", "")) for case in manifest.get("cases", [])}
    grouped: dict[str, list[tuple[str, str]]] = {}
    for name, entry in sorted(key["clips"].items()):
        item_id, _underscore, letter = name.rpartition("_")
        grouped.setdefault(item_id, []).append((letter, entry["case_id"]))
    items = []
    for item_id, clips in grouped.items():
        item: dict[str, Any] = {
            "item_id": item_id,
            "context": prompts.get(clips[0][1], "")[:2000],
            "clips": [
                {
                    "clip_id": letter,
                    "label": letter,
                    "path": f"clips/{item_id}_{letter}.mp4",
                    "key": f"{item_id}_{letter}",
                }
                for letter, _case in clips
            ],
        }
        if (root / "sources" / f"{item_id}.png").is_file():
            item["reference"] = f"sources/{item_id}.png"
        items.append(item)
    return {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": title,
        "kind": "scores",
        "instructions": _SCORE_HELP + _BLIND_HELP,
        "created_at": _now(),
        "root": str(root),
        "criteria": _score_criteria(),
        "items": items,
        "result": {
            "adapter": "ratings_csv",
            "ratings": str(run / "ratings.csv"),
            "key": "rating_key.json",
        },
    }


RANKING_ITEMS_SCHEMA = "stablenew.img-bakeoff.ranking-items/1"
_RANK_HELP = (
    "Tap the pictures best first: a tap gives the next place, a second tap takes it back. The three dots on a picture"
    " reject it (it leaves the order), flag its anatomy, or mark it against the checklist. Hold a picture to see it"
    " full size. Every item must be finished before Submit."
)
_CLIP_ID = re.compile(r"[A-L]")


def _rank_criteria(checklists: bool) -> list[dict[str, Any]]:
    def option(value: str, label: str) -> dict[str, str]:
        return {"value": value, "label": label}

    def clip(name: str, label: str, options: list[dict[str, str]]) -> dict[str, Any]:
        return {
            "criterion_id": name,
            "label": label,
            "type": "enum",
            "required": False,
            "scope": "clip",
            "options": options,
        }

    criteria = [
        {"criterion_id": "rank", "label": "Best first", "type": "rank", "required": True},
        clip(
            "reject",
            "Reject",
            [
                option("bad", "Bad: leave it out of the order"),
                option("blocked", "Blocked or refused"),
            ],
        ),
        clip("anatomy", "Anatomy", [option("yes", "Anatomy problem")]),
    ]
    if checklists:
        marks = [option("met", "Met"), option("partly", "Partly"), option("missed", "Missed")]
        criteria.append(clip("adherence", "Against the checklist", marks))
    return criteria


def _rank_item(raw: Any, root: Path) -> dict[str, Any]:
    if not isinstance(raw, dict) or not isinstance(raw.get("item_id"), str):
        raise RatingSpecError("every item in ranking_items.json has an item_id")
    item_id = raw["item_id"]
    clips = []
    for clip in raw.get("clips") or ():
        clip_id, path = (
            (clip.get("clip_id"), clip.get("path")) if isinstance(clip, dict) else (None, None)
        )
        if not (isinstance(clip_id, str) and _CLIP_ID.fullmatch(clip_id)):
            raise RatingSpecError(f"item {item_id}: a clip_id is one capital letter from A to L")
        if (
            not isinstance(path, str)
            or not path
            or path.startswith(("/", "\\"))
            or Path(path).is_absolute()
        ):
            raise RatingSpecError(
                f"item {item_id}: picture {clip_id} needs a path inside the folder"
            )
        if not (root / path).resolve().is_relative_to(root):
            raise RatingSpecError(f"item {item_id}: picture {clip_id} is outside the folder")
        clips.append({"clip_id": clip_id, "label": clip_id, "path": path})
    item: dict[str, Any] = {"item_id": item_id, "clips": clips}
    for name in ("title", "context"):
        if raw.get(name):
            item[name] = str(raw[name])
    if raw.get("checklist"):
        item["checklist"] = list(raw["checklist"])
    return item


def ranking_set(root: Path, task_id: str, title: str) -> dict[str, Any]:
    """The sitting for ``ranking_items.json``. ``ranking_key.json`` must be beside it; it is never opened here."""

    root = root.resolve()
    if not (root / "ranking_key.json").is_file():
        raise RatingSpecError(
            "ranking_key.json is not beside ranking_items.json; it stays on this PC"
        )
    document = json.loads((root / "ranking_items.json").read_text(encoding="utf-8-sig"))
    if not isinstance(document, dict) or document.get("schema") != RANKING_ITEMS_SCHEMA:
        raise RatingSpecError(f"ranking_items.json is not {RANKING_ITEMS_SCHEMA}")
    if not isinstance(document.get("items"), list):
        raise RatingSpecError("ranking_items.json has no items list")
    items = [_rank_item(raw, root) for raw in document["items"]]
    return {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": title,
        "kind": "ranking",
        "instructions": _RANK_HELP,
        "created_at": _now(),
        "root": str(root),
        "criteria": _rank_criteria(any(item.get("checklist") for item in items)),
        "items": items,
        "result": {"adapter": "ranking_csv", "sheet": "ranking.csv"},
    }


def _options(values: list[str], recommended: str | None) -> list[dict[str, Any]]:
    options = []
    for text in values:
        value, equals, label = text.partition("=")
        if not equals:
            raise RatingSpecError(f"an option is VALUE=LABEL, not {text!r}")
        option: dict[str, Any] = {"value": value, "label": label}
        if value == recommended:
            option["recommended"] = True
        options.append(option)
    return options


def choice_set(args: argparse.Namespace) -> dict[str, Any]:
    answers = args.answer_file or str(args.folder.resolve() / "answers" / f"{args.task_id}.json")
    return {
        "schema": SCHEMA,
        "task_id": args.task_id,
        "title": args.title,
        "kind": "choice",
        "created_at": _now(),
        "root": str(args.folder.resolve()),
        "criteria": [
            {
                "criterion_id": "pick",
                "label": "Pick one",
                "type": "enum",
                "required": True,
                "options": _options(args.option, args.recommended),
            }
        ],
        "items": [{"item_id": "q1", "context": args.question}],
        "result": {"adapter": "answer_file", "path": str(Path(answers).resolve())},
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="review_gateway_rating",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--folder", type=Path, help="the rating folder (default: this PC's)")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("pairs", "scores", "ranking", "choice"):
        sub = commands.add_parser(name)
        sub.add_argument("--task-id", required=True)
        sub.add_argument("--title", required=True)
        if name != "choice":
            sub.add_argument("blind_folder", type=Path)
    scores = commands.choices["scores"]
    scores.add_argument(
        "--pick", action="append", default=[], help="a follow-up option after the reveal"
    )
    scores.add_argument("--pick-title", default="Which runs next?")
    scores.add_argument(
        "--pick-file", default="pick.txt", help="where the pick is written, in BLIND_FOLDER"
    )
    choice = commands.choices["choice"]
    choice.add_argument("--question", required=True)
    choice.add_argument("--option", action="append", required=True)
    choice.add_argument("--recommended")
    choice.add_argument("--answer-file")
    commands.add_parser("register").add_argument("file", type=Path)
    for name in ("pairs", "scores", "ranking", "choice", "register"):
        sub = commands.choices[name]
        sub.add_argument("--prepared", action="store_true", help="open it when a place is free")
        sub.add_argument("--order", type=int, help="with --prepared: its place, lowest first")
        sub.add_argument("--key-file", type=Path, help="the key, for tools/rating_inbox.py read")
        sub.add_argument("--arm", action="append", default=[], metavar="ARM=PLAIN NAME")
        sub.add_argument("--package", default="", help="the work package this set decides")
        sub.add_argument("--report", default="", help="the report file")
        sub.add_argument("--score-command", default="", help="the scoring command (kept as text)")
        sub.add_argument(
            "--on-purpose",
            default="",
            help="what every picture has on purpose (a LoRA's look, a trigger word), or: none",
        )
        sub.add_argument("--pass-rule", default="", help="what passes (text)")
        sub.add_argument("--no-prompt", default="", help="why the set has no prompt to show")
        sub.add_argument("--type", choices=SET_TYPES, default="", help="a repair or edit set")
        sub.add_argument("--near-identical", default="", help="why a pair may look the same")
    compose = commands.add_parser(
        "compose", help="put input pictures side by side as one reference"
    )
    compose.add_argument("out", type=Path)
    compose.add_argument("inputs", type=Path, nargs="+")
    commands.add_parser("list")
    commands.add_parser("withdraw").add_argument("task_id")
    outcome = commands.add_parser(
        "record-outcome", help="record what a fully rated sitting showed (LEARN-LOOP LOOP-4)"
    )
    outcome.add_argument("task_ids", nargs="+", metavar="TASK_ID")
    outcome.add_argument(
        "--records", type=Path, help="the Learning records file (default: the app's)"
    )
    outcome.add_argument(
        "--supports",
        default="",
        help="the default this backs: profile:NAME@REV or workflow:ID@VERSION",
    )
    outcome.add_argument(
        "--dry-run", action="store_true", help="say what would be recorded and write nothing"
    )
    return parser


def _record_outcomes(args: argparse.Namespace) -> int:
    """``record-outcome``: one ``blind_sitting_outcome`` row per fully rated sitting. See ``sitting_outcomes``."""

    from src.learning import sitting_outcomes

    if args.supports and len(args.task_ids) != 1:
        print("review_gateway_rating: --supports goes with exactly one sitting", file=sys.stderr)
        return 1
    registered = {
        spec.task_id: spec for _path, spec, _error in load_rating_specs(args.folder) if spec
    }
    failed = 0
    for task_id in args.task_ids:
        spec = registered.get(task_id)
        try:
            if spec is None:
                raise OutcomeRefused(f"no registered task {task_id}")
            records = args.records
            if records is None and spec.adapter == "learning_rating":
                # The ratings were read from this file, and the outcome belongs beside them.
                records = spec.result_path("records")
            if records is None:
                from src.learning.learning_paths import get_learning_records_path

                records = get_learning_records_path(create_parent=False)
            result = sitting_outcomes.record_outcome(
                spec, records, supports=args.supports, dry_run=args.dry_run
            )
        except (OutcomeRefused, sitting_outcomes.OutcomeNotRecorded) as error:
            print(f"{task_id}: not recorded: {error}", file=sys.stderr)
            failed += 1
            continue
        print(f"{task_id}: {result.message}")
        if not args.dry_run:
            # TO-RATE-HISTORY: a sentence somebody wrote by hand is kept.
            said = sitting_outcomes.describe(result.outcome.document)[:OUTCOME_LIMIT]
            try:
                write_outcome(args.folder, task_id, said, replace=False)
            except (OSError, ValueError) as error:
                print(f"{task_id}: the History has no outcome: {error}", file=sys.stderr)
    return 1 if failed else 0


def sitting_status(folder: Path, task_id: str) -> str:
    place, held = next(
        (
            (number, one)
            for number, one in enumerate(prepared_sets(folder), start=1)
            if one.task_id == task_id
        ),
        (0, None),
    )
    if held is not None:
        if held.skipped:
            return f"skipped: {SKIPPED[held.skipped]}"
        return f"prepared, place {place} (order {held.order})"
    try:
        state = json.loads((folder / "state" / f"{task_id}.json").read_bytes())
    except (OSError, ValueError):
        return "not sent yet"
    return str(state.get("status", "not sent yet"))


def _say_on_purpose(data: dict[str, Any], what: str) -> None:
    """``--on-purpose``: one more line of the set's instructions, which the phone shows above it."""

    if not what.strip():
        return
    if what.strip().casefold() == "none":
        line = "Nothing was put in every picture on purpose."
    else:
        line = f"On purpose in every picture: {what.strip()}"
    data["instructions"] = "\n".join(filter(None, [data.get("instructions", ""), line]))


def require_context(data: dict[str, Any], no_prompt: str) -> None:
    """RATING-SET-PROMPTS: a set with pictures or clips shows its prompts and says what is on purpose, or is refused.

    ``no_prompt`` says why a set has no prompt (a voice, an uploaded clip) and becomes a line of its instructions. A
    question without pictures needs neither.
    """

    shown = [item for item in data["items"] if item.get("clips")]
    if not shown:
        return
    missing = []
    bare = [str(item["item_id"]) for item in shown if not str(item.get("context") or "").strip()]
    if no_prompt.strip():
        line = f"There is no prompt to show: {no_prompt.strip()}"
        data["instructions"] = "\n".join(filter(None, [data.get("instructions", ""), line]))
    elif bare:
        names = ", ".join(bare[:5]) + (f" and {len(bare) - 5} more" if len(bare) > 5 else "")
        missing.append(
            f"{len(bare)} item(s) show no prompt ({names}): add a prompt as each item's context, "
            'or say why there is none with --no-prompt "WHY"'
        )
    if "on purpose" not in str(data.get("instructions") or "").casefold():
        missing.append(
            "the set does not say what every picture has on purpose: add --on-purpose TEXT "
            "(such as a LoRA's look or trigger word) or --on-purpose none"
        )
    if missing:
        raise RatingSpecError("; ".join(missing))


def _sidecar(args: argparse.Namespace, data: dict[str, Any]) -> None:
    """RATING-LOOP-1: what ``tools/rating_inbox.py read`` needs. A set whose own files name the arms gets them."""

    key_map: dict[str, dict[str, str]] = {}
    if not args.key_file and data["result"]["adapter"] in ("pairwise_csv", "ratings_csv"):
        key_map = _arm_map(validate_spec(dict(data)))
    fields = {
        "package": args.package,
        "report": args.report,
        "score_command": args.score_command,
        "pass_rule": args.pass_rule,
    }
    arms = dict(value.split("=", 1) for value in args.arm if "=" in value)
    if key_map or args.key_file or arms or any(fields.values()):
        write_sidecar(
            args.folder,
            data["task_id"],
            key_file=args.key_file,
            key_map=key_map,
            arms=arms,
            **fields,
        )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        args.folder = args.folder or default_rating_folder()
        if args.command == "list":
            for path, spec, error in load_rating_specs(args.folder):
                if spec is None:
                    print(f"{path.stem}  unreadable ({error})")
                else:
                    print(
                        f"{spec.task_id}  {spec.kind}  {len(spec.items)} item(s)  "
                        f"{sitting_status(args.folder, spec.task_id)}"
                    )
            return 0
        if args.command == "compose":
            if args.out.exists():
                raise RatingSpecError(f"{args.out.name} is already there")
            side_by_side(args.inputs).save(args.out)
            print(f"composed {args.out} from {len(args.inputs)} picture(s)")
            return 0
        if args.command == "record-outcome":
            return _record_outcomes(args)
        if args.command == "withdraw":
            target = args.folder / f"{args.task_id}.json"
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", args.task_id) or not target.is_file():
                raise RatingSpecError(f"no registered task {args.task_id}")
            target.unlink()
            unmark(args.folder, args.task_id)
            print(f"withdrawn {args.task_id}; the app removes it from the phone on its next sync")
            return 0
        if args.command == "register":
            data = json.loads(args.file.read_text(encoding="utf-8"))
        elif args.command == "pairs":
            data = pairs_set(args.blind_folder, args.task_id, args.title)
        elif args.command == "ranking":
            data = ranking_set(args.blind_folder, args.task_id, args.title)
        elif args.command == "scores":
            data = scores_set(args.blind_folder, args.task_id, args.title)
            if args.pick:
                data["follow_up"] = {
                    "task_id": f"{args.task_id}-pick",
                    "title": args.pick_title,
                    "context": args.pick_title,
                    "options": _options(args.pick, None),
                    "result": {"adapter": "answer_file", "path": args.pick_file},
                }
        else:
            data = choice_set(args)
        if args.order is not None and not args.prepared:
            raise RatingSpecError("--order goes with --prepared")
        set_type, inputs = take_declarations(data, args.type)
        _say_on_purpose(data, args.on_purpose)
        # A set already prepared was checked when it was prepared and must still open.
        if data.get("task_id") not in {one.task_id for one in prepared_sets(args.folder)}:
            require_context(data, args.no_prompt)
            validate_spec(dict(data))
            require_rules(data, set_type, inputs, args.near_identical)
        path = register_rating_task(data, args.folder, prepared=args.prepared, order=args.order)
        _sidecar(args, data)
    except (OSError, ValueError, KeyError) as error:
        print(f"review_gateway_rating: {error}", file=sys.stderr)
        return 1
    word = "prepared" if args.prepared else "registered"
    print(f"{word} {data['task_id']} ({data['kind']}, {len(data['items'])} item(s)): {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
