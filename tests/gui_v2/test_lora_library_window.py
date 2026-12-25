"""V64-LORA-LIBRARY: the My LoRAs window and both helper slots on the PC. Tiny made-up files, no dialogs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.assets import lora_library as library
from src.gui.views import video_workflow_lora_library_v2 as window_module
from src.gui.views.video_workflow_helper_loras_v2 import HelperLorasPanel
from src.gui.views.video_workflow_lora_library_v2 import LoraLibraryWindow
from tests.helpers.tiny_lora import plain_lora, write_lora
from tests.video.test_wan_lora_helper_slots import _spec

pytestmark = pytest.mark.gui


@pytest.fixture
def env(tk_root, tmp_path):
    loras = tmp_path / "loras"
    loras.mkdir()
    spec = _spec()
    panel = HelperLorasPanel(tk_root, on_change=lambda: None)
    panel.apply({"workflow_id": spec.workflow_id, "workflow_version": spec.workflow_version})
    window = LoraLibraryWindow(
        tk_root, on_change=panel.library_changed, folders=lambda: [loras], run=lambda work: work()
    )
    yield SimpleNamespace(window=window, panel=panel, loras=loras, path=tmp_path)
    window.destroy()
    panel.destroy()


def _add(env, name: str, fill: int = 0) -> None:
    env.window.inspect(str(write_lora(env.path / name, fill=fill)))
    env.window.add()
    env.window._poll()


def _listed(env) -> list[str]:
    """The LoRAs added here: the list also holds "None" and the app's own helpers, all by name."""

    built_in = {item.label for item in library.WAN_HELPER_LORAS}
    return [name for name in env.panel.helper_combos[1].cget("values")[1:] if name not in built_in]


def test_the_expert_must_be_chosen_before_a_lora_can_be_added(env) -> None:
    window = env.window
    window.inspect(str(write_lora(env.path / "style.safetensors")))
    assert window.expert_var.get() == "" and window.add_button.instate(["disabled"])
    window.expert_buttons["both"].invoke()
    assert window.add_button.instate(["!disabled"])
    window.name_var.set("Soft light")
    window.add()
    window._poll()
    assert _listed(env) == ["Soft light"]
    assert "ready in both helper slots" in window.message_var.get()
    (item,) = library.load_library()
    assert item.expert == "both" and window.tree.get_children() == (item.id,)


def test_a_suggestion_is_shown_as_one(env) -> None:
    env.window.inspect(str(write_lora(env.path / "style_low_noise.safetensors")))
    assert env.window.expert_var.get() == "low"
    assert "suggests low noise; check" in env.window.facts_label.cget("text")


def test_refusals_say_why_and_import_nothing(env) -> None:
    shapes = {**plain_lora(), "diffusion_model.blocks.0.ffn.0.dora_scale": [13824, 1]}
    env.window.inspect(str(write_lora(env.path / "d.safetensors", shapes)))
    assert "is a DoRA" in env.window.message_var.get()
    assert not env.window.form.grid_info()

    env.window.inspect(str(write_lora(env.path / "a_high.safetensors")))
    env.window.name_var.set("")
    env.window.add()
    env.window._poll()
    assert "Give the LoRA a name" in env.window.message_var.get()
    assert env.window.add_button.instate(["!disabled"]), "the form stays, to correct it"
    assert library.load_library() == ()


def test_a_choice_follows_a_rename_and_is_cleared_by_a_removal(env, monkeypatch) -> None:
    _add(env, "one_high.safetensors")
    _add(env, "two_low.safetensors", fill=1)
    first, second = library.load_library()
    panel = env.panel
    for index, item in enumerate((first, second)):
        panel.helper_vars[index].set(item.label)
        panel._fill_defaults(index)
    assert panel.value() == [
        {"helper": first.id, "high": "0.8", "low": "0"},
        {"helper": second.id, "high": "0", "low": "0.8"},
    ]
    window = env.window
    window.tree.selection_set(second.id)
    monkeypatch.setattr(window_module.simpledialog, "askstring", lambda *_a, **_k: "Renamed")
    window.rename()
    assert panel.helper_vars[1].get() == "Renamed"
    assert panel.value()[1]["helper"] == second.id

    window.tree.selection_set(first.id)
    monkeypatch.setattr(window_module.messagebox, "askyesno", lambda *_a, **_k: False)
    window.remove()
    assert len(library.load_library()) == 2
    monkeypatch.setattr(window_module.messagebox, "askyesno", lambda *_a, **_k: True)
    window.remove()
    assert panel.value() == [{"helper": second.id, "high": "0", "low": "0.8"}]
    assert (env.loras / "one_high.safetensors").is_file()


def test_the_panel_opens_one_window(env) -> None:
    first = env.panel.open_library()
    assert env.panel.open_library() is first
    first.destroy()
    again = env.panel.open_library()
    assert again is not first
    again.destroy()


def test_an_unexpected_error_is_raised_and_the_window_is_usable_again(env, monkeypatch) -> None:
    window = env.window

    def broken(*_args, **_options):
        raise RuntimeError("boom")

    monkeypatch.setattr(library, "import_lora", broken)
    window.inspect(str(write_lora(env.path / "style_low_noise.safetensors")))
    raised: list[BaseException] = []

    def run(work) -> None:
        try:
            work()
        except RuntimeError as exc:
            raised.append(exc)

    window._run = run
    window.add()
    window._poll()
    assert len(raised) == 1
    assert window.message_var.get() == "Not imported. The import stopped on an unexpected error."
    assert window.add_button.instate(["!disabled"])
