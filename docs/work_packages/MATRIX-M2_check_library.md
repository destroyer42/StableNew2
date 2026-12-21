# MATRIX-M2: shared check library

Status: open (PR on `claude/matrix-m2`)

`tools/matrix/checks/` answers one question for a finished output file plus the intent it was made from:
`ran_pass` or `ran_fail`, with a plain reason. It never says "validated" (that is the ledger USABLE bar). Nothing in
`src/` imports it; it runs no jobs, writes no inbox, ledger or defaults, and needs no GPU or backend.

```python
from tools.matrix.checks import run_check, run_checks
run_check("output_exists", path, intent, context)      # -> CheckResult(check, state, reason)
run_checks(probe["checks"], path, probe["intent"])      # one result per check name
```

`context` (optional) carries what the intent only describes: `metadata` (an already-read payload dict; skips reading
the file), `lora_name`, `frames` (expected frame count; `intent["frames"]` is used if absent), `expect_audio`.

## Rules for every check

- A missing, empty, directory, corrupt or unreadable output or metadata is `ran_fail` with its reason, never a crash
  and never a pass. A check that itself raises is turned into `ran_fail` ("check crashed").
- An unknown check name is `ran_fail` ("no implementation"). A test fails if `probes.v1.yaml` names a check that has
  no implementation, so M1/M4/M6 additions to the spec cannot silently go unchecked.
- Hermetic tests on small generated pictures and GIFs in `tmp_path`; ffprobe-dependent paths are tested with
  ffprobe's JSON faked. The old harnesses are unchanged (M9 retires them).

## The checks and where each came from

| check | what it does | lifted from |
|---|---|---|
| `output_exists` | file exists, is a regular non-empty file, and decodes (picture: fully decodes and is not one flat colour; clip: has frames) | `tools/qualification/cnet_sdxl/collect.py` (`_picture_of`, `_pixel_sha`: a picture counts only if the file exists and decodes); `tools/qualification/char_lib_cls1/idcheck.py` (`measure`: reads pixels of the real file); `tools/qualification/vid184s/output_scoring.py` (a short or undecodable clip is an error, not a score) |
| `metadata_matches_intent` | embedded StableNew payload reads (checksum ok) and the recorded stages and fields agree with the intent: non-empty prompt, `mode` (img2img stage or denoising), `negative_prompt`, `hires`, `adetailer`, `upscale` | `src/utils/image_metadata.py` (`extract_embedded_metadata`, the product's own reader); evidence-from-the-file rule of `cnet_sdxl/collect.py` |
| `lora_recorded` | at least one LoRA is recorded (a `loras` list in the payload or a `<lora:name>` tag in the prompt); if `context["lora_name"]` is given, that LoRA is among them | `src/utils/image_metadata.py` payload shape; `tools/qualification/system840/` evidence idea of checking the recorded setting, not the plan |
| `frame_count` | decoded frame count equals the expected one; with no expected count, at least 2 frames | `tools/qualification/vid184s/output_scoring.py` (`probe`, ffprobe `-count_frames`); `src/video/container_metadata.py` (ffprobe lookup, GIF fallback) |
| `audio_stream_present` | the clip has at least one audio stream | `src/video/container_metadata.py` ffprobe lookup; the `ffprobe` calls in `tools/operator_journey/golden/media.py` |

I found no checks of these names in `tools/qualification/system840/` itself (its probes are environment probes, not
output checks); it contributed only the evidence principle above.

## Limits and spec notes (for the orchestrator)

- Which payload keys carry the hires, adetailer, upscale and img2img evidence is read loosely (`stage`, a stage list,
  a filled config section, `enable_hr`/`hires_fix`, `denoising_strength`). The first real runs (M3 read-back, M8) may
  show the product records it differently; fix in `checks/metadata.py` then.
- `frame_count` and `audio_stream_present` need the video intent from M4 for the expected count (`frames`) and
  audio flag; until then the count check only demands a clip of 2+ frames. No spec change is needed from M2.
- `audio_stream_present` and `frame_count` on a real mp4 need ffprobe on the PC; without it they are `ran_fail`
  with "ffprobe was not found", not a pass.
