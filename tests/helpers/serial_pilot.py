"""Fresh, explicitly targeted test records. No production admission path accepts this policy."""

from base64 import b64decode
from dataclasses import replace

from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.queue.job_model import Job
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from tests.video.test_video_adapter_contract import NEGATIVE, PROMPT, WF

# Fixed 1-bit 480x832 PNG, independent of Pillow/zlib encoder versions.
PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAeAAAANAAQAAAADbLIP/AAAASElEQVR4nO3BAQ0AAADCoPdPbQ43o"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA+DcZAAAFpTHXUAAAAAElFTkSuQmCC"
)


def pilot_job(root, name, target="mac_pilot", **changes):
    source = root / "prepared.png"
    source.write_bytes(PNG)
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(), output_dir_provider=lambda: str(root)
    )
    form = {
        "workflow_id": WF,
        "workflow_version": "1.7.0",
        "prompt": PROMPT,
        "negative_prompt": NEGATIVE,
        "seed": "1219",
        "frame_count": 17,
        **changes,
    }
    frozen = builder.freeze_inputs(str(source), form)
    frozen = replace(
        frozen,
        prepared_source_path=str(source),
        prepared_source_sha256=frozen.source_sha256,
        source_preparation={**frozen.source_preparation, "prepared_image_path": str(source)},
    )
    data = builder.build_job(form, frozen).njr.to_dict()
    data["job_id"] = name
    for stage in (data["workload"]["config"]["video_workflow"], data["stages"][0]["extra"]):
        execution = stage["video_execution"]
        if target == "legacy":
            execution.pop("admission_contract")
        elif target is not None:
            execution["admission_contract"]["target_policy"] = {
                "version": 1,
                "mode": "synthetic_fixture",
                "backend_id": "comfy",
                "target_id": target,
            }
    record = NormalizedJobRecord.from_dict(data)
    return Job(job_id=name, snapshot={"normalized_job": data}, _normalized_record=record)
