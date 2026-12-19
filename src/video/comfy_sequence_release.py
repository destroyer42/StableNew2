"""VIDEO-SEQ-WARM: what the Comfy backend does with its owned runtime when a video sequence ends."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def release_or_hold_for_sequence(
    backend: Any,
    workflows: Sequence[tuple[str, str]],
    completed: bool,
    *,
    release_after_job: Any,
) -> dict[str, Any]:
    """The one sequence-end release: stop the StableNew-owned runtime if any segment's workflow declares
    ``release_owned_runtime_after_job``, exactly as a single clip would have after each job.

    A sequence that ``completed`` and whose workflow declares an idle grace (``keep_warm_between_jobs_seconds``) hands
    the owned process to the same warm-hold slot a standalone clip uses, so the next job claims it warm. A failed or
    cancelled sequence, a finishing pass, and a process that is no longer the one the sequence warmed release as before.

    Goes through the backend's ownership interface only (``_release_owned_runtime``): a runtime StableNew did not
    launch and still own is never stopped, and a workflow with no such policy leaves it running."""

    warm_pid, held_key, finishing = (
        backend._sequence_warm_pid,
        backend._sequence_warm_key,
        backend._sequence_finishing,
    )
    backend._sequence_warm_pid = backend._sequence_warm_key = (
        None  # the sequence is over: nothing is warm any more
    )
    backend._sequence_finishing = False
    for workflow_id, version in dict.fromkeys(workflows):
        try:
            spec = backend._workflow_registry.get(workflow_id, version, allow_experimental=True)
        except KeyError:
            continue
        if not release_after_job(spec):
            continue
        if (
            completed
            and not finishing
            and warm_pid is not None
            and backend._owned_running_pid() == warm_pid
        ):
            key = held_key or (str(spec.workflow_id), str(spec.workflow_version))
            try:  # the last segment's workflow is the one whose models the process holds
                held = backend._hold_owned_runtime(
                    backend._workflow_registry.get(key[0], key[1], allow_experimental=True), key
                )
            except KeyError:
                held = None
            if held is not None:
                return dict(held)
        return dict(backend._release_owned_runtime())
    return {"policy": "none_declared", "released": False}
