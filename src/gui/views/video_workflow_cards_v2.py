"""Card builders for the Video Workflow tab (VIDEO-UX, VUX-2).

Each card of the redesign (``docs/work_packages/VIDEO-UX_video_workflow_redesign.md`` section 4) is built by one
function here, so a later package edits its own card instead of the tab file: the Source rows (VUX-3), the driving
video tools (VUX-4, VUX-7), the line-up row (VUX-5), the prompt and Try variants (VUX-8), the shots, the media
column and the Evaluate view.  Every function builds into the parent it is given and attaches the same attributes to ``tab`` that the tab
always had.

:class:`CardContainer` holds the Create form's cards and shows exactly the ones ``make_modes.cards_for`` lists for the
mode and engine (section 4.3), numbered in order; a card that does not apply is removed from the grid, not disabled.
Presentation only; nothing here reads a workflow record, builds a job or calls a controller itself.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterable, Mapping, Sequence
from tkinter import ttk
from typing import Any, Final

from src.app.clip_recipe_library import library_of
from src.gui.help_text.stage_setting_help_v2 import VIDEO_WORKFLOW_SETTING_HELP
from src.gui.layout_v2 import configure_grid_columns
from src.gui.theme_v2 import style_text_widget
from src.gui.view_contracts.video_sequence_contract import SequenceSession
from src.gui.views.clip_row_recipes_v2 import ShotRecipeSupport
from src.gui.views.video_eval_panel_v2 import VideoEvalPanel
from src.gui.views.video_workflow_align_card_v2 import AlignCard
from src.gui.views.video_workflow_alignment_host import AlignmentHost
from src.gui.views.video_workflow_continue_many_v2 import open_continue_many
from src.gui.views.video_workflow_driver_card_v2 import build_driver_row, build_driver_tools
from src.gui.views.video_workflow_evaluate_view_v2 import VideoWorkflowEvaluateView
from src.gui.views.video_workflow_experiment_panel_v2 import WorkflowExperimentPanel
from src.gui.views.video_workflow_media_pane_v2 import VideoWorkflowMediaPane
from src.gui.views.video_workflow_rate_review_v2 import (
    OPEN_OPERATOR_SITE_EVENT,
    RateReviewSection,
)
from src.gui.views.video_workflow_sequence_panel_v2 import WorkflowSequencePanel
from src.gui.views.video_workflow_source_card_v2 import (
    build_continue_rows,
    build_end_image_row,
    build_source_card,
)
from src.video.clip_recipe_apply import ApplyContext
from src.video.make_modes import MakeCard

#: Every card the Create form can show, in screen order (``make_modes`` ids); the "run" card is the Run summary
#: bar under the form.
CARD_ORDER: Final[tuple[str, ...]] = (
    "source",
    "driver_video",
    "line_up",
    "shots",
    "what_happens",
    "length_size",
    "try_variants",
)
RUN_CARD: Final = "run"


class CardContainer(ttk.Frame):
    """The Create form's cards, one ``ttk.LabelFrame`` each, shown and hidden by a ``make_modes.cards_for`` list."""

    def __init__(
        self, master: tk.Misc, *, form_columns: Sequence[Mapping[str, int]], **kwargs: Any
    ) -> None:
        super().__init__(master, style="Panel.TFrame", **kwargs)
        self.columnconfigure(0, weight=1)
        self._form_columns = tuple(form_columns)
        self.cards: dict[str, ttk.LabelFrame] = {}
        self._visible: tuple[str, ...] = ()

    def add(self, card_id: str) -> ttk.LabelFrame:
        """Build the (hidden) frame of one card; its title and visibility come from :meth:`show`."""

        if card_id not in CARD_ORDER:
            raise ValueError(f"Unknown card: {card_id}")
        card = ttk.LabelFrame(self, text="", padding=8)
        configure_grid_columns(card, self._form_columns)
        card.grid(row=CARD_ORDER.index(card_id), column=0, sticky="ew", pady=(0, 8))
        card.grid_remove()
        self.cards[card_id] = card
        return card

    def show(self, cards: Iterable[MakeCard]) -> tuple[str, ...]:
        """Show the built cards among ``cards``, numbered in screen order; hide every other card."""

        wanted = {card.card_id: card for card in cards}
        shown = [card_id for card_id in CARD_ORDER if card_id in wanted and card_id in self.cards]
        for number, card_id in enumerate(shown, start=1):
            frame = self.cards[card_id]
            frame.configure(text=f"{number} {wanted[card_id].title}")
            frame.grid()
        for card_id, frame in self.cards.items():
            if card_id not in shown:
                frame.grid_remove()
        self._visible = tuple(shown)
        return self._visible

    @property
    def visible_ids(self) -> tuple[str, ...]:
        return self._visible


# ---------------------------------------------------------------- Source
# VUX-3: the Source card (badge, picture, Show crop, the switch, the image list, Continue and the end image) is built
# by ``video_workflow_source_card_v2``; its builders are re-exported here under their VUX-2 names.


# ---------------------------------------------------------------- What happens


def build_prompt_card(tab: Any, body: tk.Misc) -> None:
    """Row 0 of the What happens card: the prompt (every mode); its label follows the workflow's projection."""

    prompt_label = ttk.Label(body, text="Prompt", style="Dark.TLabel")
    tab.prompt_label = prompt_label
    prompt_label.grid(row=0, column=0, sticky="nw", padx=(0, 8), pady=(8, 6))
    tab.prompt_text = tk.Text(body, height=5, wrap="word")
    style_text_widget(tab.prompt_text, elevated=True)
    tab.prompt_text.grid(row=0, column=1, columnspan=3, sticky="nsew", pady=(8, 6))
    tab._attach_setting_help(
        "prompt",
        VIDEO_WORKFLOW_SETTING_HELP["prompt"],
        prompt_label,
        tab.prompt_text,
    )


# ---------------------------------------------------------------- Driving video
# VUX-7: the Driving video card (preview, picker, "When the driver runs out", Advanced) is built by
# ``video_workflow_driver_card_v2``; its builders are re-exported here under their VUX-2 names.


# ---------------------------------------------------------------- Line up the movement


def build_line_up_row(tab: Any, parent: tk.Misc, *, row: int) -> None:
    """The Line up the movement card (VUX-5): the inline alignment canvas over the PR-VID-MOTION-420 session.

    The card's status line is ``tab.alignment_row``; its "More alignment tools..." opens today's window."""

    tab.alignment_host = AlignmentHost(
        tab,
        controller=tab._experiment_controller,
        read_inputs=tab._read_alignment_inputs,
        media_allowed=tab._alignment_media_allowed,
        on_change=tab._on_alignment_changed,
    )
    tab.align_card = AlignCard(parent, host=tab.alignment_host)
    tab.align_card.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.alignment_row = tab.align_card.alignment_row


# ---------------------------------------------------------------- Shots


def build_shots_card(tab: Any, body: tk.Misc) -> None:
    """The Shots card ("Multi-shot" only), built after the settings because the panel reads the form as it is
    created.  Its own Queue button is gone: the one Queue calls the same submission."""

    def seconds_for(frames: int | None) -> float | None:
        policy = tab._length_policy()
        return None if policy is None or not frames else float(policy.seconds(frames))

    # PR-VID-SEQ-331A: an ordered list of shots becomes one multi-segment job.
    tab.sequence_panel = WorkflowSequencePanel(
        body,
        session=SequenceSession(get_controller=tab._experiment_controller),
        read_form=lambda: (
            tab.source_image_var.get().strip(),
            tab.get_video_workflow_state(for_submission=True),
        ),
        frame_counts=lambda: dict(tab._frame_count_labels),
        block_reason=tab._queue_block_reason,
        on_queued=tab._on_sequence_queued,
        restore_form=tab._restore_form_for_storyboard,
        show_queue_button=False,
        # RECIPES-3 RC-3: each shot has Recipes and Save shot... (fills that shot only; the form is untouched).
        recipe_support=ShotRecipeSupport(
            library_provider=lambda: library_of(tab.app_controller),
            content_mode=tab._content_mode,
            engine_id=lambda: tab.workflow_var.get().strip(),
            context=lambda: ApplyContext(records=tab._workflow_map),
            seconds_for=seconds_for,
            on_manage=tab._manage_recipes,
        ),
    )
    tab.sequence_panel.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 6))
    tab.sequence_panel.grid_remove()
    tab.sequence_panel.refresh_lengths()


# ---------------------------------------------------------------- Try variants


def build_variants_card(tab: Any, body: tk.Misc) -> None:
    """The Try variants card (VUX-8, decision D1): today's one-control comparison, moved from Evaluate to Create.
    The one Queue and Preview plan of the Run summary act on it, so it has no buttons of its own for them."""

    tab.experiment_panel = WorkflowExperimentPanel(
        body,
        session=tab._experiment_session,
        read_form=lambda: (
            tab.source_image_var.get().strip(),
            tab.get_video_workflow_state(for_submission=True),
        ),
        on_queued=tab._on_experiment_queued,
        on_review=tab._on_open_experiment_review,
        on_change=tab._refresh_queue_gate,
        show_actions=False,
        read_helpers=lambda: getattr(tab, "helper_loras_panel", None),
    )
    tab.experiment_panel.grid(row=0, column=0, columnspan=4, sticky="ew")


# ---------------------------------------------------------------- media column and Evaluate


def build_media_column(tab: Any, right: ttk.Frame) -> None:
    """The right pane: Show media, readiness details (when relevant) and Recent outputs (the source picture is
    the Source card's)."""

    tab._media_pane = VideoWorkflowMediaPane(
        right,
        show_media_var=tab.show_media_var,
        readiness_kwargs={
            "session": tab._motion_readiness_session,
            "read_inputs": tab._read_motion_readiness_inputs,
            "media_allowed": tab._readiness_media_allowed,
            "on_render": tab._on_readiness_rendered,
        },
        recent_kwargs={
            "list_outputs": tab._list_recent_outputs,
            "send_to_movie": tab._send_output_to_movie,
            "add_to_library": tab._add_output_to_library,
            "on_library_changed": tab._refresh_motion_library,
            "continue_in_storyboard": tab._continue_output_in_storyboard,
            "continue_clip": lambda output: tab.open_continue(output.job_id),
            "continue_clips": lambda job_ids: open_continue_many(tab, job_ids),
            "rerun_with_tweaks": lambda output: tab.open_rerun(output.job_id),
        },
    )
    tab.show_media_check = tab._media_pane.check
    tab.motion_readiness_panel = tab._media_pane.readiness_panel
    tab.recent_outputs_panel = tab._media_pane.recent_panel


def build_evaluate_view(tab: Any, view: VideoWorkflowEvaluateView) -> None:
    """The Evaluate view: the eval kit and Rate & review (VID-UX-384)."""

    # Kept as an attribute for the VID-UX-360 contract; it is the Evaluate container now.
    tab.compare_section = view
    tab.eval_panel = VideoEvalPanel(
        view.eval_host,
        get_controller=tab._experiment_controller,
        output_dir=lambda: str(getattr(tab.app_controller, "output_dir", "") or "output"),
        eval_plans_dir=tab._configured_eval_plans_dir,
        show_prompts=lambda: (
            str(getattr(tab.app_state, "content_visibility_mode", "nsfw") or "nsfw") != "sfw"
        ),
        on_queued=tab._on_batch_queued_refresh_only,
        on_run_changed=lambda run: tab.rate_review.set_run(run),
    )
    tab.eval_panel.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    tab.rate_review = RateReviewSection(
        view.rate_host,
        open_report=tab.eval_panel.open_selected_report,
        open_motion_review=tab.eval_panel.open_selected_motion_review,
        open_site=lambda: tab.winfo_toplevel().event_generate(
            OPEN_OPERATOR_SITE_EVENT, when="tail"
        ),
    )
    tab.rate_review.grid(row=0, column=0, sticky="ew")


__all__ = [
    "CARD_ORDER",
    "RUN_CARD",
    "CardContainer",
    "build_continue_rows",
    "build_driver_row",
    "build_driver_tools",
    "build_end_image_row",
    "build_evaluate_view",
    "build_line_up_row",
    "build_media_column",
    "build_prompt_card",
    "build_shots_card",
    "build_source_card",
    "build_variants_card",
]
