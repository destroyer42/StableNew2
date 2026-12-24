# Help pages

One page per thing in the app. The PC shows a page's short text when the pointer rests on a control; the phone shows the same
text behind the info button. Both read the files here, so a text is changed in one place.

## Writing rules

1. Start with what a person sees: "Reduces flicker", not "Applies optical flow".
2. Plain words, short sentences. A technical word is explained once, on its own page.
3. `when` starts with the problem: "Turn this on when ...", and says when not to.
4. Say what gets better and what gets worse together: "Raise it to ..., lower it if ...".
5. No number without a source. A time or a percentage needs a row under `measured`, with how it was measured and the date. "Not
   measured" is a good answer.
6. Do not repeat a default or a limit. `facts` names it, and the app adds the line from its own code.
7. Say first when a setting acts differently per model. Say what "experimental" means for the reader.
8. These pages are public: tools and settings only. No reports by path, no people, no descriptions of pictures.

## Changing a page

The fields are in [the schema](../docs/schemas/stablenew.help-page.v1.json). Below the header come `##` headings, paragraphs, `-`
lists, bold and links, nothing else. `draft: true` marks an old text moved here unchanged: it stands whole in `what`, and `when`
and `cost` may be missing. Whoever rewrites it takes the mark away. A page is at most 4 KB, all pages together 250 KB. Then run
`python tools/help_wiki.py build`: it writes the phone's copy and the list below, and checks every page.

## Pages

<!-- pages:begin (python tools/help_wiki.py build) -->

- [Face Pass](faces/adetailer.md): Turns the face correction pass on or off. Disable it when faces already look stable and you want to avoid extra processing time or unintended redraws.
- [Denoising](faces/adetailer-denoise.md): How strongly the detected region is regenerated. Lower values preserve the original region more closely; higher values can fix more issues but also change identity or shape.
- [Mask Blur](faces/adetailer-mask.md): Softens the mask edge before the pass blends back in. Slight blur usually reduces harsh seams; too much can wash cleanup into nearby details.
- [Only masked](faces/adetailer-inpaint.md): Restricts regeneration to the masked area. Keep it enabled when you want localized cleanup with minimal collateral redraw.
- [CFG](image/cfg.md): Classifier-Free Guidance strength. Raise it when the image ignores the prompt, lower it when results look overcooked or unnatural. Around 5-9 is a common safe range for balanced prompting.
- [Denoise](image/denoise.md): How far img2img is allowed to move away from the source image. Lower values preserve structure and pose; higher values allow stronger reinterpretation but raise the risk of losing the original image identity. Around 0.2-0.45 is a common safe range.
- [Enable Hires fix](image/hires.md): Turns on a second upscale-and-redetail pass. Use it when the base render is good but needs more final resolution or cleaner fine detail, knowing that it increases time and memory pressure.
- [Model](image/model.md): Chooses the checkpoint used as the generation baseline. Switch models when style, anatomy, or composition bias is wrong for the prompt. Model changes usually have the largest quality and compatibility impact.
- [Enable refiner](image/refiner.md): Turns on the SDXL refiner pass. Enable it when you want an extra late-stage polish pass, but expect additional runtime and make sure the selected model family supports the refiner flow.
- [Sampler](image/sampler.md): Chooses the denoising algorithm. Change it when images feel too soft, too brittle, or composition drifts. Euler variants are fast baselines; DPM++ variants usually trade a little speed for cleaner detail.
- [Seed](image/seed.md): Controls reproducibility. Leave blank or use -1 for a fresh random seed; reuse a fixed value when you want to compare config changes against the same composition baseline.
- [Size shortcut](image/size.md): A convenience shortcut for common width and height pairs. Width and Height still remain authoritative, so use the shortcut to start quickly and then fine-tune dimensions directly if needed.
- [Steps](image/steps.md): Sets how many denoising steps are used. Raising it can improve coherence and detail up to a point, but it also costs time. Around 20-35 is a common safe range for most general image work.
- [Upscaler](image/upscale.md): Chooses the upscale engine. Different upscalers trade speed, texture reconstruction, and artifact risk differently, so change this when the default result is too soft or too synthetic.
- [Mode](motion/movie-clips.md): Controls how the current list is assembled into the output clip. Sequence: every image becomes one frame, in list order. Slideshow: every item is a clip; stills hold for their duration, videos play in full, and neighbours can crossfade.
- [Clip upscale](video/clip_upscale.md): Doubles the width and height of a finished clip.
- [Deflicker](video/deflicker.md): Reduces quick changes in brightness from one frame to the next in a finished clip.
- [Finishing a clip](video/finishing.md): Optional steps after a clip is made. They change its size, flicker, smoothness, length or loop, not what happens in it.
- [Smoothing](video/smoothing.md): Draws extra frames between the existing ones, so the clip plays at a higher frame rate.
- [Preset](video/svd.md): Applies a tested group of SVD settings for a common outcome. Use presets as a safe starting point, then deviate only when you know which motion or postprocess behavior needs to change.
- [Decode chunk](video/svd-memory.md): How many frames the temporal VAE decodes together. Frames decoded together stay consistent, so small chunks flicker at chunk boundaries; frames are split into even chunks no larger than this. 8 fits 12 GB GPUs; larger values need more memory.
- [Face cleanup](video/svd-finishing.md): Runs an optional face restoration cleanup after SVD output. Faces are tracked and smoothed across frames so the cleanup does not shimmer. Useful when faces soften during animation, but review carefully because cleanup tools can alter expression or identity.
- [Output](video/svd-output.md): Selects whether SVD exports a video file, GIF, or raw frames. This changes packaging and downstream usability, not the core motion generation itself.
- [Engine](video/workflow.md): Chooses the authored workflow recipe that will drive the video job. This is the main intent selector, so change it when the clip structure or supported capabilities need to change, not just when you want more or less motion.
- [Camera Preset](video/workflow-control.md): Structured camera-intent preset passed into conditioned workflows. Leave it on none for unconditioned runs, or choose a preset when the workflow should bias movement toward a specific cinematic camera move.
- [End Anchor](video/workflow-pictures.md): Optional image that the sequence should move toward. Use it only for workflows designed to honor end-state guidance.
- [Smooth playback](video/workflow-smooth.md): After the workflow finishes, interpolate the clip with RIFE and re-encode it at 2x (or 4x below 14 fps) the frame rate, so motion plays smoother at the same length. The original file is kept. Needs the RIFE runtime (SVD tab: Locate RIFE, or tools/rife); a missing runtime is refused before anything is generated.

<!-- pages:end -->
