"""The clip recipe bar of the Video Workflow tab and the adapter that lets it fill and read the form (RECIPES-3 RC-2).

:class:`ClipRecipeBar` is one widget used in every mode of the tab: **Recipes** (this form's recipes first, then the
other clip recipes, then **Manage recipes...**), **Save as recipe...** and a line saying what was filled from. It holds
no rule: the form gives it a :class:`VideoRecipeHost` and every decision (what applies, what is skipped and why, what
a recipe can keep of the form) is the pure planner in ``src/video/clip_recipe_apply.py``. Recipes are read and written
only through ``src.app.clip_recipe_library`` (the one write path), always on a worker; results return on the Tk thread.

Applying fills the form and nothing else: it never queues, never records consent (the licence and experimental
confirmations stay at Queue) and the values are copies, never links. A recipe edited elsewhere afterwards changes the
line to *Apply again*; it never rewrites what is on screen.

:class:`VideoRecipeHost` is the tab adapter. It reads the tab as the planner's facts and writes a plan through the
tab's own fields and pins, so the form behaves as if the operator had made the same choices (an applied field is pinned
and suggestions leave it alone). The recipe a form applied is remembered as provenance only (``video_workflow.recipe``).
"""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Protocol

from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts import recipe_library_contract as contract
from src.gui.view_contracts.background_work import pooled_spawn
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner, WorkOutcome
from src.gui.views.video_workflow_layout_v2 import VIEW_CREATE
from src.video.clip_recipe_apply import (
    RECIPE_FIELD,
    TARGET_LABELS,
    ApplyContext,
    ApplyPlan,
    FormFacts,
    SaveFacts,
    Skipped,
    Write,
    edited_keys,
    plan,
    recipe_record,
    save_target,
    values_to_save,
)
from src.video.ltx25_loras import (
    LTX_LORA_RECIPE_KEYS,
    LTX_LORA_RECIPE_NAME,
    remember_ltx_lora,
)
from src.video.motion_presets import CONTROL_FIELD_PREFIX
from src.video.motion_prompt_ideas import recipe_name
from src.video.workflow_tasks import (
    FIELD_ENGINE,
    FIELD_LENGTH,
    FIELD_NEGATIVE,
    FIELD_SMOOTH,
    TASK_ANIMATE,
    TASK_BATCH,
    TASK_BETWEEN,
    TASK_CONTINUE,
    TASK_FOLLOW_CLIP,
)

logger = logging.getLogger(__name__)

PICKER_TEXT = "Recipes ▾"
MANAGE_TEXT = "Manage recipes..."
SAVE_TEXT = "Save as recipe..."
NOTHING_TO_SAVE = (
    "Nothing to save: the form holds nothing a recipe keeps. Fill in some settings first."
)
NO_LIBRARY = "Recipes are not available: this app has no profile store."
NAME_RULE = "A name is 1 to 60 characters, without / or \\."
HIDDEN = "Hidden in SFW mode."

#: The tab's modes in the order the bar's heading names them ("Recipes for ...").
_FORM_TARGET = {
    "make_video": "Make a clip",
    "rerun_clip": "Again with changes",
    "continue_clip": "Continue clip",
}


def _default_ask_name(default: str, parent: tk.Misc) -> str | None:
    return simpledialog.askstring(
        "Save as recipe", "Name this recipe:", initialvalue=default, parent=parent
    )


def _default_ask_clash(name: str, parent: tk.Misc) -> str | None:
    answer = messagebox.askyesnocancel(
        "Name already used",
        f"There is already a recipe called “{name}” for this form.\n\n"
        "Yes: update that one (its next revision).\nNo: choose another name.",
        parent=parent,
    )
    if answer is None:
        return None
    return "update" if answer else "rename"


def clean_name(text: str | None) -> str:
    """The recipe name a person typed, or ``""`` when it cannot be one (the Recipes tab's own rule)."""

    name = " ".join((text or "").split())
    return "" if not name or len(name) > 60 or "/" in name or "\\" in name else name


def engine_ids(form: Mapping[str, Any] | None) -> tuple[str, ...]:
    """The engines the Make a clip recipe form offers (``recipe_forms.clip_form("make_video")``)."""

    for setting in (form or {}).get("settings", ()):
        if setting.get("key") == "workflow_id":
            return tuple(
                item if isinstance(item, str) else str(item.get("id"))
                for item in setting.get("choices") or ()
            )
    return ()


class RecipeHost(Protocol):
    """What :class:`ClipRecipeBar` needs of the form it serves (the tab's host and the row hosts of RC-3 both are one)."""

    def target(self) -> str: ...

    def forget(self) -> None: ...

    def is_visible(self, recipe: Any) -> bool: ...

    def plan_for(self, recipe: Any) -> ApplyPlan: ...

    def apply(self, applying: ApplyPlan) -> ApplyPlan: ...

    def save_facts(self) -> SaveFacts: ...

    def default_name(self) -> str: ...

    def show_form_for(self, recipe: Any) -> str: ...


def recipe_visible(content_mode: str, recipe: Any) -> bool:
    """SFW mode hides a recipe the resolver does not classify as safe, as other prompt surfaces do."""

    from src.controller.content_visibility_resolver import ContentVisibilityResolver

    resolver = ContentVisibilityResolver(content_mode)
    return bool(
        resolver.is_visible({"name": recipe.name, "prompt": contract.words_of(recipe.values)})
    )


def write_plan(host: Any, applying: ApplyPlan) -> ApplyPlan:
    """Make each write of ``applying`` through ``host._write_<key>`` (the planner's order). A write the form could not
    make moves to the skipped list with its reason, so the plan returned is what was applied."""

    kept: list[Write] = []
    skipped = list(applying.skipped)
    for write in applying.sets:
        try:
            problem = getattr(host, f"_write_{write.key}")(write)
        except (tk.TclError, ValueError, TypeError):
            logger.debug("a recipe write could not be made: %s", write.key, exc_info=True)
            problem = "the form could not take it"
        if problem:
            skipped.append(Skipped(write.label, write.value, problem))
        else:
            kept.append(write)
    return replace(applying, sets=tuple(kept), skipped=tuple(skipped))


# -- the tab adapter ------------------------------------------------------------------------------------------------


@dataclass
class _Applied:
    recipe_id: str
    revision: int
    name: str
    mode: str
    #: The form's value of each applied key right after the apply, to tell what was edited afterwards.
    baseline: dict[str, Any]


class VideoRecipeHost:
    """Reads the Video Workflow tab as recipe facts and writes an apply plan into it (see the module docstring)."""

    def __init__(self, tab: Any) -> None:
        self._tab = tab
        self._applied: _Applied | None = None

    # -- what the form is ----------------------------------------------------------------------------------------

    def rerunning(self) -> bool:
        """The form is a Re-run with tweaks of a job, and still starts from that job's picture."""

        tab = self._tab
        opening = tab._rerun
        return opening is not None and tab.source_image_var.get().strip() == str(
            opening.form.get("source_image_path") or ""
        )

    def target(self) -> str:
        """The recipe form this form saves as and lists first: Continue, Again with changes or Make a clip."""

        return save_target(self._tab.current_task(), self.rerunning())

    def facts(self) -> FormFacts:
        tab = self._tab
        opening = tab._rerun if self.rerunning() else None
        seed = getattr(getattr(opening, "snapshot", None), "seed", None)
        return FormFacts(
            mode=tab.current_task(),
            engine_id=tab.workflow_var.get().strip(),
            preset_id=tab._preset_id,
            show_experimental=bool(tab.show_experimental_var.get()),
            rerun=opening is not None,
            parent_seed=seed if isinstance(seed, int) and not isinstance(seed, bool) else None,
            smooth_method=tab.finish_panel.smooth_method(),
            smooth_factor=tab.finish_panel.smooth_factor(),
        )

    def context(self) -> ApplyContext:
        return ApplyContext(records=self._tab._workflow_map)

    def plan_for(self, recipe: Any) -> ApplyPlan:
        return plan(recipe, self.facts(), self.context())

    def is_visible(self, recipe: Any) -> bool:
        """SFW mode hides a recipe the resolver does not classify as safe, as other prompt surfaces do."""

        return recipe_visible(self._tab._content_mode(), recipe)

    # -- writing a plan ------------------------------------------------------------------------------------------

    def apply(self, applying: ApplyPlan) -> ApplyPlan:
        """Write the plan into the form, in the planner's order. Returns the plan as it was applied: a write the form
        could not make is moved to the skipped list with its reason."""

        tab = self._tab
        done = write_plan(self, applying)
        tab._invalidate_experiment_preview()
        tab._refresh_advanced_status()
        tab._refresh_suggested_line()
        tab._refresh_queue_gate()
        self._applied = _Applied(
            done.recipe_id,
            done.revision,
            done.name,
            tab.current_task(),
            self._baseline(done),
        )
        return done

    def _write_show_experimental(self, write: Write) -> str:
        self._tab.show_experimental_var.set(True)
        return ""

    def _write_engine(self, write: Write) -> str:
        tab = self._tab
        tab.workflow_var.set(str(write.value))
        if tab.workflow_var.get().strip() != write.value:
            return "the form did not take that engine"
        return ""

    def _write_preset(self, write: Write) -> str:
        self._tab.motion_intent_panel.choose_preset(write.shown)
        return ""

    def _write_length(self, write: Write) -> str:
        tab = self._tab
        seconds = float(write.detail.get("seconds") or 0)
        if tab.current_task() == TASK_FOLLOW_CLIP:
            tab._on_duration_entered(f"{seconds:g}")  # the driving video decides how much fits
            return ""
        if write.value not in tab._frame_count_labels.values():
            return "this engine does not offer that length"
        tab._requested_seconds = (seconds, int(write.value))
        tab._select_frame_count(write.value)
        tab._pins.pin(FIELD_LENGTH)
        return ""

    def _write_motion(self, write: Write) -> str:
        self._tab.motion_intent_panel.phrase_var.set(
            str(write.value)
        )  # the tab pins the Motion words
        return ""

    def _write_prompt(self, write: Write) -> str:
        self._tab._set_text_value(self._tab.prompt_text, str(write.value))
        return ""

    def _write_negative(self, write: Write) -> str:
        tab = self._tab
        tab._set_text_value(tab.negative_prompt_text, str(write.value))
        tab._pins.pin(FIELD_NEGATIVE)  # a suggestion pass would otherwise empty it again
        return ""

    def _write_seed(self, write: Write) -> str:
        self._tab.seed_var.set(str(write.value))
        return ""

    def _write_smooth(self, write: Write) -> str:
        self._tab.smooth_var.set(bool(write.value))
        return ""

    def _write_smooth_method(self, write: Write) -> str:
        self._tab.finish_panel.smooth_method_var.set(str(write.shown))
        return ""

    def _write_smooth_factor(self, write: Write) -> str:
        self._tab.finish_panel.smooth_factor_var.set(str(write.shown))
        return ""

    def _write_upscale(self, write: Write) -> str:
        self._tab.finish_panel.choose_upscale(str(write.value))
        return ""

    def _write_deflicker(self, write: Write) -> str:
        self._tab.finish_panel.deflicker_var.set(bool(write.value))
        return ""

    def _write_deflicker_direction(self, write: Write) -> str:
        self._tab.finish_panel.choose_direction(str(write.value))
        return ""

    def _write_knob(self, write: Write) -> str:
        self._tab.finish_panel.knob_vars[str(write.detail["key"])].set(str(write.shown))
        return ""

    def _write_helpers(self, write: Write) -> str:
        self._tab.helper_loras_panel.restore(list(write.value))
        return ""

    def _write_ltx_loras(self, write: Write) -> str:
        self._tab.ltx_lora_panel.restore(list(write.value))
        return ""

    def _write_frame(self, write: Write) -> str:
        return str(self._tab.continue_panel.choose_pick(str(write.value)))

    # -- reading the form ----------------------------------------------------------------------------------------

    def _seconds_chosen(self) -> float | None:
        """The length when the operator chose it (a length the engine suggested is not saved)."""

        tab = self._tab
        if tab.current_task() == TASK_FOLLOW_CLIP:
            driver = tab._driver_host
            asked = None if driver is None else driver.requested_seconds
            return None if asked is None else float(asked)
        policy, frames = tab._length_policy(), tab._current_frames()
        if FIELD_LENGTH not in tab._pins.pinned or policy is None or frames is None:
            return None
        return float(policy.seconds(frames))

    def _unsaved(self, task: str) -> list[str]:
        """What the form holds that no recipe key keeps, by name."""

        tab = self._tab
        names: list[str] = []
        finishing = tab.finish_panel.value() or {}
        if finishing.get("loop_mode"):
            names.append("Loop")
        if finishing.get("trim_start_seconds") or finishing.get("trim_end_seconds"):
            names.append("Trim")
        if task == TASK_FOLLOW_CLIP:
            if tab.pose_video_var.get().strip():
                names.append("Driving video and its alignment")
            if any(
                field.startswith(CONTROL_FIELD_PREFIX) and field != tab._motion_words_field()
                for field in tab._pins.pinned
            ):
                names.append("Engine strengths")
        if task == TASK_BETWEEN and tab.end_anchor_var.get().strip():
            names.append("End image")
        return names

    def save_facts(self) -> SaveFacts:
        """What the form holds, in the planner's terms (read on the Tk thread)."""

        tab = self._tab
        task = tab.current_task()
        meta = tab._workflow_map.get(tab.workflow_var.get().strip(), {})
        visible = meta.get("form_visibility")
        reads_negative = bool(visible.get("negative_prompt", True)) if visible else True
        return SaveFacts(
            mode=task,
            rerun=self.rerunning(),
            # Only an engine the operator chose is kept: a recipe made on the default should follow the default.
            engine_id=tab.workflow_var.get().strip() if FIELD_ENGINE in tab._pins.pinned else "",
            length_seconds=self._seconds_chosen(),
            preset_id=tab._preset_id,
            motion=tab.motion_intent_panel.phrase_var.get(),
            prompt=tab.prompt_text.get("1.0", "end"),
            negative=tab.negative_prompt_text.get("1.0", "end") if reads_negative else "",
            seed=tab.seed_var.get(),
            # Like the engine and length: kept only when the operator chose it.
            smooth=bool(tab.smooth_var.get()) if FIELD_SMOOTH in tab._pins.pinned else None,
            smooth_method=tab.finish_panel.smooth_method(),
            smooth_factor=tab.finish_panel.smooth_factor(),
            upscale=tab.finish_panel.upscale_choice(),
            deflicker=tab.finish_panel.deflicker_selected(),
            finishing_knobs=tab.finish_panel.finishing_knobs(),
            helpers=tuple(tab.helper_loras_panel.value() or ()),
            helpers_offered=bool(tab.helper_loras_panel.projection),
            ltx_loras=tuple(tab.ltx_lora_panel.value() or ()),
            frame=tab.continue_panel.pick() if task == TASK_CONTINUE else "",
            unsaved=tuple(self._unsaved(task)),
        )

    def default_name(self) -> str:
        facts = self.save_facts()
        words = " ".join((facts.motion or facts.prompt).split())
        return recipe_name(words) if words else ""

    def snapshot_values(self) -> dict[str, Any]:
        """The recipe values the form stands for now (engine included), to compare with what an apply wrote."""

        facts = self.save_facts()
        return values_to_save(replace(facts, engine_choices=(facts.engine_id,))).values

    def _baseline(self, applied: ApplyPlan) -> dict[str, Any]:
        found = self.snapshot_values()
        keys = set(applied.recipe_keys)
        if keys & {"more_motion", "less_motion"}:
            keys.add("preset")
        return {
            key: value
            for key, value in found.items()
            if key in keys
            or (key.startswith("helper_") and "helpers" in keys)
            or (key in LTX_LORA_RECIPE_KEYS and LTX_LORA_RECIPE_NAME in keys)
        }

    # -- provenance ----------------------------------------------------------------------------------------------

    def submission_fields(self) -> dict[str, Any]:
        """``{"recipe": {id, revision, edited}}`` while the form is the one a recipe was applied to; provenance only."""

        applied = self._applied
        if applied is None or applied.mode != self._tab.current_task():
            return {}
        edited = edited_keys(applied.baseline, self.snapshot_values())
        return {RECIPE_FIELD: recipe_record(applied.recipe_id, applied.revision, edited)}

    def applied_id(self) -> str:
        return "" if self._applied is None else self._applied.recipe_id

    def forget(self) -> None:
        self._applied = None

    # -- Use in Video --------------------------------------------------------------------------------------------

    def show_form_for(self, recipe: Any) -> str:
        """Show the Create form a recipe is used in. ``""`` when it is shown, else why not."""

        tab = self._tab
        tab.select_view(VIEW_CREATE)
        mode = self.mode_for(recipe.target)
        if mode != tab.current_task() and not tab.select_task(mode):
            return "this PC has no engine for that form right now"
        return ""

    def mode_for(self, target: str) -> str:
        """The mode a recipe made for ``target`` is used in: the form it was saved for, else the one shown."""

        tab = self._tab
        task = str(tab.current_task())
        if target == "continue_clip":
            return TASK_CONTINUE
        if target == "rerun_clip" and self.rerunning():
            return task
        if task in (TASK_ANIMATE, TASK_BATCH) and (target == "make_video" or not self.rerunning()):
            return task
        return TASK_ANIMATE if target in ("make_video", "rerun_clip") else task


def _read_for_form(library: Any, recipe_id: str) -> Any:
    """The recipe, its LoRA file already looked up (on the worker) so filling the form need not scan the folder."""

    recipe = library.load(recipe_id)
    name = "" if recipe is None else str(recipe.values.get(LTX_LORA_RECIPE_NAME) or "")
    if name not in ("", "none"):
        remember_ltx_lora(name)
    return recipe


# -- the bar --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Item:
    kind: str  # header | recipe | hidden | manage | empty
    text: str
    recipe_id: str = ""


@dataclass(frozen=True)
class _Outcome:
    ok: bool
    value: Any = None


class ClipRecipeBar(ttk.Frame):
    """Recipes, Save as recipe... and what was filled from, for one form (see the module docstring)."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        host: RecipeHost,
        library_provider: Callable[[], Any],
        on_manage: Callable[[str], None] = lambda _recipe_id: None,
        runner: BackgroundWorkRunner | None = None,
        dispatch: Callable[[Callable[[], None]], None] | None = None,
        ask_name: Callable[[str, tk.Misc], str | None] = _default_ask_name,
        ask_clash: Callable[[str, tk.Misc], str | None] = _default_ask_clash,
        compact: bool = False,
        save_text: str = SAVE_TEXT,
        **kwargs: Any,
    ) -> None:
        # RC-3: ``compact`` is the same bar for one Storyboard row or Multi-shot shot (a narrower picker and line).
        super().__init__(master, style="Panel.TFrame", **kwargs)
        self._host = host
        self._provider = library_provider
        self._on_manage = on_manage
        self._runner = runner
        self._dispatch_fn = dispatch
        self._ask_name = ask_name
        self._ask_clash = ask_clash
        self._lib: Any = None
        self._closed = False
        self._entries: list[Any] = []
        self._token = -1
        self._reading = False
        self._read_again = False
        self._saving = False
        self._items: list[_Item] = []
        self._applied: tuple[str, int, str] | None = None
        self.columnconfigure(3, weight=1)
        # A readonly list, not a tk.Menu: Tk allows a bounded number of menus per interpreter.
        self.pick_var = tk.StringVar(master=self, value=PICKER_TEXT)
        self.picker = ttk.Combobox(
            self,
            textvariable=self.pick_var,
            state="readonly",
            width=16 if compact else 22,
            values=[PICKER_TEXT],
            postcommand=self._fill_menu,
        )
        self.picker.grid(row=0, column=0, padx=(0, 6))
        self.picker.bind("<<ComboboxSelected>>", self._on_picked, add="+")
        self.save_button = ttk.Button(self, text=save_text, command=self.save_as_recipe)
        self.save_button.grid(row=0, column=1, padx=(0, 6))
        self.details_button = ttk.Button(self, text="Details", command=self.toggle_details)
        self.details_button.grid(row=0, column=2, padx=(0, 6))
        self.details_button.grid_remove()
        self.line_var = tk.StringVar(master=self, value="")
        self.line_label = ttk.Label(
            self,
            textvariable=self.line_var,
            style="Muted.TLabel",
            justify="left",
            wraplength=420 if compact else 640,
        )
        self.line_label.grid(row=0, column=3, sticky="ew")
        self.details_var = tk.StringVar(master=self, value="")
        self.details_label = ttk.Label(
            self,
            textvariable=self.details_var,
            style="Muted.TLabel",
            justify="left",
            wraplength=520 if compact else 760,
        )
        self.details_label.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        self.details_label.grid_remove()
        self.notice_var = tk.StringVar(master=self, value="")
        self.notice_label = ttk.Label(
            self,
            textvariable=self.notice_var,
            style="Dark.TLabel",
            justify="left",
            wraplength=420 if compact else 640,
        )
        self.notice_label.grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.notice_label.grid_remove()
        self.again_button = ttk.Button(self, text="Apply again", command=self.apply_again)
        self.again_button.grid(row=2, column=3, sticky="w", pady=(4, 0))
        self.again_button.grid_remove()
        self.bind("<Map>", self._on_map, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

    # -- plumbing ------------------------------------------------------------------------------------------------

    def _library(self) -> Any:
        if self._lib is None:
            try:
                self._lib = self._provider()
            except Exception:  # noqa: BLE001 - a store that cannot be opened is "not available"
                logger.debug("recipe library unavailable", exc_info=True)
                self._lib = None
            if self._lib is not None:
                self._lib.add_listener(self._on_library_change)
        return self._lib

    def _dispatch(self, fn: Callable[[], None]) -> None:
        if self._dispatch_fn is not None:
            self._dispatch_fn(fn)
            return
        try:
            tk_dispatcher_for(self).invoke(fn)
        except Exception:  # noqa: BLE001 - the window is closing; there is nobody to tell
            logger.debug("recipe bar could not reach the Tk thread", exc_info=True)

    def _deliver(self, finish: Callable[[], None]) -> None:
        if self._closed:
            return
        try:
            if self.winfo_exists():
                finish()
        except tk.TclError:
            pass

    def _work_runner(self) -> BackgroundWorkRunner:
        if self._runner is None:
            self._runner = BackgroundWorkRunner(
                spawn=pooled_spawn("Read or write clip recipes without blocking Tk"),
                dispatch=lambda fn: self._dispatch(lambda: self._deliver(fn)),
            )
        return self._runner

    def _call(self, name: str, work: Callable[[], Any], done: Callable[[_Outcome], None]) -> None:
        def job() -> WorkOutcome:
            try:
                return WorkOutcome(value=_Outcome(True, work()))
            except Exception as error:  # noqa: BLE001 - every refusal is shown, none escapes the worker
                return WorkOutcome(value=_Outcome(False, error))

        def finish(outcome: WorkOutcome) -> None:
            done(outcome.value if outcome.value is not None else _Outcome(False, outcome.error))

        self._work_runner().start(name, job, finish)

    def _on_library_change(self) -> None:
        """Any write of the profile directory, on the writer's thread: hop to Tk and reread."""

        try:
            self._dispatch(self._changed_elsewhere)
        except Exception:  # noqa: BLE001 - the window is gone; there is nothing to refresh
            logger.debug("recipe bar could not be told of a change", exc_info=True)

    def _changed_elsewhere(self) -> None:
        if self._closed:
            return
        try:
            if self.winfo_exists():
                self.reload()
        except tk.TclError:
            pass

    def _on_map(self, event: Any) -> None:
        if event.widget is self:
            self.reload()

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._closed = True
            if self._lib is not None:
                try:
                    self._lib.remove_listener(self._on_library_change)
                except Exception:  # noqa: BLE001 - closing: a listener already gone is fine
                    logger.debug("recipe bar listener was already removed", exc_info=True)

    def say(self, text: str) -> None:
        """The bar's line (what was filled, saved or went wrong)."""

        self.line_var.set(text)

    def forget(self) -> None:
        """The form was restored wholesale (a saved form, a re-run, a continuation): nothing is filled from a recipe."""

        self._host.forget()
        self._applied = None
        self.line_var.set("")
        self.details_var.set("")
        self.details_label.grid_remove()
        self.details_button.grid_remove()
        self._clear_notice()

    # -- reading -------------------------------------------------------------------------------------------------

    def reload(self) -> None:
        """Reread the recipes on a worker; newest wins, one read at a time."""

        library = self._library()
        if library is None:
            return
        if self._reading:
            self._read_again = True
            return
        self._reading = True
        self._call(
            "ClipRecipeBarRead", lambda: (library.snapshot(), library.token), self._read_done
        )

    def _read_done(self, result: _Outcome) -> None:
        self._reading = False
        if self._read_again:
            self._read_again = False
            self.reload()
            return
        if not result.ok:
            logger.debug("recipe bar could not read the recipes: %s", result.value)
            return
        snapshot, token = result.value
        self._entries = list(snapshot.entries)
        self._token = token
        self._check_applied()

    def _check_applied(self) -> None:
        """The recipe this form was filled from changed or went away (design 6.4): say so, never rewrite the form."""

        if self._applied is None:
            return
        recipe_id, revision, name = self._applied
        latest = next((item for item in self._entries if item.recipe_id == recipe_id), None)
        if latest is None:
            self._notice(
                f"“{name}” was deleted. The form keeps the values it was filled with.", False
            )
        elif latest.revision > revision:
            surface = str(latest.provenance.get("surface") or "")
            self._notice(
                f"“{name}” was changed on {contract.surface_word(surface)}. "
                "The form keeps the values it was filled with.",
                True,
            )
        else:
            self._clear_notice()

    def _notice(self, text: str, again: bool) -> None:
        self.notice_var.set(text)
        self.notice_label.grid()
        if again:
            self.again_button.grid()
        else:
            self.again_button.grid_remove()

    def _clear_notice(self) -> None:
        self.notice_var.set("")
        self.notice_label.grid_remove()
        self.again_button.grid_remove()

    # -- the picker ----------------------------------------------------------------------------------------------

    def menu_items(self) -> list[_Item]:
        """This form's recipes, then the other clip recipes, then Manage recipes... (read from the last reading)."""

        target = self._host.target()
        mine = [item for item in self._entries if item.target == target]
        others = [item for item in self._entries if item.target != target]
        items: list[_Item] = []

        def recipe_item(recipe: Any) -> _Item:
            if not self._host.is_visible(recipe):
                return _Item("hidden", contract.HIDDEN_LABEL, recipe.recipe_id)
            return _Item("recipe", recipe.name, recipe.recipe_id)

        if mine:
            items.append(_Item("header", f"-- {_FORM_TARGET[target]} recipes --"))
            items.extend(recipe_item(item) for item in mine)
        if others:
            items.append(_Item("header", "-- Other clip recipes --"))
            items.extend(recipe_item(item) for item in others)
        if not items:
            items.append(_Item("empty", "No recipes yet"))
        items.append(_Item("manage", MANAGE_TEXT))
        return items

    def _fill_menu(self) -> None:
        """Called as the list opens: it is filled from the latest reading, and a newer one is asked for."""

        self._items = self.menu_items()
        self.picker.configure(values=[item.text for item in self._items])
        library = self._library()
        if library is not None and library.token != self._token:
            self.reload()

    def _on_picked(self, _event: Any = None) -> None:
        index = self.picker.current()
        self.pick_var.set(PICKER_TEXT)
        if 0 <= index < len(self._items):
            self.choose(self._items[index])

    def choose(self, item: _Item) -> None:
        if item.kind == "recipe":
            self.apply_by_id(item.recipe_id)
        elif item.kind == "hidden":
            self.say(HIDDEN)
        elif item.kind == "manage":
            self.manage()

    def choose_recipe(self, recipe_id: str) -> None:
        """Pick a recipe as the list would (the hook tests and Use in Video go through)."""

        self.apply_by_id(recipe_id)

    def manage(self) -> None:
        """Manage recipes...: opens the Recipes tab on the recipe this form was filled from, if any."""

        self._on_manage(self._applied[0] if self._applied else "")

    # -- applying ------------------------------------------------------------------------------------------------

    def use(self, recipe_id: str) -> None:
        """Use in Video: show the form the recipe was made for, then fill it (nothing is queued)."""

        self.apply_by_id(recipe_id, show_form=True)

    def apply_by_id(self, recipe_id: str, *, show_form: bool = False) -> None:
        """Read the newest revision of ``recipe_id`` on a worker, then fill the form from it (nothing is queued)."""

        library = self._library()
        if library is None:
            self.say(NO_LIBRARY)
            return
        self._call(
            "ClipRecipeBarLoad",
            lambda: _read_for_form(library, recipe_id),
            lambda result: self._loaded(recipe_id, result, show_form),
        )

    def _loaded(self, recipe_id: str, result: _Outcome, show_form: bool = False) -> None:
        if not result.ok:
            self.say(f"Could not read the recipe: {result.value}")
            return
        if result.value is None:
            self.say("That recipe was deleted.")
            self.reload()
            return
        if show_form:
            problem = self._host.show_form_for(result.value)
            if problem:
                self.say(f"Not applied: {problem}.")
                return
        self.apply_recipe(result.value)

    def apply_recipe(self, recipe: Any) -> ApplyPlan:
        """Fill the form from ``recipe`` now (Tk thread) and say what was filled and what was not."""

        if not self._host.is_visible(recipe):
            self.say(HIDDEN)
            return ApplyPlan(recipe.recipe_id, recipe.revision, HIDDEN, recipe.target, (), ())
        done = self._host.apply(self._host.plan_for(recipe))
        self._applied = (recipe.recipe_id, recipe.revision, recipe.name)
        self._clear_notice()
        self.say(done.summary())
        self.details_var.set("\n".join(done.details()))
        self.details_button.grid()
        return done

    def apply_again(self) -> None:
        if self._applied is not None:
            self.apply_by_id(self._applied[0])

    def toggle_details(self) -> None:
        if self.details_label.winfo_manager():
            self.details_label.grid_remove()
        else:
            self.details_label.grid()

    def details_shown(self) -> bool:
        return bool(self.details_label.winfo_manager())

    # -- Save as recipe ------------------------------------------------------------------------------------------

    def save_as_recipe(self) -> None:
        """Ask for a name, then save what the form holds as a recipe for this form (a name already used asks first)."""

        if self._saving:
            return
        library = self._library()
        if library is None:
            self.say(NO_LIBRARY)
            return
        facts = self._host.save_facts()
        probe = values_to_save(replace(facts, engine_choices=(facts.engine_id,)))
        if not probe.values:
            self.say(NOTHING_TO_SAVE)
            return
        name = clean_name(self._ask_name(self._host.default_name(), self))
        if not name:
            if name == "":
                self.say("Not saved: no name was given. " + NAME_RULE)
            return
        self._begin_save(library, facts, name)

    def _begin_save(self, library: Any, facts: SaveFacts, name: str) -> None:
        self._saving = True

        def work() -> Any:
            forms = library.forms()
            found = values_to_save(
                replace(facts, engine_choices=engine_ids(forms.get("make_video")))
            )
            clash = next(
                (
                    item
                    for item in library.snapshot().entries
                    if item.target == found.target and contract.same_name(item.name, name)
                ),
                None,
            )
            version = int((forms.get(found.target) or {}).get("settings_version") or 1)
            return found, clash, version

        self._call(
            "ClipRecipeBarPrepare",
            work,
            lambda result: self._prepared(library, facts, name, result),
        )

    def _prepared(self, library: Any, facts: SaveFacts, name: str, result: _Outcome) -> None:
        if not result.ok:
            self._saving = False
            self.say(f"Not saved: {result.value}")
            return
        found, clash, version = result.value
        if clash is not None:
            answer = self._ask_clash(name, self)
            if answer != "update":
                self._saving = False
                if answer == "rename":
                    self.save_as_recipe()
                return

        def work() -> Any:
            previous = dict(clash.values) if clash is not None else None
            checked = library.check(found.target, found.values, previous)
            saved = library.save(
                name,
                found.target,
                checked.values,
                expected_revision=clash.revision if clash is not None else None,
                recipe_id=clash.recipe_id if clash is not None else None,
                surface="desktop",
                settings_version=version,
            )
            return saved, checked

        self._call("ClipRecipeBarSave", work, lambda outcome: self._saved(found, outcome))

    def _saved(self, found: Any, result: _Outcome) -> None:
        self._saving = False
        if not result.ok:
            self.say(self._refusal(result.value))
            return
        saved, checked = result.value
        notes = [f"Saved “{saved.name}” for {TARGET_LABELS.get(saved.target, saved.target)}."]
        if checked.clamped:
            notes.append("Moved to a bound or cut: " + ", ".join(sorted(checked.clamped)) + ".")
        notes.extend(checked.warnings)
        if found.not_saved:
            notes.append(found.not_saved_text())
        self.say(" ".join(notes))
        self.reload()

    @staticmethod
    def _refusal(error: Any) -> str:
        from src.app.clip_recipe_library import RecipeChanged, RecipeGone, RecipeInvalid

        if isinstance(error, RecipeChanged):
            return (
                "Not saved: that recipe was changed meanwhile. Save again to update the newer one."
            )
        if isinstance(error, RecipeGone):
            return "Not saved: that recipe was deleted meanwhile."
        if isinstance(error, RecipeInvalid):
            return f"Not saved. {str(error) or getattr(error, 'code', '') or 'The values cannot be saved.'}"
        return f"Not saved: {error}"


__all__ = [
    "MANAGE_TEXT",
    "PICKER_TEXT",
    "SAVE_TEXT",
    "ClipRecipeBar",
    "RecipeHost",
    "VideoRecipeHost",
    "clean_name",
    "engine_ids",
    "recipe_visible",
    "write_plan",
]
