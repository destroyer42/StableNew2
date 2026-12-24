# QWEN-EDIT-APP: Qwen edit of one picture

Status: open

Review (PC) and Edit prompt (phone) offer an edit of one picture by an instruction with Qwen Image Edit 2511 on ComfyUI.
It is explicit, never a default and never reached by a model name. A picture takes one edit: Klein, Ideogram 4.6 or Qwen.

- Graph: `src/image_backends/qwen_edit_graph.py`, shared with the identity screen that scored it. 4 steps with the step
  LoRA, CFG 1, euler/simple. A test compares the app's graph with the screen's, node for node, and pins its hash.
- Files, sizes and hashes: `comfy_qwen_edit.py`. A missing file refuses the edit before it is queued, and by name.
- Size: sides 256 to 1536 pixels and at most 1536x768 pixels in all. The result's sides are the picture's, rounded down
  to 16 pixels; the job record has both sizes, and the phone's check says so.
- Run: `comfy_qwen_edit_leg.py`, with the Klein edit's lease, keep-warm, memory warning, cancel and dispatch.
- Other code makes such a job with `prepare_qwen_edit` (`src/controller/qwen_edit_job.py`), then admits it as Review does.
- Not here: several pictures, masks, camera LoRAs, other step counts.
- Open: one real picture through the app has not been made yet.
