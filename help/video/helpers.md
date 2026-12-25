---
id: video.helpers
name: Helper LoRAs
aliases: [lora, wan, high noise, low noise, my loras]
what: "Extra small model files that nudge how a Wan 2.2 clip moves or looks, with a strength for each half."
when: "Only engines that take them show this. A new clip may already have some filled in; remove them to do without."
cost: "Time and quality: not measured here."
watch_out: "A strength of 0 leaves that half out. The two helpers' strengths in one half have a combined limit."
where: "PC: Video Workflow, Helper LoRAs. Phone: Make a clip, Again with changes and Continue."
related: [video.workflow]
checked: "2026-12-24"
---

## The two halves

A Wan 2.2 A14B clip is made by two models in turn. The high noise one comes first and sets the movement; the low noise one
finishes the detail. A helper may have a file for one half or both.
