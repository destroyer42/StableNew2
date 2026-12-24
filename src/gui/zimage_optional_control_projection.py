"""Presentation-only availability of optional controls: every model's unused stages, and Z-Image's locks.

Which stage cards and ADetailer settings a model does not use comes from ``pack_model_settings`` (the reading the phone
uses too); the stage panel hides them. The rest of this module locks Z-Image's remaining optional controls.

Stored intent is preserved, never silently removed. Values the exact profile owns (sampling,
CLIP skip, prompt optimizer, global terms, a size it does not admit) are adapted at compile time with recorded evidence;
conflicting stages, counts or assets still produce compiler rejection. Switching models
restores widget states.
"""

from __future__ import annotations

from typing import Any

from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_IDS
from src.prompting.pack_model_settings import uses_global_negative
from src.prompting.pack_target_readiness import job_negatives


class ZImageOptionalControlProjection:
    def __init__(self, pipeline_tab: Any, prompt_tab: Any, sidebar: Any) -> None:
        self.pipeline_tab, self.prompt_tab, self.sidebar = pipeline_tab, prompt_tab, sidebar
        self._states: list[tuple[Any, str]] = []
        self._active = False
        self._lora_slot = False
        self._upscale_slot = False
        self._clip_draft: Any = None
        if prompt_tab is not None and hasattr(sidebar, "get_global_negative_config"):
            # The Prompt tab's pack check judges the negative a new job would send, sidebar words included.
            prompt_tab.job_negatives = lambda: job_negatives(
                sidebar.config_manager, sidebar.get_global_negative_config()
            )

    def _roots(self, lora_slot: bool, upscale_slot: bool = False) -> list[Any]:
        cards = getattr(self.pipeline_tab, "stage_cards_panel", None)
        txt = getattr(cards, "txt2img_card", None)
        # FP8 v6 / full precision v4 admit the upscaler-model upscale as the last stage, so its card stays usable (its
        # diffusion "img2img" mode is refused at compile with its reason); the other versions keep it locked.
        locked_cards = ("img2img",) if upscale_slot else ("img2img", "upscale")
        return [getattr(cards, name + "_card", None) for name in locked_cards] + [
            getattr(txt, "_refiner_frame", None),
            getattr(txt, "_hires_frame", None),
            # v3 admits one pinned LoRA, so the picker stays usable; admission refuses anything else.
            None if lora_slot else getattr(self.prompt_tab, "lora_picker", None),
            getattr(self.prompt_tab, "negative_editor", None),
        ]

    def _restore(self, clip: Any) -> None:
        if clip is not None and self._clip_draft is not None:
            clip.set(self._clip_draft)
        for widget, state in self._states:
            widget.configure(state=state)
        self._states.clear()
        self._clip_draft = None
        self._active = False

    def apply(self, projection: Any) -> None:
        show_for = getattr(
            getattr(self.pipeline_tab, "stage_cards_panel", None), "apply_model_policy", None
        )
        if callable(show_for):
            show_for(projection.policy)
        negative_rows = getattr(self.sidebar, "global_negative_rows", None)
        if negative_rows is not None:
            negative_rows.show(uses_global_negative(projection.policy))
        active = projection.policy.policy_id in ZIMAGE_PROFILE_IDS
        lora_slot = active and projection.policy.feature("lora").supported
        upscale_slot = active and projection.policy.feature("upscale").supported
        if (
            active == self._active
            and lora_slot == self._lora_slot
            and upscale_slot == self._upscale_slot
        ):
            return
        cards = getattr(self.pipeline_tab, "stage_cards_panel", None)
        txt = getattr(cards, "txt2img_card", None)
        clip = getattr(txt, "clip_skip_var", None)
        if (
            active and self._active
        ):  # the other Z-Image checkpoint: restore first, then apply its own set
            self._restore(clip)
        self._lora_slot = lora_slot
        self._upscale_slot = upscale_slot
        if not active:
            self._restore(clip)
            return
        if clip is not None:
            self._clip_draft = clip.get()
            clip.set(1)
        roots = self._roots(lora_slot, upscale_slot)
        control = getattr(txt, "_setting_controls", {}).get("clip_skip")
        roots.append(control)
        variables = {
            str(v)
            for name, v in getattr(self.sidebar, "stage_states", {}).items()
            # Z-Image v2 runs ADetailer after txt2img; FP8 v6 / full precision v4 end with an upscaler-model upscale
            if name not in {"txt2img", "adetailer", *(("upscale",) if upscale_slot else ())}
        }
        # PR-IMG-MODELS-159: global positive terms are composed into the positive prompt at compile time, so that toggle
        # stays operable; the global negative has no channel for this profile and its toggle stays locked.
        variables.add(str(getattr(self.sidebar, "global_negative_enabled_var", "")))

        def visit(widget: Any, *, restrict: bool) -> None:
            if widget is None:
                return
            try:
                state = str(widget.cget("state"))
                variable = str(widget.cget("variable")) if not restrict else ""
                if restrict or variable in variables:
                    self._states.append((widget, state))
                    widget.configure(state="disabled")
            except Exception:
                pass  # containers/labels have no state or variable option
            for child in widget.winfo_children():
                visit(child, restrict=restrict)

        for root in roots:
            visit(root, restrict=True)
        visit(self.sidebar, restrict=False)
        self._active = True
