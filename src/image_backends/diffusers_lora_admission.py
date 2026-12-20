"""The parent's LoRA check for an Ideogram 4 job: the file's own metadata, its path, and peft, before the GPU is used."""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.image_backends.diffusers_ideogram4_lora_step import LORA_PACKAGE
from src.image_backends.diffusers_ideogram4_profile import Ideogram4Profile, Ideogram4ProfileError
from src.image_backends.forge_klein_lora import RegistryLoraResolver
from src.image_backends.ideogram4_lora import ideogram4_lora_selection


class Ideogram4LoraAdmission:
    def __init__(
        self,
        resolver: Any | None = None,
        find_spec: Callable[[str], object | None] = importlib.util.find_spec,
    ) -> None:
        self._resolver = resolver
        self._find_spec = find_spec

    def _judge(self, profile: Ideogram4Profile, prompt: str, declared: Any = ()) -> tuple[Any, ...]:
        resolver = self._resolver or RegistryLoraResolver()
        problems, decisions, tags = ideogram4_lora_selection(
            profile.max_loras, prompt, resolver, declared
        )
        if tags and self._find_spec(LORA_PACKAGE) is None:
            problems.append(
                "a LoRA needs the Python package 'peft', which is not installed (requirements-ideogram.txt); "
                "jobs without a LoRA run without it"
            )
        if problems:
            raise Ideogram4ProfileError(
                f"{profile.display_name} cannot run this work: " + "; ".join(problems)
            )
        return resolver, decisions, tags

    def check_njr(self, profile: Ideogram4Profile, njr: Any) -> None:
        declared = [(tag.name, tag.weight) for tag in getattr(njr, "lora_tags", None) or ()]
        self._judge(profile, str(getattr(njr, "positive_prompt", "") or ""), declared)

    def resolve(self, profile: Ideogram4Profile, prompt: str) -> dict[str, Any] | None:
        """The one LoRA file of the job (path, SHA-256, strength, why it fits), or ``None``."""

        resolver, decisions, tags = self._judge(profile, prompt)
        if not tags:
            return None
        [tag], [decision] = tags, decisions
        path = next((p for p in resolver.locations_for(tag.name) if Path(p).is_file()), None)
        if path is None or not decision.sha256:
            raise Ideogram4ProfileError(f"The file of LoRA '{tag.name}' was not found on disk")
        return {
            "name": tag.name,
            "path": str(Path(path).resolve()),
            "sha256": decision.sha256,
            "weight": tag.weight,
            "fit": decision.as_dict(),
        }


__all__ = ["Ideogram4LoraAdmission"]
