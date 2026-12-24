---
id: video.workflow.end_anchor
name: End Anchor
what: Optional image that the sequence should move toward. Use it only for workflows designed to honor end-state guidance.
where: 'PC: Video Workflow tab.'
settings:
- id: video.workflow.mid_anchors
  name: Mid Anchors
  what: Optional semicolon-separated guide images for intermediate beats. Add them when a workflow supports staged transitions and the sequence needs stronger structural guidance across time.
- id: video.workflow.pose_video
  name: Driving video file
  what: A short clip of a person moving. Its body motion is transferred to the character in the source image; the clip is not changed and no pose extraction is needed. Only workflows that transfer motion from a video show this field. If the clip is shorter than the chosen frame count, its last frame is held.
draft: true
checked: '2026-12-23'
---
