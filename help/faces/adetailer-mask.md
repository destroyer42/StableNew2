---
id: faces.adetailer.mask_blur
name: ADetailer mask blur
what: "Softens the edge of the redrawn area, so the repair blends into the picture."
when: "Raise it when you can see a seam around the face or hand. Lower it if the repair spreads into nearby detail."
cost: "Time: not measured."
facts: adetailer.mask_blur
where: "PC: Pipeline tab, ADetailer card, Face Pass and Hand Pass."
settings:
  - id: faces.adetailer.dilate_erode
    name: Dilate / Erode
    what: "Grows (above zero) or shrinks (below zero) the found area before redrawing. Use it when the area is a bit too tight or too loose."
    facts: adetailer.dilate_erode
  - id: faces.adetailer.mask_filter
    name: Mask Filter
    what: "Used only when Retained Masks is above 0: keeps the largest areas (Area) or the surest ones (Confidence)."
  - id: faces.adetailer.mask_merge
    name: Mask Merge
    what: "What happens when several areas are found: None redraws each on its own, Merge joins them into one. Keep None when the faces must stay separate."
  - id: faces.adetailer.mask_max_k
    name: Retained Masks (Top-K)
    what: "Keeps only this many found areas, chosen by Mask Filter; 0 keeps all. It does not change how many the finder reports."
    facts: adetailer.mask_max_k
  - id: faces.adetailer.mask_min_ratio
    name: Mask Min Ratio
    what: "Smallest found area to redraw, as a share of the picture. Raise it to skip tiny false finds; lower it if a small face is skipped."
    facts: adetailer.mask_min_ratio
  - id: faces.adetailer.mask_max_ratio
    name: Mask Max Ratio
    what: "Largest found area to redraw, as a share of the picture. Lower it if a huge area gets redrawn; raise it if a large face is skipped."
    facts: adetailer.mask_max_ratio
related: [faces.adetailer, faces.adetailer.denoise]
checked: "2026-12-24"
---
