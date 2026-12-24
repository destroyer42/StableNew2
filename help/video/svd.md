---
id: video.svd
name: Preset
what: Applies a tested group of SVD settings for a common outcome. Use presets as a safe starting point, then deviate only when you know which motion or postprocess behavior needs to change.
where: 'PC: SVD Img2Vid tab, Settings.'
settings:
- id: video.svd.model
  name: Model
  what: Chooses the SVD model variant. XT-style models usually give stronger quality but cost more, while lighter variants are useful when you want faster experiments.
- id: video.svd.frames
  name: Frames
  what: Total frame count in the generated clip. SVD XT is trained for 25 frames (the base Img2Vid model for 14), and admission refuses more than the model supports. Use frame interpolation for smoother playback.
- id: video.svd.fps
  name: FPS
  what: Frame rate the model is conditioned on and the clip is exported at. SVD was trained around 6-7 fps; frame interpolation raises playback smoothness without changing the motion. XT 1.1 is locked to 6 fps.
- id: video.svd.motion_bucket
  name: Motion bucket
  what: Controls how much motion SVD is encouraged to add. The model's reference value is 127; around 100-127 gives visible motion, lower values keep it subtle, higher values push stronger movement with more drift risk. XT 1.1 is locked to 127.
- id: video.svd.noise_aug
  name: Noise aug
  what: Noise augmentation strength before motion generation. Lower values preserve the source image more faithfully; higher values can help stylized movement but increase instability.
- id: video.svd.inference_steps
  name: Inference steps
  what: Sampling steps used for the video generation pass. More steps can improve quality and consistency, but they also increase runtime quickly.
- id: video.svd.target_size
  name: Target size
  what: Target canvas preset for the animated output. Use it to match downstream clip needs and to avoid stretching the source unexpectedly.
- id: video.svd.resize_mode
  name: Resize mode
  what: How the source image is fit into the target size. Choose crop-oriented modes when composition matters most, and letterbox-like modes when preserving the entire source frame matters more.
draft: true
checked: '2026-12-23'
---
