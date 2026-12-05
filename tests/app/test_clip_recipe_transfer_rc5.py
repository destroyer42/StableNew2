"""RECIPES-3 RC-5: export clip recipes to one ``stablenew.clip_recipes.v1`` file and import it.

Hermetic: a real profile service over a temporary folder; no GPU, ComfyUI, gateway, network or live app.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.app.clip_recipe_library import library_for
from src.app.clip_recipe_transfer import (
    FILE_MAX_BYTES,
    RECIPES_MAX,
    SCHEMA,
    TransferError,
    export_file,
    import_document,
    import_file,
    parse_file_text,
)
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.identity import ModelIdentityResolver


def _library(root: Path):
    service = GenerationProfileService(GenerationProfileStore(root), ModelIdentityResolver())
    return library_for(service)


@pytest.fixture
def library(tmp_path):
    return _library(tmp_path / "one")


@pytest.fixture
def other(tmp_path):
    return _library(tmp_path / "two")


def _fill(library) -> None:
    library.save(
        "Slow turn",
        "make_video",
        {
            "duration_seconds": 3.4,
            "motion": "turns slowly",
            "prompt": "a garden",
            "seed": 7,
            "smooth": False,
        },
    )
    library.save("Again, calmer", "rerun_clip", {"motion": "calmer", "duration_seconds": 3})
    library.save("Next beat", "continue_clip", {"prompt": "she walks on", "frame": "last"})
    library.save("Only words", "make_video", {"motion": "a gentle pan"})


def _content(library) -> list[tuple]:
    return sorted(
        (r.name, r.target, r.settings_version, dict(r.values)) for r in library.snapshot().entries
    )


def _entry(name="Entry", target="make_video", values=None, version=1, **extra):
    return {
        "name": name,
        "target": target,
        "settings_version": version,
        "values": {"motion": "drifts"} if values is None else values,
        **extra,
    }


def _file(tmp_path: Path, entries, schema: str = SCHEMA) -> Path:
    path = tmp_path / "in.json"
    path.write_text(json.dumps({"schema": schema, "recipes": entries}), encoding="utf-8")
    return path


# -- the file ----------------------------------------------------------------------------------------------------------


def test_export_writes_one_versioned_file_with_only_what_a_recipe_is(library, tmp_path) -> None:
    _fill(library)
    path = tmp_path / "out.json"
    made = export_file(library, path)
    document = json.loads(path.read_text(encoding="utf-8"))

    assert made.count == 4 and made.path == str(path)
    assert document["schema"] == SCHEMA == "stablenew.clip_recipes.v1"
    assert len(document["recipes"]) == 4
    for entry in document["recipes"]:  # no id, revision, provenance, receipt or time travels
        assert set(entry) == {"name", "target", "settings_version", "values"}
    assert "clip-" not in path.read_text(encoding="utf-8")


def test_export_of_chosen_recipes_only_and_of_nothing(library, tmp_path) -> None:
    _fill(library)
    one = next(r for r in library.snapshot().entries if r.name == "Next beat")
    path = tmp_path / "one.json"
    assert export_file(library, path, [one.recipe_id, "no-such-id"]).count == 1
    assert [e["name"] for e in json.loads(path.read_text(encoding="utf-8"))["recipes"]] == [
        "Next beat"
    ]
    with pytest.raises(TransferError, match="no recipes"):
        export_file(library, tmp_path / "none.json", ["no-such-id"])
    assert not (tmp_path / "none.json").exists()


def test_export_to_an_unwritable_path_is_a_plain_refusal(library, tmp_path) -> None:
    _fill(library)
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(TransferError, match="could not be written"):
        export_file(library, blocker / "inside.json")


def test_export_then_import_into_an_empty_store_gives_equal_recipes(
    library, other, tmp_path
) -> None:
    _fill(library)
    path = tmp_path / "out.json"
    export_file(library, path)

    report = import_file(other, path)

    assert report.imported == 4 and report.skipped == 0 and report.duplicates == 0
    assert _content(other) == _content(library)
    assert report.text() == report.summary()  # nothing to explain: every entry came across plainly
    made = other.snapshot().entries
    assert all(r.revision == 1 and r.provenance.get("surface") == "desktop" for r in made)
    assert all(r.provenance.get("made_as") == "import" for r in made)


# -- a file that is not a recipe file ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("this is not json", "not a readable"),
        ("[]", "not a StableNew clip recipe file"),
        ('{"recipes": []}', "not a StableNew clip recipe file"),
        ('{"schema": "something.else.v1", "recipes": [{}]}', "not a StableNew clip recipe file"),
        (f'{{"schema": "{SCHEMA}"}}', "no list of recipes"),
        (f'{{"schema": "{SCHEMA}", "recipes": []}}', "holds no recipes"),
        (f'{{"schema": "{SCHEMA}", "recipes": {{}}}}', "no list of recipes"),
        (f'{{"schema": "{SCHEMA}", "schema": "x", "recipes": [{{}}]}}', "appears twice"),
        (f'{{"schema": "{SCHEMA}", "recipes": [{{"values": {{"seed": NaN}}}}]}}', "NaN"),
        (f'{{"schema": "{SCHEMA}", "recipes": [{{"values": {{"seed": Infinity}}}}]}}', "Infinity"),
    ],
)
def test_a_file_that_is_not_a_recipe_file_is_refused_whole(library, tmp_path, text, words) -> None:
    path = tmp_path / "bad.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(TransferError, match=words):
        import_file(library, path)
    assert library.snapshot().entries == ()


def test_a_deeply_nested_file_is_refused_not_crashed_on(library, tmp_path) -> None:
    path = tmp_path / "deep.json"
    path.write_text(
        '{"schema": "' + SCHEMA + '", "recipes": ' + "[" * 100000 + "]" * 100000 + "}",
        encoding="utf-8",
    )
    with pytest.raises(TransferError, match="not a readable"):
        import_file(library, path)


def test_nesting_over_the_limit_is_refused_by_count_not_by_the_platforms_recursion_limit() -> None:
    from src.app.clip_recipe_transfer import NESTING_MAX

    def nested(levels: int) -> str:
        return '{"schema": "' + SCHEMA + '", "recipes": ' + "[" * levels + "]" * levels + "}"

    with pytest.raises(TransferError, match="nests deeper"):
        parse_file_text(nested(NESTING_MAX + 1))
    # at the limit the shallow-file check passes (the entries are then judged one by one)
    assert len(parse_file_text(nested(NESTING_MAX - 1))) == 1
    # brackets inside strings do not count
    text = json.dumps({"schema": SCHEMA, "recipes": [{"name": "[" * 500 + "{" * 500}]})
    assert len(parse_file_text(text)) == 1


def test_wrong_version_is_refused_whole_and_says_which(library, tmp_path) -> None:
    path = _file(tmp_path, [_entry()], schema="stablenew.clip_recipes.v2")
    with pytest.raises(TransferError, match=r"stablenew\.clip_recipes\.v2.*reads.*v1"):
        import_file(library, path)
    assert library.snapshot().entries == ()


def test_size_count_encoding_and_missing_file_limits(library, tmp_path) -> None:
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (FILE_MAX_BYTES + 1))
    with pytest.raises(TransferError, match="too big"):
        import_file(library, big)
    with pytest.raises(TransferError, match="at most 500"):
        import_file(library, _file(tmp_path, [_entry(f"R{n}") for n in range(RECIPES_MAX + 1)]))
    latin = tmp_path / "latin.json"
    latin.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(TransferError, match="UTF-8"):
        import_file(library, latin)
    with pytest.raises(TransferError, match="could not be read"):
        import_file(library, tmp_path / "missing.json")
    assert library.snapshot().entries == ()


def test_a_byte_order_mark_is_tolerated(library, tmp_path) -> None:
    path = tmp_path / "bom.json"
    path.write_text(json.dumps({"schema": SCHEMA, "recipes": [_entry()]}), encoding="utf-8-sig")
    assert import_file(library, path).imported == 1


# -- never overwrites, never silently ----------------------------------------------------------------------------------


def test_importing_the_same_file_twice_makes_no_second_copy(library, tmp_path) -> None:
    _fill(library)
    path = tmp_path / "out.json"
    export_file(library, path)
    before = _content(library)
    ids = {r.recipe_id for r in library.snapshot().entries}

    report = import_file(library, path)

    assert report.imported == 0 and report.duplicates == 4 and report.skipped == 0
    assert "already in the library" in report.text()
    assert _content(library) == before
    assert {r.recipe_id for r in library.snapshot().entries} == ids


def test_a_name_in_use_with_other_values_is_renamed_and_the_old_recipe_is_untouched(
    library, tmp_path
) -> None:
    mine = library.save("Slow turn", "make_video", {"motion": "my words"})
    path = _file(tmp_path, [_entry("slow TURN", values={"motion": "their words"})])

    report = import_file(library, path)

    assert report.renamed == 1 and report.imported == 1
    assert "as “slow TURN copy”" in report.text()
    kept = library.load(mine.recipe_id)
    assert (
        kept.revision == 1
        and dict(kept.values) == {"motion": "my words"}
        and kept.name == "Slow turn"
    )
    assert library.history(mine.recipe_id) == [kept]  # no revision was added to it
    assert sorted(r.name for r in library.snapshot().entries) == ["Slow turn", "slow TURN copy"]


def test_the_same_name_on_another_form_is_not_a_clash(library, tmp_path) -> None:
    library.save("Walk", "make_video", {"motion": "walks"})
    report = import_file(
        library, _file(tmp_path, [_entry("Walk", "continue_clip", {"prompt": "on"})])
    )
    assert report.renamed == 0 and report.imported == 1


def test_clashes_inside_the_file_and_repeated_clashes_get_numbered_names(library, tmp_path) -> None:
    library.save("A", "make_video", {"motion": "mine"})
    entries = [
        _entry("A", values={"motion": "one"}),
        _entry("A", values={"motion": "one"}),  # the same again: a duplicate of the one just made
        _entry("A", values={"motion": "two"}),
    ]
    report = import_file(library, _file(tmp_path, entries))

    assert [i.outcome for i in report.items] == ["renamed", "duplicate", "renamed"]
    assert sorted(r.name for r in library.snapshot().entries) == ["A", "A copy", "A copy 2"]


def test_an_entrys_own_id_revision_and_provenance_are_never_used(library, tmp_path) -> None:
    mine = library.save("Mine", "make_video", {"motion": "mine"})
    sneaky = _entry(
        "Sneaky",
        recipe_id=mine.recipe_id,
        revision=9,
        provenance={"receipt": "r-1", "surface": "phone", "owner": "x"},
    )
    report = import_file(library, _file(tmp_path, [sneaky]))

    assert report.imported == 1
    assert library.load(mine.recipe_id).revision == 1
    made = next(r for r in library.snapshot().entries if r.name == "Sneaky")
    assert made.recipe_id != mine.recipe_id and made.revision == 1
    assert "receipt" not in made.provenance and made.provenance["surface"] == "desktop"


# -- unsafe or unusable entries are refused one by one -----------------------------------------------------------------


def test_unsafe_and_unusable_entries_are_skipped_and_the_rest_still_import(
    library, tmp_path
) -> None:
    entries = [
        _entry("Good"),
        _entry("Path in words", values={"prompt": "a walk <lora:..\\..\\secret:1>"}),
        _entry("Drive tag", values={"prompt": "<lora:C:evil:1>"}),
        _entry("Unknown setting", values={"motion": "ok", "api_token": "abc"}),
        _entry("Nested value", values={"motion": {"a": 1}}),
        _entry("Not a number", values={"duration_seconds": "long"}),
        _entry("Unknown engine", values={"workflow_id": "no.such.engine"}),
        _entry("Other form", "make_picture"),
        _entry("Nothing in it", values={}),
        _entry("x" * 61),
        _entry("Line\nbreak"),
        _entry("", values={"motion": "nameless"}),
        _entry("Future", version=99),
        _entry("Bad version", version="1"),
        {"name": "No values", "target": "make_video", "settings_version": 1},
        "not an entry",
    ]
    report = import_file(library, _file(tmp_path, entries))

    assert report.imported == 1 and report.skipped == 15
    assert [r.name for r in library.snapshot().entries] == ["Good"]
    text = report.text()
    assert "Skipped “Path in words”: “Prompt” holds a value this PC does not accept" in text
    assert "“Drive tag”" in text and "file path or file tag" in text
    assert "Skipped “Unknown setting”: “api_token” is not a setting of this form" in text
    assert "“Nested value”" in text and "“Not a number”" in text
    assert "Skipped “Unknown engine”" in text and "not offered here" in text
    assert "Skipped “Other form”: it is for a form this StableNew does not have" in text
    assert "Skipped “Nothing in it”: it holds no settings" in text
    assert "longer than 60 characters" in text and "control characters" in text
    assert "Skipped “Future”: it was made for a newer version of the form" in text
    assert "Entry 16" in text  # an entry that is not even an object is named by its position


def test_helper_slots_that_name_a_path_are_refused(library, tmp_path) -> None:
    report = import_file(
        library,
        _file(
            tmp_path, [_entry("Helper", values={"motion": "ok", "helper_1": "..\\x.safetensors"})]
        ),
    )
    assert report.skipped == 1 and library.snapshot().entries == ()


def test_numbers_outside_a_bound_are_moved_and_text_one_line_and_both_are_said(
    library, tmp_path
) -> None:
    entries = [
        _entry("Too long a clip", values={"motion": "a\nb  c", "duration_seconds": 100000}),
    ]
    report = import_file(library, _file(tmp_path, entries))

    assert report.imported == 1
    made = library.snapshot().entries[0]
    assert made.values["motion"] == "a b c"  # one line, as the store requires
    assert made.values["duration_seconds"] < 100000
    assert "Adjusted:" in report.text() and "Length" in report.text()


def test_an_older_form_version_is_kept_as_it_was_saved(library, tmp_path) -> None:
    report = import_file(
        library, _file(tmp_path, [_entry("Old", "continue_clip", {"prompt": "on"}, version=1)])
    )
    assert report.imported == 1
    assert library.snapshot().entries[0].settings_version == 1


def test_import_document_reports_every_entry_in_order(library) -> None:
    report = import_document(library, [_entry("One"), "x", _entry("Three")])
    assert [(i.position, i.outcome) for i in report.items] == [
        (1, "imported"),
        (2, "skipped"),
        (3, "imported"),
    ]
    assert report.summary() == "2 imported, 1 skipped."
    assert len(report.recipe_ids) == 2


def test_parse_file_text_returns_the_entries() -> None:
    assert parse_file_text(json.dumps({"schema": SCHEMA, "recipes": [{"a": 1}]})) == [{"a": 1}]


def test_importing_a_file_again_after_a_rename_is_still_a_duplicate(library, tmp_path) -> None:
    library.save("Slow turn", "make_video", {"motion": "mine"})
    path = _file(tmp_path, [_entry("Slow turn", values={"motion": "theirs"})])

    assert import_file(library, path).renamed == 1
    again = import_file(library, path)

    assert again.imported == 0 and again.duplicates == 1
    assert sorted(r.name for r in library.snapshot().entries) == ["Slow turn", "Slow turn copy"]
