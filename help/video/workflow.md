---
id: video.workflow
name: Clip engine
aliases: [engine, workflow]
what: "Which recipe makes the clip."
when: "Change it when you need a different kind of clip or a control the current one lacks, not just for more or less motion."
cost: "Each engine takes its own time and graphics memory; see the estimate beside Length."
watch_out: "A three-stage way of making a clip, with an extra first pass, can fault when the person turns: boxes and flashing. The app's three-stage motion versions were not checked."
where: "PC: Video Workflow tab. Phone: Engine, when you make a clip or make one again. Less used clip settings are under More settings on both."
settings:
  - id: video.workflow.motion
    name: Motion profile
    what: "How strong the movement is. Gentle keeps realism, dynamic moves more and drifts more. Shown only for engines that use it."
  - id: video.workflow.frame_count
    name: Length
    what: "How long the clip, or the added part, is. Longer takes more time and memory and can drift."
    when: "Only lengths the engine can make are offered. Past the tested length a note shows."
  - id: video.workflow.prompt
    name: Prompt
    what: "Words for subject, mood or motion the clip should keep."
  - id: video.workflow.negative
    name: Negative prompt (Avoid)
    phone_keys: [negative]
    what: "What the clip should not show. Engines that run at CFG 1.0, such as Wan-Animate-2, ignore it."
  - id: video.engine.experimental
    name: Show experimental
    what: "Also lists unrated and superseded engines."
    when: "Turn it on to try one on purpose. They stay experimental: the PC warns and records that you chose it."
  - id: video.workflow.seed
    name: Seed
    what: "Blank or Random picks a seed when you queue. A whole number repeats a run."
  - id: video.workflow.output_route
    name: Output Route
    what: "Where the result goes next: review and reprocessing, or putting clips together."
  - id: video.workflow.finishing
    name: Finish
    what: "Optional steps after the clip is made: upscale, trim, or loop. The untrimmed clip is kept."
    cost: "For 81 frames, upscale ×2 added about 2.3 minutes with SeedVR2 and 14 to 21 seconds with RelayVSR."
    watch_out: "Upscale needs its model files; Queue says what is missing."
    measured:
      - value: "about 2.3 minutes with SeedVR2, 14 to 21 seconds with RelayVSR"
        how: "81 frames, from 480x832 and from 624x624 to twice that."
        date: "2026-12-23"
related: [video.finishing, video.clip_upscale, video.smoothing]
covers: ["tab:video_workflow"]
checked: "2026-12-24"
---
