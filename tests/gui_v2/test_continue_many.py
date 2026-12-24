"""PC-CATCH-UP-1: several clips continued with one action on the PC. The phone's own compiler is the yardstick for the
jobs. Fake jobs and small PNGs; no GPU, Comfy process, FFmpeg or network."""

from __future__ import annotations

import itertools
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control.continue_sets import ContinueAsk
from src.app.site_phone_continue import compile_continuation
from src.controller import continue_clips
from src.controller.continue_clips import ManyChoices, plan_continuations, queue_continuations
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.views.video_workflow_continue_many_v2 import (
    CHOSEN_HELPERS,
    NO_HELPER_LORAS,
    ContinueManyDialog,
    open_continue_many,
)
from src.gui.views.video_workflow_recent_outputs_panel_v2 import WorkflowRecentOutputsPanel
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.queue.job_model import JobStatus
from src.video.motion_intent import frames_for_duration, length_policy
from src.video.sequence_ledger import sha256_of
from src.video.storyboard_tree_store import StoryboardTreeStore
from src.video.workflow_frame_count import frame_count_policy
from tests.app.test_v1_6_phone_continue import _Repository, unsmoothed_mp4
from tests.gui_v2.test_phone_clip_parity import comparable
from tests.gui_v2.test_pr_vid_ux_314_recent_outputs_panel import _output, _pump_until
from tests.helpers.make_video_313 import make_app, make_window
from tests.helpers.storyboard_380 import REG, builder, frames_out_job, refused_job
from tests.helpers.video_tab_driver import drive

SEED = 77


def _job(njr: Any) -> Any:
    """The comparable job without its sequence id, drawn at random for every job, and the digest over that id."""

    def cut(value: Any) -> Any:
        if isinstance(value, dict):
            drawn = {"sequence_id", "plan_digest"}
            return {key: cut(item) for key, item in value.items() if key not in drawn}
        return [cut(item) for item in value] if isinstance(value, list | tuple) else value

    return cut(comparable(njr))


class Env:
    """Two finished clips and one that cannot be continued."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.sources = [frames_out_job(root / name, count=17) for name in ("a", "b")]
        self.clips = [job_id for _source, job_id, _frames in self.sources]
        refused, self.refused = refused_job(root / "c", "missing_frames")
        self.jobs: dict[str, Any] = {}
        self.files: dict[str, Any] = {}
        for source in (*(entry[0] for entry in self.sources), refused):
            self.jobs.update(source.jobs)
            self.files.update(source.files)

    def service(self, name: str) -> tuple[StoryboardSubmissionService, list[Any]]:
        repository = _Repository(jobs=dict(self.jobs), files=dict(self.files))
        queued: list[Any] = []

        def submit(njrs: list[Any], _policy: Any) -> list[str]:
            queued.extend(njrs)
            return [repository.add(njr, status=JobStatus.QUEUED) for njr in njrs]

        ids = itertools.count(1)
        service = StoryboardSubmissionService(
            njr_builder=builder(self.root),
            workflow_registry=REG,
            job_service=lambda: SimpleNamespace(submit_njrs=submit),
            repository=lambda: repository,
            store=StoryboardTreeStore(self.root / f"trees-{name}"),
            output_root=lambda: str(self.root),
            draw_seed=lambda: SEED,
            new_id=lambda: f"{next(ids):032x}",
        )
        return service, queued


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.mark.parametrize(
    ("choices", "ask", "seconds"),
    [
        (ManyChoices(), ContinueAsk(), None),
        (
            ManyChoices("she turns", "a quiet street", "blur", "last", 2.0),
            ContinueAsk(
                words={"motion": "she turns", "prompt": "a quiet street", "negative": "blur"},
                pick="last",
            ),
            2.0,
        ),
    ],
)
def test_the_jobs_are_the_phones(env, choices, ask, seconds) -> None:
    desktop, made = env.service("pc")
    phone, wanted = env.service("phone")

    result = queue_continuations(desktop, plan_continuations(desktop, env.clips, choices))
    (env.root / "storyboards").rename(env.root / "storyboards-pc")  # both runs draw the same ids
    for source, job_id, _frames in env.sources:
        path = unsmoothed_mp4(source, job_id)
        compiled = compile_continuation(
            phone,
            env.root,
            path,
            sha256_of(path),
            "",
            SEED,
            video=lambda *_a, **_k: pytest.fail("a Storyboard take does not use Make Video"),
            seconds=seconds,
            ask=ask,
        )
        compiled.build(lambda njrs: phone._job_service().submit_njrs(njrs, None))

    assert len(result.job_ids) == 2 and result.refused == ()
    assert [_job(njr) for njr in made] == [_job(njr) for njr in wanted]


def test_the_plan_counts_the_jobs_and_says_why_not_and_writes_nothing(env) -> None:
    service, queued = env.service("pc")

    plan = plan_continuations(
        service, [*env.clips, env.refused, "gone", env.clips[0]], ManyChoices()
    )

    assert [item.clip.job_id for item in plan.ready] == env.clips
    assert [item.job_id for item in plan.refused] == [env.refused, "gone"]
    assert all(item.reason for item in plan.refused)
    assert queued == [] and service.store.list_trees() == []


def test_one_refused_at_the_queue_leaves_the_others(env, monkeypatch) -> None:
    service, queued = env.service("pc")
    plan = plan_continuations(service, env.clips, ManyChoices())
    real = continue_clips.continue_clip

    def fails_first(service: Any, clip: Any, **given: Any) -> Any:
        if clip.job_id == env.clips[0]:
            raise continue_clips.ContinueRefused("Its file went.")
        return real(service, clip, **given)

    monkeypatch.setattr(continue_clips, "continue_clip", fails_first)

    result = queue_continuations(service, plan)

    assert len(result.job_ids) == len(queued) == 1
    assert [(item.job_id, item.reason) for item in result.refused] == [
        (env.clips[0], "Its file went.")
    ]


def _inline() -> BackgroundWorkRunner:
    return BackgroundWorkRunner(spawn=lambda _name, work: work(), dispatch=lambda fn: fn())


@pytest.mark.gui
def test_the_window_shows_the_plan_first_and_queues_it_once(tk_root, env) -> None:
    service, queued = env.service("pc")
    heard: list[Any] = []
    dialog = ContinueManyDialog(
        tk_root,
        [*env.clips, env.refused],
        service=lambda: service,
        on_queued=heard.append,
        runner=_inline(),
    )
    text = dialog.plan_view.get("1.0", "end")
    assert "Queues 2 jobs" in text and "Cannot be continued (1)" in text
    assert queued == [] and str(dialog.queue_button["state"]) == "normal"

    dialog.motion_var.set("she turns")
    assert str(dialog.queue_button["state"]) == "disabled", "a changed choice needs a new check"
    dialog.queue()
    assert queued == []

    dialog.motion_var.set("x" * 1001)
    dialog.check()
    assert "limit is 1000" in dialog.plan_view.get("1.0", "end")

    dialog.motion_var.set("she turns")
    dialog.check()
    dialog.queue()
    dialog.queue()
    assert len(queued) == 2 and len(heard) == 1
    assert not dialog.winfo_exists()


@pytest.mark.gui
def test_a_service_that_is_not_there_is_said(tk_root) -> None:
    def missing() -> Any:
        raise RuntimeError("no job repository")

    dialog = ContinueManyDialog(
        tk_root, ["a", "b"], service=missing, on_queued=pytest.fail, runner=_inline()
    )

    assert "no job repository" in dialog.plan_view.get("1.0", "end")
    dialog.destroy()


@pytest.mark.gui
def test_several_rows_can_be_selected_with_the_keyboard(tk_root, tmp_path) -> None:
    asked: list[Any] = []
    outputs = [_output(tmp_path, name) for name in ("one", "two", "three")]
    panel = WorkflowRecentOutputsPanel(
        tk_root, list_outputs=lambda: outputs, continue_clips=asked.append
    )
    panel.request_refresh()
    assert _pump_until(tk_root, lambda: len(panel.tree.get_children()) == 3)
    one, two, three = panel.tree.get_children()
    panel.tree.selection_set(one)
    panel.tree.focus(one)
    panel._on_select()
    assert panel.continue_many_button.cget("state") == "disabled"

    panel._extend(1)
    panel._on_select()
    assert panel.tree.selection() == (one, two)
    panel.continue_many_button.invoke()
    panel._on_select_all()
    panel._on_select()
    panel._on_continue_clips()

    assert asked == [(one, two), (one, two, three)]
    panel.destroy()


@pytest.mark.gui
def test_the_tab_opens_the_window_on_its_own_service(tk_root, env) -> None:
    service, _queued = env.service("pc")
    tab = ttk.Frame(tk_root)
    tab.status_var = tk.StringVar(tk_root)
    tab.app_controller = SimpleNamespace(
        get_video_workflow_controller=lambda: SimpleNamespace(storyboards=service)
    )

    dialog = open_continue_many(tab, env.clips)
    assert _pump_until(tk_root, lambda: dialog.plan is not None)
    dialog.queue()

    assert _pump_until(tk_root, lambda: "2 jobs queued" in tab.status_var.get())
    tab.destroy()


HELPER = {"helper": "dr34ml4y-i2v-v2", "high": 0.9, "low": 0.6}


def _own_engine_clip(env: Env) -> str:
    """Add a finished clip whose engine cannot make Storyboard takes."""

    form = {
        "workflow_id": "wan_animate2_prompt_i2v_v1",
        "workflow_version": "1.3.0",
        "prompt": "the person dances",
        "frame_count": 17,
        "experimental_opt_in": True,
    }
    source, job_id, _frames = frames_out_job(env.root / "d", count=17, form=form)
    env.jobs.update(source.jobs)
    env.files.update(source.files)
    return job_id


def test_chosen_helpers_reach_every_clip_as_the_phones_do(env) -> None:
    desktop, made = env.service("pc")
    phone, wanted = env.service("phone")

    result = queue_continuations(
        desktop, plan_continuations(desktop, env.clips, ManyChoices(helpers=(HELPER,)))
    )
    (env.root / "storyboards").rename(env.root / "storyboards-pc")
    for source, job_id, _frames in env.sources:
        path = unsmoothed_mp4(source, job_id)
        compile_continuation(
            phone,
            env.root,
            path,
            sha256_of(path),
            "",
            SEED,
            video=lambda *_a, **_k: pytest.fail("a Storyboard take does not use Make Video"),
            ask=ContinueAsk(helpers=(HELPER,)),
        ).build(lambda njrs: phone._job_service().submit_njrs(njrs, None))

    assert len(result.job_ids) == 2 and result.refused == ()
    assert [_job(njr) for njr in made] == [_job(njr) for njr in wanted]


def test_a_helper_that_cannot_be_used_is_named_for_the_clip_before_queueing(env) -> None:
    service, queued = env.service("pc")

    plan = plan_continuations(service, env.clips, ManyChoices(helpers=({"helper": "nope"},)))

    assert plan.ready == () and queued == []
    assert [item.job_id for item in plan.refused] == env.clips
    assert all("nope" in item.reason for item in plan.refused)


def test_a_clip_that_cannot_join_a_storyboard_starts_a_new_clip_like_the_phones(env) -> None:
    job_id = _own_engine_clip(env)
    service, queued = env.service("pc")
    asked: list[tuple[str, dict[str, Any]]] = []

    plan = plan_continuations(service, [job_id], ManyChoices(seconds=2.0))
    assert not plan.refused, plan.refused
    (item,) = plan.ready
    assert "cannot continue in a Storyboard: a new clip" in item.line

    result = queue_continuations(
        service, plan, lambda source, form: asked.append((source, form)) or "new-job"
    )

    assert result.job_ids == ("new-job",) and result.refused == () and queued == []
    ((source, form),) = asked
    assert Path(source).is_file()
    assert item.new_clip is not None
    spec = REG.get(item.new_clip.workflow_id, item.new_clip.workflow_version)
    assert spec.backend_defaults.get("make_video_default")
    policy = length_policy(frame_count_policy(spec))
    assert policy is not None
    assert form["frame_count"] == frames_for_duration(2.0, policy).frames
    assert form["prompt"].startswith("the person dances")
    assert form["interpolation"] == {"enabled": True}
    assert service.store.list_trees() == []


def _recipe(**values: Any) -> Any:
    return SimpleNamespace(
        recipe_id="r1", revision=1, name="Rain", target="continue_clip", values=values
    )


@pytest.mark.gui
def test_the_window_keeps_each_clips_own_until_a_recipe_or_helper_is_chosen(
    tk_root, tmp_path, env
) -> None:
    service, _queued = env.service("pc")
    app, controller, _service = make_app(tmp_path / "app")
    controller.rife_available = lambda: False
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    dialog = ContinueManyDialog(
        tk_root,
        env.clips,
        service=lambda: service,
        on_queued=lambda _result: None,
        runner=_inline(),
        recipes=[_recipe(motion="it rains", duration_seconds=2.0, smooth=False)],
        records=drive(tab).workflow_map,
    )
    assert dialog.plan is not None and dialog.plan.choices == ManyChoices(pick="sharpest")
    assert dialog.helper_panel is not None and not dialog.helper_panel.winfo_manager()

    dialog.recipe_var.set("Rain")
    dialog.choose_recipe()
    dialog.check()
    assert (dialog.motion_var.get(), dialog.length_var.get()) == ("it rains", "2 s")
    assert "Not used from this recipe: smooth" in dialog.recipe_note_var.get()
    assert dialog.plan.choices.seconds == 2.0 and dialog.plan.choices.helpers is None

    dialog.helpers_var.set(NO_HELPER_LORAS)
    dialog.check()
    assert dialog.plan.choices.helpers == ()
    dialog.helpers_var.set(CHOSEN_HELPERS)
    dialog.check()
    assert dialog.plan.choices.helpers, "the engine's default helpers, shown and then sent"
    dialog.destroy()
    tab.destroy()
