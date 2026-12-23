---
id: video.finishing
name: Finishing a clip
aliases: [finish, trim, loop, crossfade, back and forth]
what: Optional steps after a clip is made. They change its size, flicker, smoothness, length or loop, not what happens in it.
when: Use a step when you see the problem it solves. Leave everything off for a clip that already looks right.
good: Change one thing at a time, so that you can see what it did.
cost: Each step adds its own time; see its page. The time for trimming and looping was not measured.
watch_out: Finishing does not repair wrong movement, a changed face or a dark clip. Make the clip again for those.
settings:
  - id: video.finishing.loop
    name: Loop
    what: Makes the clip repeat without a jump.
    when: Back and forth plays the clip forward and then backward. Crossfade blends the last frames into the first ones.
    watch_out: Back and forth nearly doubles the length and looks odd when something falls or walks. Crossfade makes the clip shorter.
    facts: finishing.loop
  - id: video.finishing.trim_start
    name: Trim start
    what: Where the clip begins, in seconds from its first frame. Blank keeps the beginning.
  - id: video.finishing.trim_end
    name: Trim end
    what: Where the clip stops, in seconds from its first frame, not from its end. Blank keeps the end.
where: "PC: Video Workflow, Finish; loop and trim are there only. Phone: Make a clip, finishing choices."
related: [video.deflicker, video.smoothing, video.clip_upscale]
checked: "2026-12-23"
---

## The order

The steps always run in this order: upscale, Deflicker, smoothing, trim, loop. The clip from before trimming and looping is kept.

## What "experimental" means here

The step ran on this kind of PC and gave a clip, but only a few times. RelayVSR, FILM and Deflicker are experimental. Each needs
its own ComfyUI node and model file; the app does not download them and says what is missing.
