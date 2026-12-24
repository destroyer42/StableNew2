---
id: image.denoise
name: Denoise
what: How far img2img is allowed to move away from the source image. Lower values preserve structure and pose; higher values allow stronger reinterpretation but raise the risk of losing the original image identity. Around 0.2-0.45 is a common safe range.
where: 'PC: Pipeline tab, img2img card.'
settings:
- id: image.denoise.mask_mode
  name: Mask mode
  what: Controls how masked or unmasked regions are treated during img2img work. Use conservative modes when preserving surrounding context matters, and broader modes when you want stronger regeneration.
draft: true
checked: '2026-12-23'
---
