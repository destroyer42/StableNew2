"""A txt2img picture queued with seed -1 embeds the seed Forge really used, one per picture of a batch."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.api.client import SDWebUIClient
from src.pipeline.executor import Pipeline
from src.utils import StructuredLogger
from src.utils.image_metadata import decode_payload

_HEALTHY = {
    "schema": "stablenew.runtime-admission.v1",
    "status": "healthy",
    "reasons": [],
    "cause_codes": [],
}


@patch("src.pipeline.executor.save_image_from_base64")
@patch.object(Pipeline, "_generate_images")
@patch.object(Pipeline, "_ensure_webui_true_ready")
@patch.object(Pipeline, "_ensure_runtime_admissible", return_value=_HEALTHY)
@patch.object(Pipeline, "_apply_webui_defaults_once")
def test_each_txt2img_picture_embeds_its_resolved_seed(
    _defaults, _runtime, _ready, mock_generate, mock_save, tmp_path: Path
) -> None:
    mock_generate.return_value = {
        "images": ["first", "second"],
        "info": json.dumps(
            {"seed": 111, "subseed": 222, "all_seeds": [111, 112], "all_subseeds": [222, 223]}
        ),
    }
    embedded: list[dict[str, str]] = []

    def save(_image, image_path, metadata_builder=None):
        embedded.append(metadata_builder(Image.new("RGB", (8, 8))))
        return image_path

    mock_save.side_effect = save
    pipeline = Pipeline(SDWebUIClient(base_url="http://127.0.0.1:7860"), StructuredLogger())
    pipeline.client.get_current_model = lambda: "mock-model"
    pipeline.client.get_current_vae = lambda: "Automatic"

    pipeline.run_txt2img_stage(
        prompt="test prompt",
        negative_prompt="",
        config={"txt2img": {"steps": 20, "width": 512, "height": 512, "batch_size": 2, "seed": -1}},
        output_dir=tmp_path / "txt2img",
        image_name="picture",
    )

    payloads = [decode_payload(kv).payload for kv in embedded]
    assert [p["seeds"]["final_seed"] for p in payloads] == [111, 112]
    assert [p["seeds"]["final_subseed"] for p in payloads] == [222, 223]
    assert [p["stage_manifest"]["seeds"]["final_seed"] for p in payloads] == [111, 112]
    assert payloads[0]["seeds"]["original_seed"] == -1
