"""The N1 warning for a checkpoint StableNew has no qualified profile for (``src/pipeline/policy_warnings.py``).

Before N1 the Forge backend refused such a checkpoint at dispatch (``ForgeUnqualifiedModelError``), after the job had
waited in the queue. Now it is a warning: the picker, the readiness line and the job record say *why* (what kind of
model it is and which separate files it needs) and *what makes it work* (which file is missing and the folder it goes
in, or which listed module to select in Forge). The job runs with the modules the operator selected in Forge (owner
decision N1, option a), or with the ones ``forge_module_choice`` picks when nothing matching is selected.

Pure: it formats an existing ``ModelReadiness`` verdict and reads no file, calls no endpoint and imports no Tk.
A positively identified non-checkpoint (a VAE or text encoder in the checkpoint list) is a real block, never this.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.assets.component_evidence import ROLE_TEXT_ENCODER, ROLE_VAE
from src.image_backends.model_readiness import (
    ModelReadiness,
    ReadinessStatus,
)
from src.pipeline.policy_warnings import (
    CODE_IMAGE_AUTOMATIC_CAPTION,
    CODE_IMAGE_MODE_UNQUALIFIED,
    CODE_IMAGE_MODEL_HASH_MISSING,
    CODE_IMAGE_MODEL_UNQUALIFIED,
    CODE_IMAGE_SETTING_UNTESTED,
    PolicyWarning,
    is_accepted,
)
from src.utils.checkpoint_identity import checkpoint_key

#: Forge Neo's folders for separately supplied modules, relative to the WebUI root.
MODULE_FOLDERS = {ROLE_TEXT_ENCODER: ("models", "text_encoder"), ROLE_VAE: ("models", "VAE")}
ROLE_LABELS = {ROLE_TEXT_ENCODER: "text encoder", ROLE_VAE: "VAE"}
MODULES_USED = (
    "Queue runs it anyway. A matching text encoder and VAE that you selected in Forge are used; for one you did not "
    "select, StableNew picks the matching file when it can tell which one that is."
)


def is_policy_refusal(readiness: ModelReadiness) -> bool:
    """True for the old dispatch refusal that N1 turns into a warning (never for a non-checkpoint file)."""

    return readiness.blocks_dispatch and readiness.status is not ReadinessStatus.NOT_A_CHECKPOINT


def module_folder(role: str, webui_root: Path | str | None) -> str:
    parts = MODULE_FOLDERS.get(role, ("models",))
    if webui_root is None or not str(webui_root).strip():
        return "Forge's " + "/".join(parts) + " folder"
    return str(Path(webui_root).joinpath(*parts))


#: Sentences of the old refusal wording that are no longer true under N1 (the fix replaces them).
_REFUSAL_MARKERS = ("refuse", "required before it can run", "no exact qualified execution profile")


def _why(readiness: ModelReadiness) -> str:
    """What the model is and any recorded verdict, without the old "it is refused" sentences."""

    text = " ".join(reason for reason in readiness.reasons if reason)
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    kept = [
        part for part in sentences if not any(marker in part.lower() for marker in _REFUSAL_MARKERS)
    ]
    kept.append(
        "StableNew has no qualified profile for it, so nobody has confirmed it loads and renders correctly."
    )
    return " ".join(kept)


def _fix(readiness: ModelReadiness, webui_root: Path | str | None) -> str:
    steps: list[str] = []
    if readiness.catalog_names is None or readiness.selected_modules is None:
        needs = (
            " and ".join(item.description for item in readiness.dependencies)
            or "a separate text encoder and VAE"
        )
        steps.append(
            f"It needs {needs}. Press Check readiness beside the model picker to see which of them Forge already has."
        )
        for item in readiness.dependencies:
            steps.append(
                f"A {ROLE_LABELS.get(item.role, item.role)} goes in {module_folder(item.role, webui_root)}."
            )
    else:
        for item in readiness.dependencies:
            label = ROLE_LABELS.get(item.role, item.role.replace("_", " "))
            if not item.candidates:
                steps.append(
                    f"Missing: {item.description}. Put the file in {module_folder(item.role, webui_root)} and refresh "
                    "the model list; you can ask Claude to find and download it into that folder."
                )
            elif not item.selected:
                steps.append(
                    f"Forge lists {', '.join(item.candidates)} as a matching {label}. To choose it yourself, "
                    "select it in Forge's VAE / Text Encoder menu before this job runs."
                )
        if not steps:
            steps.append("Forge already has matching modules selected, so it may well run.")
    steps.append(MODULES_USED)
    return " ".join(steps)


def unqualified_model_warning(
    readiness: ModelReadiness, *, webui_root: Path | str | None = None
) -> PolicyWarning | None:
    """The warning for ``readiness`` when it is the old policy refusal, else ``None`` (also for a measured file)."""

    if not is_policy_refusal(readiness) or readiness.tested_note:
        return None
    return PolicyWarning(
        code=CODE_IMAGE_MODEL_UNQUALIFIED,
        subject=readiness.checkpoint,
        title=f"{readiness.checkpoint} is not qualified.",
        why=_why(readiness),
        fix=_fix(readiness, webui_root),
        source_gate="forge.dependency_gate",
    )


def recorded_warning(
    warning: PolicyWarning, readiness: ModelReadiness, context: Mapping[str, Any] | None
) -> dict[str, Any]:
    """The warning as the result carries it: with the owner's earlier acceptance and the readiness verdict."""

    provenance = (context or {}).get("provenance")
    return {
        **warning.as_dict(),
        "accepted": is_accepted(provenance, warning.code, warning.subject),
        "readiness": readiness.as_dict(),
    }


def unverified_hash_warning(model: str) -> PolicyWarning:
    """An SDXL checkpoint whose current file has no verified hash (new, moved or changed since it was hashed).

    Its own recipe is bound to the file's bytes, so without the hash it gets the general SDXL settings. No block.
    """

    return PolicyWarning(
        code=CODE_IMAGE_MODEL_HASH_MISSING,
        subject=model,
        title=f"{model} has no verified hash.",
        why=(
            "The file is new, or was moved or changed since StableNew last read it, so settings saved for exactly "
            "this file (such as a Turbo recipe) cannot be matched and general SDXL settings may be used."
        ),
        fix=(
            "In Learning, open Model Evidence Catalog, select the model and press Verify Selected, then refresh the "
            "model list."
        ),
        source_gate="assets.registry_hash",
    )


def zimage_img2img_warning(model: str | None, *, masked: bool = False) -> PolicyWarning | None:
    """N1: Z-Image img2img (FP8 v5 / full precision v3) is admitted under the locked recipe but not yet rated.

    ``None`` for any other model. No block: the job runs; the Preview says the denoise range is the owner's to find.
    ``masked`` is the masked inpaint / outpaint of FP8 v7 and full precision v6 (LIMITS-IMAGE, Z3).
    """

    from src.image_backends.forge_zimage_profile import zimage_profile_for_model

    profile = zimage_profile_for_model(model)
    if profile is None or "img2img" not in profile.modes:
        return None
    if masked:
        return PolicyWarning(
            code=CODE_IMAGE_MODE_UNQUALIFIED,
            subject=f"{profile.display_name}: masked edit",
            title="Z-Image masked inpaint and outpaint are not qualified yet.",
            why=(
                "StableNew runs it under Z-Image Turbo's locked recipe (Euler, Beta, 9 steps, CFG 1, shift 9). No "
                "masked edit or outpaint of this model has been run or rated through these editors."
            ),
            fix="Check the first result against the source picture before using more.",
            source_gate="forge.zimage_profile",
        )
    return PolicyWarning(
        code=CODE_IMAGE_MODE_UNQUALIFIED,
        subject=f"{profile.display_name}: img2img",
        title="Z-Image img2img is not qualified yet.",
        why=(
            "StableNew runs it under Z-Image Turbo's locked recipe (Euler, Beta, 9 steps, CFG 1, shift 9). One blind "
            "test of 22 pictures has been rated, and 0.6 was the only strength not rated worse on either test "
            "picture or file, so there is still no qualified range."
        ),
        fix="Start at 0.6. Lower strengths change little; 0.75 and above often hurt faces on the FP8 file.",
        source_gate="forge.zimage_profile",
    )


def ideogram4_automatic_caption_warning(
    model: str | None, prompt: str | None
) -> PolicyWarning | None:
    """IDEO-CAPTION: Ideogram 4 with a plain-text prompt (an automatic caption); ``None`` for an authored JSON one.

    No block: the job runs. The record names the model, never the prompt.
    """

    from src.image_backends.diffusers_ideogram4_profile import (
        IDEOGRAM4_PROFILE_V1,
        is_ideogram4_model_name,
    )
    from src.image_backends.ideogram4_caption import is_authored_caption

    text = str(prompt or "")
    if not is_ideogram4_model_name(model) or not text.strip() or is_authored_caption(text):
        return None
    return PolicyWarning(
        code=CODE_IMAGE_AUTOMATIC_CAPTION,
        subject=IDEOGRAM4_PROFILE_V1.display_name,
        title="Plain-text prompt: Ideogram 4 gets an automatic caption.",
        why=(
            "Ideogram 4 is trained on JSON captions. The automatic caption is not qualified, and plain-text prompts "
            "have often come back as a grey 'blocked by safety filter' card."
        ),
        fix="For best results, write the prompt as an Ideogram JSON caption.",
        source_gate="diffusers.ideogram4_caption",
    )


def untested_value_warnings(record: Any) -> tuple[PolicyWarning, ...]:
    """LIMITS-IMAGE: the size or FLUX.1 dev setting an image NJR froze that no run has checked (never a block).

    Only the FLUX.1, FLUX.2 Klein, Qwen-Image and Ideogram versions that carry a ``SizeRange`` warn. A size counts as untested
    when it is not listed and has a longer side, or more pixels, than every listed size. Z-Image's own range
    (ZIMAGE-SIZE) is not one of them: it lists only 1024x1024 and runs its other sizes without this warning.
    """

    from src.image_backends.comfy_qwen_edit import QwenEditProfile
    from src.image_backends.exact_model_profile import resolve_model_profile
    from src.image_backends.forge_flux1_profile import Flux1Profile
    from src.image_backends.size_range import SizeRange, beyond_listed

    try:
        profile = resolve_model_profile(record.backend_options)
    except ValueError:
        return ()  # the profile's own checks refuse it, with their own message
    if (
        profile is None
        or isinstance(profile, QwenEditProfile)  # an edit has its picture's size, not a listed one
        or not isinstance(getattr(profile, "size_range", None), SizeRange)
    ):
        return ()
    found: list[PolicyWarning] = []
    width, height = record.width, record.height
    if width and height and beyond_listed(profile.geometries, width, height):
        listed_width, listed_height = profile.geometries[0]
        found.append(
            PolicyWarning(
                code=CODE_IMAGE_SETTING_UNTESTED,
                subject=f"{profile.display_name}: {width}x{height}",
                title=f"Size {width}x{height} is larger than the tested sizes of {profile.display_name}.",
                why="No run at this size has been checked: it can need more memory, run slower, fail or look worse.",
                fix=f"For a checked size, use a listed one such as {listed_width}x{listed_height}.",
                source_gate="image.profile_size",
            )
        )
    if isinstance(profile, Flux1Profile) and profile.steps_range is not None:
        steps = record.steps or profile.steps
        guidance = profile.run_values(record.config)[1]
        if (steps, guidance) != (profile.steps, profile.distilled_cfg_scale):
            checked = (
                f"{profile.steps} steps with distilled guidance {profile.distilled_cfg_scale:g}"
            )
            found.append(
                PolicyWarning(
                    code=CODE_IMAGE_SETTING_UNTESTED,
                    subject=f"{profile.display_name}: {steps} steps, guidance {guidance:g}",
                    title=f"{profile.display_name} at {steps} steps, guidance {guidance:g} has not been tested.",
                    why=f"The checked recipe is {checked}.",
                    fix="Use the checked values if the result is poor.",
                    source_gate="forge.flux1_profile",
                )
            )
    return tuple(found)


# -- what the picker last showed (N1) -------------------------------------------------------------------------------
#
# The model picker's refresh worker publishes the warnings it showed; Queue reads them to record, in the job's
# provenance, the warning the operator accepted. It is a record of what was shown, never evidence that decides whether
# a job may run (the dispatch gate re-reads the checkpoint itself and runs it either way).

_SHOWN: dict[str, PolicyWarning] = {}
_SHOWN_LOCK = threading.Lock()


def _model_key(name: str | None) -> str:
    return checkpoint_key(name)  # N12: the picker's name and the NJR's name join on one key


def publish_shown_warnings(warnings: Mapping[str, PolicyWarning]) -> None:
    """Replace the shown-warning map with the latest picker refresh (model name -> warning)."""

    shown = {_model_key(name): warning for name, warning in warnings.items() if _model_key(name)}
    with _SHOWN_LOCK:
        _SHOWN.clear()
        _SHOWN.update(shown)


def shown_warning_for(model_name: str | None) -> PolicyWarning | None:
    key = _model_key(model_name)
    if not key:
        return None
    with _SHOWN_LOCK:
        return _SHOWN.get(key)


def shown_model_warnings(record: Any) -> tuple[PolicyWarning, ...]:
    """The shown warnings for every checkpoint an image NJR's enabled stages name (one per model)."""

    names = [getattr(record, "base_model", None)]
    names.extend(
        getattr(stage, "model", None)
        for stage in getattr(record, "stage_chain", ())
        if stage.enabled
    )
    found: dict[str, PolicyWarning] = {}
    for name in names:
        warning = shown_warning_for(name)
        if warning is not None:
            found.setdefault(warning.subject, warning)
    return tuple(found.values())


__all__ = [
    "MODULES_USED",
    "ideogram4_automatic_caption_warning",
    "is_policy_refusal",
    "module_folder",
    "publish_shown_warnings",
    "recorded_warning",
    "shown_model_warnings",
    "shown_warning_for",
    "unqualified_model_warning",
    "unverified_hash_warning",
    "untested_value_warnings",
]
