---
id: image.refiner
name: Enable refiner
what: Turns on the SDXL refiner pass. Enable it when you want an extra late-stage polish pass, but expect additional runtime and make sure the selected model family supports the refiner flow.
where: 'PC: Pipeline tab, txt2img card, SDXL Refiner.'
settings:
- id: image.refiner.model
  name: Refiner model
  what: Selects the refiner checkpoint. Usually keep it matched to the base SDXL family unless you intentionally want a different final-detail bias.
- id: image.refiner.start
  name: Refiner start
  what: Controls how late the refiner takes over. Higher values keep more of the base model structure; lower values hand off earlier for stronger refiner influence. Around 70%-85% is a practical default-safe zone.
draft: true
checked: '2026-12-23'
---
