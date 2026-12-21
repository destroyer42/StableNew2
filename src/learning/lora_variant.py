"""Deterministic LoRA-strength variants for controlled Learning experiments.

The executable A1111 prompt is the only LoRA execution authority.  A Learning
variant therefore rewrites the frozen positive prompt before NJR construction,
and executed evidence is validated against the prompt readback.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping
from typing import Any

from src.prompting.lora_syntax import compile_tag, opener_source

_LORA_TOKEN_RE = compile_tag(body="name_weight", spaced=False)


def format_lora_token(name: str, weight: float) -> str:
    return f"<lora:{name}:{float(weight)}>"


def extract_lora_tokens(prompt: str) -> list[tuple[str, str]]:
    """Return (name, raw weight text) for every LoRA token in a prompt."""

    return [(m.group(1).strip(), m.group(2).strip()) for m in _LORA_TOKEN_RE.finditer(prompt or "")]


def _same(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


def apply_lora_variant(prompt: str, name: str, weight: float) -> str:
    """Set exactly one token for ``name`` at ``weight`` (none when weight is 0)."""

    name = str(name or "").strip()
    weight = float(weight)
    if not name:
        raise ValueError("LoRA variant requires a LoRA name")
    if weight < 0:
        raise ValueError(f"LoRA weight must be >= 0, got {weight}")
    replacement = format_lora_token(name, weight) if weight > 0 else ""
    placed = False

    def _swap(match: re.Match[str]) -> str:
        nonlocal placed
        if not _same(match.group(1), name):
            return match.group(0)
        if placed or not replacement:
            return ""
        placed = True
        return replacement

    result = _LORA_TOKEN_RE.sub(_swap, prompt or "")
    result = re.sub(r"[ \t]{2,}", " ", result)
    result = re.sub(r"\s+,", ",", result)
    result = re.sub(r"(,\s*){2,}", ", ", result).strip().strip(",").strip()
    if replacement and not placed:
        result = f"{result} {replacement}".strip()
    return result


def _weight_matches(raw: str, expected: float) -> bool:
    try:
        return abs(float(raw) - float(expected)) < 1e-9
    except ValueError:
        return False


def validate_lora_variant(
    prompt: str,
    name: str,
    weight: float,
    *,
    baseline_prompt: str | None = None,
) -> str:
    """Return "" when ``prompt`` executes the variant exactly, else a reason code."""

    if not (prompt or "").strip():
        return "lora_readback_unavailable"
    selected = [w for n, w in extract_lora_tokens(prompt) if _same(n, name)]
    if float(weight) <= 0:
        if selected:
            return "lora_strength_mismatch"
    elif len(selected) != 1 or not _weight_matches(selected[0], weight):
        return "lora_strength_mismatch"
    if baseline_prompt is not None:

        def others(text: str) -> Counter[tuple[str, str]]:
            return Counter(
                (n.casefold(), w) for n, w in extract_lora_tokens(text) if not _same(n, name)
            )

        if others(prompt) != others(baseline_prompt):
            return "lora_unrelated_changed"
    return ""


def lora_variant_from_value(value: Any) -> tuple[str, float] | None:
    """Parse a composite {"name","weight"} variant value."""

    if isinstance(value, Mapping) and value.get("name") not in (None, "") and "weight" in value:
        return str(value["name"]), float(value["weight"])
    return None


def lora_value_label(value: Any) -> str:
    """Readable bounded label for a composite LoRA value, e.g. add-detail-xl-0p25."""

    parsed = lora_variant_from_value(value)
    if parsed is None:
        return ""
    name = re.sub(r"[^A-Za-z0-9\-]+", "-", parsed[0]).strip("-")[:24] or "lora"
    return f"{name}-{parsed[1]!r}".replace(".", "p")


def validate_executed_lora(executed_config: Any, final_prompt: Any) -> str:
    """Validate readback against a variant's lora_override; "" when not applicable/valid."""

    override = (
        executed_config.get("lora_override") if isinstance(executed_config, Mapping) else None
    )
    parsed = lora_variant_from_value(override)
    if parsed is None:
        return ""
    return validate_lora_variant(str(final_prompt or ""), parsed[0], parsed[1])


# -- LOOP-5b: LoRA strength as a phone Learning test variable ---------------------------------------------------------
#
# Pure rules, no Tk, no registry, no backend. Design: ``docs/work_packages/LEARN-LOOP_closing_the_loop_design.md``
# (LOOP-5b, owner answer OD-3 "B + D + A"). A phone LoRA test is a **LoRA Composition** Add / Remove experiment
# (``src/learning/lora_composition.py``) whose one designated position is the picture's own LoRA, varied over several
# strengths. That study already owns what the design asks for: frozen asset identity (registry SHA-256, re-checked
# before every run), the N1b SDXL target rule, the 0 to 2 strength bounds, the full executed-prompt readback and
# results that stay experiment-local. This module only decides which LoRA and which strengths, and refuses what
# cannot be a one-position change.

#: The phone's variable key (``learning`` section ``variables``, ``learning_experiment`` ``variable``).
PHONE_VARIABLE = "lora_strength"
#: Strength values are kept to this many decimals (a phone sweep has two).
WEIGHT_PLACES = 3
MIN_WEIGHTS, MAX_WEIGHTS = 2, 8
_LYCO_RE = re.compile(opener_source(("lyco",)), re.IGNORECASE)


class LoraVariantRefused(ValueError):
    """A LoRA test that cannot be made. ``code`` is one of the phone protocol's closed detail codes; ``why`` is the
    plain sentence the phone shows."""

    def __init__(self, code: str, why: str) -> None:
        super().__init__(why)
        self.code = code
        self.why = why


def strength_bounds() -> tuple[float, float]:
    """The inclusive LoRA strength range a Learning test may use (LoRA Composition's own bound)."""

    from src.learning.lora_composition import MAX_STRENGTH

    return 0.0, float(MAX_STRENGTH)


def picture_lora(prompt: str) -> tuple[str, float]:
    """``(name, strength)`` of the one LoRA a picture's recorded prompt declares, which is the position to test.

    The recorded prompt is the executable LoRA authority. A picture with no LoRA, with several (the phone cannot name
    which one to vary), with a LyCORIS tag, a malformed tag or the same LoRA twice is refused ``recipe_not_variable``.
    """

    from src.image_backends.forge_klein_lora import extract_lora_tags

    text = str(prompt or "")
    if _LYCO_RE.search(text):
        raise LoraVariantRefused(
            "recipe_not_variable",
            "That picture's prompt has a LyCORIS tag, which a LoRA strength test does not support.",
        )
    tags, malformed = extract_lora_tags(text)
    if malformed:
        raise LoraVariantRefused(
            "recipe_not_variable", "A LoRA tag in that picture's prompt is malformed."
        )
    if not tags:
        raise LoraVariantRefused(
            "recipe_not_variable",
            "That picture has no LoRA in its recorded prompt, so there is no LoRA strength to test.",
        )
    names = {tag.name.strip().casefold() for tag in tags}
    if len(tags) > len(names):
        raise LoraVariantRefused(
            "recipe_not_variable", "That picture's prompt declares the same LoRA more than once."
        )
    if len(tags) > 1:
        raise LoraVariantRefused(
            "recipe_not_variable",
            f"That picture uses {len(tags)} LoRAs and the phone cannot name which to vary. "
            "Use LoRA Composition on the desktop, or pick a picture with one LoRA.",
        )
    return tags[0].name.strip(), float(tags[0].weight)


def checked_weights(values: Any) -> tuple[list[float], list[str]]:
    """The strengths in the order the test runs them, and the notes on what was changed.

    Two to eight distinct numbers inside ``strength_bounds()``. One outside is refused (``setting_invalid``), not
    moved: a LoRA strength test is a different claim at a different strength. Zero means the LoRA is left out.
    """

    if not isinstance(values, list | tuple) or not MIN_WEIGHTS <= len(values) <= MAX_WEIGHTS:
        raise LoraVariantRefused(
            "setting_invalid", f"Choose {MIN_WEIGHTS} to {MAX_WEIGHTS} LoRA strengths."
        )
    low, high = strength_bounds()
    numbers: list[float] = []
    notes: list[str] = []
    for value in values:
        number = _finite(value)
        if not low <= number <= high:
            raise LoraVariantRefused(
                "setting_invalid",
                f"A LoRA strength is between {low:g} and {high:g}; {number:g} is outside it.",
            )
        rounded = round(number, WEIGHT_PLACES)
        if rounded != number:
            notes.append(f"{number:g} → {rounded:g} (strengths keep {WEIGHT_PLACES} decimals)")
        numbers.append(rounded)
    if len(set(numbers)) != len(numbers):
        raise LoraVariantRefused("setting_invalid", "Two of the LoRA strengths are the same.")
    ordered = sorted(numbers)
    if ordered != numbers:
        notes.append("Strengths are tested from lowest to highest.")
    if ordered[0] == 0:
        notes.append("Strength 0 leaves the LoRA out of that arm.")
    return ordered, notes


def _finite(value: Any) -> float:
    not_a_number = LoraVariantRefused("setting_invalid", "A LoRA strength is not a number.")
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise not_a_number
    try:
        number = float(value)
    except ValueError as error:
        raise not_a_number from error
    if not math.isfinite(number):
        raise not_a_number
    return number


def composition_spec(name: str, weights: list[float], negative: str, images: int) -> dict[str, Any]:
    """The ``lora_composition`` spec of a one-LoRA Add / Remove test: the picture's LoRA is the designated original
    and every candidate is that LoRA at one strength (a 0 candidate is *No LoRA*).

    Shape-checked with LoRA Composition's own rules, so a design it would refuse never reaches Preview.
    """

    from src.learning import lora_composition as lc

    spec: dict[str, Any] = {
        "operation": lc.ADD_REMOVE,
        "original": name,
        "candidates": [{"name": name, "weight": weight} for weight in weights],
        "negative_prompt": negative,
        "fixed_slots": {},
        # The phone offers 1 to 4 pictures for every setting; LoRA Composition's desktop bound stays 3.
        "max_images": lc.PHONE_MAX_IMAGES,
    }
    problem = lc.validation_error(spec, "", images)
    if problem:
        raise LoraVariantRefused("setting_invalid", problem)
    return spec


def strength_text(name: str, weight: float) -> str:
    """How a value reads on the phone's reveal: ``add-detail at 0.6``, or ``add-detail left out``."""

    return f"{name} left out" if weight == 0 else f"{name} at {weight:g}"


def arm_texts(name: str, weights: list[float]) -> dict[str, str]:
    """The sitting's reveal text for each frozen candidate label (``A``, ``B``, ... in test order)."""

    return {chr(65 + index): strength_text(name, weight) for index, weight in enumerate(weights)}
