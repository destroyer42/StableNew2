---
id: image.upscale
name: Upscaler
aliases: [enlarge]
what: "The method that enlarges a finished picture."
when: "Change it when the result is too soft or looks artificial."
cost: "Bigger results take more time and memory. Time: not measured."
where: "PC: Pipeline tab, Upscale card."
settings:
  - id: image.upscale.mode
    name: Mode
    what: "single or batch. At present both enlarge each picture the same way."
  - id: image.upscale.steps
    name: Steps
    what: "Steps for a redraw while upscaling. The single and batch modes of this card do not redraw, so it has no effect there."
  - id: image.upscale.denoise
    name: Denoise
    what: "How much a redraw may change while upscaling. The single and batch modes of this card do not redraw, so it has no effect there."
  - id: image.upscale.scale
    name: Scale
    what: "The overall upscale multiplier: how many times wider and higher the picture gets. Large ones use much more memory, so check Final size."
  - id: image.upscale.tile_size
    name: Tile size
    what: "Meant to set the size of the pieces the picture is enlarged in. The job does not read it at present."
  - id: image.upscale.face_restore
    name: Face restore
    what: "Meant to repair faces after enlarging. The job does not read this choice at present, so nothing changes."
  - id: image.upscale.face_restore_method
    name: Face restore method
    what: "CodeFormer or GFPGAN. The job does not read this choice at present."
  - id: image.upscale.final_size
    name: Final size
    what: "Read only: the size after the scale. Check it before queueing a big job."
related: [image.size, image.hires]
checked: "2026-12-24"
---
