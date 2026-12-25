"""PMF-1B: the PC sidebar's pack list says what each pack makes of the Base Generation model (design section 6).

The answer is the phone's: ``pack_fits`` over ``read_pack``, so both lists read ``pack_model_fit`` and neither has rules
of its own. Packs sort by mark, then name; a row names its mark and what is left out, a "Cannot run" row is greyed and
says why, and it can still be selected. When only its size stops it, a button offers the nearest size for the run. A
model StableNew cannot identify (or none) leaves the plain list, as on the phone, and so does a pack the phone does not
offer. Nothing here writes a pack.
"""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Sequence
from functools import partial
from tkinter import ttk
from typing import Any

from src.app.phone_control.pack_fit import pack_fits
from src.app.phone_control.sections_packs import Pack, read_pack
from src.controller.app_controller_services.pack_run_size import PackRunSize
from src.gui.theme_v2 import MUTED_LABEL_STYLE, TEXT_MUTED
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength
from src.image_backends.image_backend_types import new_job_image_backend_id
from src.image_backends.model_policy import ModelPolicy
from src.prompting.pack_model_fit import MARK_CANNOT_RUN, PackFit, left_out_text, sort_key
from src.prompting.pack_target_readiness import job_negatives
from src.utils.picker_order import in_picker_order, picker_key
from src.utils.prompt_packs import PromptPackInfo

logger = logging.getLogger(__name__)

#: With many packs selected, buttons for the first few; the others are offered when they are selected.
_MAX_SIZE_BUTTONS = 4
NOT_IDENTIFIED_TEXT = "StableNew cannot identify this model: every pack is shown as it is."
#: What reading a pack or asking about it can raise; such a pack is listed by name only.
_UNREADABLE = (OSError, ValueError, TypeError, KeyError, LookupError, AttributeError, RuntimeError)


def row_text(name: str, fit: PackFit | None) -> str:
    """ "Converted · forest · leaves out negative prompt"; the name alone when there is no mark."""

    if fit is None:
        return name
    parts = [fit.label, name]
    if fit.mark == MARK_CANNOT_RUN:
        parts.extend(fit.reasons[:1])
    elif fit.left_out:
        parts.append(f"leaves out {left_out_text(fit.left_out)}")
    return " · ".join(parts)


def size_text(name: str, choice: PackRunSize, chosen: bool) -> str:
    asked, use = (f"{width}x{height}" for width, height in (choice.asked, choice.use))
    if chosen:
        return f"{name} runs at {use}. Back to {asked}"
    return f"Run {name} at {use}, the nearest size"


def _offer(shown: Any) -> Any:
    return (tuple(shown["asked"]), tuple(shown["use"])) if shown else None


def _lora_resolver() -> Any:
    try:
        from src.image_backends.forge_klein_lora import RegistryLoraResolver

        return RegistryLoraResolver(cache_only=True)
    except (*_UNREADABLE, ImportError) as error:  # without evidence a LoRA is "not checked"
        logger.debug("No LoRA evidence for the pack marks (%s)", type(error).__name__)
        return None


class SidebarPackFit:
    """Orders and labels ``SidebarPanelV2``'s pack list for the model its Base Generation panel has."""

    def __init__(self, panel: Any) -> None:
        self._panel = panel
        self._policy: ModelPolicy | None = None
        self._model_name = ""
        self._names: list[str] = []
        self.fits: dict[str, PackFit] = {}
        #: Packs already read, by path; read again when the file changes.
        self._packs: dict[str, tuple[tuple[int, int], Pack | None]] = {}
        self._resolver: Any = None
        self.detail_label: ttk.Label | None = None
        self.size_frame: ttk.Frame | None = None
        self.size_buttons: dict[str, ttk.Button] = {}

    def follow(self, base_panel: Any) -> None:
        """Update the marks whenever the Base Generation model changes."""

        projection = getattr(base_panel, "_model_policy_projection", None)
        if projection is None:
            return
        projection.add_listener(self.on_model_projection)
        self.on_model_projection(projection.last_projection)

    def on_model_projection(self, projection: Any) -> None:
        policy, name = projection.policy, str(projection.model_name or "")
        if policy == self._policy and name == self._model_name:
            return
        self._policy, self._model_name = policy, name
        self._panel._populate_packs_for_selected_list()

    def order(self, summaries: Sequence[Any]) -> list[str]:
        """The pack names as the list shows them: by mark then name, unmarked packs last."""

        self.fits = self._fits(summaries)
        names = [summary.name for summary in summaries]
        if self.fits:
            names.sort(
                key=lambda name: (
                    (0, *sort_key(self.fits[name], name))
                    if name in self.fits
                    else (1, 0, picker_key(name))
                )
            )
        else:
            names = in_picker_order(names)
        self._names = names
        return list(names)

    def fill(self, listbox: tk.Listbox) -> None:
        for name in self._names:
            fit = self.fits.get(name)
            listbox.insert("end", row_text(name, fit))
            if fit is not None and fit.mark == MARK_CANNOT_RUN:
                listbox.itemconfig("end", foreground=TEXT_MUTED)

    def show_selected(self) -> None:
        """The whole line of each selected pack, wrapped: a list row is cut off at the sidebar's width."""

        listbox = self._panel.pack_listbox
        status = self._panel.pack_status_label
        if listbox is None or status is None:
            return
        if self.detail_label is None:
            self.detail_label = ttk.Label(
                status.master, text="", style=MUTED_LABEL_STYLE, justify="left"
            )
            self.detail_label.grid(row=4, column=0, sticky="ew")
            bind_wraplength(self.detail_label, maximum=420)
        names = self._panel._current_pack_names
        lines = [
            f"{names[index]}: {self.fits[names[index]].summary()}"
            for index in listbox.curselection()
            if index < len(names) and names[index] in self.fits
        ]
        if not self.fits and self._model_name and self._names:
            lines = [NOT_IDENTIFIED_TEXT]
        self.detail_label.config(text="\n".join(lines))
        if lines:
            self.detail_label.grid()
        else:
            self.detail_label.grid_remove()
        self._show_sizes(
            status.master,
            [names[index] for index in listbox.curselection() if index < len(names)],
        )

    def _run_sizes(self) -> dict[str, Any]:
        found = getattr(getattr(self._panel, "app_state", None), "pack_run_sizes", None)
        return found if isinstance(found, dict) else {}

    def _show_sizes(self, parent: Any, selected: Sequence[str]) -> None:
        """One button for each selected pack whose size is all that stops it."""

        if self.size_frame is None:
            self.size_frame = ttk.Frame(parent)
            self.size_frame.grid(row=5, column=0, sticky="ew")
        for button in self.size_buttons.values():
            button.destroy()
        self.size_buttons = {}
        for name in selected[:_MAX_SIZE_BUTTONS]:
            fit = self.fits.get(name)
            if fit is None or fit.size_offer is None:
                continue
            asked, use = fit.size_offer
            choice = PackRunSize(self._model_name, asked, use)
            chosen = self._run_sizes().get(name) == choice
            button = ttk.Button(
                self.size_frame,
                text=size_text(name, choice, chosen),
                command=partial(self._choose_size, name, choice),
            )
            button.pack(anchor="w", fill="x", pady=(4, 0))
            self.size_buttons[name] = button
        if self.size_buttons:
            self.size_frame.grid()
        else:
            self.size_frame.grid_remove()

    def _choose_size(self, name: str, choice: PackRunSize) -> None:
        """The owner's press: use the offered size for this pack's runs, or take that back."""

        sizes = self._run_sizes()
        if sizes.get(name) == choice:
            del sizes[name]
        else:
            sizes[name] = choice
        self.show_selected()

    def _fits(self, summaries: Sequence[Any]) -> dict[str, PackFit]:
        policy = self._policy
        if policy is None:
            return {}
        family = str(policy.family or "")
        backend_id = new_job_image_backend_id(self._model_name)
        if self._resolver is None:
            self._resolver = _lora_resolver()
        negatives = self._negatives()
        found: dict[str, PackFit] = {}
        for summary in summaries:
            try:
                pack = self._read(summary)
                if pack is None:
                    continue
                models = [(family, policy, self._model_name)]
                shown = pack_fits(pack, models, backend_id, self._resolver, negatives)[family]
            except _UNREADABLE as error:
                logger.debug("No mark for a pack (%s)", type(error).__name__)
                continue
            if shown["mark"] == "not_identified":
                return {}
            found[summary.name] = PackFit(
                shown["mark"],
                tuple((item["what"], item["count"]) for item in shown.get("left_out", ())),
                tuple(shown.get("reasons", ())),
                _offer(shown.get("size_offer")),
            )
        return found

    def _negatives(self) -> dict[str, str]:
        """The sidebar's global negative and the default negative, which a new job adds to a pack's own."""

        try:
            panel = self._panel
            return job_negatives(panel.config_manager, panel.get_global_negative_config())
        except _UNREADABLE as error:
            logger.debug("No global negative for the pack marks (%s)", type(error).__name__)
            return {}

    def _read(self, summary: Any) -> Pack | None:
        path = summary.path
        if path.suffix.casefold() != ".json":
            return None
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        known = self._packs.get(str(path))
        if known is None or known[0] != stamp:
            known = (stamp, read_pack(PromptPackInfo(summary.name, path, "")))
            self._packs[str(path)] = known
        return known[1]


__all__ = ["NOT_IDENTIFIED_TEXT", "SidebarPackFit", "row_text", "size_text"]
