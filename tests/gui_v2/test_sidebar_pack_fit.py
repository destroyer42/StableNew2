"""PMF-1B: the PC sidebar's pack list gives each pack the phone's own mark for the Base Generation model."""

from __future__ import annotations

import json
import tkinter as tk
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from src.app.phone_control import pack_fit
from src.app.phone_control.sections_packs import read_pack
from src.controller.app_controller_services.pack_run_size import PackRunSize
from src.gui import sidebar_pack_fit
from src.gui.prompt_pack_adapter_v2 import PromptPackAdapterV2
from src.gui.sidebar_panel_v2 import SidebarPanelV2
from src.gui.theme_v2 import TEXT_MUTED
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
from src.image_backends.image_backend_types import configured_image_backend_id
from src.utils.prompt_packs import PromptPackInfo
from tests.app.test_phone_control_packs import write_pack
from tests.app.test_phone_pack_fit import SDXL, ZIMAGE, resolve

PLAIN = [{"text": "old oak, low sun"}]
WEIGHTED = [{"text": "(misty path:1.3), golden light", "negative": "blurry"}]
#: A ControlNet declaration Z-Image refuses, so the pack cannot run there.
REFUSED = [
    {
        "text": "a figure",
        "controlnet_units": [{"module": "canny", "model": "canny", "image": "x.png"}],
    }
]


def projection(name: str) -> SimpleNamespace:
    return SimpleNamespace(policy=resolve(name), model_name=name)


@pytest.fixture()
def root() -> Iterator[tk.Tk]:
    try:
        window = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk not available: {exc}")
    window.withdraw()
    yield window
    window.destroy()


def build(root: tk.Tk, folder, packs: dict[str, list]) -> SidebarPanelV2:
    for name, rows in packs.items():
        write_pack(folder, name=name, rows=rows)
    panel = SidebarPanelV2(root, prompt_pack_adapter=PromptPackAdapterV2(folder))
    panel.pack_list_var.set("")
    panel._populate_packs_for_selected_list()
    return panel


def shown(panel: SidebarPanelV2) -> list[str]:
    return list(panel.pack_listbox.get(0, "end"))


def phone_marks(folder, names, model: str) -> dict[str, dict]:
    policy = resolve(model)
    models = [(policy.family, policy, model)]
    found = {}
    for name in names:
        pack = read_pack(PromptPackInfo(name, folder / f"{name}.json", ""))
        found[name] = pack_fit.pack_fits(pack, models, configured_image_backend_id(), None)[
            policy.family
        ]
    return found


def test_phone_and_pc_give_the_same_marks_and_left_out(root, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sidebar_pack_fit, "_lora_resolver", lambda: None)
    panel = build(root, tmp_path, {"alpha": WEIGHTED, "beta": PLAIN, "gamma": REFUSED})
    before = {path.name: path.read_bytes() for path in tmp_path.glob("*.json")}
    for model in (SDXL, ZIMAGE):
        panel.pack_fit.on_model_projection(projection(model))
        marks = phone_marks(tmp_path, ("alpha", "beta", "gamma"), model)
        assert {name: pack_fit.shown_fit(fit) for name, fit in panel.pack_fit.fits.items()} == marks
    assert {path.name: path.read_bytes() for path in tmp_path.glob("*.json")} == before


def test_a_model_change_updates_marks_and_keeps_the_selection(root, tmp_path) -> None:
    panel = build(root, tmp_path, {"alpha": WEIGHTED, "beta": PLAIN})
    panel.pack_fit.on_model_projection(projection(SDXL))
    assert shown(panel) == ["Written for it · alpha", "Written for it · beta"]
    panel.pack_listbox.selection_set(0)
    panel._on_pack_selection_changed()

    panel.pack_fit.on_model_projection(projection(ZIMAGE))

    rows = shown(panel)
    assert rows[0].startswith("Converted · alpha · leaves out ")
    assert "negative prompt" in rows[0] and "word weights" in rows[0]
    assert [panel._current_pack_names[i] for i in panel.pack_listbox.curselection()] == ["alpha"]
    assert panel.pack_fit.detail_label.cget("text").startswith("alpha: Converted. Left out: ")


def test_a_pack_that_cannot_run_says_why_and_can_still_be_chosen(root, tmp_path) -> None:
    panel = build(root, tmp_path, {"a_refused": REFUSED, "beta": PLAIN})
    panel.pack_fit.on_model_projection(projection(ZIMAGE))

    assert panel._current_pack_names == ["beta", "a_refused"]  # marks sort before names
    last = shown(panel)[1]
    assert last.startswith("Cannot run · a_refused · ")
    assert str(panel.pack_listbox.itemcget(1, "foreground")) == TEXT_MUTED
    panel.pack_listbox.selection_set(1)
    panel._on_pack_selection_changed()
    assert panel.pack_listbox.curselection() == (1,)
    assert panel.pack_fit.detail_label.cget("text").startswith("a_refused: Cannot run: ")
    assert panel._get_selected_pack_summary().name == "a_refused"


def test_an_unidentified_model_leaves_the_plain_list(root, tmp_path) -> None:
    panel = build(root, tmp_path, {"beta": PLAIN})

    panel.pack_fit.on_model_projection(projection(SDXL))
    assert shown(panel) == ["Written for it · beta"]

    panel.pack_fit.on_model_projection(projection("mystery.safetensors"))
    assert shown(panel) == ["beta"]
    assert panel.pack_fit.detail_label.cget("text") == sidebar_pack_fit.NOT_IDENTIFIED_TEXT


def test_the_base_generation_model_drives_the_marks(root, tmp_path) -> None:
    panel = build(root, tmp_path, {"alpha": WEIGHTED})
    panel.base_generation_panel.model_var.set(ZIMAGE)
    assert shown(panel)[0].startswith("Converted · alpha · leaves out ")


def test_packs_are_read_once_until_their_file_changes(root, tmp_path, monkeypatch) -> None:
    reads: list[str] = []
    monkeypatch.setattr(
        sidebar_pack_fit, "read_pack", lambda info: reads.append(info.name) or read_pack(info)
    )
    panel = build(root, tmp_path, {f"pack_{index:03}": PLAIN for index in range(60)})
    panel.pack_fit.on_model_projection(projection(SDXL))
    panel.pack_fit.on_model_projection(projection(ZIMAGE))
    assert len(reads) == 60

    path = tmp_path / "pack_000.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(document, indent=4), encoding="utf-8")
    panel._populate_packs_for_selected_list()
    assert reads[60:] == ["pack_000"]


def test_the_nearest_size_is_offered_and_only_a_press_uses_it(root, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sidebar_pack_fit, "_lora_resolver", lambda: None)
    klein = KLEIN_PROFILE_V1.transformer.filename
    size = {"txt2img": {"model": klein, "width": 570, "height": 1000}}
    path = write_pack(tmp_path, name="odd size", rows=PLAIN)
    document = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**document, "preset_data": size}), encoding="utf-8")
    panel = build(root, tmp_path, {"plain": PLAIN})
    chosen: dict[str, PackRunSize] = {}
    panel.app_state = SimpleNamespace(pack_run_sizes=chosen)
    fit = panel.pack_fit
    fit.on_model_projection(projection(klein))

    panel.pack_listbox.selection_set(panel._current_pack_names.index("plain"))
    fit.show_selected()
    assert not fit.size_buttons
    panel.pack_listbox.selection_clear(0, "end")
    panel.pack_listbox.selection_set(panel._current_pack_names.index("odd size"))
    fit.show_selected()
    assert not chosen  # showing the offer changes nothing
    before = fit.size_buttons["odd size"].cget("text")
    assert "576x1008" in before
    fit.size_buttons["odd size"].invoke()
    assert chosen == {"odd size": PackRunSize(klein, (570, 1000), (576, 1008))}
    assert fit.size_buttons["odd size"].cget("text") != before
    fit.size_buttons["odd size"].invoke()
    assert not chosen
