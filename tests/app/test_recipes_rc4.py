"""RECIPES-3 RC-4 on the PC: the ``continue_clip`` recipe form holds ``smooth`` (settings set version 2), an older phone's
version 1 is still answered, and a rename that names its revision is refused when the recipe changed (G9).

Hermetic: the real profile service over a temporary store and the real control steps, as ``test_recipes_2.py``.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from src.app.phone_control import recipe_forms
from src.app.phone_control.clip_sets import RECIPE_FORM_VERSION, SETTINGS_VERSION
from src.app.phone_control.plan import ActionRefused
from src.app.review_gateway_protocol import ControlRequest
from src.generation_profiles.contract import KIND_CUSTOM, ProfileRef
from tests.app import test_phone_control_recipes as saved
from tests.app.test_phone_control_recipes import MODEL, _compile, _handler

context, picture, service = saved.context, saved.picture, saved.service  # the P5 fixtures


def _save(name: str, recipe: str | None, version: int, **params: Any) -> ControlRequest:
    return ControlRequest(
        "recipe_save",
        "prepare",
        {"recipe": recipe},
        {"name": name, **params},
        settings_version=version,
    )


def _apply(service, context, request: ControlRequest) -> Any:
    return _compile(_handler(service), context, request).apply(uuid.uuid4().hex)


def test_the_continue_recipe_form_has_smooth_and_only_it_is_version_two() -> None:
    # The action sets stay at 1: raising them would tell a version-1 phone that unknown keys are tolerated, and
    # ``setting_unknown`` would stop refusing them (PB-2's clip_batch test).
    assert (SETTINGS_VERSION, RECIPE_FORM_VERSION) == (1, 2)
    form = recipe_forms.clip_form("continue_clip")
    assert form is not None and form["settings_version"] == 2
    smooth = next(item for item in form["settings"] if item["key"] == "smooth")
    assert (smooth["kind"], smooth["default"]) == ("toggle", True)
    # Added, nothing removed: the forms of the other clip recipes are as they were, version included.
    for target in ("make_video", "rerun_clip"):
        other = recipe_forms.clip_form(target)
        assert other["settings_version"] == 1
        assert ("smooth" in {item["key"] for item in other["settings"]}) is (target == "make_video")


@pytest.mark.parametrize("version", [1, 2])
def test_a_continue_recipe_keeps_smooth_off_from_a_phone_of_either_version(
    service, context, version
) -> None:
    values = {"prompt": "a harbour", "smooth": False}
    made = _apply(
        service,
        context,
        _save(f"Cut v{version}", None, version, **{"for": "continue_clip", "values": values}),
    )
    recipe = service.video_recipes.load(made["recipe"]["id"])
    assert dict(recipe.values) == values
    assert recipe.settings_version == RECIPE_FORM_VERSION


def test_an_older_phones_unknown_key_is_still_refused_at_its_own_version_only() -> None:
    """A phone that sent a newer set than this PC knows (version 3) has its unknown key refused; the old one (1) is
    answered: the older set's keys are all still here."""

    from src.app.phone_control.validate import SettingError, validate_settings

    found = recipe_forms.clip_form("continue_clip")
    assert validate_settings(found, {"prompt": "x", "smooth": True}, 1).values["smooth"] is True
    with pytest.raises(SettingError):
        validate_settings(found, {"prompt": "x", "no_such_key": 1}, 3)


def test_a_clip_rename_that_names_its_revision_is_refused_once_the_recipe_changed(
    service, context
) -> None:
    first = {"motion": "waves", "prompt": "a lighthouse"}
    made = _apply(service, context, _save("Sea", None, 2, **{"for": "make_video", "values": first}))
    recipe_id = made["recipe"]["id"]
    _apply(  # the desktop (or another phone) edits it: revision 2
        service,
        context,
        _save(
            "Sea",
            recipe_id,
            2,
            **{"for": "make_video", "values": {"motion": "bows"}, "revision": 1},
        ),
    )

    stale = _save("Sea two", recipe_id, 2, **{"for": "make_video", "values": first, "revision": 1})
    with pytest.raises(ActionRefused) as refused:
        _compile(_handler(service), context, stale)
    assert refused.value.detail == "settings_stale"

    now = _save(
        "Sea two",
        recipe_id,
        2,
        **{"for": "make_video", "values": {"motion": "bows"}, "revision": 2},
    )
    _apply(service, context, now)
    latest = service.video_recipes.load(recipe_id)
    assert (latest.revision, latest.name, dict(latest.values)) == (3, "Sea two", {"motion": "bows"})


def test_a_desktop_profile_rename_that_names_its_revision_is_refused_when_stale(
    service, context
) -> None:
    profile = service.save_custom("Desk", MODEL, {"steps": 25, "cfg_scale": 5.0})
    body = {"for": "txt2img", "values": {}}
    _apply(service, context, _save("Desk 2", profile.profile_id, 1, **body, revision=1))
    latest = service.store.load(ProfileRef(KIND_CUSTOM, profile.profile_id))
    assert (latest.revision, latest.name, dict(latest.settings)) == (
        2,
        "Desk 2",
        {"steps": 25, "cfg_scale": 5.0},
    )
    with pytest.raises(ActionRefused) as refused:
        _compile(
            _handler(service), context, _save("Desk 3", profile.profile_id, 1, **body, revision=1)
        )
    assert refused.value.detail == "settings_stale"
