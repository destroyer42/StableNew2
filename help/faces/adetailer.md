---
id: faces.adetailer
name: Face Pass
what: Turns the face correction pass on or off. Disable it when faces already look stable and you want to avoid extra processing time or unintended redraws.
where: 'PC: Pipeline tab, ADetailer card.'
settings:
- id: faces.adetailer.hand_pass
  name: Hand Pass
  what: Turns the hand correction pass on or off. It is normally on whenever ADetailer runs for newly created work; it adds processing time and can occasionally alter hands that were already correct. An explicit saved choice is always kept.
- id: faces.adetailer.checkpoint
  name: Stage Model Override
  what: Optional checkpoint override for the ADetailer stage. Leave this inherited from Base Generation unless the cleanup pass needs a different specialist model.
- id: faces.adetailer.character_lora
  name: Character LoRA
  what: Adds the picture's character LoRA tag(s) to the face pass prompt, with the same weight, so the face pass keeps the character's face; the face denoise is 0.3 unless you set your own. Off by default. It has no effect on Z-Image checkpoints, whose face prompt cannot carry LoRA tags.
- id: faces.adetailer.face_mode
  name: Face Handling
  what: Single Face retains one eligible region without identifying the intended subject. Multiple Faces keeps eligible regions separate and may still introduce identity drift. Auto selects a profile for each compiled prompt and falls back to Multiple Faces when the subject count is uncertain.
- id: faces.adetailer.detector_model
  name: Detector Model
  what: Chooses the detector used to find faces or hands before inpaint cleanup. Face and hand passes list only detectors of their own kind. A saved choice that is not installed is kept and flagged, never replaced.
- id: faces.adetailer.confidence
  name: Confidence
  what: Minimum detection confidence before ADetailer accepts a face or hand region. Raise it to reduce false positives, lower it if the target region is being missed. Around 0.3-0.5 is a common practical range.
  facts: adetailer.confidence
- id: faces.adetailer.prompt
  name: Positive prompt
  what: Positive prompt override used only for this pass. Add it when the cleanup pass needs stronger local guidance than the main stage prompt provides.
- id: faces.adetailer.negative
  name: Negative prompt
  what: Negative prompt override used only for this pass. Use it to suppress repeated local defects such as extra fingers, bad eyes, or muddy skin texture.
draft: true
checked: '2026-12-23'
---
