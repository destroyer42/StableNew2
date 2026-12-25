"""Reading the output descriptors in a ComfyUI history entry: which files a workflow produced."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any


def is_generated_output(descriptor: Mapping[str, Any]) -> bool:
    """Only files a workflow *produced* are artifacts.  Comfy also reports previews of inputs
    (for example ``LoadVideo`` echoes its source clip as ``type: input``) and temp previews;
    neither is a generated result."""

    return str(descriptor.get("type") or "output") == "output"


def latent_output_provenance(
    history_entry: Mapping[str, Any], compiled_outputs: Mapping[str, Any]
) -> dict[str, list[str]]:
    """``{"latent_paths": [...]}`` for the ``SaveLatent`` files of a run, else ``{}`` (VIDEO-05A).

    A clip's own last latents are the next segment's input, never a video or frame output.
    """

    output_dir = Path(str(compiled_outputs.get("output_dir") or "")).expanduser()
    outputs = history_entry.get("outputs")
    found: list[str] = []
    for node_payload in outputs.values() if isinstance(outputs, Mapping) else ():
        descriptors = node_payload.get("latents") if isinstance(node_payload, Mapping) else None
        for descriptor in descriptors if isinstance(descriptors, list) else ():
            if not isinstance(descriptor, Mapping) or not is_generated_output(descriptor):
                continue
            name = str(descriptor.get("filename") or "").strip()
            if name:
                # An absolute name (a localized copy) stands alone under ``/``.
                found.append(str(output_dir / str(descriptor.get("subfolder") or "") / name))
    return {"latent_paths": list(dict.fromkeys(found))} if found else {}
