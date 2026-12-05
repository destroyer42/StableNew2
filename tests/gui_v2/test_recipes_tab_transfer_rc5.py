"""RECIPES-3 RC-5: the Recipes tab's Export and Import buttons.

Real Tk widgets over a real profile store in a temporary folder, a manual worker runner, injected file pickers and
report window (no modal box, no GPU, ComfyUI, gateway or network).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.clip_recipe_library import library_for
from src.app.clip_recipe_transfer import SCHEMA
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.identity import ModelIdentityResolver
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.views.recipes_tab_v2 import RecipesTabFrameV2

pytestmark = pytest.mark.gui


class ManualRunner(BackgroundWorkRunner):
    def __init__(self) -> None:
        self.queue: list[Any] = []
        super().__init__(
            spawn=lambda name, target: self.queue.append(target), dispatch=lambda fn: fn()
        )

    def run_all(self) -> None:
        while self.queue:
            self.queue.pop(0)()


@pytest.fixture
def env(tk_root, tmp_path):
    service = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )
    library = library_for(service)
    runner = ManualRunner()
    seen = SimpleNamespace(
        export_path=str(tmp_path / "out.json"), import_path="", reports=[], exports=0, imports=0
    )

    def ask_export() -> str | None:
        seen.exports += 1
        return seen.export_path

    def ask_import() -> str | None:
        seen.imports += 1
        return seen.import_path

    state = SimpleNamespace(content_visibility_mode="nsfw")
    tab = RecipesTabFrameV2(
        tk_root,
        library_provider=lambda: library,
        app_state=state,
        runner=runner,
        dispatch=lambda fn: fn(),
        ask_export_path=ask_export,
        ask_import_path=ask_import,
        show_report=lambda title, text: seen.reports.append((title, text)),
    )
    tab.pack(fill="both", expand=True)
    found = SimpleNamespace(
        library=library, runner=runner, tab=tab, state=state, seen=seen, tmp=tmp_path
    )
    tab.reload(refresh_forms=True)
    runner.run_all()
    yield found
    tab.destroy()


def _names(path: str) -> list[str]:
    return [item["name"] for item in json.loads(open(path, encoding="utf-8").read())["recipes"]]


def test_export_all_writes_every_recipe_in_the_owners_order(env) -> None:
    env.library.save("First", "make_video", {"motion": "one"})
    env.library.save("Second", "continue_clip", {"prompt": "two"})
    env.runner.run_all()
    env.tab.export_recipes()
    env.runner.run_all()

    assert sorted(_names(env.seen.export_path)) == ["First", "Second"]
    assert "Exported 2 recipe(s)" in env.tab.status_var.get()


def test_export_selected_writes_only_that_recipe(env) -> None:
    env.library.save("First", "make_video", {"motion": "one"})
    second = env.library.save("Second", "make_video", {"motion": "two"})
    env.tab.reload()
    env.runner.run_all()
    env.tab.select_recipe(second.recipe_id)

    env.tab.export_recipes(selected_only=True)
    env.runner.run_all()

    assert _names(env.seen.export_path) == ["Second"]


def test_export_selected_without_a_selection_asks_for_nothing(env) -> None:
    env.library.save("First", "make_video", {"motion": "one"})
    env.tab.export_recipes(selected_only=True)
    assert env.seen.exports == 0


def test_a_cancelled_file_picker_does_nothing(env) -> None:
    env.library.save("First", "make_video", {"motion": "one"})
    env.seen.export_path = ""
    env.tab.export_recipes()
    env.tab.import_recipes()
    env.runner.run_all()
    assert env.seen.exports == 1 and env.seen.imports == 1 and env.seen.reports == []
    assert len(env.library.snapshot().entries) == 1


def test_export_in_sfw_mode_leaves_out_a_hidden_recipe_and_says_so(env) -> None:
    env.library.save("Nude walk", "make_video", {"prompt": "a nude figure walks"})
    env.library.save("Garden", "make_video", {"prompt": "a garden path"})
    env.tab.reload()
    env.runner.run_all()
    env.state.content_visibility_mode = "sfw"

    env.tab.export_recipes()
    env.runner.run_all()

    assert _names(env.seen.export_path) == ["Garden"]
    assert "1 hidden in SFW mode left out" in env.tab.status_var.get()


def test_import_adds_new_recipes_and_a_plain_import_shows_no_report(env, tmp_path) -> None:
    path = tmp_path / "in.json"
    path.write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "recipes": [
                    {
                        "name": "A",
                        "target": "make_video",
                        "settings_version": 1,
                        "values": {"motion": "x"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    env.seen.import_path = str(path)

    env.tab.import_recipes()
    assert env.tab._writing  # noqa: SLF001 - writes are blocked while it runs
    env.runner.run_all()

    assert [r.name for r in env.library.snapshot().entries] == ["A"]
    assert "1 imported" in env.tab.status_var.get() and env.seen.reports == []
    assert not env.tab._writing  # noqa: SLF001
    assert "A" in [
        env.tab.tree.item(i, "text")
        for g in env.tab.tree.get_children()
        for i in env.tab.tree.get_children(g)
    ]


def test_an_import_with_skipped_renamed_and_duplicate_entries_shows_each(env, tmp_path) -> None:
    env.library.save("A", "make_video", {"motion": "mine"})
    env.library.save("Same", "make_video", {"motion": "same"})
    path = tmp_path / "in.json"
    entries = [
        {
            "name": "A",
            "target": "make_video",
            "settings_version": 1,
            "values": {"motion": "theirs"},
        },
        {
            "name": "Same",
            "target": "make_video",
            "settings_version": 1,
            "values": {"motion": "same"},
        },
        {"name": "Bad", "target": "make_video", "settings_version": 1, "values": {"api_key": "x"}},
    ]
    path.write_text(json.dumps({"schema": SCHEMA, "recipes": entries}), encoding="utf-8")
    env.seen.import_path = str(path)

    env.tab.import_recipes()
    env.runner.run_all()

    ((title, text),) = env.seen.reports
    assert title == "Import recipes"
    assert "as “A copy”" in text and "already in the library" in text and "“Bad”" in text
    assert sorted(r.name for r in env.library.snapshot().entries) == ["A", "A copy", "Same"]


def test_a_refused_file_is_reported_and_writes_nothing(env, tmp_path) -> None:
    path = tmp_path / "in.json"
    path.write_text(
        json.dumps({"schema": "stablenew.clip_recipes.v2", "recipes": [{}]}), encoding="utf-8"
    )
    env.seen.import_path = str(path)

    env.tab.import_recipes()
    env.runner.run_all()

    assert env.library.snapshot().entries == ()
    assert "Could not import" in env.tab.status_var.get()
    assert "Nothing was imported" in env.seen.reports[0][1]
    assert not env.tab._writing  # noqa: SLF001


def test_exported_file_imports_into_another_store_through_the_tab(env, tmp_path) -> None:
    env.library.save("Slow turn", "make_video", {"motion": "turns", "duration_seconds": 3.4})
    env.library.save("Next", "continue_clip", {"prompt": "on", "frame": "last"})
    env.runner.run_all()
    env.tab.export_recipes()
    env.runner.run_all()

    fresh = library_for(
        GenerationProfileService(
            GenerationProfileStore(tmp_path / "fresh"), ModelIdentityResolver()
        )
    )
    from src.app.clip_recipe_transfer import import_file

    report = import_file(fresh, env.seen.export_path)
    assert report.imported == 2 and report.skipped == 0
    assert sorted((r.name, r.target, dict(r.values)) for r in fresh.snapshot().entries) == sorted(
        (r.name, r.target, dict(r.values)) for r in env.library.snapshot().entries
    )


def test_the_file_buttons_are_off_while_a_write_runs(env) -> None:
    env.tab._writing = True  # noqa: SLF001
    env.tab._refresh_buttons()  # noqa: SLF001
    for button in (env.tab.export_all_button, env.tab.export_one_button, env.tab.import_button):
        assert str(button.cget("state")) == "disabled"
    env.tab._writing = False  # noqa: SLF001
    env.tab._refresh_buttons()  # noqa: SLF001
    assert str(env.tab.import_button.cget("state")) == "normal"
