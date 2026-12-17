"""VIDEO-0482-DRIVE-TIMING: driving-frame timing of the Animate-2 versions on ComfyUI v0.48.2."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import pytest

from src.video.driving_frame_consumption import driving_frame_consumption
from src.video.workflow_catalog_comfy_048 import COMFY_048_REVISION
from src.video.workflow_registry import build_default_workflow_registry

REGISTRY = build_default_workflow_registry()
DRIVE = "wan_animate2_drive_i2v_v1"
CONTINUE = "wan_animate2_drive_continue_i2v_v1"


@pytest.mark.parametrize(
    ("workflow_id", "version", "continued"),
    [
        (DRIVE, "1.6.0", False),
        (DRIVE, "1.7.0", False),
        (CONTINUE, "1.2.0", True),
        (CONTINUE, "1.3.0", True),
    ],
)
def test_the_v048_driven_and_continuation_versions_are_verified(
    workflow_id: str, version: str, continued: bool
) -> None:
    verdict = driving_frame_consumption(REGISTRY.get(workflow_id, version, allow_experimental=True))

    assert verdict.verified, verdict.reason
    assert verdict.runtime_revision == COMFY_048_REVISION
    assert ("carried frame" in verdict.rule) is continued


def test_the_v048_canny_copy_is_verified() -> None:
    """VIDEO-0482-CANNY-TIMING: its ``Canny`` and Fun Control nodes match v0.38.0 (hashes below)."""
    spec = REGISTRY.get("wan22_fun_control_5b_canny_i2v_v1", "1.2.0", allow_experimental=True)
    verdict = driving_frame_consumption(spec)

    assert verdict.verified and verdict.runtime_revision == COMFY_048_REVISION


#: SHA-256 of the v0.48.2 source that carries the driving frames, as read for the verification.
#: The three Canny-path entries are also the v0.38.0 hashes (VIDEO-0482-CANNY-TIMING: read identical).
V048_SOURCE_SHA256 = {
    "comfy_extras/nodes_canny.py": {
        "Canny": "ceca5c4867a23884bdfe1b9d253324e321be82d8b0b6ed6e19f7d7c11e004063",
    },
    "comfy/utils.py": {
        "common_upscale": "48e93bc6f26647067f165213e74b839da7944d0e1e945ccac45acbfcc412e04c",
    },
    "comfy_extras/nodes_wan.py": {
        "Wan22FunControlToVideo": "731b848f15c13ddc662f19230acb55d195f934bad7d9ae516a288e0ed8f8d899",
        "WanAnimate2ToVideo": "7e1f497983ab63a68e5ef5439b3ef4e9295f79f78530c9dc5de16a8238475f05",
    },
    "comfy_extras/nodes_post_processing.py": {
        "ResizeImageMaskNode": "0f6b000be5f521addefd0eb2b0bbb2852c3b11627ebd8a8279ebc3d31b2017c8",
        "scale_dimensions": "f542623adf9a04742d191c263f8f9629bd5d07812a323fe879211537e52c9eec",
    },
    "comfy_extras/nodes_video.py": {
        "LoadVideo": "dcdd252792ade2a106c11826bbe7344011f0bc08506b80d634043a4dc156e076",
        "GetVideoComponents": "b57dbf1120105885d17361f07ec96c078aac9ae9a84beb63319885df679e4f81",
    },
    "comfy_api/latest/_input_impl/video_types.py": {
        "VideoFromFile.get_components": "55ffcee1f749191685c233cbc2157abcba53431aaf904332d13043639304f1de",
        "VideoFromFile.get_components_internal": "f197a4df53f1406576638fb1b1a32b14359953fc4a7690cca9d757e3e63ff914",
        "VideoFromFile._decode_frames": "009ba7cfcdbb4f4b9dee1d728ce89dd680d226550aeb084cd150b71f4d9d7cee",
        "HostFrames": "ed0a6908673bc094d196d254a5bf156fcf5dc19ecdae76de264b2ed735b8a529",
        "FrameChunks": "6e5cea6361597ef15741f2d3391553eaf3d92d317e9a19a2b700393510b6b989",
        "frames_to_tensor": "216bae12bdc3799c6c8047e490b77b44c33b308b4bb9d10e91832c1e9446fc95",
    },
}


def _installed_v048_source() -> Path | None:
    for root in (
        Path.home() / "AppData/Local/StableNew/ManagedComfy/v0.48.2-py313/source",
        Path.home() / "qual/video-01/kept/v0.48.2-py313/source",
    ):
        if (root / "comfy_extras").is_dir():
            return root
    return None


def _source_of(text: str, dotted: str) -> str:
    body = ast.parse(text).body
    for name in dotted.split("."):
        node = next(item for item in body if getattr(item, "name", "") == name)
        body = getattr(node, "body", [])
    return ast.get_source_segment(text, node) or ""


def test_v048_source_is_the_source_that_was_read_when_it_is_installed() -> None:
    root = _installed_v048_source()
    if root is None:
        pytest.skip("the ComfyUI v0.48.2 source is not installed on this host")
    for relative, names in V048_SOURCE_SHA256.items():
        text = (root / relative).read_text(encoding="utf-8")
        for name, expected in names.items():
            actual = hashlib.sha256(_source_of(text, name).encode("utf-8")).hexdigest()
            assert actual == expected, f"{relative}: {name}"
