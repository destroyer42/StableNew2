"""MEC-901/905: the catalog's Compatibility Probe dialog, options and confirmed admission."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.gui.controllers import model_evidence_probe as probe_module
from src.gui.controllers.model_evidence_probe import probe_options, sidecar_base_model
from src.gui.views import model_evidence_window as module
from src.gui.views.compatibility_probe_dialog import CompatibilityProbeDialog
from src.gui.views.model_evidence_window import ModelEvidenceWindow, RowAssessment
from src.learning.compatibility_probe import RECIPES
from src.learning.model_run_history import ModelRunSummary
from tests.gui_v2.test_model_evidence_catalog_900 import census_row, make_owner, pump

RESOURCES = {
    "samplers": ["Euler a", "Euler", "DPM++ 2M"],
    "schedulers": ["automatic", "Karras", "SGM Uniform"],
}
HISTORY = ModelRunSummary(
    completed=32,
    settings=(
        ("sampler_name", (("DPM++ 2M", 30),)),
        ("scheduler", (("Karras", 30),)),
        ("steps", (("36", 30),)),
        ("cfg_scale", (("8.1", 30),)),
    ),
    resolution=(("1024x1024", 30),),
)


def test_options_put_your_usual_settings_first_and_match_backend_spelling():
    options = probe_options(
        family="sdxl", variant="turbo", base_model_hint="", history=HISTORY, resources=RESOURCES
    )
    assert options.preselected[0] == "history"
    usual = next(r for r in options.recipes if r.key == "history")
    assert usual.settings["steps"] == 36 and usual.settings["cfg_scale"] == 8.1
    assert "sdxl_turbo" in options.preselected and len(options.preselected) <= 4
    sd15 = next(r for r in options.recipes if r.key == "sd15")
    assert sd15.settings["scheduler"] == "automatic"  # the backend's own spelling, not a substitute
    assert any(
        "Simple" in problem for problem in options.unavailable
    )  # flux's scheduler is missing
    assert any("not a recommendation" in note for note in options.notes)


def test_options_without_backend_inventory_keep_names_and_say_so():
    options = probe_options(
        family="unknown", variant="", base_model_hint="SD 1.5", history=None, resources={}
    )
    assert options.preselected[0] == "sd15" and not options.unavailable
    assert any("not loaded" in note for note in options.notes)


def test_sidecar_base_model_is_read_from_either_sidecar_name(tmp_path):
    model = tmp_path / "m.safetensors"
    model.write_bytes(b"x")
    assert sidecar_base_model(model) == ""
    (tmp_path / "m.civitai.info").write_text(json.dumps({"baseModel": "Pony"}), encoding="utf-8")
    assert sidecar_base_model(model) == "Pony"


def dialog(tk_root, queued=None):
    return CompatibilityProbeDialog(
        tk_root,
        model="test.safetensors",
        sha256="a" * 64,
        family="sdxl",
        recipes=[RECIPES["sdxl"], RECIPES["sd15"], RECIPES["flux"]],
        preselected=["sdxl", "sd15"],
        unavailable=[],
        notes=["note"],
        on_queue=(queued or []).append,
    )


def test_dialog_totals_and_validates_the_design(tk_root):
    view = dialog(tk_root)
    assert view.total.get() == "2 recipes × 2 images = 4 images"
    assert view.design().total_images == 4
    view.selected["sd15"].set(False)
    with pytest.raises(ValueError, match="Choose 2"):
        view.design()
    view.selected["flux"].set(True)
    view.images.set(3)
    view._update_total()
    assert view.total.get() == "2 recipes × 3 images = 6 images"
    view.destroy()


def probe_window(tk_root, monkeypatch, *, confirm=True):
    calls = SimpleNamespace(prepared=[], admitted=[], asked=[])
    batch = SimpleNamespace(
        confirmation="Queue this probe?", experiments=(SimpleNamespace(records=("njr",)),)
    )

    def prepare(service, design, context, cancelled):
        calls.prepared.append((design, context))
        return batch

    service = SimpleNamespace(
        admit=lambda b, context, confirmed, cancelled: calls.admitted.append((b, confirmed))
        or SimpleNamespace(describe=lambda: "Confirmed admissions: 1 experiments")
    )
    monkeypatch.setattr(probe_module, "prepare_probe", prepare)
    monkeypatch.setattr(
        module.messagebox, "askyesno", lambda *a, **k: calls.asked.append(a) or confirm
    )
    window = ModelEvidenceWindow(make_owner(tk_root, qualification_batch=service))
    window.census = {"assets": [census_row(), census_row("models/Stable-diffusion/b.safetensors")]}
    window._render_assets()
    window._capture_planning_inputs = lambda row=None: ("inputs", row["relative"])
    window._context = lambda inputs: SimpleNamespace(inputs=inputs)
    view = dialog(tk_root)
    view.relative = "models/Stable-diffusion/test.safetensors"
    window._probe_dialog = view
    return window, view, calls, batch


def test_queue_probe_admits_only_after_confirmation(tk_root, monkeypatch):
    window, view, calls, batch = probe_window(tk_root, monkeypatch)
    window._queue_probe(view)
    pump(tk_root, lambda: bool(calls.admitted))
    design, context = calls.prepared[0]
    assert design.sha256 == "a" * 64 and len(design.recipes) == 2
    assert context.inputs == ("inputs", "models/Stable-diffusion/test.safetensors")
    assert calls.asked and calls.admitted == [(batch, True)]
    assert "Experiment Library" in view.text.get("1.0", "end")
    window._close()


def test_declined_probe_admits_nothing(tk_root, monkeypatch):
    window, view, calls, _batch = probe_window(tk_root, monkeypatch, confirm=False)
    window._queue_probe(view)
    pump(tk_root, lambda: "not confirmed" in view.status.get())
    assert calls.admitted == []
    window._close()


def test_selecting_another_checkpoint_makes_the_probe_stale(tk_root, monkeypatch):
    window, view, calls, _batch = probe_window(tk_root, monkeypatch)
    window._plan = lambda **_kw: None
    window.tree.selection_set("1")
    window._selected_model_changed()
    assert view._stale and str(view.queue_button.cget("state")) == "disabled"
    window._queue_probe(view)
    tk_root.update()
    assert calls.prepared == []
    window._close()


# ----------------------------------------------------------------- MEC-902 review and explicit classification


def review_window(tk_root, tmp_path, monkeypatch, *, confirm=True):
    from src.learning.probe_verdict import VerdictStore

    asked = []
    monkeypatch.setattr(module.messagebox, "askyesno", lambda *a, **k: asked.append(a) or confirm)
    window = ModelEvidenceWindow(make_owner(tk_root))
    window.verdicts = VerdictStore(tmp_path / "verdicts")
    window._verdicts = {}
    model = tmp_path / "m.safetensors"
    model.write_bytes(b"x")
    row = census_row(
        "models/Stable-diffusion/m.safetensors", sha256="a" * 64, identity_status="verified"
    )
    window.census = {"assets": [row]}
    window._paths = {row["relative"]: model}
    window._render_assets()
    window._plan = lambda **_kw: None
    window.tree.selection_set(window.tree.get_children()[0])
    tk_root.update()  # the selection event runs before the operator can press a button
    verified = []
    window._verify_selected = lambda: verified.append(True)
    window._review_probe()
    pump(tk_root, lambda: window._verdict_dialog is not None)
    window._verdict_dialog.runs.set("works")  # nothing is chosen until the operator does
    return window, window._verdict_dialog, model, asked, verified


def test_saved_verdict_is_advisory_and_shown_in_the_catalog(tk_root, tmp_path, monkeypatch):
    window, view, model, _asked, _verified = review_window(tk_root, tmp_path, monkeypatch)
    view.lineage.set("SD 1.5")
    view.notes.insert("1.0", "faces clean at 512")
    window._assessments = {
        "models/Stable-diffusion/m.safetensors": RowAssessment(
            "Verified", "unknown", 0, "Family unknown."
        )
    }
    window._save_verdict(view)
    assert window.verdicts.load("a" * 64).lineage == "sd15"
    assert "YOUR PROBE VERDICT" in window.details.get("1.0", "end")
    assert (
        "Your verdict: Works; looks like SD 1.5"
        in window.tree.item(window.tree.get_children()[0], "values")[5]
    )
    assert not list(
        tmp_path.glob("*.civitai.info")
    )  # a verdict alone writes nothing next to the model
    window._close()


def test_classification_writes_sidecar_only_after_confirmation(tk_root, tmp_path, monkeypatch):
    window, view, model, asked, verified = review_window(tk_root, tmp_path, monkeypatch)
    view.lineage.set("Pony (SDXL-based)")
    window._classify(view)
    sidecar = tmp_path / "m.civitai.info"
    assert asked and str(sidecar) in asked[0][1]
    assert json.loads(sidecar.read_text(encoding="utf-8"))["baseModel"] == "SDXL 1.0 (Pony)"
    assert verified == [True] and window.verdicts.load("a" * 64).lineage == "pony"
    window._classify(view)  # a second attempt never overwrites
    assert "never overwrites" in view.status.get()
    window._close()


def test_declined_classification_writes_nothing(tk_root, tmp_path, monkeypatch):
    window, view, _model, asked, verified = review_window(
        tk_root, tmp_path, monkeypatch, confirm=False
    )
    view.lineage.set("SDXL")
    window._classify(view)
    assert asked and not (tmp_path / "m.civitai.info").exists() and verified == []
    assert window.verdicts.load("a" * 64) is None
    window._close()


def test_details_show_your_usual_settings_as_a_probe_recipe(tk_root):
    window = ModelEvidenceWindow(make_owner(tk_root))
    row = census_row()
    window.census = {"assets": [row]}
    window._history = {"test": HISTORY}
    window._history_state = "ready"
    window._render_assets()
    window._plan = lambda **_kw: None
    window.tree.selection_set(window.tree.get_children()[0])
    tk_root.update()
    text = window.details.get("1.0", "end")
    assert "Your usual settings: 1024×1024, DPM++ 2M Karras, 36 steps, CFG 8.1" in text
    assert "not a recommendation" in text
    window._close()


# ----------------------------------------------------------------- MEC-903 batch Civitai lookup


def lookup_window(tk_root, tmp_path, monkeypatch, *, confirm):
    from src.generation_profiles.civitai_lookups import LookupStore, LookupSummary

    asked, sent = [], []
    monkeypatch.setattr(module.messagebox, "askyesno", lambda *a, **k: asked.append(a) or confirm)

    def fake_batch(hashes, *, store, **_kw):
        sent.extend(hashes)
        store.save(hashes[0], {"status": "service_error", "http_status": 404})
        return LookupSummary(not_found=1)

    monkeypatch.setattr(module, "batch_lookup", fake_batch)
    window = ModelEvidenceWindow(make_owner(tk_root))
    window.lookups = LookupStore(tmp_path / "lookups")
    window._lookups = {}
    rows = [
        census_row(sha256="a" * 64, identity_status="verified"),
        census_row("models/Stable-diffusion/unverified.safetensors"),
    ]
    window.census = {"assets": rows}
    window._render_assets()
    window._plan = lambda **_kw: None
    window.tree.selection_set(window.tree.get_children()[0])
    tk_root.update()
    return window, asked, sent


def test_batch_lookup_sends_nothing_without_confirmation(tk_root, tmp_path, monkeypatch):
    window, asked, sent = lookup_window(tk_root, tmp_path, monkeypatch, confirm=False)
    window._batch_lookup()
    assert "Send 1 SHA-256 hash" in asked[0][1] and sent == []
    assert window.status.get() == "Nothing was sent."
    window._close()


def test_confirmed_batch_lookup_saves_and_shows_results(tk_root, tmp_path, monkeypatch):
    window, _asked, sent = lookup_window(tk_root, tmp_path, monkeypatch, confirm=True)
    window._batch_lookup()
    pump(tk_root, lambda: "Civitai lookup" in window.status.get())
    assert sent == ["a" * 64]  # only verified hashes
    assert "Not found on Civitai" in window.details.get("1.0", "end")
    window._close()


def test_not_working_rows_show_triage_under_the_next_step(tk_root):
    window = ModelEvidenceWindow(make_owner(tk_root))
    row = census_row(
        "models/Stable-diffusion/Not Working/inpaint.safetensors",
        header={"checkpoint_architecture": "sdxl_inpaint"},
    )
    window.census = {"assets": [row]}
    window._assessments = {
        row["relative"]: RowAssessment("Verified", "sdxl", 0, "Nothing to vary yet.")
    }
    window._history, window._history_state = {}, "ready"
    window._render_assets()
    window._plan = lambda **_kw: None
    window.tree.selection_set(window.tree.get_children()[0])
    tk_root.update()
    text = window.details.get("1.0", "end")
    assert text.index("WHY IT MAY NOT WORK") < text.index("PAST RUNS")
    assert "inpainting checkpoint" in text
    window._close()
