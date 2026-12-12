"""What you keep with this picture's model, as closed values for **What next?** (PHONE-AI-RESULTS).

They are read from the findings the Learning digest already built for the ``learned`` section: nothing is loaded here,
so an ask never waits, and before the first build it adds nothing. Only a setting key from a fixed list, a value the
form itself accepts and which way each measure went are taken: never a statement, a name or a reason. The evidence may
only propose what the owner then applies and queues by hand (LEARNING invariant 5).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from src.ai_assist.contracts import MAX_KEPT_SETTINGS, MAX_KEPT_VALUE_CHARS
from src.learning.decision_rates import SAMPLER_SCHEDULER_SEPARATOR
from src.learning.learning_digest import DigestFinding
from src.utils.checkpoint_identity import checkpoint_key

log = logging.getLogger(__name__)

#: Looks and recorded settings are read from pictures only, so nothing is read for a clip.
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
#: The forms whose run keeps the picture's own model. A rework on another model is not one of them.
_SAME_MODEL_FORMS = frozenset({"aspect_ratio", "replay_job", "prompt_edit", "prompt_edit_rework"})
#: A finding's factor (observed) or profile setting (tested) as the form's key.
_FORM_KEYS = {
    "Sampler": "sampler",
    "sampler_name": "sampler",
    "scheduler": "scheduler",
    "Steps": "steps",
    "steps": "steps",
    "CFG": "cfg",
    "cfg_scale": "cfg",
}
_MEASURES = {
    ("kept", 1): "kept_more",
    ("kept", -1): "kept_less",
    ("favourites", 1): "favourite_more",
    ("favourites", -1): "favourite_less",
    ("rated", 1): "rated_higher",
}

Kept = tuple[tuple[str, str, tuple[str, ...]], ...]

#: The last findings built, with the records they came from. Swapped whole; this process only, never written.
_held: tuple[str, tuple[DigestFinding, ...]] = ("", ())


def hold(records_path: Path, findings: Iterable[DigestFinding]) -> None:
    global _held
    _held = (str(records_path), tuple(findings))


def kept_settings(
    context: Any, target: str, path: Path, specs: Mapping[str, Mapping[str, Any]]
) -> Kept:
    """``(key, value, measure ids)`` for the picture at ``path`` and the form's ``specs``; ``()`` when there is nothing.

    Extra information: whatever goes wrong, the ask goes on without it."""

    source, findings = _held
    if target not in _SAME_MODEL_FORMS or path.suffix.lower() not in IMAGE_SUFFIXES:
        return ()
    if context.host is None or not findings:
        return ()
    if source != str(context.records_path):
        return ()
    try:
        baseline = context.host.image_baseline(path)
        model = checkpoint_key(baseline.get("model"))
        if not model:
            return ()
        generation = baseline.get("generation") or {}
        scheduler = str(generation.get("scheduler") or "").strip().casefold()
        found: dict[tuple[str, str], list[str]] = {}
        for finding in findings:
            key = _FORM_KEYS.get(finding.factor)
            spec = specs.get(key or "")
            if key is None or spec is None or not finding.signals:
                continue
            if checkpoint_key(finding.model) != model:
                continue
            raw = finding.value
            if finding.factor == "Sampler":
                raw, _, paired = str(raw).partition(SAMPLER_SCHEDULER_SEPARATOR)
                # A rework keeps the picture's scheduler, so a pair speaks only for that one.
                if paired and paired.casefold() != scheduler:
                    continue
            value = _accepted(spec, raw)
            measures = [_MEASURES[signal] for signal in finding.signals if signal in _MEASURES]
            if value and measures:
                seen = found.setdefault((key, value), [])
                seen.extend(measure for measure in measures if measure not in seen)
    except Exception as error:  # noqa: BLE001 - the ask does not need it
        log.debug("What is kept could not be read (%s)", type(error).__name__)
        return ()
    entries = [(key, value, tuple(measures)) for (key, value), measures in found.items()]
    # What did better comes first when there are more than fit.
    entries.sort(key=lambda entry: all(measure.endswith("_less") for measure in entry[2]))
    return tuple(entries[:MAX_KEPT_SETTINGS])


def _accepted(spec: Mapping[str, Any], raw: Any) -> str:
    """``raw`` as the form's setting takes it: one of its choices, or a number inside its range; else ``""``."""

    kind = spec.get("kind")
    if kind == "choice":
        wanted = str(raw).strip().casefold()
        for choice in spec.get("choices", ()):
            name = choice if isinstance(choice, str) else choice.get("id", "")
            if name.casefold() == wanted and name.isprintable():
                return name if len(name) <= MAX_KEPT_VALUE_CHARS else ""
        return ""
    low, high = spec.get("min"), spec.get("max")
    if kind not in ("number", "integer") or low is None or high is None:
        return ""
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number) or not low <= number <= high:
        return ""
    if kind == "integer" and not number.is_integer():
        return ""
    return f"{number:g}"
