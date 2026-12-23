"""Tiny made-up LoRA files: a real safetensors header with zero weights."""

from __future__ import annotations

import json
import struct
from pathlib import Path

WAN_LAYERS = {
    "blocks.0.self_attn.q": (5120, 5120),
    "blocks.39.cross_attn.v": (5120, 5120),
    "blocks.0.ffn.0": (5120, 13824),
}


def plain_lora(
    layers: dict[str, tuple[int, int]] = WAN_LAYERS,
    *,
    rank: int = 1,
    prefix: str = "diffusion_model.",
    down: str = "lora_A.weight",
    up: str = "lora_B.weight",
) -> dict[str, list[int]]:
    shapes: dict[str, list[int]] = {}
    for name, (inputs, outputs) in layers.items():
        module = prefix + (name if prefix.endswith(".") else name.replace(".", "_"))
        shapes[f"{module}.{down}"] = [rank, inputs]
        shapes[f"{module}.{up}"] = [outputs, rank]
    return shapes


def write_lora(
    path: Path,
    shapes: dict[str, list[int]] | None = None,
    *,
    metadata: dict[str, str] | None = None,
    fill: int = 0,
) -> Path:
    header: dict[str, object] = {"__metadata__": metadata} if metadata else {}
    offset = 0
    for name, shape in (plain_lora() if shapes is None else shapes).items():
        size = 2
        for dim in shape:
            size *= dim
        header[name] = {"dtype": "F16", "shape": shape, "data_offsets": [offset, offset + size]}
        offset += size
    encoded = json.dumps(header).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(encoded)) + encoded + bytes([fill]) * offset)
    return path
