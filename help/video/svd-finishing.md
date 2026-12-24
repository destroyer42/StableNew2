---
id: video.svd.face_cleanup
name: Face cleanup
what: Runs an optional face restoration cleanup after SVD output. Faces are tracked and smoothed across frames so the cleanup does not shimmer. Useful when faces soften during animation, but review carefully because cleanup tools can alter expression or identity.
where: 'PC: SVD Img2Vid tab, Settings.'
settings:
- id: video.svd.face_method
  name: Face method
  what: The face-cleanup backend. CodeFormer is the only supported method (GFPGAN was retired).
- id: video.svd.face_fidelity
  name: Face fidelity
  what: How strongly the face cleanup should preserve source identity versus aggressively correcting defects. Higher keeps the generated face and flickers less (default 0.85); lower repairs more but re-invents the face from frame to frame.
- id: video.svd.rife_interpolate
  name: RIFE interpolate
  what: Enables duration-preserving temporal smoothing after SVD generation. RIFE adds frames and raises playback FPS by the same factor, so clip duration stays unchanged; it adds processing time and can hallucinate motion.
- id: video.svd.rife_multiplier
  name: RIFE multiplier
  what: Temporal smoothing factor. 2x turns 14 frames at 7 fps into 28 frames at 14 fps; 4x produces 56 frames at 28 fps. Only 2x and 4x are supported. The default is 4x for a slow source (under 14 fps) and 2x for a faster one, so the clip plays at 24 fps or more.
- id: video.svd.rife_exe
  name: RIFE exe
  what: Path to the RIFE executable used for interpolation. Set it only when local post-processing is available and you want interpolation in this workflow.
- id: video.svd.upscale_frames
  name: Upscale frames
  what: Upscales generated frames after motion generation, before interpolation so it runs once per generated frame. A 2x request uses native 2x weights (RealESRGAN_x2plus.pth beside the 4x weights) when present. Use it when final delivery size matters more than raw turnaround speed.
draft: true
checked: '2026-12-23'
---
