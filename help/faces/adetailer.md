---
id: faces.adetailer
name: ADetailer face pass
aliases: [ADetailer, face fix, hand fix, face repair]
what: "Finds faces after the picture is made and redraws them for more detail."
when: "Turn it on when faces come out blurred or broken. Leave it off when they already look right."
cost: "Adds time and can change a face that was already fine. In one test one face pass added about 8 seconds."
measured:
  - value: "about 8 seconds"
    how: "SDXL pictures, one face pass per picture."
    date: "2026-12-02"
where: "PC: Pipeline tab, ADetailer card."
settings:
  - id: faces.adetailer.hand_pass
    name: Hand Pass
    what: "The same for hands. It is on in new jobs, adds time and can change hands that were already right. A saved choice is kept."
  - id: faces.adetailer.checkpoint
    name: Stage Model Override
    what: "A different model for this pass only. Leave it inherited unless the repair needs a specialist model."
  - id: faces.adetailer.character_lora
    name: Face pass keeps the character LoRA
    what: "Adds the character LoRA of the picture to the face pass, at the same weight, so the face stays that character."
    watch_out: "If the job names no face denoise, 0.3 is used. It does nothing on Z-Image models."
  - id: faces.adetailer.klein_face_pass
    name: Face pass on FLUX.2 Klein (not yet proven)
    phone_keys: [klein_face_pass]
    what: "Lets FLUX.2 Klein redraw faces and hands itself. It works on ComfyUI only. Off by default."
    watch_out: "Not yet compared. Klein uses its own sampler, steps and CFG, not the ones here. Without it, a Klein job with the face pass on cannot run."
  - id: faces.adetailer.face_mode
    name: Face Handling
    what: "Single Face redraws one face, without knowing who matters. Multiple Faces redraws each found face. Auto goes by the prompt; unsure means Multiple Faces."
    watch_out: "With several faces, identity can still drift."
  - id: faces.adetailer.detector_model
    name: Detector Model
    what: "The finder that looks for faces or hands. Each pass lists only finders of its own kind. A saved one that is missing is kept and flagged, never swapped."
  - id: faces.adetailer.confidence
    name: Confidence
    what: "The minimum detection confidence a found face or hand needs. Raise it if other things get redrawn, lower it if a face is missed."
    facts: adetailer.confidence
  - id: faces.adetailer.prompt
    name: Positive prompt
    what: "A prompt for this pass only. Use it when the repair needs other words than the whole picture."
  - id: faces.adetailer.negative
    name: Negative prompt
    what: "What this pass should avoid, for example extra fingers or muddy skin."
related: [faces.adetailer.denoise, faces.adetailer.mask_blur, faces.adetailer.only_masked]
covers: ["stage:adetailer"]
checked: "2026-12-24"
---
