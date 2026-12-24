---
id: video.svd.decode_chunk
name: SVD decode chunk
what: "How many frames are decoded together."
when: "Keep frames decoded together when you see flicker at block edges. Lower it when graphics memory runs out."
cost: "Larger chunks need more graphics memory. Time: not measured."
where: "PC: SVD Img2Vid tab, Settings."
settings:
  - id: video.svd.cpu_offload
    name: CPU offload
    what: "Moves part of the work to the processor to save graphics memory. Safer on small cards, usually slower."
  - id: video.svd.forward_chunking
    name: Forward chunking
    what: "Splits the work into smaller pieces to save memory. Turn it off only for speed when memory allows."
  - id: video.svd.local_files_only
    name: Local files only
    what: "Uses only files already on the PC and never downloads a model."
  - id: video.svd.cache_dir
    name: Cache dir
    what: "Folder for SVD model files. Change it only if you keep models somewhere else."
related: [video.svd]
checked: "2026-12-24"
---
