"""RECIPES-TABS: Create > Recipes as two tabs, and the Pictures tab over a real profile store.

Real Tk widgets over a store in a temporary folder; workers run on a manual runner, so every step is deterministic. No
GPU, network or live app; name questions and the extras dialog are injected callables, never modal boxes.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.clip_recipe_library import library_for
from src.app.image_recipe_library import ImageRecipeLibrary, settings_line
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.contract import KIND_CUSTOM, ProfileRef
from src.generation_profiles.extras import RecipeExtras
from src.generation_profiles.identity import ModelIdentityResolver
from src.gui.view_contracts.background_work import BackgroundWorkRunner
from src.gui.views.image_recipes_tab_v2 import EMPTY_TEXT
from src.gui.views.recipes_page_v2 import CLIPS, EMPTY_CLIPS_TEXT, IMAGES, RecipesPageFrameV2
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1

pytestmark = pytest.mark.gui

MODEL = "someModel_v1.safetensors"


class ManualRunner(BackgroundWorkRunner):
    def __init__(self) -> None:
        self.queue: list[Any] = []
        super().__init__(
            spawn=lambda name, target: self.queue.append(target), dispatch=lambda fn: fn()
        )

    def run_all(self) -> None:
        while self.queue:
            self.queue.pop(0)()


class FakeFit:
    """Stands in for the LoRA folder scan: it refuses only the LoRA called "missing"."""

    def support(self, _model: str) -> Any:
        return SimpleNamespace(negative=True, lines=lambda: ("",))

    def problems(self, _model: str, extras: RecipeExtras, *, fresh: bool = False) -> list[str]:
        return ["LoRA 'missing' was not found."] if ("missing", 1.0) in extras.loras else []


class FakeDialog:
    def __init__(self, edit: Any, save: Any) -> None:
        self.edit, self.save, self.text, self.open = edit, save, "", True
        self.message = SimpleNamespace(configure=self._say)

    def _say(self, text: str) -> None:
        self.text = text

    def winfo_exists(self) -> bool:
        return self.open

    def destroy(self) -> None:
        self.open = False


class Env(SimpleNamespace):
    def image(self, name: str, **settings: Any) -> Any:
        return self.service.save_custom(name, MODEL, settings or {"steps": 28, "cfg_scale": 5.0})

    def clip(self, name: str) -> Any:
        return self.library.save(name, "make_video", {"motion": name.lower()}, surface="desktop")

    def page(self, remembered: str = "") -> RecipesPageFrameV2:
        page = RecipesPageFrameV2(
            self.root,
            clips={
                "library_provider": lambda: self.library,
                "app_state": self.state,
                "runner": self.runner,
                "dispatch": lambda fn: fn(),
                "confirm_discard": lambda: False,
            },
            images={
                "library_provider": lambda: self.images,
                "app_state": self.state,
                "runner": self.runner,
                "dispatch": lambda fn: fn(),
                "ask_name": lambda _name: self.answer,
                "open_extras": self.open_dialog,
                "on_changed": lambda: self.changes.append(1),
            },
            remembered=remembered,
            remember=self.remembered.append,
        )
        self.pages.append(page)
        page.pack(fill="both", expand=True)
        page.reload()
        self.settle()
        return page

    def open_dialog(self, edit: Any, save: Any) -> FakeDialog:
        self.dialog = FakeDialog(edit, save)
        return self.dialog

    def settle(self) -> None:
        self.runner.run_all()
        self.root.update()
        self.runner.run_all()

    def stored(self, recipe_id: str) -> Any:
        return self.service.store.load(ProfileRef(KIND_CUSTOM, recipe_id))


@pytest.fixture
def env(tk_root, tmp_path):
    ticks = iter(range(10_000))
    store = GenerationProfileStore(
        tmp_path / "profiles", clock=lambda: f"2026-12-24T10:{next(ticks):04d}"
    )
    service = GenerationProfileService(store, ModelIdentityResolver())
    found = Env(
        root=tk_root,
        service=service,
        library=library_for(service),
        images=ImageRecipeLibrary(service, FakeFit()),
        runner=ManualRunner(),
        state=SimpleNamespace(content_visibility_mode="nsfw"),
        answer=None,
        remembered=[],
        changes=[],
        pages=[],
    )
    yield found
    for page in found.pages:
        page.destroy()


def titles(page: RecipesPageFrameV2) -> list[str]:
    return [page.tabs.tab(tab, "text") for tab in page.tabs.tabs()]


def choose(page: RecipesPageFrameV2, frame: Any) -> None:
    """A click on a tab; Tk sends no event for a window that is not on screen, so it is sent here."""

    page.tabs.select(frame)
    page.tabs.event_generate("<<NotebookTabChanged>>")


# -- the two tabs --------------------------------------------------------------------------------------------------------


def test_each_tab_lists_its_own_recipes_and_says_how_many(env) -> None:
    one, two = env.image("Portrait"), env.image("Street")
    clip = env.clip("Walk")
    page = env.page()
    assert titles(page) == ["Pictures (2)", "Clips (1)"]
    assert page.current_tab() == IMAGES
    assert set(page.images.list_ids()) == {one.profile_id, two.profile_id}
    assert page.clips.list_ids() == (clip.recipe_id,)
    env.clip("Run")  # written elsewhere while Pictures is shown: the hidden tab's count follows
    env.settle()
    assert titles(page) == ["Pictures (2)", "Clips (2)"]


def test_the_first_time_without_image_recipes_shows_clips_and_remembers_nothing(env) -> None:
    env.clip("Walk")
    page = env.page()
    assert page.current_tab() == CLIPS
    assert env.remembered == []


def test_the_tab_a_person_opens_is_remembered_and_shown_again(env) -> None:
    env.image("Portrait")
    page = env.page()
    choose(page, page.clips)
    env.settle()
    assert env.remembered == [CLIPS]
    assert env.page(remembered=CLIPS).current_tab() == CLIPS


def test_a_remembered_images_tab_stays_when_it_is_empty(env) -> None:
    page = env.page(remembered=IMAGES)
    assert page.current_tab() == IMAGES
    assert page.images.hint_var.get() == EMPTY_TEXT
    assert page.clips.status_var.get() == EMPTY_CLIPS_TEXT
    env.image("First")
    env.clip("First clip")
    env.settle()
    assert page.images.hint_var.get() == ""
    assert page.clips.status_var.get() == ""


def test_opening_a_recipe_from_elsewhere_shows_its_tab_first(env) -> None:
    image, clip = env.image("Portrait"), env.clip("Walk")
    page = env.page()
    assert page.show_recipe(clip.recipe_id)
    assert page.current_tab() == CLIPS
    assert page.clips.name_var.get() == "Walk"
    assert page.show_recipe(image.profile_id)
    assert page.current_tab() == IMAGES
    assert page.images.tree.selection() == (image.profile_id,)


def test_an_unsaved_clip_edit_survives_a_tab_change(env) -> None:
    env.image("Portrait")
    clip = env.clip("Walk")
    page = env.page()
    page.show_recipe(clip.recipe_id)
    page.clips.set_field("motion", "walks slowly")
    assert page.is_dirty()
    choose(page, page.images)
    env.settle()
    choose(page, page.clips)
    env.settle()
    assert page.is_dirty()
    assert page.clips.field_text("motion") == "walks slowly"


# -- the image list ------------------------------------------------------------------------------------------------------


def test_a_row_says_model_purpose_settings_and_where_it_was_saved(env) -> None:
    env.service.save_custom(
        "Faces", MODEL, {}, phone_values={"denoise": 0.4, "prompt": "a red coat"},
        provenance={"surface": "phone", "for": "fix_face"}, select=False,
    )  # fmt: skip
    page = env.page()
    (iid,) = page.images.list_ids()
    row = page.images.tree.set(iid)
    assert (row["purpose"], row["settings"]) == ("Fix face", "denoise 0.4")
    assert row["model"] == MODEL
    assert row["edited"].startswith("phone")
    page.images.find_var.set("coat face")
    assert page.images.list_ids() == (iid,)
    page.images.find_var.set("coat beach")
    assert page.images.list_ids() == ()


def test_the_settings_line_names_size_and_loras_but_never_words() -> None:
    values = {"width": 832, "height": 1216, "steps": 28, "cfg": 5.0, "prompt": "secret"}
    extras = RecipeExtras("more words", "", (("a", 1.0), ("b", 0.5)))
    assert settings_line(values, extras) == "28 steps · CFG 5 · 832 x 1216 · adds text · 2 LoRAs"


def test_sfw_mode_hides_the_name_and_the_words(env) -> None:
    made = env.image("nude study")
    page = env.page()
    env.state.content_visibility_mode = "sfw"
    page.on_content_visibility_mode_changed("sfw")
    images = page.images
    assert images.tree.item(made.profile_id, "text") == "Hidden"
    assert images.tree.set(made.profile_id, "settings") == "Hidden"
    images.find_var.set("nude")
    assert images.list_ids() == ()  # Find does not give it away either
    images.find_var.set("")
    images.select_recipe(made.profile_id)
    assert images.rename_button.instate(["disabled"])
    assert images.extras_button.instate(["disabled"])
    images.delete_selected()
    env.settle()
    assert "nude" not in images.status_var.get()


# -- the actions ---------------------------------------------------------------------------------------------------------


def test_rename_saves_the_next_revision_and_keeps_the_rest(env) -> None:
    made = env.service.save_custom(
        "Faces", MODEL, {}, phone_values={"denoise": 0.4}, select=False,
        provenance={"surface": "phone", "for": "fix_face"}, extras=RecipeExtras("glow"),
    )  # fmt: skip
    page = env.page()
    page.images.select_recipe(made.profile_id)
    env.answer = "Better faces"
    page.images.rename()
    env.settle()
    now = env.stored(made.profile_id)
    assert (now.name, now.revision) == ("Better faces", 2)
    assert (now.phone_values, now.extras) == (made.phone_values, made.extras)
    assert now.provenance["for"] == "fix_face"
    assert page.images.tree.item(made.profile_id, "text") == "Better faces"
    assert page.current_tab() == IMAGES
    assert env.changes == [1]


def test_a_name_the_phone_would_refuse_is_refused_here(env) -> None:
    made = env.image("Portrait")
    page = env.page()
    page.images.select_recipe(made.profile_id)
    env.answer = "a/b"
    page.images.rename()
    env.settle()
    assert env.stored(made.profile_id).revision == 1
    assert "1 to 60 characters" in page.images.status_var.get()


@pytest.mark.parametrize("action", ["rename", "delete_selected"])
def test_a_recipe_changed_on_the_phone_is_reported_and_not_overwritten(env, action) -> None:
    made = env.image("Portrait")
    page = env.page()
    page.images.select_recipe(made.profile_id)
    env.answer = "Mine"
    getattr(page.images, action)()  # queued with the revision the list shows ...
    env.service.save_custom(  # ... and the phone writes first
        "Theirs", MODEL, {"steps": 30}, update_ref=ProfileRef(KIND_CUSTOM, made.profile_id),
        select=False,
    )  # fmt: skip
    env.settle()
    now = env.stored(made.profile_id)
    assert (now.name, now.revision) == ("Theirs", 2)
    assert "changed meanwhile" in page.images.status_var.get()
    assert not page.images.has_undo()
    assert page.images.tree.item(made.profile_id, "text") == "Theirs"


def test_delete_can_be_undone_with_every_revision(env) -> None:
    made = env.image("Portrait")
    env.images.rename(made.profile_id, "Portrait 2", expected_revision=1)
    page = env.page()
    page.images.select_recipe(made.profile_id)
    page.images.delete_selected()
    env.settle()
    assert env.stored(made.profile_id) is None
    assert titles(page)[0] == "Pictures (0)"
    assert page.current_tab() == IMAGES
    page.images.undo()
    env.settle()
    assert len(env.service.store.revisions(KIND_CUSTOM, made.profile_id)) == 2
    assert page.images.tree.selection() == (made.profile_id,)


def test_moving_an_image_leaves_the_clips_in_their_places(env) -> None:
    image_a, clip_a = env.image("A"), env.clip("CA")
    image_b, clip_b = env.image("B"), env.clip("CB")
    page = env.page()
    before = env.library.display_order()
    assert before == (clip_b.recipe_id, image_b.profile_id, clip_a.recipe_id, image_a.profile_id)
    page.images.select_recipe(image_a.profile_id)
    page.images.move(-1)
    env.settle()
    assert env.library.display_order() == (
        clip_b.recipe_id, image_a.profile_id, clip_a.recipe_id, image_b.profile_id,
    )  # fmt: skip
    assert page.images.list_ids() == (image_a.profile_id, image_b.profile_id)
    page.images.undo()
    env.settle()
    assert env.library.display_order() == before


def test_an_order_saved_on_the_phone_meanwhile_wins(env) -> None:
    first, second = env.image("A"), env.image("B")
    page = env.page()
    page.images.select_recipe(first.profile_id)
    page.images.move(-1)
    env.library.reorder([second.profile_id, first.profile_id], 0, surface="phone")
    env.settle()
    assert "order changed meanwhile" in page.images.status_var.get()
    assert page.images.list_ids() == (second.profile_id, first.profile_id)


def test_text_and_loras_are_saved_through_the_dialog(env) -> None:
    made = env.image("Portrait")
    page = env.page()
    page.images.select_recipe(made.profile_id)
    page.images.edit_extras()
    env.settle()
    dialog = env.dialog
    assert (dialog.edit.name, dialog.edit.model) == ("Portrait", MODEL)
    assert dialog.save("Portrait", RecipeExtras("", "", (("missing", 1.0),))) == (
        False,
        "Saving...",
    )
    env.settle()
    assert dialog.open and "was not found" in dialog.text
    dialog.save("Portrait glow", RecipeExtras("glow"))
    env.settle()
    now = env.stored(made.profile_id)
    assert not dialog.open
    assert (now.name, now.revision, now.extras.positive) == ("Portrait glow", 2, "glow")
    assert now.settings == made.settings
    assert env.service.recipe_in_use(MODEL) is None  # saving does not make it the favorite


def test_a_recipe_of_an_exact_model_is_renamed_and_edited_and_shows_its_title(env) -> None:
    """Its profile holds a title ("FLUX.2 Klein 4B FP8"), which no model lookup knows."""

    model = KLEIN_PROFILE_V1.transformer.filename
    made = env.service.save_custom("Exact", model, {}, extras=RecipeExtras("glow"), select=False)
    page = env.page()
    page.images.select_recipe(made.profile_id)
    env.answer = "Exact two"
    page.images.rename()
    env.settle()
    now = env.stored(made.profile_id)
    assert (now.name, now.revision, now.model) == ("Exact two", 2, made.model)

    page.images.edit_extras()
    env.settle()
    edit = env.dialog.edit
    assert edit.title == made.model.display_name != edit.model
    assert env.service.resolve(edit.model).identity == made.model
    env.dialog.save("Exact two", RecipeExtras("rain"))
    env.settle()
    now = env.stored(made.profile_id)
    assert (now.revision, now.extras.positive, now.model) == (3, "rain", made.model)


def test_the_dialog_keeps_what_was_typed_when_the_recipe_changed_meanwhile(env) -> None:
    made = env.image("Portrait")
    page = env.page()
    page.images.select_recipe(made.profile_id)
    page.images.edit_extras()
    env.settle()
    env.images.rename(made.profile_id, "Theirs", expected_revision=1)
    env.dialog.save("Mine", RecipeExtras("glow"))
    env.settle()
    assert env.dialog.open and "changed meanwhile" in env.dialog.text
    assert env.stored(made.profile_id).name == "Theirs"


# -- threads -------------------------------------------------------------------------------------------------------------


def test_no_store_call_runs_on_the_tk_thread(env, monkeypatch) -> None:
    made, other = env.image("A"), env.image("B")
    here, seen = threading.get_ident(), []
    for name in ("snapshot", "edit", "rename", "delete", "restore", "reorder"):
        real = getattr(env.images, name)

        def spy(*args: Any, _real: Any = real, _name: str = name, **kwargs: Any) -> Any:
            seen.append((_name, threading.get_ident() == here))
            return _real(*args, **kwargs)

        monkeypatch.setattr(env.images, name, spy)

    def run_all() -> None:
        # Each worker body runs on its own thread; what it hands back is held here and run on this (the Tk) thread.
        while env.runner.queue:
            back: list[Any] = []
            env.runner._dispatch = back.append
            worker = threading.Thread(target=env.runner.queue.pop(0))
            worker.start()
            worker.join(30)
            for fn in back:
                fn()

    env.runner.run_all = run_all
    told: list[Any] = []
    page = env.page()
    page.images._dispatch_fn = told.append  # a listener's hop to Tk, held for this thread
    page.clips._dispatch_fn = told.append
    images = page.images
    images.select_recipe(made.profile_id)
    env.answer = "A2"
    # The rename makes a new revision, which goes to the top of a list never ordered: only down is left.
    for step in (images.rename, images.edit_extras, lambda: images.move(1)):
        step()
        env.settle()
    images.select_recipe(other.profile_id)
    images.delete_selected()
    env.settle()
    images.undo()
    env.settle()
    assert {name for name, _tk in seen} == {
        "snapshot", "edit", "rename", "delete", "restore", "reorder",
    }  # fmt: skip
    assert not [name for name, on_tk in seen if on_tk]
