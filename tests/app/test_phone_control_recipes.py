"""PHONE-CONTROL P5 (CTL-RECIPES) on the PC: ``recipe_save``, ``recipe_delete`` and the ``recipes`` section.

Hermetic: a real ``GenerationProfileService`` over a temporary store, a published picture in a temporary output folder
with a small ledger, and ``GatewayActions`` for the steps. Nothing is queued: a recipe control queues no job.
"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from src.app.phone_control import recipes
from src.app.phone_control.plan import ActionRefused, CompiledAction, ControlContext
from src.app.phone_control.recipes import RecipeHandler, with_reference
from src.app.phone_control.sections import SectionPublisher
from src.app.phone_control.sections_recipes import recipes_section
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.contract import (
    KIND_CUSTOM,
    KIND_LEARNING,
    GenerationProfile,
    ModelIdentity,
    ProfileError,
    ProfileRef,
)
from src.generation_profiles.identity import ModelIdentityResolver
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.helpers.review_gateway_fakes import validate_def

MODEL = "juggernautXL_v9.safetensors"
SAMPLERS = ("DPM++ 2M", "Euler a")
#: What the picture's own metadata says it was made with (an img2img rework of it).
RECORDED = {
    "stage_manifest": {
        "stage": "img2img",
        "model": MODEL,
        "config": {
            "denoising_strength": 0.35,
            "cfg_scale": 6.0,
            "steps": 28,
            "sampler_name": "Euler a",
        },
        "seeds": {"final_seed": 1234},
    }
}


class Ledger:
    def __init__(self, rel_path: str, sha256: str) -> None:
        self.rows = {"lib-1": {"state": "published", "sha256": sha256, "rel_path": rel_path}}

    def published(self, library_id):
        return self.rows.get(library_id)

    def file_digest(self, library_id, sha256):
        return sha256


class Host:
    def __init__(self, recorded=RECORDED) -> None:
        self.recorded = recorded

    def gateway_samplers(self):
        return SAMPLERS

    def gateway_recorded(self, path):
        return dict(self.recorded)


@pytest.fixture
def service(tmp_path):
    return GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )


@pytest.fixture
def picture(tmp_path):
    root = tmp_path / "output"
    root.mkdir()
    path = root / "pic.png"
    Image.new("RGB", (32, 32), "#335577").save(path)
    return root, path, hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def context(picture):
    root, path, digest = picture
    return ControlContext(host=Host(), output_root=root, ledger=Ledger(path.name, digest))


def _handler(service) -> RecipeHandler:
    return RecipeHandler(service=lambda _context: service)


def _save(name="Soft skin", target=None, **params) -> ControlRequest:
    return ControlRequest(
        "recipe_save", "prepare", {"recipe": target}, {"name": name, **params}, settings_version=1
    )


def _delete(recipe_id: str) -> ControlRequest:
    return ControlRequest("recipe_delete", "prepare", {"recipe": recipe_id}, {})


def _item(picture) -> dict:
    return {"library_id": "lib-1", "sha256": picture[2]}


def _compile(handler, context, request) -> CompiledAction:
    return handler.compile(context, request, None, lambda: 7)


# -- saving ------------------------------------------------------------------------------------------------------------


def test_a_form_saved_with_its_picture_is_a_custom_profile_of_that_model(service, context, picture):
    handler = _handler(service)
    compiled = _compile(
        handler,
        context,
        _save(**{"for": "another_model", "values": {"denoise": 0.45}, "item": _item(picture)}),
    )

    assert compiled.records == () and compiled.apply is not None
    assert compiled.lines[0] == f"Saves “Soft skin” for Rework · {MODEL}."
    assert compiled.lines[1] == "Saves: Denoise 0.45, CFG 6.0, Steps 28, Sampler Euler a."
    result = compiled.apply("receipt-1")

    [profile] = service.store.list_latest(KIND_CUSTOM)
    assert result == {"recipe": {"id": profile.profile_id, "revision": 1}, "name": "Soft skin"}
    # Base Generation values are profile settings the desktop's picker applies; the rest are the phone's own.
    assert profile.settings == {"cfg_scale": 6.0, "steps": 28, "sampler_name": "Euler a"}
    assert profile.phone_values == {"denoise": 0.45}
    assert profile.model.display_name == MODEL
    assert profile.provenance == {
        "surface": "phone",
        "for": "another_model",
        "settings_version": 1,
        "receipt": "receipt-1",
        "owner": "operator",
    }
    # The seed is the picture's own and is never saved; nor does saving change what the desktop has selected.
    assert "seed" not in profile.phone_values
    assert service._selected == {}


def test_applying_twice_by_the_same_receipt_writes_one_revision(service, context, picture):
    compiled = _compile(
        _handler(service),
        context,
        _save(**{"for": "fix_face", "values": {"ad_denoise": 0.4}, "item": _item(picture)}),
    )
    first = compiled.apply("receipt-9")
    again = compiled.apply("receipt-9")

    assert first == again
    [profile] = service.store.list_latest(KIND_CUSTOM)
    assert service.store.revisions(KIND_CUSTOM, profile.profile_id)[-1].revision == 1
    assert profile.settings == {} and profile.phone_values == {"ad_denoise": 0.4}


def test_a_value_outside_its_bounds_is_kept_within_them_and_said(service, context, picture):
    compiled = _compile(
        _handler(service),
        context,
        _save(**{"for": "another_model", "values": {"steps": 500}, "item": _item(picture)}),
    )

    assert "Steps 80" in compiled.lines[1]
    assert any(line.startswith("Kept within the PC's limits: steps") for line in compiled.lines)


@pytest.mark.parametrize(
    "params, detail",
    [
        ({"for": "another_model", "values": {"nope": 1}}, "setting_unknown"),
        ({"for": "another_model", "values": {"sampler": "Not a sampler"}}, "setting_invalid"),
        ({"for": "not_a_form", "values": {"denoise": 0.4}}, "setting_unknown"),
        ({"for": "another_model", "values": {}}, "no_change"),
        # An image recipe belongs to one model: without a picture the PC does not know which.
        ({"for": "another_model", "values": {"denoise": 0.4}}, "operation_unsupported"),
    ],
)
def test_what_a_recipe_may_not_hold_is_refused(service, context, params, detail):
    with pytest.raises(ActionRefused) as refused:
        _compile(_handler(service), context, _save(**params))
    assert refused.value.detail == detail


@pytest.mark.parametrize("name", ["", " " * 3, "a/b", "a\\b", "x" * 61, "tab\there"])
def test_a_recipe_name_is_short_plain_text(name):
    with pytest.raises(ActionRefused) as refused:
        recipes.recipe_name(name)
    assert refused.value.detail == "setting_invalid"


def test_a_tick_is_never_saved_in_a_clip_recipe(service, context):
    handler = _handler(service)
    with pytest.raises(ActionRefused) as refused:
        _compile(
            handler,
            context,
            _save(**{"for": "make_video", "values": {"licence_attestation": True}}),
        )
    assert refused.value.detail == "setting_unknown"

    compiled = _compile(
        handler,
        context,
        _save(
            "Slow walk",
            **{"for": "make_video", "values": {"preset": "walk", "motion": "she walks"}},
        ),
    )
    assert compiled.lines[0] == "Saves “Slow walk” for Make a clip."
    compiled.apply("receipt-c")

    [clip] = service.video_recipes.list_latest()
    assert (clip.target, dict(clip.values)) == (
        "make_video",
        {"preset": "walk", "motion": "she walks"},
    )
    assert clip.recipe_id.startswith("clip-") and clip.provenance["surface"] == "phone"
    # It is kept beside the Custom profiles, not among them: the desktop's picker never reads it as a profile.
    assert service.store.list_latest(KIND_CUSTOM) == [] and service.store.diagnostics == []


def test_saving_again_makes_the_next_revision_and_keeps_the_one_before(service, context, picture):
    handler = _handler(service)
    _compile(
        handler,
        context,
        _save(**{"for": "another_model", "values": {"denoise": 0.45}, "item": _item(picture)}),
    ).apply("r1")
    [first] = service.store.list_latest(KIND_CUSTOM)

    renamed = _compile(
        handler,
        context,
        _save("Softer", first.profile_id, **{"for": "another_model", "values": {}}),
    )
    assert renamed.lines[0] == "Renames “Soft skin” to “Softer”."
    renamed.apply("r2")

    history = service.store.revisions(KIND_CUSTOM, first.profile_id)
    assert [(p.revision, p.name) for p in history] == [(1, "Soft skin"), (2, "Softer")]
    assert history[0].to_dict() == first.to_dict()  # revision 1 is unchanged
    assert history[1].phone_values == {"denoise": 0.45} and history[1].model.key == first.model.key


def test_a_name_already_saved_for_that_form_saves_its_next_revision(service, context, picture):
    """P5: a recipe is changed only as its next revision; a second recipe of the same name is never made (owner
    report, 2026-11-29)."""

    handler = _handler(service)
    walk = {"for": "make_video", "values": {"preset": "walk"}}
    _compile(handler, context, _save("Slow walk", **walk)).apply("r1")
    [first] = service.video_recipes.list_latest()

    again = _compile(
        handler,
        context,
        _save(" slow  WALK ", **{"for": "make_video", "values": {"motion": "she walks"}}),
    )
    assert again.title == "Update recipe"
    assert again.lines[0] == "Updates “slow WALK” for Make a clip."
    assert again.apply("r2") == {
        "recipe": {"id": first.recipe_id, "revision": 2},
        "name": "slow WALK",
    }
    history = service.video_recipes.revisions(first.recipe_id)
    assert [(r.revision, dict(r.values)) for r in history] == [
        (1, {"preset": "walk"}),
        (2, {"preset": "walk", "motion": "she walks"}),
    ]
    assert len(service.video_recipes.list_latest()) == 1

    # Another form's recipe of that name is another recipe.
    _compile(
        handler, context, _save("Slow walk", **{"for": "rerun_clip", "values": {"preset": "walk"}})
    ).apply("r3")
    assert sorted(r.target for r in service.video_recipes.list_latest()) == [
        "make_video",
        "rerun_clip",
    ]

    # An image recipe of that name for the same form and model is its next revision too.
    face = {"for": "fix_face", "values": {"ad_cfg": 6.0}, "item": _item(picture)}
    _compile(handler, context, _save("Soft face", **face)).apply("r4")
    [image] = service.store.list_latest(KIND_CUSTOM)
    updated = _compile(
        handler,
        context,
        _save("Soft face", **{**face, "values": {"ad_cfg": 7.0}}),
    )
    assert updated.lines[0] == f"Updates “Soft face” for Fix face · {MODEL}."
    assert updated.apply("r5")["recipe"] == {"id": image.profile_id, "revision": 2}
    assert len(service.store.list_latest(KIND_CUSTOM)) == 1


def test_a_saved_recipe_is_sent_to_the_phone_on_the_next_sync_cycle(service, context):
    """The recipes section is rebuilt after a save or delete, not only every 30 s, so the phone lists it at once."""

    handler = _handler(service)
    source = handler.section_sources(ControlContext())[0]  # the older gateway's list
    sent: list[dict] = []
    client = SimpleNamespace(
        send_catalog_section=lambda name, payload: sent.append(payload["body"]) or True
    )
    publisher = SectionPublisher((source,))
    publisher.step(client, 0.0)
    assert sent == [{"recipes": []}]

    _compile(
        handler, context, _save("Slow walk", **{"for": "make_video", "values": {"preset": "walk"}})
    ).apply("r1")
    publisher.step(client, 5.0)
    assert [entry["name"] for entry in sent[-1]["recipes"]] == ["Slow walk"]

    [clip] = service.video_recipes.list_latest()
    handler.compile(context, _delete(clip.recipe_id), None, lambda: 7).apply("r2")
    publisher.step(client, 10.0)
    assert sent[-1] == {"recipes": []}
    publisher.step(client, 15.0)  # nothing changed since: not built again before it is due
    assert len(sent) == 3


def test_a_recipe_keeps_the_form_it_was_saved_for(service, context, picture):
    handler = _handler(service)
    _compile(
        handler,
        context,
        _save(**{"for": "fix_face", "values": {"ad_cfg": 6.0}, "item": _item(picture)}),
    ).apply("r1")
    [first] = service.store.list_latest(KIND_CUSTOM)

    with pytest.raises(ActionRefused) as refused:
        _compile(
            handler, context, _save("x", first.profile_id, **{"for": "fix_hands", "values": {}})
        )
    assert refused.value.detail == "setting_invalid"


def test_a_changed_picture_is_refused(service, context, picture):
    root, path, _digest = picture
    Image.new("RGB", (32, 32), "#000000").save(path)
    with pytest.raises(ActionRefused) as refused:
        _compile(
            _handler(service),
            context,
            _save(**{"for": "another_model", "values": {}, "item": _item(picture)}),
        )
    assert refused.value.detail == "source_changed"


def test_a_desktop_profile_may_be_renamed_but_not_changed_from_the_phone(service, context):
    saved = service.save_custom("Desk", MODEL, {"steps": 25, "cfg_scale": 5.0})
    handler = _handler(service)

    with pytest.raises(ActionRefused):
        _compile(
            handler,
            context,
            _save("Desk 2", saved.profile_id, **{"for": "txt2img", "values": {"steps": 9}}),
        )
    _compile(
        handler, context, _save("Desk 2", saved.profile_id, **{"for": "txt2img", "values": {}})
    ).apply("r1")

    latest = service.store.load(ProfileRef(KIND_CUSTOM, saved.profile_id))
    assert (latest.revision, latest.name, dict(latest.settings)) == (
        2,
        "Desk 2",
        {"steps": 25, "cfg_scale": 5.0},
    )


# -- deleting ----------------------------------------------------------------------------------------------------------


def test_delete_removes_the_operators_recipe_only(service, context):
    saved = service.save_custom("Desk", MODEL, {"steps": 25})
    handler = _handler(service)

    compiled = _compile(handler, context, _delete(saved.profile_id))
    assert compiled.lines[0] == "Deletes the recipe “Desk”."
    assert compiled.apply("r1") == {
        "recipe": {"id": saved.profile_id, "revision": 1},
        "deleted": True,
    }
    assert service.store.list_latest(KIND_CUSTOM) == []

    with pytest.raises(ActionRefused) as gone:
        _compile(handler, context, _delete(saved.profile_id))
    assert gone.value.detail == "choice_unavailable"


def test_a_learning_profile_is_read_only(service, context):
    learned = GenerationProfile(
        profile_id="learning-sdxl",
        revision=1,
        kind=KIND_LEARNING,
        name="Learned",
        model=ModelIdentity("model", "model:unknown:x", "unknown", "x.safetensors", model_key="x"),
        settings={"steps": 20},
        provenance={"runs": 3},
    )
    service.store.publish_learning_profile(learned)

    with pytest.raises(ActionRefused) as refused:
        _compile(_handler(service), context, _delete("learning-sdxl"))
    assert refused.value.detail == "operation_unsupported"
    with pytest.raises(ActionRefused) as refused:
        _compile(
            _handler(service),
            context,
            _save("x", "learning-sdxl", **{"for": "txt2img", "values": {}}),
        )
    assert refused.value.detail == "operation_unsupported"


def test_a_clip_recipe_is_deleted_from_its_own_folder(service, context):
    clip = service.video_recipes.save("Walk", "rerun_clip", {"preset": "walk"})
    _compile(_handler(service), context, _delete(clip.recipe_id)).apply("r1")
    assert service.video_recipes.list_latest() == []


# -- the section -------------------------------------------------------------------------------------------------------


def test_the_section_lists_every_recipe_in_the_phones_terms(service):
    service.save_custom(
        "Desk", f"models\\{MODEL} [abc]", {"steps": 25, "cfg_scale": 5.0, "sampler_name": "Euler a"}
    )
    service.video_recipes.save("Walk", "make_video", {"preset": "walk", "duration_seconds": 3.1})

    section = recipes_section(service)
    validate_def(section.body, "section_body_recipes")
    desk, walk = sorted(section.body["recipes"], key=lambda entry: entry["kind"] == "clip")

    assert desk["kind"] == "image" and desk["source"] == "desktop" and desk["target"] == "txt2img"
    assert desk["values"] == {"steps": 25, "cfg": 5.0, "sampler": "Euler a"}
    assert desk["model_label"] == MODEL and "prompt_edit" in desk["applies"]
    assert walk["applies"] == ["make_video", "rerun_clip"] and "model_label" not in walk
    assert "\\" not in json.dumps(section.body)


def test_a_desktop_profiles_odd_name_never_stops_the_section(service):
    service.save_custom(
        "Odd\x01name/with\\slash", "C:\\models\\x\x02y.safetensors [ab]", {"steps": 20}
    )

    section = recipes_section(service)
    validate_def(section.body, "section_body_recipes")
    [entry] = section.body["recipes"]
    assert entry["name"] == "Odd name with slash"
    assert entry["model_label"] == "x y.safetensors"


def test_the_section_keeps_its_bounds(service):
    for n in range(205):
        service.video_recipes.save(f"Clip {n}", "make_video", {"prompt": "x" * 300})

    section = recipes_section(service)
    assert section.truncated and len(section.body["recipes"]) <= 200
    assert len(encode_json(section.body)) <= 60 * 1024


def test_the_handler_publishes_nothing_without_the_app():
    source = RecipeHandler().section_sources(ControlContext())[0]
    assert tuple(source.build()) == ()


# -- the profile schema stays additive ----------------------------------------------------------------------------------


def test_phone_values_are_additive_to_profile_schema_one(service):
    plain = service.save_custom("Desk", MODEL, {"steps": 25})
    assert "phone_values" not in plain.to_dict()  # a desktop profile is written exactly as before

    phone = service.save_custom(
        "Phone", MODEL, {"steps": 25}, phone_values={"denoise": 0.4}, select=False
    )
    stored = json.loads(
        next((service.store.root / "profiles" / "custom" / phone.profile_id).iterdir()).read_text()
    )
    assert stored["schema_version"] == 1 and stored["phone_values"] == {"denoise": 0.4}
    # A reader that predates the key ignores it.
    older = {key: value for key, value in stored.items() if key != "phone_values"}
    assert GenerationProfile.from_dict(older).settings == {"steps": 25}

    with pytest.raises(ProfileError):
        GenerationProfile.from_dict({**stored, "phone_values": {"a b": 1}})


# -- through the steps -------------------------------------------------------------------------------------------------


def test_prepare_then_confirm_saves_once_and_says_so(tmp_path, service, context):
    env = ControlEnv(
        tmp_path / "env",
        controls={"recipe_save": _handler(service), "recipe_delete": _handler(service)},
    )
    env.pair()
    try:
        prepared = env.control(
            "recipe_save",
            {"recipe": None},
            name="Slow walk",
            **{"for": "make_video", "values": {"preset": "walk"}, "settings_version": 1},
        )
        summary = _summary(env.answer(prepared))
        assert (summary["title"], summary["job_count"], summary["queue_position"]) == (
            "Save recipe",
            0,
            "none",
        )

        ack = env.answer(env.confirm_control(prepared, summary["revision"]))
        validate_def(ack, "acknowledgement")
        [clip] = service.video_recipes.list_latest()
        assert ack["receipt"]["result"]["recipe_save"] == {
            "recipe": {"id": clip.recipe_id, "revision": 1},
            "name": "Slow walk",
        }
        again = env.answer(env.confirm_control(prepared, summary["revision"]))
        assert again["outcome"] == "duplicate" and len(service.video_recipes.list_latest()) == 1
        assert env.submitted == []
    finally:
        env.close()


# -- a recipe named on an action -----------------------------------------------------------------------------------------


def _action(changes) -> CompiledAction:
    return CompiledAction(
        (),
        ("Reworks this picture.", "Joins the end."),
        (),
        ("x",),
        False,
        "followup",
        changes=changes,
    )


def test_an_action_says_which_recipe_filled_it(service):
    saved = service.save_custom(
        "Soft", MODEL, {"steps": 30}, phone_values={"denoise": 0.45}, select=False
    )
    app = SimpleNamespace(generation_profiles=SimpleNamespace(service=service))
    changes = (
        {"key": "denoise", "label": "Denoise", "from": "0.3", "to": "0.45"},
        {"key": "cfg", "label": "CFG", "from": "7", "to": "5"},
    )

    found = with_reference(ControlContext(app=app), (saved.profile_id, 1), _action(changes))

    assert found.lines == ("Reworks this picture.", "From recipe “Soft”.", "Joins the end.")
    assert [change.get("note") for change in found.changes] == ["from_recipe", None]

    service.save_custom(
        "Soft",
        MODEL,
        {"steps": 31},
        update_ref=ProfileRef(KIND_CUSTOM, saved.profile_id),
        select=False,
    )
    changed = with_reference(ControlContext(app=app), (saved.profile_id, 1), _action(()))
    assert changed.lines[1] == "From recipe “Soft”, as applied (it has been changed since)."

    service.delete_custom(saved.profile_id)
    gone = with_reference(ControlContext(app=app), (saved.profile_id, 1), _action(()))
    assert gone.lines[1] == "The recipe used is no longer on the PC; the values sent are used."


def test_an_action_without_the_app_is_left_as_it_was():
    compiled = _action(())
    assert with_reference(ControlContext(), ("custom-x", 1), compiled) is compiled
