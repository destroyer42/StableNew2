---
id: video.svd.output
name: Output
what: Selects whether SVD exports a video file, GIF, or raw frames. This changes packaging and downstream usability, not the core motion generation itself.
where: 'PC: SVD Img2Vid tab, Settings.'
settings:
- id: video.svd.loop_mode
  name: Loop
  what: Ping-pong plays the clip forward and then backward, joining back onto its first frame, so a short ambient shot reads longer and loops cleanly. None exports the clip as generated.
- id: video.svd.extend_seconds
  name: Extend to (s)
  what: Repeats the clip (whole cycles, so the loop point stays seamless) until it lasts at least this many seconds. 0 turns it off. The export is rounded up to a whole cycle and the manifest records the mode.
- id: video.svd.route
  name: Route
  what: Controls where the produced artifacts are routed for follow-up work. Pick the route that matches whether you want reprocess-style follow-up, dedicated SVD output review, or test isolation.
- id: video.svd.save_frames
  name: Save frames
  what: Keeps the individual generated frames on disk in addition to packaged outputs. Enable it when you need later inspection or clip assembly, disable it when you only want the final packaged result.
draft: true
checked: '2026-12-23'
---
