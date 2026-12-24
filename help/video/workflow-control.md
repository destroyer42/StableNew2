---
id: video.workflow.camera_preset
name: Camera Preset
what: "A named camera move for engines that can follow one."
when: "Choose a move when you want the camera to travel. Leave it on none for no camera guidance."
cost: "A strong move can change the picture more. Time: not measured."
where: "PC: Video Workflow tab."
settings:
  - id: video.workflow.camera_strength
    name: Camera Strength
    what: "How hard the move is pushed. Low keeps the starting picture, high moves more and drifts more."
  - id: video.workflow.depth_mode
    name: Depth Source
    what: "Where the depth map comes from. None uses no depth, upload uses your own map, auto makes one on the PC first."
  - id: video.workflow.depth_path
    name: Depth Map
    what: "Your depth picture, for Depth Source upload. It must line up with the source picture; the app checks but does not fix it."
  - id: video.workflow.controlnet_model
    name: ControlNet Model
    what: "The depth ControlNet used. Leave the default unless the engine needs another."
  - id: video.workflow.controlnet_weight
    name: Control Weight
    what: "How strongly the clip follows the depth. Higher follows more; lower gives the model more freedom."
  - id: video.workflow.controlnet_guidance_start
    name: Guidance Start
    what: "When the depth guidance begins, as a share of the steps. Later leaves early frames freer."
  - id: video.workflow.controlnet_guidance_end
    name: Guidance End
    what: "When the depth guidance ends. 1.0 guides to the end; lower lets later motion move away from the map."
related: [video.workflow]
checked: "2026-12-24"
---
