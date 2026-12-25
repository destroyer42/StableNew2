"""The one order for lists of names (src/utils/picker_order.py), and that sorting a list never moves a default."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.gui import prompt_ai_targets
from src.gui.dropdown_loader_v2 import DropdownLoader
from src.utils.picker_order import in_picker_order, picker_key

STATIC = (
    Path(__file__).resolve().parents[2]
    / "services"
    / "review_gateway"
    / "review_gateway"
    / "static"
)


def test_case_is_ignored_and_digits_count_as_numbers() -> None:
    names = ["zeta", "model v10", "Beta", "model v2", "alpha", "Model v1"]
    assert in_picker_order(names) == [
        "alpha",
        "Beta",
        "Model v1",
        "model v2",
        "model v10",
        "zeta",
    ]


def test_names_that_start_with_a_digit_sort_beside_words() -> None:
    assert in_picker_order(["b", "4x-Ultra", "a", "10x", "2x"]) == [
        "2x",
        "4x-Ultra",
        "10x",
        "a",
        "b",
    ]


def test_a_mark_after_the_name_does_not_count() -> None:
    names = ["klein b", "klein (unqualified)", "klein a (unverified)", "Klein c"]
    assert in_picker_order(names) == [
        "klein (unqualified)",
        "klein a (unverified)",
        "klein b",
        "Klein c",
    ]
    assert picker_key("x (fp8)") != picker_key("x")  # only the app's own marks are left out


def test_entries_that_are_not_names_stay_on_top_in_their_order() -> None:
    names = ["zeta", "None", "alpha", "Automatic", "As it was"]
    assert in_picker_order(names, top=("As it was",)) == [
        "None",
        "Automatic",
        "As it was",
        "alpha",
        "zeta",
    ]


def test_entries_are_sorted_by_the_text_shown_and_not_by_their_id() -> None:
    entries = [{"id": "a", "label": "Zeta"}, {"id": "z", "label": "alpha"}]
    assert [one["id"] for one in in_picker_order(entries, key=lambda one: one["label"])] == [
        "z",
        "a",
    ]


class _Combo(dict):
    pass


class _Var:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value


@pytest.mark.parametrize("resource", ["models", "samplers", "schedulers", "upscalers"])
def test_a_refreshed_box_is_sorted_and_still_falls_back_to_the_backends_first(
    resource: str,
) -> None:
    combo, var = _Combo(), _Var("gone")
    owner = SimpleNamespace(box=combo)

    DropdownLoader()._apply_combo(
        owner, "box", var, ["Zeta", "alpha", "Beta"], resource_key=resource
    )

    assert combo["values"] == ("alpha", "Beta", "Zeta")
    assert var.get() == "Zeta"


def test_a_long_target_list_is_cut_as_before_and_then_shown_in_the_boxs_order(monkeypatch) -> None:
    held = {"zeta": "zeta", "Beta": "Beta", "alpha": "alpha"}
    policy = SimpleNamespace(
        explicit_capabilities=True,
        stages=("txt2img",),
        evidence="registry_evidence",
        policy_id="sdxl",
        display_name="SDXL",
    )
    panel = SimpleNamespace(
        _model_name_map=held,
        _model_combo={"values": tuple(in_picker_order(held))},
        _normalize_model_name=lambda name: held.get(name, name),
        project_checkpoint_candidates=lambda names: [
            SimpleNamespace(policy=policy, blocking="", model_name=name) for name in names
        ],
    )
    monkeypatch.setattr(prompt_ai_targets, "_MAX_TARGETS", 2)

    found = prompt_ai_targets.prompt_ai_targets(panel, "nsfw")

    assert [name for name, _label in found] == ["Beta", "zeta"]  # not alpha: it was past the cut


def test_the_phones_own_sort_gives_the_same_order(tmp_path: Path) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    names = ["zeta", "model v10", "Beta", "model v2", "alpha", "4x-Ultra"]
    script = tmp_path / "order.mjs"
    script.write_text(
        f'import {{ byLabel }} from "{(STATIC / "core" / "pickerorder.js").as_uri()}";\n'
        f"const names = {names!r};\n"
        'console.log(byLabel(names.map((label) => ({ label }))).map((one) => one.label).join("|"));\n',
        encoding="utf-8",
    )

    done = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=60)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().split("|") == in_picker_order(names)
