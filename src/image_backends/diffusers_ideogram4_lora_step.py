"""The contained child's LoRA step for Ideogram 4 (IMG-LORA-IDEOGRAM4).

Runs after the components are parked in host memory. Diffusers converts the file and peft adds the layers beside the 4-bit
weights of the conditional transformer; nothing is merged, so the existing swaps carry the LoRA along. Diffusers 0.40.0 only
logs a warning when a file matches nothing and silently drops DoRA keys, so this step counts the layers itself and stops
the job rather than make a picture without the LoRA. Imports nothing heavy.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.image_backends.diffusers_residency import CODE_REQUEST_INVALID, ResidencyRefusal

CODE_LORA_INVALID = "lora_invalid"
LORA_PACKAGE = "peft"
ADAPTER_NAME = "stablenew"
MAX_WEIGHT = 2.0
_MAX_HEADER = 100 * 1024 * 1024
_WEIGHT_KEY = re.compile(r"^transformer\.(?P<layer>.+)\.lora_(?P<side>[AB])\.weight$")
_DORA = ("dora_scale", "lora_magnitude_vector")


@dataclass(frozen=True, slots=True)
class LoraRequest:
    path: str
    sha256: str
    weight: float


def lora_from_request(request: Mapping[str, Any]) -> LoraRequest | None:
    """The job's LoRA, or ``None``; a malformed entry is refused."""

    if "lora" not in request:
        return None
    item = request["lora"]
    path = item.get("path") if isinstance(item, Mapping) else None
    sha256 = item.get("sha256") if isinstance(item, Mapping) else None
    weight = item.get("weight") if isinstance(item, Mapping) else None
    if (
        not isinstance(path, str)
        or not Path(path).is_absolute()
        or not path.lower().endswith(".safetensors")
        or not isinstance(sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", sha256) is None
        or isinstance(weight, bool)
        or not isinstance(weight, (int, float))
        or not math.isfinite(weight)
        or not 0 < weight <= MAX_WEIGHT
    ):
        raise ResidencyRefusal(CODE_REQUEST_INVALID, "The job's LoRA entry is not valid")
    return LoraRequest(path, sha256, float(weight))


def _refuse(lora: LoraRequest, reason: str) -> ResidencyRefusal:
    return ResidencyRefusal(CODE_LORA_INVALID, f"LoRA '{Path(lora.path).stem}' {reason}")


def check_lora_file(lora: LoraRequest) -> None:
    """The file is the one the job names and holds no DoRA keys (header and hash only)."""

    try:
        with open(lora.path, "rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
            handle.seek(0)
            size = int.from_bytes(handle.read(8), "little")
            header = json.loads(handle.read(size)) if 0 < size <= _MAX_HEADER else None
    except (OSError, ValueError) as exc:
        raise _refuse(lora, f"could not be read: {exc}") from exc
    if actual != lora.sha256:
        raise _refuse(lora, "has changed since the job was checked (its SHA-256 differs)")
    if not isinstance(header, dict):
        raise _refuse(lora, "is not a safetensors file")
    if any(marker in key for key in header for marker in _DORA):
        raise _refuse(lora, "is a DoRA, which Diffusers cannot apply to Ideogram 4")


def _expected_layers(lora: LoraRequest, converted: Mapping[str, Any]) -> set[str]:
    sides: dict[str, set[str]] = {"A": set(), "B": set()}
    unknown = []
    for key in converted:
        match = _WEIGHT_KEY.match(str(key))
        if match is None:
            unknown.append(str(key))
        else:
            sides[match["side"]].add(match["layer"])
    if unknown:
        raise _refuse(
            lora,
            f"has {len(unknown)} entries that do not belong to the Ideogram 4 transformer "
            f"(first: {sorted(unknown)[0]})",
        )
    if not sides["A"] or sides["A"] != sides["B"]:
        raise _refuse(lora, "has no complete Ideogram 4 layers")
    return sides["A"]


def load_lora(pipe: Any, lora: LoraRequest) -> dict[str, Any]:
    """Add the LoRA to the conditional transformer at its strength, and prove that every layer was added."""

    check_lora_file(lora)
    path = Path(lora.path)
    source = {"weight_name": path.name, "local_files_only": True}
    try:
        expected = _expected_layers(lora, pipe.lora_state_dict(str(path.parent), **source))
        pipe.load_lora_weights(str(path.parent), adapter_name=ADAPTER_NAME, **source)
    except (KeyError, ValueError) as exc:
        raise _refuse(lora, f"does not fit Ideogram 4: {str(exc)[:300]}") from exc
    added = {
        name
        for name, module in pipe.transformer.named_modules()
        if ADAPTER_NAME in (getattr(module, "lora_A", None) or {})
    }
    missing = expected - added
    if missing:
        raise _refuse(
            lora,
            f"was not applied: {len(missing)} of its {len(expected)} layers were not added "
            f"(first: {sorted(missing)[0]})",
        )
    pipe.set_adapters([ADAPTER_NAME], [lora.weight])
    return {
        "path": lora.path,
        "sha256": lora.sha256,
        "weight": lora.weight,
        "layers": len(expected),
    }


__all__ = [
    "ADAPTER_NAME",
    "CODE_LORA_INVALID",
    "LORA_PACKAGE",
    "LoraRequest",
    "check_lora_file",
    "load_lora",
    "lora_from_request",
]
