---
id: image.model
name: Picture model
aliases: [checkpoint]
what: "The model file that makes the picture. It decides style and what the app can do with it."
when: "Change it when the style or anatomy is wrong for your prompt."
cost: "Loading another model takes time. Time: not measured."
watch_out: "Settings that suit one model can spoil another. Use the model's own recipe."
where: "PC: Pipeline tab, Base Generation, and the txt2img card."
settings:
  - id: image.model.vae
    name: VAE
    what: "The part that turns the model's work into a picture. Leave it on the model's own unless colors or contrast look wrong."
  - id: image.model.clip_skip
    name: Clip skip
    what: "Skips the last text-encoder layers when reading the prompt. Change it only when a model or LoRA asks for it; a wrong one gives odd results."
related: [image.cfg, image.steps]
checked: "2026-12-24"
---
