---
id: image.steps
name: Steps
aliases: [sampling steps]
what: "How many rounds the model takes to turn noise into the picture."
when: "Raise it when the picture looks unfinished. Lower it to save time."
good: "Depends on the model. Few-step models want about 4 to 12; many ordinary models run at about 30. Use the model's own recipe."
cost: "More steps take longer. Qwen-Image 20B at 1328x1328: about 19 seconds at 8 steps, about 90 at 20."
watch_out: "Many steps burn few-step models. Qwen-Image 20B does not use negative words at 8 steps; choose 20 steps to use them."
measured:
  - value: "about 19 seconds at 8 steps, about 90 at 20"
    how: "Qwen-Image 20B, 8 prompts at 1328x1328 with the same seeds, without other LoRAs."
    date: "2026-12-24"
where: "PC: Pipeline tab, Base Generation and the stage cards."
related: [image.cfg, image.sampler]
checked: "2026-12-24"
---
