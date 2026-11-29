"""PERF-LOCKS: restoring a saved experiment checkpoints it once, not once per completed variant.

Each checkpoint rewrites the session file and refreshes the guide on the UI thread; the 31 s Learning-tab freeze of
2026-11-28 was inside this restore.
"""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

from src.gui.controllers.learning_controller import LearningController
from src.gui.learning_state import LearningState
from src.queue.job_model import JobStatus
from tests.learning_v2.test_learning_recovery_260 import (
    RepositoryService,
    planned,
    repository,  # noqa: F401 - pytest fixture
    result_for,
    transition,
)


def test_restore_publishes_every_completion_but_checkpoints_once(tmp_path, repository):  # noqa: F811
    controller, _ = planned(tmp_path, repository)
    controller.run_plan()
    payload = json.loads(json.dumps(controller.export_resume_state()))
    for variant in controller.learning_state.plan:
        transition(repository, variant.job_id, JobStatus.COMPLETED, result_for(tmp_path))
    state = LearningState()
    service = RepositoryService(repository)
    restored = LearningController(state, pipeline_controller=SimpleNamespace(_job_service=service))
    checkpoints: list[list[str]] = []
    restored.add_resume_state_listener(lambda: checkpoints.append([v.status for v in state.plan]))

    assert restored.restore_resume_state(copy.deepcopy(payload))

    assert len(state.plan) > 1
    assert len(checkpoints) == 1, f"{len(checkpoints)} checkpoints for {len(state.plan)} variants"
    assert checkpoints[0] == ["completed"] * len(state.plan)
    assert not service.calls

    # A completion after the restore still checkpoints at once.
    restored._notify_resume_state_changed()
    assert len(checkpoints) == 2
