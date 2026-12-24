---
id: video.svd.decode_chunk
name: Decode chunk
what: How many frames the temporal VAE decodes together. Frames decoded together stay consistent, so small chunks flicker at chunk boundaries; frames are split into even chunks no larger than this. 8 fits 12 GB GPUs; larger values need more memory.
where: 'PC: SVD Img2Vid tab, Settings.'
settings:
- id: video.svd.cpu_offload
  name: CPU offload
  what: Moves more model work to CPU to reduce VRAM pressure. This is safer on constrained GPUs but usually slows the run.
- id: video.svd.forward_chunking
  name: Forward chunking
  what: Breaks some forward passes into smaller chunks. Enable it when memory is tight; disable it only if you need maximum throughput and your hardware can handle it.
- id: video.svd.local_files_only
  name: Local files only
  what: Prevents remote model downloads and only uses files already available locally. Keep it enabled for deterministic offline work or when avoiding accidental network fetches matters.
- id: video.svd.cache_dir
  name: Cache dir
  what: Directory where SVD model files are cached. Change it only when storage layout or manual model management requires a different location.
draft: true
checked: '2026-12-23'
---
