---
id: image.upscale
name: Upscaler
what: Chooses the upscale engine. Different upscalers trade speed, texture reconstruction, and artifact risk differently, so change this when the default result is too soft or too synthetic.
where: 'PC: Pipeline tab, Upscale card.'
settings:
- id: image.upscale.mode
  name: Mode
  what: Controls whether upscale jobs are handled as one-off or batched behavior. Confirm this before queueing because it affects throughput and how the destination workflow should be interpreted.
- id: image.upscale.steps
  name: Steps
  what: Denoising steps used during upscale refinement. More steps can improve cleanup and texture rebuild, but they increase runtime and can overprocess a strong starting image.
- id: image.upscale.denoise
  name: Denoise
  what: How much the upscale pass is allowed to redraw details. Lower values preserve the input more closely; higher values can improve texture but also risk changing identity or introducing artifacts.
- id: image.upscale.scale
  name: Scale
  what: Overall upscale multiplier. Higher factors increase output size and memory cost quickly, so confirm the final size before queueing. Around 1.5x-2.0x is a common safe starting point.
- id: image.upscale.tile_size
  name: Tile size
  what: Tile size for tiled upscale workflows. Larger tiles can preserve continuity but cost more memory; smaller tiles are safer on VRAM but can introduce seam-related artifacts if pushed too low.
- id: image.upscale.face_restore
  name: Face restore
  what: Enables a face-restoration pass after upscale. Use it when faces soften or break during enlargement, but review results carefully because restoration tools can oversmooth or alter expression.
- id: image.upscale.face_restore_method
  name: Face restore method
  what: Chooses the face-restoration backend. CodeFormer often preserves more identity control, while GFPGAN can be stronger at aggressive cleanup.
- id: image.upscale.final_size
  name: Final size
  what: Read-only final size preview after the current scale factor is applied. Use it to catch accidental oversized outputs before you queue the upscale job.
draft: true
checked: '2026-12-23'
---
