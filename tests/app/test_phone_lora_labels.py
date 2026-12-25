"""LORA-LABEL-IN-APP on the phone: the ``lora_labels`` section and control. Made-up LoRAs, no network."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.app.phone_control import lora_labels, picture_loras
from src.app.phone_control.plan import ControlContext
from src.assets.registry import AssetRecord, AssetRegistrySnapshot
from src.generation_profiles.lora_lookup import DISCLOSURE, LookupState, LoraLabelDesk
from src.utils.lora_scanner import LoRAResource
from tests.app.test_phone_control_flow import ControlEnv
from tests.helpers.review_gateway_fakes import validate_def

NAME = lora_labels.CONTROL


@pytest.fixture
def phone(tmp_path, monkeypatch):
    found = {}

    def add(name, embedded=None, *, nsfw=False):
        path = tmp_path / "loras" / f"{len(found)}.safetensors"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x")
        record = AssetRecord("ab" * 32, (), embedded or {}, None)
        found[name] = LoRAResource(
            name, path, 1, [], "none", record=record, visibility={"nsfw": nsfw}
        )
        return path

    monkeypatch.setattr(
        picture_loras,
        "inventory",
        lambda: picture_loras.Inventory(dict(found), AssetRegistrySnapshot(())),
    )
    work = []
    desk = LoraLabelDesk(spawn=work.append)
    handler = lora_labels.LoraLabelsHandler(desk)
    env = ControlEnv(tmp_path / "env", controls={NAME: handler})
    env.pair()
    context = ControlContext(
        app=SimpleNamespace(
            job_service=env.jobs, app_state=SimpleNamespace(content_visibility_mode="sfw")
        ),
        repository=env.repository,
    )
    env.actions._context = context

    def ask(**params):
        return env.answer(env.control(NAME, {}, step="queue", **params))

    yield SimpleNamespace(add=add, found=found, desk=desk, work=work, ask=ask)
    env.close()


def test_the_section_lists_the_unlabelled_first_and_fits(phone):
    phone.add("a labelled one", {"ss_base_model_version": "sdxl_base_v1-0"})
    phone.add("new one")
    body, cut = lora_labels.labels_body(phone.found.values(), LookupState())
    validate_def(body, "section_body_lora_labels")
    assert [row["name"] for row in body["loras"]] == ["new one", "a labelled one"]
    assert (
        body["loras"][1]["family"] == "sdxl" and "read from the file" in body["loras"][1]["label"]
    )
    assert body["about"] == DISCLOSURE and not cut

    for number in range(400):
        phone.add(f"made-up style with a long name {number:04d}")
    body, cut = lora_labels.labels_body(phone.found.values(), LookupState(), limit=20_000)
    assert cut and len(json.dumps(body)) <= 22_000
    assert body["not_listed"] == 402 - len(body["loras"])


def test_the_name_being_read_is_not_told_to_the_phone(phone):
    state = LookupState(True, "Reading secret name: 5%")
    assert "secret" not in str(lora_labels.labels_body([], state)[0])


def test_look_up_starts_one_run_and_stop_ends_it(phone):
    answer = phone.ask(act="look_up")
    assert answer["outcome"] == "applied" and len(phone.work) == 1
    assert answer["receipt"]["result"][NAME]["text"]
    phone.ask(act="look_up")
    assert len(phone.work) == 1
    phone.ask(act="stop")
    assert phone.desk._stop.is_set()


def test_a_model_chosen_on_the_phone_is_a_label_by_hand(phone):
    path = phone.add("new one")
    answer = phone.ask(act="set", lora=lora_labels.key_of("new one"), family="flux1")
    assert answer["receipt"]["result"][NAME]["text"] == "Labelled for FLUX.1."
    data = json.loads(path.with_suffix(".civitai.info").read_text(encoding="utf-8"))
    assert data == {"baseModel": "Flux.1 D", "stablenewLabel": {"source": "hand"}}
    assert phone.desk.changes == 1


def test_an_unknown_or_hidden_lora_or_family_is_refused(phone):
    path = phone.add("hidden", nsfw=True)
    phone.add("new one")
    for lora, family in (("hidden", "sdxl"), ("not there", "sdxl"), ("new one", "no_such")):
        answer = phone.ask(act="set", lora=lora_labels.key_of(lora), family=family)
        assert answer["outcome"] != "applied"
    assert list(path.parent.glob("*.info")) == [] and phone.desk.changes == 0


def test_a_failed_write_is_answered_in_plain_words(phone):
    path = phone.add("new one")
    path.with_suffix(".civitai.info").write_text("{broken", encoding="utf-8")
    answer = phone.ask(act="set", lora=lora_labels.key_of("new one"), family="sdxl")
    assert answer["outcome"] != "applied"
    assert "damaged" in answer["receipt"]["result"][NAME]["text"]
