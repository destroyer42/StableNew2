---
id: motion.movement
name: Movement
aliases: [follow a movement, motion library, driving clip, motion-driven]
what: "The movement from the Motion Library that the person in your picture or clip follows."
when: "Use it when words do not give the movement you want. A movement-driven part of a clip runs without helper LoRAs."
cost: "Time: not measured."
settings:
  - id: motion.start
    name: Start in the movement
    what: "How many seconds into the movement to begin, when a clip is continued with one."
  - id: motion.length
    name: Movement length
    what: "How much of the movement is made: all of it, or a shorter length the engine can make."
    when: "Longer takes more time. The PC's summary or choices show what can be made."
  - id: motion.align
    name: Line up
    what: "Fit moves and sizes the movement to match the person in your picture. Not lined up uses it as recorded."
    when: "Fit is the usual choice. When the PC cannot line it up, it runs without and says why."
  - id: motion.setting
    name: Setting picture
    what: "A picture of a place. First the person of your start picture is put there in a new picture, then the clip starts from that picture."
    when: "Optional, for one clip. If the new picture fails or is cancelled, no clip is made. Without a setting the clip starts from your own picture. Running that new picture again from History makes no second clip."
  - id: motion.finishing
    name: Finishing
    what: "Smoothing, Upscale and Deflicker for the clip that follows the movement, as in the PC's Finish fold. All but plain smoothing are off unless you turn them on."
    when: "Each pass adds time and is for single clips, not for a whole-movement one. The PC says why when it cannot run one."
  - id: motion.frame
    name: Start frame
    what: "Which frame of a clip the movement starts from: its last one, or the one on screen when you check."
where: "Phone: Follow a movement, and Continue on a clip."
related: [video.workflow]
covers: ["screen:#/follow"]
checked: "2026-12-25"
---
