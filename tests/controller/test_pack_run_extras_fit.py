"""PHONE-PACK-EXTRAS-FIT: a phone pack run sends a pack's LoRAs and embeddings only to a model that can use them."""

from __future__ import annotations

import json

from src.app.site_pack_catalog import pack_digest
from src.controller.app_controller_services import pack_run_settings as rule
from src.utils.prompt_packs import PromptPackInfo
from tests.app.test_phone_control_packs import (  # noqa: F401 - the fixture
    compiled,
    site,
    write_pack,
)
from tests.controller.test_pack_run_settings import CHOSEN, family  # noqa: F401 - the fixture
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture

ROWS = [
    {
        "text": "a castle on a hill",
        "negative": "blurry",
        "loras": [["xl_style", 0.5]],
        "negative_embeddings": [["xl_neg", 1.0]],
    }
]
SENTENCE = (
    "Left out: LoRA xl_style (not known to fit this model); embedding xl_neg (this model takes none)."
)


def _use(site, tmp_path):  # noqa: F811
    path = write_pack(tmp_path, rows=ROWS)
    site.app.packs = [PromptPackInfo("forest", path)]
    site.target["digest"] = pack_digest(path)
    return path


def _carried(record) -> tuple[list[str], bool]:
    return [tag.name for tag in record.lora_tags], "xl_neg" in record.negative_prompt


def test_another_familys_extras_are_left_out_and_said(site, family, tmp_path):  # noqa: F811
    _use(site, tmp_path)
    family("z_image")
    run = compiled(site, rows=(1,), settings=CHOSEN)

    assert _carried(run.records[0]) == ([], False)
    assert SENTENCE in run.lines
    assert [item["name"] for item in run.provenance_extra["extras_left_out"]] == [
        "xl_style",
        "xl_neg",
    ]


def test_an_sdxl_model_keeps_them_and_nothing_is_said(site, family, tmp_path):  # noqa: F811
    _use(site, tmp_path)
    family("sdxl")
    run = compiled(site, rows=(1,), settings=CHOSEN)

    assert _carried(run.records[0]) == (["xl_style"], True)
    assert not any(line.startswith("Left out") for line in run.lines)
    assert "extras_left_out" not in run.provenance_extra


def test_the_older_phone_pages_preview_says_the_settings_and_what_was_left_out(
    native,  # noqa: F811
    tmp_path,
    family,  # noqa: F811
    monkeypatch,
):
    path = tmp_path / "fixture.json"
    document = {
        "schema_version": 1,
        "pack_data": {"name": "fixture", "slots": ROWS},
        "preset_data": {"txt2img": {"model": "sdxl-fixture.safetensors"}},
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    native.app.packs = [PromptPackInfo("fixture", path)]
    family("z_image")
    decide = rule.RunSettings(note=rule.NONE_KNOWN_TEXT)
    monkeypatch.setattr(
        "src.app.site_phone_preview_host.decide_run_settings", lambda *_args: decide
    )
    listed = native.call("packs")[1]
    details = native.call("packs/" + listed["packs"][0]["id"])[1]
    status, preview = native.call(
        "preview",
        {
            "kind": "promptpack",
            "pack_id": details["id"],
            "revision": details["revision"],
            "slots": [0],
        },
    )

    assert status == 200, preview
    assert preview["label"].startswith(f"fixture - {rule.NONE_KNOWN_TEXT} This run: ")
    assert preview["label"].endswith(SENTENCE)
