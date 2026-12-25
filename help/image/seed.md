---
id: image.seed
name: Seed
what: "The starting noise. The same seed and settings give the same start again."
when: "Leave it blank or -1 for a new one each time. Keep one seed to compare a change in settings."
cost: "No extra time."
where: "PC: Pipeline tab, Base Generation; Seed also on the SVD Img2Vid tab."
settings:
  - id: image.seed.subseed
    name: Subseed
    what: "A second seed to make small variations of one picture. Blank or -1 picks a new one each time. It counts only when Subseed Strength is above 0."
  - id: image.seed.subseed_strength
    name: Subseed Strength
    what: "How much of the second seed is mixed in. Low keeps the picture almost the same, high changes it more, 0 is off. Not shown for Ideogram."
checked: "2026-12-25"
---
