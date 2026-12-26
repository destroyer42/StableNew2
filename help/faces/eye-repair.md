---
id: faces.eye_repair
name: Repair eyes
aliases: [eye repair, crossed eyes, eyes, fix eyes]
phone_keys: [eye_repair]
what: "Finds the eyes and redraws only them, at a large size, then puts them back. The rest of the picture stays as it is."
when: "Turn it on when the eyes are crossed or their pupils are odd while the face is fine. Leave it off when the eyes already look right."
cost: "Adds time for each face, and new eyes can look a little different."
measured:
  - value: "5 of 6 pairs of eyes repaired, none made worse"
    how: "A blind comparison on SDXL pictures, with words that named the person's age. The words here leave the age out; that was not tested."
    date: "2026-12-25"
watch_out: "A strong repair can change the eye colour. It works only with SDXL models on ComfyUI."
where: "PC: Pipeline tab, ADetailer card, Eyes tab; Review tab, the picture's edit menu. Phone: a pack's run settings, a picture's Rework sheet, and Create."
settings:
  - id: faces.eye_repair.strength
    name: Eye repair strength
    phone_keys: [eye_strength]
    what: "How much the eyes may change. Raise it if they are still wrong, lower it if they look like someone else's."
    watch_out: "A strong repair can change the eye colour. Name the colour in the words to keep it."
  - id: faces.eye_repair.prompt
    name: Eye repair words
    phone_keys: [eye_prompt]
    what: "What the eyes should look like. If you leave it empty, the standard words are used. Adding the person's age or eye colour can help."
  - id: faces.eye_repair.negative
    name: Eye repair, not this
    phone_keys: [eye_negative]
    what: "What the eyes should not look like. If you leave it empty, the standard words are used. Take out glasses for a person who wears them."
related: [faces.adetailer, faces.adetailer.denoise]
checked: "2026-12-26"
---

## What it leaves alone

- A face under 40 pixels wide.
- A face from the side, where the two eyes are close together.
- A picture without eyes: it is kept as it is, and the job says so.

## What it needs

- ComfyUI. With the picture engine on Automatic it is chosen by itself; Forge cannot do this.
- The 4x-UltraSharp upscaler file in ComfyUI's upscale_models folder. The app does not download it.

If the Face Pass is also on, the eyes come after it.
