"""MODEL-PAGE part 3: the ``model_pages`` sections, one compact record a model for the phone's model page.

What is said comes from ``src.learning.model_facts``; here it is only put into short lines, so the phone draws it and
decides nothing. The first read takes long, so it runs on a worker thread of its own; until it is done the head says so,
and a phone that finds no head at all is talking to an older PC app. The records are split over ``model_pages/<n>`` as
``sections_analytics`` splits its page. The app's open job repository is used, never a second connection.

No file path, hash or prompt text leaves the PC: a line is cleaned of them before it is sent (``said``), and what
a recipe adds is named without its words.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Final

from src.analytics.model_catalogue import default_catalogue_path, load_catalogue
from src.app.phone_control.plan import ControlContext, Section, SectionSource, StillWorking
from src.app.phone_control.prep_worker import PrepWorker
from src.app.phone_control.sections_learned import words
from src.app.review_gateway_protocol import encode_json
from src.learning.model_facts import (
    CLASH,
    KIND_IMAGE,
    SOURCE_POLICY,
    Answer,
    Fact,
    KeepRate,
    ModelFactsReport,
    ModelRecord,
    Speed,
    describe_failure,
    match_entry,
)
from src.learning.model_record_gaps import record_gaps
from src.learning.model_run_history import FailureGroup
from src.utils import review_gateway_flags as gateway_flags

log = logging.getLogger(__name__)

FEATURE: Final = gateway_flags.MODEL_PAGES
#: The gateway feature for ``next`` and ``gaps`` (an older gateway would refuse a section that holds them).
NEXT_FEATURE: Final = gateway_flags.MODEL_NEXT_TESTS
SECTION: Final = "model_pages"
_UNREADABLE: Final = (
    OSError,
    sqlite3.Error,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    RuntimeError,
)
READING: Final = "reading"
READY: Final = "ready"
FAILED: Final = "failed"
BUILD_SECONDS: Final = 60.0
#: How often the sources are looked at again; the reader itself keeps the job history this long.
READ_EVERY: Final = 600.0
MAX_FACTS: Final = 6
_MAX_PAGES: Final = 100
_MAX_LINE: Final = 260
_KEY: Final = "models"

#: A Windows, network or Unix path, with the spaces its folders may have.
_PATH = re.compile(
    r"""(?:\b[A-Za-z]:[\\/]|\\\\|(?<![\w/.])(?:~|\.{1,2})?/(?=[\w.-]+/))[^"'<>|\r\n,;()]*"""
)
_HASH = re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{10,}\b", re.IGNORECASE)
#: A message that quotes a prompt says so before the words; everything after that is left out.
_PROMPT = re.compile(r"\b((?:negative[ _]?)?prompt)\b['\"]?\s*[:=].*", re.IGNORECASE | re.DOTALL)
_SETTINGS: Final = {
    "steps": "Steps",
    "cfg_scale": "CFG",
    "sampler_name": "Sampler",
    "scheduler": "Scheduler",
    "size": "Size",
    "vae": "VAE",
    "distilled_cfg_scale": "Distilled CFG",
}
_ADDS: Final = {"prompt text": "prompt text", "negative text": "negative prompt text"}

_Read = Callable[[threading.Event], tuple[ModelFactsReport, Mapping[str, Any] | None]]
_Next = Callable[[threading.Event], Mapping[str, Mapping[str, Any]]]


def said(text: Any, limit: int = _MAX_LINE) -> str:
    """One line that may leave the PC."""

    found = _PATH.sub("(a file on the PC)", str(text or ""))
    found = _PROMPT.sub(r"\1 (left out)", found)
    return words(_HASH.sub("…", found), limit)


def setting_name(name: str) -> str:
    return _SETTINGS.get(name) or name.replace("_", " ").capitalize()


def _setting(name: str, value: Any) -> str:
    return f"{setting_name(name)} {f'{value:g}' if isinstance(value, float) else value}"


def _adds(lines: Iterable[str]) -> list[str]:
    return [_ADDS.get(line.partition(":")[0], line) for line in lines]


def _speed(value: Speed) -> str:
    seconds = f"{value.seconds:g} s"
    if value.low is not None and value.high is not None:
        seconds += f" ({value.low:g} to {value.high:g})"
    kind = "" if value.warm_cold == "unknown" else value.warm_cold
    host = "" if value.host == "unknown" else f"PC memory {value.host}"
    return ", ".join(part for part in (seconds, value.stage, kind, host, value.settings) if part)


def _used(value: Mapping[str, Any]) -> str:
    parts = []
    for name, found in value.items():
        shown = ", ".join(f"{one} ({count} runs)" for one, count in found[:2])
        parts.append(f"{setting_name(name)} {shown}")
    return "; ".join(parts)


def _keep_rate(value: KeepRate) -> str:
    text = value.describe()
    if value.difference:
        text += f"; {value.difference}"
    if value.delete_reasons:
        why = ", ".join(f"{reason} ({count})" for reason, count in value.delete_reasons[:3])
        text += f"; deleted for: {why}"
    return text


def _text(name: str, value: Any) -> str:
    if isinstance(value, KeepRate):
        return _keep_rate(value)
    if isinstance(value, Speed):
        return _speed(value)
    if isinstance(value, FailureGroup):
        # Cleaned before it is put into the sentence, so what happened since is never cut with it.
        return describe_failure(replace(value, message=said(value.message, 120)))
    if name == "limits":  # "sampler_name must be one of ...": the setting comes first
        setting, _, rest = str(value).partition(" ")
        return f"{setting_name(setting)} {rest}" if setting in _SETTINGS else str(value)
    if not isinstance(value, Mapping):
        return str(value)
    if name == "settings_used":
        return _used(value)
    if name == "ratings":
        score = value.get("score")
        shown = [str(value.get(key) or "") for key in ("measure", "result")]
        scored = "" if score is None or score == "" else f" ({score})"
        return ": ".join(part for part in shown if part) + scored
    settings = [_setting(key, found) for key, found in value.items() if key != "adds"]
    adds = _adds(value.get("adds") or ())
    return ", ".join(settings) + (f"; adds {', '.join(adds)}" if adds else "")


def _when(fact: Fact) -> str:
    return said(f"{fact.date_note} {fact.date}".strip(), 60)


def _merged(facts: Sequence[Fact]) -> list[Fact]:
    """The app's rules come one setting at a time; they are one line."""

    kept: list[Fact] = []
    place: dict[str, int] = {}
    for fact in facts:
        if fact.source != SOURCE_POLICY or not isinstance(fact.value, Mapping):
            kept.append(fact)
        elif fact.scope not in place:
            place[fact.scope] = len(kept)
            kept.append(fact)
        else:
            before = kept[place[fact.scope]]
            kept[place[fact.scope]] = replace(
                before,
                value={**before.value, **fact.value},
                claims={**before.claims, **fact.claims},
            )
    return kept


def _disputed_first(facts: Sequence[Fact]) -> list[Fact]:
    """Both sides of a clash are sent, however many other facts there are."""

    values: dict[tuple[str, str], set[str]] = {}
    for fact in facts:
        for name, value in fact.claims.items():
            values.setdefault((fact.scope, name), set()).add(value)
    seen: set[tuple[str, str, str]] = set()

    def rank(fact: Fact) -> int:
        """0: the first to say its side of a clash; 1: says it again; 2: not part of one."""

        sides = {
            (fact.scope, name, value)
            for name, value in fact.claims.items()
            if len(values[(fact.scope, name)]) > 1
        }
        new = sides - seen
        seen.update(sides)
        return 0 if new else 1 if sides else 2

    ranked = [(rank(fact), fact) for fact in facts]
    return [fact for _rank, fact in sorted(ranked, key=lambda pair: pair[0])]


def answer(name: str, found: Answer) -> dict[str, Any]:
    facts = _merged(found.facts)
    if found.state == CLASH:
        facts = _disputed_first(facts)
    sent: dict[str, Any] = {
        "ask": name,
        "state": found.state,
        "facts": [
            {
                "text": said(_text(name, fact.value)) or "-",
                "source": said(fact.source, 100),
                "when": _when(fact),
                "scope": fact.scope,
            }
            for fact in facts[:MAX_FACTS]
        ],
    }
    if len(facts) > MAX_FACTS:
        sent["more"] = len(facts) - MAX_FACTS
    return sent


def _app_limits(found: Answer) -> Answer:
    """What the app allows. What is fixed is said under the best settings already."""

    return Answer(
        tuple(
            fact
            for fact in found.facts
            if fact.source == SOURCE_POLICY and " is fixed at " not in str(fact.value)
        )
    )


def _fixed(record: ModelRecord) -> list[str]:
    names = [
        said(setting_name(name), 40)
        for fact in record.best_settings.facts
        if fact.source == SOURCE_POLICY and isinstance(fact.value, Mapping)
        for name in fact.value
    ]
    return list(dict.fromkeys(names))[:12]


def model_entry(
    record: ModelRecord,
    identity: str,
    entries: Sequence[str],
    next_tests: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    asked = {
        "keep_rate": record.keep_rate,
        "ratings": record.ratings,
        "works": record.works,
        "best_settings": record.best_settings,
        "settings_used": record.settings_used,
        "limits": _app_limits(record.limits),
        "speed": record.speed,
        "lora": record.lora,
        "failures": record.failures,
    }
    entry: dict[str, Any] = {
        "id": identity,
        # As the Learned cards name their model, so the phone finds the card about this one.
        "key": words(record.key, 120),
        "name": said(record.name, 120),
        "fixed": _fixed(record),
        "entries": list(entries),
        "answers": [
            answer(name, found) for name, found in asked.items() if name != "limits" or found.facts
        ],
    }
    rates = [fact.value for fact in record.keep_rate.facts if isinstance(fact.value, KeepRate)]
    if len(rates) == 1 and rates[0].decisions:
        rate = rates[0]
        entry["keep"] = {"kept": rate.kept, "deleted": rate.deleted, "few": rate.too_few}
    if next_tests:
        entry["next"] = dict(next_tests)
    return entry


def catalogue_entries(
    report: ModelFactsReport, catalogue: Mapping[str, Any] | None
) -> dict[int, list[str]]:
    """Place in ``report.models`` -> the catalogue entries about that model, by the record's own joining rule."""

    found: dict[int, list[str]] = {}
    models: list[Any] = []
    for place, record in enumerate(report.models):
        joins = [f.joined_by for f in record.family.facts if f.source == SOURCE_POLICY]
        profile = next((j.removeprefix("profile ") for j in joins if j.startswith("profile ")), "")
        file = SimpleNamespace(key=record.key)
        models.append(SimpleNamespace(file=file, policy=None, profile_id=profile, place=place))
    for row in (catalogue or {}).get("models") or ():
        if row.get("area") == KIND_IMAGE:
            matched: list[Any] = list(match_entry(row, models)[0])
            for model in matched:
                found.setdefault(model.place, []).append(str(row.get("id") or "")[:120])
    return found


def model_entries(
    report: ModelFactsReport,
    catalogue: Mapping[str, Any] | None = None,
    next_tests: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    about = catalogue_entries(report, catalogue)
    seen: dict[str, int] = {}
    sent = []
    for place, record in enumerate(report.models):
        identity = words(record.key, 120)
        seen[identity] = seen.get(identity, 0) + 1
        # Two files of one name are two models; their place among them tells them apart, never their hash.
        if seen[identity] > 1:
            identity += f" ({seen[identity]})"
        tests = (next_tests or {}).get(record.key) if record.kind == KIND_IMAGE else None
        sent.append(model_entry(record, identity, about.get(place, [])[:8], tests))
    return sent


def gap_lists(report: ModelFactsReport) -> dict[str, list[str]]:
    """What the files and the catalogue do not share, cleaned and capped; {} when there is nothing to say."""

    gaps = record_gaps(report)
    lists = {"no_file": gaps.no_file, "no_record": gaps.no_record}
    return {key: [said(name, 80) for name in names[:60]] for key, names in lists.items() if names}


def paged(
    entries: Sequence[Mapping[str, Any]],
    problems: Sequence[str],
    limit: int,
    gaps: Mapping[str, list[str]] | None = None,
) -> tuple[Section, ...]:
    """The pages and their head, each body at most ``limit`` bytes."""

    said_problems = [said(problem, 200) for problem in problems[:4]]
    copy = hashlib.sha256(json.dumps([entries, said_problems, gaps or {}]).encode()).hexdigest()[
        :16
    ]
    room = 64  # the body around the models
    pages: list[list[Mapping[str, Any]]] = []
    used = limit
    for entry in entries:
        size = len(encode_json(entry)) + 1
        if used + size > limit:
            pages.append([])
            used = room
        pages[-1].append(entry)
        used += size
    truncated = len(pages) > _MAX_PAGES
    pages = pages[:_MAX_PAGES]
    head = {
        "copy": copy,
        "state": READY,
        "pages": len(pages),
        "count": sum(len(page) for page in pages),
        "problems": said_problems,
    }
    if gaps:
        head["gaps"] = dict(gaps)
    # The head last: a phone told of a new copy then finds its pages.
    return (
        *(
            Section(f"{SECTION}/{n}", {"copy": copy, "models": list(page)})
            for n, page in enumerate(pages)
        ),
        Section(SECTION, head, truncated),
    )


def _waiting(state: str) -> tuple[Section, ...]:
    body = {"copy": "", "state": state, "pages": 0, "count": 0, "problems": []}
    return (Section(SECTION, body),)


def without_next_tests(sections: Iterable[Section]) -> tuple[Section, ...]:
    """The same pages for an older gateway: no next tests and no gaps."""

    kept = []
    for section in sections:
        body = {name: value for name, value in section.body.items() if name != "gaps"}
        if "models" in body:
            body["models"] = [
                {name: value for name, value in model.items() if name != "next"}
                for model in body["models"]
            ]
        kept.append(Section(section.name, body, section.truncated))
    return tuple(kept)


class ModelPagesSource:
    """Reads on its worker, keeps the sections made, and hands them out until the next read is done."""

    def __init__(
        self,
        context: ControlContext,
        limit: int,
        *,
        read: _Read | None = None,
        next_tests: _Next | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._context = context
        self._limit = limit
        self._read = read or self._read_facts
        self._next = next_tests or self._read_next_tests
        self._clock = clock
        self._worker = PrepWorker("PhoneModelFacts")
        self._reader: Any = None
        self._sections: tuple[Section, ...] = _waiting(READING)
        self._asked: float | None = None

    def _read_facts(
        self, cancel: threading.Event
    ) -> tuple[ModelFactsReport, Mapping[str, Any] | None]:
        from src.learning.model_facts_reader import ModelFactsReader

        if self._reader is None:
            assert self._context.records_path is not None
            self._reader = ModelFactsReader(
                records_path=self._context.records_path, repository=self._context.repository
            )
        report = self._reader.read(cancelled=cancel.is_set)
        return report, load_catalogue(default_catalogue_path()).doc

    def _work(self, cancel: threading.Event) -> tuple[Section, ...]:
        report, catalogue = self._read(cancel)
        entries = model_entries(report, catalogue, self._next(cancel))
        return paged(entries, report.problems, self._limit, gap_lists(report))

    def _read_next_tests(self, cancel: threading.Event) -> Mapping[str, Mapping[str, Any]]:
        from src.app.phone_control.model_next_tests import read_next_tests

        return read_next_tests(self._context, cancel)

    def due(self) -> bool:
        """A read has ended and nobody has its sections yet."""

        return self._worker.started(_KEY) and not self._worker.busy()

    def __call__(self) -> tuple[Section, ...]:
        if self._context.records_path is None or self._context.repository is None:
            return ()
        now = self._clock()
        running = self._worker.started(_KEY)
        if not running:
            if self._asked is not None and now - self._asked < READ_EVERY:
                return self._sections
            self._asked = now
        try:
            self._sections = self._worker.run(_KEY, self._work)
        except StillWorking:
            pass
        except _UNREADABLE as error:  # the last good pages stay; with none the phone is told
            log.warning("The model pages could not be read (%s)", type(error).__name__)
            if not self._sections[-1].body["copy"]:
                self._sections = _waiting(FAILED)
        return self._sections


def section_sources(context: ControlContext, limit: int) -> tuple[SectionSource, ...]:
    source = ModelPagesSource(context, limit)
    return (
        SectionSource(
            lambda: without_next_tests(source()),
            BUILD_SECONDS,
            due=source.due,
            feature=FEATURE,
            without=NEXT_FEATURE,
        ),
        SectionSource(source, BUILD_SECONDS, due=source.due, feature=NEXT_FEATURE),
    )


__all__ = [
    "FEATURE",
    "NEXT_FEATURE",
    "SECTION",
    "ModelPagesSource",
    "answer",
    "catalogue_entries",
    "model_entries",
    "paged",
    "said",
    "section_sources",
    "without_next_tests",
]
