---
id: video.deflicker
name: Deflicker
aliases: [flicker, flickering, brightness jumps]
what: Reduces quick changes in brightness from one frame to the next in a finished clip.
when: Turn this on when a clip flickers. Leave it off for a clip that looks steady; there it only costs time.
good: Start with the defaults; no other settings were tried. Raise the strength only when flicker is still visible.
cost: Added 8 to 13 seconds to clips of 81 frames. In one test it reduced strong flicker by about 40%, not all of it.
watch_out: It lowers flicker and does nothing else. It does not brighten a dark clip or add detail, and it may soften fine detail.
facts: finishing.deflicker
measured:
  - value: 8 to 13 seconds
    how: One clip of 81 frames at 480x832 and one at 624x624, one run each. Longer or larger clips were not measured.
    date: "2026-12-23"
  - value: about 40% less flicker
    how: Change in brightness between frames, on one clip with flicker added on purpose. Real flicker was not measured.
    date: "2026-12-23"
settings:
  - id: video.deflicker.strength
    name: Deflicker strength
    what: How strongly each frame follows its neighbours. Higher removes more flicker and may soften more fine detail.
    facts: finishing.deflicker_strength
    phone_keys: [deflicker_strength]
  - id: video.deflicker.threshold
    name: Deflicker threshold
    what: Bigger changes than this count as real movement and are smoothed less. At 0 every change is smoothed alike.
    facts: finishing.deflicker_threshold
    phone_keys: [deflicker_threshold]
  - id: video.deflicker.direction
    name: Deflicker direction
    what: Both ways follows movement better. Forward only is faster but can trail behind it. Automatic is both ways.
    facts: finishing.deflicker_direction
    phone_keys: [deflicker_direction]
phone_keys: [deflicker]
where: "PC: Video Workflow, Finish. Phone: Make a clip, finishing choices."
related: [video.finishing, video.smoothing, video.clip_upscale]
links:
  - title: The Deflicker node in ComfyUI (source code)
    url: https://github.com/Comfy-Org/ComfyUI/blob/master/comfy_extras/nodes_video_deflicker.py
covers: ["pass:video_deflicker"]
checked: "2026-12-23"
---

## What to expect

Flicker is a fast jump in brightness. Deflicker follows the movement in the clip and evens the brightness out along it. On one
clean clip, the versions with and without it were rated equal.

## If it does not help

- The jump may be a change of shape, not of brightness. Try a new seed or another engine.
- Upscaling is no cure: neither RelayVSR nor SeedVR2 removed the flicker in the same test.
