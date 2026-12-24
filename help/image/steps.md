---
id: image.steps
name: Steps
aliases: [sampling steps]
what: "How many rounds the model takes to turn noise into the picture."
when: "Raise it when the picture looks unfinished. Lower it to save time."
good: "Depends on the model. Few-step models want about 4 to 12; many ordinary models run at about 30. Use the model's own recipe."
cost: "More steps take longer. Time: not measured."
watch_out: "Many steps burn few-step models."
where: "PC: Pipeline tab, Base Generation and the stage cards."
related: [image.cfg, image.sampler]
checked: "2026-12-24"
---
