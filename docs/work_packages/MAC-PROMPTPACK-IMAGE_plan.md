# MAC-PROMPTPACK-IMAGE: one PromptPack SDXL picture on the Mac

Status: open

**Today no picture can be sent to the Mac.** Package 1 is code that nothing calls yet. The full route needs a
second Mac helper that the owner approves on the Mac, and a decision on queue ownership (section 2).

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

The owner approved this: one queue, one slot and one attempt record, with the existing code widened by target:

1. `targeted()` also recognises an explicit image consent that is frozen in the job, as the pilot's consent is.
2. `run_njr` accepts the serial handler for `["txt2img"]` when that consent is present.
3. `SerialAttemptService.bind` picks the binder by target: `bind_fixture` or `compile_mac_image`.
4. `JobQueue.serial_pilot` stays one slot. The video pilot and the picture route cannot both be on.

A second slot or a second worker would be a second queue authority, which `AGENTS.md` forbids.

## 5. Packages left

2. **Mac helper for pictures.** New file `tools/mac_node/stablenew_mac_image.py`, LF, standard library only. It hashes the
   checkpoint, reports the nodes in `NODE_CLASSES`, and answers in the formats of section 3. Own key line, own approval.
   Tested with a fake ComfyUI.
3. **Ownership and dispatch** (code done, not wired): `mac_image_consent.py`, `mac_image_link.py` and
   `mac_image_route.py` in `src/services/`. The approved checkpoint is pinned there. The Mac's checkpoint hash is read just before the durable send
   mark. The send carries our own `prompt_id`. A lost answer becomes a read-only lookup of that id. "Not found" keeps the
   job held for the owner, because it does not prove that the send never arrived. Nothing is sent twice.
   Until package 4, a finished picture keeps its job held. The SSH connector follows package 2's wire format.
4. **Collection.** Private staging beside the output folder, then one atomic publication to the job's normal output
   place, then the existing fenced History write. A publication that is already there is verified, never overwritten.
5. **Switch.** One setting, `mac_image`, absent means off. A test that with it off the runner, queue and settings behave as
   before. The setup section in `tools/mac_node/SETUP.md` is completed.

## 6. What the live test must check

- The Mac's ComfyUI keeps the `prompt_id` that StableNew sends. This has not been checked; without it, package 3 needs
  another way to find a lost send (the attempt's own output prefix in history).
- The checkpoint's SHA-256 on the Mac equals the owner's pin.
- One picture arrives, once in the output folder and once in History.
- The connection is cut after the send: no second render on the Mac and no second entry on the PC.
- The video pilot still passes its own check with its old approval.

A Mac picture will not be identical to the PC's, pixel for pixel: the hardware differs. Its quality is not judged here.
