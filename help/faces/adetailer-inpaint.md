---
id: faces.adetailer.only_masked
name: ADetailer only masked
what: "Only masked redraws just the area around the found face or hand, not the whole picture."
when: "Leave it on for a local repair. Turn it off only if you want the pass to work over the whole picture."
cost: "Time: not measured."
where: "PC: Pipeline tab, ADetailer card, Face Pass and Hand Pass."
settings:
  - id: faces.adetailer.padding
    name: Padding
    what: "Extra border around the found area that the pass also looks at. Raise it if the repair does not fit its surroundings; too much touches other things."
    facts: adetailer.padding
  - id: faces.adetailer.use_inpaint_wh
    name: Use inpaint width/height
    what: "Lets ADetailer redraw at its own size instead of the stage size. Turn it on only when the face needs a different working size."
  - id: faces.adetailer.inpaint_width
    name: Inpaint Width
    what: "Working width of the redrawn area, used when its own size is on. More can add detail but needs more graphics memory."
    facts: adetailer.inpaint_width
  - id: faces.adetailer.inpaint_height
    name: Inpaint Height
    what: "Working height of the redrawn area, used when its own size is on. Set it together with the width."
    facts: adetailer.inpaint_height
related: [faces.adetailer]
checked: "2026-12-24"
---
