"""PMF-1: the phone's ``pack_fit`` section gives each pack the PC's own mark for each model family."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

from src.app.phone_control import pack_fit
from src.app.phone_control.sections_packs import (
    FIT_FEATURE,
    SIZE_OFFER_FEATURE,
    read_pack,
    section_sources,
)
from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1
from src.image_backends.model_policy import resolve_model_policy
from src.prompting.pack_model_fit import pack_model_fit
from src.utils.prompt_packs import PromptPackInfo
from tests.app.test_phone_control_packs import write_pack
from tests.helpers.review_gateway_fakes import validate_def

SDXL = "juggernaut.safetensors"
ZIMAGE = ZIMAGE_PROFILE_V1.transformer.filename
_SDXL = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
ROWS = [
    {"text": "(misty path:1.3), golden light", "negative": "blurry, low quality"},
    {"text": "old oak, low sun", "loras": [["detail_tweaker", 0.6]]},
]


def resolve(name: str):
    return resolve_model_policy(name, family_lookup=lambda found: {SDXL: _SDXL}.get(found))


def context(models):
    host = SimpleNamespace(gateway_resources=lambda: {"models": list(models)})
    return SimpleNamespace(host=host, app=None)


def packs(tmp_path):
    path = write_pack(tmp_path, rows=ROWS)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    found = read_pack(PromptPackInfo("forest", path, None))
    assert found is not None and found.digest == digest
    return [found]


def test_the_section_lists_identified_families_and_their_marks(tmp_path) -> None:
    before = {path: path.read_bytes() for path in tmp_path.iterdir()} if tmp_path.exists() else {}
    listed = packs(tmp_path)
    written = {path: path.read_bytes() for path in tmp_path.iterdir()}
    body, truncated = pack_fit.fit_body(
        context([SDXL, ZIMAGE, "mystery.safetensors"]), listed, resolve=resolve, resolver=None
    )
    validate_def(body, "section_body_pack_fit")
    assert not truncated and not before
    assert {model["id"] for model in body["models"]} == {"sdxl", "z_image"}
    fits = body["packs"][0]["fits"]
    assert fits["sdxl"]["mark"] == "written_for_it"
    assert {item["what"] for item in fits["z_image"]["left_out"]} >= {"negative", "weights"}
    assert {
        path: path.read_bytes() for path in tmp_path.iterdir()
    } == written  # no pack file is written


def test_phone_and_pc_give_the_same_mark(tmp_path) -> None:
    pack = packs(tmp_path)[0]
    for name in (SDXL, ZIMAGE):
        policy = resolve(name)
        pc = pack_model_fit(
            pack.rows,
            policy,
            written_for=pack.written_for,
            preset_data=pack.preset,
            matrix=pack.matrix,
            model_name=name,
            backend_id="forge_webui",
        )
        phone = pack_fit.pack_fits(pack, [(policy.family, policy, name)], "forge_webui", None)
        assert phone[policy.family] == pack_fit.shown_fit(pc)


def test_without_a_host_or_models_there_are_no_marks(tmp_path) -> None:
    listed = packs(tmp_path)
    assert pack_fit.fit_body(SimpleNamespace(host=None), listed) == (
        {"models": [], "packs": []},
        False,
    )
    body, _ = pack_fit.fit_body(
        context(["mystery.safetensors"]), listed, resolve=resolve, resolver=None
    )
    validate_def(body, "section_body_pack_fit")
    assert body["models"] == [] and body["packs"][0]["fits"] == {}


def test_reasons_lose_paths_and_are_cut() -> None:
    from src.prompting.pack_model_fit import MARK_CANNOT_RUN, PackFit

    shown = pack_fit.shown_fit(
        PackFit(MARK_CANNOT_RUN, reasons=("row 1: C:\\Users\\x\\pose.png " + "y" * 400,) * 3)
    )
    assert len(shown["reasons"]) == 2 and "Users" not in shown["reasons"][0]
    assert all(len(reason) <= pack_fit.REASON_CHARS for reason in shown["reasons"])


def test_only_a_gateway_with_the_feature_gets_the_section() -> None:
    sources = section_sources(context([]))
    assert [source.feature for source in sources].count(FIT_FEATURE) == 1


def test_an_older_gateway_gets_the_marks_without_the_size_offers() -> None:
    offer = {"asked": [570, 1000], "use": [576, 1008]}
    fit = {"mark": "cannot_run", "size_offer": offer}
    body = {"models": [], "packs": [{"id": "p", "digest": "d", "fits": {"klein": fit}}]}
    plain = pack_fit.without_size_offers(body)
    assert plain["packs"][0]["fits"] == {"klein": {"mark": "cannot_run"}}
    assert fit["size_offer"] == offer  # the shared marks are not changed

    sources = section_sources(context([]))
    assert [source.feature for source in sources].count(SIZE_OFFER_FEATURE) == 1
    (old,) = [source for source in sources if source.feature == FIT_FEATURE]
    assert old.without == SIZE_OFFER_FEATURE  # one of the two is sent, never both
