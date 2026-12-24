---
id: image.seed
name: Seed
what: Controls reproducibility. Leave blank or use -1 for a fresh random seed; reuse a fixed value when you want to compare config changes against the same composition baseline.
where: 'PC: Pipeline tab, Base Generation; Seed also on the SVD Img2Vid tab.'
settings:
- id: image.seed.subseed
  name: Subseed
  what: Optional secondary seed used for controlled variation. Leave blank or -1 to disable it; use it when you want related alternatives without fully abandoning the original seed direction.
- id: image.seed.subseed_strength
  name: Subseed Strength
  what: Blends between the main seed and subseed. Low values keep the original composition mostly intact, while higher values allow stronger variation. Around 0.1-0.4 is a practical exploratory range.
draft: true
checked: '2026-12-23'
---
