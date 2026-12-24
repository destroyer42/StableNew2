---
id: video.clip_upscale
name: Clip upscale
aliases: [upscale, bigger, sharper, resolution, SeedVR2, RelayVSR]
what: Doubles the width and height of a finished clip.
when: Use it when a clip is too soft or too small for a large screen. Leave it off for a clip that already looks clean.
good: Try RelayVSR first when time matters. On a clean clip the two methods were rated equal.
cost: For 81 frames, SeedVR2 added about 2.3 minutes and RelayVSR 14 to 21 seconds, on clips of 480x832 and 624x624.
watch_out: No gain was seen on clean clips. It removes no flicker and does not brighten a dark clip.
measured:
  - value: about 2.3 minutes (137 to 143 seconds) with SeedVR2
    how: 81 frames, from 480x832 and from 624x624 to twice that. Older runs with less memory in the PC took far longer.
    date: "2026-12-23"
  - value: 14 to 21 seconds with RelayVSR
    how: 81 frames, one run from 480x832 and one from 624x624 to twice that.
    date: "2026-12-23"
settings:
  - id: video.clip_upscale.method
    name: Upscale method
    what: SeedVR2 redraws detail and looks crisper. RelayVSR is much faster and stays closer to the clip you have.
    watch_out: SeedVR2 can add contrast, edge lines and fabric grain that were not there. RelayVSR keeps noise and is experimental.
    facts: finishing.upscale
    phone_keys: [upscale]
  - id: video.clip_upscale.detail
    name: RelayVSR detail
    what: RelayVSR's own detail setting; SeedVR2 ignores it. What a lower setting does was not tried.
    facts: finishing.upscale_detail
    phone_keys: [upscale_detail]
where: "PC: Video Workflow, Finish. Phone: Make a clip, finishing choices."
related: [video.finishing, video.deflicker, video.smoothing]
covers: ["pass:relayvsr_int8_upscale_2x"]
checked: "2026-12-23"
---

## What to expect

On one clip that was made soft on purpose, RelayVSR looked better than plain enlargement and SeedVR2 looked crisper than the
clip it started from. On ordinary clean clips the upscaled clip was rated equal to the original every time. Those were watched at
no more than 1280 pixels wide, so a larger screen may show more.

## What it needs

- Each method has its own model files. The app does not download them; Queue says what is missing.
- SeedVR2 used about 11 GB of a 12 GB graphics card, RelayVSR about 6.5 GB. Longer clips may need more.
- Clips from engines that do not save their frames cannot be upscaled.
