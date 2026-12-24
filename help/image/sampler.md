---
id: image.sampler
name: Sampler
what: "The method (denoising algorithm) that turns noise into the picture."
when: "Change it when pictures look too soft or too harsh, or the model's recipe names another."
good: "Use the model's own recipe. Euler samplers are a simple base; DPM++ samplers are often a little slower and can look cleaner."
cost: "Time: not measured."
where: "PC: Pipeline tab, Base Generation and the stage cards."
settings:
  - id: image.sampler.scheduler
    name: Scheduler
    what: "How the noise is spread over the steps. Karras often helps detail on SDXL, but does not suit Z-Image and other flow models."
related: [image.steps, image.cfg]
checked: "2026-12-24"
---
