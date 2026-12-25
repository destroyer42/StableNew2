---
id: prompts.what_will_run
name: What will run, and why
aliases: [preview, effective settings, where a setting comes from]
what: "The settings the previewed pictures will really use, and what decided each one: the pack, the model's recipe, the Pipeline page or the model's own rules."
when: "Read it before Add to Queue. If a value is not the one you expect, the line says where to change it."
cost: "Nothing. It only reads the previewed jobs."
settings:
  - id: prompts.what_will_run.all
    name: Show all
    what: "Adds every other setting with its source, and the full prompts, as the previewed jobs have them."
    when: "Turn it on when the short list does not name the setting you are looking for."
where: "PC: Pipeline tab, Preview."
related: [prompts.recipe.favorite, image.model]
checked: "2026-12-24"
---
The short list starts with what may surprise you: a setting this model does not use, and a value its rules replaced. Then
come your own changes, the model's recipe and the extra passes. What simply comes from the pack or the program is counted
in the last line.

## The words

- **changed here**: you changed it on the Pipeline page after you chose the model, and "Override pack configs" is on.
- **from the Pipeline page**: the page's value or its stage switch counts.
- **the pack**, or **the pack, for this model**: saved in the prompt pack.
- **the model's recipe**: the settings or added words of the recipe for this model.
- **replaced by the model's rules**: this model runs with fixed values. The line also names the value it replaced.
- **not used by this model**: you can set it, but this model or its engine ignores it.
- **drawn for each picture**: a random seed, or a matrix word that differs per picture.

"Source not recorded" stands on a job that was not built from a pack, or that was made before this list existed.
