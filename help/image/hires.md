---
id: image.hires
name: Enable Hires fix
what: Turns on a second upscale-and-redetail pass. Use it when the base render is good but needs more final resolution or cleaner fine detail, knowing that it increases time and memory pressure.
where: 'PC: Pipeline tab, txt2img card, Hires fix.'
settings:
- id: image.hires.upscaler
  name: Upscaler
  what: Chooses how the latent or image upscale is performed before the hires pass. Different upscalers trade speed, sharpness, and texture preservation differently.
- id: image.hires.model
  name: Hires model
  what: Optional model override for the hires pass. Keep it on the base model unless you intentionally want the second pass to impose a different style or detail bias.
- id: image.hires.factor
  name: Upscale factor
  what: Multiplier applied before the hires pass. Larger values produce more pixels and more cost. Around 1.5x-2.0x is a common safe range before artifacts and runtime start climbing sharply.
- id: image.hires.steps
  name: Hires steps
  what: Extra denoising steps for the hires pass. Raise it when the upscale looks under-resolved, but avoid pushing it too high because the second pass can drift or waste time.
- id: image.hires.denoise
  name: Denoise
  what: How aggressively the hires pass is allowed to redraw content. Lower values preserve the original composition; higher values can add detail but also alter pose, face, or clothing structure. Around 0.2-0.4 is a common safe band.
- id: image.hires.use_base_model
  name: Use base model during hires
  what: When enabled, the hires pass keeps using the base checkpoint. Disable it only when you deliberately want the hires pass to use a separate model override.
draft: true
checked: '2026-12-23'
---
