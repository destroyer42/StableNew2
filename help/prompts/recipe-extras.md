---
id: prompts.recipe.favorite
name: Favorite recipe
aliases: [favourite, recipe extras, added text]
what: "Makes this recipe its model's favorite. Only the favorite's added text and LoRAs are used when that model runs."
when: "Turn it on for the one recipe whose additions you want every time you use the model."
cost: "Everything it adds changes every picture made with that model."
settings:
  - id: prompts.recipe.extra_lora
    name: Added LoRA
    what: "A LoRA the recipe adds whenever its model runs: a small file that pushes the model toward a look or subject."
    when: "It works through the favorite recipe only. LoRAs are offered for models that take them."
  - id: prompts.lora_strength
    name: LoRA strength
    what: "How strongly the LoRA counts. A higher number pushes harder; a negative one pushes away."
    when: "Too high can distort the picture. The right strength depends on the LoRA."
  - id: prompts.recipe.revision
    name: Recipe revision
    what: "Which saved version of the recipe you see. A change is saved as the next one; old ones are kept."
where: "PC: Recipes tab. Phone: a picture recipe's screen."
related: [image.model]
checked: "2026-12-24"
---
