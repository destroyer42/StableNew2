"""Compose the Pipeline stage cards and project overrides, resource updates, and dependent dimensions."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from src.gui.stage_cards_v2.adetailer_stage_card_v2 import ADetailerStageCardV2
from src.gui.stage_cards_v2.advanced_img2img_stage_card_v2 import AdvancedImg2ImgStageCardV2
from src.gui.stage_cards_v2.advanced_txt2img_stage_card_v2 import AdvancedTxt2ImgStageCardV2
from src.gui.stage_cards_v2.advanced_upscale_stage_card_v2 import AdvancedUpscaleStageCardV2
from src.gui.stage_cards_v2.txt2img_second_pass import show_hires_rows
from src.gui.theme_v2 import SECONDARY_BUTTON_STYLE
from src.gui.view_contracts.pipeline_layout_contract import get_stage_card_min_width
from src.gui.zone_map_v2 import get_pipeline_stage_order
from src.prompting.pack_model_settings import (
    EYE_REPAIR,
    KLEIN_FACE_PASS,
    hidden_stages,
    settings_fit,
    unused_stages_text,
)


class StageCardsPanel(ttk.Frame):
    """Container for the pipeline stage cards."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        controller=None,
        theme=None,
        app_state: Any | None = None,
        base_generation_panel: Any | None = None,
        on_change: Callable[[], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, **kwargs)
        self.columnconfigure(0, weight=1, minsize=get_stage_card_min_width())
        self._on_change = on_change
        self.app_state = app_state
        self.base_generation_panel = base_generation_panel
        self._stage_order = get_pipeline_stage_order() or [
            "txt2img",
            "adetailer",
            "img2img",
            "upscale",
        ]
        self.stage_order: list[str] = []
        self._stage_builders: dict[str, Callable[[tk.Misc], ttk.Frame]] = {
            "txt2img": lambda parent: AdvancedTxt2ImgStageCardV2(
                parent,
                controller=controller,
                theme=theme,
                app_state=self.app_state,
                base_generation_panel=self.base_generation_panel,
                collapsible=True,
                collapse_key="card_txt2img",
            ),
            "img2img": lambda parent: AdvancedImg2ImgStageCardV2(
                parent,
                controller=controller,
                theme=theme,
                app_state=self.app_state,
                collapsible=True,
                collapse_key="card_img2img",
            ),
            "adetailer": lambda parent: ADetailerStageCardV2(
                parent,
                theme=theme,
                app_state=self.app_state,
                collapsible=True,
                collapse_key="card_adetailer",
            ),
            "upscale": lambda parent: AdvancedUpscaleStageCardV2(
                parent,
                controller=controller,
                theme=theme,
                app_state=self.app_state,
                collapsible=True,
                collapse_key="card_upscale",
            ),
        }
        self._stage_cards: dict[str, ttk.Frame] = {}
        for stage_name in self._stage_order:
            builder = self._stage_builders.get(stage_name)
            if not builder:
                continue
            try:
                card = builder(self)
                self._stage_cards[stage_name] = card
                setattr(self, f"{stage_name}_card", card)
                self.stage_order.append(stage_name)
            except Exception as exc:
                print(f"[ERROR] Failed to create {stage_name} card: {exc}")
                import traceback

                traceback.print_exc()
        #: Cards the chosen model does not use -> whether the stage switch shows the card otherwise (PMF-2).
        self._unused_stages: dict[str, bool] = {}
        self._unused_open = False
        self._unused_button = ttk.Button(
            self, style=SECONDARY_BUTTON_STYLE, command=self._toggle_unused_stages
        )
        self._layout_stage_cards()
        self._attach_watchers()
        self._adetailer_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._attach_adetailer_watchers()
        self._attach_dimension_watchers()
        if self.app_state is not None:
            try:
                self.app_state.add_resource_listener(self._on_app_state_resources_changed)
            except Exception:
                pass
            try:
                self.app_state.subscribe("resources", self._on_app_state_resources_changed)
            except Exception:
                pass
            self._on_app_state_resources_changed(self.app_state.resources)

    def _layout_stage_cards(self) -> None:
        last_idx = len(self.stage_order) - 1
        for idx, stage_name in enumerate(self.stage_order):
            card = self._stage_cards.get(stage_name)
            if not card:
                continue
            pady = (0, 0) if idx == last_idx else (0, 6)
            card.grid(row=idx, column=0, sticky="nsew", pady=pady)
        for idx in range(len(self.stage_order)):
            self.rowconfigure(idx, weight=0)
        self._unused_button.grid(row=len(self.stage_order), column=0, sticky="w", pady=(6, 0))
        self._unused_button.grid_remove()
        self.rowconfigure(len(self.stage_order), weight=0)
        self.rowconfigure(len(self.stage_order) + 1, weight=1)

    def _attach_watchers(self) -> None:
        if not callable(self._on_change):
            return
        for card in self._stage_cards.values():
            watcher = getattr(card, "watchable_vars", None)
            if not callable(watcher):
                continue
            for var in watcher() or []:
                try:
                    var.trace_add("write", lambda *_, owner=card: self._on_card_change(owner))
                except Exception:
                    pass

    def _on_card_change(self, card: ttk.Frame) -> None:
        if self._on_change is not None and not getattr(card, "loading_config", False):
            self._on_change()

    def _attach_adetailer_watchers(self) -> None:
        card = getattr(self, "adetailer_card", None)
        if card is None:
            return
        watchable = getattr(card, "watchable_vars", None)
        if not callable(watchable):
            return
        for var in watchable() or []:
            try:
                var.trace_add("write", lambda *_: self._notify_adetailer_listeners())
            except Exception:
                pass
        self._notify_adetailer_listeners()

    def _attach_dimension_watchers(self) -> None:
        """Attach watchers to update upscale card when txt2img/img2img dimensions change."""
        upscale_card = getattr(self, "upscale_card", None)
        if upscale_card is None or not hasattr(upscale_card, "update_input_dimensions"):
            return

        base_generation = self.base_generation_panel
        if base_generation is not None:
            for name in ("width_var", "height_var"):
                var = getattr(base_generation, name, None)
                if var is not None:
                    try:
                        var.trace_add("write", lambda *_: self._update_upscale_dimensions())
                    except Exception:
                        pass

        # PR-GUI-E: Simplified watcher attachment - directly watch width/height vars
        txt2img_card = getattr(self, "txt2img_card", None)
        if txt2img_card is not None:
            width_var = getattr(txt2img_card, "width_var", None)
            height_var = getattr(txt2img_card, "height_var", None)
            if width_var is not None:
                try:
                    width_var.trace_add("write", lambda *_: self._update_upscale_dimensions())
                except Exception:
                    pass
            if height_var is not None:
                try:
                    height_var.trace_add("write", lambda *_: self._update_upscale_dimensions())
                except Exception:
                    pass

        # Watch img2img dimensions
        img2img_card = getattr(self, "img2img_card", None)
        if img2img_card is not None:
            width_var = getattr(img2img_card, "width_var", None)
            height_var = getattr(img2img_card, "height_var", None)
            if width_var is not None:
                try:
                    width_var.trace_add("write", lambda *_: self._update_upscale_dimensions())
                except Exception:
                    pass
            if height_var is not None:
                try:
                    height_var.trace_add("write", lambda *_: self._update_upscale_dimensions())
                except Exception:
                    pass

        # Initial update
        self._update_upscale_dimensions()

    def _update_upscale_dimensions(self) -> None:
        """Update the upscale card with current pipeline dimensions."""
        upscale_card = getattr(self, "upscale_card", None)
        if upscale_card is None or not hasattr(upscale_card, "update_input_dimensions"):
            return

        # Get dimensions from txt2img (primary) or img2img
        width, height = 512, 512  # defaults

        base_generation = self.base_generation_panel
        if (
            base_generation is not None
            and hasattr(base_generation, "width_var")
            and hasattr(base_generation, "height_var")
        ):
            try:
                width = int(base_generation.width_var.get())
                height = int(base_generation.height_var.get())
            except Exception:
                pass

        txt2img_card = getattr(self, "txt2img_card", None)
        if (
            txt2img_card is not None
            and hasattr(txt2img_card, "width_var")
            and hasattr(txt2img_card, "height_var")
        ):
            try:
                width = int(txt2img_card.width_var.get())
                height = int(txt2img_card.height_var.get())
            except Exception:
                pass

        img2img_card = getattr(self, "img2img_card", None)
        if (
            img2img_card is not None
            and hasattr(img2img_card, "width_var")
            and hasattr(img2img_card, "height_var")
        ):
            try:
                width = int(img2img_card.width_var.get())
                height = int(img2img_card.height_var.get())
            except Exception:
                pass

        upscale_card.update_input_dimensions(width, height)

    def _notify_adetailer_listeners(self) -> None:
        if not self._adetailer_listeners or getattr(
            getattr(self, "adetailer_card", None), "loading_config", False
        ):
            return
        config = self.collect_adetailer_config()
        for listener in list(self._adetailer_listeners):
            try:
                listener(config)
            except Exception:
                pass

    def set_stage_enabled(self, stage: str, enabled: bool) -> None:
        card = self._stage_cards.get(stage)
        if not card:
            return
        if stage in self._unused_stages:  # shown again by the model, not by the switch
            self._unused_stages[stage] = enabled
            return
        currently = bool(card.winfo_ismapped())
        if enabled and not currently:
            card.grid()
        elif not enabled and currently:
            card.grid_remove()

    def apply_model_policy(self, policy: Any) -> None:
        """Show only the stages ``policy``'s model runs, plus a line that opens the rest (PMF-2).

        Presentation only: no card's values or stage switch change, so another model brings everything back.
        """

        adetailer = getattr(self, "adetailer_card", None)
        if adetailer is not None:
            hidden = settings_fit(policy, ["face_lora", KLEIN_FACE_PASS, EYE_REPAIR]).hidden
            adetailer.show_model_switches(
                character_lora="face_lora" not in hidden,
                klein_face=KLEIN_FACE_PASS not in hidden,
            )
            adetailer.eyes.show(EYE_REPAIR not in hidden)
        txt2img = getattr(self, "txt2img_card", None)
        if txt2img is not None:  # the rule that hides the phone's hires model
            show_hires_rows(txt2img, not settings_fit(policy, ["hr_second_pass_model"]).hidden)
        unused = [stage for stage in hidden_stages(policy) if stage in self._stage_cards]
        if unused == list(self._unused_stages):
            return
        for stage, shown in self._unused_stages.items():
            self._show_card(stage, shown)
        self._unused_stages = dict.fromkeys(unused, True)
        self._unused_open = False
        self.hold_unused_stages()

    def hold_unused_stages(self) -> None:
        """After the stage switches laid the cards out: remember that, and keep the unused ones behind the line."""

        for stage in self._unused_stages:
            self._unused_stages[stage] = bool(self._stage_cards[stage].winfo_manager())
        self._show_unused_stages()

    def _toggle_unused_stages(self) -> None:
        self._unused_open = not self._unused_open
        self._show_unused_stages()

    def _show_unused_stages(self) -> None:
        for stage in self._unused_stages:
            self._show_card(stage, self._unused_open)
        text = unused_stages_text(len(self._unused_stages))
        if text:
            self._unused_button.configure(text=f"{'▾' if self._unused_open else '▸'} {text}")
            self._unused_button.grid()
        else:
            self._unused_button.grid_remove()
        for row, stage in enumerate(
            self.stage_order
        ):  # the switches number only the cards they show
            if self._stage_cards[stage].winfo_manager():
                self._stage_cards[stage].grid(row=row)

    def _show_card(self, stage: str, shown: bool) -> None:
        card = self._stage_cards[stage]
        if shown:
            card.grid()  # ``grid_remove`` kept its options
        else:
            card.grid_remove()

    def to_overrides(self, prompt_text: str | None = None) -> dict[str, Any]:
        overrides: dict[str, Any] = {"prompt": prompt_text or ""}
        metadata: dict[str, Any] = {}
        txt_cfg = getattr(self, "txt2img_card", None)
        if txt_cfg is not None:
            extractor = getattr(txt_cfg, "to_stage_local_config_dict", None)
            if callable(extractor):
                try:
                    metadata["txt2img"] = extractor().get("txt2img", {})
                except Exception:
                    metadata["txt2img"] = {}
        img_cfg = getattr(self, "img2img_card", None)
        if img_cfg and hasattr(img_cfg, "to_config_dict"):
            try:
                metadata["img2img"] = img_cfg.to_config_dict().get("img2img", {})
            except Exception:
                metadata["img2img"] = {}
        ad_cfg = getattr(self, "adetailer_card", None)
        if ad_cfg and hasattr(ad_cfg, "to_config_dict"):
            try:
                metadata["adetailer"] = dict(ad_cfg.to_config_dict() or {})
            except Exception:
                metadata["adetailer"] = {}
        up_cfg = getattr(self, "upscale_card", None)
        if up_cfg and hasattr(up_cfg, "to_config_dict"):
            try:
                metadata["upscale"] = up_cfg.to_config_dict().get("upscale", {})
            except Exception:
                metadata["upscale"] = {}
        if metadata:
            overrides["metadata"] = metadata
        return overrides

    def collect_adetailer_config(self) -> dict[str, Any]:
        card = getattr(self, "adetailer_card", None)
        if not card or not hasattr(card, "to_config_dict"):
            return {}
        try:
            return dict(card.to_config_dict())
        except Exception:
            return {}

    def load_adetailer_config(self, config: dict[str, Any]) -> None:
        card = getattr(self, "adetailer_card", None)
        if not card or not hasattr(card, "load_from_dict"):
            return
        try:
            card.load_from_dict(config)
        except Exception:
            pass

    def add_adetailer_listener(self, listener: Callable[[dict[str, Any]], None]) -> None:
        if listener not in self._adetailer_listeners:
            self._adetailer_listeners.append(listener)
        try:
            listener(self.collect_adetailer_config())
        except Exception:
            pass

    def apply_resource_update(self, resources: dict[str, list[Any]] | None) -> None:
        if not resources:
            return
        for card in self._stage_cards.values():
            updater = getattr(card, "apply_resource_update", None)
            if callable(updater):
                try:
                    updater(resources)
                except Exception:
                    pass

    def _on_app_state_resources_changed(
        self, resources: dict[str, list[Any]] | None = None
    ) -> None:
        if resources is None and self.app_state is not None:
            try:
                resources = self.app_state.resources
            except Exception:
                resources = None
        self.apply_resource_update(resources)


StageCardsPanel = StageCardsPanel
