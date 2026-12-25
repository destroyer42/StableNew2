"""LORA-LABEL-IN-APP on the PC: the labels window and the picker's "No label yet" list. Made-up LoRAs only."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.generation_profiles.lora_lookup import LoraLabelDesk
from src.gui.widgets import lora_labels_dialog as module
from src.gui.widgets.lora_labels_dialog import LoRALabelsDialog, UnlabelledRow
from src.gui_v2.lora_browser import unlabelled_loras
from src.image_backends.lora_labels import Suggestion, family_by_id
from src.utils.lora_scanner import LoRAResource
from tests.gui_v2.test_lora_browser_240 import Invoker, Workers

pytestmark = pytest.mark.gui


def lora(tmp_path, name, base_model=""):
    path = tmp_path / f"{name}.safetensors"
    path.write_bytes(b"x")
    location = SimpleNamespace(path=path, sidecar_metadata={"baseModel": base_model})
    record = SimpleNamespace(
        sha256="a" * 64, embedded_metadata={}, locations=(location,), compatibility=None
    )
    return LoRAResource(name, path, 1, [], "none", record=record)


@pytest.fixture
def window(tk_root, tmp_path, monkeypatch):
    workers, work = Workers(), []
    monkeypatch.setattr(module, "get_thread_registry", lambda: workers)
    monkeypatch.setattr(
        module, "suggest_family", lambda *_: Suggestion(family_by_id("flux1"), "made-up reason")
    )
    items = [lora(tmp_path, "new one"), lora(tmp_path, "old one", "Pony")]
    tk_root._resources = {item.name: item for item in items}
    tk_root._content_visibility_mode = "nsfw"
    tk_root._invoker = Invoker()
    dialog = LoRALabelsDialog(tk_root, "new one", desk=LoraLabelDesk(spawn=work.append))
    yield SimpleNamespace(
        dialog=dialog, workers=workers, work=work, picker=tk_root, folder=tmp_path
    )
    if not dialog.closed:
        dialog.destroy()


def saved(window, name):
    return json.loads((window.folder / f"{name}.civitai.info").read_text(encoding="utf-8"))


def test_the_unlabelled_come_first_and_a_suggestion_waits_for_a_yes(window):
    dialog = window.dialog
    groups = [dialog.tree.item(one, "text") for one in dialog.tree.get_children()]
    assert groups == ["No label yet (1)", "Labelled (1)"]
    assert dialog.agree_button.instate(["disabled"])

    window.workers.run()
    window.picker._invoker.drain()
    assert "FLUX.1" in dialog.hint.get() and "made-up reason" in dialog.hint.get()
    assert not list(window.folder.glob("*.info"))
    dialog.agree()
    assert saved(window, "new one") == {
        "baseModel": "Flux.1 D",
        "stablenewLabel": {"source": "file"},
    }
    assert dialog.saved.get() == "Labelled for FLUX.1."


def test_a_label_is_changed_by_hand(window):
    dialog = window.dialog
    dialog.render("old one")
    assert dialog.family.get() == "Pony (SDXL)" and "info file" in dialog.hint.get()
    dialog.family.set("SDXL")
    dialog.save()
    assert saved(window, "old one")["baseModel"] == "SDXL 1.0"
    assert saved(window, "old one")["stablenewLabel"] == {"source": "hand"}


def test_look_up_runs_once_and_stop_is_offered_while_it_runs(window):
    dialog = window.dialog
    assert dialog.stop_button.instate(["disabled"]) and not window.work
    dialog.look_up()
    dialog.look_up()
    assert len(window.work) == 1
    assert dialog.stop_button.instate(["!disabled"])
    assert dialog.look_up_button.instate(["disabled"])


def test_the_pickers_no_label_list_opens_the_label_and_hides_when_empty(tk_root, tmp_path):
    items = [lora(tmp_path, "new one"), lora(tmp_path, "old one", "Pony")]
    assert unlabelled_loras(items) == ["new one"]
    opened = []
    row = UnlabelledRow(tk_root, opened.append)
    row.grid(row=0, column=0)
    row.show(["new one"])
    assert row.title.get() == "No label yet (1)" and row.winfo_manager() == "grid"
    row.names.set("new one")
    row._picked()
    assert opened == ["new one"] and row.names.get() == ""
    row.show([])
    assert row.winfo_manager() == ""
