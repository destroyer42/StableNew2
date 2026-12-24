---
id: video.workflow
name: Clip engine
aliases: [engine, workflow]
what: "Which recipe makes the clip."
when: "Change it when you need a different kind of clip or a control the current one lacks, not just for more or less motion."
cost: "Each engine takes its own time and graphics memory; see the estimate beside Length."
where: "PC: Video Workflow tab."
settings:
  - id: video.workflow.motion
    name: Motion profile
    what: "How strong the movement is. Gentle keeps realism, dynamic moves more and drifts more. Shown only for engines that use it."
  - id: video.workflow.frame_count
    name: Length
    what: "How many frames are made. Only lengths the engine can make are offered. Longer takes more time and memory and can drift; past the tested length, a note shows."
  - id: video.workflow.prompt
    name: Prompt
    what: "Words for subject, mood or motion the clip should keep."
  - id: video.workflow.negative
    name: Avoid
    what: "What the clip should not show. Engines that run at CFG 1.0, such as Wan-Animate-2, ignore it."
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
