---
id: image.denoise
name: Img2img denoise
what: "How far img2img may move away from the source picture."
when: "Lower it to keep the shape and pose. Raise it for a bigger change."
cost: "A high setting can lose who or what was in the picture. Time: not measured."
where: "PC: Pipeline tab, img2img card. Phone: Change a part has the switch Keep the painted part."
settings:
  - id: image.denoise.mask_mode
    name: Mask mode
    what: "Only for masks painted in Review with Edit Mask. keep keeps the painted part and changes the rest. The others change the painted part."
    phone_keys: [keep_painted]
related: [faces.adetailer.denoise, image.hires]
checked: "2026-12-24"
---
