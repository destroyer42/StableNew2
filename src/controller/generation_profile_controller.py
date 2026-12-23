"""Controller adapter for model-aware generation profiles and startup defaults (PR-IMG-PROFILE-630).

Thin orchestration between the Tk-free :class:`GenerationProfileService` and the Pipeline tab. It reads and writes only
the editable *working* Base Generation settings through the Base Generation panel's small override seam; it never builds a
job, never touches a PromptPack, a queued job or a Preview record, never scans or starts a runtime, and never enables a
stage because of a profile. The canonical execution path (Intent -> Compiler -> NJR -> JobService -> ...) is unchanged.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from src.controller.app_controller_services.pack_run_settings import with_values
from src.controller.recipe_extras_service import RecipeFit, build_lookup
from src.generation_profiles.application import ApplicationPlan, policy_blocks
from src.generation_profiles.contract import KIND_CUSTOM, ProfileError, ProfileRef
from src.generation_profiles.extras import RecipeExtras, RecipeExtrasError
from src.generation_profiles.identity import ModelIdentityResolver, RegistryShaLookup
from src.generation_profiles.service import GenerationProfileService, SelectionState
from src.generation_profiles.startup import (
    STAGE_NAMES,
    StartupRestorePlan,
    available_model_names,
    model_is_offered,
    restored_generation_values,
)
from src.generation_profiles.store import GenerationProfileStore
from src.gui_v2.generation_profile_projection import (
    StripView,
    build_strip_view,
    effective_profile_lines,
)
from src.gui_v2.recipe_extras_view import RecipeEdit
from src.pipeline.recipe_extras import RecipeExtrasLookup

logger = logging.getLogger(__name__)

#: Panel override key -> profile setting key.
_PANEL_TO_SETTING = {
    "sampler": "sampler_name",
    "scheduler": "scheduler",
    "steps": "steps",
    "cfg_scale": "cfg_scale",
    "width": "width",
    "height": "height",
    "vae_name": "vae",
}


def draft_staleness_notices(
    entries: Sequence[Any],
    *,
    current_flags: Mapping[str, bool],
    built_with: Mapping[str, Any] | None,
    override_enabled: bool | None,
    current_profile: str,
) -> tuple[str, ...]:
    """Why the compiled Preview may not match what the working settings say now (empty when it does)."""

    if not entries:
        return ()
    notices: list[str] = []
    changed = []
    for stage in STAGE_NAMES:
        frozen = {bool(getattr(entry, "stage_flags", {}).get(stage, False)) for entry in entries}
        if frozen != {bool(current_flags.get(stage, False))}:
            changed.append(f"{stage} is {'on' if current_flags.get(stage) else 'off'} now")
    if changed:
        notices.append(
            "The draft was built with different stages than are selected now ("
            + "; ".join(changed)
            + "). Add the packs to the job again to apply the change."
        )
    if built_with is not None:
        if (
            override_enabled is not None
            and built_with.get("override") is not None
            and built_with["override"] != override_enabled
        ):
            notices.append(
                "The pack-settings override was switched "
                + ("on" if override_enabled else "off")
                + " after these packs were added. Add them again to apply it."
            )
        if built_with.get("profile") is not None and built_with["profile"] != current_profile:
            notices.append(
                "The model or generation profile changed after these packs were added; the draft keeps the earlier values. "
                "Add the packs again to use the current ones."
            )
    return tuple(notices)


class GenerationProfileController:
    def __init__(self, host: Any, service: GenerationProfileService | None = None) -> None:
        self._host = host
        self._service = service
        self._last_model: str | None = None
        self._last_plan: ApplicationPlan | None = None
        self._built_with: dict[str, Any] | None = None
        #: PMF-2-Q4: pack id -> what the draft says about the settings its chosen model got.
        self._draft_settings_notes: dict[str, str] = {}
        #: The working values just after the operator picked the model (``None``: all of them count as set by hand).
        self.values_at_choice: dict[str, Any] | None = None
        self._startup_issues: tuple[str, ...] = ()
        self._startup_model: str | None = None
        self._startup_vae: str | None = None
        self._startup_waiting_for_models: dict[str, Any] | None = None
        self._listeners: list[Callable[[], None]] = []
        self._recipe_fit: RecipeFit = RecipeFit()
        #: The Profile strip's switch: off leaves every recipe's text and LoRAs out of new jobs. Not saved.
        self.recipe_extras_enabled = True

    # ------------------------------------------------------------------ plumbing

    @property
    def service(self) -> GenerationProfileService:
        if self._service is None:
            resolver = ModelIdentityResolver(
                sha_lookup=RegistryShaLookup(
                    served_models=lambda: self._resources().get("models") or ()
                ),
            )
            self._service = GenerationProfileService(GenerationProfileStore(), resolver)
        return self._service

    def add_listener(self, listener: Callable[[], None]) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def notify_changed(self) -> None:
        """A stage flag, the override or a working value changed: let listeners (the Preview) re-read."""
        self._changed()

    def _changed(self) -> None:
        for listener in tuple(self._listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001 - a view refresh must never break a settings change
                logger.debug("generation profile listener failed", exc_info=True)

    def _log(self, message: str) -> None:
        append = getattr(self._host, "_append_log", None)
        if callable(append):
            append(f"[profiles] {message}")

    def _panel(self) -> Any:
        sidebar = self._host._get_sidebar_panel()
        getter = getattr(sidebar, "get_base_generation_panel", None)
        return getter() if callable(getter) else None

    def working_values(self) -> dict[str, Any]:
        """The editable Base Generation values, keyed by profile setting name (plus ``model``)."""

        panel = self._panel()
        if panel is None or not hasattr(panel, "get_overrides"):
            return {}
        overrides = panel.get_overrides()
        values = {_PANEL_TO_SETTING[k]: overrides[k] for k in _PANEL_TO_SETTING if k in overrides}
        values["model"] = str(overrides.get("model") or "")
        return values

    def current_model(self) -> str:
        return str(self.working_values().get("model") or "")

    def _resources(self) -> Mapping[str, Any]:
        resources = getattr(getattr(self._host, "app_state", None), "resources", None)
        return resources if isinstance(resources, Mapping) else {}

    def catalogs(self) -> dict[str, Collection[str]]:
        resources = self._resources()
        catalogs: dict[str, Collection[str]] = {}
        for key in ("samplers", "schedulers", "vaes"):
            entries = resources.get(key)
            if isinstance(entries, (list, tuple)) and entries:
                catalogs[key] = [str(getattr(item, "name", item)) for item in entries]
        return catalogs

    def _apply_to_panel(self, changes: Mapping[str, Any]) -> None:
        panel = self._panel()
        if panel is not None and changes and hasattr(panel, "apply_profile_values"):
            panel.apply_profile_values(dict(changes))

    # ------------------------------------------------------------------ view

    def state(self) -> SelectionState | None:
        values = self.working_values()
        model = str(values.get("model") or "")
        return self.service.state_for(model, values) if model else None

    def strip_view(self) -> StripView:
        return self.strip_view_job()()

    def strip_view_job(self) -> Callable[[], StripView]:
        """Read the working values now (UI thread); return the file-reading half, which a worker may run."""

        values = self.working_values()
        model = str(values.get("model") or "")
        plan = self._last_plan
        if not model:
            return lambda: build_strip_view(None, plan)
        service = self.service
        return lambda: build_strip_view(service.state_for(model, values), plan)

    def profile_label(self) -> str:
        state = self.state()
        if state is None or state.selected is None:
            return ""
        return f"{state.selected.kind}:{state.selected.profile_id}:{state.selected.revision}"

    # ------------------------------------------------------------------ events from the Base Generation panel

    def on_model_chosen(self, model_name: str) -> ApplicationPlan | None:
        """The operator picked a checkpoint: apply its preferred profile to the working settings immediately."""

        name = str(model_name or "").strip()
        if not name or name == self._last_model:
            return None
        self._last_model = name
        self._startup_waiting_for_models = None
        self._startup_vae = None
        values = self.working_values()
        values["model"] = name
        plan, _state = self.service.on_model_changed(
            name,
            values,
            catalogs=self.catalogs(),
            vae_options=self.service.vae_options(name, self._resources()),
        )
        self._apply_to_panel(plan.changes)
        self.values_at_choice = self.working_values()
        self._last_plan = plan
        self._log(plan.message)
        self._changed()
        return plan

    def note_vae_chosen(self) -> None:
        self._startup_vae = None

    def note_model(self, model_name: str) -> None:
        """Record the current model without applying anything (startup restore, programmatic loads)."""

        self._last_model = str(model_name or "").strip() or None
        self.values_at_choice = None

    def on_profile_selected(self, ref: ProfileRef | None) -> ApplicationPlan | None:
        if ref is None:
            self._last_plan = None
            self.service.clear_selection(self.current_model())
            self._changed()
            return None
        model = self.current_model()
        plan, _state = self.service.select(
            model,
            ref,
            self.working_values(),
            catalogs=self.catalogs(),
            vae_options=self.service.vae_options(model, self._resources()),
        )
        self._apply_to_panel(plan.changes)
        self._last_plan = plan
        self._log(plan.message)
        self._changed()
        return plan

    def on_restore_selected(self) -> ApplicationPlan:
        model = self.current_model()
        plan, _state = self.service.restore_selected(
            model,
            self.working_values(),
            catalogs=self.catalogs(),
            vae_options=self.service.vae_options(model, self._resources()),
        )
        self._apply_to_panel(plan.changes)
        self._last_plan = plan
        self._log(plan.message)
        self._changed()
        return plan

    def on_save_custom(self, name: str, *, update: bool = False) -> tuple[bool, str]:
        model = self.current_model()
        if not model:
            return False, "Select a model before saving a profile."
        state = self.state()
        update_ref = state.selected if update and state is not None else None
        if state is not None and update_ref is not None and not name:
            name = next(
                (
                    o.profile.name
                    for o in state.options
                    if o.ref.profile_id == update_ref.profile_id
                ),
                "",
            )
        try:
            profile = self.service.save_custom(
                name, model, self.working_values(), update_ref=update_ref
            )
        except (ProfileError, RuntimeError) as exc:
            self._log(f"Custom profile not saved: {exc}")
            return False, f"The profile was not saved. {exc}"
        self._last_plan = None
        self._changed()
        verb = "Saved a new revision of" if update_ref is not None else "Saved"
        return (
            True,
            f"{verb} Custom profile '{profile.name}' (revision {profile.revision}) for this model.",
        )

    def on_toggle_favorite(self) -> tuple[bool, str]:
        state = self.state()
        if state is None or state.selected is None:
            return False, "Select a profile first."
        option = next(
            (o for o in state.options if o.ref.profile_id == state.selected.profile_id), None
        )
        try:
            self.service.set_favorite(
                state.model_name, None if option is not None and option.favorite else state.selected
            )
        except (ProfileError, RuntimeError) as exc:
            return False, f"The favorite was not changed. {exc}"
        self._changed()
        return (
            True,
            "Removed the favorite for this model."
            if option is not None and option.favorite
            else "This profile is now the favorite for this model.",
        )

    # ------------------------------------------------------------------ recipe text and LoRAs

    def set_recipe_extras_enabled(self, enabled: bool) -> None:
        self.recipe_extras_enabled = bool(enabled)
        self._changed()

    def recipe_extras_lookup(self, enabled: bool | None = None) -> RecipeExtrasLookup | None:
        """What the compiler asks for each model; ``None`` when extras are off (``enabled`` ``None``: the switch)."""

        if not (self.recipe_extras_enabled if enabled is None else enabled):
            return None
        return build_lookup(self.service, self._recipe_fit)

    def recipe_edit(self) -> RecipeEdit | None:
        """The selected profile as the recipe editor shows it (``None``: nothing is selected)."""

        state = self.state()
        if state is None or state.selected is None:
            return None
        profile = self.service.get(state.selected, self.service.resolve(state.model_name).identity)
        if profile is None:
            return None
        support = self._recipe_fit.support(state.model_name)
        update = profile.kind == KIND_CUSTOM
        return RecipeEdit(
            model=state.model_name,
            name=profile.name if update else f"{profile.name} (custom)",
            update=update,
            extras=profile.extras,
            negative_supported=support.negative,
            support_lines=tuple(support.lines()),
            policy=self.service.resolve(state.model_name).policy,
        )

    def on_save_recipe_extras(
        self, edit: RecipeEdit, ref: ProfileRef, name: str, extras: RecipeExtras
    ) -> tuple[bool, str]:
        """Save the editor: the recipe's own settings with new extras, as its next revision or as a Custom copy."""

        try:
            problems = self._recipe_fit.problems(edit.model, extras, fresh=True)
            if problems:
                return False, "The recipe was not saved. " + " ".join(problems)
            profile = self.service.get(ref, self.service.resolve(edit.model).identity)
            if profile is None:
                return False, "The recipe was not saved: it no longer exists."
            saved = self.service.save_custom(
                name or edit.name,
                edit.model,
                dict(profile.settings),
                update_ref=ref if edit.update else None,
                expected_revision=ref.revision if edit.update else None,
                extras=extras,
            )
            self.service.set_favorite(edit.model, saved.ref)
        except (ProfileError, RecipeExtrasError, RuntimeError) as exc:
            return False, f"The recipe was not saved. {exc}"
        self._changed()
        return True, f"Saved recipe '{saved.name}'. It is now this model's favorite."

    # ------------------------------------------------------------------ Preview / draft truth

    def note_draft_built(self, settings_notes: Mapping[str, str] | None = None) -> None:
        """Remember what the working settings were when packs were added to the job draft."""

        self._draft_settings_notes.update(settings_notes or {})
        self._built_with = {
            "override": getattr(self._host, "override_pack_config_enabled", None),
            "profile": self.profile_label() + "|" + self.current_model(),
        }

    def clear_draft_record(self) -> None:
        self._built_with = None
        self._draft_settings_notes = {}

    def draft_notices(self) -> tuple[str, ...]:
        draft = getattr(getattr(self._host, "app_state", None), "job_draft", None)
        entries = list(getattr(draft, "packs", None) or [])
        try:
            flags = self._host._build_stage_flags()
        except Exception:  # noqa: BLE001 - unreadable stage state: say nothing rather than guess
            return ()
        override = getattr(self._host, "override_pack_config_enabled", None)
        return self._settings_notices(entries) + draft_staleness_notices(
            entries,
            current_flags=flags,
            built_with=self._built_with,
            override_enabled=override if isinstance(override, bool) else None,
            current_profile=self.profile_label() + "|" + self.current_model(),
        )

    def _settings_notices(self, entries: list[Any]) -> tuple[str, ...]:
        """Per drafted pack, what its chosen model's settings are, with the values of its Preview jobs."""

        if not any(self._draft_settings_notes.values()):
            return ()
        records = self._host.app_state.snapshot_accepted_preview()[1]
        lines = []
        for pack_id in dict.fromkeys(str(entry.pack_id) for entry in entries):
            if note := self._draft_settings_notes.get(pack_id):
                found = [r for r in records if getattr(r, "prompt_pack_id", None) == pack_id]
                lines.append(f"{pack_id}: {with_values(note, found)}")
        return tuple(lines)

    def effective_lines(self) -> tuple[str, ...]:
        override = getattr(self._host, "override_pack_config_enabled", None)
        return effective_profile_lines(
            self.state(), override_enabled=override if isinstance(override, bool) else None
        )

    # ------------------------------------------------------------------ startup defaults

    def save_startup_defaults(self) -> tuple[bool, str]:
        """Persist the current configuration as startup defaults. Returns what actually happened."""

        values = self.working_values()
        model = str(values.pop("model", "") or "")
        if not model:
            return False, "Select a model first."
        try:
            flags = {
                k: bool(v) for k, v in self._host._build_stage_flags().items() if k in STAGE_NAMES
            }
            stage_settings = self._host._collect_current_stage_configs()
            record = self.service.save_startup_defaults(model, values, flags, stage_settings)
        except (ProfileError, RuntimeError, OSError) as exc:
            self._log(f"Startup defaults not saved: {exc}")
            return False, str(exc)
        profile = f" with profile '{record.profile.profile_id}'" if record.profile else ""
        return (
            True,
            f"Saved startup defaults for {record.model_name}{profile}. They are used the next time StableNew starts.",
        )

    def restore_startup_defaults(
        self, *, resources: Mapping[str, Any] | None = None
    ) -> StartupRestorePlan | None:
        """Apply saved startup defaults to the working settings. Reports what could not be restored; launches nothing."""

        snapshot = self._resources() if resources is None else resources
        try:
            defaults, plan = self.service.plan_startup(
                available_models=available_model_names(snapshot),
                catalogs=self.catalogs(),
                resources=snapshot,
            )
        except Exception as exc:  # noqa: BLE001 - startup must never fail because of a profile file
            logger.warning("startup defaults not restored: %s", exc)
            return None
        if plan is None:
            return None
        self._startup_waiting_for_models = (
            self.working_values() if plan.awaiting_model_catalog else None
        )
        self._startup_issues = plan.issues
        for issue in plan.issues:
            self._log(issue)
        if not plan.restores_anything or defaults is None:
            self._changed()
            return plan
        values = restored_generation_values(plan, self.working_values())
        stage_config = dict(plan.stage_settings)
        pipeline = dict(stage_config.get("pipeline") or {})
        for stage, enabled in plan.stage_flags.items():
            pipeline[f"{stage}_enabled"] = bool(enabled)
        stage_config["pipeline"] = pipeline
        if stage_config:
            apply = getattr(self._host, "_apply_last_run_payload", None)
            if callable(apply):
                apply(stage_config, None)
        self._apply_to_panel(values)
        self.note_model(plan.model_name or "")
        sidebar = self._host._get_sidebar_panel()
        marker = getattr(sidebar, "set_settings_source", None)
        if callable(marker):
            marker("startup")
        self._log(f"Restored startup defaults for {plan.model_name}.")
        self._startup_model = plan.model_name
        self._startup_vae = plan.pending_vae
        self._changed()
        return plan

    def on_resources_updated(self, resources: Mapping[str, Any] | None) -> None:
        """Once the runtime publishes its model list, report a saved startup model it does not offer (no substitution)."""

        if not isinstance(resources, Mapping) or (
            self._startup_model is None and self._startup_waiting_for_models is None
        ):
            return
        models = available_model_names(resources)
        startup_model = self._startup_model
        if models is None:
            return

        def validate() -> None:
            if self._startup_waiting_for_models is not None:
                original = self._startup_waiting_for_models
                self._startup_waiting_for_models = None
                if original == self.working_values():
                    self.restore_startup_defaults(resources=resources)
                return
            if startup_model is None or self._startup_model != startup_model:
                return
            message = ""
            if not model_is_offered(startup_model, models):
                message = (
                    f"Saved startup model '{startup_model}' is not offered by the runtime; "
                    "your current selection was kept."
                )
            elif (
                self._startup_vae
                and self.current_model() == startup_model
                and not self.working_values().get("vae")
            ):
                options = self.service.vae_options(startup_model, resources)
                if options is None:
                    return
                vae = options.resolve(self._startup_vae)
                policy = self.service.resolve(startup_model).policy
                if policy_blocks(policy, "vae", self._startup_vae):
                    message = f"Saved VAE '{self._startup_vae}' was not restored because the executable profile owns it."
                elif vae is not None:
                    self._apply_to_panel({"vae": vae})
                else:
                    message = f"Saved VAE '{self._startup_vae}' is incompatible or unavailable and was not restored."
            if message:
                self._startup_issues = (*self._startup_issues, message)
                self._log(message)
            self._startup_model = None
            self._startup_vae = None
            self._changed()

        dispatch = getattr(self._host, "_run_in_gui_thread", None)
        if callable(dispatch):
            dispatch(validate)
        else:
            validate()

    @property
    def startup_issues(self) -> tuple[str, ...]:
        return self._startup_issues


__all__ = ["GenerationProfileController", "draft_staleness_notices"]
