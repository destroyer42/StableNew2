"""IDEOGRAM46-LORA-SLOT: a pack's LoRA from the job builder through the queue checks into a frozen 4.6 job, and back by replay."""

from __future__ import annotations

import pytest

from src.gui_v2.adaptation_notice import compact_adaptation_notice
from src.image_backends.comfy_ideogram46_profile import LATEST_IDEOGRAM46_PROFILE as LATEST
from src.pipeline.image_admission import require_image_admission
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from tests.integration.test_ideogram4_lora_full_path import (  # noqa: F401 - _made_up_files is a fixture
    PLAIN,
    _made_up_files,
)
from tests.pipeline.test_zimage_compile_policy import _pack

pytestmark = pytest.mark.usefixtures("isolated_cwd")


def test_a_pack_keeps_ideogram_loras_leaves_others_out_and_replays(tmp_path, monkeypatch) -> None:
    builder, entry, *_ = _pack(
        tmp_path,
        monkeypatch,
        text=PLAIN,
        loras=[["i46-style", 0.5], ["i4-style", 0.7], ["flux-style", 1.0]],
    )
    config = builder._config_manager._config
    config["txt2img"].update(model=LATEST.model_name, steps=LATEST.steps, width=1024, height=1024)
    config["backend_options"] = {
        "image": {"backend_id": "comfyui", "model_profile": LATEST.reference()}
    }
    [record] = builder.build_jobs([entry])
    replayed = compile_replay_intent(ReplayIntent(record), id_fn=lambda: "replay-1")
    for job in (record, replayed):
        assert [(t.name, t.weight) for t in job.lora_tags] == [
            ("i46-style", 0.5),
            ("i4-style", 0.7),
        ]
        assert job.backend_options["image"]["model_profile"] == LATEST.reference()
        require_image_admission(job)
    notice = compact_adaptation_notice(record.provenance.metadata["prompt_adaptation"])
    assert "left out: made for another model" in notice
