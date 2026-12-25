"""UXM-05: the Preview's own compile tells the app where each setting came from; a stale answer is not kept."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.contracts import PreviewProjection, PreviewRequest
from src.controller.app_controller_services.background_task_coordinator import (
    BackgroundTaskCoordinator,
)
from src.controller.app_controller_services.runtime_projection_coordinator import (
    RuntimeProjectionCoordinator,
)
from src.controller.recipe_extras_service import build_with_recipes
from src.gui.app_state_projection_sink import AppStateProjectionSink
from src.gui.app_state_v2 import AppStateV2
from src.pipeline.setting_sources import PACK, PAGE, Source, SourceTrail
from tests.helpers.setting_sources_cases import World


def test_the_preview_refresh_brings_the_map_of_every_shown_job(tmp_path: Path) -> None:
    world = World(tmp_path)
    state = AppStateV2()
    pipeline = SimpleNamespace(_config_manager=world.config, _app_controller=None)
    coordinator = RuntimeProjectionCoordinator(
        sink=AppStateProjectionSink(state),
        background_tasks=BackgroundTaskCoordinator(run_inline=True),
        build_queue_projection=lambda: ([], []),
        load_history_entries=lambda _limit: [],
        summarize_running_job=lambda _job: None,
    )
    request = PreviewRequest(
        pack_entries=tuple(world.entries(name="plain", trail=SourceTrail())),
        preview_revision=state.preview_revision,
    )
    coordinator.publish_preview_refresh(
        request,
        build_preview_jobs=lambda asked: build_with_recipes(
            pipeline, world.builder, list(asked.pack_entries), dict(asked.global_policy)
        ),
    )

    shown = [job.job_id for job in state.preview_jobs]
    assert len(shown) == 1 and list(state.preview_sources) == shown
    assert state.preview_sources[shown[0]]["steps"] == Source(30, PACK, 22, PAGE)
    assert request.global_policy == ()  # the caller's request is left as it was


def test_an_answer_for_an_older_draft_does_not_replace_the_map() -> None:
    state = AppStateV2()
    sink = AppStateProjectionSink(state)
    current: dict[str, Any] = {"shown": {"steps": Source(20, PAGE)}}
    state.preview_sources = current
    stale = state.preview_revision
    state.invalidate_preview()
    assert state.preview_revision != stale

    sink.apply_preview_projection(PreviewProjection(1, (), stale, None, {"old": {}}))
    assert state.preview_sources is current

    fresh = {"new": {"steps": Source(30, PACK)}}
    sink.apply_preview_projection(PreviewProjection(2, (), state.preview_revision, None, fresh))
    assert state.preview_sources == fresh
