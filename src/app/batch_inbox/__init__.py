"""Idle-batch inbox: the batch file format, its pickup, planning and admission (IDLE-GPU-100 slices IG-2, IG-3).

A batch file is a list of intents, never a built job. This package reads, checks and files those batches. The
``planning`` module turns intents into records through the existing builders (deterministic job ids); the ``service``
module admits them in a window, only through ``JobService.submit_njrs``. Both are imported explicitly, not from here,
so importing this package stays light and has no side effects.
"""

from src.app.batch_inbox.pickup import InboxPickup, PickupOutcome, PickupResult
from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.app.batch_inbox.schema import (
    SCHEMA,
    Authorization,
    BatchFile,
    EvalSuiteRunIntent,
    ImageRecipeIntent,
    Intent,
    Review,
    VideoWorkflowIntent,
)
from src.app.batch_inbox.store import BatchRecord, InboxStore, default_inbox_root
from src.app.batch_inbox.validator import parse_batch_bytes

__all__ = [
    "SCHEMA",
    "Authorization",
    "BatchFile",
    "BatchRecord",
    "BatchRejected",
    "EvalSuiteRunIntent",
    "ImageRecipeIntent",
    "InboxPickup",
    "InboxStore",
    "Intent",
    "PickupOutcome",
    "PickupResult",
    "RejectReason",
    "Review",
    "VideoWorkflowIntent",
    "default_inbox_root",
    "parse_batch_bytes",
]
