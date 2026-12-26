# KLEIN-COMFY-1: FLUX.2 Klein 4B text-to-image on the managed ComfyUI

Status: open

The code is merged. The parity sitting was rated on 2026-12-21: the same on 8 of 8 pairs, so Comfy passed; Forge stays the default
(`docs/roadmap/ROADMAP.md`, KLEIN-COMFY-PARITY).

FLUX.2 Klein 4B FP8 ran only on Forge. This adds the same locked recipe on the managed ComfyUI, beside Forge, so later
packages can add negative prompts (NAG) and a face-detail pass. Forge stays the default and the fallback. The Comfy
profile is opt-in: it is a separate, selectable identity, `flux-2-klein-4b-fp8-comfy.safetensors`, which is not a file.

## What is in it

| Part | Where |
| --- | --- |
| Profile (recipe, files, geometries, refusals) | `src/image_backends/comfy_klein_profile.py` |
| Frozen graph, object-info probe, install check | `src/image_backends/comfy_klein_graphs.py` |
| Backend leg (admission and run) | `src/image_backends/comfy_klein_leg.py`, wired in `comfy_image_backend.py` |
| Policy, routing, offers | `model_policy.py`, `model_backend_routing.py`, `exact_model_profile.py` |
| Parity harness | `tools/qualification/klein_comfy/` |

- Recipe (the same as Forge): 4 steps, CFG 1, Euler, Beta, 768x1024 or 1024x1024, one picture, txt2img only. A negative
  prompt, a LoRA tag, an input image and any other step count are refused.
- Files, found through the ComfyRuntime `extra_model_paths.yaml`, never copied: `flux-2-klein-4b-fp8.safetensors`,
  `qwen_3_4b.safetensors`, `flux2-vae.safetensors`. The identity is offered only when all three are present.
- Graph: `UNETLoader`, `CLIPLoader` (type `flux2`), `VAELoader`, `CLIPTextEncode`, `BasicGuider` (CFG 1),
  `KSamplerSelect`, `RandomNoise`, `BasicScheduler` (beta), `EmptyFlux2LatentImage`, `SamplerCustomAdvanced`,
  `VAEDecode`, `SaveImage`. All are core nodes of Comfy 0.48.2; nothing is installed.

## Findings from the Comfy 0.48.2 source (read only)

- Klein loads natively: `CLIPLoader` with type `flux2` (Qwen3-4B), `EmptyFlux2LatentImage`, `Flux2Scheduler`,
  `FluxKVCache`, `ReferenceLatent` (editing, later).
- NAG is native: `NAGuidance` (`comfy_extras/nodes_nag.py`) patches the model and works at CFG 1 with a negative
  `CLIPTextEncode`. Whether it works well on Klein is for a sitting to say.
- A face-detail chain exists without installs: core `LoadMediaPipeFaceLandmarker`, `MediaPipeFaceLandmarker`,
  `MediaPipeFaceMask`, the detector file `mediapipe_face_fp32.safetensors`, and the StableNew nodes
  `StableNewFaceTrackCrop` and `StableNewFacePaste` (built for clips; a single picture needs a check).

## Parity run (GPU; the application must be closed)

`python -m tools.qualification.klein_comfy plan --root DIR` prints the plan. `run --arm forge` and `run --arm comfy`
each need `--approved-plan-sha256` of their own printed digest. `collect` copies the pictures,
`build-sitting --register` makes one blind sitting of 8 pairs ("Which picture is better?": A, B or Same), and `collect`
again judges the answers. Pass: Comfy is not worse (better or same) on 6 of 8.

## Left over

LoRA on the Comfy profile; the face-detail pass; editing through `ReferenceLatent`; negative prompts are
`KLEIN-COMFY-2_nag_negative_prompt.md` (graph 1.1.0); a later graph with `Flux2Scheduler` if the Beta schedule loses the sitting.

## Face pass (KLEIN-FACE-PASS, not yet proven)

Profile version 7 adds the face and hand pass (`comfy_klein_face_pass.py`; graphs and the reason for the method in
`comfy_klein_face_graphs.py`). It is frozen only when a job has the face pass and `adetailer_klein_face_pass` on; the default
is version 8, which has no face pass. The GPU trial is `tools/qualification/comfy_facepass` with `--klein-cases`.
