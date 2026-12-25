"""KLEIN-FACE-PASS: the graphs that redraw one masked crop with FLUX.2 Klein 4B on ComfyUI (pure; no Comfy import).

One crop and one mask in, one crop out; the app cuts, pastes and proves the rest (``comfy_face_pass``).

Method ``masked`` (what a job uses): the crop is encoded, ``SetLatentNoiseMask`` holds everything outside the mask, and
``BasicScheduler`` starts at a lower noise level. Read from ComfyUI 0.48.2's nodes: for ``denoise`` d it makes
``int(steps / d)`` steps and keeps the last ``steps``, so Klein always runs its 4 distilled steps and d only sets where they
start. On Klein's Beta schedule d 0.15 starts at noise 0.40, 0.25 at 0.62, 0.35 at 0.78, 0.5 at 0.88 and 1 at 1.0.
``SplitSigmas`` was not used: dropping whole steps leaves only the starts 0.97, 0.88 and 0.62, with 3, 2 or 1 steps.

Method ``reference`` (second best, only for the GPU trial): the same graph with the crop also given as ``ReferenceLatent``,
Klein's own way of editing. It keeps a likeness at a high denoise, but costs a longer sequence and may redraw the face as a
copy, faults included.
"""

from __future__ import annotations

from typing import Any

from src.image_backends.comfy_klein_graphs import (
    NAG_LORA_NODE_CLASSES,
    NAG_NODE_CLASSES,
    T2I_NODE_CLASSES,
    KleinComfyGraph,
    _n,
    build_t2i_graph,
    canonical_sha256,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_FACE_PASS_PROFILE,
    KleinComfyProfile,
    KleinComfyProfileError,
)

METHOD_MASKED = "masked"
METHOD_REFERENCE = "reference"
METHODS = (METHOD_MASKED, METHOD_REFERENCE)
_MASK_NODES = ("LoadImage", "LoadImageMask", "VAEEncode", "SetLatentNoiseMask")


def build_face_redraw_graph(
    profile: KleinComfyProfile,
    *,
    prompt: str,
    seed: int,
    denoise: float,
    crop: str,
    mask: str,
    filename_prefix: str,
    negative: str = "",
    loras: tuple[tuple[str, float], ...] = (),
    method: str = METHOD_MASKED,
) -> dict[str, dict[str, Any]]:
    """The picture graph with the crop as its start and the mask on its latent; ``crop`` and ``mask`` are uploaded names."""

    if not profile.supports_face_pass or method not in METHODS or not 0 < denoise <= 1:
        raise KleinComfyProfileError(
            f"{profile.display_name} v{profile.version} has no face pass graph for method {method!r} at denoise {denoise!r}"
        )
    graph = build_t2i_graph(
        profile,
        prompt=prompt,
        width=0,
        height=0,
        seed=seed,
        filename_prefix=filename_prefix,
        negative=negative,
        loras=loras,
    )
    del graph["11"]  # the empty latent: the size is the crop's
    graph["40"] = _n("LoadImage", image=crop)
    graph["41"] = _n("LoadImageMask", image=mask, channel="red")
    graph["42"] = _n("VAEEncode", pixels=["40", 0], vae=["3", 0])
    graph["43"] = _n("SetLatentNoiseMask", samples=["42", 0], mask=["41", 0])
    graph["12"]["inputs"]["latent_image"] = ["43", 0]
    graph["10"]["inputs"]["denoise"] = float(denoise)
    if method == METHOD_REFERENCE:
        # Both texts get the reference: NAG compares them as one batch, which needs equal lengths.
        guider = graph["6"]["inputs"]
        for number, slot in enumerate(("conditioning", "positive", "negative"), 44):
            if slot in guider:
                node = str(number)
                graph[node] = _n("ReferenceLatent", conditioning=guider[slot], latent=["42", 0])
                guider[slot] = [node, 0]
    return graph


def face_template_sha256(*, negative: bool, lora: bool, method: str) -> str:
    return canonical_sha256(
        build_face_redraw_graph(
            KLEIN_COMFY_FACE_PASS_PROFILE,
            prompt="",
            seed=0,
            denoise=0.25,
            crop="a",
            mask="b",
            filename_prefix="x",
            negative="x" if negative else "",
            loras=(("x", 1.0),) if lora else (),
            method=method,
        )
    )


def _graph(method: str, negative: bool, lora: bool, sha256: str) -> KleinComfyGraph:
    if negative:
        base = NAG_LORA_NODE_CLASSES if lora else NAG_NODE_CLASSES
    else:
        base = (*T2I_NODE_CLASSES, *(("LoraLoaderModelOnly",) if lora else ()))
    nodes = (*(kind for kind in base if kind != "EmptyFlux2LatentImage"), *_MASK_NODES)
    return KleinComfyGraph(
        "flux2_klein_4b_face_redraw"
        + ("_reference" if method == METHOD_REFERENCE else "")
        + ("_nag" if negative else "")
        + ("_lora" if lora else ""),
        KLEIN_COMFY_FACE_PASS_PROFILE.graph_version,
        (*nodes, "ReferenceLatent") if method == METHOD_REFERENCE else nodes,
        sha256,
    )


#: Per method, negative text and LoRA. The hashes are literals; a test recomputes them with ``face_template_sha256``.
KLEIN_FACE_REDRAW: dict[tuple[str, bool, bool], KleinComfyGraph] = {
    (method, negative, lora): _graph(method, negative, lora, sha256)
    for method, negative, lora, sha256 in (
        (
            METHOD_MASKED,
            False,
            False,
            "04f5cf108ca1d6296aab3d8a8e3eee02e6aa4ff9379cad62267a78744fe023ea",
        ),
        (
            METHOD_MASKED,
            False,
            True,
            "f6ed72b26220f7a773dcecc36d3181a61549a2630b7b0553cdd2fecaded1a60e",
        ),
        (
            METHOD_MASKED,
            True,
            False,
            "0aa7788322c6b6ba94a45c9f20b93b6afdc37cfd63e4ddad938055fe63abd41a",
        ),
        (
            METHOD_MASKED,
            True,
            True,
            "5da6e1453de7472aff8b859d96a45931d6341455ff8cff0b031ab4b89dbd6907",
        ),
        (
            METHOD_REFERENCE,
            False,
            False,
            "e748a7df414652083c885bba1f5326e07dcc0c9077d90ee5ad3f8ff4b7afdb8a",
        ),
        (
            METHOD_REFERENCE,
            False,
            True,
            "2de611eee70b56746937a332cf67a39bbc6f000f61386d5066bbc76918d7f017",
        ),
        (
            METHOD_REFERENCE,
            True,
            False,
            "f7d1ecd9711ade022075e255219664ca1ff3991663585d378d9cc79d3e41ce3f",
        ),
        (
            METHOD_REFERENCE,
            True,
            True,
            "4370ab9d935e1dde9ce00b33855416991698f7e522251793cbaad34d5a5f738e",
        ),
    )
}


def face_redraw_graph(*, method: str, negative: bool, lora: bool) -> KleinComfyGraph:
    return KLEIN_FACE_REDRAW[(method, negative, lora)]


__all__ = [
    "KLEIN_FACE_REDRAW",
    "METHODS",
    "METHOD_MASKED",
    "METHOD_REFERENCE",
    "build_face_redraw_graph",
    "face_redraw_graph",
    "face_template_sha256",
]
