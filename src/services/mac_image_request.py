"""One PromptPack SDXL txt2img picture as an exact Mac request (MAC-PROMPTPACK-IMAGE, package 1).

Pure: no transport, setting, queue or History access. It turns one frozen job into the bytes that would be sent, or refuses with a plain reason, and
it checks what a Mac answers. See ``docs/work_packages/MAC-PROMPTPACK-IMAGE_plan.md``.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import UUID

from PIL import Image

from src.image_backends.comfy_image_graphs import SAVE_NODE_ID, SdxlGraphSlots, _sdxl_t2i
from src.image_backends.comfy_sdxl_mapping import ComfySdxlMappingError
from src.image_backends.comfy_sdxl_profile import (
    FamilyLookup,
    SdxlComfyError,
    resolve_sdxl_comfy_plan,
    validate_sdxl_comfy_njr,
)
from src.image_backends.comfy_sdxl_prompts import PROMPT_STEPS_KEY, resolve_sdxl_prompts
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID, resolve_image_backend_id
from src.pipeline.global_prompt_policy import has_frozen_global_prompt_policy
from src.pipeline.njr_core_v26 import NormalizedJobRecord, SourceKind
from src.queue.serial_attempt import (
    IMAGE_TARGET,
    AttemptAcknowledgement,
    AttemptConflict,
    AttemptIdentity,
    AttemptReceipt,
    ReceiptOutcome,
)
from src.utils.njr_identity import snapshot_fingerprint
from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot
from src.video.serial_result_contract import canonical_bytes, sha256

#: Its own target, so the video pilot's service can never authorize a picture, nor the reverse.
TARGET = IMAGE_TARGET
#: Every node class the frozen graph uses for an admitted job. A Mac helper must pin exactly these.
NODE_CLASSES = frozenset(
    {
        "CheckpointLoaderSimple",
        "CLIPSetLastLayer",
        "CLIPTextEncode",
        "EmptyLatentImage",
        "KSampler",
        "SaveImage",
        "VAEDecode",
    }
)
MAX_PICTURE_BYTES = 32 * 1024 * 1024
MAX_ANSWER_BYTES = 16 * 1024

_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,180}\.safetensors")
_SHA256 = re.compile(r"[0-9a-f]{64}")
# Syntax that means something in a PromptPack or on Forge but would reach the Mac as plain words.
_REFUSED_SYNTAX = (
    (re.compile(r"<[^<>\n]*>"), "a <...> tag (LoRA, embedding or other)"),
    (re.compile(r"\bembedding\s*:", re.IGNORECASE), "an embedding"),
    (re.compile(r"__[^\s_](?:[^\n]*?[^\s_])?__"), "a __wildcard__"),
    (re.compile(r"(?<!\\)[{}]"), "a {choice}"),
    (re.compile(r"(?<!\\)[\[\]]"), "square brackets"),
)


class MacImageRefusal(AttemptConflict):
    """This job or answer is not accepted. The text is for the owner; it quotes no prompt."""


@dataclass(frozen=True, slots=True)
class MacCheckpoint:
    """The one approved model: the owner's pin, never a value learned from the Mac."""

    file: str
    sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.file, str) or not _FILE.fullmatch(self.file):
            raise MacImageRefusal("The approved checkpoint needs a plain .safetensors file name")
        if not isinstance(self.sha256, str) or not _SHA256.fullmatch(self.sha256):
            raise MacImageRefusal("The approved checkpoint needs its full SHA-256")

    def verify(self, observed_file: object, observed_sha256: object) -> None:
        """For the read just before dispatch and again for the receipt. A name alone never passes."""
        if observed_file != self.file or observed_sha256 != self.sha256:
            raise MacImageRefusal("The Mac does not hold the approved checkpoint")


@dataclass(frozen=True, slots=True)
class MacImageRequest:
    """Everything a dispatch or a recovery needs, rebuilt from the stored job, never from memory."""

    identity: AttemptIdentity
    checkpoint: MacCheckpoint
    graph: bytes
    prompt_id: str
    output_prefix: str
    width: int
    height: int
    #: The job's own resolved settings, under the names this PC's records use.
    settings: Mapping[str, Any] = field(hash=False)


@dataclass(frozen=True, slots=True)
class MacPicture:
    """The one output a succeeded receipt names."""

    acknowledgement: AttemptAcknowledgement
    name: str
    sha256: str


def _prompt_id(identity: AttemptIdentity) -> str:
    """Known before the send, so a lost answer can be looked up instead of sent again."""
    return str(UUID(hex=sha256(canonical_bytes(asdict(identity)))[:32]))


def _refuse_syntax(text: str, what: str) -> None:
    for pattern, name in _REFUSED_SYNTAX:
        if pattern.search(text):
            raise MacImageRefusal(f"The {what} has {name}, which the Mac route does not carry")


def _admit(record: NormalizedJobRecord) -> None:
    """Shape of the job. The settings themselves are checked by the ComfyUI SDXL leg's own rules."""
    if record.source.kind is not SourceKind.PROMPT_PACK or not record.source.id:
        raise MacImageRefusal("Only a PromptPack job can go to the Mac")
    if resolve_image_backend_id(record.backend_options) != COMFY_IMAGE_BACKEND_ID:
        raise MacImageRefusal("The Mac route needs a job made for the ComfyUI image backend")
    stages = [stage.stage_type for stage in record.stage_chain if stage.enabled]
    if stages != ["txt2img"] or record.start_stage not in (None, "", "txt2img"):
        raise MacImageRefusal("The Mac route runs txt2img only, with no further stage")
    if record.input_image_paths:
        raise MacImageRefusal("The Mac route takes no input picture")
    if record.images_per_prompt != 1 or record.loop_count != 1:
        raise MacImageRefusal("The Mac route makes exactly one picture per job")
    if type(record.seed) is not int or record.seed < 0:
        raise MacImageRefusal("The Mac route needs a seed fixed in the job, not a random one")
    if record.lora_tags or record.positive_embeddings or record.negative_embeddings:
        raise MacImageRefusal("The Mac route carries no LoRA and no embedding")


def _slots(
    record: NormalizedJobRecord,
    checkpoint: MacCheckpoint,
    attempt_id: str,
    family_lookup: FamilyLookup | None,
) -> tuple[SdxlGraphSlots, dict[str, Any]]:
    """The values the Windows ComfyUI leg would use for this job, by that leg's own functions."""
    _refuse_syntax(record.positive_prompt, "prompt")
    _refuse_syntax(record.negative_prompt, "negative prompt")
    metadata = record.extra_metadata
    if metadata.get(PROMPT_STEPS_KEY) is not None and not has_frozen_global_prompt_policy(
        record.config
    ):
        # The Windows leg would read today's global terms here, so the job does not fix its own text.
        raise MacImageRefusal("The job does not fix its global prompt terms")
    validate_sdxl_comfy_njr(record, family_lookup=family_lookup)
    prompts = resolve_sdxl_prompts(
        record.positive_prompt, record.negative_prompt, config=record.config, metadata=metadata
    )
    # The step above can add global terms, so the final text is checked as well.
    _refuse_syntax(prompts.positive, "prompt")
    _refuse_syntax(prompts.negative, "negative prompt")
    plan = resolve_sdxl_comfy_plan(
        model_name=record.base_model,
        stage_config=next(s for s in record.stage_chain if s.enabled).to_dict(),
        execution_config=record.config,
        prompt=prompts.positive,
        negative_prompt=prompts.negative,
        sampler=record.sampler_name or None,
        scheduler=record.scheduler or None,
        steps=record.steps or None,
        cfg_scale=record.cfg_scale or None,
        width=record.width or None,
        height=record.height or None,
        seed=record.seed,
        images=record.images_per_prompt,
        vae=record.vae,
        family_lookup=family_lookup,
        stage_chain=("txt2img",),
    )
    if plan.vae:
        raise MacImageRefusal("The Mac route uses the checkpoint's own VAE only")
    if plan.variation is not None:
        raise MacImageRefusal("The Mac route carries no seed variation")
    if plan.loras or plan.embeddings:
        raise MacImageRefusal("The Mac route carries no LoRA and no embedding")
    namespace = sha256(canonical_bytes([record.job_id, attempt_id]))
    slots = SdxlGraphSlots(
        checkpoint=checkpoint.file,
        positive=plan.positive,
        negative=plan.negative,
        seed=plan.seed,
        steps=plan.steps,
        cfg=plan.cfg_scale,
        sampler=plan.sampling.sampler,
        scheduler=plan.sampling.scheduler,
        width=plan.width,
        height=plan.height,
        clip_skip=plan.clip_skip,
        loras=(),
        vae="",
        filename_prefix=f"stablenew/sdxl_{namespace}",
    )
    return slots, {
        "model": plan.checkpoint,
        "steps": plan.steps,
        "width": plan.width,
        "height": plan.height,
        "sampler_name": plan.sampler_label,
        "scheduler": plan.scheduler_label,
        "cfg_scale": plan.cfg_scale,
        "clip_skip": plan.clip_skip,
        "seed": plan.seed,
        "vae": plan.vae,
    }


def compile_mac_image(
    snapshot: Mapping[str, Any],
    *,
    job_id: str,
    attempt_id: str,
    checkpoint: MacCheckpoint,
    selected_sha256: str,
    enabled: bool = False,
    family_lookup: FamilyLookup | None = None,
) -> MacImageRequest:
    """The exact request for one stored job, or a refusal. Same job and attempt, same bytes.

    ``selected_sha256`` is the hash of the file the job's model name means on this PC: a job made for
    another model is refused even when the names agree.
    """
    if enabled is not True:
        raise MacImageRefusal("The Mac picture route is switched off")
    if type(checkpoint) is not MacCheckpoint:
        raise MacImageRefusal("The Mac picture route has no approved checkpoint")
    if selected_sha256 != checkpoint.sha256:
        raise MacImageRefusal("The job's model is not the checkpoint approved for the Mac")
    try:
        record = normalized_job_from_snapshot(snapshot)
        if record is None or snapshot["job_id"] != job_id or record.job_id != job_id:
            raise MacImageRefusal("The stored job does not match the requested one")
        _admit(record)
        slots, settings = _slots(record, checkpoint, attempt_id, family_lookup)
    except MacImageRefusal:
        raise
    except (SdxlComfyError, ComfySdxlMappingError) as exc:
        raise MacImageRefusal("The ComfyUI SDXL graph cannot carry this job's settings") from exc
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise MacImageRefusal("The stored job is incomplete or malformed") from exc
    graph = _sdxl_t2i(slots)
    if {node["class_type"] for node in graph.values()} != NODE_CLASSES:
        raise MacImageRefusal("The graph uses a node that is not approved for the Mac")
    body = canonical_bytes(graph)
    identity = AttemptIdentity(
        job_id,
        attempt_id,
        TARGET,
        snapshot_fingerprint(snapshot),
        # There is no input picture; the checkpoint is the prepared input this attempt is bound to.
        sha256(canonical_bytes(asdict(checkpoint))),
        sha256(body),
    )
    return MacImageRequest(
        identity,
        checkpoint,
        body,
        _prompt_id(identity),
        slots.filename_prefix,
        slots.width,
        slots.height,
        settings,
    )


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field")
    return result


def _answer(raw: bytes, fields: set[str], request: MacImageRequest) -> dict[str, Any]:
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_ANSWER_BYTES:
        raise MacImageRefusal("The Mac's answer is empty or too large")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    except (ValueError, RecursionError):
        raise MacImageRefusal("The Mac's answer cannot be read") from None
    if (
        type(data) is not dict
        or set(data) != fields
        or data["prompt_id"] != request.prompt_id
        or data["request_sha256"] != request.identity.request_sha256
    ):
        raise MacImageRefusal("The Mac's answer belongs to another request")
    return data


def read_acknowledgement(request: MacImageRequest, raw: bytes) -> AttemptAcknowledgement:
    """Accept what ComfyUI holds under the known prompt id: the send's answer, or a later lookup."""
    _answer(raw, {"prompt_id", "request_sha256"}, request)
    return AttemptAcknowledgement(request.identity, request.prompt_id)


def read_receipt(
    request: MacImageRequest, raw: bytes
) -> tuple[AttemptReceipt, MacPicture | None] | None:
    """The terminal receipt, with its one picture on success. ``None`` while it is still running."""
    data = _answer(
        raw, {"prompt_id", "request_sha256", "checkpoint", "status", "pictures"}, request
    )
    ack = AttemptAcknowledgement(request.identity, request.prompt_id)
    digest = sha256(canonical_bytes(data))
    status, found, pictures = data["status"], data["checkpoint"], data["pictures"]
    if status in ("pending", "failed") and found is None and pictures is None:
        return (
            None
            if status == "pending"
            else (
                AttemptReceipt(ack, ReceiptOutcome.FAILED, digest),
                None,
            )
        )
    if status != "succeeded" or type(found) is not dict or type(pictures) is not list:
        raise MacImageRefusal("The Mac's answer has an unknown outcome")
    if set(found) != {"file", "sha256"}:
        raise MacImageRefusal("The Mac's answer does not prove its checkpoint")
    request.checkpoint.verify(found["file"], found["sha256"])
    if len(pictures) != 1 or type(pictures[0]) is not dict:
        raise MacImageRefusal("The Mac must return exactly one picture")
    # The prefix is this attempt's own, so any number but 1 means it was rendered more than once.
    name = f"{request.output_prefix}_00001_.png"
    picture = dict(pictures[0])
    picture_sha256 = picture.pop("sha256", None)
    if (
        picture != {"node_id": SAVE_NODE_ID, "type": "output", "name": name}
        or not isinstance(picture_sha256, str)
        or not _SHA256.fullmatch(picture_sha256)
    ):
        raise MacImageRefusal("The Mac returned a picture this request did not ask for")
    receipt = AttemptReceipt(ack, ReceiptOutcome.SUCCEEDED, digest)
    return receipt, MacPicture(ack, name, picture_sha256)


def verify_picture(request: MacImageRequest, picture: MacPicture, body: bytes) -> None:
    """Hash, format and size before the full decode. Writes nothing."""
    if (
        picture.acknowledgement.identity != request.identity
        or type(body) is not bytes
        or not 0 < len(body) <= MAX_PICTURE_BYTES
        or sha256(body) != picture.sha256
    ):
        raise MacImageRefusal("The picture is not the one the Mac's receipt names")
    try:
        with Image.open(io.BytesIO(body), formats=("PNG",)) as image:
            if (
                image.size != (request.width, request.height)
                or getattr(image, "n_frames", 1) != 1
                or image.mode != "RGB"
            ):
                raise MacImageRefusal("The picture has another size or format than the job")
            image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise MacImageRefusal("The picture is damaged") from None
