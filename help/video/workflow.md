---
id: video.workflow
name: Engine
what: Chooses the authored workflow recipe that will drive the video job. This is the main intent selector, so change it when the clip structure or supported capabilities need to change, not just when you want more or less motion.
where: 'PC: Video Workflow tab.'
settings:
- id: video.workflow.motion
  name: Motion profile
  what: High-level motion intensity profile. Gentle preserves realism best, balanced is a safer default for general motion, and dynamic pushes stronger movement with more drift risk. Shown only for workflows that honor it; workflows without this control (for example Wan-Animate-2) are driven by their own real controls instead.
- id: video.workflow.frame_count
  name: Length
  what: How many frames the workflow generates. Only lengths the workflow can actually produce are offered, each shown with its approximate duration; longer clips take longer, use more GPU memory and can drift more, and a length above the engine's evaluated one shows an advisory beside the list. The chosen length is frozen with the queued job and reused on replay.
- id: video.workflow.prompt
  name: Prompt
  what: Positive text guidance for the workflow. Use it to reinforce subject, mood, or motion intent that the selected workflow should preserve across the sequence.
- id: video.workflow.negative
  name: Avoid
  what: Negative guidance for workflow outputs. Add repeated failure modes here when you want the sequence to avoid artifacts, flicker traits, or unwanted motion cues. Distilled workflows sampled at CFG 1.0 (Wan-Animate-2) do not use the negative prompt at all, so it has no effect there.
- id: video.workflow.seed
  name: Seed
  what: Leave blank or enter Random to let StableNew choose one seed before the job is queued. Enter a non-negative integer to reproduce a specific run; the frozen seed is kept with the queued job and replay.
- id: video.workflow.output_route
  name: Output Route
  what: Controls where the resulting workflow artifacts are routed for follow-up work. Choose the route that best matches whether the next step is review/reprocess or clip assembly.
- id: video.workflow.finishing
  name: Finish
  what: Optional finishing of this clip, off by default. Trim keeps the part between two times; Back and forth plays forward then back, and Crossfade blends the end into the start. Both run after smoothing and the untrimmed clip is kept. Upscale ×2 doubles the size before smoothing; it is experimental, unrated, adds about 10 minutes, and is refused until its model files are installed.
draft: true
checked: '2026-12-23'
---
