---
id: image.edit
name: Edit a picture by an instruction
what: "Changes one existing picture as you say, such as: make the bicycle red."
when: "Use it to change one thing and keep the rest. For a fresh try at the whole picture, use Regenerate."
cost: "One picture job. The original stays as it is; the result is a new picture in Reprocess."
where: "PC: Review tab, run options. Phone: Edit prompt on a picture."
settings:
  - id: image.edit.klein
    name: Edit with Klein
    what: "FLUX.2 Klein with fixed steps and CFG. It takes most picture sizes; the editor names the limits. It is made with Forge unless you choose ComfyUI."
  - id: image.edit.klein_engine
    name: Made with
    what: "The engine that runs a Klein edit. Forge must be the engine in Settings. ComfyUI can also take a second reference picture."
    phone_keys: [engine]
  - id: image.edit.klein_second
    name: Second reference picture
    what: "Another picture the edit can take something from, such as a coat or a style. Say in the instruction what to take from it. Only with ComfyUI, and never needed."
  - id: image.edit.ideogram
    name: Edit with Ideogram 4.6
    what: "Ideogram 4.6 on ComfyUI. It takes many picture sizes; the editor names the limits."
  - id: image.edit.qwen
    name: Edit with Qwen
    what: "Qwen-Image Edit on ComfyUI, with fixed steps. The result's sides can differ a little from the original's."
related: [image.denoise]
checked: "2026-12-24"
---

Say what to change, not what the whole picture shows. An edit takes no negative prompt, LoRA or mask.

When an edit cannot take a picture, the phone gives the reason and queues nothing. It never changes to another engine by itself.
