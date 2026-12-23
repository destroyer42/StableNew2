"""PHONE-CONTROL P5 (CTL-RECIPES): the ``recipe_save`` and ``recipe_delete`` controls and the ``recipes`` section.

A phone recipe is a generation profile, never a second store (design section 6, owner decision Q4):

* an **image recipe** is a Custom profile (``GenerationProfileService.save_custom``), bound to one model and shown in
  the desktop's model picker. Its Base Generation values are profile settings; the values a profile cannot hold
  (denoise, an ADetailer pass's) go in the same revision's ``phone_values``;
* a **clip recipe** is a ``video_recipes`` record beside the Custom profiles, in the same store and kept by the same
  immutable-revision rule.

``recipe_save`` takes the settings of the current form (``values``), of a picture or clip (``item``), or both (the form
over the picture's own). Every value is checked against the PC's current descriptor set for the form it is saved for,
so a recipe only ever holds what that form could send. A target ``{recipe: id}`` saves the next revision (a rename or
an update), and so does a new save under the name of a recipe already saved for that form (and model); ``recipe_delete`` removes one of the operator's recipes, never a Research or Learning profile. Neither
queues a job: a confirmed request is applied, idempotently by its receipt id. A recipe named on an action
(``params.recipe``) is resolved again on arrival and said in the summary.

RECIPES-2: the phone edits a recipe whole (``revision``, the one it opened), copies one (``copy_of``) and orders
the list (``recipe_order``, kept by ``generation_profiles.recipe_order``). A clip recipe is checked against
``recipe_forms``, which holds every setting its sheet has.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.app.clip_recipe_library import (
    RecipeInvalid,
    check_against,
    library_for,
)
from src.app.phone_control import clip_helpers, clip_ltx_lora, recipe_forms
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    SectionSource,
)
from src.app.phone_control.sections_recipes import (
    CLIP_TARGETS,
    DESKTOP_TARGET,
    EDITOR_FEATURE,
    LABELS,
    NEW_PICTURE_TARGETS,
    PROFILE_KEYS,
    PROFILE_TARGETS,
    forms_section,
    model_label,
    profile_values,
    recipe_ids,
    recipe_pages,
    recipes_section,
)
from src.app.phone_control.validate import SettingError, SettingsOutcome, validate_settings
from src.app.review_gateway_protocol import ControlRequest
from src.app.site_media_files import SiteOutputError, checked_digest, inside, open_scoped
from src.app.site_video_playback import VIDEO_LIMIT
from src.generation_profiles.contract import (
    KIND_CUSTOM,
    KIND_LEARNING,
    KIND_RESEARCH,
    GenerationProfile,
    ProfileError,
    ProfileRef,
)
from src.generation_profiles.recipe_order import (
    PHONE_ORDER_MAX,
    RecipeOrder,
    clean_order,
    load_order,
    merge_order,
)
from src.generation_profiles.store import ProfileStoreError, RecipeChanged, RecipeGone
from src.generation_profiles.video_recipes import VideoRecipe
from src.pipeline.image_engine_choice import reuse_for_new_picture

log = logging.getLogger(__name__)

NAME_MAX = 60
_HASH_LIMIT = max(VIDEO_LIMIT, 64 * 1024 * 1024)
_VIDEO_SUFFIXES = frozenset({".mp4", ".webm"})
#: Never part of a recipe: a confirmation is given for one ask (design 4.2), and a moment belongs to one clip.
_NEVER_SAVED = frozenset({"licence_attestation", "attestation_version", "frame_s"})
#: A summary line's length, and how many of them say what is saved.
_LINE_MAX = 200
_SAVES_LINES = 3


def _service(context: ControlContext) -> Any:
    app = context.app
    profiles = getattr(app, "generation_profiles", None) if app is not None else None
    if profiles is None:
        raise ActionRefused("control_unavailable")
    return profiles.service


def recipe_name(value: Any) -> str:
    """Plain text of 1 to 60 characters; no path separator (it is a label on the phone)."""

    if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ActionRefused("setting_invalid")
    name = " ".join(value.split())
    if not 1 <= len(name) <= NAME_MAX or "/" in name or "\\" in name:
        raise ActionRefused("setting_invalid")
    return name


def find_recipe(service: Any, recipe_id: str, revision: int | None = None) -> Any:
    """The operator's recipe (a Custom profile or a clip recipe) of that id, or ``None``."""

    if recipe_id.startswith("clip-"):
        return service.video_recipes.load(recipe_id, revision)
    return service.store.load(ProfileRef(KIND_CUSTOM, recipe_id, revision))


def _read_only(service: Any, recipe_id: str) -> bool:
    """A Research or Learning profile: shown by the desktop, never changed or deleted from the phone."""

    if any(p.profile_id == recipe_id for p in service.store.list_latest(KIND_LEARNING)):
        return True
    try:
        return service.get(ProfileRef(KIND_RESEARCH, recipe_id)) is not None
    except Exception:  # noqa: BLE001 - an id the research catalog cannot read is not one of its profiles
        return False


def _target_of(recipe: Any) -> str:
    if isinstance(recipe, VideoRecipe):
        return recipe.target
    provenance = recipe.provenance
    phone = provenance.get("surface") == "phone"
    return str(provenance.get("for") or DESKTOP_TARGET) if phone else DESKTOP_TARGET


def _named(service: Any, name: str, target: str, model: str) -> Any:
    """The operator's recipe already saved as ``name`` (whatever its case and spacing) for this form and, for a
    picture, this model: saving under its name again saves its next revision, never a second recipe of that name."""

    wanted = name.casefold()
    if target in CLIP_TARGETS:
        found: list[Any] = list(service.video_recipes.list_latest())
    else:
        label = model_label(model)
        found = [
            profile
            for profile in service.store.list_latest(KIND_CUSTOM)
            if model_label(profile.model.display_name) == label
        ]
    return next(
        (
            recipe
            for recipe in found
            if " ".join(recipe.name.split()).casefold() == wanted and _target_of(recipe) == target
        ),
        None,
    )


def _helper_part(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if key in clip_helpers.KEYS}


def _values_of(recipe: Any) -> dict[str, Any]:
    return dict(recipe.values) if isinstance(recipe, VideoRecipe) else profile_values(recipe)


def _descriptor_set(
    context: ControlContext, target: str, wanted: Mapping[str, Any]
) -> dict[str, Any]:
    """The PC's current set for ``target``, without the ticks (they are never saved)."""

    from src.app.phone_control import registry
    from src.app.review_gateway_settings import SETTINGS, descriptors

    found: dict[str, Any] | None = None
    if target in CLIP_TARGETS:
        found = recipe_forms.clip_form(target)
    elif target in SETTINGS:
        samplers: tuple[str, ...] = ()
        if context.host is not None:
            samplers = tuple(context.host.gateway_samplers())
        if "sampler" in wanted and not samplers:
            raise ActionRefused("app_busy")  # the backend's lists are not loaded yet
        found = descriptors(target, samplers=samplers)
    else:
        for handler in registry.handlers():
            if handler is HANDLER:
                continue
            found = next(
                (s for s in handler.setting_sets(context) if s.get("target") == target), None
            )
            if found is not None:
                break
    if found is None or target not in LABELS:
        raise ActionRefused("setting_unknown")
    settings = [
        s for s in found["settings"] if s.get("kind") != "attest" and s["key"] not in _NEVER_SAVED
    ]
    return {**found, "target": target, "settings": settings}


def _item_file(context: ControlContext, item: Any) -> Path:
    """The PC file of the picture or clip the phone named, re-hashed now (as an item action's is)."""

    if not isinstance(item, Mapping) or set(item) != {"library_id", "sha256"}:
        raise ActionRefused("setting_invalid")
    if context.ledger is None or context.output_root is None:
        raise ActionRefused("control_unavailable")
    library_id, sha256 = str(item["library_id"]), str(item["sha256"])
    published = context.ledger.published(library_id)
    if published is None or published["state"] != "published" or published["sha256"] != sha256:
        raise ActionRefused("choice_unavailable")
    root = Path(context.output_root)
    path = root / str(published["rel_path"])
    try:
        inside(root, path)
        with open_scoped(root, path) as stream:
            current = checked_digest(stream, size_limit=_HASH_LIMIT)
    except (SiteOutputError, OSError) as error:
        raise ActionRefused("choice_unavailable") from error
    if current != context.ledger.file_digest(library_id, sha256):
        raise ActionRefused("source_changed")
    return path


def _picture(
    context: ControlContext, path: Path, target: str
) -> tuple[dict[str, Any], str, str]:
    """What a picture was made with, for ``target``'s keys, its checkpoint and why that was not translated for ComfyUI.

    The seed is the picture's own.
    """

    from src.app.review_gateway_settings import SETTINGS, recorded_values
    from src.utils.reused_model import reused_model_and_vae

    payload = context.host.gateway_recorded(path) if context.host is not None else {}
    values = recorded_values(target if target in SETTINGS else "another_model", payload)
    values.pop("seed", None)
    model, _vae = reused_model_and_vae(payload)
    model, note = str(model or ""), ""
    if target in NEW_PICTURE_TARGETS:  # rework forms work on an existing picture and keep the name
        model, note = reuse_for_new_picture(model, payload or {})
    return values, model, note


def _clip(context: ControlContext, path: Path) -> dict[str, Any]:
    """What a finished clip's job asked for, in the clip sheets' keys."""

    from src.app.phone_control.clips import _finished_clip

    clip = _finished_clip(context, path)
    found: dict[str, Any] = {"workflow_id": clip.workflow_id}
    if clip.duration_seconds:
        found["duration_seconds"] = round(clip.duration_seconds, 2)
    if clip.preset_id:
        found["preset"] = clip.preset_id
    if clip.motion_phrase:
        found["motion"] = clip.motion_phrase
    return found


def _shown(value: Any) -> str:
    if value is True:
        return "on"
    if value is False:
        return "off"
    text = str(value)
    return text if len(text) <= 40 else text[:39] + "…"


def _saves_lines(spec: Mapping[str, Any], values: Mapping[str, Any]) -> list[str]:
    labels = {s["key"]: s.get("label") or s["key"] for s in spec["settings"]}
    parts = [f"{labels.get(key, key)} {_shown(value)}" for key, value in values.items()]
    lines = [f"Saves: {parts[0]}"]
    for position, part in enumerate(parts[1:], 1):
        if len(lines[-1]) + len(part) + 3 <= _LINE_MAX:
            lines[-1] += f", {part}"
        elif len(lines) < _SAVES_LINES:
            lines[-1] += ","
            lines.append(part)
        else:
            more = f"…and {len(parts) - position} more."
            lines[-1] = f"{lines[-1][: _LINE_MAX - len(more) - 2]}, {more}"
            return lines
    lines[-1] += "."
    return lines


def _by_receipt(service: Any, receipt_id: str) -> Any:
    """The revision a restart already wrote for this receipt, so a repeated apply writes nothing more.

    Any revision counts, not only a recipe's newest: the recipe may have been edited since (RC-0).
    """

    if not receipt_id:
        return None
    found = library_for(service).find_by_receipt(receipt_id)
    if found is not None:
        return found
    store = service.store
    for profile in store.list_latest(KIND_CUSTOM):
        for revision in reversed(store.revisions(KIND_CUSTOM, profile.profile_id)):
            if revision.provenance.get("receipt") == receipt_id:
                return revision
    return None


def _deleted_by_receipt(service: Any, receipt_id: str) -> dict[str, Any] | None:
    """What a delete with this receipt already did (the archive entry's marker names its receipt)."""

    if not receipt_id:
        return None
    gone = library_for(service).deleted_by_receipt(receipt_id)
    if gone is not None:
        return {
            "recipe": {
                "id": gone.recipe_id,
                "revision": gone.latest.revision if gone.latest else 0,
            },
            "deleted": True,
        }
    for item in service.store.archived(KIND_CUSTOM):
        if item["receipt"] == receipt_id:
            return {"recipe": {"id": item["profile_id"], "revision": 0}, "deleted": True}
    return None


def _ordered_result(order: RecipeOrder) -> dict[str, Any]:
    # The wire result's ``count`` is bounded at what a phone sends (the stored order may hold more, RC-1).
    return {"order_revision": order.revision, "count": min(len(order.order), PHONE_ORDER_MAX)}


def _result(recipe: Any) -> dict[str, Any]:
    recipe_id = recipe.recipe_id if isinstance(recipe, VideoRecipe) else recipe.profile_id
    return {"recipe": {"id": recipe_id, "revision": recipe.revision}, "name": recipe.name}


class RecipeHandler(ControlHandler):
    """``service`` gives the ``GenerationProfileService`` (the app's own unless a test names one)."""

    def __init__(self, service: Callable[[ControlContext], Any] = _service) -> None:
        self._service = service

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        def source(pages: Callable[[Any], tuple[Any, ...]], **gate: str) -> SectionSource:
            # RC-0: a write of the profile directory by any writer (the phone's control, the desktop, Motion ideas)
            # makes the section due: it is built on the next sync cycle, not up to 30 s later. Each source
            # remembers the change count it last built from.
            built: list[int | None] = [None]

            def token() -> int | None:
                try:
                    return library_for(self._service(context)).token
                except ActionRefused:
                    return None

            def build() -> tuple[Any, ...]:
                built[0] = token()
                try:
                    service = self._service(context)
                except ActionRefused:
                    return ()  # no app (a test, or the gateway's own tools): nothing to publish
                return pages(service)

            def due() -> bool:
                return built[0] is not None and token() != built[0]

            return SectionSource(build, build_every=30.0, due=due, **gate)

        def forms() -> tuple[Any, ...]:
            found = []
            # The clips' first: they are what a new recipe is made from.
            for target in sorted(LABELS, key=lambda name: name not in CLIP_TARGETS):
                if target == DESKTOP_TARGET:
                    continue
                try:
                    found.append(_descriptor_set(context, target, {}))
                except ActionRefused:
                    continue  # a form this PC cannot check now
            return (forms_section(found),)

        return (
            source(lambda service: (recipes_section(service),), without=EDITOR_FEATURE),
            source(recipe_pages, feature=EDITOR_FEATURE),
            SectionSource(forms, build_every=60.0, feature=EDITOR_FEATURE),
        )

    def done_before(self, context: ControlContext, receipt_id: str) -> Mapping[str, Any] | None:
        """A save, a delete or an order already written: answered, not refused as out of date (any revision, the
        archive marker and the last orders' receipts are looked in)."""

        service = self._service(context)
        saved = _by_receipt(service, receipt_id)
        if saved is not None:
            return _result(saved)
        deleted = _deleted_by_receipt(service, receipt_id)
        if deleted is not None:
            return deleted
        order = library_for(service).order_receipted(receipt_id)
        return _ordered_result(order) if order is not None else None

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        service = self._service(context)
        try:
            if request.control == "recipe_delete":
                return self._delete(service, request)
            if request.settings or request.recipe is not None:
                raise ActionRefused("setting_unknown")  # a recipe's values are its own ``values``
            if request.control == "recipe_order":
                return self._order(service, request)
            return self._save(context, service, request)
        except SettingError as error:
            raise ActionRefused(error.code) from error

    # -- delete ----------------------------------------------------------------------------------------------------

    def _delete(self, service: Any, request: ControlRequest) -> CompiledAction:
        recipe_id = str(request.target.get("recipe") or "")
        recipe = find_recipe(service, recipe_id)
        if recipe is None:
            raise ActionRefused(
                "operation_unsupported" if _read_only(service, recipe_id) else "choice_unavailable"
            )
        image = not isinstance(recipe, VideoRecipe)

        def apply(receipt_id: str) -> Mapping[str, Any]:
            done = _deleted_by_receipt(service, receipt_id)
            if done is not None:
                return done
            try:
                if image:
                    if not service.delete_custom(recipe_id, surface="phone", receipt=receipt_id):
                        raise ActionRefused("choice_unavailable")
                else:
                    library_for(service).delete(
                        recipe_id,
                        expected_revision=recipe.revision,
                        surface="phone",
                        receipt=receipt_id,
                    )
            except RecipeChanged as error:
                raise ActionRefused("settings_stale") from error  # edited since the phone asked
            except RecipeGone as error:
                raise ActionRefused("choice_unavailable") from error
            except ProfileStoreError as error:
                raise ActionRefused("compile_failed") from error
            return {"recipe": {"id": recipe_id, "revision": recipe.revision}, "deleted": True}

        lines = [
            f"Deletes the recipe “{recipe.name}”.",
            "What was made with it keeps its own settings.",
            "It is kept in the recipe archive on the PC and can be restored there.",
        ]
        if image:
            lines.append("It also leaves the desktop's model picker.")
        return CompiledAction(
            (),
            tuple(lines),
            (),
            ("recipe_delete", recipe_id, str(recipe.revision)),
            reprocess=False,
            kind="followup",
            title="Delete recipe",
            apply=apply,
        )

    # -- order -----------------------------------------------------------------------------------------------------

    def _order(self, service: Any, request: ControlRequest) -> CompiledAction:
        seen = request.params.get("order_revision")
        if request.target.get("recipe") is not None or type(seen) is not int or seen < 0:
            raise ActionRefused("setting_invalid")
        try:
            wanted = clean_order(request.params.get("order"), PHONE_ORDER_MAX)
        except ProfileError as error:
            raise ActionRefused("setting_invalid") from error
        current = load_order(service.store)
        if seen != current.revision:
            raise ActionRefused("settings_stale")  # ordered elsewhere since this phone looked
        known = recipe_ids(service)
        kept = tuple(recipe_id for recipe_id in wanted if recipe_id in known)
        if not kept:
            raise ActionRefused("choice_unavailable")
        # RC-1: what the phone sent goes into the slots those recipes hold; the rest keeps its place.
        if merge_order(library_for(service).display_order(), kept) == current.order:
            raise ActionRefused("no_change")

        def apply(receipt_id: str) -> Mapping[str, Any]:
            try:
                now = library_for(service).reorder_slots(
                    kept, seen, surface="phone", receipt=receipt_id
                )
            except RecipeChanged as error:
                raise ActionRefused("settings_stale") from error
            except RecipeInvalid as error:
                raise ActionRefused(error.code) from error
            except ProfileStoreError as error:
                raise ActionRefused("compile_failed") from error
            return _ordered_result(now)

        return CompiledAction(
            (),
            (f"Saves the order of {len(kept)} recipes.",),
            (),
            ("recipe_order", str(seen), *kept),
            reprocess=False,
            kind="followup",
            title="Order recipes",
            apply=apply,
        )

    # -- save ------------------------------------------------------------------------------------------------------

    def _save(
        self, context: ControlContext, service: Any, request: ControlRequest
    ) -> CompiledAction:
        params = request.params
        name = recipe_name(params.get("name"))
        target = params.get("for")
        sent = params.get("values")
        if not isinstance(target, str) or not isinstance(sent, Mapping):
            raise ActionRefused("setting_invalid")
        recipe_id = request.target.get("recipe")
        existing = None
        if recipe_id is not None:
            existing = find_recipe(service, str(recipe_id))
            if existing is None:
                raise ActionRefused(
                    "operation_unsupported"
                    if _read_only(service, str(recipe_id))
                    else "choice_unavailable"
                )
            if _target_of(existing) != target:
                raise ActionRefused("setting_invalid")  # a recipe keeps the form it was saved for
        revision, copy_of = params.get("revision"), params.get("copy_of")
        source = None
        if revision is not None:
            if type(revision) is not int or existing is None:
                raise ActionRefused("setting_invalid")
            if existing.revision != revision:
                raise ActionRefused("settings_stale")  # changed since the editor opened it
        if copy_of is not None:
            if not isinstance(copy_of, str) or recipe_id is not None:
                raise ActionRefused("setting_invalid")
            source = find_recipe(service, copy_of)
            if source is None:
                raise ActionRefused("choice_unavailable")
            if _target_of(source) != target:
                raise ActionRefused("setting_invalid")
        #: The editor sends the whole recipe: what it leaves out is not kept.
        whole = revision is not None or copy_of is not None
        spec: dict[str, Any]
        if target == DESKTOP_TARGET:
            # A profile saved in the desktop's model picker: the phone has no form for it, so only its name changes.
            if existing is None or sent:
                raise ActionRefused("setting_unknown")
            spec = {
                "settings_version": 1,
                "settings": [{"key": k, "label": k} for k in _values_of(existing)],
            }
            sent = _values_of(existing)
        else:
            spec = _descriptor_set(context, target, sent)
        keys = {s["key"] for s in spec["settings"]}
        base: dict[str, Any] = {}
        model = engine_note = ""
        if "item" in params:
            path = _item_file(context, params["item"])
            if target in CLIP_TARGETS:
                if path.suffix.lower() not in _VIDEO_SUFFIXES:
                    raise ActionRefused("operation_unsupported")
                base = _clip(context, path)
            else:
                if path.suffix.lower() in _VIDEO_SUFFIXES:
                    raise ActionRefused("not_an_image")
                base, model, engine_note = _picture(context, path, target)
        if isinstance(source, GenerationProfile) and not model:
            model = source.model.display_name
        by_name = False
        if existing is None and target != DESKTOP_TARGET:
            existing = _named(service, name, target, model)
            if existing is not None:
                by_name = True
                recipe_id = (
                    existing.recipe_id if isinstance(existing, VideoRecipe) else existing.profile_id
                )
        if "item" not in params and existing is not None and not whole:
            base = _values_of(existing)
        clip = target in CLIP_TARGETS
        warnings: tuple[str, ...] = ()
        if clip:
            # RC-0: a key the form no longer has, and a value the PC no longer offers, stay as the recipe holds them
            # unless they are being changed; a rename or an edit never loses them.
            previous = _values_of(existing) if existing is not None else {}
            from_item = {key: value for key, value in base.items() if key in keys}
            merged = {
                **(base if existing is not None and "item" not in params else from_item),
                **sent,
            }
            if any(key not in keys and previous.get(key, object()) != sent[key] for key in sent):
                raise ActionRefused("setting_unknown")
            try:
                checked = check_against(spec, merged, previous, request.settings_version)
            except SettingError as error:
                raise ActionRefused(error.code) from error
            outcome = SettingsOutcome(
                {key: value for key, value in checked.values.items() if key not in _NEVER_SAVED},
                checked.clamped,
            )
            warnings = checked.warnings
        else:
            merged = {key: value for key, value in {**base, **dict(sent)}.items() if key in keys}
            unknown = set(sent) - keys
            if unknown:
                raise ActionRefused("setting_unknown")
            if target == DESKTOP_TARGET:
                outcome = SettingsOutcome(merged)
            else:
                outcome = validate_settings(spec, merged, request.settings_version)
        values = {key: value for key, value in outcome.values.items() if key not in _NEVER_SAVED}
        if target == "rerun_clip" and merged.get("seed") == "keep":
            values["seed"] = "keep"  # the sheet's "Same as this clip"
        if not values:
            raise ActionRefused("no_change")
        if clip and _helper_part(values) != _helper_part(previous):
            recipe_forms.check_helpers(target, values)
        if clip:
            # A copy keeps the file its recipe was held to; the phone is never sent the hash.
            held = previous or (_values_of(source) if source is not None else {})
            values = recipe_forms.settle_ltx_lora(target, values, merged, held)
        version = int(spec.get("settings_version") or 1)
        if not clip:
            if isinstance(existing, GenerationProfile):
                model = (
                    existing.model.display_name
                )  # a recipe stays with its model, whatever picture is named
                engine_note = ""
            if not model:
                raise ActionRefused("operation_unsupported")  # an image recipe belongs to one model
        label = LABELS[target] + ("" if clip else f" · {model_label(model)}")
        lines = [
            (
                f"Renames “{existing.name}” to “{name}”."
                if existing is not None and existing.name != name and not by_name
                else f"Copies “{source.name}” as “{name}” for {label}."
                if source is not None and existing is None
                else f"{'Updates' if existing is not None else 'Saves'} “{name}” for {label}."
            ),
            *_saves_lines(spec, clip_ltx_lora.shown(values)),
        ]
        if outcome.clamped:
            lines.append("Kept within the PC's limits: " + ", ".join(sorted(outcome.clamped)) + ".")
        lines.extend(warnings)
        if engine_note:
            lines.append(engine_note)
        lines.append(
            "Kept on the PC beside the desktop's profiles."
            if clip
            else "Shared with the desktop: it is a Custom profile in the model picker."
        )
        identity = (
            "recipe_save",
            str(recipe_id or ""),
            str(existing.revision) if existing is not None else "",
            str(copy_of or ""),
            "whole" if whole else "",
            target,
            model,
            name,
            json.dumps(values, sort_keys=True),
        )
        apply = self._applier(
            service,
            name,
            target,
            values,
            version,
            str(recipe_id or "") or None,
            model,
            existing.revision if existing is not None else None,
        )
        return CompiledAction(
            (),
            tuple(lines),
            (),
            identity,
            reprocess=False,
            kind="followup",
            title="Save recipe" if existing is None else "Update recipe",
            apply=apply,
            settings_version=version,
        )

    def _applier(
        self,
        service: Any,
        name: str,
        target: str,
        values: Mapping[str, Any],
        version: int,
        recipe_id: str | None,
        model: str,
        expected_revision: int | None,
    ) -> Callable[[str], Mapping[str, Any]]:
        def apply(receipt_id: str) -> Mapping[str, Any]:
            done = _by_receipt(service, receipt_id)
            if done is not None:
                return _result(done)
            origin = {
                "surface": "phone",
                "for": target,
                "settings_version": version,
                "receipt": receipt_id,
            }
            try:
                if target in CLIP_TARGETS:
                    saved = library_for(service).save(
                        name,
                        target,
                        values,
                        expected_revision=expected_revision,
                        recipe_id=recipe_id,
                        surface="phone",
                        receipt=receipt_id,
                        settings_version=version,
                        provenance={"for": target, "settings_version": version},
                    )
                else:
                    profile_part = (
                        {PROFILE_KEYS[k]: v for k, v in values.items() if k in PROFILE_KEYS}
                        if target in PROFILE_TARGETS
                        else {}
                    )
                    mapped = {k for k in values if k in PROFILE_KEYS} if profile_part else set()
                    saved = service.save_custom(
                        name,
                        model,
                        profile_part,
                        update_ref=ProfileRef(KIND_CUSTOM, recipe_id) if recipe_id else None,
                        phone_values={k: v for k, v in values.items() if k not in mapped},
                        provenance=origin,
                        select=False,
                        expected_revision=expected_revision,
                    )
            except RecipeChanged as error:
                raise ActionRefused(
                    "settings_stale"
                ) from error  # saved by someone else since this was prepared
            except RecipeGone as error:
                raise ActionRefused(
                    "choice_unavailable"
                ) from error  # deleted since: never brought back
            except (ProfileError, RecipeInvalid) as error:
                raise ActionRefused("setting_invalid") from error
            except ProfileStoreError as error:
                raise ActionRefused("compile_failed") from error
            return _result(saved)

        return apply


def with_reference(
    context: ControlContext, recipe: tuple[str, int], compiled: CompiledAction
) -> CompiledAction:
    """An action's summary with the recipe it was filled from, resolved again now (design 6).

    The values are the ones the phone sent (from the revision it applied); this says which recipe that was and whether
    it has changed since, and marks the changed settings it holds ``from_recipe``.
    """

    recipe_id, revision = recipe
    try:
        service = _service(context)
        latest = find_recipe(service, recipe_id)
        used = find_recipe(service, recipe_id, revision) if latest is not None else None
    except Exception as error:  # noqa: BLE001 - provenance only; the action does not depend on it
        log.debug("A recipe named by a phone request could not be read (%s)", type(error).__name__)
        return compiled
    if latest is None:
        line = "The recipe used is no longer on the PC; the values sent are used."
    elif used is None:
        line = f"From recipe “{latest.name}”; the version applied is gone, so the values sent are used."
    elif latest.revision != revision:
        line = f"From recipe “{used.name}”, as applied (it has been changed since)."
    else:
        line = f"From recipe “{used.name}”."
    held = _values_of(used) if used is not None else {}
    changes = tuple(
        {**change, "note": "from_recipe"}
        if change.get("key") in held and not change.get("note")
        else change
        for change in compiled.changes
    )
    lines = (*compiled.lines[:1], line, *compiled.lines[1:])
    return replace(compiled, lines=lines, changes=changes)


HANDLER = RecipeHandler()

__all__ = ["HANDLER", "RecipeHandler", "find_recipe", "recipe_name", "with_reference"]
