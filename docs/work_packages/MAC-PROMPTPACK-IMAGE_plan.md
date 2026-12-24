# MAC-PROMPTPACK-IMAGE: one PromptPack SDXL picture on the Mac

Status: open

**Today no picture can be sent to the Mac.** All five packages are code, and the setting `mac_image` is off. The owner's
approval of the Mac helper, its setup and the live test (section 6) are left.

## 1. Goal

One explicit route, off by default, sends one PromptPack SDXL txt2img job to the Mac and brings back one PNG. It uses the
frozen ComfyUI SDXL graph, the stored job's identity and the video pilot's authenticated connection. The video pilot does
not change.

## 2. Why the route is not one package

| Blocker | Evidence | Needed |
| --- | --- | --- |
| The approved Mac helper cannot serve SDXL | `tools/mac_node/stablenew_mac_node.py`: `MODEL_FOLDERS` has no checkpoints folder, `NODE_CLASSES` is the Wan graph, `_graph_digests` requires one input picture | A second helper file |
| Editing that helper stops the video pilot | Its own SHA-256 is `MacApproval.sampler_sha256`, checked on every read | Leave the file alone; give the new one its own key line and approval |
| Queue ownership only knows video | `targeted()` in `serial_attempt.py` looks at `video_workflow`; `PipelineRunner.run_njr` allows the serial handler for `["video_workflow"]` only; `SerialAttemptService.bind` calls `bind_fixture`; `JobQueue.serial_pilot` is one slot | An architecture decision (section 4) |
| No recorded hash of the candidate checkpoint | The repository has the file's name only; the recorded hash of the same model family is another version's | The owner pins the full SHA-256 |

## 3. Package 1 (done): exact request and checks

`src/services/mac_image_request.py`, pure and not wired. No setting, transport, queue, database or file access.

- `compile_mac_image`: stored job -> the exact graph bytes and `AttemptIdentity`, with the Windows ComfyUI leg's own
  functions (`validate_sdxl_comfy_njr`, `resolve_sdxl_prompts`, `resolve_sdxl_comfy_plan`, `_sdxl_t2i`). Target
  `mac_image`, so neither route's service can authorize the other's attempt.
- `MacCheckpoint`: file name and full SHA-256, both required. The attempt's prepared-input digest is bound to it. The
  caller also passes the hash of the file that the job's model name means on the PC; it must be the same.
- `read_acknowledgement`, `read_receipt`, `verify_picture`: the answer must name this request and the approved checkpoint,
  and exactly one RGB PNG of the job's size, numbered 1 under this attempt's own prefix.

What a prompt may contain:

| Syntax | Verdict |
| --- | --- |
| Plain text, `(word)`, `(word:1.2)` | Carried: the text the Windows ComfyUI leg sends |
| LoRA tags | Refused: no LoRA file is approved on the Mac |
| Embeddings, as a tag, as `embedding:` or listed in the job | Refused: same reason |
| `__wildcard__`, `{a\|b}`, `[[slot]]` still in the text | Refused: ComfyUI would read them as words |
| `[a:b:n]`, `[word]`, `BREAK`, `AND` | Refused: Forge syntax |
| Global prompt terms not fixed in the job | Refused: the text could differ from the job |

Limit: an embedding that is written as a bare word and is not listed in the job cannot be recognised. It is sent as
words.

## 4. Decided: who owns a picture attempt

Approved: one queue, one slot, one attempt record, existing code widened by target:

1. `targeted()` also recognises an explicit image consent that is frozen in the job, as the pilot's consent is.
2. `run_njr` accepts the serial handler for `["txt2img"]` when that consent is present.
3. `SerialAttemptService.bind` picks the binder by target: `bind_fixture` or `compile_mac_image`.
4. `JobQueue.serial_pilot` stays one slot. The video pilot and the picture route cannot both be on. (Superseded by FARM-1A: architecture section 5.1.)

A second slot or worker would be a second queue authority.

## 5. The other packages

2. **Mac helper for pictures** (done, not deployed): `tools/mac_node/stablenew_mac_image.py`, LF, standard library only. It hashes the
   checkpoint, reports the nodes in `NODE_CLASSES`, and answers in the formats of section 3. Own key line, own approval.
   Tested with a fake ComfyUI.
3. **Ownership and dispatch** (done): `src/services/mac_image_{consent,link,route}.py`. The Mac's checkpoint
   hash is read just before the durable send mark. The send carries our own `prompt_id`. A lost answer becomes a read-only
   lookup of that id. "Not found" keeps the job held for the owner: it does not prove that the send never arrived. Nothing
   is sent twice.
4. **Collection** (done): `src/services/mac_image_collector.py`. The picture is read once, bounded, and checked
   against the receipt. It goes to the PC's own run folder and file name, computed from the job's stored start. Staging is
   beside the output folder. The manifest is written first; the picture then appears in one step that never replaces a
   file. A picture that is already there is verified and completes without the Mac. A refusal is not retried by itself.
5. **Switch** (done): `src/services/mac_image_{ssh,desk}.py`. One setting, `mac_image`, absent means off: no route is built
   and no key is written. It is refused while the video pilot is on, and the other way round. The owner sees the frozen
   consent text and confirms in the Mac pilot window's Picture tab. Setup: `tools/mac_node/SETUP.md`.

The helper reports no free memory, memory pressure or other AI programs. The send check of package 3 demanded them, so
no send could ever pass. They now count as "not reported" (a reported value must still pass), and the consent text says
that StableNew cannot see them. A later helper version could report them.

## 6. What the live test must check

- The Mac's ComfyUI keeps the `prompt_id` that StableNew sends. This has not been checked; without it, package 3 needs
  another way to find a lost send (the attempt's own output prefix in history).
- The checkpoint's SHA-256 on the Mac equals the owner's pin.
- One picture arrives, once in the output folder and once in History.
- The connection is cut after the send: no second render on the Mac and no second entry on the PC.
- The video pilot still passes its own check with its old approval.

A Mac picture will not be identical to the PC's, pixel for pixel: the hardware differs. Its quality is not judged here.
