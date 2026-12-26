"""Neutral, spec-declared operator controls for workflow-owned generation inputs (PR-VID-192).

A workflow opts into an operator-visible control by declaring BOTH an input binding whose
``source_field`` reads ``stage_config.operator_controls.<name>`` AND an entry in
``backend_defaults["operator_controls"]``::

    {"name": "pose_strength", "kind": "number", "label": "Pose Strength",
     "default": 1.0, "minimum": 0.0, "maximum": 10.0, "step": 0.01, "help": "..."}
    # "integer": true refuses a value that is not whole and freezes it as an int.
    {"name": "pose_prompt", "kind": "text", "label": "Motion Prompt",
     "fallback_field": "prompt", "help": "..."}
    {"name": "camera_move", "kind": "choice", "label": "Camera move", "default": "a",
     "choices": [["a", "First"], ["b", "Second"]], "help": "..."}
    # A number with "limits_by": "<choice name>" and "limits": {value: {"maximum": n, "default": n}} takes the chosen
    # value's maximum, and its default when left empty.

The values are validated and frozen at admission into ``stage_config["operator_controls"]`` (the
immutable NJR), so the compiler binds them to the exact graph inputs and replay reproduces them.
Nothing here branches on a workflow or model name, and a control the selected workflow does not
declare is refused rather than silently dropped.  Optional ``ordered_pairs`` constrain two number
controls (first <= second) for inputs the runtime itself rejects when reversed.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

OPERATOR_CONTROLS_KEY = "operator_controls"
ORDERED_PAIRS_KEY = "operator_control_ordered_pairs"
KIND_NUMBER = "number"
KIND_TEXT = "text"
KIND_CHOICE = "choice"
FILE_VIDEO = "video"
SHA_SUFFIX = "_sha256"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def uploaded_file_hashes(controls: Mapping[str, Any] | None) -> dict[str, str]:
    """Frozen ``{path: sha256}`` of the file controls in an admitted ``operator_controls`` block."""

    found: dict[str, str] = {}
    for name, value in (controls or {}).items():
        digest = (controls or {}).get(f"{name}{SHA_SUFFIX}")
        if not name.endswith(SHA_SUFFIX) and digest and str(value or "").strip():
            found[str(value)] = str(digest)
    return found


def _spec_name(spec: Any) -> str:
    return str(getattr(spec, "display_name", None) or getattr(spec, "workflow_id", "workflow"))


def operator_controls(spec: Any) -> list[dict[str, Any]]:
    """Declared controls that are also declared input bindings, in declaration order."""

    raw = (getattr(spec, "backend_defaults", None) or {}).get(OPERATOR_CONTROLS_KEY)
    if not isinstance(raw, (list, tuple)):
        return []
    declared = set(getattr(spec, "declared_input_names", ()) or ())
    controls: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("name") or "").strip()
        kind = str(entry.get("kind") or "").strip()
        if not name or name not in declared or kind not in (KIND_NUMBER, KIND_TEXT, KIND_CHOICE):
            continue
        control: dict[str, Any] = {
            "name": name,
            "kind": kind,
            "label": str(entry.get("label") or name),
            "help": str(entry.get("help") or ""),
        }
        if kind == KIND_NUMBER:
            try:
                control.update(
                    default=float(entry["default"]),
                    minimum=float(entry["minimum"]),
                    maximum=float(entry["maximum"]),
                    step=float(entry.get("step") or 0.0),
                )
                if entry.get("integer") is True:
                    control["integer"] = True
            except (KeyError, TypeError, ValueError):
                continue
            if entry.get("limits_by"):
                control["limits_by"] = str(entry["limits_by"])
                control["limits"] = {str(k): dict(v) for k, v in entry["limits"].items()}
            if control["minimum"] > control["maximum"] or not (
                control["minimum"] <= control["default"] <= control["maximum"]
            ):
                continue
        elif kind == KIND_CHOICE:
            choices = [[str(v), str(t)] for v, t in entry.get("choices") or ()]
            control.update(choices=choices, default=str(entry.get("default") or ""))
            if control["default"] not in [value for value, _ in choices]:
                continue
        else:
            control["fallback_field"] = str(entry.get("fallback_field") or "")
            control["required"] = bool(entry.get("required", False))
            if entry.get("file") == FILE_VIDEO:
                control["file"] = (
                    FILE_VIDEO  # VIDEO-10A-FORMS: a local video path, hashed at admission
                )
            if entry.get("latent_file") is True:
                # VIDEO-05A: a local .latent path, hashed like a video file.  Not "file": the phone and the PC's
                # Motion Library button are for videos.
                control["latent_file"] = True
        controls.append(control)
    return controls


def ordered_pairs(spec: Any) -> list[tuple[str, str]]:
    raw = (getattr(spec, "backend_defaults", None) or {}).get(ORDERED_PAIRS_KEY)
    pairs: list[tuple[str, str]] = []
    for item in raw if isinstance(raw, (list, tuple)) else ():
        if isinstance(item, (list, tuple)) and len(item) == 2:
            pairs.append((str(item[0]), str(item[1])))
    return pairs


def operator_controls_projection(spec: Any) -> list[dict[str, Any]] | None:
    """What an operator form needs to render the declared controls, or None when there are none."""

    controls = operator_controls(spec)
    return controls or None


def vary_controls_projection(spec: Any) -> list[dict[str, Any]] | None:
    """What Try variants offers: the declared controls and the reviewed graphs beside this version."""

    from src.video.workflow_graph_experiments import graph_controls

    return [*operator_controls(spec), *graph_controls(spec)] or None


def _format_number(value: float) -> str:
    return f"{value:g}"


def resolve_operator_controls(spec: Any, form_data: Mapping[str, Any]) -> dict[str, Any] | None:
    """Validate the operator's controls against the spec and return the frozen effective values.

    Empty numbers take the declared default; an empty text control takes its declared fallback
    field's text (recorded as an explicit value).  Returns None when the spec declares no
    controls.  Illegal values are rejected, never clamped or rounded.
    """

    controls = operator_controls(spec)
    submitted = form_data.get(OPERATOR_CONTROLS_KEY)
    if not controls:
        if isinstance(submitted, Mapping) and any(
            str(value if value is not None else "").strip() for value in submitted.values()
        ):
            raise ValueError(f"'{_spec_name(spec)}' does not accept workflow controls.")
        return None
    supplied = dict(submitted) if isinstance(submitted, Mapping) else {}
    known = {control["name"] for control in controls}
    files = {c["name"] for c in controls if c.get("file") or c.get("latent_file")}
    # A replay hands back the frozen block: its recorded hashes are ignored and taken again from the file.
    supplied = {
        n: v
        for n, v in supplied.items()
        if not (n.endswith(SHA_SUFFIX) and n[: -len(SHA_SUFFIX)] in files)
    }
    unknown = sorted(name for name in supplied if name not in known)
    if unknown:
        raise ValueError(
            f"'{_spec_name(spec)}' does not accept the control(s): {', '.join(unknown)}."
        )

    resolved: dict[str, Any] = {}
    for control in controls:
        name, label = control["name"], control["label"]
        raw = supplied.get(name)
        text = str(raw if raw is not None else "").strip()
        if control["kind"] == KIND_TEXT:
            if not text and control["fallback_field"]:
                text = str(form_data.get(control["fallback_field"]) or "").strip()
            if not text and control["required"]:
                raise ValueError(f"'{_spec_name(spec)}' needs a {label}.")
            resolved[name] = text
            if (control.get("file") or control.get("latent_file")) and text:
                source = Path(text).expanduser()
                if not source.is_file():
                    raise ValueError(
                        f"{label}: the file '{text}' was not found. Nothing was queued."
                    )
                try:
                    resolved[f"{name}{SHA_SUFFIX}"] = file_sha256(source)
                except OSError as exc:
                    raise ValueError(
                        f"{label}: '{text}' could not be read. Nothing was queued."
                    ) from exc
            continue
        if control["kind"] == KIND_CHOICE:
            value = text or control["default"]
            if value not in [known_value for known_value, _ in control["choices"]]:
                allowed = ", ".join(shown for _, shown in control["choices"])
                raise ValueError(f"{label} must be one of: {allowed}.")
            resolved[name] = value
            continue
        if control.get("limits_by"):
            # The choice is declared before the number that follows it, so it is already resolved.
            chosen = str(resolved[control["limits_by"]])
            own = control["limits"][chosen]
            control = {**control, "maximum": own["maximum"], "default": own["default"]}
            shown = dict(next(c for c in controls if c["name"] == control["limits_by"])["choices"])
            label = f"{label} for {shown[chosen]}"
        if not text:
            resolved[name] = (
                int(control["default"]) if control.get("integer") else control["default"]
            )
            continue
        try:
            number = float(text)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be a number.") from exc
        if not math.isfinite(number) or not control["minimum"] <= number <= control["maximum"]:
            raise ValueError(
                f"{label} must be between {_format_number(control['minimum'])} and "
                f"{_format_number(control['maximum'])} (default {_format_number(control['default'])})."
            )
        if control.get("integer") and not number.is_integer():
            raise ValueError(f"{label} must be a whole number.")
        resolved[name] = int(number) if control.get("integer") else number
    for first, second in ordered_pairs(spec):
        if first in resolved and second in resolved and resolved[first] > resolved[second]:
            labels = {control["name"]: control["label"] for control in controls}
            raise ValueError(
                f"{labels.get(first, first)} ({_format_number(resolved[first])}) must not be greater "
                f"than {labels.get(second, second)} ({_format_number(resolved[second])})."
            )
    return resolved


def control_defaults(spec: Any) -> dict[str, Any]:
    """Declared numeric defaults (text controls have no fixed default)."""

    return {
        c["name"]: c["default"]
        for c in operator_controls(spec)
        if c["kind"] == KIND_NUMBER and not c.get("limits_by")
    }


__all__ = [
    "KIND_CHOICE",
    "KIND_NUMBER",
    "KIND_TEXT",
    "OPERATOR_CONTROLS_KEY",
    "ORDERED_PAIRS_KEY",
    "control_defaults",
    "operator_controls",
    "operator_controls_projection",
    "ordered_pairs",
    "resolve_operator_controls",
]
