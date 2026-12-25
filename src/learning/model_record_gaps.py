"""Models the files and the private catalogue do not share, so neither side is silently left out.

``no_file``: catalogue entries that fit no file here. ``no_record``: checkpoint files the catalogue says nothing about.
Pure; both are empty when no catalogue was read, because then every file would be "without a record".
"""

from __future__ import annotations

from dataclasses import dataclass, fields

from src.learning.model_facts import (
    KIND_IMAGE,
    SOURCE_CATALOGUE,
    Answer,
    ModelFactsReport,
    ModelRecord,
)

NO_FILE_HEADING = "In the catalogue, no file on this PC"
NO_RECORD_HEADING = "Files with no catalogue record"


@dataclass(frozen=True)
class RecordGaps:
    no_file: tuple[str, ...] = ()
    no_record: tuple[str, ...] = ()


def _catalogued(record: ModelRecord) -> bool:
    answers = [getattr(record, field.name) for field in fields(record)]
    answers.extend(getattr(record, "features", {}).values())
    return any(
        fact.source.startswith(SOURCE_CATALOGUE)
        for answer in answers
        if isinstance(answer, Answer)
        for fact in answer.facts
    )


def record_gaps(report: ModelFactsReport) -> RecordGaps:
    no_file = {u.name for u in report.unjoined if u.source == SOURCE_CATALOGUE and u.name}
    images = [m for m in report.models if m.kind == KIND_IMAGE and m.in_library]
    known = [_catalogued(record) for record in images]
    if not no_file and not any(known):
        return RecordGaps()
    no_record = {record.name for record, found in zip(images, known, strict=True) if not found}
    return RecordGaps(
        tuple(sorted(no_file, key=str.lower)), tuple(sorted(no_record, key=str.lower))
    )
