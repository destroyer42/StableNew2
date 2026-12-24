---
id: video.svd.output
name: SVD output
what: "Whether SVD writes a clip file, a GIF or the single frames. The motion is the same."
when: "Choose by what you do with the result next."
cost: "Time: not measured."
where: "PC: SVD Img2Vid tab, Settings."
settings:
  - id: video.svd.loop_mode
    name: Loop
    what: "Ping-pong plays forward then backward, back to the first frame, so a short shot loops cleanly. None saves it as made."
  - id: video.svd.extend_seconds
    name: Extend to (s)
    what: "Repeats the clip in whole cycles until it lasts at least this many seconds. 0 turns it off."
  - id: video.svd.route
    name: Route
    what: "Where the results go for the next step: reprocessing, SVD review or testing."
  - id: video.svd.save_frames
    name: Save frames
    what: "Also keeps every frame as a file. Turn it on to inspect or reuse them."
related: [video.svd]
checked: "2026-12-24"
---
