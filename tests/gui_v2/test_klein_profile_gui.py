"""PR-IMG-116: truthful FLUX.2 Klein controls (Base Generation) and the explicit Review edit selection."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.gui.base_generation_panel_v2 import BaseGenerationPanelV2
from src.gui.view_contracts.review_workspace_contract import item_key
from src.gui.views import review_klein_engine_v2
from src.gui.views.review_klein_engine_v2 import FROM_FILE
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.gui_v2.model_policy_projection import project_model_selection
from src.image_backends.comfy_ideogram46_edit import IDEOGRAM46_EDIT_METADATA_KEY
from src.image_backends.comfy_qwen_edit import QWEN_EDIT_METADATA_KEY
from src.image_backends.forge_klein_profile import KLEIN_EDIT_METADATA_KEY
from src.learning.learning_record import LearningRecordWriter
from src.review.workflow_adapter import ReviewWorkflowAdapter
from tests.helpers.klein_comfy_files import install_klein_files

KLEIN = "flux-2-klein-4b-fp8.safetensors"


def test_projection_is_pure_and_klein_specific() -> None:
    inactive = project_model_selection("sdxl.safetensors", "forge_webui")
    assert not inactive.constrained and inactive.note == "" and inactive.blocking == ""
    active = project_model_selection(KLEIN, "forge_webui")
    assert active.constrained and active.blocking == ""
    assert tuple(active.state(name).value for name in ("sampler", "scheduler", "steps", "cfg_scale")) == ("Euler", "Beta", 4, 1.0)
    assert [(w, h) for _, w, h in active.presets] == [(768, 1024), (1024, 1024)]
    assert "fixed distilled settings" in active.note


def test_projection_on_a1111_is_an_actionable_message_not_a_backend_switch() -> None:
    projection = project_model_selection(KLEIN, "a1111_webui")
    assert projection.constrained
    assert "runs only on the Forge WebUI backend" in projection.blocking
    assert "will not switch backends" in projection.blocking


def _panel(tk_root: tk.Tk, backend_id: str) -> BaseGenerationPanelV2:
    panel = BaseGenerationPanelV2(tk_root, models=["sdxl.safetensors", KLEIN], samplers=["Euler", "Euler a"], include_vae=True)
    panel._model_policy_projection._backend_id_provider = lambda: backend_id
    return panel


def test_selecting_klein_fixes_and_locks_the_controls_then_sdxl_restores_them(tk_root: tk.Tk) -> None:
    panel = _panel(tk_root, "forge_webui")
    try:
        panel.model_var.set("sdxl.safetensors")
        panel.sampler_var.set("Euler a")
        panel.steps_var.set(30)
        panel.cfg_var.set(7.0)
        panel.width_var.set("832")
        panel.height_var.set("1216")
        before_states = {n: str(getattr(panel, n).cget("state")) for n in ("_sampler_combo", "_steps_spin", "_cfg_spin", "_width_combo")}
        before_presets = tuple(panel._preset_combo["values"])
        before_helper = str(panel._helper_label.cget("text"))

        panel.model_var.set(KLEIN)
        assert (panel.sampler_var.get(), panel.scheduler_var.get(), panel.steps_var.get(), panel.cfg_var.get()) == ("Euler", "Beta", 4, 1.0)
        assert (panel.width_var.get(), panel.height_var.get()) == ("832", "1216")  # a size Klein can make stays
        assert tuple(panel._preset_combo["values"]) == ("768x1024 (3:4)", "1024x1024 (1:1)")
        for name in ("_sampler_combo", "_scheduler_combo", "_steps_spin", "_cfg_spin", "_vae_combo"):
            assert str(getattr(panel, name).cget("state")) == "disabled", name
        for name in ("_width_combo", "_height_combo"):
            assert str(getattr(panel, name).cget("state")) != "disabled", name
        assert "fixed distilled settings" in str(panel._helper_label.cget("text"))
        overrides = panel.get_overrides()
        assert (overrides["sampler"], overrides["steps"], overrides["cfg_scale"]) == ("Euler", 4, 1.0)

        panel.model_var.set("sdxl.safetensors")
        assert tuple(panel._preset_combo["values"]) == before_presets
        assert {n: str(getattr(panel, n).cget("state")) for n in before_states} == before_states
        assert str(panel._helper_label.cget("text")) == before_helper
        assert "768x1024 (3:4)" not in panel._preset_map
    finally:
        panel.destroy()


def _configure_non_default_sdxl(panel: BaseGenerationPanelV2) -> dict:
    panel.model_var.set("sdxl.safetensors")
    panel.sampler_var.set("Euler a")
    panel.scheduler_var.set("Karras")
    panel.steps_var.set(37)
    panel.cfg_var.set(6.5)
    panel.vae_var.set("sdxl_vae.safetensors")
    panel.width_var.set("1152")
    panel.height_var.set("896")
    panel.resolution_preset_var.set("1152x896 (9:7)")
    return {
        "sampler": panel.sampler_var.get(), "scheduler": panel.scheduler_var.get(), "steps": panel.steps_var.get(),
        "cfg": panel.cfg_var.get(), "vae": panel.vae_var.get(), "width": panel.width_var.get(),
        "height": panel.height_var.get(), "preset": panel.resolution_preset_var.get(),
    }


def _snapshot(panel: BaseGenerationPanelV2) -> dict:
    return {
        "sampler": panel.sampler_var.get(), "scheduler": panel.scheduler_var.get(), "steps": panel.steps_var.get(),
        "cfg": panel.cfg_var.get(), "vae": panel.vae_var.get(), "width": panel.width_var.get(),
        "height": panel.height_var.get(), "preset": panel.resolution_preset_var.get(),
    }


def test_klein_to_sdxl_round_trip_restores_the_exact_previous_non_default_values(tk_root: tk.Tk) -> None:
    panel = _panel(tk_root, "forge_webui")
    try:
        before = _configure_non_default_sdxl(panel)
        panel.model_var.set(KLEIN)
        assert _snapshot(panel) != before and panel.steps_var.get() == 4  # Klein values are in effect
        panel.model_var.set("sdxl.safetensors")
        assert _snapshot(panel) == before
        assert panel._model_policy_projection._saved_states == {} and panel._model_policy_projection.drafts == {}
    finally:
        panel.destroy()


def test_repeated_refresh_while_klein_is_active_never_overwrites_the_snapshot(tk_root: tk.Tk) -> None:
    panel = _panel(tk_root, "forge_webui")
    try:
        before = _configure_non_default_sdxl(panel)
        panel.model_var.set(KLEIN)
        for _ in range(3):
            panel._model_policy_projection.refresh()
        panel.model_var.set(KLEIN)  # re-selecting Klein is not a new transition either
        panel.model_var.set("sdxl.safetensors")
        assert _snapshot(panel) == before
    finally:
        panel.destroy()


def test_a_second_klein_session_snapshots_the_values_at_that_time(tk_root: tk.Tk) -> None:
    panel = _panel(tk_root, "forge_webui")
    try:
        _configure_non_default_sdxl(panel)
        panel.model_var.set(KLEIN)
        panel.model_var.set("sdxl.safetensors")
        panel.steps_var.set(21)
        panel.cfg_var.set(4.0)
        panel.model_var.set(KLEIN)
        panel.model_var.set("sdxl.safetensors")
        assert (panel.steps_var.get(), panel.cfg_var.get()) == (21, 4.0)
    finally:
        panel.destroy()


def test_a1111_selection_shows_the_blocking_message_in_the_panel(tk_root: tk.Tk) -> None:
    panel = _panel(tk_root, "a1111_webui")
    try:
        panel.model_var.set(KLEIN)
        assert "runs only on the Forge WebUI backend" in str(panel._helper_label.cget("text"))
    finally:
        panel.destroy()


def test_other_models_never_activate_the_projection(tk_root: tk.Tk) -> None:
    panel = _panel(tk_root, "forge_webui")
    try:
        panel.model_var.set("sdxl.safetensors")
        panel.steps_var.set(30)
        assert panel.steps_var.get() == 30
        assert not panel._model_policy_projection.active
    finally:
        panel.destroy()


def test_review_adapter_marks_each_target_for_the_explicit_klein_edit(tmp_path: Path) -> None:
    targets = [tmp_path / "a.png"]
    marked = ReviewWorkflowAdapter.with_klein_edit_request({str(targets[0]): {"parent_job_id": "p"}}, targets)
    assert marked == {str(targets[0]): {"parent_job_id": "p", KLEIN_EDIT_METADATA_KEY: True}}
    assert ReviewWorkflowAdapter.with_klein_edit_request(None, targets) == {str(targets[0]): {KLEIN_EDIT_METADATA_KEY: True}}


class _RecordingController:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def on_reprocess_images_with_prompt_delta(self, **kwargs: Any) -> int:
        self.calls.append(kwargs)
        return 1


def _review(tk_root: tk.Tk, tmp_path: Path, count: int = 1) -> tuple[ReviewTabFrame, _RecordingController, list[Path]]:
    controller = _RecordingController()
    tab = ReviewTabFrame(tk_root, app_controller=controller)
    images = []
    for i in range(count):
        path = tmp_path / f"r{i}.png"
        Image.new("RGB", (32, 32)).save(path)
        images.append(path)
    # PR-REVIEW-LIFECYCLE-621: Re-work acts on the images marked for it (a Learning evidence decision).
    writer = LearningRecordWriter(tmp_path / "evidence.jsonl")
    tab._resolve_evidence_writer = lambda: writer
    tab._set_selected_images(list(images))
    tab._bind_writer()
    for path in images:
        assert tab._session.decide(item_key(path), "rework")
    return tab, controller, images


def test_review_klein_edit_submits_one_image_as_img2img_replace_with_the_explicit_marker(tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tkinter import messagebox

    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **k: None)
    tab, controller, images = _review(tk_root, tmp_path)
    try:
        tab.stage_adetailer_var.set(True)
        tab.klein_edit_var.set(True)
        assert (tab.stage_img2img_var.get(), tab.stage_adetailer_var.get(), tab.stage_upscale_var.get()) == (True, False, False)
        assert tab.prompt_mode_var.get() == "replace"
        tab.prompt_text.insert("1.0", "change only the jacket to deep red leather")
        tab._start_rework()
        (call,) = controller.calls
        assert call["stages"] == ["img2img"]
        assert call["image_paths"] == [str(images[0])]
        assert (call["prompt_mode"], call["negative_prompt_mode"], call["batch_size"]) == ("replace", "replace", 1)
        assert call["negative_prompt_delta"] == ""
        assert call["source_metadata_by_image"][str(images[0])][KLEIN_EDIT_METADATA_KEY] is True
    finally:
        tab.destroy()


def test_review_klein_edit_requires_exactly_one_image_and_an_edit_prompt(tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tkinter import messagebox

    warnings: list[str] = []
    monkeypatch.setattr(messagebox, "showwarning", lambda title, message, **k: warnings.append(message))
    tab, controller, images = _review(tk_root, tmp_path, count=2)
    try:
        tab.klein_edit_var.set(True)
        tab.prompt_text.insert("1.0", "make it red")
        tab._start_rework()  # two images: the second picture has its own box
        assert controller.calls == [] and "exactly one" in warnings[-1]
        assert tab._session.decide(item_key(images[1]), "retain")  # one image left marked
        tab.prompt_text.delete("1.0", tk.END)
        tab._start_rework()
        assert controller.calls == [] and "Describe the desired edit" in warnings[-1]
    finally:
        tab.destroy()


@pytest.mark.parametrize(
    ("variable", "key"),
    [
        ("ideogram46_edit_var", IDEOGRAM46_EDIT_METADATA_KEY),
        ("qwen_edit_var", QWEN_EDIT_METADATA_KEY),
    ],
)
def test_review_comfy_edit_submits_one_marked_image(
    tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str, key: str
) -> None:
    from tkinter import messagebox

    warnings: list[str] = []
    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **k: None)
    monkeypatch.setattr(
        messagebox, "showwarning", lambda title, message, **k: warnings.append(message)
    )
    tab, controller, images = _review(tk_root, tmp_path, count=2)
    try:
        getattr(tab, variable).set(True)
        tab.prompt_text.insert("1.0", "make the bicycle red")
        tab._start_rework()
        assert controller.calls == [] and "exactly one" in warnings[-1]
        assert tab._session.decide(item_key(images[1]), "retain")  # one image left marked
        tab.prompt_text.delete("1.0", tk.END)
        tab._start_rework()
        assert controller.calls == [] and "Describe the desired edit" in warnings[-1]
        tab.prompt_text.insert("1.0", "make the bicycle red")
        tab._start_rework()
        (call,) = controller.calls
        assert (call["stages"], call["image_paths"]) == (["img2img"], [str(images[0])])
        assert (call["prompt_mode"], call["negative_prompt_delta"], call["batch_size"]) == (
            "replace",
            "",
            1,
        )
        assert call["source_metadata_by_image"] == {str(images[0]): {key: True}}
    finally:
        tab.destroy()


def test_review_offers_one_edit_at_a_time_and_gives_the_form_back(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    tab, _controller, _ = _review(tk_root, tmp_path)
    try:
        _ordinary_review(tab)
        before = _review_state(tab)
        tab.klein_edit_var.set(True)
        tab.ideogram46_edit_var.set(True)
        assert (
            not tab.klein_edit_var.get()
            and tab.stage_img2img_var.get()
            and not tab.stage_upscale_var.get()
        )
        tab.klein_edit_var.set(True)
        assert not tab.ideogram46_edit_var.get() and tab.prompt_mode_var.get() == "replace"
        tab.qwen_edit_var.set(True)
        assert not tab.klein_edit_var.get() and tab.stage_img2img_var.get()
        tab.ideogram46_edit_var.set(True)
        assert not tab.qwen_edit_var.get() and tab.prompt_mode_var.get() == "replace"
        tab.ideogram46_edit_var.set(False)
        assert _review_state(tab) == before
    finally:
        tab.destroy()


def test_review_without_the_klein_selection_is_the_unchanged_reprocess_path(tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tkinter import messagebox

    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **k: None)
    tab, controller, images = _review(tk_root, tmp_path)
    try:
        tab.stage_img2img_var.set(True)
        tab._start_rework()
        (call,) = controller.calls
        assert call["stages"] == ["img2img", "adetailer"]
        assert call["prompt_mode"] == "append"
        assert call["source_metadata_by_image"] is None
    finally:
        tab.destroy()


# --- Review: the Klein checkbox must leave ordinary Review state exactly as it found it -------------------------


def _ordinary_review(tab: ReviewTabFrame) -> None:
    """A deliberately non-default ordinary Review configuration with work in progress in several modes."""

    tab.stage_img2img_var.set(False)
    tab.stage_adetailer_var.set(True)
    tab.stage_upscale_var.set(True)
    tab.batch_size_var.set(4)
    tab.prompt_mode_var.set("modify")
    tab.negative_mode_var.set("append")
    tab.prompt_text.delete("1.0", tk.END)
    tab.prompt_text.insert("1.0", "modified ordinary prompt")
    tab.negative_text.delete("1.0", tk.END)
    tab.negative_text.insert("1.0", "ordinary negative delta")


def _review_state(tab: ReviewTabFrame) -> dict:
    return {
        "img2img": tab.stage_img2img_var.get(), "adetailer": tab.stage_adetailer_var.get(), "upscale": tab.stage_upscale_var.get(),
        "prompt_mode": tab.prompt_mode_var.get(), "negative_mode": tab.negative_mode_var.get(), "batch": tab.batch_size_var.get(),
        "prompt_text": tab.prompt_text.get("1.0", tk.END).strip(), "negative_text": tab.negative_text.get("1.0", tk.END).strip(),
    }


def test_review_klein_check_then_uncheck_is_an_exact_round_trip(tk_root: tk.Tk, tmp_path: Path) -> None:
    tab, _controller, _ = _review(tk_root, tmp_path)
    try:
        _ordinary_review(tab)
        before = _review_state(tab)
        tab.klein_edit_var.set(True)
        assert (tab.stage_img2img_var.get(), tab.stage_adetailer_var.get(), tab.stage_upscale_var.get()) == (True, False, False)
        assert (tab.prompt_mode_var.get(), tab.negative_mode_var.get(), tab.batch_size_var.get()) == ("replace", "replace", 1)
        tab.prompt_text.delete("1.0", tk.END)
        tab.prompt_text.insert("1.0", "change only the jacket to red leather")  # the Klein session types its own prompt
        tab.klein_edit_var.set(False)
        assert _review_state(tab) == before  # stages, modes, batch size AND the visible edit boxes are back
        assert tab._klein_snapshot is None  # transient state cleared
    finally:
        tab.destroy()


def test_review_klein_repeated_checked_callbacks_keep_the_original_snapshot(tk_root: tk.Tk, tmp_path: Path) -> None:
    tab, _controller, _ = _review(tk_root, tmp_path)
    try:
        _ordinary_review(tab)
        before = _review_state(tab)
        tab.klein_edit_var.set(True)
        for _ in range(3):
            tab._on_edit_toggled(
                tab.klein_edit_var
            )  # still checked: forced values are now in effect, snapshot must not change
        tab.klein_edit_var.set(True)
        tab.klein_edit_var.set(False)
        assert _review_state(tab) == before
    finally:
        tab.destroy()


def test_review_second_klein_session_snapshots_the_values_current_at_that_time(tk_root: tk.Tk, tmp_path: Path) -> None:
    tab, _controller, _ = _review(tk_root, tmp_path)
    try:
        _ordinary_review(tab)
        tab.klein_edit_var.set(True)
        tab.klein_edit_var.set(False)
        tab.stage_img2img_var.set(True)
        tab.stage_upscale_var.set(False)
        tab.batch_size_var.set(9)
        tab.negative_mode_var.set("replace")
        second_before = _review_state(tab)
        tab.klein_edit_var.set(True)
        tab.klein_edit_var.set(False)
        assert _review_state(tab) == second_before
        assert second_before["batch"] == 9 and second_before["upscale"] is False
    finally:
        tab.destroy()


def test_review_prompt_edit_contents_stay_coherent_across_modes_after_a_round_trip(tk_root: tk.Tk, tmp_path: Path) -> None:
    tab, _controller, _ = _review(tk_root, tmp_path)
    try:
        tab.prompt_mode_var.set("append")
        tab.prompt_text.delete("1.0", tk.END)
        tab.prompt_text.insert("1.0", "append text")
        tab.prompt_mode_var.set("replace")
        tab.prompt_text.delete("1.0", tk.END)
        tab.prompt_text.insert("1.0", "ordinary replace text")
        tab.prompt_mode_var.set("append")
        tab.klein_edit_var.set(True)  # Klein forces replace and the user types the edit instruction there
        tab.prompt_text.delete("1.0", tk.END)
        tab.prompt_text.insert("1.0", "klein instruction")
        tab.klein_edit_var.set(False)
        assert tab.prompt_mode_var.get() == "append" and tab.prompt_text.get("1.0", tk.END).strip() == "append text"
        tab.prompt_mode_var.set("replace")  # the ordinary replace-mode work was not overwritten by the Klein session
        assert tab.prompt_text.get("1.0", tk.END).strip() == "ordinary replace text"
    finally:
        tab.destroy()


def test_review_submit_after_unchecking_uses_the_restored_ordinary_settings(tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tkinter import messagebox

    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **k: None)
    tab, controller, images = _review(tk_root, tmp_path)
    try:
        _ordinary_review(tab)
        tab.klein_edit_var.set(True)
        tab.klein_edit_var.set(False)
        tab._start_rework()
        (call,) = controller.calls
        assert call["stages"] == ["adetailer", "upscale"]
        assert (call["prompt_mode"], call["negative_prompt_mode"], call["batch_size"]) == ("modify", "append", 4)
        assert call["prompt_delta"] == "modified ordinary prompt" and call["negative_prompt_delta"] == "ordinary negative delta"
        assert call["source_metadata_by_image"] is None  # no Klein marker once the checkbox is off
        assert call["image_paths"] == [str(images[0])]
    finally:
        tab.destroy()


def _klein_on_comfy(tab: ReviewTabFrame) -> Any:
    tab.klein_edit_var.set(True)
    choice = tab.klein_engine
    choice.engine_var.set("ComfyUI")
    choice._engine_chosen()
    tab.update()
    return choice


def test_review_klein_edit_with_comfyui_and_a_second_picture(tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tkinter import messagebox

    install_klein_files(monkeypatch, tmp_path / "comfy")
    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **k: None)
    tab, controller, images = _review(tk_root, tmp_path, count=2)
    try:
        assert tab._session.decide(item_key(images[1]), "retain")  # one image stays marked for the edit
        assert not tab.klein_engine.grid_info(), "nothing is shown before Klein is checked"
        choice = _klein_on_comfy(tab)
        assert list(choice.engine_box["values"]) == ["Forge", "ComfyUI"]
        assert choice.second_box.grid_info() and not choice.reason_var.get()
        tab._selected_image_path = images[0]
        choice.list_pictures()
        assert list(choice.second_box["values"]) == ["None", FROM_FILE, "r1.png"]
        choice.second_var.set("r1.png")
        choice._second_chosen()
        tab.prompt_text.insert("1.0", "give the coat the pattern of the second picture")
        tab._start_rework()
        (call,) = controller.calls
        assert call["image_paths"] == [str(images[0])]
        assert call["source_metadata_by_image"][str(images[0])][KLEIN_EDIT_METADATA_KEY] == {
            "engine": "comfyui", "second_reference": str(images[1]),
        }
    finally:
        tab.destroy()


def test_review_klein_second_picture_from_a_file_goes_with_forge(tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_klein_files(monkeypatch, tmp_path / "comfy")
    found = tmp_path / "from_file.png"
    answers = [str(found), ""]
    monkeypatch.setattr(review_klein_engine_v2.filedialog, "askopenfilename", lambda **_k: answers.pop(0))
    tab, _controller, _images = _review(tk_root, tmp_path)
    try:
        choice = _klein_on_comfy(tab)
        for _ in range(2):  # the second time the dialog is closed without a file: the first choice stays
            choice.second_var.set(FROM_FILE)
            choice._second_chosen()
            assert (choice.second, choice.second_var.get()) == (found, "from_file.png")
        choice.engine_var.set("Forge")
        choice._engine_chosen()
        assert choice.request() is True and not choice.second_box.grid_info()
        _klein_on_comfy(tab)
        tab.klein_edit_var.set(False)
        assert choice.request() is True and not choice.grid_info()
    finally:
        tab.destroy()


def test_review_klein_edit_says_why_comfyui_cannot_be_chosen(tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = install_klein_files(monkeypatch, tmp_path / "comfy")
    files["vae"].unlink()
    tab, _controller, _images = _review(tk_root, tmp_path)
    try:
        tab.klein_edit_var.set(True)
        choice = tab.klein_engine
        assert str(choice.engine_box["state"]) == "disabled" and choice.engine_var.get() == "Forge"
        assert choice.reason_var.get().startswith("ComfyUI cannot be chosen: ComfyUI does not have these Klein files: VAE")
    finally:
        tab.destroy()
