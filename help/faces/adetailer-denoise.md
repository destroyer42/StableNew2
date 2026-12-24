---
id: faces.adetailer.denoise
name: ADetailer denoise
aliases: [ADetailer denoise, face denoise, denoising, denoising strength]
what: "How strongly ADetailer redraws the face or hand it found. Low keeps the original, high makes a new one."
when: "Raise it when a face is still broken after the pass. Lower it when the person no longer looks like themselves."
good: "About 0.5 to repair a face. The card starts lower, which is gentle but may repair nothing."
good_range: [0.5, 0.5]
cost: "The higher it is, the more the face can change. In one test the face pass added about 8 seconds."
watch_out: "From 0.65 it did harm in the test. The hand pass repaired no fingers at 0.25 or 0.40."
measured:
  - value: "0.5 repaired 6 of 6 small faces and 5 of 6 large ones; 0.2 and 0.35 repaired none"
    how: "SDXL pictures with the face_yolov8n finder. Nothing between 0.35 and 0.5 was tested."
    date: "2026-12-02"
  - value: "about 8 seconds"
    how: "The same test, one face pass per picture."
    date: "2026-12-02"
facts: adetailer.denoising
where: "PC: Pipeline tab, ADetailer card, Face Pass and Hand Pass."
related: [faces.adetailer, faces.adetailer.confidence, image.denoise]
checked: "2026-12-24"
---

## How to find your setting

- Keep the seed and change only this.
- The face is good but looks like someone else: go down.
- The eyes or teeth are still wrong: go up a little. If that does not help, look at Confidence; the face may not be found.
