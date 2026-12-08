"""RECIPES-3 RC-1: the desktop Create > Recipes tab over the clip recipe library.

Real Tk widgets over a real profile store in a temporary folder; the tab's workers run on a manual runner (or, in one
test, real threads) so every step is deterministic. No GPU, ComfyUI, gateway, network or live app; confirmations are
injected callables, never modal boxes.
"""

from __future__ import annotations

import queue
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.clip_recipe_library import library_for
from src.app.phone_control import recipe_forms
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.identity import ModelIdentityResolver
from src.generation_profiles.recipe_order import load_order
from src.generation_profiles.video_recipes import VIDEO_TARGETS, VideoRecipe
from src.gui.view_contracts import recipe_library_contract as contract
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.views.recipes_tab_v2 import RecipesTabFrameV2

pytestmark = pytest.mark.gui


class ManualRunner(BackgroundWorkRunner):
    """Queues each worker; ``run_all`` runs them (and any they queue) and delivers results on the calling thread."""

    def __init__(self) -> None:
        self.queue: list[Any] = []
        super().__init__(
            spawn=lambda name, target: self.queue.append(target), dispatch=lambda fn: fn()
        )

    def run_all(self) -> None:
        while self.queue:
            self.queue.pop(0)()


class Env(SimpleNamespace):
    def settle(self) -> None:
        self.runner.run_all()

    def show(self) -> RecipesTabFrameV2:
        self.tab.reload(refresh_forms=True)
        self.settle()
        return self.tab

    def make(
        self, name: str, target: str = "make_video", surface: str = "desktop", **values
    ) -> VideoRecipe:
        return self.library.save(name, target, values or {"motion": name.lower()}, surface=surface)


@pytest.fixture
def env(tk_root, tmp_path):
    service = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )
    library = library_for(service)
    runner = ManualRunner()
    answers = SimpleNamespace(clash="rename", discard=True, clashes=[], discards=0)

    def clash(name: str) -> str:
        answers.clashes.append(name)
        return answers.clash

    def discard() -> bool:
        answers.discards += 1
        return answers.discard

    state = SimpleNamespace(content_visibility_mode="nsfw")
    tab = RecipesTabFrameV2(
        tk_root,
        library_provider=lambda: library,
        app_state=state,
        runner=runner,
        dispatch=lambda fn: fn(),
        ask_name_clash=clash,
        confirm_discard=discard,
    )
    tab.pack(fill="both", expand=True)
    found = Env(
        service=service, library=library, runner=runner, tab=tab, state=state, answers=answers,
        root=tk_root,
    )  # fmt: skip
    yield found
    tab.destroy()


# -- every key and kind of the three forms has a widget ----------------------------------------------------------------


@pytest.mark.parametrize("target", VIDEO_TARGETS)
def test_every_key_of_every_clip_form_has_a_widget(env, target) -> None:
    tab = env.show()
    assert tab.new_recipe(target)
    keys = [item["key"] for item in recipe_forms.clip_form(target)["settings"]]
    assert set(tab.widgets) == set(keys), "a published descriptor has no desktop widget"
    for key in keys:  # every field starts as "Not set": the recipe leaves it alone
        assert tab.field_text(key) in ("", contract.NOT_SET), key


# -- the list ------------------------------------------------------------------------------------------------------------


def test_the_list_shows_the_clip_recipes_grouped_with_motion_words_closed(env) -> None:
    clip = env.make("Street walk", duration_seconds=3.4, motion="walks")
    cont = env.make("Cont", "continue_clip", frame="last", duration_seconds=3.0)
    star = env.make("slow turn", motion="turns slowly")
    tab = env.show()

    assert set(tab.list_ids()) == {clip.recipe_id, cont.recipe_id, star.recipe_id}
    tree = tab.tree
    assert tree.item("g:make_video", "open") in (1, True, "1")
    assert tree.item("g:motion_words", "open") in (0, False, "0")
    assert tree.item(f"r:{clip.recipe_id}", "text") == "Street walk"
    assert tree.set(f"r:{clip.recipe_id}", "summary") == "3.4 s"
    assert tree.item("g:motion_words", "text").startswith("Saved motion words (1)")


def test_a_phone_write_appears_in_the_list_without_polling(env) -> None:
    tab = env.show()
    assert tab.list_ids() == ()
    made = env.make("From phone", surface="phone")
    env.settle()  # the library told the tab; it reread
    assert tab.list_ids() == (made.recipe_id,)
    assert tab.tree.set(f"r:{made.recipe_id}", "edited").startswith("phone, ")


def test_a_recipe_naming_an_unavailable_preset_is_marked_and_kept_as_saved(env) -> None:
    made = env.library.save("Old", "make_video", {"motion": "x", "preset": "retired-preset"})
    tab = env.show()
    assert "retired-preset" in tab.row_warning(made.recipe_id)
    assert tab.tree.set(f"r:{made.recipe_id}", "warn") == "!"
    tab.select_recipe(made.recipe_id)
    assert tab.field_text("preset") == "retired-preset" + contract.UNAVAILABLE_SUFFIX
    assert not tab.is_dirty()
    tab.set_field("motion", "y")
    tab.save()
    env.settle()
    assert env.library.load(made.recipe_id).values == {"motion": "y", "preset": "retired-preset"}


def test_find_and_the_form_filter_narrow_the_list(env) -> None:
    walk = env.make("Street walk", prompt="a rainy street")
    again = env.library.save(
        "Beach", "rerun_clip", {"motion": "waves", "duration_seconds": 3}, surface="desktop"
    )
    tab = env.show()
    tab.find_var.set("rainy")
    assert tab.list_ids() == (walk.recipe_id,)
    tab.find_var.set("")
    tab.filter_var.set("Again with changes")
    tab._render_list()
    assert tab.list_ids() == (again.recipe_id,)


def test_the_list_holds_five_hundred_and_says_when_there_are_more(tk_root) -> None:
    def recipe(n):
        return VideoRecipe(f"clip-{n:04d}", 1, f"R{n}", "make_video", {"motion": f"m{n}"})

    entries = tuple(recipe(n) for n in range(520))
    library = SimpleNamespace(
        snapshot=lambda: SimpleNamespace(
            entries=entries, order=(), order_revision=0, token=1, notes=()
        ),
        forms=lambda: {},
        deleted=lambda: [],
        add_listener=lambda _cb: None,
        remove_listener=lambda _cb: None,
    )
    runner = ManualRunner()
    tab = RecipesTabFrameV2(
        tk_root, library_provider=lambda: library, runner=runner, dispatch=lambda fn: fn()
    )
    try:
        tab.reload(refresh_forms=True)
        runner.run_all()
        assert len(tab.list_ids()) == contract.LIST_MAX
        assert "20 more" in tab.status_var.get()
    finally:
        tab.destroy()


def test_in_sfw_mode_a_recipe_the_resolver_calls_unsafe_shows_hidden(env) -> None:
    risky = env.library.save("Nude walk", "make_video", {"prompt": "a nude figure walks"})
    safe = env.make("Garden", prompt="a garden path")
    tab = env.show()
    assert tab.tree.item(f"r:{risky.recipe_id}", "text") == "Nude walk"

    env.state.content_visibility_mode = "sfw"
    tab.on_content_visibility_mode_changed("sfw")
    assert tab.tree.item(f"r:{risky.recipe_id}", "text") == "Hidden"
    assert tab.tree.item(f"r:{safe.recipe_id}", "text") == "Garden"
    tab.select_recipe(risky.recipe_id)
    assert tab.name_var.get() == ""  # nothing of it is loaded into the editor
    assert "Hidden" in tab.info_var.get()

    env.state.content_visibility_mode = "nsfw"
    tab.on_content_visibility_mode_changed("nsfw")
    assert tab.tree.item(f"r:{risky.recipe_id}", "text") == "Nude walk"


def test_a_narrow_window_stacks_the_two_panes(env) -> None:
    tab = env.show()
    tab._on_configure(SimpleNamespace(widget=tab, width=600))  # noqa: SLF001
    assert int(tab.left.grid_info()["row"]) == 0 and int(tab.right.grid_info()["row"]) == 1
    tab._on_configure(SimpleNamespace(widget=tab, width=1400))  # noqa: SLF001
    assert int(tab.left.grid_info()["column"]) == 0 and int(tab.right.grid_info()["column"]) == 1


# -- create, edit, copy, rename ---------------------------------------------------------------------------------------


def test_a_new_recipe_saves_only_what_is_set(env) -> None:
    tab = env.show()
    tab.new_recipe("make_video")
    tab.name_var.set("Slow turn")
    tab.set_field("motion", "turns slowly")
    tab.set_field("duration_seconds", "3.4")
    tab.set_field("smooth", contract.TOGGLE_OFF)
    tab.save()
    env.settle()

    (made,) = env.library.list_latest()
    assert made.name == "Slow turn" and made.revision == 1
    assert dict(made.values) == {"duration_seconds": 3.4, "motion": "turns slowly", "smooth": False}
    assert made.provenance["surface"] == "desktop"
    assert tab.list_ids() == (made.recipe_id,) and not tab.is_dirty()


def test_an_unreadable_number_is_marked_and_nothing_is_saved(env) -> None:
    tab = env.show()
    tab.new_recipe("make_video")
    tab.name_var.set("Bad")
    tab.set_field("duration_seconds", "abc")
    tab.save()
    env.settle()
    assert env.library.list_latest() == []
    assert "Length" in str(tab._notes["duration_seconds"].cget("text"))  # noqa: SLF001
    assert "Fix" in tab.message_var.get()


def test_edit_writes_the_next_revision_and_a_value_out_of_bounds_is_moved_and_said(env) -> None:
    made = env.make("Walk", duration_seconds=3.0, motion="walks")
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    tab.set_field("duration_seconds", "99")
    tab.check()
    env.settle()
    assert (
        "Moved to a bound" in tab.message_var.get()
        and env.library.load(made.recipe_id).revision == 1
    )
    tab.save()
    env.settle()
    latest = env.library.load(made.recipe_id)
    # The bound is whatever the published form says (the widened workflow limits move it), not a number here.
    bound = {spec.key: spec for spec in tab._specs}["duration_seconds"].maximum  # noqa: SLF001
    assert bound is not None and bound < 99
    assert latest.revision == 2 and latest.values["duration_seconds"] == bound
    assert float(tab.field_text("duration_seconds")) == bound
    assert "Moved to a bound" in tab.message_var.get()


def test_rename_writes_a_revision_of_the_same_recipe_with_the_same_values(env) -> None:
    made = env.make("Walk", duration_seconds=3.0)
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    tab.name_var.set("Long walk")
    tab.save()
    env.settle()
    latest = env.library.load(made.recipe_id)
    assert (latest.name, latest.revision, dict(latest.values)) == (
        "Long walk",
        2,
        dict(made.values),
    )


def test_copy_makes_a_new_recipe_named_copy_and_selects_it(env) -> None:
    made = env.make("Walk", duration_seconds=3.0)
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    tab.copy_recipe()
    env.settle()
    names = sorted(recipe.name for recipe in env.library.list_latest())
    assert names == ["Walk", "Walk copy"]
    copy = next(r for r in env.library.list_latest() if r.name == "Walk copy")
    assert dict(copy.values) == dict(made.values) and copy.recipe_id != made.recipe_id
    assert tab.name_var.get() == "Walk copy"


def test_a_name_already_used_asks_update_that_one_or_choose_another(env) -> None:
    first = env.make("Walk", motion="one")
    tab = env.show()
    tab.new_recipe("make_video")
    tab.name_var.set("  walk ")
    tab.set_field("motion", "two")

    env.answers.clash = "rename"
    tab.save()
    env.settle()
    assert env.answers.clashes == ["walk"]
    assert [r.name for r in env.library.list_latest()] == ["Walk"]  # nothing written

    env.answers.clash = "update"
    tab.save()
    env.settle()
    latest = env.library.load(first.recipe_id)
    assert latest.revision == 2 and latest.values["motion"] == "two"
    assert len(env.library.list_latest()) == 1


def test_a_key_the_form_lost_is_listed_carried_by_a_save_and_removable(env) -> None:
    made = env.library.save("Old", "make_video", {"motion": "x", "old_key": 3})
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    assert tab.unused_listed() == ("old_key",) and not tab.is_dirty()
    tab.set_field("motion", "y")
    tab.save()
    env.settle()
    assert dict(env.library.load(made.recipe_id).values) == {"motion": "y", "old_key": 3}

    tab.remove_unused("old_key")
    assert tab.is_dirty() and tab.unused_listed() == ()
    tab.save()
    env.settle()
    assert dict(env.library.load(made.recipe_id).values) == {"motion": "y"}


def test_revert_goes_back_to_the_revision_on_screen(env) -> None:
    made = env.make("Walk", motion="walks")
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    tab.set_field("motion", "changed")
    assert tab.is_dirty()
    tab.revert()
    assert tab.field_text("motion") == "walks" and not tab.is_dirty()


def test_choosing_another_recipe_with_unsaved_edits_asks_first(env) -> None:
    one, two = env.make("One"), env.make("Two")
    tab = env.show()
    tab.select_recipe(one.recipe_id)
    tab.set_field("motion", "edited")
    env.answers.discard = False
    assert tab.open_recipe(two.recipe_id) is False
    assert env.answers.discards == 1 and tab.name_var.get() == "One"
    env.answers.discard = True
    assert tab.open_recipe(two.recipe_id) is True and tab.name_var.get() == "Two"


# -- delete, undo, Deleted, history ----------------------------------------------------------------------------------


def test_delete_moves_to_the_archive_with_undo_and_deleted_restores(env) -> None:
    made = env.library.save("Walk", "make_video", {"motion": "a"})
    env.library.save("Walk", "make_video", {"motion": "b"}, recipe_id=made.recipe_id)
    tab = env.show()
    tab.select_recipe(made.recipe_id)

    tab.delete_selected()  # no question box
    env.settle()
    assert tab.list_ids() == () and len(env.library.deleted()) == 1 and tab.has_undo()
    assert "Deleted (1)" in tab.deleted_button.cget("text")

    tab.undo()
    env.settle()
    assert tab.list_ids() == (made.recipe_id,) and not tab.has_undo()
    assert [r.revision for r in env.library.history(made.recipe_id)] == [
        2,
        1,
    ]  # every revision came back

    tab.select_recipe(made.recipe_id)
    tab.delete_selected()
    env.settle()
    dialog = tab.show_deleted()
    env.settle()
    assert len(dialog.entries) == 1
    dialog.select_index(0)
    dialog._act()  # noqa: SLF001
    env.settle()
    assert tab.list_ids() == (made.recipe_id,) and env.library.deleted() == []
    dialog.destroy()


def test_history_lists_the_revisions_and_restore_writes_one_as_a_new_revision(env) -> None:
    made = env.make("Walk", motion="first", duration_seconds=2.0)
    for text in ("second", "third"):
        env.library.save("Walk", "make_video", {"motion": text}, recipe_id=made.recipe_id)
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    dialog = tab.show_history()
    env.settle()
    assert [r.revision for r in dialog.revisions] == [3, 2, 1]
    assert dialog.tree.set("2", "changed") == "first version"
    assert "Motion words" in dialog.tree.set("0", "changed")

    dialog.select_index(2)
    dialog._act()  # noqa: SLF001
    env.settle()
    latest = env.library.load(made.recipe_id)
    assert latest.revision == 4 and dict(latest.values) == {
        "motion": "first",
        "duration_seconds": 2.0,
    }
    assert [r.revision for r in env.library.history(made.recipe_id)] == [
        4,
        3,
        2,
        1,
    ]  # nothing was lost
    assert tab.field_text("motion") == "first"
    assert len(dialog.revisions) == 4
    dialog.destroy()


# -- reorder ---------------------------------------------------------------------------------------------------------------


def test_reorder_permutes_only_the_slots_of_one_group_and_undo_restores(env) -> None:
    model = ModelIdentityResolver().resolve("m.safetensors").identity
    look = env.service.store.save_custom("Look", model, {"steps": 20})
    one, two, three = (env.make(n, duration_seconds=2.0) for n in ("One", "Two", "Three"))
    again = env.library.save("Again", "rerun_clip", {"motion": "z", "duration_seconds": 2})
    shown = [one.recipe_id, look.profile_id, two.recipe_id, again.recipe_id, three.recipe_id]
    env.library.reorder_slots(shown, 0, surface="desktop")
    tab = env.show()
    assert tab.list_ids()[:3] == (one.recipe_id, two.recipe_id, three.recipe_id)

    tab.select_recipe(three.recipe_id)
    tab.move(-1)
    env.settle()
    assert load_order(env.service.store).order == (
        one.recipe_id, look.profile_id, three.recipe_id, again.recipe_id, two.recipe_id,
    )  # fmt: skip
    assert tab.list_ids()[:3] == (one.recipe_id, three.recipe_id, two.recipe_id)
    assert tab.has_undo()

    tab.undo()
    env.settle()
    assert load_order(env.service.store).order == tuple(shown)


def test_a_reorder_after_the_phone_ordered_is_not_applied_and_the_list_reloads(env) -> None:
    one, two = env.make("One"), env.make("Two")
    env.library.reorder_slots([one.recipe_id, two.recipe_id], 0, surface="desktop")
    tab = env.show()
    tab.select_recipe(one.recipe_id)
    env.library.reorder_slots([two.recipe_id, one.recipe_id], 1, surface="phone")  # the phone first
    tab.move(1)
    env.settle()
    assert "changed on the phone" in tab.status_var.get()
    assert load_order(env.service.store).order == (two.recipe_id, one.recipe_id)
    assert tab.list_ids()[:2] == (two.recipe_id, one.recipe_id)


# -- changed or deleted elsewhere (design 6.3) ----------------------------------------------------------------------


def test_a_phone_write_reloads_a_clean_editor_with_a_note(env) -> None:
    made = env.make("Walk", motion="a")
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    env.library.save(
        "Walk", "make_video", {"motion": "from the phone"}, recipe_id=made.recipe_id,
        expected_revision=1, surface="phone",
    )  # fmt: skip
    env.settle()
    assert tab.field_text("motion") == "from the phone" and not tab.is_dirty()
    assert "Updated from the phone" in tab.message_var.get()
    assert tab.banner_keys() == ()


def test_a_phone_write_only_banners_an_editor_with_unsaved_edits(env) -> None:
    made = env.make("Walk", motion="a", duration_seconds=2.0)
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    tab.set_field("motion", "mine")
    env.library.save(
        "Walk", "make_video", {"motion": "theirs", "duration_seconds": 4.0},
        recipe_id=made.recipe_id, expected_revision=1, surface="phone",
    )  # fmt: skip
    env.settle()
    assert tab.field_text("motion") == "mine"  # nothing overwrote what is on screen
    assert tab.banner_keys() == ("load_theirs", "keep_editing")
    assert "phone" in tab.banner_text() and "Length" in tab.banner_text()
    tab.banner_action("keep_editing")
    assert tab.banner_keys() == () and tab.field_text("motion") == "mine"

    env.library.save(
        "Walk", "make_video", {"motion": "theirs 2"}, recipe_id=made.recipe_id,
        expected_revision=2, surface="phone",
    )  # fmt: skip
    env.settle()
    assert tab.banner_keys() == ("load_theirs", "keep_editing")
    tab.banner_action("load_theirs")
    assert tab.field_text("motion") == "theirs 2" and not tab.is_dirty()


def _conflict(env, tab, made):
    """Edit here, then save while a newer revision exists the editor has not been told of."""

    tab.select_recipe(made.recipe_id)
    tab.set_field("motion", "mine")
    env.library.save(
        "Walk", "make_video", {"motion": "theirs"}, recipe_id=made.recipe_id,
        expected_revision=1, surface="phone",
    )  # fmt: skip
    tab.save()  # the reread is queued ahead of this save, but a save in flight is refused, not merged
    env.settle()


def test_save_meets_a_newer_revision_load_theirs_drops_mine(env) -> None:
    made = env.make("Walk", motion="a")
    tab = env.show()
    _conflict(env, tab, made)
    assert tab.banner_keys() == ("load_theirs", "save_mine_newest", "save_mine_copy")
    tab.banner_action("load_theirs")
    assert tab.field_text("motion") == "theirs" and not tab.is_dirty()
    assert env.library.load(made.recipe_id).revision == 2


def test_save_meets_a_newer_revision_save_mine_as_the_newest_keeps_theirs_in_history(env) -> None:
    made = env.make("Walk", motion="a")
    tab = env.show()
    _conflict(env, tab, made)
    tab.banner_action("save_mine_newest")
    env.settle()
    latest = env.library.load(made.recipe_id)
    assert latest.revision == 3 and latest.values["motion"] == "mine"
    assert [r.values["motion"] for r in env.library.history(made.recipe_id)] == [
        "mine",
        "theirs",
        "a",
    ]


def test_save_meets_a_newer_revision_save_mine_as_a_copy_leaves_theirs_alone(env) -> None:
    made = env.make("Walk", motion="a")
    tab = env.show()
    _conflict(env, tab, made)
    tab.banner_action("save_mine_copy")
    env.settle()
    assert env.library.load(made.recipe_id).values["motion"] == "theirs"
    copy = next(r for r in env.library.list_latest() if r.recipe_id != made.recipe_id)
    assert copy.name == "Walk copy" and copy.values["motion"] == "mine"


def test_deleted_elsewhere_offers_save_as_a_new_recipe_or_close(env) -> None:
    made = env.make("Walk", motion="a")
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    tab.set_field("motion", "mine")
    env.library.delete(made.recipe_id, surface="phone")
    env.settle()
    assert tab.banner_keys() == ("save_as_new", "close")
    assert tab.field_text("motion") == "mine"
    tab.banner_action("save_as_new")
    env.settle()
    (made_new,) = env.library.list_latest()
    assert made_new.recipe_id != made.recipe_id and made_new.values["motion"] == "mine"
    assert len(env.library.deleted()) == 1

    tab.select_recipe(made_new.recipe_id)
    env.library.delete(made_new.recipe_id, surface="phone")
    env.settle()
    tab.banner_action("close")
    assert tab.name_var.get() == "" and tab.banner_keys() == ()


def test_a_save_after_the_recipe_was_deleted_never_recreates_it(env) -> None:
    made = env.make("Walk", motion="a")
    tab = env.show()
    tab.select_recipe(made.recipe_id)
    tab.set_field("motion", "mine")
    env.library.delete(made.recipe_id, surface="phone")
    tab.save()  # the reread is still queued: this is the "save meets a deleted recipe" path
    env.settle()
    assert env.library.list_latest() == []
    assert tab.banner_keys() == ("save_as_new", "close")


# -- no library call on the Tk thread ----------------------------------------------------------------------------------


def test_no_library_call_runs_on_the_tk_thread(tk_root, tmp_path) -> None:
    service = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )
    inner = library_for(service)
    main = threading.get_ident()
    calls: list[tuple[str, bool]] = []

    class Guarded:
        def __getattr__(self, name: str) -> Any:
            attr = getattr(inner, name)
            if not callable(attr) or name in ("add_listener", "remove_listener"):
                return attr

            def call(*args: Any, **kwargs: Any) -> Any:
                calls.append((name, threading.get_ident() == main))
                return attr(*args, **kwargs)

            return call

    done: queue.Queue = queue.Queue()
    runner = BackgroundWorkRunner(
        spawn=lambda name, target: threading.Thread(target=target, name=name).start(),
        dispatch=done.put,
    )
    tab = RecipesTabFrameV2(
        tk_root,
        library_provider=lambda: Guarded(),
        runner=runner,
        dispatch=done.put,
        confirm_discard=lambda: True,
    )

    def pump(until, timeout: float = 15.0) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                done.get(timeout=0.02)()
            except queue.Empty:
                pass
            tk_root.update()
            if until():
                return
        raise AssertionError("timed out")

    try:
        tab.reload(refresh_forms=True)
        pump(lambda: tab._data is not None)  # noqa: SLF001
        tab.new_recipe("make_video")
        tab.name_var.set("Threaded")
        tab.set_field("motion", "words")
        tab.save()
        pump(lambda: len(tab.list_ids()) == 1 and not tab._writing)  # noqa: SLF001
        tab.check()
        tab.copy_recipe()
        pump(lambda: len(tab.list_ids()) == 2)
        tab.delete_selected()
        pump(lambda: tab.has_undo())
        tab.show_deleted().destroy()
        pump(lambda: True)
    finally:
        tab.destroy()
    names = {name for name, _ in calls}
    assert {"snapshot", "forms", "check", "save", "delete", "deleted"} <= names
    assert not [name for name, on_tk in calls if on_tk], "a library call ran on the Tk thread"


def test_the_new_list_opens_an_empty_editor_for_the_chosen_form(env) -> None:
    tab = env.show()
    tab.new_var.set("Continue clip")
    tab._on_new_chosen()  # noqa: SLF001
    assert "frame" in tab.widgets and "workflow_id" not in tab.widgets
    assert tab.new_var.get() == tab.NEW_PROMPT and not tab.is_dirty()


def test_the_tab_spends_no_tk_menu(env) -> None:
    def menus(widget) -> int:
        return int(widget.winfo_class() == "Menu") + sum(menus(c) for c in widget.winfo_children())

    assert menus(env.tab) == 0
