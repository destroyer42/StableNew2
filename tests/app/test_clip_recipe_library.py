"""RECIPES-3 RC-0 on the PC: the clip recipe library is safe to share between the desktop and the phone.

The three owner-reported bugs each have a regression test that fails on the code before RC-0:

* a save brings a deleted recipe back (``test_a_save_never_brings_back_a_deleted_recipe*``);
* a delete wipes the history (``test_delete_archives_and_restore_returns_every_revision_byte_identical*``);
* a save made between the phone's compile and apply is silently superseded (``test_a_save_between_compile_and_apply*``).

Hermetic: a real profile service over a temporary store, the phone handler's own compile and apply, and no GPU,
ComfyUI, gateway or network. The profile directory's write lock is exercised with real threads.
"""

from __future__ import annotations

import json
import statistics
import threading
import time
from pathlib import Path

import pytest

from src.app.clip_recipe_library import (
    RecipeChanged,
    RecipeGone,
    RecipeInvalid,
    library_for,
)
from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_engines import engine_catalog
from src.app.phone_control.sections_recipes import recipe_pages
from src.app.review_gateway_protocol import ControlRequest
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.contract import KIND_CUSTOM
from src.generation_profiles.identity import ModelIdentityResolver
from src.generation_profiles.recipe_order import RECEIPTS_KEPT, load_order, save_order
from src.generation_profiles.store import store_state
from src.generation_profiles.video_recipes import VideoRecipe
from tests.app import test_phone_control_recipes as saved
from tests.app.test_phone_control_recipes import _compile, _handler, _save

context, picture, service = saved.context, saved.picture, saved.service  # the P5 fixtures


def _made(service, name="Slow turn", **values):
    return service.video_recipes.save(name, "make_video", values or {"motion": "turns slowly"})


def _delete_request(recipe_id: str) -> ControlRequest:
    return ControlRequest("recipe_delete", "prepare", {"recipe": recipe_id}, {})


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


# -- bug 1: a save never brings a deleted recipe back ---------------------------------------------------------------


def test_a_save_never_brings_back_a_deleted_recipe(service):
    first = _made(service)
    service.video_recipes.save(
        "Slow turn", "make_video", {"motion": "x"}, recipe_id=first.recipe_id
    )
    library = library_for(service)
    library.delete(first.recipe_id, surface="desktop")

    with pytest.raises(RecipeGone):
        library.save("Slow turn", "make_video", {"motion": "y"}, recipe_id=first.recipe_id)
    with pytest.raises(RecipeGone):
        service.video_recipes.save(
            "Slow turn", "make_video", {"motion": "y"}, recipe_id=first.recipe_id
        )

    assert service.video_recipes.list_latest() == []
    assert not (service.store.root / "profiles" / "video" / first.recipe_id).exists()


def test_a_save_never_brings_back_a_recipe_deleted_after_the_phone_prepared_it(service, context):
    handler = _handler(service)
    made = _made(service)
    request = _save(
        "Slow turn",
        made.recipe_id,
        **{"for": "make_video", "values": {"motion": "edited"}, "revision": 1},
    )
    compiled = _compile(handler, context, request)

    library_for(service).delete(
        made.recipe_id, surface="desktop"
    )  # deleted on the desktop meanwhile
    with pytest.raises(ActionRefused) as refused:
        compiled.apply("receipt-late")

    assert refused.value.detail == "choice_unavailable"
    assert service.video_recipes.list_latest() == []


def test_a_picture_recipe_is_not_brought_back_either(service):
    model = ModelIdentityResolver().resolve("m.safetensors").identity
    profile = service.store.save_custom("Look", model, {"steps": 20})
    service.delete_custom(profile.profile_id, surface="phone")

    with pytest.raises(RecipeGone):
        service.store.save_custom(
            "Look", model, {"steps": 25}, profile_id=profile.profile_id, must_exist=True
        )
    assert service.store.list_latest(KIND_CUSTOM) == []


# -- bug 2: delete keeps every revision ------------------------------------------------------------------------------


def test_delete_archives_and_restore_returns_every_revision_byte_identical(service):
    first = _made(service)
    for number in range(2, 5):
        service.video_recipes.save(
            "Slow turn", "make_video", {"motion": f"edit {number}"}, recipe_id=first.recipe_id
        )
    folder = service.store.root / "profiles" / "video" / first.recipe_id
    before = _tree(folder)
    assert len(before) == 4
    library = library_for(service)

    entry = library.delete(first.recipe_id, expected_revision=4, surface="phone", receipt="d-1")

    assert not folder.exists() and library.snapshot().entries == ()
    assert (entry.recipe_id, entry.surface, entry.receipt, entry.revisions) == (
        first.recipe_id,
        "phone",
        "d-1",
        4,
    )
    assert [item.entry_id for item in library.deleted()] == [entry.entry_id]
    assert entry.latest is not None and entry.latest.revision == 4

    restored = library.restore(entry.entry_id)

    assert restored.recipe_id == first.recipe_id and restored.revision == 4
    assert _tree(folder) == before  # every revision, byte for byte, and no marker left behind
    assert library.deleted() == []
    assert [item.revision for item in library.history(first.recipe_id)] == [4, 3, 2, 1]


def test_a_phone_delete_is_an_archive_move_not_a_purge(service, context):
    made = _made(service)
    compiled = _compile(_handler(service), context, _delete_request(made.recipe_id))
    assert any("archive" in line for line in compiled.lines)

    compiled.apply("receipt-del")

    assert service.video_recipes.list_latest() == []
    [entry] = library_for(service).deleted()
    assert entry.recipe_id == made.recipe_id and entry.surface == "phone"
    assert library_for(service).restore(entry.entry_id).name == "Slow turn"


def test_a_deleted_picture_recipe_is_archived_with_its_revisions(service):
    model = ModelIdentityResolver().resolve("m.safetensors").identity
    profile = service.store.save_custom("Look", model, {"steps": 20})
    service.store.save_custom("Look", model, {"steps": 22}, profile_id=profile.profile_id)

    assert service.delete_custom(profile.profile_id, surface="phone", receipt="p-1")

    assert service.store.list_latest(KIND_CUSTOM) == []
    [item] = service.store.archived(KIND_CUSTOM)
    assert item["profile_id"] == profile.profile_id and item["receipt"] == "p-1"
    assert sorted(p.name for p in Path(item["path"]).iterdir()) == [
        "deleted.json",
        "r0001.json",
        "r0002.json",
    ]
    service.store.restore_archived(KIND_CUSTOM, item["entry_id"])
    assert [p.revision for p in service.store.revisions(KIND_CUSTOM, profile.profile_id)] == [1, 2]


def test_a_restore_never_overwrites_a_recipe_that_exists_again(service):
    made = _made(service)
    library = library_for(service)
    entry = library.delete(made.recipe_id)
    folder = service.store.root / "profiles" / "video" / made.recipe_id
    folder.mkdir(parents=True)
    (folder / "r0001.json").write_text("{}", encoding="utf-8")

    with pytest.raises(Exception, match="exists again"):
        library.restore(entry.entry_id)
    assert (folder / "r0001.json").read_text(encoding="utf-8") == "{}"
    with pytest.raises(RecipeGone):
        library.restore("not-an-entry__2026")


# -- bug 3 (the PC's half): a save never adds a setting the recipe did not ask for ------------------------------------


def test_a_clip_recipe_saved_without_smoothing_does_not_gain_it(service, context):
    handler = _handler(service)
    compiled = _compile(
        handler, context, _save("No smooth key", **{"for": "make_video", "values": {"motion": "m"}})
    )
    made = compiled.apply("receipt-smooth")["recipe"]["id"]
    again = _compile(
        handler,
        context,
        _save(
            "No smooth key",
            made,
            **{"for": "make_video", "values": {"prompt": "p"}, "revision": 1},
        ),
    )
    again.apply("receipt-smooth-2")

    assert "smooth" not in service.video_recipes.load(made, 1).values
    assert "smooth" not in service.video_recipes.load(made).values


# -- concurrent writers ----------------------------------------------------------------------------------------------


def test_two_threads_saving_one_revision_one_succeeds_and_one_gets_recipe_changed(tmp_path):
    root = tmp_path / "shared"
    first = _made(GenerationProfileService(GenerationProfileStore(root), ModelIdentityResolver()))
    barrier = threading.Barrier(2)
    outcomes: list[object] = []

    def writer(word: str) -> None:
        # Each thread builds its own service and store object over the one directory, as the app's threads do.
        mine = library_for(
            GenerationProfileService(GenerationProfileStore(root), ModelIdentityResolver())
        )
        barrier.wait()
        try:
            outcomes.append(
                mine.save(
                    "Slow turn",
                    "make_video",
                    {"motion": word},
                    recipe_id=first.recipe_id,
                    expected_revision=1,
                )
            )
        except RecipeChanged as error:
            outcomes.append(error)

    threads = [threading.Thread(target=writer, args=(word,)) for word in ("one", "two")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    wrote = [item for item in outcomes if not isinstance(item, Exception)]
    refused = [item for item in outcomes if isinstance(item, RecipeChanged)]
    assert len(wrote) == 1 and len(refused) == 1
    history = library_for(
        GenerationProfileService(GenerationProfileStore(root), ModelIdentityResolver())
    ).history(first.recipe_id)
    assert [item.revision for item in history] == [2, 1]
    assert history[0].values["motion"] == wrote[0].values["motion"]


def test_a_save_between_compile_and_apply_refuses_settings_stale(service, context):
    handler = _handler(service)
    made = _made(service)
    compiled = _compile(
        handler,
        context,
        _save(
            "Slow turn",
            made.recipe_id,
            **{"for": "make_video", "values": {"motion": "phone edit"}, "revision": 1},
        ),
    )
    library_for(service).save(
        "Slow turn",
        "make_video",
        {"motion": "desktop edit"},
        recipe_id=made.recipe_id,
        expected_revision=1,
        surface="desktop",
    )

    with pytest.raises(ActionRefused) as refused:
        compiled.apply("receipt-stale")

    assert refused.value.detail == "settings_stale"
    assert [item.values["motion"] for item in library_for(service).history(made.recipe_id)] == [
        "desktop edit",
        "turns slowly",
    ]


def test_a_by_name_save_between_compile_and_apply_refuses_too(service, context):
    handler = _handler(service)
    made = _made(service)
    compiled = _compile(
        handler,
        context,
        _save("slow turn", **{"for": "make_video", "values": {"prompt": "by name"}}),
    )
    library_for(service).save(
        "Slow turn", "make_video", {"motion": "x"}, recipe_id=made.recipe_id, surface="desktop"
    )

    with pytest.raises(ActionRefused) as refused:
        compiled.apply("receipt-by-name")
    assert refused.value.detail == "settings_stale"


def test_two_writers_of_the_order_cannot_both_win(service):
    one, two = _made(service, "One"), _made(service, "Two")
    library = library_for(service)
    library.reorder([one.recipe_id, two.recipe_id], 0, surface="desktop", receipt="o-1")

    with pytest.raises(RecipeChanged):
        library.reorder([two.recipe_id, one.recipe_id], 0, surface="phone", receipt="o-2")
    assert load_order(service.store).order == (one.recipe_id, two.recipe_id)

    # The order file is replaced, not published once: a second and third revision are written.
    library.reorder([two.recipe_id, one.recipe_id], 1, surface="phone", receipt="o-3")
    library.reorder([one.recipe_id, two.recipe_id], 2, surface="phone", receipt="o-4")
    assert load_order(service.store).revision == 3


# -- receipts --------------------------------------------------------------------------------------------------------


def test_a_replayed_by_name_save_is_answered_after_a_later_desktop_edit(service, context):
    handler = _handler(service)
    compiled = _compile(
        handler, context, _save("Kept", **{"for": "make_video", "values": {"motion": "first"}})
    )
    first = compiled.apply("receipt-replay")
    recipe_id = first["recipe"]["id"]
    library_for(service).save(
        "Kept",
        "make_video",
        {"motion": "desktop"},
        recipe_id=recipe_id,
        expected_revision=1,
        surface="desktop",
    )
    library_for(service).save(
        "Kept", "make_video", {"motion": "again"}, recipe_id=recipe_id, surface="desktop"
    )

    assert handler.done_before(context, "receipt-replay") == first
    assert compiled.apply("receipt-replay") == first  # not applied a second time

    assert [item.revision for item in library_for(service).history(recipe_id)] == [3, 2, 1]


def test_a_replayed_delete_is_answered_not_refused(service, context):
    handler = _handler(service)
    made = _made(service)
    compiled = _compile(handler, context, _delete_request(made.recipe_id))
    done = compiled.apply("receipt-d")

    assert handler.done_before(context, "receipt-d") == done
    assert compiled.apply("receipt-d") == done
    assert len(library_for(service).deleted()) == 1


def test_a_replayed_order_is_answered_for_the_last_twenty_receipts(service, context):
    handler = _handler(service)
    one, two = _made(service, "One"), _made(service, "Two")
    library = library_for(service)
    order = library.reorder([one.recipe_id, two.recipe_id], 0, surface="phone", receipt="first")
    for number in range(1, RECEIPTS_KEPT - 1):
        order = save_order(
            service.store,
            [two.recipe_id, one.recipe_id] if number % 2 else [one.recipe_id, two.recipe_id],
            receipt=f"r-{number}",
        )

    assert handler.done_before(context, "first") == {
        "order_revision": order.revision,
        "count": 2,
    }
    revision = load_order(service.store).revision
    assert library.reorder([one.recipe_id, two.recipe_id], 0, receipt="first").revision == revision
    assert load_order(service.store).revision == revision  # a replay writes nothing


# -- the phone's sections --------------------------------------------------------------------------------------------


def test_a_desktop_write_makes_the_recipes_source_due(service, context):
    handler = _handler(service)
    editor = next(
        source
        for source in handler.section_sources(context)
        if source.feature == "recipe_editor" and source.build_every == 30.0
    )
    assert editor.due is not None
    assert editor.due() is False  # nothing built yet: the cadence decides the first build
    editor.build()
    assert editor.due() is False

    library_for(service).save("From the desktop", "make_video", {"motion": "m"}, surface="desktop")

    assert editor.due() is True
    sections = {section.name: section for section in editor.build()}
    assert [r["name"] for r in sections["recipes"].body["recipes"]] == ["From the desktop"]
    assert [r["source"] for r in sections["recipes"].body["recipes"]] == ["desktop"]
    assert editor.due() is False

    # Motion ideas' star, the phone's control and a direct shelf write are writes too.
    service.video_recipes.save("Shelf", "make_video", {"motion": "n"})
    assert editor.due() is True


def test_listeners_are_told_after_every_write_on_the_writers_thread(service):
    told: list[str] = []
    library = library_for(service)
    library.add_listener(lambda: told.append(threading.current_thread().name))
    made = library.save("A", "make_video", {"motion": "m"}, surface="desktop")
    library.save("A", "make_video", {"motion": "n"}, recipe_id=made.recipe_id, surface="desktop")
    entry = library.delete(made.recipe_id)
    library.restore(entry.entry_id)
    library.reorder([made.recipe_id], 0, receipt="x")

    assert told == [threading.current_thread().name] * 5
    assert store_state(service.store.root).changes >= 5


def test_the_motion_prompt_star_saves_through_the_library(service):
    from types import SimpleNamespace

    from src.app.motion_prompts import recipe_shelf
    from src.video import motion_prompt_ideas as ideas

    app = SimpleNamespace(generation_profiles=SimpleNamespace(service=service))
    shelf = recipe_shelf(app)
    told: list[int] = []
    shelf.add_listener(lambda: told.append(1))

    idea = ideas.save_motion_prompt(shelf, "the camera pans left", surface="desktop")

    assert told == [1]
    recipe = service.video_recipes.load(idea.recipe_id)
    assert dict(recipe.values) == {"motion": "the camera pans left"}
    assert recipe.provenance["surface"] == "desktop"
    assert recipe.provenance["made_as"] == "motion_prompt"


# -- availability: keep what the form no longer offers ---------------------------------------------------------------


def _retired(service, **extra):
    return service.video_recipes.save(
        "Old engine",
        "make_video",
        {"workflow_id": "retired-engine", "motion": "m", "legacy_key": "kept", **extra},
        settings_version=1,
    )


def test_a_recipe_naming_a_removed_engine_can_be_renamed_and_keeps_the_value(service, context):
    made = _retired(service)
    compiled = _compile(
        _handler(service),
        context,
        _save("Renamed", made.recipe_id, **{"for": "make_video", "values": {}}),
    )
    compiled.apply("receipt-rename")

    latest = service.video_recipes.load(made.recipe_id)
    assert latest.revision == 2 and latest.name == "Renamed"
    assert latest.values["workflow_id"] == "retired-engine"
    assert any("not available on this PC" in line for line in compiled.lines)


def test_an_editor_that_resends_the_removed_engine_unchanged_is_accepted(service, context):
    made = _retired(service)
    compiled = _compile(
        _handler(service),
        context,
        _save(
            "Old engine",
            made.recipe_id,
            revision=1,
            **{"for": "make_video", "values": {"workflow_id": "retired-engine", "motion": "new"}},
        ),
    )
    compiled.apply("receipt-keep")

    latest = service.video_recipes.load(made.recipe_id)
    assert latest.values["workflow_id"] == "retired-engine" and latest.values["motion"] == "new"


def test_choosing_an_unavailable_engine_anew_is_still_refused(service, context):
    made = _made(service)
    with pytest.raises(ActionRefused) as refused:
        _compile(
            _handler(service),
            context,
            _save(
                "Slow turn",
                made.recipe_id,
                **{"for": "make_video", "values": {"workflow_id": "retired-engine"}},
            ),
        )
    assert refused.value.detail == "setting_invalid"


@pytest.mark.parametrize("whole", [False, True])
def test_a_key_the_form_no_longer_has_survives_a_save(service, context, whole):
    made = _retired(service)
    params = {"revision": 1} if whole else {}
    compiled = _compile(
        _handler(service),
        context,
        _save(
            "Old engine",
            made.recipe_id,
            **params,
            **{"for": "make_video", "values": {"workflow_id": "retired-engine", "motion": "new"}},
        ),
    )
    compiled.apply(f"receipt-unused-{whole}")

    latest = service.video_recipes.load(made.recipe_id)
    assert latest.values["legacy_key"] == "kept" and latest.values["motion"] == "new"


def test_a_new_value_for_an_unused_key_is_still_refused(service, context):
    made = _retired(service)
    with pytest.raises(ActionRefused) as refused:
        _compile(
            _handler(service),
            context,
            _save(
                "Old engine",
                made.recipe_id,
                **{"for": "make_video", "values": {"legacy_key": "changed"}},
            ),
        )
    assert refused.value.detail == "setting_unknown"


def test_check_says_what_would_be_saved_and_what_is_kept(service):
    made = _retired(service)
    library = library_for(service)

    result = library.check("make_video", {**made.values, "motion": "m2"}, dict(made.values))

    assert result.values["motion"] == "m2"
    assert result.values["workflow_id"] == "retired-engine"
    assert result.values["legacy_key"] == "kept"
    assert result.carried == ("legacy_key",) and result.unavailable == ("workflow_id",)
    assert len(result.warnings) == 2
    with pytest.raises(RecipeInvalid) as refused:
        library.check("make_video", {"seed": "not a seed"})
    assert refused.value.code == "setting_invalid"
    with pytest.raises(RecipeInvalid):
        library.check("not_a_form", {})


# -- reading ---------------------------------------------------------------------------------------------------------


def test_the_snapshot_is_in_the_owners_order_and_says_when_it_is_old(service):
    one, two, three = (_made(service, name) for name in ("One", "Two", "Three"))
    library = library_for(service)
    fresh = library.snapshot()
    assert {item.recipe_id for item in fresh.entries} == {
        one.recipe_id,
        two.recipe_id,
        three.recipe_id,
    }

    library.reorder([three.recipe_id, one.recipe_id, two.recipe_id], 0, receipt="o")
    ordered = library.snapshot()
    assert [item.recipe_id for item in ordered.entries] == [
        three.recipe_id,
        one.recipe_id,
        two.recipe_id,
    ]
    assert ordered.order_revision == 1 and ordered.token > fresh.token
    assert library.snapshot().token == ordered.token  # reading is not a write


def test_an_unreadable_newest_revision_falls_back_to_the_last_readable_one(service):
    made = _made(service)
    service.video_recipes.save(
        "Slow turn", "make_video", {"motion": "two"}, recipe_id=made.recipe_id
    )
    folder = service.store.root / "profiles" / "video" / made.recipe_id
    (folder / "r0003.json").write_text("{not json", encoding="utf-8")

    snapshot = library_for(service).snapshot()

    assert [item.revision for item in snapshot.entries] == [2]
    assert any("r0003" in note for note in snapshot.notes)
    # The next revision never reuses the unreadable file's number.
    assert (
        service.video_recipes.save(
            "Slow turn", "make_video", {"motion": "four"}, recipe_id=made.recipe_id
        ).revision
        == 4
    )


def test_a_changed_file_is_read_again_not_served_from_the_cache(service):
    made = _made(service)
    assert service.video_recipes.latest(made.recipe_id).values["motion"] == "turns slowly"
    path = service.store.root / "profiles" / "video" / made.recipe_id / "r0001.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["values"]["motion"] = "edited by hand, longer than before"
    path.write_text(json.dumps(data), encoding="utf-8")

    assert (
        service.video_recipes.latest(made.recipe_id).values["motion"]
        == "edited by hand, longer than before"
    )


def test_the_recipes_section_of_a_large_library_is_cheap_when_nothing_changed(tmp_path):
    service = GenerationProfileService(
        GenerationProfileStore(tmp_path / "big"), ModelIdentityResolver()
    )
    shelf = service.video_recipes
    engine = engine_catalog().default.workflow_id
    base = service.store.root / "profiles" / "video"
    for number in range(
        200
    ):  # 200 recipes of 10 revisions each, written without the fsync of a real save
        folder = base / f"clip-{number:012d}"
        folder.mkdir(parents=True)
        for revision in range(1, 11):
            recipe = VideoRecipe(
                recipe_id=folder.name,
                revision=revision,
                name=f"Recipe {number}",
                target="make_video",
                values={
                    "workflow_id": engine,
                    "motion": f"w {number} {revision}",
                    "prompt": "p" * 200,
                },
                created_at=f"2026-12-04T10:{number % 60:02d}:{revision:02d}+00:00",
            )
            (folder / f"r{revision:04d}.json").write_text(
                json.dumps(recipe.to_dict()), encoding="utf-8"
            )
    built = recipe_pages(service)
    assert built[-1].body["pages"] >= 1

    timings = []
    for _ in range(7):
        started = time.perf_counter()
        again = recipe_pages(service)
        timings.append(time.perf_counter() - started)
    assert again is built  # the same pages: nothing was read or packed
    # Design 6.7 asks for under 30 ms (17 ms on the dev PC, a names-only scan); a hosted runner gets twice that.
    assert statistics.median(timings) < 0.060, timings

    shelf.save("One more", "make_video", {"motion": "m"})
    assert recipe_pages(service) is not built  # a new recipe is a change


def test_a_full_list_reads_only_each_recipes_newest_revision(service, monkeypatch):
    first = _made(service)
    for edit in range(5):
        service.video_recipes.save(
            "Slow turn", "make_video", {"motion": f"e{edit}"}, recipe_id=first.recipe_id
        )
    parsed: list[str] = []
    from src.generation_profiles import video_recipes as module

    original = module.VideoRecipe.from_dict
    monkeypatch.setattr(module, "_PARSED", {})
    monkeypatch.setattr(
        module.VideoRecipe,
        "from_dict",
        classmethod(lambda cls, data: (parsed.append(data["revision"]), original(data))[1]),
    )

    [newest] = service.video_recipes.list_latest()

    assert newest.revision == 6 and parsed == [6]
