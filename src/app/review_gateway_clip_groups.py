"""CLIP-REVIEW CR-3: the phone's variant groups, on the PC side of publishing.

A clip's manifest names its place in a group of variants (``clip_group``) when the PC can prove one
(``src/review/clip_group.py``), and only to a gateway that lists ``clip_groups``. A clip published before a later
variant existed (the original of a re-run) is joined to the group through the item-sources route, so the group on the
phone has every member the gateway still holds; nothing is published again.

Both are display and grouping only: a failure here never holds a clip back.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.review.clip_group import BatchIdentity, ClipGroup, ClipGroupReader
from src.review.output_info import recorded_clip_job

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ClipGroupFacts:
    """The group a published clip is in, and the clip's own job in it."""

    group: ClipGroup
    job_id: str

    def manifest(self) -> dict[str, Any] | None:
        return self.group.manifest(self.job_id)


#: ``clip path -> its group`` (``None`` for a single clip or one that cannot be read).
ClipGroupOf = Callable[[Path], "ClipGroupFacts | None"]


def clip_group_reader(repository: Any, identity: BatchIdentity) -> ClipGroupOf:
    """The group of the clip at a path, by the job its run manifest names (read only, by id)."""

    reader = ClipGroupReader(repository, identity)

    def read(path: Path) -> ClipGroupFacts | None:
        job_id = recorded_clip_job(path)
        group = reader.group_of(job_id) if job_id else None
        if group is None or group.member(job_id) is None:
            return None
        return ClipGroupFacts(group, job_id)

    return read


def earlier_members(
    facts: ClipGroupFacts, root: Path, published: Callable[[str], Mapping[str, Any] | None]
) -> list[tuple[str, str, dict[str, Any]]]:
    """``(library_id, relative path, clip_group member)`` of the other members whose clip is already published.

    A member's clip is the file its finished job's result names, found under the Output folder by the same key the
    library uses; one the ledger does not hold as published is left to publish with its own manifest.
    """

    from src.app.site_library_reconcile import key_for

    found: list[tuple[str, str, dict[str, Any]]] = []
    for member in facts.group.members:
        if member.job_id == facts.job_id:
            continue
        body = facts.group.manifest(member.job_id)
        for output in member.outputs:
            try:
                rel = Path(os.path.abspath(output)).relative_to(root).as_posix()
            except ValueError:
                continue
            library_id = key_for(rel)
            row = published(library_id)
            if body is not None and row is not None and row["state"] == "published":
                found.append((library_id, str(row["rel_path"]), body))
                break
    return found


__all__ = ["ClipGroupFacts", "ClipGroupOf", "clip_group_reader", "earlier_members"]
