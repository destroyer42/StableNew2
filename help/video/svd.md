---
id: video.svd
name: SVD preset
aliases: [preset]
what: "A ready-made group of SVD settings."
when: "Start with a preset. Change single settings only when you know what you want to differ."
cost: "Time: not measured."
where: "PC: SVD Img2Vid tab, Settings."
settings:
  - id: video.svd.model
    name: Model
    what: "Which SVD model to use. The XT models make longer clips; XT 1.1 fixes the motion bucket and frame rate."
  - id: video.svd.frames
    name: Frames
    what: "How many frames to make: up to 25 for XT models, 14 for the base one. For smoother play use interpolation instead."
  - id: video.svd.fps
    name: FPS
    what: "Frame rate the model is told and the clip is saved at. SVD was trained near 6 to 7 fps. XT 1.1 is fixed at 6."
  - id: video.svd.motion_bucket
    name: Motion bucket
    what: "How much motion SVD is encouraged to add. The model's reference is 127; lower is subtler, higher moves more and drifts more. XT 1.1 is fixed at 127."
  - id: video.svd.noise_aug
    name: Noise aug
    what: "Noise added to the source picture. Low keeps it faithful; higher gives more movement but less stable results."
  - id: video.svd.inference_steps
    name: Inference steps
    what: "Sampling steps for the clip. More can improve it but take longer."
  - id: video.svd.target_size
    name: Target size
    what: "Size of the clip. Choose one near your source shape so it is not stretched."
  - id: video.svd.resize_mode
    name: Resize mode
    what: "How the source fits the size. Cropping keeps the composition; letterboxing keeps the whole picture."
related: [video.svd.face_cleanup, video.svd.output]
covers: ["tab:svd"]
checked: "2026-12-24"
---
