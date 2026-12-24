---
id: faces.adetailer.only_masked
name: Only masked
what: Restricts regeneration to the masked area. Keep it enabled when you want localized cleanup with minimal collateral redraw.
where: 'PC: Pipeline tab, ADetailer card, Face Pass and Hand Pass.'
settings:
- id: faces.adetailer.padding
  name: Padding
  what: Expands the inpaint area around the detection. Increase it when the cleanup needs more surrounding context, but keep it conservative to avoid touching unrelated regions.
  facts: adetailer.padding
- id: faces.adetailer.use_inpaint_wh
  name: Use inpaint width/height
  what: Lets ADetailer use its own inpaint width and height instead of inheriting the stage defaults. Turn it on only when the cleanup region needs a different working resolution.
- id: faces.adetailer.inpaint_width
  name: Inpaint Width
  what: Explicit width for the inpaint pass when inpaint dimensions are enabled. Increase it for more detail inside the cleaned region, but watch VRAM and consistency.
  facts: adetailer.inpaint_width
- id: faces.adetailer.inpaint_height
  name: Inpaint Height
  what: Explicit height for the inpaint pass when inpaint dimensions are enabled. Pair it with Inpaint Width to control cleanup resolution rather than leaving it fully inherited.
  facts: adetailer.inpaint_height
draft: true
checked: '2026-12-23'
---
