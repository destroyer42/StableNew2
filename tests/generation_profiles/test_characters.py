"""CHAR-TRAIN-2A: the Character record."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from src.generation_profiles import characters
from src.generation_profiles.characters import CharacterLora, CharacterShelf, setup_missing
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import (
    GenerationProfileStore,
    ProfileStoreError,
    RecipeChanged,
    RecipeGone,
)

READY = {
    "trigger": "chr_a",
    "class_word": "woman",
    "build_phrase": "average build",
    "confirmed_adult": True,
    "confirmed_ai_generated": True,
}


@pytest.fixture
def shelf(tmp_path: Path) -> CharacterShelf:
    return CharacterShelf(GenerationProfileStore(tmp_path / "store"))


def picture(folder: Path, number: int) -> Path:
    path = folder / f"picture{number}.png"
    Image.new("RGB", (8, 8), (number, 0, 0)).save(path)
    return path


def test_each_save_is_a_new_revision_and_the_old_file_is_untouched(shelf: CharacterShelf) -> None:
    first = shelf.create("Character A", trigger="chr_a", traits=(" red hair ", ""))
    path = shelf.store.root / "profiles/character" / first.character_id / "r0001.json"
    before = path.read_bytes()
    lora = CharacterLora("stills", "a.safetensors", "0" * 64, 0.8, "run-0001")
    second = shelf.save(first.character_id, expected_revision=1, trigger="chr_b", loras=(lora,))
    assert (first.revision, second.revision) == (1, 2)
    assert first.traits == ("red hair",)
    assert path.read_bytes() == before
    assert shelf.revisions(first.character_id) == [first, second]
    assert shelf.list_latest() == [second]


def test_a_save_from_an_old_revision_is_refused(shelf: CharacterShelf) -> None:
    made = shelf.create("Character A")
    shelf.save(made.character_id, expected_revision=1, notes="one")
    with pytest.raises(RecipeChanged):
        shelf.save(made.character_id, expected_revision=1, notes="two")
    with pytest.raises(RecipeChanged):
        shelf.archive(made.character_id, expected_revision=1)
    assert [item.notes for item in shelf.revisions(made.character_id)] == ["", "one"]


def test_archive_and_restore_keep_every_revision_and_picture(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made = shelf.create("Character A", pictures=[picture(tmp_path, 1)])
    saved = shelf.save(made.character_id, expected_revision=1, notes="kept")
    kept = shelf.reference_path(made.character_id, saved.references[0])
    entry = shelf.archive(made.character_id, expected_revision=2)
    assert shelf.list_latest() == []
    assert [item.latest for item in shelf.archived()] == [saved]
    assert kept.is_file()
    with pytest.raises(RecipeGone):
        shelf.save(made.character_id, expected_revision=2, notes="back")
    assert shelf.restore(entry) == saved
    assert shelf.archived() == []
    assert shelf.revisions(made.character_id) == [made, saved]


def test_an_unreadable_newest_revision_is_skipped_and_never_replaced(shelf: CharacterShelf) -> None:
    made = shelf.create("Character A")
    broken = shelf.store.root / "profiles/character" / made.character_id / "r0002.json"
    broken.write_text("{", encoding="utf-8")
    assert shelf.latest(made.character_id) == made
    assert shelf.save(made.character_id, expected_revision=1, notes="x").revision == 3
    assert broken.read_text(encoding="utf-8") == "{"


def test_pictures_are_copied_by_content_and_survive_the_original(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    source = picture(tmp_path, 1)
    data = source.read_bytes()
    made = shelf.create("Character A", pictures=[source, source])
    (reference,) = made.references
    source.unlink()
    copy = shelf.reference_path(made.character_id, reference)
    assert copy.name == f"{reference.sha256[:16]}.png"
    assert copy.read_bytes() == data
    assert shelf.reference_problems(made) == []
    bare = shelf.save(made.character_id, expected_revision=1, references=())
    assert bare.references == ()
    assert copy.is_file(), "taking a picture off the record deletes nothing"
    copy.write_bytes(b"other")
    assert shelf.reference_problems(made) == [f"{copy.name} has changed"]


def test_at_most_eight_pictures_and_only_pictures(shelf: CharacterShelf, tmp_path: Path) -> None:
    pictures = [picture(tmp_path, number) for number in range(9)]
    made = shelf.create("Character A", pictures=pictures[:8])
    assert len(made.references) == 8
    with pytest.raises(ProfileError, match="at most 8"):
        shelf.save(made.character_id, expected_revision=1, pictures=pictures[8:])
    text = tmp_path / "notes.png"
    text.write_text("no picture", encoding="utf-8")
    with pytest.raises(ProfileStoreError, match=r"notes\.png"):
        shelf.create("Character B", pictures=[text])
    assert shelf.list_latest() == [made]


@pytest.mark.parametrize(
    "bad",
    [
        {"name": " "},
        {"trigger": "two words"},
        {"class_word": "person"},
        {"confirmed_adult": "yes"},
        {"traits": "red hair"},
        {"revision": 9},
    ],
)
def test_a_bad_field_is_refused_and_nothing_is_written(shelf: CharacterShelf, bad: dict) -> None:
    with pytest.raises(ProfileError):
        shelf.create(**{"name": "Character A", **bad})
    assert shelf.list_latest() == []


def test_set_up_needs_both_confirmations(shelf: CharacterShelf, tmp_path: Path) -> None:
    made = shelf.create("Character A", pictures=[picture(tmp_path, 1)], **READY)
    assert setup_missing(made) == ()
    for field, word in (("confirmed_adult", "adult"), ("confirmed_ai_generated", "AI-generated")):
        values = {**READY, field: False}
        other = shelf.create("Character B", pictures=[picture(tmp_path, 1)], **values)
        (missing,) = setup_missing(other)
        assert word in missing


def test_a_record_from_before_the_plan_opens_with_its_values_and_keeps_every_field(
    shelf: CharacterShelf,
) -> None:
    made = shelf.create("Character A", notes="kept", traits=("red hair",), **READY)
    path = shelf.store.root / "profiles/character" / made.character_id / "r0001.json"
    old = json.loads(path.read_text(encoding="utf-8"))
    for name in ("lora_type", "focus", "use", "phone_receipt"):
        del old[name]
    path.write_text(json.dumps(old), encoding="utf-8")

    opened = CharacterShelf(GenerationProfileStore(shelf.store.root)).latest(made.character_id)
    assert opened == made
    assert (opened.lora_type, opened.focus, opened.use) == ("character", ("face", "body"), "stills")

    shelf.save(made.character_id, expected_revision=1, focus=("hands", "face"), use="video")
    new = json.loads(path.with_name("r0002.json").read_text(encoding="utf-8"))
    assert set(old) <= set(new)
    changing = {"revision", "created_at"}
    assert {k: v for k, v in new.items() if k in old and k not in changing} == {
        k: v for k, v in old.items() if k not in changing
    }
    assert (new["focus"], new["use"]) == (["face", "hands"], "video")


@pytest.mark.parametrize(
    "bad",
    [
        {"lora_type": "outfit"},
        {"lora_type": "other"},
        {"focus": ("body",)},
        {"focus": ("face", "feet")},
        {"use": "print"},
    ],
)
def test_a_plan_that_cannot_be_trained_is_refused(shelf: CharacterShelf, bad: dict) -> None:
    made = shelf.create("Character A")
    with pytest.raises(ProfileError):
        shelf.save(made.character_id, expected_revision=1, **bad)
    assert shelf.latest(made.character_id) == made


def test_a_later_save_does_not_carry_the_phones_receipt(shelf: CharacterShelf) -> None:
    made = shelf.create("Character A")
    phone = shelf.save(made.character_id, expected_revision=1, use="video", phone_receipt="r1")
    assert phone.phone_receipt == "r1"
    assert shelf.save(made.character_id, expected_revision=2, notes="pc").phone_receipt == ""


def files(shelf: CharacterShelf) -> list[str]:
    base = shelf.store.root
    return sorted(str(path.relative_to(base)) for path in base.rglob("*") if path.is_file())


def test_a_picture_that_cannot_be_read_stops_the_save_before_any_copy(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made = shelf.create("Character A")
    before = files(shelf)
    text = tmp_path / "notes.png"
    text.write_text("no picture", encoding="utf-8")

    with pytest.raises(ProfileStoreError):
        shelf.save(made.character_id, expected_revision=1, pictures=[picture(tmp_path, 1), text])

    assert files(shelf) == before


@pytest.mark.parametrize("fails", ["second copy", "record"])
def test_a_save_that_fails_halfway_leaves_nothing(
    shelf: CharacterShelf, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    kept = picture(tmp_path, 1)
    made = shelf.create("Character A", pictures=[kept])
    before = files(shelf)
    real, calls = characters.atomic_publish_bytes, []

    def copy(target: Path, data: bytes) -> None:
        calls.append(target)
        if fails == "second copy" and len(calls) == 2:
            raise OSError("disk full")
        real(target, data)

    def record(*_args: object, **_more: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(characters, "atomic_publish_bytes", copy)
    if fails == "record":
        monkeypatch.setattr(characters, "atomic_publish_json", record)
    # The first is already a reference: its copy is not this save's, so it stays.
    pictures = [kept, picture(tmp_path, 2), picture(tmp_path, 3)]
    with pytest.raises(ProfileStoreError, match="disk full"):
        shelf.save(made.character_id, expected_revision=1, pictures=pictures)

    assert len(calls) == 2
    assert files(shelf) == before
    assert shelf.latest(made.character_id) == made


def test_an_approved_angle_is_copied_by_content_and_a_changed_file_is_not(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made = shelf.create("Character A")
    source = picture(tmp_path, 1)
    digest = characters.sha256_file(source)
    given = (made.character_id, source, digest, "front", "f" * 64, "run-0001")
    view = shelf.keep_view(*given)
    assert view is not None and shelf.keep_view(*given) == view
    saved = shelf.save(made.character_id, expected_revision=1, views=(view,))
    assert shelf.latest(made.character_id) == saved and saved.views == (view,)
    source.write_bytes(picture(tmp_path, 2).read_bytes())
    assert shelf.keep_view(*given) is None
    source.unlink()
    assert shelf.keep_view(*given) is None
    assert shelf.view_path(made.character_id, view).is_file()


def test_characters_are_listed_in_the_pickers_order(shelf: CharacterShelf) -> None:
    for name in ("mira 10", "Zed", "Mira 2", "anna"):
        shelf.create(name=name)

    assert [one.name for one in shelf.list_latest()] == ["anna", "Mira 2", "mira 10", "Zed"]
