---
id: image.model
name: Model
what: Chooses the checkpoint used as the generation baseline. Switch models when style, anatomy, or composition bias is wrong for the prompt. Model changes usually have the largest quality and compatibility impact.
where: 'PC: Pipeline tab, Base Generation, and the txt2img card.'
settings:
- id: image.model.vae
  name: VAE
  what: Controls the VAE used for encode and decode. Leave this on the model default unless colors or contrast look wrong, or a workflow explicitly requires a matching VAE.
- id: image.model.clip_skip
  name: Clip skip
  what: Skips later text-encoder layers before prompt conditioning. Raise it only when a model or LoRA expects it; otherwise keep the default because the wrong value can reduce prompt fidelity or produce odd styling.
draft: true
checked: '2026-12-23'
---
