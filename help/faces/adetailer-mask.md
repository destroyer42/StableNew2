---
id: faces.adetailer.mask_blur
name: Mask Blur
what: Softens the mask edge before the pass blends back in. Slight blur usually reduces harsh seams; too much can wash cleanup into nearby details.
facts: adetailer.mask_blur
where: 'PC: Pipeline tab, ADetailer card, Face Pass and Hand Pass.'
settings:
- id: faces.adetailer.dilate_erode
  name: Dilate / Erode
  what: Expands or shrinks the mask before inpaint. Positive values cover more area; negative values tighten the region. Use it when the auto mask is slightly too tight or too loose.
  facts: adetailer.dilate_erode
- id: faces.adetailer.mask_filter
  name: Mask Filter
  what: 'How the retained masks are ranked when Retained Masks (Top-K) is above 0: by detected Area or by detector Confidence. These are the only two methods the pinned ADetailer-Neo accepts.'
- id: faces.adetailer.mask_merge
  name: Mask Merge
  what: Determines how multiple detections are combined before cleanup. Merge options can simplify overlapping regions, while keeping masks separate is safer when targets should stay isolated.
- id: faces.adetailer.mask_max_k
  name: Retained Masks (Top-K)
  what: 'Retained Masks (Top-K): keep only the top K detected masks by the chosen filter method; 0 keeps every detected mask. This filters masks after detection; it does not limit how many raw detections the detector reports.'
  facts: adetailer.mask_max_k
- id: faces.adetailer.mask_min_ratio
  name: Mask Min Ratio
  what: Minimum size ratio allowed for a detected mask. Raise it to ignore tiny false positives; lower it if legitimate small targets are being skipped.
  facts: adetailer.mask_min_ratio
- id: faces.adetailer.mask_max_ratio
  name: Mask Max Ratio
  what: Maximum size ratio allowed for a detected mask. Lower it when oversized masks are swallowing too much of the image; raise it when large target regions are being filtered out.
  facts: adetailer.mask_max_ratio
draft: true
checked: '2026-12-23'
---
