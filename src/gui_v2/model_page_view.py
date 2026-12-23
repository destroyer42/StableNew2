"""MODEL-PAGE: one model's facts in plain sentences, under the five questions of its page. No Tk, no I/O.

The PC page (``src/gui/views/model_page_panel.py``) only draws a :class:`ModelPage`; the phone page can use the same
sentences. The facts come from ``src.learning.model_facts`` and are worded, never judged:

* what no source says is "not known", never a zero;
* when sources disagree, every side is shown with its source and date;
* a fact about the model's family, or about a file name two files share, says so;
* a failure that has not come back is "not seen lately". Nothing here claims that a cause is gone.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from src.gui_v2.next_test_view import NextTestView
from src.learning.model_facts import (
    CLASH,
    DATE_NOT_RECORDED,
    SCOPE_FAMILY,
    SCOPE_FILE,
    SCOPE_SHARED_NAME,
    SOURCE_POLICY,
    Answer,
    Fact,
    KeepRate,
    ModelFactsReport,
    ModelRecord,
    Speed,
    describe_failure,
)
from src.learning.model_run_history import FailureGroup

WORTH, BEST, SPEED, FAILS, NEXT = "worth", "best", "speed", "fails", "next"
HEADINGS = {
    WORTH: "1. Is it worth keeping?",
    BEST: "2. Its best settings",
    SPEED: "3. Speed and LoRA support",
    FAILS: "4. Why it fails, and whether that is over",
    NEXT: "5. What to test next",
}
NOT_KNOWN_TEXT = "not known"

_SCOPE_TEXT = {
    SCOPE_FAMILY: "about the model family, not this file",
    SCOPE_SHARED_NAME: "two files here have this name",
}
_SETTING_NAMES = {
    "cfg_scale": "CFG",
    "sampler_name": "sampler",
    "distilled_cfg_scale": "distilled CFG",
}
_FEATURE_NAMES = {"lora": "LoRA", "controlnet": "ControlNet", "adetailer": "ADetailer"}


@dataclass(frozen=True)
class Block:
    key: str
    heading: str
    #: One or two lines; a disagreement adds one line per side.
    lines: tuple[str, ...]
    #: The rest, shown on request.
    more: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModelPage:
    title: str
    blocks: tuple[Block, ...]
    #: What the reader should know about the page itself: still reading, or a source that could not be read.
    note: str = ""


@dataclass(frozen=True)
class NextTest:
    sentence: str


NEXT_PENDING = NextTest("Looking at the saved evidence…")
NEXT_UNKNOWN = NextTest(NOT_KNOWN_TEXT)


# -- which record -------------------------------------------------------------------------------------------------


def select_record(
    report: ModelFactsReport, name: str, sha256: str = ""
) -> tuple[ModelRecord | None, str]:
    """The record of one file, or ``None`` and why. A record of other bytes under the same name is never used."""

    digest = str(sha256 or "").strip().lower()
    if digest and (exact := report.find(digest)):
        return exact[0], ""
    named = [m for m in report.find(name) if not (digest and m.sha256 and m.sha256 != digest)]
    if len(named) > 1:
        return None, "Two files here have this name. Use Verify Selected to tell which one this is."
    if not named:
        return None, "Nothing is recorded about this file yet."
    return named[0], ""


# -- wording ------------------------------------------------------------------------------------------------------


def _origin(fact: Fact) -> str:
    if fact.date:
        when = f"{fact.date_note} {fact.date}" if fact.date_note.startswith("last") else fact.date
    else:
        when = "no date recorded" if fact.date_note == DATE_NOT_RECORDED else ""
    return "; ".join(filter(None, (", ".join(filter(None, (fact.source, when))), _scope(fact))))


def _scope(fact: Fact) -> str:
    return _SCOPE_TEXT.get(fact.scope, "")


def _said(fact: Fact, text: str) -> str:
    return f"{text.rstrip('.')} ({_origin(fact)})"


def _best_first(facts: Sequence[Fact]) -> list[Fact]:
    """Facts about this very file before the family's, and newer before older."""

    newest = sorted(facts, key=lambda fact: fact.date, reverse=True)
    return sorted(newest, key=lambda fact: fact.scope != SCOPE_FILE)


def _disagreeing(answer: Answer) -> list[Fact]:
    """The facts on either side of a disagreement; empty when there is none."""

    if answer.state != CLASH:
        return []
    said: dict[tuple[str, str], set[str]] = {}
    for fact in answer.facts:
        for name, value in fact.claims.items():
            said.setdefault((fact.scope, name), set()).add(value)
    split = {key for key, values in said.items() if len(values) > 1}
    return [f for f in answer.facts if any((f.scope, name) in split for name in f.claims)]


def _worded(
    label: str, answer: Answer, words: Callable[[Any], str], *, unknown: str = ""
) -> tuple[list[str], list[str]]:
    """``(lines, more)`` of one answer: its best fact, or every side when the sources disagree."""

    if not answer.facts:
        return [f"{label}: {NOT_KNOWN_TEXT}{f' ({unknown})' if unknown else ''}"], []
    sides = _disagreeing(answer)
    if sides:
        lines = [f"{label}: sources disagree"]
        lines.extend(f"  • {_said(fact, words(fact.value))}" for fact in sides)
        rest = [fact for fact in answer.facts if not any(fact is side for side in sides)]
    else:
        first, *rest = _best_first(answer.facts)
        lines = [f"{label}: {_said(first, words(first.value))}"]
    return lines, [f"{label}, also: {_said(fact, words(fact.value))}" for fact in rest]


def _settings(value: Any) -> str:
    if not isinstance(value, Mapping):
        return str(value)
    parts = []
    for name, setting in value.items():
        if name == "adds":
            parts.append("adds " + ", ".join(map(str, setting)))
        else:
            parts.append(f"{_SETTING_NAMES.get(name, name.replace('_', ' '))} {_number(setting)}")
    return ", ".join(parts)


def _number(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def _merged(answer: Answer) -> Answer:
    """One fact per source for settings that a source gives one by one (the app's fixed values)."""

    merged: dict[Any, Fact] = {}
    for index, fact in enumerate(answer.facts):
        mapping = isinstance(fact.value, Mapping)
        key = (fact.source, fact.date, fact.scope) if mapping else index
        known = merged.get(key)
        merged[key] = (
            fact
            if known is None
            else replace(
                known,
                value={**known.value, **fact.value},
                claims={**known.claims, **fact.claims},
            )
        )
    return Answer(tuple(merged.values()))


def _keep_rate(rate: KeepRate) -> str:
    text = rate.describe()
    return f"{text}; {rate.difference}" if rate.difference else text


def _rating(value: Mapping[str, Any]) -> str:
    result = str(value.get("result") or "").strip()
    score = value.get("score")
    said = ", ".join(filter(None, (result, "" if score is None else f"score {_number(score)}")))
    return f"{value.get('measure') or 'rating'}: {said or NOT_KNOWN_TEXT}"


def _speed(speed: Speed) -> str:
    text = f"{speed.stage} {speed.seconds:g} s".strip()
    if speed.low is not None and speed.high is not None:
        text += f" (from {speed.low:g} to {speed.high:g} s)"
    if speed.warm_cold not in ("", "unknown"):
        text += f", {speed.warm_cold}"
    if speed.host not in ("", "unknown"):
        text += f", PC memory {speed.host}"
    return f"{text}, {speed.settings}" if speed.settings else text


# -- the five blocks ----------------------------------------------------------------------------------------------


def _worth(model: ModelRecord) -> Block:
    keep, keep_more = _worded(
        "Keep rate", model.keep_rate, _keep_rate, unknown="no keep or delete decision yet"
    )
    works, works_more = _worded("Works here", model.works, str)
    more = [*keep_more, *works_more]
    for fact in model.keep_rate.facts:
        if fact.value.delete_reasons:
            reasons = ", ".join(f"{name} {count}" for name, count in fact.value.delete_reasons)
            more.append(f"Deleted for: {reasons}")
    if model.ratings.facts:
        more.extend(
            f"Rating, {_said(f, _rating(f.value))}" for f in _best_first(model.ratings.facts)
        )
    else:
        more.append(f"Ratings: {NOT_KNOWN_TEXT}")
    for label, answer in (("Good at", model.pros), ("Weak at", model.cons), ("Note", model.notes)):
        more.extend(f"{label}: {_said(fact, str(fact.value))}" for fact in answer.facts)
    return Block(WORTH, HEADINGS[WORTH], (*keep, *works), tuple(more))


def _best(model: ModelRecord) -> Block:
    lines, more = _worded("Best settings", _merged(model.best_settings), _settings)
    for fact in model.settings_used.facts:
        used = {name: values[0][0] for name, values in fact.value.items() if values}
        lines.append(f"Most used: {_said(fact, _settings(used))}. This is habit, not advice.")
    return Block(BEST, HEADINGS[BEST], tuple(lines), tuple(more))


def _speed_and_lora(model: ModelRecord) -> Block:
    lines, more = _worded("Speed", model.speed, _speed)
    lora, lora_more = _worded("LoRA", model.lora, str)
    more.extend(lora_more)
    for name, answer in model.features.items():
        if name != "lora":
            shown, rest = _worded(_FEATURE_NAMES.get(name, name.replace("_", " ")), answer, str)
            more.extend((*shown, *rest))
    return Block(SPEED, HEADINGS[SPEED], (*lines, *lora), tuple(more))


def _failure_rank(fact: Fact) -> int:
    group = fact.value
    if not isinstance(group, FailureGroup):
        return 3
    return 1 if group.completed_after is None else 2 if group.completed_after else 0


def _failure(fact: Fact) -> str:
    group = fact.value
    if not isinstance(group, FailureGroup):
        return f"Failures: {_said(fact, str(group))}"
    lead = {0: "Still open: ", 1: "", 2: "Not seen lately: "}[_failure_rank(fact)]
    scope = _scope(fact)
    return f"{lead}{describe_failure(group)}{f' ({scope})' if scope else ''}"


def _fails(model: ModelRecord) -> Block:
    refused = [
        f"The app refuses it: {_said(fact, str(fact.value))}"
        for fact in model.works.facts
        if fact.source == SOURCE_POLICY and fact.claims.get("runs") == "no"
    ]
    newest = sorted(model.failures.facts, key=lambda fact: fact.date, reverse=True)
    listed = [*refused, *(_failure(fact) for fact in sorted(newest, key=_failure_rank))]
    more = listed[2:]
    more.extend(f"Limit: {_said(fact, str(fact.value))}" for fact in model.limits.facts)
    lines = listed[:2] or [
        f"Failures: {NOT_KNOWN_TEXT} (no failure and no completed run is recorded)"
    ]
    return Block(FAILS, HEADINGS[FAILS], tuple(lines), tuple(more))


def _next(answer: NextTest) -> Block:
    return Block(NEXT, HEADINGS[NEXT], (answer.sentence,))


def build_page(
    model: ModelRecord,
    next_test: NextTest = NEXT_UNKNOWN,
    *,
    title: str = "",
    problems: Sequence[str] = (),
) -> ModelPage:
    note = f"Some of this could not be read: {' '.join(problems)}" if problems else ""
    blocks = (_worth(model), _best(model), _speed_and_lora(model), _fails(model), _next(next_test))
    return ModelPage(title or model.name, blocks, note)


def message_page(title: str, note: str, next_test: NextTest | None = None) -> ModelPage:
    """A page without facts: still reading, or why there are none. The next test does not wait for them."""

    return ModelPage(title, (_next(next_test),) if next_test else (), note)


def next_test_of(view: NextTestView) -> NextTest:
    """The first answer of What Should I Test Next?, or its reason for having none, in one sentence."""

    first = view.primary
    if first is None:
        return NextTest(view.status)
    said = f"{first.title}: {first.purpose}" if first.purpose else first.title
    if first.ready:
        return NextTest(said)
    if first.button:
        return NextTest(f"Your step first: {said}")
    why = next(iter((*first.blockers, *first.reasons)), "") or view.status
    return NextTest(f"Nothing to start now: {why}")


__all__ = [
    "BEST",
    "FAILS",
    "NEXT",
    "NEXT_PENDING",
    "NEXT_UNKNOWN",
    "SPEED",
    "WORTH",
    "Block",
    "ModelPage",
    "NextTest",
    "build_page",
    "message_page",
    "next_test_of",
    "select_record",
]
