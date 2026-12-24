"""KLEIN-GLOBAL-NEGATIVE: a new FLUX.2 Klein on ComfyUI picture job also sends the global negative words."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.gui.app_state_v2 import PackJobEntry
from src.image_backends.comfy_klein_edit import KleinReference, klein_comfy_edit_config
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_MODEL_NAME,
    NAG_MAX_TEXT_CHARS,
    KleinComfyProfileError,
    validate_klein_comfy_njr,
)
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1, apply_klein_compile_policy
from src.image_backends.model_policy import resolve_model_policy
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.njr_core_v26 import NormalizedJobRecord
from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
from src.prompting.pack_model_settings import uses_global_negative
from src.prompting.pack_target_readiness import assess_pack_readiness, job_negatives
from tests.image_backends.test_comfy_klein_profile import (
    FakeComfyClient,
    Pipeline,
    make_backend,
    nag_info,
    request,
    system_stats,
    v2_options,
)
from tests.pipeline.test_prompt_pack_adaptation_140 import _Config, write_pack
from tests.pipeline.test_prompt_pack_job_builder import SequentialIdGenerator

GLOBAL = "people, bad hands"
FORGE_NAME = KLEIN_PROFILE_V1.transformer.filename


class _Words(_Config):
    def get_global_negative_prompt(self) -> str:
        return GLOBAL


def build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, own: str = "people", switch: bool = True
) -> NormalizedJobRecord:
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "comfyui"
    )
    config = _Words(tmp_path, model=KLEIN_COMFY_MODEL_NAME)
    config._config["txt2img"].update(width=1024, height=1024, negative_prompt=own)
    config._config["prompt_optimizer"] = {"enabled": False}
    config._config["pipeline"] = {
        **(config._config.get("pipeline") or {}),
        "apply_global_negative_txt2img": switch,
    }
    write_pack(tmp_path, {"index": 0, "text": "a paper lantern on a lake", "negative": ""})
    builder = PromptPackNormalizedJobBuilder(
        config_manager=config,
        job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=SequentialIdGenerator()),
        packs_dir=config.packs_dir,
    )
    entry = PackJobEntry(
        pack_id="adapt-pack",
        pack_name="Adapt Pack",
        config_snapshot={},
        stage_flags={"txt2img": True},
        randomizer_metadata={"enabled": False},
        pack_row_index=0,
        matrix_slot_values={},
    )
    (record,) = builder.build_jobs([entry])
    return record


@pytest.mark.parametrize(
    ("own", "sent", "added"),
    [
        ("people", "bad hands, people", "bad hands"),
        ("", "people, bad hands", "people, bad hands"),
    ],
    ids=["no-word-twice", "no-own-words"],
)
def test_a_new_job_sends_and_records_the_global_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own: str, sent: str, added: str
) -> None:
    record = build(tmp_path, monkeypatch, own=own)
    assert record.negative_prompt == sent
    info = record.txt2img_prompt_info
    assert info is not None
    assert info.global_negative_applied and info.global_negative_terms == added
    assert record.provenance.metadata["global_negative"]["terms"] == added
    validate_klein_comfy_njr(record, ["txt2img"])


@pytest.mark.parametrize("own", ["", "people"])
def test_with_the_switch_off_the_job_sends_what_it_sent_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own: str
) -> None:
    record = build(tmp_path, monkeypatch, own=own, switch=False)
    assert record.negative_prompt == own
    assert record.txt2img_prompt_info is not None
    assert not record.txt2img_prompt_info.global_negative_applied
    assert "global_negative" not in record.provenance.metadata


def test_a_record_stored_before_this_change_gains_no_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Such a record kept the switch on beside a negative that never had the words."""

    stored = build(tmp_path, monkeypatch, switch=False).to_dict()
    config = stored["workload"]["config"]
    config.setdefault("pipeline", {})["apply_global_negative_txt2img"] = True
    replayed = NormalizedJobRecord.from_dict(json.loads(json.dumps(stored)))
    validate_klein_comfy_njr(replayed, ["txt2img"])
    assert replayed.negative_prompt == "people"

    client = FakeComfyClient(info=nag_info(), stats=system_stats(), image_size=(1024, 1024))
    backend, _ = make_backend(tmp_path, client)
    backend.execute(
        Pipeline(),
        request(
            tmp_path,
            backend_options=v2_options(),
            negative_prompt=replayed.negative_prompt,
            stage_config={"model": KLEIN_COMFY_MODEL_NAME, "pipeline": config["pipeline"]},
        ),
    )
    texts = [node["inputs"].get("text") for node in client.payloads[0]["prompt"].values()]
    assert "people" in texts and not any("bad hands" in str(text) for text in texts)


@pytest.mark.parametrize("added", [True, False], ids=["added", "none"])
def test_the_picture_record_names_the_added_words(tmp_path: Path, added: bool) -> None:
    client = FakeComfyClient(info=nag_info(), stats=system_stats(), image_size=(1024, 1024))
    backend, _ = make_backend(tmp_path, client)
    provenance = {"global_negative": {"terms": "bad hands"}} if added else {}
    backend.execute(
        Pipeline(),
        request(
            tmp_path,
            backend_options=v2_options(),
            negative_prompt="bad hands, people",
            context_metadata={"provenance": provenance},
        ),
    )
    manifests = [
        json.loads(path.read_text(encoding="utf-8")) for path in (tmp_path / "run").rglob("*.json")
    ]
    (manifest,) = [found for found in manifests if "final_negative_prompt" in found]
    assert manifest.get("global_negative_terms") == ("bad hands" if added else None)
    assert manifest.get("global_negative_applied", False) is added


def test_the_merged_text_counts_for_the_limit_and_names_the_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = "x" * (NAG_MAX_TEXT_CHARS - 5)  # fits alone, not with the global words
    (tmp_path / "off").mkdir()
    (tmp_path / "on").mkdir()
    assert build(tmp_path / "off", monkeypatch, own=own, switch=False).negative_prompt == own
    with pytest.raises(KleinComfyProfileError, match=r"'Adapt Pack' row 1: .*1800"):
        build(tmp_path / "on", monkeypatch, own=own)


@pytest.mark.parametrize(
    ("row", "preset", "words", "refused"),
    [
        (1790, {"negative_prompt": ""}, {}, False),
        (1790, {"negative_prompt": ""}, {"global_negative": GLOBAL}, True),
        (1790, {}, {"default_negative": "blurry, distorted"}, True),
        (1790, {"negative_prompt": ""}, {"default_negative": "blurry, distorted"}, False),
    ],
    ids=["alone", "global", "default-preset-negative", "pack-negative-replaces-default"],
)
def test_the_pack_list_judges_the_text_a_job_would_send(
    row: int, preset: dict[str, Any], words: dict[str, str], refused: bool
) -> None:
    slot = SimpleNamespace(index=0, text="a lantern", negative="x" * row)
    pack = SimpleNamespace(name="lanterns", slots=[slot], matrix=None, preset_data=preset)
    readiness = assess_pack_readiness(
        pack,
        resolve_model_policy(KLEIN_COMFY_MODEL_NAME),
        model_name=KLEIN_COMFY_MODEL_NAME,
        backend_id="comfyui",
        dirty=False,
        **words,
    )
    assert bool(readiness.refusals) is refused, readiness.refusals
    assert not refused or readiness.refusals[0].startswith("row 1: ")


@pytest.mark.parametrize("enabled", [True, False])
def test_the_pack_list_words_follow_the_switch(tmp_path: Path, enabled: bool) -> None:
    config = _Words(tmp_path, model=KLEIN_COMFY_MODEL_NAME)
    found = job_negatives(config, {"enabled": enabled, "text": GLOBAL})
    assert found == {
        "global_negative": GLOBAL if enabled else "",
        "default_negative": "config negative",
    }


def test_only_the_comfy_picture_profile_takes_the_global_words() -> None:
    """The sidebar rows and the phone's switch follow this."""

    assert uses_global_negative(resolve_model_policy(KLEIN_COMFY_MODEL_NAME))


def test_klein_on_forge_stays_without_the_global_words() -> None:
    assert not uses_global_negative(resolve_model_policy(FORGE_NAME))
    config = apply_klein_compile_policy(
        {
            "txt2img": {"model": FORGE_NAME},
            "global_negative_prompt": GLOBAL,
            "pipeline": {"apply_global_negative_txt2img": True},
        }
    )
    assert config["global_negative_prompt"] == "" == config["txt2img"]["negative_prompt"]
    assert not config["pipeline"]["apply_global_negative_txt2img"]


def test_the_klein_edit_on_comfy_stays_without_the_global_words() -> None:
    config = klein_comfy_edit_config([KleinReference("a.png", "0" * 64, 1024, 1024)])
    assert config["negative_prompt"] == "" and config["global_negative_prompt"] == ""
    assert not any(
        value
        for key, value in config["pipeline"].items()
        if key.startswith("apply_global_negative")
    )
