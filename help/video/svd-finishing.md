---
id: video.svd.face_cleanup
name: SVD face cleanup
what: "Repairs faces after SVD, tracked from frame to frame so the repair does not shimmer."
when: "Turn it on when faces soften during the movement. Check the result: it can change expression or identity."
cost: "Adds time. Time: not measured."
where: "PC: SVD Img2Vid tab, Settings."
settings:
  - id: video.svd.face_method
    name: Face method
    what: "The repair tool. CodeFormer is the only one supported."
  - id: video.svd.face_fidelity
    name: Face fidelity
    what: "Higher keeps the generated face and flickers less. Lower repairs more but re-invents the face frame by frame."
  - id: video.svd.rife_interpolate
    name: RIFE interpolate
    what: "Adds in-between frames for smoother play at the same clip length. It takes extra time and can invent wrong movement."
  - id: video.svd.rife_multiplier
    name: RIFE multiplier
    what: "2x turns 14 frames at 7 fps into 28 at 14 fps; 4x gives 56 at 28 fps. The app picks 4x below 14 fps, else 2x, unless you choose."
  - id: video.svd.rife_exe
    name: RIFE exe
    what: "Where the RIFE program is. Set it only if you have RIFE and want smoothing here."
  - id: video.svd.upscale_frames
    name: Upscale frames
    what: "Enlarges each made frame before smoothing. Use it when the final size matters more than speed."
related: [video.svd]
checked: "2026-12-24"
---
