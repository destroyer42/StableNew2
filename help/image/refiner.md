---
id: image.refiner
name: SDXL refiner
aliases: [enable refiner]
what: "Lets a second SDXL model, the refiner, finish the last part of the steps."
when: "Try it with SDXL models that are made for a refiner. Leave it off for other families."
cost: "Adds time and loads another model. Time: not measured."
where: "PC: Pipeline tab, txt2img card, SDXL Refiner."
settings:
  - id: image.refiner.model
    name: Refiner model
    what: "The refiner file. Use one from the same SDXL family as your model."
  - id: image.refiner.start
    name: Refiner start
    what: "When the refiner takes over. Higher keeps more of your model's work; lower gives the refiner more say."
related: [image.model]
checked: "2026-12-24"
---
