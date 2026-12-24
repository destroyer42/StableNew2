"""V64-LORA-LIBRARY on the phone: imported LoRAs come through the built-in helpers' own list, without a path."""

from __future__ import annotations

import json

import pytest

from src.app.phone_control import clip_helpers, recipe_forms
from src.app.phone_control.sections_engines import engines_section
from src.assets import lora_library as library
from src.utils.picker_order import in_picker_order
from tests.app.test_phone_control_clips import Env
from tests.app.test_phone_helpers import _no_rife as _no_rife
from tests.app.test_phone_helpers import helpers_of
from tests.helpers.review_gateway_fakes import validate_def
from tests.helpers.tiny_lora import write_lora


@pytest.fixture
def mine(tmp_path):
    folder = tmp_path / "private-folder" / "loras"
    source = write_lora(folder / "file_name.safetensors")
    return library.import_lora(source, label="Soft light", expert="low", folders=[folder])


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.close()


def test_the_phone_lists_an_imported_lora_by_its_name_only(mine) -> None:
    body = dict(engines_section(helpers=True).body)
    validate_def(body, "section_body_engines")
    assert body["helper_loras"]["helpers"][-1] == {
        "id": mine.id,
        "label": "Soft light",
        "default": 0.8,
        "halves": ["low"],
    }
    sent = json.dumps(body)
    assert "private-folder" not in sent and "file_name" not in sent
    choices = [entry for entry in recipe_forms.helper_entries() if entry["key"] == "helper_2"]
    labels = [choice["label"] for choice in choices[0]["choices"]]
    assert "Soft light" in labels and labels[1:] == in_picker_order(labels[1:])


def test_a_full_library_fits_the_phones_list(monkeypatch) -> None:
    pin = library.WAN_HELPER_LORAS[0]
    own = tuple(
        pin._replace(helper_id=f"own-{n:016x}-both", label="x" * library.MAX_LABEL)
        for n in range(library.MAX_IMPORTED)
    )
    monkeypatch.setattr("src.video.wan_helper_loras.imported_helpers", lambda: own)
    body = dict(engines_section(helpers=True).body)
    validate_def(body, "section_body_engines")
    assert len(body["helper_loras"]["helpers"]) == library.MAX_IMPORTED + 3


def test_a_phone_clip_runs_an_imported_lora(env, mine) -> None:
    summary, answer = env.queue("make_video", settings={"seed": 1, "helper_1": mine.id})
    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    (slot,) = helpers_of(job)
    assert (slot["helper"], slot["high"], slot["low"]) == (mine.id, 0.0, 0.8)
    assert slot["files"]["low"]["sha256"] == mine.sha256
    [change] = [item for item in summary["changes"] if item["key"] == "helpers"]
    assert change["to"] == "Soft light 0/0.8"


def test_a_missing_file_is_refused_on_the_phone_with_the_reason_and_no_path(mine, tmp_path) -> None:
    (tmp_path / "private-folder" / "loras" / "file_name.safetensors").unlink()
    spec = recipe_forms.engine_catalog().default.spec
    with pytest.raises(clip_helpers.ActionRefused) as refused:
        clip_helpers.checked("make_video", spec, [{"helper": mine.id}], 1)
    hint = refused.value.settings["hint"]
    assert "Soft light" in hint and "is missing" in hint and "private-folder" not in hint
