---
id: prompts.pack.own_words
name: Own words for a model
aliases: [prompt pack, own prompt, own negative prompt]
what: "Gives a pack row its own prompt and negative prompt for one model, in place of the basic words."
when: "Use it when a model needs other words. Use them for this run only, or save them in the pack for this model."
cost: "Other rows and models keep their words."
settings:
  - id: prompts.pack.variations
    name: Variations for this run
    what: "Values for the [[name]] slots in a row's prompt. Each name takes every ticked value, one picture each."
    when: "Use it to try several words in one place. More ticked values make more pictures, which take more time."
where: "Phone: Create, a pack row."
related: [image.model]
checked: "2026-12-24"
---
