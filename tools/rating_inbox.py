"""RATING-LOOP-1: which rating sets still need attention, and what their answers say.

    python tools/rating_inbox.py status [--since ISO] [--all]
    python tools/rating_inbox.py read <task_id>
    python tools/rating_inbox.py mark-read <task_id> --outcome "What came of it, in one sentence"
    python tools/rating_inbox.py wait [--timeout SECONDS] [--since ISO]

It works with the app closed and only reads the gateway's rating folder. It writes its read marks, ``rating_reads.json``
beside that folder, and what came of a set, ``<folder>/outcome/<task_id>.json``, which the History on the phone and the
PC shows (``write_sidecar`` is for the code that registers a set). Sets answered before the marks first existed count as
read unless ``--since`` says otherwise; ``status`` only counts those without an outcome, and ``--all`` names them. Standard library only at import time, so the
orchestrator hook can load it with any Python.

A sidecar, ``<folder>/sidecar/<task_id>.json``, tells ``read`` how to unblind a set: ``key_file`` (a key in one of the
shapes ``{item: {"arm": ...}}``, ``{item: {"arms": [...]}}`` or ``{"key": {item: {"A": ..., "B": ...}}}``) or an inline
``map`` of ``{item: {clip: arm}}``, plain ``arms`` names, ``package``, ``report``, ``score_command`` and ``pass_rule``.
The last two are text for a person: nothing here runs them.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc  # noqa: UP017  (datetime.UTC needs Python 3.11; the hook launcher accepts 3.10)
#: A set that has not reached the phone after this long is reported.
STUCK_SECONDS = 20 * 60
POLL_SECONDS = 15.0
#: The app's single-instance port (``src/utils/instance_guard.py``).
APP_PORT = 47631
OUTCOME_LIMIT = 300
_TASK_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,63}")
_NUMBERED = re.compile(r"(.+)_([1-9])")

#: What the app's waiting note says (``src/app/rating_waiting.py``).
REASONS = {
    "busy": "a job is running, so one clip is made per sync",
    "queued": "its clips are made a few per sync",
    "not_published": "its key or eval files do not match it; see the app's log",
    "refused": "the gateway refused it",
    "failed": "a phone copy could not be made; see the app's log",
    "gateway_old": "the gateway must be updated to take this kind of set",
    "files_gone": "its files are gone",
}
#: Why a prepared set was skipped (``src/video/rating_prepared.py``).
SKIPPED = {
    "files_gone": "its files are gone",
    "files_changed": "its files changed after it was prepared",
    "not_valid": "its key or eval files do not match it",
}


def default_folder() -> Path:
    override = os.environ.get("SN_RATING_FOLDER")
    if override:
        return Path(override)
    return (
        Path(os.environ.get("LOCALAPPDATA", "")) / "StableNew" / "review-gateway" / "rating_tasks"
    )


def app_running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", APP_PORT), timeout=1.0):
            return True
    except OSError:
        return False


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _write(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(document, stream, indent=1)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_sidecar(
    folder: str | Path,
    task_id: str,
    *,
    key_file: str | Path | None = None,
    key_map: Mapping[str, Mapping[str, str]] | None = None,
    arms: Mapping[str, str] | None = None,
    package: str = "",
    report: str = "",
    score_command: str = "",
    pass_rule: str = "",
) -> Path:
    """Call after ``register_rating_task``: what ``read`` needs to unblind the set and say what it decides."""

    if not _TASK_ID.fullmatch(task_id):
        raise ValueError("not a task id")
    document: dict[str, Any] = {
        "key_file": str(Path(key_file).resolve()) if key_file else "",
        "map": {item: dict(clips) for item, clips in (key_map or {}).items()},
        "arms": dict(arms or {}),
        "package": package,
        "report": report,
        "score_command": score_command,
        "pass_rule": pass_rule,
    }
    path = Path(folder) / "sidecar" / f"{task_id}.json"
    _write(path, {name: value for name, value in document.items() if value})
    return path


def outcome_of(folder: Path, task_id: str) -> str:
    """TO-RATE-HISTORY: what came of a set, in one sentence, or empty."""

    return str(_load(folder / "outcome" / f"{task_id}.json").get("outcome") or "")


def write_outcome(folder: str | Path, task_id: str, outcome: str, *, replace: bool = True) -> bool:
    """Keep one sentence for the History; ``replace=False`` leaves one that is there. ``True`` when written."""

    sentence = " ".join(outcome.split())
    if not _TASK_ID.fullmatch(task_id):
        raise ValueError("not a task id")
    if not sentence or len(sentence) > OUTCOME_LIMIT:
        raise ValueError(f"an outcome is one sentence of 1 to {OUTCOME_LIMIT} characters")
    if not replace and outcome_of(Path(folder), task_id):
        return False
    at = datetime.now(UTC).isoformat(timespec="seconds")
    _write(Path(folder) / "outcome" / f"{task_id}.json", {"outcome": sentence, "at": at})
    return True


# -- what state each set is in --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Set:
    task_id: str
    #: ``waiting`` (not on the phone yet), ``prepared`` (opens by itself later), ``phone``, ``answered`` or ``desk`` (rated on the PC).
    state: str
    since: float
    detail: str = ""


def sets(folder: Path) -> list[Set]:
    found = []
    for path in sorted(folder.glob("*.json")):
        task_id = path.stem
        try:
            registered = path.stat().st_mtime
        except OSError:
            continue
        state_path = folder / "state" / f"{task_id}.json"
        state = _load(state_path)
        outcomes = [o for o in (state.get("submissions") or {}).values() if isinstance(o, dict)]
        status = state.get("status")
        if status == "done":
            applied = [o for o in outcomes if not o.get("reason")]
            if not applied:
                found.append(Set(task_id, "desk", registered))
                continue
            at = _epoch(applied[-1].get("at"))
            if at is None:
                at = state_path.stat().st_mtime
            found.append(Set(task_id, "answered", at))
        elif status == "open":
            refused = next((str(o["reason"]) for o in outcomes[::-1] if o.get("reason")), "")
            found.append(
                Set(
                    task_id,
                    "phone",
                    registered,
                    f"answers not accepted: {refused}" if refused else "",
                )
            )
        elif status != "withdrawn":
            marker = _load(folder / "prepared" / f"{task_id}.json")
            if marker and not marker.get("skipped"):
                found.append(Set(task_id, "prepared", registered))
                continue
            note = _load(folder / "waiting" / f"{task_id}.json")
            why = REASONS.get(str(note.get("reason")), "not yet prepared by the app")
            if marker:
                why = f"prepared but skipped: {SKIPPED.get(str(marker['skipped']), 'not valid')}"
            left = note.get("files_left")
            if isinstance(left, int) and left > 0:
                why += f"; {left} file(s) left"
            found.append(Set(task_id, "waiting", registered, why))
    return found


def _epoch(value: Any) -> float | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.astimezone()).timestamp()


def marks_path(folder: Path) -> Path:
    return folder.parent / "rating_reads.json"


def marks(folder: Path, since: float | None = None, *, create: bool = True) -> tuple[float, dict]:
    """``(baseline, read)``: answers up to the baseline, and those marked, are read."""

    path = marks_path(folder)
    document = _load(path)
    if not document:
        document = {"baseline": since if since is not None else time.time(), "read": {}}
        if create and folder.is_dir():
            _write(path, document)
    baseline = since if since is not None else float(document.get("baseline", 0.0))
    return baseline, dict(document.get("read") or {})


def is_unread(entry: Set, baseline: float, read: Mapping[str, float]) -> bool:
    return (
        entry.state == "answered"
        and entry.since > baseline
        and entry.since > float(read.get(entry.task_id, 0.0))
    )


def attention(folder: Path, since: float | None = None, *, create: bool = True) -> list[Set]:
    """Answered sets nobody has read, and sets stuck on the way to the phone."""

    baseline, read = marks(folder, since, create=create)
    now = time.time()
    return [
        entry
        for entry in sets(folder)
        if (is_unread(entry, baseline, read) and not outcome_of(folder, entry.task_id))
        or (entry.state == "waiting" and now - entry.since > STUCK_SECONDS)
    ]


def _when(at: float) -> str:
    return datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M")


def line(entry: Set, *, read: bool = False) -> str:
    if entry.state == "waiting":
        return f"{entry.task_id}: waiting to go to the phone since {_when(entry.since)} ({entry.detail})"
    if entry.state == "prepared":
        return f"{entry.task_id}: prepared, opens by itself when there is a place"
    if entry.state == "phone":
        return f"{entry.task_id}: on the phone" + (f" ({entry.detail})" if entry.detail else "")
    return f"{entry.task_id}: answered {_when(entry.since)}, {'read' if read else 'not read'}"


def hook_lines(folder: Path | None = None, limit: int = 5) -> list[str]:
    """For the orchestrator's state hook: at most ``limit`` lines, none when nothing needs attention. Writes nothing."""

    found = attention(folder or default_folder(), create=False)
    if not found:
        return []
    lines = ["To Rate needs attention (python tools/rating_inbox.py status):"]
    room = limit - 1
    shown = found if len(found) <= room else found[: room - 1]
    lines += [f"- {line(entry)}" for entry in shown]
    if len(found) > len(shown):
        lines.append(f"- and {len(found) - len(shown)} more")
    return lines


# -- answers --------------------------------------------------------------------------------------------------------


def _answers(folder: Path, task_id: str, spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The submitted answers: from the app's state, else from the eval's own result file."""

    state = _load(folder / "state" / f"{task_id}.json")
    for outcome in reversed(list((state.get("submissions") or {}).values())):
        if not outcome.get("reason") and outcome.get("answers"):
            return list(outcome["answers"])
    result = spec.get("result") or {}
    if result.get("adapter") == "answer_file" and str(result.get("path", "")).endswith(".json"):
        document = _load(Path(spec.get("root", "")) / result["path"])
        if document.get("task_id") == task_id:
            return list(document.get("answers") or [])
    if state.get("status") != "done":
        return []
    return _from_eval_files(spec)


def _from_eval_files(spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Sets answered before the app kept the answers: read back through the eval's adapter (no notes)."""

    sys.path.insert(0, str(ROOT))
    try:
        from src.video.video_eval_rating_task import _answered, validate_spec

        found, _source = _answered(validate_spec(dict(spec)))
    except (ImportError, OSError, ValueError) as error:
        raise ValueError(f"the answers cannot be read back ({type(error).__name__})") from error
    return [
        {"item_id": item, "clip_id": clip, "values": values}
        for (item, clip), values in found.items()
    ]


def arm_map(sidecar: Mapping[str, Any], spec: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """``{item: {clip: plain arm name}}``; empty when the sidecar gives no usable key."""

    key: Mapping[str, Any] = sidecar.get("map") or {}
    if not key and sidecar.get("key_file"):
        key = _load(Path(sidecar["key_file"]))
        key = key.get("key", key)
    names = sidecar.get("arms") or {}
    found: dict[str, dict[str, str]] = {}
    for item in spec.get("items") or []:
        entry = key.get(item["item_id"])
        if not isinstance(entry, Mapping):
            continue
        clips = [clip["clip_id"] for clip in item.get("clips", [])]
        if isinstance(entry.get("arms"), list):
            arms = dict(zip(clips, entry["arms"], strict=False))
        elif "arm" in entry:
            arms = dict.fromkeys(clips or [""], entry["arm"])
        else:
            arms = {clip: entry[clip] for clip in clips if clip in entry}
        if arms:
            found[item["item_id"]] = {c: str(names.get(str(a), a)) for c, a in arms.items()}
    return found


def tally(
    spec: Mapping[str, Any],
    answers: list[dict[str, Any]],
    arms: Mapping[str, Mapping[str, str]],
) -> dict[str, dict[str, Counter]]:
    """``{question: {arm, or "" for a choice between arms: {value: count}}}``."""

    criteria = {c["criterion_id"]: c for c in spec.get("criteria") or []}
    result: dict[str, dict[str, Counter]] = {}
    for answer in answers:
        item_arms = arms.get(answer.get("item_id", ""), {})
        clip = answer.get("clip_id", "")
        several = len(set(item_arms.values())) > 1
        for name, raw in (answer.get("values") or {}).items():
            value = str(raw)
            if value == "":
                continue
            criterion = criteria.get(name, {})
            question = str(criterion.get("label") or name)
            numbered = _NUMBERED.fullmatch(name)
            offered = {str(o.get("value")) for o in criterion.get("options") or []}
            picks_a_clip = several and (
                criterion.get("type") in ("choice", "rank") or len(offered & set(item_arms)) > 1
            )
            subject = ""
            if numbered and numbered.group(2) in item_arms:
                # "Clip 2: ..." asks about that clip's arm; the number is not part of the question.
                subject = item_arms[numbered.group(2)]
                question = re.sub(rf"\b{numbered.group(2)}\b", "N", question)
            elif picks_a_clip:
                value = ">".join(item_arms.get(part, part) for part in value.split(">"))
            else:
                subject = item_arms.get(clip) or (
                    next(iter(item_arms.values())) if item_arms and not several else ""
                )
            result.setdefault(question, {}).setdefault(subject, Counter())[value] += 1
    return result


def report(folder: Path, task_id: str) -> str:
    spec = _load(folder / f"{task_id}.json") if _TASK_ID.fullmatch(task_id) else {}
    if not spec:
        raise ValueError(f"no registered set {task_id}")
    entry = next((s for s in sets(folder) if s.task_id == task_id), None)
    if entry is None or entry.state not in ("answered", "desk"):
        raise ValueError(f"{task_id} is not answered yet, so nothing is shown")
    answers = _answers(folder, task_id, spec)
    sidecar = _load(folder / "sidecar" / f"{task_id}.json")
    arms = arm_map(sidecar, spec)
    lines = [line(entry) if entry.state == "answered" else f"{task_id}: rated on the PC"]
    if not arms:
        lines.append("The key is unknown (no sidecar or unreadable key): plain answers, no arms.")
    for question, by_subject in tally(spec, answers, arms).items():
        lines.append(question)
        for subject, counts in sorted(by_subject.items()):
            values = ", ".join(f"{value} {count}" for value, count in sorted(counts.items()))
            lines.append(f"  {subject}: {values}" if subject else f"  {values}")
    notes = [a for a in answers if a.get("notes")]
    if notes:
        lines.append("Notes:")
        for answer in notes:
            where = " ".join(filter(None, [answer.get("item_id"), answer.get("clip_id")]))
            arm = arms.get(answer.get("item_id", ""), {}).get(answer.get("clip_id", ""))
            lines.append(f"  {where}{f' [{arm}]' if arm else ''}: {answer['notes']}")
    # What the set was registered with (``rating_set_rules``), shown here only: the set itself never holds it.
    written = _load(folder / "rules" / f"{task_id}.json")
    sidecar = {**written, **sidecar}
    for name, label in (
        ("pilot_note", "Pilot note"),
        ("package", "Package"),
        ("report", "Report"),
        ("score_command", "Score with (not run)"),
        ("pass_rule", "Pass rule"),
    ):
        if sidecar.get(name):
            lines.append(f"{label}: {sidecar[name]}")
    return "\n".join(lines)


# -- command line ---------------------------------------------------------------------------------------------------


def status_lines(folder: Path, since: float | None = None, *, every: bool = False) -> list[str]:
    """Sets on their way or on the phone, prepared ones never sent yet, then answered ones without an outcome."""

    baseline, read = marks(folder, since)
    found = sets(folder)
    lines = [line(entry) for entry in found if entry.state in ("waiting", "phone")]
    prepared = [line(entry) for entry in found if entry.state == "prepared"]
    if prepared:
        lines += [f"Prepared, not sent yet ({len(prepared)}):", *prepared]
    owed = sorted(
        (
            entry
            for entry in found
            if entry.state in ("answered", "desk") and not outcome_of(folder, entry.task_id)
        ),
        key=lambda entry: entry.since,
    )
    shown = [entry for entry in owed if every or entry.since > baseline]
    if shown:
        lines.append(f"Answered, no outcome written ({len(shown)}), oldest first:")
        for entry in shown:
            days = max(0, int((time.time() - entry.since) // 86400))
            waits = f"waits {days} day{'' if days == 1 else 's'}"
            if entry.state == "desk":
                lines.append(f"{entry.task_id}: rated on the PC; {waits}")
            else:
                said = line(entry, read=not is_unread(entry, baseline, read))
                lines.append(f"{said}; {waits}")
    if len(owed) > len(shown):
        lines.append(
            f"{len(owed) - len(shown)} older answered set(s) have no outcome either (status --all)."
        )
    return lines or ["Nothing is waiting, on the phone or without an outcome."]


def wait(folder: Path, timeout: float | None, since: float | None = None) -> list[Set]:
    """Block until something needs attention; an empty list means the timeout passed first."""

    end = None if timeout is None else time.monotonic() + timeout
    while True:
        found = attention(folder, since)
        if found:
            return found
        left = POLL_SECONDS if end is None else min(POLL_SECONDS, end - time.monotonic())
        if left <= 0:
            return []
        time.sleep(left)


def _since(value: str) -> float:
    at = _epoch(value)
    if at is None:
        raise argparse.ArgumentTypeError("use an ISO time, for example 2026-01-31T18:00")
    return at


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rating_inbox", description=__doc__.splitlines()[0])
    parser.add_argument("--folder", type=Path, help="rating folder (default: the app's)")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "wait"):
        command = commands.add_parser(name)
        command.add_argument("--since", type=_since, help="answers after this time are unread")
        if name == "status":
            command.add_argument("--all", action="store_true", help="name the older sets as well")
        if name == "wait":
            command.add_argument("--timeout", type=float, help="seconds; exit 3 when it passes")
    for name in ("read", "mark-read"):
        commands.add_parser(name).add_argument("task_id")
    commands.choices["mark-read"].add_argument(
        "--outcome", default="", help="what came of it, in one sentence (shown in the History)"
    )
    args = parser.parse_args(argv)
    folder = args.folder or default_folder()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    closed = "The app is not running: answers cannot come in and waiting sets are not sent."
    try:
        if args.command == "status":
            print("\n".join(status_lines(folder, args.since, every=args.all)))
            if not app_running():
                print(closed)
        elif args.command == "wait":
            if not app_running():
                print(closed, flush=True)
            found = wait(folder, args.timeout, args.since)
            if not found:
                print("Timed out: nothing new.")
                return 3
            print("\n".join(line(entry) for entry in found))
        elif args.command == "read":
            print(report(folder, args.task_id))
        else:
            baseline, read = marks(folder)
            entry = next((s for s in sets(folder) if s.task_id == args.task_id), None)
            if entry is None or entry.state not in ("answered", "desk"):
                raise ValueError(f"{args.task_id} has no answers to mark")
            if args.outcome:
                write_outcome(folder, args.task_id, args.outcome)
            read[args.task_id] = entry.since
            _write(marks_path(folder), {"baseline": baseline, "read": read})
            print(f"marked read: {args.task_id}")
            if not outcome_of(folder, args.task_id):
                print('The History has no outcome for it yet: add --outcome "..." in one sentence.')
    except (OSError, ValueError) as error:
        print(f"rating_inbox: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
