"""MODEL-RECIPE-EXTRAS-PHONE: a recipe's prompt text and LoRAs, edited and switched from the phone."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import run_pack
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.recipe_extras import RecipeExtrasHandler, section_body
from src.app.phone_control.sections import SectionPublisher
from src.app.phone_control.sections_recipes import MAX_SECTION_BYTES
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.controller.recipe_extras_service import ModelSupport, RecipeFit, build_lookup
from src.generation_profiles.contract import KIND_CUSTOM, ProfileRef
from src.generation_profiles.extras import RecipeExtras
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
from src.image_backends.forge_zimage_profile import latest_zimage_profile
from src.utils.lora_scanner import LoRAResource
from tests.app.test_phone_control_flow import ControlEnv, _summary
from tests.app.test_phone_control_packs import compiled, native, site  # noqa: F401 - fixtures
from tests.app.test_phone_control_recipes import MODEL, service  # noqa: F401 - the fixture
from tests.gui_v2.test_lora_menu_fit import _file
from tests.helpers.review_gateway_fakes import validate_def

EXTRAS = RecipeExtras("golden light", "blurry", (("detail", 0.6),))
PACK_MODEL = "sdxl-fixture.safetensors"
PACK_EXTRAS = RecipeExtras("soft rain", "", (("detail", 0.6),))


def _fit(*names: str) -> RecipeFit:
    found = {
        name: LoRAResource(name, Path("/unused") / f"{name}.safetensors", 12, [], "none")
        for name in names
    }
    return RecipeFit(scan=lambda: (found, SimpleNamespace(records_for=lambda _kind: ())))


@pytest.fixture
def world(service):  # noqa: F811 - the imported fixture
    profiles = SimpleNamespace(service=service, recipe_extras_enabled=True)
    saved = service.save_custom("Glow", MODEL, {"steps": 25}, extras=EXTRAS)
    made = SimpleNamespace(
        service=service,
        profiles=profiles,
        context=ControlContext(app=SimpleNamespace(generation_profiles=profiles)),
        handler=RecipeExtrasHandler(_fit("detail", "soft", "sub/odd")),
        saved=saved,
    )
    # Follows `saved`, so a test can put a recipe of its own there.
    made.latest = lambda: service.store.load(ProfileRef(KIND_CUSTOM, made.saved.profile_id))
    return made


def _compile(world, **params) -> Any:
    request = ControlRequest(
        "recipe_extras",
        "prepare",
        {"recipe": world.saved.profile_id},
        {"revision": world.latest().revision, **params},
    )
    return world.handler.compile(world.context, request, None, lambda: 7)


def _refused(world, **params) -> ActionRefused:
    with pytest.raises(ActionRefused) as found:
        _compile(world, **params)
    return found.value


def _section(world) -> Any:
    [source] = world.handler.section_sources(world.context)
    [section] = source.build()
    validate_def(section.body, "section_body_recipe_extras")
    return section


# -- saving


def test_a_save_is_the_recipes_next_revision_and_a_part_left_out_stays(world):
    action = _compile(world, positive="  soft   rain ", loras=[{"name": "soft", "strength": -0.5}])
    assert world.latest().revision == 1  # a prepare writes nothing
    assert "LoRAs: soft -0.5" in action.lines and action.records == ()
    assert any("Not added now" in line for line in action.lines)

    assert action.apply("r1") == {
        "recipe": {"id": world.saved.profile_id, "revision": 2},
        "favorite": False,
    }
    now = world.latest()
    assert now.extras == RecipeExtras("soft rain", "blurry", (("soft", -0.5),))
    assert now.settings == world.saved.settings and now.name == "Glow"
    replayed = world.handler.done_before(world.context, "r1")
    assert replayed is not None and replayed["recipe"]["revision"] == 2
    assert world.handler.done_before(world.context, "r2") is None


def test_a_recipe_changed_elsewhere_is_never_overwritten(world):
    assert _refused(world, revision=9, positive="x").detail == "settings_stale"
    action = _compile(world, positive="mine")
    theirs = RecipeExtras("theirs")
    world.service.save_custom("", MODEL, {"steps": 25}, update_ref=world.saved.ref, extras=theirs)
    with pytest.raises(ActionRefused) as found:
        action.apply("r1")
    assert found.value.detail == "settings_stale" and world.latest().extras == theirs


def test_refusals_say_why_in_the_pcs_words(world):
    missing = _refused(world, loras=[{"name": "gone", "strength": 1}])
    assert missing.detail == "setting_invalid" and "'gone' was not found" in missing.result["why"]
    twice = [{"name": "soft", "strength": 1}] * 2
    assert "twice" in _refused(world, loras=twice).result["why"]
    assert "not as a tag" in _refused(world, positive="a <lora:x:1>").result["why"]
    assert _refused(world, positive="golden light").detail == "no_change"


# -- the favorite and the section


def test_the_favorite_is_set_and_unset_without_a_new_revision(world):
    action = _compile(world, favorite=True)
    assert any("Added whenever this model runs" in line for line in action.lines)
    assert action.apply("r1")["favorite"] is True
    assert world.service.recipe_in_use(MODEL).profile_id == world.saved.profile_id
    assert _compile(world, favorite=False).apply("r2")["favorite"] is False
    assert world.service.recipe_in_use(MODEL) is None and world.latest().revision == 1


def test_the_section_names_fitting_loras_without_paths_and_follows_every_change(world):
    sent: list[dict[str, Any]] = []
    client = SimpleNamespace(
        features=("recipe_extras",),
        send_catalog_section=lambda name, payload: sent.append(payload["body"]) or True,
    )
    publisher = SectionPublisher(tuple(world.handler.section_sources(world.context)))
    publisher.step(client, 0.0)
    [body] = sent
    validate_def(body, "section_body_recipe_extras")
    assert body["on"] is True and body["models"][0]["loras"] == ["detail", "soft"]
    assert body["models"][0]["not_listed"] == 1  # a name with a folder in it
    entry = body["recipes"][world.saved.profile_id]
    assert entry == {"revision": 1, "model": 0, "favorite": False, **EXTRAS.to_dict()}

    _compile(world, favorite=True).apply("r1")
    publisher.step(client, 5.0)
    assert sent[-1]["recipes"][world.saved.profile_id]["favorite"] is True
    world.profiles.recipe_extras_enabled = False
    publisher.step(client, 10.0)
    assert sent[-1]["on"] is False and len(sent) == 3
    publisher.step(client, 15.0)
    assert len(sent) == 3


def test_an_older_gateway_gets_no_new_section(world):
    sent: list[str] = []
    client = SimpleNamespace(
        features=("catalog_sections",),
        send_catalog_section=lambda name, _payload: sent.append(name) or True,
    )
    SectionPublisher(tuple(world.handler.section_sources(world.context))).step(client, 0.0)
    assert sent == []


def test_what_the_contract_cannot_hold_is_left_to_the_pc(world):
    odd = RecipeExtras("", "", (("folder/name", 1.0),))
    kept = world.service.save_custom("Odd", MODEL, {"steps": 20}, extras=odd)
    section = _section(world)
    assert section.truncated and kept.profile_id not in section.body["recipes"]
    assert world.saved.profile_id in section.body["recipes"]


def test_the_section_keeps_its_size(world):
    for number in range(20):
        world.service.save_custom(
            f"Long {number}", MODEL, {"steps": 20}, extras=RecipeExtras("x" * 3900)
        )
    section = _section(world)
    assert section.truncated and len(encode_json(section.body)) <= MAX_SECTION_BYTES


def test_every_model_of_many_is_offered_every_lora_that_fits_it(world):
    """45 models shared the room for 99 names, one copy each, so every recipe offered only the first 21."""

    names = [f"A name as long as downloaded LoRAs have, version {n:03}" for n in range(300)]
    lists = {"sdxl": (names[:260], 0, 40), "klein": (names[200:], 0, 200)}
    fit = SimpleNamespace(
        support=lambda model: ModelSupport(True, "klein" not in model, ""),
        fitting=lambda model: lists["klein" if "klein" in model else "sdxl"],
    )
    saved = {world.saved.profile_id: "sdxl"}
    for number in range(44):
        family = "klein" if number % 9 == 0 else "sdxl"
        model = f"{family}-{number}.safetensors"
        profile = world.service.save_custom(f"Recipe {number}", model, {"steps": 20}, extras=EXTRAS)
        saved[profile.profile_id] = family

    section = section_body(world.service, fit, True)

    validate_def(section.body, "section_body_recipe_extras")
    assert not section.truncated and len(encode_json(section.body)) <= MAX_SECTION_BYTES
    assert len(section.body["models"]) == 2 and len(section.body["recipes"]) == 45
    for recipe, family in saved.items():
        model = section.body["models"][section.body["recipes"][recipe]["model"]]
        names, _unlabelled, others = lists[family]
        assert (model["loras"], model["not_listed"]) == (names, others)
        assert model["takes_negative"] is (family == "sdxl")


@pytest.mark.parametrize(
    ("model", "fits", "other", "unclear"),
    [
        # Klein's rule names other FLUX models only; this Z-Image file has no registry family, so it is unclear there.
        (KLEIN_PROFILE_V1.transformer.filename, "klein", 1, 2),
        (latest_zimage_profile("").transformer.filename, "turbo", 2, 1),
    ],
)
def test_a_recipe_of_an_exact_model_is_offered_its_own_loras_and_can_be_saved(
    world, model, fits, other, unclear
):
    """The recipe holds the model's title ("FLUX.2 Klein 4B FP8"), which the fit check knew nothing about."""

    files = [
        _file("klein", "flux2_klein_4b"),
        _file("turbo", "Z-Image-Turbo"),
        _file("other", "flux1_dev"),
        _file("silent"),
    ]
    found = {item.name: item for item in files}
    fit = RecipeFit(scan=lambda: (found, SimpleNamespace(records_for=lambda _kind: ())))
    world.handler = RecipeExtrasHandler(fit)
    world.saved = world.service.save_custom("Exact", model, {"steps": 4})
    assert world.saved.model.display_name != model

    body = _section(world).body
    offered = body["models"][body["recipes"][world.saved.profile_id]["model"]]
    assert (offered["loras"], offered["not_listed"]) == ([fits], other)
    assert any(note.endswith(f"which model they are for: {unclear}.") for note in offered["notes"])
    assert len(files) == 1 + other + unclear

    # The PC's save check agrees on every file: what is offered is taken, what is hidden is refused with its reason.
    for name in found:
        problems = fit.problems(model, RecipeExtras(loras=((name, 1.0),)))
        assert bool(problems) is (name != fits)
    for name in ("other", "silent"):
        why = _refused(world, loras=[{"name": name, "strength": 1}]).result["why"]
        assert f"LoRA '{name}' does not fit this model" in why
    _compile(world, loras=[{"name": fits, "strength": 0.7}], favorite=True).apply("r1")
    assert world.latest().extras.loras == ((fits, 0.7),)
    assert world.latest().model == world.saved.model
    assert world.service.recipe_in_use(model).profile_id == world.saved.profile_id
    entry = _section(world).body["recipes"][world.saved.profile_id]
    assert entry["favorite"] is True and entry["revision"] == 2


def _only_silent() -> RecipeFit:
    found = {"silent": _file("silent")}
    return RecipeFit(scan=lambda: (found, SimpleNamespace(records_for=lambda _kind: ())))


def test_a_held_lora_without_a_label_stays_in_the_recipe_and_can_be_removed(world):
    world.handler = RecipeExtrasHandler(_only_silent())
    extras = RecipeExtras(loras=(("silent", 0.5),))
    model = KLEIN_PROFILE_V1.transformer.filename
    world.saved = world.service.save_custom("Held", model, {"steps": 4}, extras=extras)
    body = _section(world).body
    held = body["recipes"][world.saved.profile_id]
    assert held["loras"] == [{"name": "silent", "strength": 0.5}]
    assert body["models"][held["model"]]["loras"] == []
    _compile(world, loras=[]).apply("r1")
    assert not world.latest().extras


def test_a_model_known_by_family_only_still_offers_a_lora_without_a_label():
    fit = _only_silent()
    assert fit.fitting(MODEL) == (["silent"], 0, 0)
    assert fit.problems(MODEL, RecipeExtras(loras=(("silent", 1.0),))) == []


def test_a_recipe_of_klein_on_comfyui_says_that_it_takes_no_loras(world):
    saved = world.service.save_custom("Comfy", KLEIN_COMFY_MODEL_NAME, {"steps": 4})
    body = _section(world).body
    model = body["models"][body["recipes"][saved.profile_id]["model"]]
    assert model["takes_loras"] is False and model["loras"] == []
    assert "This model takes no LoRAs." in model["notes"]


def test_what_has_no_room_is_counted_and_shared_fairly(world):
    names = [f"{'n' * 150} {number:04}" for number in range(900)]
    fit = SimpleNamespace(
        support=lambda _model: ModelSupport(True, True, ""),
        fitting=lambda model: (names, 0, 1 if model == MODEL else 2),
    )
    world.service.save_custom("Other", "other.safetensors", {"steps": 20}, extras=EXTRAS)

    section = section_body(world.service, fit, True)

    assert section.truncated and len(encode_json(section.body)) <= MAX_SECTION_BYTES
    first, second = (len(model["loras"]) for model in section.body["models"])
    assert first > 100 and abs(first - second) <= 1
    left = [model["not_listed"] + len(model["loras"]) for model in section.body["models"]]
    assert sorted(left) == [901, 902]


def test_a_save_over_the_wire_and_a_refusal_reach_the_phone(tmp_path, world):
    env = ControlEnv(tmp_path / "env", controls={"recipe_extras": world.handler})
    env.actions._context = world.context
    env.pair()
    target = {"recipe": world.saved.profile_id}
    try:
        bad = env.answer(
            env.control(
                "recipe_extras", target, revision=1, loras=[{"name": "gone", "strength": 1}]
            )
        )
        validate_def(bad, "acknowledgement")
        assert bad["outcome"] == "refused"
        assert "was not found" in bad["receipt"]["result"]["recipe_extras"]["why"]

        prepared = env.control("recipe_extras", target, revision=1, positive="soft rain")
        summary = _summary(env.answer(prepared))
        done = env.answer(env.confirm_control(prepared, summary["revision"]))
        validate_def(done, "acknowledgement")
        assert done["receipt"]["result"]["recipe_extras"]["recipe"]["revision"] == 2
        assert world.latest().extras.positive == "soft rain" and env.submitted == []
    finally:
        env.close()


# -- a pack run


@pytest.fixture
def pack_run(site, service):  # noqa: F811 - the imported fixtures
    """The pack fixture whose model has a favorite recipe; ``lora`` is what the PC finds in its folder."""

    profile = service.save_custom("Glow", PACK_MODEL, {"steps": 25}, extras=PACK_EXTRAS)
    service.set_favorite(PACK_MODEL, profile.ref)
    site.switch, site.fit = True, _fit("detail")

    def lookup(enabled=None):
        on = site.switch if enabled is None else enabled
        return build_lookup(service, site.fit) if on else None

    site.app.pipeline_controller._app_controller = SimpleNamespace(
        generation_profiles=SimpleNamespace(recipe_extras_lookup=lookup)
    )
    return site


def _run(site, **params) -> Any:  # noqa: F811 - not the fixture
    values = {"model": run_pack._choice_id(PACK_MODEL), **params.pop("settings", {})}
    return compiled(site, settings=values, **params)


def _added(action: Any) -> bool:
    [record] = action.records
    said = any("Recipe 'Glow' added" in line for line in action.lines)
    has = "detail" in [tag.name for tag in record.lora_tags]
    assert said is has and ("soft rain" in record.positive_prompt) is has
    return has


def test_a_pack_run_switches_the_extras_itself_or_follows_the_pc(pack_run):
    assert _added(_run(pack_run, recipe_extras=True))
    assert not _added(_run(pack_run, recipe_extras=False))
    assert _added(_run(pack_run))  # an older page: the PC's switch
    pack_run.switch = False
    assert not _added(_run(pack_run))
    assert _added(_run(pack_run, settings={"steps": 30}, recipe_extras=True))


def test_a_lora_that_is_gone_refuses_the_run_and_says_why(tmp_path, pack_run):
    pack_run.fit = _fit()
    with pytest.raises(ActionRefused) as found:
        _run(pack_run, recipe_extras=True)
    assert "'detail' was not found" in found.value.result["why"]
    with pytest.raises(ActionRefused) as found:
        _run(pack_run)  # an older gateway does not know ``why`` here
    assert found.value.detail == "setting_invalid" and not found.value.result
    assert not _added(_run(pack_run, recipe_extras=False))

    env = ControlEnv(tmp_path / "env", controls={"run_pack": run_pack.HANDLER})
    env.actions._context = pack_run.context
    env.pair()
    try:
        ack = env.answer(
            env.control(
                "run_pack",
                pack_run.target,
                rows=[1],
                settings={"model": run_pack._choice_id(PACK_MODEL)},
                settings_version=run_pack.SETTINGS_VERSION,
                recipe_extras=True,
            )
        )
        validate_def(ack, "acknowledgement")
        assert "was not found" in ack["receipt"]["result"]["run_pack"]["why"]
    finally:
        env.close()


def test_the_phone_is_offered_lora_names_in_the_pickers_order(world):
    fit = _fit("mira 10", "Zed", "Mira 2", "anna")

    section = section_body(world.service, fit, True)

    names = [model["loras"] for model in section.body["models"] if model["loras"]]
    assert names and all(found == ["anna", "Mira 2", "mira 10", "Zed"] for found in names)
