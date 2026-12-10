"""The closed set of reasons a batch file is refused, and the exception that carries one."""

from __future__ import annotations

from enum import StrEnum

#: A rejection detail can quote a key or id from a hostile file, so it is short and printable.
MAX_DETAIL_CHARS = 300


class RejectReason(StrEnum):
    """Written to ``rejected\\<id>.reason.json``. One bad intent rejects the whole batch."""

    FILE_TOO_LARGE = "file_too_large"
    NOT_A_REGULAR_FILE = "not_a_regular_file"
    ENCODING_INVALID = "encoding_invalid"
    JSON_INVALID = "json_invalid"
    SCHEMA_UNSUPPORTED = "schema_unsupported"
    UNKNOWN_KEY = "unknown_key"
    FIELD_MISSING = "field_missing"
    FIELD_INVALID = "field_invalid"
    STRING_TOO_LONG = "string_too_long"
    BATCH_ID_INVALID = "batch_id_invalid"
    BATCH_ID_MISMATCH = "batch_id_mismatch"
    INTENT_COUNT_INVALID = "intent_count_invalid"
    INTENT_KIND_UNKNOWN = "intent_kind_unknown"
    AUTHORIZATION_INVALID = "authorization_invalid"
    CAPABILITY_WITHOUT_RATING = "capability_without_rating"
    LICENCE_ATTESTATION_REQUIRED = "licence_attestation_required"
    SOURCE_PATH_REFUSED = "source_path_refused"
    SOURCE_OUTSIDE_ROOTS = "source_outside_roots"
    SOURCE_UNREADABLE = "source_unreadable"
    BATCH_CONFLICT = "batch_conflict"
    STATE_RECORD_UNREADABLE = "state_record_unreadable"
    VALIDATION_FAILED = "validation_failed"
    #: Raised at planning (slice IG-3): a model, node or weights file is missing. Nothing is ever downloaded.
    MODEL_MISSING = "model_missing"
    #: Raised at planning (slice IG-3): the surface's builder refused an intent (a changed suite, a bad recipe).
    PLANNING_FAILED = "planning_failed"


def printable(text: object, limit: int = MAX_DETAIL_CHARS) -> str:
    """``text`` with unprintable characters replaced, cut to ``limit``."""

    cleaned = "".join(char if char.isprintable() else "?" for char in str(text)[:limit])
    return cleaned


class BatchRejected(ValueError):
    """The whole batch is refused. ``intent_index`` names the intent at fault, when one is."""

    def __init__(
        self, reason: RejectReason, detail: str = "", *, intent_index: int | None = None
    ) -> None:
        self.reason = reason
        self.detail = printable(detail)
        self.intent_index = intent_index
        super().__init__(f"{reason.value}: {self.detail}" if self.detail else reason.value)
