---
id: image.sampler
name: Sampler
what: Chooses the denoising algorithm. Change it when images feel too soft, too brittle, or composition drifts. Euler variants are fast baselines; DPM++ variants usually trade a little speed for cleaner detail.
where: 'PC: Pipeline tab, Base Generation and the stage cards.'
settings:
- id: image.sampler.scheduler
  name: Scheduler
  what: Adjusts how the sampler distributes noise over the run. Karras-style schedules often help smoothness and detail, while other schedules can preserve different texture or timing characteristics.
draft: true
checked: '2026-12-23'
---
