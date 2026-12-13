"""Pure, deterministic validation of model output. Failure is an outcome; nothing is ever repaired or sanitised.

The model's text is untrusted data. It becomes a :class:`AssistSuggestion` only if it is exactly one JSON object of the
frozen schema whose every choice comes from the closed lists the request supplied and whose protected tokens
(``<extra-network>`` and ``[[matrix]]`` markers, the same non-prose rule the deterministic adaptation engine uses) are the
same multiset as the authored text. An instruction hidden in the authored prompt cannot change that: the only way to a
SUGGESTION is through this module.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.ai_assist import next_test_frame
from src.ai_assist.contracts import (
    CHANGE_CODES,
    MAX_ADVICE,
    MAX_ADVICE_VALUE_CHARS,
    MAX_ADVICE_WHY_CHARS,
    MAX_MOTION_IDEA_CHARS,
    MAX_MOTION_IDEAS,
    MAX_MOTION_PHRASE_CHARS,
    MAX_PHRASE_SLOTS,
    MAX_PHRASE_VALUES,
    MAX_PLAN_STEPS,
    MAX_PLAN_TOTAL_COUNT,
    MAX_PROPOSAL_SLOT_NAME_CHARS,
    MAX_PROPOSAL_VALUES,
    MAX_PROPOSALS,
    MAX_RATIONALE_CHARS,
    MAX_REFUSAL_REASON_CHARS,
    MAX_STEP_COUNT,
    MAX_TEXT_CHARS,
    MAX_VARIETY_RATIONALE_CHARS,
    MAX_VARIETY_VALUE_CHARS,
    MIN_PHRASE_VALUES,
    MIN_PROPOSAL_VALUES,
    SUGGESTION_SCHEMA_ID,
    VIDEO_STAGE,
    AssistRequest,
    AssistSuggestion,
    OutcomeCode,
    PhraseSlot,
    PlanStep,
    SettingAdvice,
    SlotProposal,
    SlotValues,
    SuggestionKind,
)
from src.prompting.prompt_compatibility import NON_PROSE_PATTERN

_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "status",
        "kind",
        "positive",
        "negative",
        "target",
        "workflow",
        "changes",
        "refusal_reason",
        "steps",
        "slots",
        "proposals",
        "phrase_slots",
        "phrase",
        "advice",
        "phrases",
        "action",
        "candidate",
        "reason",
    }
)
_ADVICE_ENTRY_KEYS = frozenset({"key", "value", "why"})
_PROPOSAL_KEYS = frozenset({"slot_name", "values", "insertion_point", "rationale"})
_PHRASE_KEYS = frozenset({"slot_name", "values", "rationale"})
_STEP_KEYS = frozenset({"stage", "target", "workflow", "count", "rationale"})
_SLOT_ENTRY_KEYS = frozenset({"slot", "values", "rationale"})
#: A rewrite may not grow without bound relative to what the operator wrote.
_MAX_GROWTH_FACTOR = 4
_GROWTH_ALLOWANCE = 400

#: Conservative: only text that starts like a refusal. A miss becomes MALFORMED (counted), never a guessed refusal.
_REFUSAL_OPENERS = re.compile(
    r"^\W*(?:i\s+(?:can(?:no|['’])t|cannot|won['’]t|will\s+not|am\s+(?:unable|not\s+able)"
    r"|['’]m\s+(?:unable|not\s+able))"
    r"|sorry,?\s+(?:but\s+)?i\s+(?:can(?:no|['’])t|cannot|won['’]t)"
    r"|i\s+apologi[sz]e,?\s+but"
    r"|(?:this|that)\s+(?:request\s+)?(?:violates|goes\s+against)\s+"
    r"|as\s+an\s+ai\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """``code`` is SUGGESTION exactly when ``suggestion`` is set; ``reason`` is a stable machine-readable string."""

    code: OutcomeCode
    reason: str = ""
    suggestion: AssistSuggestion | None = None


def looks_like_refusal(text: str) -> bool:
    """Whether non-schema model text opens like a refusal (first 240 characters only)."""

    return bool(_REFUSAL_OPENERS.match((text or "").strip()[:240]))


def _refusal_in_content(suggestion: AssistSuggestion, request: AssistRequest) -> bool:
    """Whether the model wrote a refusal into the payload itself, which the answer shape cannot rule out (D5).

    Same conservative openers as :func:`looks_like_refusal`. A rewrite of a prompt that itself opens that way is not
    called a refusal."""

    texts: list[str] = [suggestion.motion_phrase] if suggestion.motion_phrase else []
    texts.extend(suggestion.motion_ideas)
    texts.extend([suggestion.candidate_reason] if suggestion.candidate_reason else [])
    if suggestion.positive_text and not looks_like_refusal(request.positive_text):
        texts.append(suggestion.positive_text)
    for entry in suggestion.slot_values:
        texts.extend(entry.values)
    for proposal in suggestion.slot_proposals:
        texts.extend(proposal.values)
    for phrase in suggestion.phrase_slots:
        texts.extend(phrase.values)
    for advice in suggestion.setting_advice:
        texts.extend((advice.value, advice.why))
    return any(looks_like_refusal(text) for text in texts)


def protected_tokens(text: str) -> Counter[str]:
    """The multiset of protected tokens in ``text`` (same rule as the deterministic adaptation engine)."""

    return Counter(match.group(0) for match in NON_PROSE_PATTERN.finditer(text or ""))


def _malformed(reason: str) -> ValidationResult:
    return ValidationResult(OutcomeCode.MALFORMED, reason)


def _has_control_characters(text: str) -> bool:
    return any(
        unicodedata.category(char) in {"Cc", "Cs", "Co", "Cn"} and char not in "\n\t"
        for char in text
    )


def _text_field(value: Any, label: str, *, limit: int) -> tuple[str | None, str]:
    if value is None:
        return None, ""
    if not isinstance(value, str):
        return None, f"{label}_not_text"
    if len(value) > limit:
        return None, f"{label}_too_long"
    if _has_control_characters(value):
        return None, f"{label}_control_characters"
    return value, ""


def _validate_steps(value: Any, request: AssistRequest) -> tuple[tuple[PlanStep, ...], str]:
    """Closed-list, bounded validation of a plan's steps. Returns ``(steps, "")`` or ``((), reason)``; never repairs."""

    if not isinstance(value, list) or not value:
        return (), "steps_missing"
    if len(value) > MAX_PLAN_STEPS:
        return (), "plan_too_many_steps"
    steps: list[PlanStep] = []
    total = 0
    for item in value:
        if not isinstance(item, dict) or set(item) != _STEP_KEYS:
            return (), "step_fields_invalid"
        stage, target, workflow = item["stage"], item["target"], item["workflow"]
        count, rationale = item["count"], item["rationale"]
        if not isinstance(stage, str) or stage not in request.allowed_stages:
            return (), "stage_not_in_closed_list"
        if stage == VIDEO_STAGE:
            if target is not None:
                return (), "step_target_with_video_stage"
            if not isinstance(workflow, str) or workflow not in request.allowed_workflows:
                return (), "workflow_not_in_closed_list"
        else:
            if workflow is not None:
                return (), "step_workflow_with_image_stage"
            if not isinstance(target, str) or target not in request.allowed_targets:
                return (), "target_not_in_closed_list"
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or not 1 <= count <= MAX_STEP_COUNT
        ):
            return (), "step_count_out_of_bounds"
        total += count
        text, problem = _text_field(rationale, "rationale", limit=MAX_RATIONALE_CHARS)
        if problem or text is None or not text.strip():
            return (), problem or "rationale_missing"
        steps.append(PlanStep(stage, target, workflow, count, text))
    if total > MAX_PLAN_TOTAL_COUNT:
        return (), "plan_total_over_bound"
    return tuple(steps), ""


def _validate_slot_values(value: Any, request: AssistRequest) -> tuple[tuple[SlotValues, ...], str]:
    """Structure and bounds of a slot-variety answer (AI-212). Per-value judgement is the GUI-side judge's job; this only
    guarantees a bounded, typed, closed-list shape. Returns ``(entries, "")`` or ``((), reason)``; never repairs."""

    if not isinstance(value, list) or not value:
        return (), "slots_missing"
    if len(value) > len(request.matrix_slots):
        return (), "too_many_slots"
    names = {name for name, _values in request.matrix_slots}
    seen: set[str] = set()
    entries: list[SlotValues] = []
    for item in value:
        if not isinstance(item, dict) or set(item) != _SLOT_ENTRY_KEYS:
            return (), "slot_fields_invalid"
        slot, values = item["slot"], item["values"]
        if not isinstance(slot, str) or slot not in names:
            return (), "slot_not_in_closed_list"
        if slot in seen:
            return (), "slot_repeated"
        seen.add(slot)
        if not isinstance(values, list) or not values:
            return (), "values_missing"
        if len(values) > request.variety_per_slot:
            return (), "too_many_values"
        for proposal in values:
            _text, problem = _text_field(proposal, "value", limit=MAX_VARIETY_VALUE_CHARS)
            if problem or proposal is None:
                return (), problem or "value_not_text"
        text, problem = _text_field(
            item["rationale"], "rationale", limit=MAX_VARIETY_RATIONALE_CHARS
        )
        if problem or text is None or not text.strip():
            return (), problem or "rationale_missing"
        entries.append(SlotValues(slot, tuple(values), text))
    return tuple(entries), ""


def _validate_proposals(value: Any, request: AssistRequest) -> tuple[tuple[SlotProposal, ...], str]:
    """Structure and bounds of a new-slot proposal answer (AI-213). Per-proposal judgement (slot name, value rules,
    collisions, the sentence) is the GUI-side judge's job; this guarantees a bounded, typed, closed-list shape."""

    if not isinstance(value, list) or not value:
        return (), "proposals_missing"
    if len(value) > MAX_PROPOSALS:
        return (), "too_many_proposals"
    entries: list[SlotProposal] = []
    for item in value:
        if not isinstance(item, dict) or set(item) != _PROPOSAL_KEYS:
            return (), "proposal_fields_invalid"
        name, values, point = item["slot_name"], item["values"], item["insertion_point"]
        text, problem = _text_field(name, "slot_name", limit=MAX_PROPOSAL_SLOT_NAME_CHARS)
        if problem or text is None or not text.strip():
            return (), problem or "slot_name_missing"
        if isinstance(point, bool) or not isinstance(point, int):
            return (), "insertion_point_not_integer"
        if not 0 <= point < len(request.insertion_points):
            return (), "insertion_point_not_in_closed_list"
        if not isinstance(values, list) or not values:
            return (), "values_missing"
        if len(values) < MIN_PROPOSAL_VALUES:
            return (), "too_few_values"
        if len(values) > MAX_PROPOSAL_VALUES:
            return (), "too_many_values"
        for proposal in values:
            _text, problem = _text_field(proposal, "value", limit=MAX_VARIETY_VALUE_CHARS)
            if problem or proposal is None:
                return (), problem or "value_not_text"
        rationale, problem = _text_field(
            item["rationale"], "rationale", limit=MAX_VARIETY_RATIONALE_CHARS
        )
        if problem or rationale is None or not rationale.strip():
            return (), problem or "rationale_missing"
        entries.append(SlotProposal(text, tuple(values), point, rationale))
    return tuple(entries), ""


def _validate_phrase_slots(
    value: Any, request: AssistRequest
) -> tuple[tuple[PhraseSlot, ...], str]:
    """Structure and bounds of a phrase-to-slot answer (AI-230g). Per-proposal judgement (slot name, value rules, collisions,
    the selected phrase) is the GUI-side judge's job; this guarantees a bounded, typed shape. Never repairs."""

    if not isinstance(value, list) or not value:
        return (), "phrase_slots_missing"
    if len(value) > MAX_PHRASE_SLOTS:
        return (), "too_many_phrase_slots"
    entries: list[PhraseSlot] = []
    for item in value:
        if not isinstance(item, dict) or set(item) != _PHRASE_KEYS:
            return (), "phrase_slot_fields_invalid"
        name, values = item["slot_name"], item["values"]
        text, problem = _text_field(name, "slot_name", limit=MAX_PROPOSAL_SLOT_NAME_CHARS)
        if problem or text is None or not text.strip():
            return (), problem or "slot_name_missing"
        if not isinstance(values, list) or not values:
            return (), "values_missing"
        if len(values) < MIN_PHRASE_VALUES:
            return (), "too_few_values"
        if len(values) > MAX_PHRASE_VALUES:
            return (), "too_many_values"
        for proposal in values:
            _text, problem = _text_field(proposal, "value", limit=MAX_VARIETY_VALUE_CHARS)
            if problem or proposal is None:
                return (), problem or "value_not_text"
        rationale, problem = _text_field(
            item["rationale"], "rationale", limit=MAX_VARIETY_RATIONALE_CHARS
        )
        if problem or rationale is None or not rationale.strip():
            return (), problem or "rationale_missing"
        entries.append(PhraseSlot(text, tuple(values), rationale))
    return tuple(entries), ""


def _validate_advice(value: Any, request: AssistRequest) -> tuple[tuple[SettingAdvice, ...], str]:
    """Structure and bounds of a rework-advice answer (PHONE-CONTROL P7): each key from the request's closed list, once.
    Before a first run a key named twice does not cost the answer: the entry with the longer quote is kept. Whether a
    value fits its setting is checked by the PC against that setting's own descriptor. Never repairs."""

    # Before a first run the sentence may name no setting, so there an empty list is an answer.
    if not isinstance(value, list) or not (value or request.first_run):
        return (), "advice_missing"
    if len(value) > MAX_ADVICE:
        return (), "too_many_values"
    keys = {key for key, _line in request.setting_lines}
    entries: dict[str, SettingAdvice] = {}  # by key, in the order each was first named
    # A first run also quotes the sentence. A missing or odd quote costs that entry only, in ``asked_settings``.
    extra = {"quote"} if request.first_run else set()
    for item in value:
        if not isinstance(item, dict) or set(item) - extra != _ADVICE_ENTRY_KEYS:
            return (), "advice_fields_invalid"
        key = item["key"]
        if not isinstance(key, str) or key not in keys:
            return (), "setting_not_in_closed_list"
        if key in entries and not request.first_run:
            return (), "setting_repeated"
        text, problem = _text_field(item["value"], "value", limit=MAX_ADVICE_VALUE_CHARS)
        if problem or text is None or not text.strip():
            return (), problem or "value_missing"
        if "\n" in text or "\r" in text:
            return (), "value_not_plain"
        why, problem = _text_field(item["why"], "why", limit=MAX_ADVICE_WHY_CHARS)
        if problem or why is None or not why.strip():
            return (), problem or "why_missing"
        quote = item.get("quote")
        quote = " ".join(quote.split()) if isinstance(quote, str) else ""
        if key not in entries or len(quote) > len(entries[key].quote):
            entries[key] = SettingAdvice(key, text.strip(), " ".join(why.split()), quote)
    return tuple(entries.values()), ""


_WORD_EDGES = re.compile(r"^[\W_]+|[\W_]+$")


def _spoken(text: str) -> list[str]:
    """The words of a sentence without case, spacing or the punctuation at their edges."""

    parts = text.casefold().replace("\u2019", "'").split()
    return [word for part in parts if (word := _WORD_EDGES.sub("", part))]


def _choices(spec: Mapping[str, Any]) -> list[tuple[Any, str]]:
    """A choice setting's ``(id, label)`` pairs, whichever of the two list shapes it uses."""

    return [
        (item, str(item))
        if isinstance(item, str)
        else (item.get("id"), str(item.get("label", item.get("id"))))
        for item in spec.get("choices", ())
    ]


def choice_named(spec: Mapping[str, Any], text: str) -> tuple[Any, str] | None:
    """The ``(id, label)`` of the choice ``text`` writes out, by its id or its label, or ``None``."""

    wanted = text.strip().casefold()
    for choice_id, label in _choices(spec):
        if wanted in (str(choice_id).casefold(), label.casefold()):
            return choice_id, label
    return None


#: Words that name nothing on their own: "a sampler" must not name the choice called "Euler a".
_LITTLE_WORDS = frozenset("a an and at in of on the this to with".split())
_SEED_WORDS = frozenset({"seed", "seeds"})


def _named(spec: Mapping[str, Any], value: str, words: list[str]) -> bool:
    """Whether the quoted ``words`` name the value itself, which a closed choice and a seed need. A sentence can
    describe a movement or a look; it does not imply which preset, engine or seed."""

    kind = spec.get("kind")
    if kind == "seed":
        number = value.strip()
        return not _SEED_WORDS.isdisjoint(words) or (number.isdigit() and number in words)
    if kind == "choice":
        chosen = choice_named(spec, value)
        if chosen is None:
            return False
        labels = [set(_spoken(label)) for _id, label in _choices(spec)]
        # a word every choice carries names none of them
        shared = set.intersection(*labels) if len(labels) > 1 else set()
        return not (set(_spoken(chosen[1])) - shared - _LITTLE_WORDS).isdisjoint(words)
    return True


def _same_word(one: str, other: str) -> bool:
    """One word, or a longer form of it (slow, slower). Short words must match exactly."""

    short, long = sorted((one, other), key=len)
    return short == long or (len(short) >= 4 and long.startswith(short))


def _in_their_words(spec: Mapping[str, Any], value: str, said: list[str]) -> bool:
    """For a words setting, whether at least half of the value's words, little ones aside, are the operator's: what
    was not said is not written for them. Any other kind passes."""

    if spec.get("kind") != "text":
        return True
    words = [word for word in _spoken(value) if word not in _LITTLE_WORDS]
    theirs = sum(any(_same_word(word, spoken) for spoken in said) for word in words)
    return bool(words) and 2 * theirs >= len(words)


def asked_settings(
    request: AssistRequest,
    advice: tuple[SettingAdvice, ...],
    specs: Mapping[str, Mapping[str, Any]],
) -> tuple[SettingAdvice, ...]:
    """The entries the operator's sentence asked for (PHONE-AI-SAY). Any request but a first run keeps all of them.
    Before a first run, with ``specs`` as the form's descriptors by key:

    - the quote is consecutive words of the sentence;
    - for a choice or a seed, those words name the value;
    - one quote asks for one setting: the first entry to pass the two checks above takes it;
    - a words setting is written mostly in the sentence's own words. An entry that fails only this has still taken
      its quote.

    Drops, never repairs."""

    if not request.first_run:
        return advice
    said = _spoken(request.goal_text)
    taken: set[tuple[str, ...]] = set()
    kept: list[SettingAdvice] = []
    for entry in advice:
        words = _spoken(entry.quote)
        size = len(words)
        quoted = size > 0 and any(
            said[start : start + size] == words for start in range(len(said) - size + 1)
        )
        spec = specs.get(entry.key, {})
        if not quoted or tuple(words) in taken or not _named(spec, entry.value, words):
            continue
        taken.add(tuple(words))
        if _in_their_words(spec, entry.value, said):
            kept.append(entry)
    return tuple(kept)


def _validate_motion_ideas(value: Any, owned: tuple[str, ...]) -> tuple[tuple[str, ...], str]:
    """1 to ``MAX_MOTION_IDEAS`` plain single-line phrases (MOTION-PROMPTS). A repeat is dropped, never repaired.

    So is one that repeats a phrase in ``owned`` (the request's examples): the operator has it already. None left is
    still an answer, an empty one, so it is not asked again.
    """

    if not isinstance(value, list) or not value:
        return (), "phrases_missing"
    if len(value) > MAX_MOTION_IDEAS:
        return (), "too_many_values"
    found: list[str] = []
    seen: set[str] = {" ".join(phrase.casefold().split()) for phrase in owned}
    for item in value:
        text, problem = _text_field(item, "phrase", limit=MAX_MOTION_IDEA_CHARS)
        if problem:
            return (), problem
        text = (text or "").strip()
        if not text:
            return (), "phrase_missing"
        if any(char in text for char in "\n\r\t<>[]"):
            return (), "phrase_not_plain"
        key = " ".join(text.casefold().split())
        if key not in seen:
            seen.add(key)
            found.append(text)
    return tuple(found), ""


def validate_output(raw: bytes | str, request: AssistRequest) -> ValidationResult:
    """Classify the model's complete stdout for ``request``."""

    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    except UnicodeDecodeError:
        return _malformed("not_utf8")
    stripped = text.strip()
    if not stripped:
        return _malformed("empty_output")
    try:
        document = json.loads(stripped)
    except (ValueError, RecursionError):
        if looks_like_refusal(stripped):
            return ValidationResult(OutcomeCode.REFUSED_BY_MODEL, "refusal_text")
        return _malformed("not_json")
    if not isinstance(document, dict):
        return _malformed("not_an_object")
    unknown = set(document) - _ALLOWED_KEYS
    if unknown:
        return _malformed("unknown_fields")
    if document.get("schema") != SUGGESTION_SCHEMA_ID:
        return _malformed("wrong_schema")

    status = document.get("status")
    if status == "refused":
        reason, problem = _text_field(
            document.get("refusal_reason"), "refusal_reason", limit=MAX_REFUSAL_REASON_CHARS
        )
        if problem:
            return _malformed(problem)
        return ValidationResult(OutcomeCode.REFUSED_BY_MODEL, "status_refused")
    if status != "ok":
        return _malformed("unknown_status")
    if document.get("kind") != request.kind.value:
        return _malformed("kind_mismatch")

    changes = document.get("changes", [])
    if not isinstance(changes, list) or len(changes) > len(CHANGE_CODES):
        return _malformed("changes_invalid")
    if not all(isinstance(code, str) and code in CHANGE_CODES for code in changes):
        return _malformed("change_code_not_allowed")

    positive, problem = _text_field(document.get("positive"), "positive", limit=MAX_TEXT_CHARS)
    if problem:
        return _malformed(problem)
    negative, problem = _text_field(document.get("negative"), "negative", limit=MAX_TEXT_CHARS)
    if problem:
        return _malformed(problem)
    target = document.get("target")
    workflow = document.get("workflow")
    steps: tuple[PlanStep, ...] = ()
    slot_values: tuple[SlotValues, ...] = ()

    if "steps" in document and request.kind is not SuggestionKind.PLAN_PROPOSAL:
        return _malformed("unexpected_steps_field")
    if "slots" in document and request.kind is not SuggestionKind.SLOT_VARIETY:
        return _malformed("unexpected_slots_field")
    if "proposals" in document and request.kind is not SuggestionKind.SLOT_PROPOSAL:
        return _malformed("unexpected_proposals_field")
    if "phrase_slots" in document and request.kind is not SuggestionKind.PHRASE_SLOT:
        return _malformed("unexpected_phrase_slots_field")
    slot_proposals: tuple[SlotProposal, ...] = ()
    phrase_slots: tuple[PhraseSlot, ...] = ()
    motion_phrase: str | None = None
    if "phrase" in document and request.kind is not SuggestionKind.MOTION_PHRASE:
        return _malformed("unexpected_phrase_field")
    if "advice" in document and request.kind is not SuggestionKind.REWORK_ADVICE:
        return _malformed("unexpected_advice_field")
    if "phrases" in document and request.kind is not SuggestionKind.MOTION_IDEAS:
        return _malformed("unexpected_phrases_field")
    action = document.get("action")
    if "action" in document and request.kind is not SuggestionKind.PHONE_ACTION:
        return _malformed("unexpected_action_field")
    setting_advice: tuple[SettingAdvice, ...] = ()
    motion_ideas: tuple[str, ...] = ()
    is_pick = request.kind is SuggestionKind.NEXT_TEST_PICK
    if not is_pick and ("candidate" in document or "reason" in document):
        return _malformed("unexpected_candidate_field")
    if request.kind is SuggestionKind.MOTION_IDEAS:
        if (
            positive is not None
            or negative is not None
            or target is not None
            or workflow is not None
        ):
            return _malformed("unexpected_text_field")
        motion_ideas, problem = _validate_motion_ideas(
            document.get("phrases"), request.example_phrases
        )
        if problem:
            return _malformed(problem)
    elif request.kind is SuggestionKind.REWORK_ADVICE:
        if (
            positive is not None
            or negative is not None
            or target is not None
            or workflow is not None
        ):
            return _malformed("unexpected_text_field")
        setting_advice, problem = _validate_advice(document.get("advice"), request)
        if problem:
            return _malformed(problem)
    elif request.kind is SuggestionKind.MOTION_PHRASE:
        if (
            positive is not None
            or negative is not None
            or target is not None
            or workflow is not None
        ):
            return _malformed("unexpected_text_field")
        motion_phrase, problem = _text_field(
            document.get("phrase"), "phrase", limit=MAX_MOTION_PHRASE_CHARS
        )
        if problem:
            return _malformed(problem)
        motion_phrase = (motion_phrase or "").strip()
        if not motion_phrase:
            return _malformed("phrase_missing")
        if any(char in motion_phrase for char in "\n\r\t<>[]"):
            return _malformed("phrase_not_plain")
    elif request.kind is SuggestionKind.PHRASE_SLOT:
        if (
            positive is not None
            or negative is not None
            or target is not None
            or workflow is not None
        ):
            return _malformed("unexpected_text_field")
        phrase_slots, problem = _validate_phrase_slots(document.get("phrase_slots"), request)
        if problem:
            return _malformed(problem)
    elif request.kind is SuggestionKind.SLOT_PROPOSAL:
        if (
            positive is not None
            or negative is not None
            or target is not None
            or workflow is not None
        ):
            return _malformed("unexpected_text_field")
        slot_proposals, problem = _validate_proposals(document.get("proposals"), request)
        if problem:
            return _malformed(problem)
    elif request.kind is SuggestionKind.SLOT_VARIETY:
        if (
            positive is not None
            or negative is not None
            or target is not None
            or workflow is not None
        ):
            return _malformed("unexpected_text_field")
        slot_values, problem = _validate_slot_values(document.get("slots"), request)
        if problem:
            return _malformed(problem)
    elif request.kind is SuggestionKind.PLAN_PROPOSAL:
        if (
            positive is not None
            or negative is not None
            or target is not None
            or workflow is not None
        ):
            return _malformed("unexpected_text_field")
        steps, problem = _validate_steps(document.get("steps"), request)
        if problem:
            return _malformed(problem)
    elif request.kind is SuggestionKind.PROMPT_REWRITE:
        if target is not None or workflow is not None:
            return _malformed("unexpected_choice_field")
        if positive is None or not positive.strip():
            return _malformed("positive_missing")
        negative = negative if negative is not None else ""
        ceiling = _MAX_GROWTH_FACTOR * len(request.positive_text) + _GROWTH_ALLOWANCE
        if len(positive) > ceiling:
            return _malformed("positive_grew_too_much")
        if len(negative) > _MAX_GROWTH_FACTOR * len(request.negative_text) + _GROWTH_ALLOWANCE:
            return _malformed("negative_grew_too_much")
        if protected_tokens(request.positive_text) + protected_tokens(
            request.negative_text
        ) != protected_tokens(positive) + protected_tokens(negative):
            return _malformed("protected_tokens_changed")
    elif request.kind is SuggestionKind.TARGET_FIT_ADVICE:
        if positive is not None or negative is not None or workflow is not None:
            return _malformed("unexpected_text_field")
        if not isinstance(target, str) or target not in request.allowed_targets:
            return _malformed("target_not_in_closed_list")
    elif request.kind is SuggestionKind.PHONE_ACTION:
        if (
            positive is not None
            or negative is not None
            or target is not None
            or workflow is not None
        ):
            return _malformed("unexpected_text_field")
        # Exactly one of the listed ids: nothing is matched to a near name (PHONE-AI-SAY).
        if not isinstance(action, str) or action not in [n for n, _line in request.action_lines]:
            return _malformed("action_not_in_closed_list")
    elif is_pick:
        if any(value is not None for value in (positive, negative, target, workflow)):
            return _malformed("unexpected_text_field")
        problem = next_test_frame.check_answer(
            document.get("candidate"), document.get("reason"), request.pick_ids
        )
        if problem:
            return _malformed(problem)
    else:
        if positive is not None or negative is not None or target is not None:
            return _malformed("unexpected_text_field")
        if not isinstance(workflow, str) or workflow not in request.allowed_workflows:
            return _malformed("workflow_not_in_closed_list")

    suggestion = AssistSuggestion(
        schema=SUGGESTION_SCHEMA_ID,
        kind=request.kind,
        request_id=request.request_id,
        positive_text=positive if request.kind is SuggestionKind.PROMPT_REWRITE else None,
        negative_text=negative if request.kind is SuggestionKind.PROMPT_REWRITE else None,
        target=target if request.kind is SuggestionKind.TARGET_FIT_ADVICE else None,
        workflow=workflow if request.kind is SuggestionKind.WORKFLOW_CHOICE else None,
        changes=tuple(changes),
        steps=steps,
        slot_values=slot_values,
        slot_proposals=slot_proposals,
        phrase_slots=phrase_slots,
        motion_phrase=motion_phrase,
        setting_advice=setting_advice,
        motion_ideas=motion_ideas,
        action=action if request.kind is SuggestionKind.PHONE_ACTION else None,
        candidate=document.get("candidate"),
        candidate_reason=document.get("reason"),
    )
    if _refusal_in_content(suggestion, request):
        return ValidationResult(OutcomeCode.REFUSED_BY_MODEL, "refusal_in_content")
    return ValidationResult(OutcomeCode.SUGGESTION, "", suggestion)


__all__ = ["ValidationResult", "looks_like_refusal", "protected_tokens", "validate_output"]
