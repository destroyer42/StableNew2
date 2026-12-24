---
id: image.cfg
name: CFG
aliases: [guidance, CFG scale]
what: "Classifier-free guidance: how hard the model follows the prompt."
when: "Raise it when the picture ignores the prompt. Lower it when it looks burnt, harsh or unnatural."
good: "Depends on the model. Few-step models (Turbo, Lightning, LCM) want about 1 to 2. Use the model's own recipe."
cost: "Time: not measured."
watch_out: "Ordinary settings such as CFG 7 burn few-step models. At CFG 1 the negative prompt has no effect."
where: "PC: Pipeline tab, Base Generation and the stage cards."
related: [image.steps, image.sampler]
checked: "2026-12-24"
---
