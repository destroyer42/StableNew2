---
id: video.workflow.camera_preset
name: Camera Preset
what: Structured camera-intent preset passed into conditioned workflows. Leave it on none for unconditioned runs, or choose a preset when the workflow should bias movement toward a specific cinematic camera move.
where: 'PC: Video Workflow tab.'
settings:
- id: video.workflow.camera_strength
  name: Camera Strength
  what: How strongly the selected camera intent should influence the workflow. Lower values keep the original anchor structure more intact; higher values push the authored camera move harder and increase drift risk.
- id: video.workflow.depth_mode
  name: Depth Source
  what: Controls how depth conditioning is resolved. None keeps the legacy workflow behavior, upload uses an operator-supplied depth map, and auto generates a depth map locally before the workflow is compiled.
- id: video.workflow.depth_path
  name: Depth Map
  what: Path to an uploaded depth image used when Depth Source is set to upload. The image should already be aligned to the source frame because StableNew validates it but does not manually re-author the map.
- id: video.workflow.controlnet_model
  name: ControlNet Model
  what: StableNew ControlNet model selector for conditioned workflows. Leave the default unless the conditioned workflow contract explicitly requires a different depth-capable model name.
- id: video.workflow.controlnet_weight
  name: Control Weight
  what: Overall conditioning weight for the depth-guided ControlNet path. Higher values force the video to follow the depth structure more strongly, while lower values give the generative model more freedom.
- id: video.workflow.controlnet_guidance_start
  name: Guidance Start
  what: Fraction of the denoising schedule where ControlNet guidance begins. Use lower values for earlier and stronger structure influence, or delay it when early frames should stay looser.
- id: video.workflow.controlnet_guidance_end
  name: Guidance End
  what: Fraction of the denoising schedule where ControlNet guidance ends. Keep it at 1.0 for full-run structure guidance, or lower it when later motion should break away from the conditioning map.
draft: true
checked: '2026-12-23'
---
