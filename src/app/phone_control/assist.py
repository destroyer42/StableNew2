"""PHONE-CONTROL P7 (CTL-ASSIST): the ``assist`` control (design section 8, W8; owner decision Q7).

The phone asks for help with the form it shows: **What next?** (``rework_advice``) after a rework that missed, or
**Suggest** (``prompt_rewrite``) in the prompt editor. The PC asks its existing AI Assist service
(``AppController.ai_assist``, the desktop's own single-flight path) and answers with suggestions written as the form's
own descriptor keys and values, which the phone puts into that form. **Nothing is queued here**: an answer has no job,
no change and no confirm step, and the owner still sees the summary of what they then ask for.

* The AI sees the form's settings (label, bounds or choices, this picture's value, what was tried), the picture's
  prompts and the owner's words. Never the pictures (Q7).
* Its answer is untrusted input, checked again against the form's current descriptors exactly like a phone request
  (``validate.validate_settings``): a key the form does not have is dropped, a value it does not allow is dropped, a
  number outside its bounds is clamped and marked, text is one plain line of bounded length.
* The answer is asynchronous: until the worker has answered, the request is ``StillWorking`` (the record stays
  unanswered and is asked again every sync cycle). When the AI cannot answer (not set up, cannot load, generation
  running, busy too long, no usable answer) the request is refused ``assist_unavailable`` with a closed reason in
  ``result.assist.unavailable``, so the phone can say why.
* ``motion_ideas`` (MOTION-PROMPTS) asks for 1 to 3 motion phrases for a picture or a clip's last frame, answered in
  the same suggestion shape (``{values: {motion}}``); the asking and checking are ``phone_control.motion_prompts``'.
  This handler also publishes that package's ``motion_prompts`` section.
* The ``assist`` section says in one closed word whether an ask would be answered now (``AiAssistIntegration.readiness``),
  so the phone can show it beside the AI buttons before the owner asks.
* ``slot_proposal`` is about a row of a pack, not a picture (design 8): the target is the pack and its digest, and
  the answer is ``result.assist.variations``. ``phone_control.pack_ask`` builds and judges it.
* A refusal that the desktop would offer to retry says so (``result.assist.retry``). The same ask with ``retry``
  sends exactly the refused question to the uncensored model, once, and only when the owner presses for it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from src.ai_assist.contracts import (
    KEPT_MEASURES,
    MAX_ADVICE,
    MAX_ADVICE_LINE_CHARS,
    MAX_ADVICE_SETTINGS,
    MAX_ADVICE_VALUE_CHARS,
    MAX_TEXT_CHARS,
    AssistOutcome,
    AssistRequest,
    OutcomeCode,
    SuggestionKind,
)
from src.ai_assist.framing import ADVICE_RESERVED_MARKERS
from src.ai_assist.review_terms import WHOLE_IMAGE
from src.ai_assist.status import READINESS
from src.ai_assist.validators import asked_settings
from src.app.phone_control import assist_say, motion_prompts, pack_ask
from src.app.phone_control.assist_kept import IMAGE_SUFFIXES as _IMAGE_SUFFIXES
from src.app.phone_control.assist_kept import Kept, kept_settings
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
    StillWorking,
)
from src.app.phone_control.validate import (
    SettingError,
    plain_words,
    validate_settings,
)
from src.app.review_gateway_protocol import ControlRequest
from src.app.review_gateway_settings import SETTINGS, descriptors, listed_samplers, recorded_values
from src.review.ai_looks import SUGGESTION, LookIndex

log = logging.getLogger(__name__)

ASKS = frozenset(
    {"prompt_rewrite", "slot_proposal", "rework_advice", motion_prompts.ASK, assist_say.ASK}
)
#: The owner's words (design 9: 300 characters).
MAX_WORDS = 300
MAX_WHY = 300
MAX_LABEL = 200
#: How long an answer may take once the worker has it, how long an ask waits for another AI request to finish, and how
#: long suggestions are kept for the same ask again (an acknowledgement that did not arrive, a double tap). A refusal
#: is never kept: asked again, the AI is asked again, since what stopped it (generation, another ask) may have passed.
ANSWER_SECONDS = 300.0
BUSY_SECONDS = 90.0
KEEP_SECONDS = 60.0
MAX_KEPT = 64
#: The gateway feature of the ``assist`` section and of ``worker_away``.
READY_FEATURE = "assist_ready"
SAY_FEATURE = "assist_say"
#: The one word the phone sends to ask a refused question of the uncensored model; it never names a model.
RETRY = "uncensored"
#: The asks a refusal may be retried for: motion Suggest has no such button (owner, 2026-11-27).
RETRYABLE = ASKS - {motion_prompts.ASK}
#: How long a refused question is held for that press, and how many; in memory only.
REFUSED_SECONDS = 15 * 60.0
MAX_REFUSED = 16
#: A retry that sends nothing: not held, the form or pack is not what it was, or the approval is gone.
_GONE = "retry_gone"
#: Why the AI could not answer (``result.assist.unavailable``): closed, never service text.
UNAVAILABLE = frozenset(
    {
        "not_set_up",
        "cannot_load",
        "generating",
        "busy",
        "timed_out",
        "no_answer",
        "refused",
        "nothing_usable",
        "worker_away",
        _GONE,
    }
)
_REASONS = {
    OutcomeCode.UNAVAILABLE: "not_set_up",
    OutcomeCode.NOT_INSTALLED: "not_set_up",
    OutcomeCode.INTEGRITY_FAILED: "not_set_up",
    OutcomeCode.EGRESS_NOT_ATTESTED: "not_set_up",
    OutcomeCode.RESOURCE_INSUFFICIENT: "cannot_load",
    OutcomeCode.GENERATION_ACTIVE: "generating",
    OutcomeCode.YIELDED_TO_GENERATION: "generating",
    OutcomeCode.BUSY: "busy",
    OutcomeCode.TIMEOUT: "timed_out",
    OutcomeCode.CANCELLED: "timed_out",
    OutcomeCode.MALFORMED: "no_answer",
    OutcomeCode.INVALID_REQUEST: "no_answer",
    OutcomeCode.REFUSED_BY_MODEL: "refused",
}
#: What happened on the way to the AI worker, where the outcome code alone would say that AI help is not set up.
_WORKER_AWAY = frozenset(
    {
        "remote_health_timeout",
        "remote_health_http_error",
        "remote_generation_http_error",
        "remote_disconnected",
        "remote_response_lost",
        "remote_transport_error",
        "remote_invalid_http",
    }
)
#: A text setting longer than an answer's value is offered as words added at its end.
_ADDED = MAX_ADVICE_VALUE_CHARS
#: The starts of the lines saying what went into a question; the phone draws a line that starts "Used what ".
_USED = "Used what the AI saw: "
_USED_KEPT = "Used what you keep with this model: "
_LINE_CHARS = 200  # a summary line the phone is sent
#: Keys the AI never suggests: how a form works, not what a picture is made with.
_NOT_OFFERED = frozenset({"mode"})
_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)")
_ON = frozenset({"on", "true", "yes", "1"})
_OFF = frozenset({"off", "false", "no", "0"})
_CHANGES = {
    "clarified_wording": "clearer wording",
    "reordered_terms": "the important words first",
    "removed_redundancy": "repeats removed",
    "adapted_dialect": "wording this model reads better",
    "added_detail": "more detail",
    "shortened": "shorter",
}


def readiness(app: Any) -> str:
    """Whether the app's AI Assist would answer an ask now, as one closed word; ``off`` when it cannot say."""

    service = getattr(app, "ai_assist", None)
    try:
        state = service.readiness() if service is not None else "off"
    except Exception as error:  # noqa: BLE001 - a status the phone shows never stops the sync
        log.debug("The AI readiness could not be read (%s)", type(error).__name__)
        return "off"
    return state if state in READINESS else "off"


def _why_not(outcome: AssistOutcome) -> str:
    """The closed reason for an outcome without a suggestion."""

    reason = _REASONS.get(outcome.code, "no_answer")
    if outcome.reason in _WORKER_AWAY and outcome.code is OutcomeCode.UNAVAILABLE:
        return "worker_away"
    if outcome.details.get("fallback") is True and reason in (
        "not_set_up",
        "cannot_load",
        "generating",
    ):
        return "worker_away"  # the PC's own AI only stands in: that it could not is not what went wrong
    return reason


def _refuse(ask: str, target: str, reason: str, retry: bool = False) -> ActionRefused:
    offer = {"retry": RETRY} if retry else {}
    return ActionRefused(
        "assist_unavailable",
        result={"ask": ask, "for": target, "unavailable": reason, **offer},
    )


def _approval(service: Any, outcome: AssistOutcome) -> Any:
    """What a refused question may be sent with now, by the desktop's own rule; ``None``: no retry."""

    try:
        return service.refusal_retry_model(outcome)
    except Exception as error:  # noqa: BLE001 - without an answer there is no retry
        log.debug("The retry could not be judged (%s)", type(error).__name__)
        return None


def _shown(value: Any) -> str:
    if value is True:
        return "on"
    if value is False:
        return "off"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _plain(text: str, limit: int) -> str:
    """One line for the AI's data block: never a marker of that block."""

    try:
        words, _cut = plain_words(text, limit)
    except SettingError:
        return ""
    return "" if any(marker in words for marker in ADVICE_RESERVED_MARKERS) else words


# -- what the AI is told ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Vocabulary:
    """The settings the AI may name, with the base a long text is added to."""

    specs: Mapping[str, Mapping[str, Any]]
    lines: tuple[tuple[str, str], ...]
    bases: Mapping[str, str] = field(default_factory=dict)
    tried: Mapping[str, Any] = field(default_factory=dict)
    picture: Mapping[str, Any] = field(default_factory=dict)


def _kind_text(spec: Mapping[str, Any], long_text: bool) -> str:
    kind = spec.get("kind")
    if kind in ("number", "integer"):
        whole = "a whole number" if kind == "integer" else "a number"
        low, high = spec.get("min"), spec.get("max")
        if low is not None and high is not None:
            return f"{whole} from {_shown(low)} to {_shown(high)}"
        return whole
    if kind == "choice":
        names = [
            item if isinstance(item, str) else item.get("id", "")
            for item in spec.get("choices", ())
        ]
        listed = [name for name in names if isinstance(name, str) and name.isprintable()]
        return "one of: " + " | ".join(listed[:24])
    if kind == "toggle":
        return "on or off"
    if kind == "seed":
        return "keep, random or a whole number"
    return "words to add at its end" if long_text else "a few plain words"


def vocabulary(
    descriptor_set: Mapping[str, Any],
    tried: Mapping[str, Any],
    picture: Mapping[str, Any],
    bases: Mapping[str, str],
) -> Vocabulary:
    """The closed list for ``rework_advice``: each offered setting as one code-made line. Pure."""

    specs: dict[str, Mapping[str, Any]] = {}
    lines: list[tuple[str, str]] = []
    for spec in descriptor_set.get("settings", ()):
        key, kind = spec.get("key"), spec.get("kind")
        if not isinstance(key, str) or key in _NOT_OFFERED or kind in (None, "attest"):
            continue
        long_text = kind == "text" and (spec.get("max_length") or 0) > _ADDED
        if long_text and not bases.get(key):
            continue  # without the text it is added to, a suggestion could only replace it
        label = _plain(str(spec.get("label") or key), 60) or key
        parts = [f"{label}: {_kind_text(spec, long_text)}"]
        if key in picture:
            parts.append(f"this picture {_plain(_shown(picture[key]), 60)}")
        if key in tried:
            shown = _plain(_shown(tried[key]), 80)
            parts.append(f"tried {shown}" if shown else "tried a change")
        help_text = _plain(str(spec.get("help") or ""), 120)
        if help_text:
            parts.append(help_text)
        line = "; ".join(part for part in parts if part)[:MAX_ADVICE_LINE_CHARS].rstrip()
        if not _plain(line, MAX_ADVICE_LINE_CHARS):
            continue
        specs[key] = spec
        lines.append((key, line))
        if len(lines) >= MAX_ADVICE_SETTINGS:
            break
    return Vocabulary(specs, tuple(lines), dict(bases), dict(tried), dict(picture))


# -- what an earlier look saw -------------------------------------------------------------------------------------


def saved_findings(context: ControlContext, item: tuple[Path, str]) -> tuple[tuple[str, str], ...]:
    """The ``(category, region)`` pairs the automatic look saved for this picture that its owner may see now.

    ``LookIndex.look_for`` applies the hide-until-rated rule, so a hidden look gives nothing and leaves no trace.
    Extra information: without records, or when they cannot be read, the ask goes on without it."""

    path, file_sha256 = item
    records = context.records_path
    if records is None or path.suffix.lower() not in _IMAGE_SUFFIXES:
        return ()
    try:
        view = LookIndex.read(records).look_for(file_sha256)
    except Exception as error:  # noqa: BLE001 - the ask does not need it
        log.debug("The saved looks could not be read (%s)", type(error).__name__)
        return ()
    return tuple(dict.fromkeys(view.findings)) if view.status == SUGGESTION else ()


def used_lines(findings: tuple[tuple[str, str], ...]) -> tuple[str, ...]:
    """What went into the question, in the phone's plain words; as many lines as the length of one needs."""

    def line(parts: list[str]) -> str:
        return f"{_USED}{'; '.join(parts)} (unverified)"

    found = [
        f"{category.lower()}, {'whole picture' if region == WHOLE_IMAGE else region.replace('_', ' ')}"
        for category, region in findings
    ]
    return _wrapped(found, line)


def kept_lines(kept: Kept) -> tuple[str, ...]:
    """What the operator kept or rated that went into the question."""

    def line(parts: list[str]) -> str:
        return f"{_USED_KEPT}{'; '.join(parts)} (a tendency, not proof)"

    named = {
        "sampler": "sampler {}",
        "scheduler": "scheduler {}",
        "steps": "{} steps",
        "cfg": "CFG {}",
    }
    found = [
        f"{named[key].format(value)} {' and '.join(KEPT_MEASURES[measure] for measure in measures)}"
        for key, value, measures in kept
    ]
    return _wrapped(found, line)


def _wrapped(found: list[str], line: Callable[[list[str]], str]) -> tuple[str, ...]:
    lines: list[str] = []
    parts: list[str] = []
    for part in found:
        if parts and len(line([*parts, part])) > _LINE_CHARS:
            lines.append(line(parts))
            parts = []
        parts.append(part)
    return (*lines, line(parts)) if parts else ()


# -- what comes back ----------------------------------------------------------------------------------------------


def _converted(spec: Mapping[str, Any], text: str, base: str) -> Any:
    """The AI's text as the value the setting takes, or ``None``."""

    kind = spec.get("kind")
    words = text.strip()
    lowered = words.casefold()
    if kind in ("number", "integer"):
        found = _NUMBER.findall(words)
        if len(found) != 1:
            return None  # none, or several ("7 to 9"): never guessed
        number = float(found[0])
        if not math.isfinite(number):
            return None
        return int(round(number)) if kind == "integer" else number
    if kind == "choice":
        for item in spec.get("choices", ()):
            choice_id = item if isinstance(item, str) else item.get("id")
            label = choice_id if isinstance(item, str) else item.get("label", choice_id)
            if lowered in (str(choice_id).casefold(), str(label).casefold()):
                return choice_id
        return None
    if kind == "toggle":
        return True if lowered in _ON else False if lowered in _OFF else None
    if kind == "seed":
        if lowered in ("random", "new", "a new seed"):
            return "random"
        if lowered in ("keep", "same"):
            return "keep"
        return int(words) if words.isdigit() else None
    if kind == "text":
        if (spec.get("max_length") or 0) > _ADDED:
            return f"{base.rstrip(' ,')}, {words}" if base.strip() else None
        return words
    return None


def _change_label(spec: Mapping[str, Any], key: str, value: Any, before: Any, added: str) -> str:
    label = str(spec.get("label") or key)
    if added:
        return f'{label}: add "{added}"'[:MAX_LABEL]
    if before is None:
        return f"{label} {_shown(value)}"[:MAX_LABEL]
    return f"{label} {_shown(before)} → {_shown(value)}"[:MAX_LABEL]


def advice_suggestions(
    words: Vocabulary, advice: Any, current: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Each AI entry checked against the form's current descriptors (``current``: ``{key: spec}``). Pure.

    An entry the form does not have, or whose value it does not allow, is dropped; a number outside its bounds is
    clamped and marked; nothing that would change nothing is kept."""

    found: list[dict[str, Any]] = []
    for entry in advice:
        key = entry.key
        spec = current.get(key)
        if spec is None or key not in words.specs:
            continue
        value = _converted(spec, entry.value, words.bases.get(key, ""))
        if value is None:
            continue
        try:
            checked = validate_settings({"settings": [spec]}, {key: value})
            why, _cut = plain_words(entry.why, MAX_WHY)
        except SettingError:
            continue
        if key not in checked.values or not why:
            continue
        final = checked.values[key]
        before = words.tried.get(key, words.picture.get(key))
        if before is not None and _shown(before) == _shown(final):
            continue
        long_text = spec.get("kind") == "text" and (spec.get("max_length") or 0) > _ADDED
        added = _plain(entry.value, 120) if long_text else ""
        suggestion: dict[str, Any] = {
            "values": {key: final},
            "label": _change_label(spec, key, final, None if long_text else before, added),
            "why": why,
        }
        if key in checked.clamped:
            suggestion["note"] = "clamped"
        found.append(suggestion)
        if len(found) >= MAX_ADVICE:
            break
    return found


def rewrite_suggestions(
    outcome: AssistOutcome, current: Mapping[str, Any], before: Mapping[str, str]
) -> list[dict[str, Any]]:
    """A prompt rewrite as one suggestion for the form's ``positive`` and ``negative``. Pure."""

    suggestion = outcome.suggestion
    if suggestion is None:
        return []
    values: dict[str, Any] = {}
    for key, text in (
        ("positive", suggestion.positive_text),
        ("negative", suggestion.negative_text),
    ):
        spec = current.get(key)
        if spec is None or text is None:
            continue
        try:
            checked = validate_settings({"settings": [spec]}, {key: text})
        except SettingError:
            if key == "positive":
                return []
            continue
        if key in checked.values and checked.values[key] != " ".join(before.get(key, "").split()):
            values[key] = checked.values[key]
    if not values.get("positive"):
        return []
    named = [_CHANGES[code] for code in suggestion.changes if code in _CHANGES]
    why = ("A rewrite: " + ", ".join(named) + ".") if named else "A clearer version of the prompt."
    return [{"values": values, "label": "Suggested prompt", "why": why}]


def _answers(asked: AssistRequest, outcome: AssistOutcome) -> bool:
    """Whether this outcome holds a suggestion for this very question."""

    suggestion = outcome.suggestion
    return (
        suggestion is not None
        and outcome.request_id == asked.request_id
        and suggestion.request_id == asked.request_id
        and suggestion.kind is asked.kind
    )


# -- the handler --------------------------------------------------------------------------------------------------


@dataclass
class _Asked:
    request: AssistRequest
    started: float
    outcome: AssistOutcome | None = None
    submitted: bool = False
    answered_at: float | None = None
    answer: Any = None  # the result, or the ActionRefused it ended in
    words: Vocabulary | None = None
    pack: pack_ask.PackAsk | None = None
    form: Mapping[str, Any] = field(
        default_factory=dict
    )  # the descriptors the question was built on
    refused: AssistOutcome | None = None  # of a retry: the refusal it answers
    then: _Asked | None = (
        None  # of "say what you want": the question about the picked form's settings
    )
    since: float | None = None  # of that second question: when the one limit for both began


def _key(request: ControlRequest, item: tuple[Path, str] | None, *, retry: bool = True) -> str:
    """One ask; ``retry=False`` names the ask a retry is of."""

    material = json.dumps(
        [
            {name: value for name, value in request.params.items() if retry or name != "retry"},
            list(request.settings),
            item[1] if item else sorted(dict(request.target).items()),
        ],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class AssistHandler(ControlHandler):
    """Answers ``assist`` from the PC's AI Assist service. Keeps each ask until it is answered, then briefly."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._asked: dict[str, _Asked] = {}
        self._refused: dict[str, _Asked] = {}  # refused questions a retry may still send

    # -- the section ----------------------------------------------------------------------------------------------

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        """MOTION-PROMPTS: the shared motion-prompt list, when there is an app to read it from; and whether the AI is
        ready."""

        if context.app is None:
            return ()
        from src.app.motion_prompts import source_for

        app = context.app
        return (
            SectionSource(
                lambda: (motion_prompts.motion_prompts_section(source_for(app)),),
                build_every=60.0,
            ),
            SectionSource(
                lambda: (Section("assist", {"state": readiness(app)}),),
                feature=READY_FEATURE,
                without=SAY_FEATURE,
            ),
            SectionSource(  # PHONE-AI-SAY: the same, saying this PC takes a sentence
                lambda: (Section("assist", {"state": readiness(app), "say": True}),),
                feature=SAY_FEATURE,
            ),
        )

    # -- the request --------------------------------------------------------------------------------------------

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        params = request.params
        ask = params.get("ask")
        target = params.get("for")
        if ask not in ASKS:
            raise ActionRefused("operation_unsupported")
        row_of_pack = ask == "slot_proposal"
        if row_of_pack != ("pack" in dict(request.target)) or (item is None and not row_of_pack):
            raise ActionRefused("control_unavailable")
        if not isinstance(target, str) or not re.fullmatch(r"[a-z0-9_]{1,40}", target):
            raise ActionRefused("choice_unavailable")
        retry = params.get("retry")
        if retry not in (None, RETRY):
            raise ActionRefused("choice_unavailable")
        try:
            said, _cut = plain_words(params.get("text", ""), MAX_WORDS)
        except SettingError as error:
            raise ActionRefused(error.code) from error
        current: Mapping[str, Any] = {}
        if row_of_pack:
            if target != pack_ask.TARGET:
                raise ActionRefused("choice_unavailable")
        elif ask == motion_prompts.ASK:
            if target not in motion_prompts.TARGETS:
                raise ActionRefused("choice_unavailable")
            current = {"motion": motion_prompts.MOTION_SPEC}
        elif ask == assist_say.ASK:
            if target != assist_say.TARGET:
                raise ActionRefused("choice_unavailable")
            assert item is not None
            current = dict(assist_say.action_lines(context, item[0]))  # what may be picked
        else:
            found = self._descriptor_set(context, target)
            if found is None:
                raise _refuse(ask, target, _GONE) if retry else ActionRefused("choice_unavailable")
            current = {spec["key"]: spec for spec in found.get("settings", ()) if "key" in spec}
        key = _key(request, item)
        row = None
        if row_of_pack:
            # Checked on every try, so an edited or withdrawn pack is never answered about.
            try:
                row = pack_ask.question(context, request, said, "phone-" + key[:32])
            except ActionRefused as error:
                if not retry:
                    raise
                raise _refuse(ask, target, _GONE) from error
        now = self._clock()
        with self._lock:
            self._forget(now)
            asked = self._asked.get(key)
        if asked is None:
            if retry:
                asked = self._again(_key(request, item, retry=False), key, row, current, now)
                if asked is None:
                    raise _refuse(ask, target, _GONE)
            elif row is not None:
                asked = _Asked(row.request, now, pack=row)
            else:
                assert item is not None  # only a pack ask names no picture, and it has its row
                question, words = self._question(context, ask, target, item, request, said, current)
                asked = _Asked(question, now, words=words, form=current)
            with self._lock:
                self._asked[key] = asked
                if not retry:
                    self._refused.pop(key, None)  # asked anew: an older refusal is over
        if ask == assist_say.ASK:
            assert item is not None
            answer = self._say(context, asked, item, request, said, key, current, now)
        else:
            answer = self._drive(context, asked, ask, target, current, now)
        if isinstance(answer, ActionRefused):
            if answer.result and "retry" in answer.result:
                with self._lock:
                    self._refused[key] = asked
            raise answer
        return self._compiled(ask, target, key, said, answer, asked.request)

    def _again(
        self,
        original: str,
        key: str,
        row: pack_ask.PackAsk | None,
        current: Mapping[str, Any],
        now: float,
    ) -> _Asked | None:
        """The refused question under a new request id, taken once; ``None`` when it is not held, or the form or the
        pack is not what it was."""

        with self._lock:
            held = self._refused.pop(original, None)
        if held is None or held.form != current:
            return None
        question = replace(held.request, request_id="phone-" + key[:32])
        if row is not None and row.request != question:
            return None
        return _Asked(question, now, words=held.words, pack=row, form=current, refused=held.outcome)

    def _descriptor_set(self, context: ControlContext, target: str) -> Mapping[str, Any] | None:
        from src.app.phone_control import registry  # registry imports this module

        samplers: tuple[str, ...] = ()
        if context.host is not None:
            try:
                samplers = listed_samplers(context.host.gateway_samplers())
            except Exception as error:  # noqa: BLE001 - without Forge's list the form has no sampler field
                log.debug("No sampler list for an AI ask (%s)", type(error).__name__)
        if target in SETTINGS:
            built = descriptors(target, samplers=samplers)
            return {"target": target, **built} if built is not None else None
        for handler in registry.handlers():
            if handler is self:
                continue
            for found in handler.setting_sets(context):
                if found.get("target") == target:
                    return found
        return None

    def _question(
        self,
        context: ControlContext,
        ask: str,
        target: str,
        item: tuple[Path, str],
        request: ControlRequest,
        said: str,
        current: Mapping[str, Any],
    ) -> tuple[AssistRequest, Vocabulary | None]:
        if ask == motion_prompts.ASK:
            asked_id = "phone-" + _key(request, item)[:32]
            return motion_prompts.question(context, item, asked_id, target), None
        if ask == assist_say.ASK:
            asked_id = "phone-" + _key(request, item)[:32]
            return assist_say.question(asked_id, said, tuple(current.items())), None
        tried = dict(request.settings)
        picture, prompts = self._picture(context, item[0], target)
        positive = (
            tried.get("positive") if isinstance(tried.get("positive"), str) else prompts["positive"]
        )
        negative = (
            tried.get("negative") if isinstance(tried.get("negative"), str) else prompts["negative"]
        )
        request_id = "phone-" + _key(request, item)[:32]
        if ask == "prompt_rewrite":
            if "positive" not in current or not str(positive).strip():
                raise ActionRefused("prompt_required")
            try:
                return (
                    AssistRequest(
                        request_id,
                        SuggestionKind.PROMPT_REWRITE,
                        positive_text=str(positive)[:MAX_TEXT_CHARS],
                        negative_text=str(negative)[:MAX_TEXT_CHARS],
                        content_class="sensitive",
                    ),
                    None,
                )
            except ValueError as error:
                raise ActionRefused("setting_invalid") from error
        bases = {"positive": str(positive), "negative": str(negative)}
        bases.update({key: str(value) for key, value in tried.items() if isinstance(value, str)})
        words = vocabulary({"settings": list(current.values())}, tried, picture, bases)
        if not words.lines:
            raise ActionRefused("operation_unsupported")
        try:
            question = AssistRequest(
                request_id,
                SuggestionKind.REWORK_ADVICE,
                positive_text=_plain(str(positive), MAX_TEXT_CHARS) if positive else "",
                negative_text=_plain(str(negative), MAX_TEXT_CHARS) if negative else "",
                content_class="sensitive",
                goal_text=said if not any(m in said for m in ADVICE_RESERVED_MARKERS) else "",
                setting_lines=words.lines,
                advice_findings=saved_findings(context, item),
                kept_settings=kept_settings(context, target, item[0], words.specs),
            )
        except ValueError as error:
            raise ActionRefused("setting_invalid") from error
        return question, words

    @staticmethod
    def _picture(
        context: ControlContext, path: Path, target: str
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """What the picture recorded: its settings and prompts. Extra information: unreadable leaves it out."""

        prompts = {"positive": "", "negative": ""}
        host = context.host
        if host is None:
            return {}, prompts
        values: dict[str, Any] = {}
        try:
            payload = host.gateway_recorded(path)
            values = recorded_values(target if target in SETTINGS else "another_model", payload)
        except Exception as error:  # noqa: BLE001 - the ask does not need it
            log.debug("The picture's settings could not be read (%s)", type(error).__name__)
        try:
            baseline = host.image_baseline(path)
            prompts = {
                "positive": str(baseline.get("prompt") or ""),
                "negative": str(baseline.get("negative_prompt") or ""),
            }
        except Exception as error:  # noqa: BLE001 - a clip or a picture without a recipe
            log.debug("The picture's prompts could not be read (%s)", type(error).__name__)
        return values, prompts

    # -- the worker -------------------------------------------------------------------------------------------------

    def _drive(
        self,
        context: ControlContext,
        asked: _Asked,
        ask: str,
        target: str,
        current: Mapping[str, Any],
        now: float,
    ) -> Any:
        """The answer, an ``ActionRefused``, or ``StillWorking`` raised while the worker has it."""

        with self._lock:
            if asked.answered_at is not None:
                return asked.answer
        outcome = self._outcome(context, asked, now)
        if outcome is None:
            answer: Any = _refuse(ask, target, "timed_out")
        elif outcome.code is OutcomeCode.SUGGESTION:
            answer = self._suggestions(asked, outcome, ask, target, current)
        else:
            answer = self._not_answered(context, asked, outcome, ask, target)
        return self._settle(asked, answer, now)

    def _outcome(self, context: ControlContext, asked: _Asked, now: float) -> AssistOutcome | None:
        """The worker's outcome; ``None`` once it took too long; ``StillWorking`` raised while it has it."""

        with self._lock:
            outcome = asked.outcome
        late = now - (asked.started if asked.since is None else asked.since) > ANSWER_SECONDS
        if outcome is None and not asked.submitted and not late:
            outcome = self._submit(context, asked, now)
        if outcome is None:
            if late:
                self._cancel(context, asked)
                return None
            raise StillWorking
        return outcome

    @staticmethod
    def _not_answered(
        context: ControlContext, asked: _Asked, outcome: AssistOutcome, ask: str, target: str
    ) -> ActionRefused:
        if asked.refused is not None and outcome.reason in (_GONE, "remote_approval_required"):
            return _refuse(ask, target, _GONE)
        # A retry that is refused too is never offered again.
        retry = (
            ask in RETRYABLE
            and asked.refused is None
            and _approval(getattr(context.app, "ai_assist", None), outcome) is not None
        )
        return _refuse(ask, target, _why_not(outcome), retry)

    # -- say what you want ----------------------------------------------------------------------------------------

    def _say(
        self,
        context: ControlContext,
        asked: _Asked,
        item: tuple[Path, str],
        request: ControlRequest,
        said: str,
        key: str,
        current: Mapping[str, Any],
        now: float,
    ) -> Any:
        """PHONE-AI-SAY: which action, then that form's settings, in one request and one wait on the phone. The ask is
        settled only when both are done, so neither question is sent twice. Settings that cannot be had are left out:
        the form still opens, and the answer says why in What next?'s reasons."""

        ask, target = assist_say.ASK, assist_say.TARGET
        with self._lock:
            if asked.answered_at is not None:
                return asked.answer
        outcome = self._outcome(context, asked, now) if asked.then is None else asked.outcome
        if outcome is None:
            return self._settle(asked, _refuse(ask, target, "timed_out"), now)
        if outcome.code is not OutcomeCode.SUGGESTION:
            return self._settle(
                asked, self._not_answered(context, asked, outcome, ask, target), now
            )
        if not _answers(asked.request, outcome):
            return self._settle(asked, _refuse(ask, target, "no_answer"), now)
        assert outcome.suggestion is not None
        action = outcome.suggestion.action
        if action not in dict(asked.request.action_lines):  # the list this question carried
            return self._settle(asked, _refuse(ask, target, "no_answer"), now)
        answer = assist_say.answer(action, asked.request.action_lines, outcome.details)
        if asked.then is None:
            asked.outcome = outcome  # kept while the second question is with the worker
            asked.then = self._settings_question(
                context, asked, action, item, request, said, key, now
            )
        then = asked.then
        if then is None:
            return self._settle(asked, answer, now)
        second = self._outcome(context, then, now)
        if second is None:
            failed: Any = _refuse("rework_advice", action, "timed_out")
        elif second.code is OutcomeCode.SUGGESTION:
            named = second.suggestion
            if (
                named is not None
                and _answers(then.request, second)
                and not asked_settings(then.request, named.setting_advice)
            ):
                return self._settle(asked, answer, now)  # the sentence asked for no setting
            failed = self._suggestions(then, second, "rework_advice", action, then.form)
        else:
            failed = self._not_answered(context, then, second, "rework_advice", action)
        if not isinstance(failed, ActionRefused):
            answer.update(failed)
            return self._settle(asked, answer, now)
        why = failed.result or {}
        answer.update({name: why[name] for name in ("unavailable", "retry") if name in why})
        settled = self._settle(asked, answer, now)
        if "retry" in answer and second is not None:  # the one press asks both questions again
            with self._lock:
                self._refused[key] = replace(asked, outcome=second)
        return settled

    def _settings_question(
        self,
        context: ControlContext,
        asked: _Asked,
        action: str,
        item: tuple[Path, str],
        request: ControlRequest,
        said: str,
        key: str,
        now: float,
    ) -> _Asked | None:
        """The ``rework_advice`` question for the picked action's form, or ``None`` when it has none. Its request id is
        not the phone's suggestion id, so a queued job is counted once, under the question that picked the action."""

        found = self._descriptor_set(context, action)
        if found is None:
            return None
        form = {spec["key"]: spec for spec in found.get("settings", ()) if "key" in spec}
        try:
            question, words = self._question(
                context, "rework_advice", action, item, request, said, form
            )
        except ActionRefused:
            return None
        done_by = dict(asked.request.action_lines)[action]
        first = assist_say.first_run(question, "say-" + key[:32], done_by)
        return _Asked(
            first,
            now,
            words=words,
            form=form,
            refused=asked.refused,  # a retry's approval covers both of its questions
            since=asked.started,
        )

    def _submit(self, context: ControlContext, asked: _Asked, now: float) -> AssistOutcome | None:
        service = getattr(context.app, "ai_assist", None)
        if service is None or not hasattr(service, "submit"):
            return AssistOutcome(OutcomeCode.UNAVAILABLE, asked.request.request_id, "no_service")

        def done(outcome: AssistOutcome) -> None:
            with self._lock:
                asked.outcome = outcome

        one_off: dict[str, Any] = {}
        if asked.refused is not None:  # the approval is checked again at the moment of sending
            approval = _approval(service, asked.refused)
            if approval is None:
                return AssistOutcome(OutcomeCode.UNAVAILABLE, asked.request.request_id, _GONE)
            one_off = {"one_off": approval}
        try:
            submission = service.submit(asked.request, done, **one_off)
        except Exception as error:  # noqa: BLE001 - the phone is answered, never left waiting
            log.warning(
                "An AI ask from the phone could not be submitted (%s)", type(error).__name__
            )
            return AssistOutcome(
                OutcomeCode.UNAVAILABLE, asked.request.request_id, "submission_failed"
            )
        if submission.accepted:
            asked.submitted = True
            return None
        outcome = submission.outcome or AssistOutcome(
            OutcomeCode.UNAVAILABLE, asked.request.request_id, "not_accepted"
        )
        if outcome.code is OutcomeCode.BUSY and now - asked.started < BUSY_SECONDS:
            raise StillWorking  # another AI request is running: asked again next cycle
        return outcome

    @staticmethod
    def _cancel(context: ControlContext, asked: _Asked) -> None:
        service = getattr(context.app, "ai_assist", None)
        try:
            if service is not None:
                service.cancel(asked.request.request_id)
        except Exception as error:  # noqa: BLE001 - the phone is answered either way
            log.debug("An AI ask could not be cancelled (%s)", type(error).__name__)

    def _settle(self, asked: _Asked, answer: Any, now: float) -> Any:
        with self._lock:
            asked.answer = answer
            asked.answered_at = now
            if isinstance(answer, ActionRefused):
                self._asked = {key: kept for key, kept in self._asked.items() if kept is not asked}
        return answer

    @staticmethod
    def _suggestions(
        asked: _Asked, outcome: AssistOutcome, ask: str, target: str, current: Mapping[str, Any]
    ) -> Any:
        """The worker's answer checked against the form as the PC describes it now."""

        suggestion = outcome.suggestion
        if suggestion is None or not _answers(asked.request, outcome):
            return _refuse(ask, target, "no_answer")
        if asked.pack is not None:
            found = pack_ask.variations(asked.pack, suggestion)
        elif ask == motion_prompts.ASK:
            found = motion_prompts.suggestions(outcome, asked.request.request_id, target)
        elif ask == "prompt_rewrite":
            found = rewrite_suggestions(
                outcome,
                current,
                {"positive": asked.request.positive_text, "negative": asked.request.negative_text},
            )
        elif asked.words is not None:
            advice = asked_settings(asked.request, suggestion.setting_advice)
            found = advice_suggestions(asked.words, advice, current)
        else:
            found = []
        if not found:
            return _refuse(ask, target, "nothing_usable")
        provider = outcome.details.get("provider")
        return {
            ("suggestions" if asked.pack is None else "variations"): found,
            "by": provider if provider in ("local", "remote") else "",
            "preview": outcome.details.get("trust_tier") == "preview",
        }

    def _forget(self, now: float) -> None:
        """Answers and refusals kept past their time, and the oldest beyond the bound (the caller holds the lock)."""

        for key in [
            key
            for key, asked in self._refused.items()
            if now - (asked.answered_at or asked.started) > REFUSED_SECONDS
        ]:
            del self._refused[key]
        while len(self._refused) > MAX_REFUSED:
            oldest = min(self._refused, key=lambda key: self._refused[key].answered_at or 0.0)
            del self._refused[oldest]
        for key in [
            key
            for key, asked in self._asked.items()
            if asked.answered_at is not None and now - asked.answered_at > KEEP_SECONDS
        ]:
            del self._asked[key]
        while len(self._asked) > MAX_KEPT:
            oldest = min(self._asked, key=lambda key: self._asked[key].started)
            del self._asked[oldest]

    # -- the answer -------------------------------------------------------------------------------------------------

    @staticmethod
    def _compiled(
        ask: str,
        target: str,
        key: str,
        said: str,
        answer: Mapping[str, Any],
        asked: AssistRequest,
    ) -> CompiledAction:
        title = {
            "prompt_rewrite": "Prompt suggestions",
            "slot_proposal": "Variation ideas",
            motion_prompts.ASK: "Motion ideas",
            assist_say.ASK: assist_say.TITLE,
        }.get(ask, "What next?")
        result = {
            "ask": ask,
            "for": target,
            "suggestion_id": key[:32],
            **({"said": said} if said else {}),
            **answer,
        }
        return CompiledAction(
            (),
            (
                "Suggestions from the PC's AI.",
                "Nothing is queued until you do.",
                *used_lines(asked.advice_findings),
                *kept_lines(asked.kept_settings),
            ),
            (),
            ("assist", ask, target, key),
            reprocess=False,
            kind="followup",
            title=title,
            queue_position="none",
            result=result,
        )


HANDLER = AssistHandler()

__all__ = [
    "ANSWER_SECONDS",
    "ASKS",
    "BUSY_SECONDS",
    "HANDLER",
    "READY_FEATURE",
    "SAY_FEATURE",
    "UNAVAILABLE",
    "AssistHandler",
    "Vocabulary",
    "advice_suggestions",
    "readiness",
    "rewrite_suggestions",
    "vocabulary",
]
