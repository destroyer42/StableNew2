---
id: image.upscale
name: Upscaler
aliases: [enlarge]
what: "The method that enlarges a finished picture."
when: "Change it when the result is too soft or looks artificial."
cost: "Bigger results take more time and memory. Time: not measured."
where: "PC: Pipeline tab, Upscale card. Phone: a pack's run settings, More; used while Upscale is on."
phone_keys: [upscaler]
settings:
  - id: image.upscale.mode
    name: Mode
    what: "single enlarges one picture at a time. batch sends up to 8 of the same size together; they look the same. img2img redraws the picture at the new size."
    phone_keys: [upscale_mode]
  - id: image.upscale.steps
    name: Steps
    what: "Steps of the redraw in img2img mode. single and batch do not redraw, so it is off there."
  - id: image.upscale.denoise
    name: Denoise
    what: "How much the redraw in img2img mode may change. single and batch do not redraw, so it is off there."
  - id: image.upscale.scale
    name: Scale
    what: "The overall upscale multiplier: how many times wider and higher the picture gets. Large ones use much more memory, so check Final size."
  - id: image.upscale.tile_size
    name: Tile size
    what: "The size in pixels of the pieces the picture is enlarged in. 0 keeps the engine's own. Smaller needs less graphics memory but takes longer."
    phone_keys: [upscaler_tile_size]
  - id: image.upscale.face_restore
    name: Face restore
    what: "Repairs faces in the enlarged picture. Forge does this only in img2img mode; in single and batch it ignores it and the job says so."
  - id: image.upscale.face_restore_method
    name: Face restore method
    what: "The repair model: CodeFormer or GFPGAN. Used only with Face restore on; the phone has both in one list, with Off."
    phone_keys: [upscale_face_restorer]
  - id: image.upscale.final_size
    name: Final size
    what: "Read only: the size after the scale. Check it before queueing a big job."
related: [image.size, image.hires]
covers: ["stage:upscale"]
checked: "2026-12-24"
---
