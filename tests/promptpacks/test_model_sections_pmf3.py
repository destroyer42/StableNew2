"""PMF-3: model sections in a native PromptPack (format, compiling, backup and restore)."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from src.gui.app_state_v2 import PackJobEntry
from src.gui.models.prompt_pack_model import PromptPackModel
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
from src.promptpacks.model_sections import (
    apply_row_section,
    backup_path_for,
    model_settings_for,
    restore_before_sections,
    written_for,
)
from src.promptpacks.storage import (
    CURRENT_PROMPTPACK_SCHEMA_VERSION,
    export_prompt_pack,
    load_prompt_pack_document,
    prompt_pack_rows,
)
from tests.pipeline.test_prompt_pack_job_builder import SequentialIdGenerator, StubConfigManager

ZSECTION = {"text": "A calm knight standing in soft morning light."}

SAMPLE_SLOTS: list[list[dict[str, Any]]] = [
    [
        {
            "index": 0,
            "text": "(masterpiece:1.2), angelic knight, BREAK, gold armor",
            "negative": "blurry, lowres",
        }
    ],
    [
        {
            "index": 0,
            "text": "portrait of a [[hair]] woman",
            "negative": "bad hands",
            "loras": [["detail_tweaker", 0.6]],
            "positive_embeddings": [["good_embed", 1.0]],
            "negative_embeddings": [["bad_embed", 1.0]],
        },
        {"index": 1, "text": "a quiet harbour at dusk", "negative": ""},
    ],
]
SAMPLE_MATRIX = {
    "enabled": True,
    "mode": "fanout",
    "limit": 8,
    "slots": [{"name": "hair", "values": ["red", "silver"]}],
}


def _write(path: Path, slots: list[dict[str, Any]], **extra: Any) -> Path:
    pack_data = {
        "name": path.stem,
        "slots": copy.deepcopy(slots),
        "matrix": copy.deepcopy(SAMPLE_MATRIX),
    }
    pack_data.update(extra.pop("pack_data", {}))
    document = {
        "schema_version": CURRENT_PROMPTPACK_SCHEMA_VERSION,
        "pack_data": pack_data,
        "preset_data": {},
        **extra,
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _builder(tmp_path: Path) -> PromptPackNormalizedJobBuilder:
    return PromptPackNormalizedJobBuilder(
        config_manager=StubConfigManager(tmp_path),
        job_builder=JobBuilderV2(time_fn=lambda: 1.0, id_fn=SequentialIdGenerator()),
        packs_dir=tmp_path / "packs",
    )


def _entry(pack_id: str, row: int = 0) -> PackJobEntry:
    return PackJobEntry(
        pack_id=pack_id,
        pack_name=pack_id,
        pack_row_index=row,
        config_snapshot={"randomization": {"enabled": False}},
        stage_flags={"txt2img": True},
        randomizer_metadata={"enabled": False, "max_variants": 1},
    )


def _fingerprint(records: list[Any]) -> list[tuple[Any, ...]]:
    return [
        (
            record.positive_prompt,
            record.negative_prompt,
            [(tag.name, tag.weight) for tag in record.lora_tags],
            json.dumps(record.config, sort_keys=True, default=str),
            [(stage.stage_type, stage.enabled) for stage in record.stage_chain],
        )
        for record in records
    ]


def _build(tmp_path: Path, pack_id: str, rows: int, family: str | None = None) -> list[Any]:
    builder = _builder(tmp_path)
    if family is not None:
        builder._section_family = lambda *_args: family  # type: ignore[method-assign]
    return builder.build_jobs([_entry(pack_id, row) for row in range(rows)])


# ---- SDXL proof (design section 8) ------------------------------------------------------------------------------


def test_sdxl_proof_unused_section_and_settings_change_no_sdxl_job(tmp_path: Path) -> None:
    (tmp_path / "packs").mkdir()
    for number, slots in enumerate(SAMPLE_SLOTS):
        pack_id = f"sample_{number}"
        path = _write(tmp_path / "packs" / f"{pack_id}.json", slots)
        before = _build(tmp_path, pack_id, len(slots))
        assert before and all("pack_model_section" not in (r.extra_metadata or {}) for r in before)

        with_sections = copy.deepcopy(slots)
        for slot in with_sections:
            slot["model_sections"] = {
                "z_image": dict(ZSECTION, loras=[]),
                "flux1": {"text": "unused"},
            }
        _write(
            path,
            with_sections,
            model_settings={"z_image": {"txt2img": {"steps": 9, "width": 1024}}},
        )
        after = _build(tmp_path, pack_id, len(slots))
        assert _fingerprint(after) == _fingerprint(before)
        assert all("pack_model_section" not in (r.extra_metadata or {}) for r in after)


# ---- compiling --------------------------------------------------------------------------------------------------


def test_section_parts_replace_and_missing_parts_fall_back(tmp_path: Path) -> None:
    (tmp_path / "packs").mkdir()
    slots = copy.deepcopy(SAMPLE_SLOTS[1][:1])
    slots[0]["text"] = "portrait of a woman"
    slots[0]["model_sections"] = {"z_image": dict(ZSECTION)}
    _write(
        tmp_path / "packs" / "p.json", slots, pack_data={"matrix": {"enabled": False, "slots": []}}
    )
    plain = _build(tmp_path, "p", 1)[0]
    record = _build(tmp_path, "p", 1, family="z_image")[0]

    assert "calm knight" in record.positive_prompt and "portrait" not in record.positive_prompt
    assert record.negative_prompt == plain.negative_prompt  # negative falls back to the basic one
    assert [t.name for t in record.lora_tags] == [
        t.name for t in plain.lora_tags
    ]  # missing list: the row's LoRAs
    assert record.extra_metadata["pack_model_section"] == {
        "family": "z_image",
        "row_parts": ["text"],
        "settings": False,
    }
    assert "calm knight" not in json.dumps(record.extra_metadata["pack_model_section"])


def test_empty_lora_list_means_no_loras_and_negative_part_is_used() -> None:
    document = {
        "pack_data": {
            "slots": [
                {
                    "text": "basic",
                    "negative": "basic negative",
                    "loras": [["a", 0.5]],
                    "model_sections": {
                        "flux1": {"loras": [], "negative": "x, y"},
                        "future_model": {"text": "kept"},
                    },
                }
            ]
        }
    }
    row = prompt_pack_rows(document)[0]
    flux, parts = apply_row_section(row, "flux1")
    assert (
        flux.lora_tags == ()
        and flux.negative_phrases == ("x", "y")
        and flux.quality_line == "basic"
    )
    assert parts == ("negative", "loras")
    assert apply_row_section(row, "future_model") == (row, ())  # unknown family: kept, ignored
    assert apply_row_section(row, "sdxl") == (row, ())


def test_family_settings_apply_without_choosing_a_checkpoint(tmp_path: Path) -> None:
    (tmp_path / "packs").mkdir()
    slots = [dict(SAMPLE_SLOTS[1][1], model_sections={"z_image": dict(ZSECTION)})]
    settings = {"z_image": {"txt2img": {"steps": 9, "model": "other_family.safetensors"}}}
    _write(tmp_path / "packs" / "p.json", slots, model_settings=settings)
    assert model_settings_for({"model_settings": settings}, "z_image") == {"txt2img": {"steps": 9}}
    record = _build(tmp_path, "p", 1, family="z_image")[0]
    assert record.steps == 9
    assert record.extra_metadata["pack_model_section"]["settings"] is True
    assert "other_family" not in json.dumps(record.config, default=str)


@pytest.mark.parametrize(
    "key",
    [
        "sd_model",
        "refiner_model_name",
        "refiner_checkpoint",
        "adetailer_checkpoint_model",
        "adetailer_checkpoint_selection",
    ],
)
def test_family_settings_drop_every_checkpoint_choosing_key(key: str) -> None:
    settings = {
        "z_image": {
            "txt2img": {"steps": 9, key: "x.safetensors"},
            "adetailer": {"enabled": True, key: "x.safetensors"},
        }
    }
    assert model_settings_for({"model_settings": settings}, "z_image") == {
        "txt2img": {"steps": 9},
        "adetailer": {"enabled": True},
    }


def test_matrix_slots_work_inside_a_section(tmp_path: Path) -> None:
    (tmp_path / "packs").mkdir()
    slots = [
        dict(
            SAMPLE_SLOTS[1][1], model_sections={"z_image": {"text": "a knight with [[hair]] hair"}}
        )
    ]
    _write(tmp_path / "packs" / "p.json", slots)
    prompts = sorted(r.positive_prompt for r in _build(tmp_path, "p", 1, family="z_image"))
    assert len(prompts) == 2
    assert "red hair" in prompts[0] and "silver hair" in prompts[1]


def test_queued_record_keeps_its_words_after_the_pack_changes(tmp_path: Path) -> None:
    (tmp_path / "packs").mkdir()
    path = _write(
        tmp_path / "packs" / "p.json",
        [dict(SAMPLE_SLOTS[1][1], model_sections={"z_image": ZSECTION})],
    )
    record = _build(tmp_path, "p", 1, family="z_image")[0]
    frozen = _fingerprint([record])
    _write(path, [dict(SAMPLE_SLOTS[1][1], model_sections={"z_image": {"text": "a new idea"}})])
    assert _fingerprint([record]) == frozen
    assert "new idea" in _build(tmp_path, "p", 1, family="z_image")[0].positive_prompt


def test_section_only_row_is_still_a_row() -> None:
    document = {
        "pack_data": {
            "slots": [
                {"text": "first"},
                {"model_sections": {"z_image": {"text": "z"}}},
                {"text": "third"},
            ]
        }
    }
    rows = prompt_pack_rows(document)
    assert [r.quality_line for r in rows] == ["first", "", "third"]
    assert written_for(document) == "sdxl"


# ---- saving: reorder, clone, set-or-remove ----------------------------------------------------------------------


def test_reorder_clone_and_save_keep_each_rows_own_section(tmp_path: Path) -> None:
    packs = tmp_path / "packs"
    packs.mkdir()
    path = _write(
        packs / "p.json",
        [
            {
                "index": 0,
                "text": "row a",
                "model_sections": {"z_image": {"text": "za"}, "future_model": {"x": 1}},
            },
            {"index": 1, "text": "row b"},
        ],
    )
    model = PromptPackModel.load_from_file(path)
    model.slots[0], model.slots[1] = model.slots[1], model.slots[0]  # reorder: b, a
    model.slots.insert(2, copy.deepcopy(model.slots[1]))  # clone a
    model.slots[2].model_sections = None  # the clone's section removed explicitly
    model.save_to_file()

    saved = load_prompt_pack_document(path)["pack_data"]["slots"]
    assert [s["text"] for s in saved] == ["row b", "row a", "row a"]
    assert (
        "model_sections" not in saved[0]
    )  # index 0 used to hold row a's section: no carry-over by index
    assert saved[1]["model_sections"] == {"z_image": {"text": "za"}, "future_model": {"x": 1}}
    assert "model_sections" not in saved[2]


# ---- backup and restore -----------------------------------------------------------------------------------------


def test_backup_before_first_section_and_restore(tmp_path: Path) -> None:
    packs = tmp_path / "packs"
    packs.mkdir()
    path = _write(packs / "p.json", [{"index": 0, "text": "row a"}])
    original = path.read_text(encoding="utf-8")

    model = PromptPackModel.load_from_file(path)
    model.save_to_file()  # no section yet: no backup
    backup = backup_path_for(path)
    assert backup.parent == tmp_path / "packs_section_backups" and not backup.exists()

    model.slots[0].model_sections = {"z_image": {"text": "za"}}
    model.save_to_file()
    assert backup.is_file() and "model_sections" not in backup.read_text(encoding="utf-8")
    first_backup = backup.read_text(encoding="utf-8")

    model.slots[0].model_sections = {"z_image": {"text": "zb"}}
    model.save_to_file()
    assert backup.read_text(encoding="utf-8") == first_backup  # never overwritten

    restore_before_sections(path)
    assert "model_sections" not in path.read_text(encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8"))["pack_data"]["slots"][0]["text"] == "row a"
    assert original  # the restored file is the version from before sections
    assert not list(packs.glob("*backup*"))


def test_copy_slot_deep_copies_model_sections(tmp_path: Path) -> None:
    from src.gui.prompt_workspace_state import PromptWorkspaceState

    path = _write(
        tmp_path / "p.json",
        [{"index": 0, "text": "row a", "model_sections": {"z_image": {"text": "za"}}}],
    )
    state = PromptWorkspaceState()
    state.load_pack(path)

    state.copy_slot(0)
    copied = state.get_slot(1)
    assert copied.model_sections == {"z_image": {"text": "za"}}
    copied.model_sections["z_image"]["text"] = (
        "changed"  # editing the copy must not touch the original
    )

    assert state.get_slot(0).model_sections == {"z_image": {"text": "za"}}


def test_unversioned_pack_is_backed_up_before_its_first_section(tmp_path: Path) -> None:
    packs = tmp_path / "packs"
    packs.mkdir()
    path = packs / "old.json"
    path.write_text(
        json.dumps({"pack_data": {"name": "old", "slots": [{"index": 0, "text": "row a"}]}}),
        encoding="utf-8",
    )
    original = path.read_text(encoding="utf-8")

    model = PromptPackModel.load_from_file(path)
    model.slots[0].model_sections = {"z_image": {"text": "za"}}
    model.save_to_file()

    backup = backup_path_for(path)
    assert backup.is_file()
    assert backup.read_text(encoding="utf-8") == original
    assert "model_sections" in path.read_text(encoding="utf-8")


def test_restore_without_backup_is_refused(tmp_path: Path) -> None:
    (tmp_path / "packs").mkdir()
    path = _write(tmp_path / "packs" / "p.json", [{"index": 0, "text": "row"}])
    with pytest.raises(FileNotFoundError):
        restore_before_sections(path)


def test_text_export_warns_that_sections_are_dropped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "packs").mkdir()
    path = _write(
        tmp_path / "packs" / "p.json",
        [{"index": 0, "text": "row", "model_sections": {"z_image": ZSECTION}}],
    )
    with caplog.at_level(logging.WARNING):
        export_prompt_pack(path, tmp_path / "out.txt")
    assert "model sections" in caplog.text
