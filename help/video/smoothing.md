---
id: video.smoothing
name: Smoothing
aliases: [smooth playback, frame rate, fps, interpolation, RIFE, FILM, stutter]
what: Draws extra frames between the existing ones, so the clip plays at a higher frame rate.
when: Use it when movement looks jerky. It does not help when the movement itself is wrong.
good: Keep the default method and factor. No method was shown to look better than the other.
cost: Added about 16 to 19 seconds to clips of 81 frames that went from 16 to 32 frames a second.
watch_out: "The gain for the eye was never tested here: smoothed clips were not rated against unsmoothed ones."
measured:
  - value: 16 to 18 seconds with RIFE
    how: 81 frames made into 162. Three clips at 480x832 and one at 624x624.
    date: "2026-12-22"
  - value: about 19 seconds with FILM
    how: 81 frames made into 161, one clip, one run.
    date: "2026-12-22"
settings:
  - id: video.smoothing.method
    name: Smoothing method
    what: Which program draws the extra frames.
    when: Keep RIFE. FILM is experimental and needs its own ComfyUI node and model file.
    cost: Both took about the same time. On one clean clip the two were rated equal.
    facts: finishing.smooth_method
    phone_keys: [smooth_method]
  - id: video.smoothing.factor
    name: Smoothing factor
    what: How many times more frames the clip gets. ×2 doubles the frame rate; the clip keeps its length.
    cost: "×4 draws three new frames for every existing one. Time for ×4: not measured."
    facts: finishing.smooth_factor
    phone_keys: [smooth_factor]
where: "PC: Video Workflow, Smooth playback and Finish. Phone: Make a clip, finishing choices."
related: [video.finishing, video.deflicker, video.clip_upscale]
covers: ["pass:film_net_interpolation"]
checked: "2026-12-23"
---

## What to expect

The new frames are guesses from the frames on both sides. Slow movement is easy to guess. Fast hands, water or hair can smear.

## If it does not help

- Jerky movement can come from the engine. Try another engine or a new seed.
- A brightness jump is not stutter. Deflicker is made for that.
