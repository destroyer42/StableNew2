"""Test multi-slot TXT loading into the prompt workspace."""

from pathlib import Path

from src.gui.prompt_workspace_state import PromptWorkspaceState
from src.utils.prompt_txt_parser import parse_multi_slot_txt

# Made-up sample: tests never read a user's own prompt packs.
SAMPLE = """<embedding:sample_positive>
a paper lantern on a wooden pier at dusk
<lora:sample_detail:0.65>
neg: <embedding:sample_negative>
neg: blurry, low contrast

a red bicycle leaning on a stone wall
neg: overexposed
"""


def test_load_multi_slot_txt(tmp_path: Path):
    """Each blank-line separated block fills one workspace slot."""
    path = tmp_path / "sample_pack.txt"
    path.write_text(SAMPLE, encoding="utf-8")
    all_components = parse_multi_slot_txt(path.read_text(encoding="utf-8"))
    assert len(all_components) == 2

    workspace = PromptWorkspaceState()
    workspace.new_pack("Test", slot_count=1)
    workspace.add_slot()
    for index, components in enumerate(all_components):
        slot = workspace.get_slot(index)
        slot.text = components.positive_text
        slot.negative = components.negative_text
        slot.positive_embeddings = components.positive_embeddings
        slot.negative_embeddings = components.negative_embeddings
        slot.loras = components.loras

    first = workspace.get_slot(0)
    assert first.text == "a paper lantern on a wooden pier at dusk"
    assert first.negative == "blurry, low contrast"
    assert [name for name, _ in first.positive_embeddings] == ["sample_positive"]
    assert [name for name, _ in first.negative_embeddings] == ["sample_negative"]
    assert first.loras == [("sample_detail", 0.65)]

    last = workspace.get_slot(1)
    assert last.text == "a red bicycle leaning on a stone wall"
    assert last.negative == "overexposed"
    assert last.loras == []
