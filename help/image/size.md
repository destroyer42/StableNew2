---
id: image.size
name: Size shortcut
what: A convenience shortcut for common width and height pairs. Width and Height still remain authoritative, so use the shortcut to start quickly and then fine-tune dimensions directly if needed.
where: 'PC: Pipeline tab, Base Generation; Width and Height also on the img2img card, Final Size on the txt2img card.'
settings:
- id: image.size.width
  name: Width
  what: Final generation width in pixels. Higher values can improve detail but increase memory use and runtime. Keep dimensions aligned to model-friendly multiples, typically 64 or 128 depending on the workflow.
- id: image.size.height
  name: Height
  what: Final generation height in pixels. Taller or wider aspect ratios change composition pressure as well as cost, so adjust it alongside Width instead of treating it as a cosmetic afterthought.
- id: image.size.final
  name: Final Size
  what: Read-only preview of the size that will actually be rendered after hires-related multipliers are applied. Use this to catch accidental oversized outputs before queueing work.
draft: true
checked: '2026-12-23'
---
