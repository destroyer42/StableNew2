---
id: image.hires
name: Hires fix
aliases: [enable hires fix, two pass]
what: "Makes the picture at your size, then enlarges it and redraws detail in a second pass."
when: "Turn it on when you want more pixels and finer detail. Leave it off for a quick test."
cost: "Takes clearly more time and graphics memory. Time: not measured."
where: "PC: Pipeline tab, txt2img card, Hires fix. Phone: the Hires model is in a pack's run settings, More; used only when the pack has Hires fix on."
settings:
  - id: image.hires.upscaler
    name: Upscaler
    what: "How the picture is enlarged before the second pass. They differ in speed, sharpness and texture."
  - id: image.hires.model
    name: Hires model
    what: "Another model for the second pass. It counts only with Use base model during hires off. Pick one of the same family; loading it takes extra time."
    phone_keys: [hr_second_pass_model]
  - id: image.hires.factor
    name: Upscale factor
    what: "How many times wider and higher the second pass makes the picture. More pixels cost more time and memory."
  - id: image.hires.steps
    name: Hires steps
    what: "Steps of the second pass. 0 uses the same number as Steps. Raise it if the enlarged picture looks unfinished."
  - id: image.hires.denoise
    name: Denoise
    what: "How much the second pass may redraw. Low keeps the picture, high adds detail but can change face, pose or clothes."
  - id: image.hires.use_base_model
    name: Use base model during hires
    what: "On: the second pass uses the same model as the first. Off: it uses the Hires model chosen here."
related: [image.size, image.upscale]
checked: "2026-12-24"
---
