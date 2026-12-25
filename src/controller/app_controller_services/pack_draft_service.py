"""Build selected PromptPack entries through the existing Add to Job lifecycle."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from src.contracts import PackJobEntry
from src.controller.app_controller_services.gui_config_service import PackDraftConfig
from src.controller.app_controller_services.pack_run_settings import (
    RunSettings,
    capture_run_context,
    decide_run_settings,
)
from src.controller.app_controller_services.pack_run_size import with_run_size
from src.pipeline.prompt_pack_parser import PackRow
from src.pipeline.setting_sources import PACK, PACK_MODEL, PAGE, RECIPE, TYPED, SourceTrail
from src.pipeline.site_create_settings import Choice, apply_site_settings
from src.utils.prompt_packs import PromptPackInfo

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SitePackDraft:
    slots: tuple[int, ...]
    revision: int
    current: Callable[[], bool]
    complete: Callable[[str], None]
    previous: tuple[PackJobEntry, ...] = ()
    overrides: tuple[tuple[str, Choice], ...] = ()


def build_pack_config(
    draft_config: PackDraftConfig,
    pack_config: dict[str, Any],
    stage_flags: dict[str, bool],
    randomizer_metadata: dict[str, Any],
    *,
    overrides: tuple[tuple[str, Choice], ...] = (),
    run_settings: RunSettings | None = None,
    trail: SourceTrail | None = None,
) -> dict[str, Any]:
    """``run_settings`` (one pack, one chosen model) go over the pack's own and under everything set for this run.

    ``trail`` (UXM-05) is told each step's result and changes none.
    """

    base = draft_config.base_config
    if trail is not None:
        trail.step(base, PAGE)
        trail.step({**base, **pack_config}, PACK, stated=pack_config)
    if run_settings is not None:
        pack_config = run_settings.over_pack(pack_config)
        draft_config = run_settings.run_values(draft_config)
        if trail is not None:
            own = run_settings.pack_values
            stated = own or {"txt2img": run_settings.recommended or {}}
            trail.step({**base, **pack_config}, PACK_MODEL if own else RECIPE, stated=stated)
    config_snapshot = draft_config.merge(pack_config, trail)
    if overrides:
        typed = dict(overrides)
        config_snapshot = apply_site_settings(config_snapshot, typed)
        if trail is not None:
            trail.step(config_snapshot, TYPED, stated={"txt2img": typed, "pipeline": typed})
    pipeline_section = config_snapshot["pipeline"]
    for stage in ("adetailer", "upscale", "txt2img", "img2img"):
        pipeline_section[f"{stage}_enabled"] = stage_flags.get(stage, stage == "txt2img")
    if trail is not None:
        flags = {f"{stage}_enabled": on for stage, on in stage_flags.items()}
        trail.step(config_snapshot, PAGE, stated={"pipeline": flags})
    config_snapshot.setdefault("randomization_enabled", randomizer_metadata["enabled"])
    return config_snapshot


def edited_row(row: PackRow, positive: str | None, negative: str | None) -> PackRow:
    """PHONE-CONTROL P3: ``row`` with the owner's words for one run (``None`` keeps that part as authored).

    Only the words change: the row's LoRAs, embeddings and conditioning stay as the pack has them.
    """

    found = row
    if positive is not None:
        found = replace(found, quality_line=positive, subject_template="")
    if negative is not None:
        phrases = tuple(phrase.strip() for phrase in negative.split(",") if phrase.strip())
        found = replace(found, negative_phrases=phrases)
    return found


def with_run_units(row: PackRow, units: Sequence[Mapping[str, Any]]) -> PackRow:
    """REFPACK-PHONE: ``row`` with ``units`` laid before its own ControlNet units for one run (identity first, as the
    compiler wants). A legacy OpenPose declaration becomes one pose unit so the row never carries both. Too many units
    is refused by the compiler's own validation, which parse_units runs on the result."""

    from src.conditioning.controlnet import CONTRACT, parse_units, unit_from_legacy
    from src.conditioning.identity_unit import order_identity_first

    own: list[Any] = []
    if isinstance(row.controlnet_units, Mapping):
        own = list(row.controlnet_units.get("units") or [])
    elif row.conditioning is not None and isinstance(row.conditioning, Mapping):
        own = [unit_from_legacy(row.conditioning)]
    merged = order_identity_first([*(dict(unit) for unit in units), *own])
    declaration = {"contract": CONTRACT, "units": merged}
    parse_units(declaration)  # a defect refuses the run here, not at admission
    return replace(row, controlnet_units=declaration, conditioning=None)


def build_pack_entries(
    pack_id: str,
    pack: PromptPackInfo,
    prompts: list[dict[str, str]],
    config_snapshot: dict[str, Any],
    stage_flags: dict[str, bool],
    randomizer_metadata: dict[str, Any],
    *,
    slots: tuple[int, ...] | None = None,
    row_overrides: Mapping[int, PackRow] | None = None,
    matrix_overrides: Mapping[int, Mapping[str, Any]] | None = None,
    trail: SourceTrail | None = None,
) -> list[PackJobEntry]:
    """One entry per selected row. ``row_overrides`` (row index to ``PackRow``) and ``matrix_overrides`` (row index to
    a stored-shape Matrix) are compiled for this run only. ``trail`` is the one ``config_snapshot`` was built with."""

    overrides = row_overrides or {}
    matrices = matrix_overrides or {}

    def entry(index: int, row: dict[str, str]) -> PackJobEntry:
        override = overrides.get(index)
        positive = row.get("positive", "").strip()
        negative = row.get("negative", "").strip()
        if override is not None:
            positive = " ".join(
                part for part in (override.quality_line, override.subject_template) if part
            )
            negative = ", ".join(override.negative_phrases)
        return PackJobEntry(
            pack_id=pack_id,
            pack_name=pack.name,
            config_snapshot=config_snapshot,
            prompt_text=positive,
            negative_prompt_text=negative,
            stage_flags=stage_flags,
            randomizer_metadata=randomizer_metadata,
            pack_row_index=index,
            row_override=override,
            matrix_override=matrices.get(index),
            setting_sources=dict(trail.sources) if trail is not None else None,
        )

    return [
        entry(index, row) for index, row in enumerate(prompts) if slots is None or index in slots
    ]


def _publish_settings_notes(app: Any, notes: dict[str, str]) -> None:
    """Hand each pack's settings sentence to the draft notices and the log."""

    app.generation_profiles.note_draft_built(notes)
    for pack_id, note in notes.items():
        if note:
            app._append_log(f"[controller] {pack_id}: {note}")


def prepare_pack_draft(
    app: Any,
    pack_ids: list[str],
    read_rows: Callable[[Path], list[dict[str, str]]],
    selection: SitePackDraft | None = None,
) -> None:
    """Capture working settings on the GUI thread, then load pack rows off-thread."""
    if not pack_ids:
        return

    action = f"on_pipeline_add_packs_to_job({pack_ids})"
    app.current_operation_label = f"Adding {len(pack_ids)} pack(s) to job"
    app.last_ui_action = action

    def report_failure(message: str) -> None:
        app._append_log(f"[controller] {message}")
        app._update_status(message)
        app._clear_active_operation(action)
        if selection is not None:
            selection.complete("refused")

    try:
        stage_flags = app._build_stage_flags()
        randomizer_metadata = app._build_randomizer_metadata()
        draft_config = app._capture_pack_draft_config()
        run_context = capture_run_context(app)
        run_sizes = dict(getattr(app.app_state, "pack_run_sizes", None) or {})
    except Exception as exc:  # noqa: BLE001 - refuse the entire Add to Job action
        report_failure(f"Could not add PromptPacks. {exc}")
        return

    def worker() -> None:
        entries: list[PackJobEntry] = []
        messages: list[str] = []
        notes: dict[str, str] = {}
        try:
            for pack_id in pack_ids:
                pack = app._find_pack_by_id(pack_id)
                if pack is None:
                    messages.append(f"Pack not found: {pack_id}")
                    continue

                try:
                    pack_config = app._config_manager.load_pack_config(pack_id)
                except Exception as exc:  # noqa: BLE001 - preserve the saved-settings path for legacy packs
                    if draft_config.stage_overrides is not None:
                        raise
                    messages.append(f"Failed to read pack config for '{pack_id}': {exc}")
                    pack_config = None

                trail = SourceTrail(run_context.values_at_choice)
                try:
                    run_settings = decide_run_settings(
                        run_context,
                        pack.path,
                        pack_config or {},
                        draft_config,
                        selection.overrides if selection else (),
                    )
                    notes[pack_id] = run_settings.note
                    config_snapshot = build_pack_config(
                        draft_config,
                        pack_config or {},
                        stage_flags,
                        randomizer_metadata,
                        overrides=selection.overrides if selection else (),
                        run_settings=run_settings,
                        trail=trail,
                    )
                    if selection is None:  # the phone sends its own size
                        config_snapshot, sized = with_run_size(
                            config_snapshot, run_sizes.get(pack_id)
                        )
                        notes[pack_id] = " ".join(
                            part for part in (run_settings.note, sized) if part
                        )
                except (TypeError, ValueError, AttributeError) as exc:
                    raise ValueError(f"Could not merge settings for '{pack_id}'. {exc}") from exc

                try:
                    prompts = read_rows(pack.path)
                except Exception as exc:  # noqa: BLE001 - report the unreadable pack and continue with others
                    messages.append(f"Failed to read pack '{pack_id}': {exc}")
                    continue
                if not prompts:
                    messages.append(f"Pack '{pack_id}' has no prompts")

                if selection is not None and (
                    not selection.current() or max(selection.slots) >= len(prompts)
                ):
                    raise ValueError("Selected PromptPack slots or settings changed.")
                entries.extend(
                    build_pack_entries(
                        pack_id,
                        pack,
                        prompts,
                        config_snapshot,
                        stage_flags,
                        randomizer_metadata,
                        slots=selection.slots if selection else None,
                        trail=trail,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - report worker failure on the GUI thread
            log.exception("Failed to build the PromptPack draft")
            message = f"Could not add PromptPacks. {exc}"
            app._ui_dispatch(lambda: report_failure(message))
            return

        def publish() -> None:
            for message in messages:
                app._append_log(f"[controller] {message}")
            if entries and app.app_state:
                if selection is not None and not selection.current():
                    report_failure("PromptPack selection expired or the saved pack changed.")
                    return
                if (
                    app.app_state.add_packs_to_job_draft(
                        entries,
                        **(
                            {
                                "expected_empty_revision": selection.revision,
                                "site_entries": selection.previous,
                            }
                            if selection
                            else {}
                        ),
                    )
                    is not False
                ):
                    app._append_log(f"[controller] Added {len(entries)} pack entry(s) to job draft")
                    _publish_settings_notes(app, notes)
                    if selection is not None:
                        selection.complete("draft_added")
                else:
                    if selection is not None:
                        report_failure("The desktop draft changed before the PromptPack was added.")
                        return
                    app._append_log(
                        "[controller] Packs not added: discard the open History variation first"
                    )
                app._mark_ui_dirty(preview=True)
            elif selection is not None:
                selection.complete("refused")
            app._clear_active_operation(action)

        app._ui_dispatch(publish)

    can_dispatch = callable(getattr(getattr(app, "main_window", None), "run_in_main_thread", None))
    if app.threaded and can_dispatch:
        app._spawn_tracked_thread(target=worker, name=f"PackAdd-{len(pack_ids)}", purpose=action)
    else:
        worker()
