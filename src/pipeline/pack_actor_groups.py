"""Where a PromptPack configuration names its actors (story plan, plan origin, or directly)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def extract_actor_groups(payload: Any) -> list[Any]:
    data = _mapping(payload)
    if not data:
        return []
    metadata = _mapping(data.get("metadata"))
    groups: list[Any] = []
    for story_plan in (data.get("story_plan"), metadata.get("story_plan")):
        story_plan_payload = _mapping(story_plan)
        if story_plan_payload.get("actors"):
            groups.append(story_plan_payload.get("actors"))
    for plan_origin in (data.get("plan_origin"), metadata.get("plan_origin")):
        plan_origin_payload = _mapping(plan_origin)
        if plan_origin_payload.get("actors"):
            groups.append(plan_origin_payload.get("actors"))
    for actors in (data.get("actors"), metadata.get("actors")):
        if actors:
            groups.append(actors)
    return groups


__all__ = ["extract_actor_groups"]
