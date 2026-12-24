"""Execution eligibility checks used before the canonical repository admission."""

from typing import Any

from src.pipeline.image_admission import require_image_admission
from src.pipeline.retired_execution import require_no_retired_execution
from src.pipeline.source_image_check import require_readable_sources
from src.video.workflow_admission import require_workflow_admission


def require_execution_admission(record: Any, *, serial: bool = False) -> None:
    require_no_retired_execution(record)
    from src.queue.serial_attempt import picture_bound, worker_of

    if worker_of(record) != "local" and serial is not True:
        from src.services.mac_image_consent import MAC_COPY_REFUSED

        # ValueError, like every other admission refusal, so a replay shows it as one.
        raise ValueError(MAC_COPY_REFUSED)
    if picture_bound(record):
        # The Mac renders it, so this PC's image backend plan does not apply. The binder checks every setting.
        from src.services.mac_image_consent import require_mac_image_admission

        require_mac_image_admission(record, serial=serial)
        return
    require_workflow_admission(record, serial=serial)
    # N1: real image-plan blocks are reported at Queue, never only after the job has waited in the queue.
    require_image_admission(record)
    from src.video.movie_assembly_engine import require_movie_assembly_admission

    require_movie_assembly_admission(record)


__all__ = ["require_execution_admission", "require_readable_sources"]
