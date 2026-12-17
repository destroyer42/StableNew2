"""Which driving-video frames a workflow's graph consumes, verified against its pinned runtime.

Split out of ``motion_source_readiness`` (PR-VID-MOTION-210) so the verified runtime contract can be
shared by the display-only advisories and by the explicit "Prepare Motion Source" action without the
job-affecting path importing the advisory module.  Pure: it reads only the spec it is given.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# ComfyUI revisions whose ``WanAnimate2ToVideo`` was read (read-only) for PR-VID-196: with the
# pose video connected it takes ``pose_video[video_frame_offset:]`` and then ``[:length]`` -- driving
# frame ``offset + i`` conditions generated frame ``i``, one for one, with no frame-rate
# conversion -- and holds the last driving frame when the clip is shorter than ``length``.  The
# revisions are the catalog's own provenance values (v0.37.0, v0.38.0 and v0.48.2).
# VIDEO-0482-DRIVE-TIMING: v0.48.2 compared with v0.38.0.  ``WanAnimate2ToVideo``, ``LoadVideo``,
# ``GetVideoComponents`` and the graph's "scale dimensions" resize are the same source;
# ``ResizeImageMaskNode`` only gained another resize type.  The video decoder behind
# ``GetVideoComponents`` was rewritten (frames are stored as they are decoded, mirrored videos are now
# flipped) but still yields every frame from the start once, in decode order.
# VIDEO-0482-CANNY-TIMING: the Canny follow copy (wan22_fun_control_5b_canny_i2v_v1 1.2.0) compared the
# same way.  ``Canny`` (``comfy_extras/nodes_canny.py``), ``Wan22FunControlToVideo`` (its ``execute`` body in
# ``comfy_extras/nodes_wan.py``) and ``comfy.utils.common_upscale`` are byte-identical on v0.38.0 and v0.48.2:
# ``control_video[:length]`` is resized per frame (bilinear, centre crop) and encoded, frame ``i`` conditioning
# generated frame ``i``; ``LoadVideo`` and ``GetVideoComponents`` are as recorded above.
VERIFIED_POSE_FRAME_CONSUMPTION_REVISIONS = frozenset(
    {
        "73c9bad4d21e7addbe1d13bc92eee0f1431b017d",  # ComfyUI v0.37.0
        "6b747c0428c343e1417219641db93a4fb7cb69ae",  # ComfyUI v0.38.0
        "d17e3b67206f516a278a7b4b22bd312cdb0ec2ca",  # ComfyUI v0.48.2
    }
)
_NODE_WITH_POSE_INPUT = "WanAnimate2ToVideo"
# Nodes that carry the clip to ``pose_video`` in the qualified graph.  None resamples frame rate or
# changes the frame count (decoded frames in order; per-frame resize with a centre crop).
_VERIFIED_POSE_CHAIN = (
    ("ResizeImageMaskNode", "input"),
    ("GetVideoComponents", "video"),
    ("LoadVideo", "file"),
)
_CONSUMPTION_RULE = (
    "Each generated frame is conditioned on one driving frame, in order from the start of the "
    "clip, with no frame-rate conversion; a shorter clip repeats its last frame."
)


# The Canny path was read on these two only (the pose-map path below stays on v0.38.0).
_CANNY_REVISIONS = frozenset(
    {"6b747c0428c343e1417219641db93a4fb7cb69ae", "d17e3b67206f516a278a7b4b22bd312cdb0ec2ca"}
)


def _canny_consumption(template: Mapping[str, Any], revision: str) -> DrivingFrameConsumption:
    """Recognize only the pinned, frame-preserving Canny path (no seek or resampling)."""
    consumers = [
        node
        for node in template.values()
        if isinstance(node, Mapping) and node.get("class_type") == "Wan22FunControlToVideo"
    ]
    if len(consumers) != 1 or revision not in _CANNY_REVISIONS:
        return DrivingFrameConsumption(
            False, "The Canny frame consumer or runtime is not verified."
        )
    inputs = consumers[0].get("inputs", {})
    link = inputs.get("control_video")
    for node_type, port in (
        ("Canny", "image"),
        ("GetVideoComponents", "video"),
        ("LoadVideo", "file"),
    ):
        if (
            not isinstance(link, (list, tuple))
            or len(link) != 2
            or type(link[1]) is not int
            or link[1] != 0
        ):
            return DrivingFrameConsumption(False, "The Canny driving-frame path is not verified.")
        node = template.get(str(link[0]), {})
        if not isinstance(node, Mapping) or node.get("class_type") != node_type:
            return DrivingFrameConsumption(False, "The Canny driving-frame path is not verified.")
        ports = node.get("inputs", {})
        if node_type == "Canny" and (ports.get("low_threshold"), ports.get("high_threshold")) != (
            0.1,
            0.6,
        ):
            return DrivingFrameConsumption(False, "The Canny thresholds are not verified.")
        link = ports.get(port)
    if link != "{{input.pose_video}}" or "start_image" in inputs:
        return DrivingFrameConsumption(False, "The Canny driving-video binding is not verified.")
    return DrivingFrameConsumption(
        True,
        "Verified against the pinned ComfyUI node source.",
        rule="Ordered driving frames pass through Canny (0.1 / 0.6), then per-frame bilinear "
        "cover resize and centre crop to the frozen geometry. No rate conversion occurs in the graph; "
        "admission requires the exact prepared length and 24 FPS, preventing truncation or padding.",
        runtime_revision=revision,
        requires_prepared_source=True,
    )


_PINNED_V038 = "6b747c0428c343e1417219641db93a4fb7cb69ae"
# The continuation shape (``continue_motion``) was read on these two only, not on v0.37.0.
_CONTINUATION_REVISIONS = frozenset({_PINNED_V038, "d17e3b67206f516a278a7b4b22bd312cdb0ec2ca"})
_CONTINUATION_RULE = (
    "Each generated frame is conditioned on one driving frame, in order from the start of the clip, with no "
    "frame-rate conversion; a shorter clip repeats its last frame. The carried frame (continue_motion) is pinned as "
    "frame 0, which takes driving frame 0 and is dropped at the join (with video_frame_offset 0 the node does not "
    "shift the driver); the original picture is the identity reference."
)


def _continuation_shape_ok(template: Mapping[str, Any], animate_inputs: Mapping[str, Any]) -> bool:
    """ANIM-LONG (VUX-9d section 3.3): ``continue_motion`` is accepted only in the one shape that was read.

    The offset is already the literal 0.  ``continue_motion`` must load the segment's carried frame
    (``{{input.source_image}}``) and ``reference_image`` the original picture (``{{input.identity_image}}``); with the
    node's ``max(0, offset - 1)`` an offset of 0 stays 0, so driving frame ``i`` still conditions generated frame
    ``i``.  Any other source for either image, or a nonzero offset, is the seeking graph and stays refused."""

    carried = _linked(template, animate_inputs.get("continue_motion"), "LoadImage")
    identity = _linked(template, animate_inputs.get("reference_image"), "LoadImage")
    return (
        carried is not None
        and identity is not None
        and carried["inputs"].get("image") == "{{input.source_image}}"
        and identity["inputs"].get("image") == "{{input.identity_image}}"
    )


def _linked(template: Mapping[str, Any], link: Any, class_type: str, slot: int = 0) -> Any:
    """The node a ``[node_id, slot]`` link points at, only if it is a ``class_type`` read at output ``slot``."""
    if (
        not isinstance(link, (list, tuple))
        or len(link) != 2
        or type(link[1]) is not int
        or link[1] != slot
    ):
        return None
    node = template.get(str(link[0]))
    if not isinstance(node, Mapping) or node.get("class_type") != class_type:
        return None
    return node if isinstance(node.get("inputs"), Mapping) else None


def _pose_map_consumption(template: Mapping[str, Any], revision: str) -> DrivingFrameConsumption:
    """Recognize only the pinned, frame-preserving pose-map path (FUN-POSE).

    ``LoadVideo -> GetVideoComponents -> ResizeImageMaskNode -> SDPoseKeypointExtractor -> SDPoseDrawKeypoints``
    feeding ``control_video``, with the person boxes from an ``RTDETR_detect`` reading the very same resized frames.
    Read from ComfyUI v0.38.0 ``comfy_extras/nodes_sdpose.py``, ``nodes_rtdetr.py`` and
    ``nodes_post_processing.py``: the resize is per frame (batch size and order kept, no frame-rate change); the
    extractor appends one result per input frame (a frame with no usable box gets an empty person list, never a
    dropped frame); the drawing node paints one canvas per frame, so frame ``i`` of the driver conditions generated
    frame ``i``.  A node that selects, repeats or reorders frames anywhere on the path is not recognized."""
    reason = "The pose-map driving-frame path is not verified."
    consumers = [
        node
        for node in template.values()
        if isinstance(node, Mapping) and node.get("class_type") == "Wan22FunControlToVideo"
    ]
    if len(consumers) != 1 or revision != _PINNED_V038:
        return DrivingFrameConsumption(
            False, "The pose-map frame consumer or runtime is not verified."
        )
    inputs = consumers[0].get("inputs", {})
    draw = _linked(template, inputs.get("control_video"), "SDPoseDrawKeypoints")
    if draw is None or "start_image" in inputs:
        return DrivingFrameConsumption(False, reason)
    flags = draw["inputs"]
    if any(flags.get(name) is not True for name in ("draw_body", "draw_hands", "draw_face")):
        return DrivingFrameConsumption(False, "The pose map must draw body, hands and face.")
    extractor = _linked(template, flags.get("keypoints"), "SDPoseKeypointExtractor")
    if extractor is None:
        return DrivingFrameConsumption(False, reason)
    ports = extractor["inputs"]
    resize = _linked(template, ports.get("image"), "ResizeImageMaskNode")
    if resize is None:
        return DrivingFrameConsumption(False, reason)
    resize_ports = resize["inputs"]
    longer = resize_ports.get("resize_type.longer_size")
    if (
        resize_ports.get("resize_type") != "scale longer dimension"
        or type(longer) is not int
        or longer <= 0
    ):
        return DrivingFrameConsumption(
            False, "The pose-map resize is not the verified per-frame resize."
        )
    detector = _linked(template, ports.get("bboxes"), "RTDETR_detect")
    if detector is None or detector["inputs"].get("image") != ports.get("image"):
        return DrivingFrameConsumption(
            False, "The person boxes do not read the same frames as the extractor."
        )
    checkpoint_link = ports.get("model")
    checkpoint = _linked(template, checkpoint_link, "CheckpointLoaderSimple")
    if checkpoint is None or not (
        isinstance(ports.get("vae"), (list, tuple))
        and len(ports["vae"]) == 2
        and ports["vae"][0] == checkpoint_link[0]
        and ports["vae"][1] == 2
    ):
        return DrivingFrameConsumption(
            False, "The pose extractor's model identity is not verified."
        )
    link = resize_ports.get("input")
    for node_type, port in (("GetVideoComponents", "video"), ("LoadVideo", "file")):
        node = _linked(template, link, node_type)
        if node is None:
            return DrivingFrameConsumption(False, reason)
        link = node["inputs"].get(port)
    if link != "{{input.pose_video}}":
        return DrivingFrameConsumption(False, "The pose-map driving-video binding is not verified.")
    return DrivingFrameConsumption(
        True,
        "Verified against the pinned ComfyUI node source.",
        rule="Ordered driving frames are resized per frame (long edge fixed), people are detected and SDPose "
        "keypoints drawn on black, one pose image per driving frame, then per-frame bilinear cover resize and centre "
        "crop to the frozen geometry. No rate conversion occurs in the graph; admission requires the exact prepared "
        "length and 24 FPS, preventing truncation or padding.",
        runtime_revision=revision,
        requires_prepared_source=True,
    )


@dataclass(frozen=True, slots=True)
class DrivingFrameConsumption:
    verified: bool
    reason: str
    rule: str = ""
    runtime_revision: str = ""
    requires_prepared_source: bool = False


def _verified_pose_chain(template: Mapping[str, Any], node_id: str) -> bool:
    """Check ordered image/video ports through to the declared driving-file placeholder.

    Recognising class names alone cannot prove timing: GetVideoComponents output 1 is audio,
    and a LoadVideo of a literal or another binding is not the clip the frame plan describes.
    Node IDs are deliberately irrelevant; only the connected path is inspected.
    """

    node = template.get(node_id)
    if not isinstance(node, Mapping):
        return False
    inputs = node.get("inputs")
    if not isinstance(inputs, Mapping):
        return False
    link = inputs.get("pose_video")
    seen: set[str] = set()
    for expected_class, input_name in _VERIFIED_POSE_CHAIN:
        if (
            not isinstance(link, (list, tuple))
            or len(link) != 2
            or type(link[1]) is not int
            or link[1] != 0
        ):
            return False
        upstream = str(link[0])
        if upstream in seen:
            return False
        seen.add(upstream)
        upstream_node = template.get(upstream)
        if (
            not isinstance(upstream_node, Mapping)
            or upstream_node.get("class_type") != expected_class
        ):
            return False
        inputs = upstream_node.get("inputs")
        if not isinstance(inputs, Mapping):
            return False
        link = inputs.get(input_name)
    return isinstance(link, str) and link == "{{input.pose_video}}"


def driving_frame_consumption(spec: Any) -> DrivingFrameConsumption:
    """Whether this spec's driving-frame timing was verified against the pinned node source.

    Decided from the spec itself (declared graph and runtime revision), never from a name: the
    template's pose chain must be exactly the verified nodes, the pose offset must be the literal
    zero, and the runtime revision must be one that was read."""

    declared = tuple(getattr(spec, "declared_input_names", ()) or ())
    if "pose_video" not in declared:
        return DrivingFrameConsumption(False, "The workflow takes no driving video.")
    defaults = getattr(spec, "backend_defaults", None) or {}
    template = defaults.get("prompt_template")
    if not isinstance(template, Mapping):
        return DrivingFrameConsumption(False, "The workflow graph is not available to verify.")
    if any(
        isinstance(node, Mapping) and node.get("class_type") == "Wan22FunControlToVideo"
        for node in template.values()
    ):
        provenance = defaults.get("provenance") or {}
        revision = str(provenance.get("comfyui_revision") or "")
        consumers = [
            node
            for node in template.values()
            if isinstance(node, Mapping) and node.get("class_type") == "Wan22FunControlToVideo"
        ]
        control = (
            (consumers[0].get("inputs") or {}).get("control_video") if len(consumers) == 1 else None
        )
        if _linked(template, control, "SDPoseDrawKeypoints") is not None:
            return _pose_map_consumption(template, revision)
        return _canny_consumption(template, revision)
    animate_ids = [
        node_id
        for node_id, node in template.items()
        if isinstance(node, Mapping) and node.get("class_type") == _NODE_WITH_POSE_INPUT
    ]
    if len(animate_ids) != 1:
        return DrivingFrameConsumption(
            False, "The graph's driving-frame consumer is not recognised."
        )
    animate_inputs = template[animate_ids[0]].get("inputs")
    if not isinstance(animate_inputs, Mapping):
        return DrivingFrameConsumption(
            False, "The graph's driving-frame inputs are not recognised."
        )
    offset = animate_inputs.get("video_frame_offset")
    if type(offset) is not int or offset != 0:
        return DrivingFrameConsumption(False, "The graph seeks into the driving video.")
    continued = "continue_motion" in animate_inputs
    if continued and not _continuation_shape_ok(template, animate_inputs):
        return DrivingFrameConsumption(False, "The graph seeks into the driving video.")
    if not _verified_pose_chain(template, animate_ids[0]):
        return DrivingFrameConsumption(
            False, "The driving video passes through nodes whose timing was not verified."
        )
    provenance = defaults.get("provenance")
    revision = (
        str(provenance.get("comfyui_revision") or "") if isinstance(provenance, Mapping) else ""
    )
    if revision not in VERIFIED_POSE_FRAME_CONSUMPTION_REVISIONS:
        return DrivingFrameConsumption(
            False,
            "The workflow's ComfyUI revision was not verified for driving-frame consumption.",
            runtime_revision=revision,
        )
    if continued and revision not in _CONTINUATION_REVISIONS:
        return DrivingFrameConsumption(
            False,
            "The continuation graph was read on ComfyUI v0.38.0 and v0.48.2 only.",
            runtime_revision=revision,
        )
    return DrivingFrameConsumption(
        True,
        "Verified against the pinned ComfyUI node source.",
        rule=_CONTINUATION_RULE if continued else _CONSUMPTION_RULE,
        runtime_revision=revision,
    )


__all__ = [
    "VERIFIED_POSE_FRAME_CONSUMPTION_REVISIONS",
    "DrivingFrameConsumption",
    "driving_frame_consumption",
]
