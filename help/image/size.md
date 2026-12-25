---
id: image.size
name: Size shortcut
what: "Fills in Width and Height from a list of common sizes."
when: "Use it to start quickly. Width and Height are what count, so you can change them afterwards. If the model cannot make a pack's size, the pack check offers the nearest size it can make. Nothing changes until you choose it."
good: "SDXL models are made for about 1024x1024, SD 1.5 models for about 512x512."
cost: "Bigger pictures take more time and graphics memory. Time: not measured."
where: "PC: Pipeline tab, Base Generation; Width and Height also on the img2img card, Final Size on the txt2img card. The offered size is under the pack list. Phone: Create, in the pack's check."
settings:
  - id: image.size.width
    name: Width
    what: "Width of the picture in pixels. Bigger can add detail but costs time and memory."
  - id: image.size.height
    name: Height
    what: "Height of the picture in pixels. The shape changes the composition as well as the cost."
  - id: image.size.final
    name: Final Size
    what: "Read only: the size you will get after hires fix and upscale. Check it before queueing a big job."
related: [image.hires, image.upscale]
checked: "2026-12-24"
---
