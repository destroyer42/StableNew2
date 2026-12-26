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
and `cost` may be missing. Whoever rewrites it takes the mark away. A page is at most 4 KB. All pages together have a budget of
250 KB: over it the check says so and still passes. Then run `python tools/help_wiki.py build`: it writes the phone's copy and the
list below, and checks every page.

## What needs a page

A new or changed setting (PC or phone), tab, phone screen, finishing pass, video workflow or stage gets its help in the same pull
request. Buttons do not need any.

- **Setting:** write its text on a page and use that id beside the control: `attach_help(widget, "video.deflicker")` on
  the PC, `withInfo` on the phone, `phone_keys` on the page for a phone setting that the PC describes.
- **Feature:** name it on its page: `covers: ["tab:svd"]`. The kinds are `tab`, `screen`, `pass`, `workflow` and `stage`.
- **Changed** means another kind of control, name, range, step, choices or starting value. Moving code, a label or a colour is not.
  Limits: a renamed variable counts as a new setting, and a value the scan cannot read from the code is not compared.
- **`gaps.json`** lists what had no help when the check began. It only gets shorter: after writing a page run
  `python tools/help_wiki.py gaps`. Never add a line by hand.
- **`none`** in that file is for a setting whose name says it all, such as a search box: its file, its name as the check prints it
  before the colon, and a short reason.

## Pages

<!-- pages:begin (python tools/help_wiki.py build) -->

- [The angle pictures](characters/angles.md): The same face from seven sides, made from the front picture by an edit model. The approved ones become the character's views.
- [The character and its reference pictures](characters/reference.md): Who the character is, in a few fixed words, and the pictures that show how they look.
- [ADetailer face pass](faces/adetailer.md): Finds faces after the picture is made and redraws them for more detail.
- [ADetailer denoise](faces/adetailer-denoise.md): How strongly ADetailer redraws the face or hand it found. Low keeps the original, high makes a new one.
- [ADetailer mask blur](faces/adetailer-mask.md): Softens the edge of the redrawn area, so the repair blends into the picture.
- [ADetailer only masked](faces/adetailer-inpaint.md): Only masked redraws just the area around the found face or hand, not the whole picture.
- [Repair eyes](faces/eye-repair.md): Finds the eyes and redraws only them, at a large size, then puts them back. The rest of the picture stays as it is.
- [InstantID strength](faces/instantid.md): How strongly the face picture pulls the face toward that person.
- [CFG](image/cfg.md): Classifier-free guidance: how hard the model follows the prompt.
- [Img2img denoise](image/denoise.md): How far img2img may move away from the source picture.
- [Edit a picture by an instruction](image/edit.md): Changes one existing picture as you say, such as: make the bicycle red.
- [Hires fix](image/hires.md): Makes the picture at your size, then enlarges it and redraws detail in a second pass.
- [LoRA labels](image/lora_labels.md): A LoRA's label says which model it was made for. The lists show a LoRA only for the models that can use it.
- [Picture model](image/model.md): The model file that makes the picture. It decides style and what the app can do with it.
- [SDXL refiner](image/refiner.md): Lets a second SDXL model, the refiner, finish the last part of the steps.
- [Sampler](image/sampler.md): The method (denoising algorithm) that turns noise into the picture.
- [Seed](image/seed.md): The starting noise. The same seed and settings give the same start again.
- [Size shortcut](image/size.md): Fills in Width and Height from a list of common sizes.
- [Steps](image/steps.md): How many rounds the model takes to turn noise into the picture.
- [Upscaler](image/upscale.md): The method that enlarges a finished picture.
- [Files and catalogue entries that do not match](learning/model-record-gaps.md): Two lists: models your private catalogue describes that have no file on the PC, and checkpoint files the catalogue says nothing about.
- [What to test next](learning/next-tests.md): For each picture model, the tests the app suggests from what you have already rated and run. The first one is the app's first choice.
- [Movement](motion/follow.md): The movement from the Motion Library that the person in your picture or clip follows.
- [Movie clip mode](motion/movie-clips.md): How the list becomes one clip.
- [Own words for a model](prompts/pack-row.md): Gives a pack row its own prompt and negative prompt for one model, in place of the basic words.
- [Favorite recipe](prompts/recipe-extras.md): Makes this recipe its model's favorite. Only the favorite's added text and LoRAs are used when that model runs.
- [What will run, and why](prompts/what-will-run.md): The settings the previewed pictures will really use, and what decided each one: the pack, the model's recipe, the Pipeline page or the model's own rules.
- [Column widths in a table](queue/column-widths.md): Keeps the columns of the Job History table as wide as you made them, also after a restart.
- [Nightly check](queue/nightly-check.md): Once a night when the queue is empty, and once after each app update, the PC makes six small pictures and clips and checks them. The line says how many worked.
- [Use both computers at the same time](queue/two-slots.md): Lets the PC and the Mac each run one queue job at the same time. Off means one job in total, on either computer.
- [Run this job on](queue/worker-choice.md): Chooses the computer that makes this one job: this PC, or the Mac. The next job is for this PC again.
- [Rate a clip](ratings/clip.md): Up to four short answers about a clip: Motion, Action, Prompt and Same person. Each may stay not set.
- [Rating History](ratings/history.md): Every set ever sent to the phone to rate, newest first, and what came of it in one sentence.
- [To Rate](ratings/to-rate.md): The sets of clips and pictures the app wants your opinion on, with the questions for each. The PC and the phone show the same sets.
- [Pictures and Clips](recipes/tabs.md): Shows one kind of recipe at a time: Pictures or Clips.
- [Clip upscale](video/clip_upscale.md): Doubles the width and height of a finished clip.
- [Start from](video/continue.md): Which frame of the clip the new part starts from.
- [Deflicker](video/deflicker.md): Reduces quick changes in brightness from one frame to the next in a finished clip.
- [Finishing a clip](video/finishing.md): Optional steps after a clip is made. They change its size, flicker, smoothness, length or loop, not what happens in it.
- [Helper LoRAs](video/helpers.md): Extra small model files that nudge how a Wan 2.2 clip moves or looks, with a strength for each half.
- [LTX LoRA](video/ltx-lora.md): One extra small model file for an LTX-2 clip, with its strength.
- [Motion preset](video/motion-preset.md): A ready-made starting point for the movement: motion words, and for some engines a length and strengths.
- [Save a frame](video/save-frame.md): Keeps one frame of a clip as a picture of its own, at the clip's full size.
- [Smoothing](video/smoothing.md): Draws extra frames between the existing ones, so the clip plays at a higher frame rate.
- [SVD preset](video/svd.md): A ready-made group of SVD settings.
- [SVD decode chunk](video/svd-memory.md): How many frames are decoded together.
- [SVD face cleanup](video/svd-finishing.md): Repairs faces after SVD, tracked from frame to frame so the repair does not shimmer.
- [SVD output](video/svd-output.md): Whether SVD writes a clip file, a GIF or the single frames. The motion is the same.
- [Vary](video/vary.md): Makes several clips that differ in one setting, so you can compare them.
- [Clip engine](video/workflow.md): Which recipe makes the clip.
- [Camera Preset](video/workflow-control.md): A named camera move for engines that can follow one.
- [End picture (End Anchor)](video/workflow-pictures.md): A picture the clip should move toward and end on.
- [Smooth playback](video/workflow-smooth.md): Adds in-between frames so motion plays smoother at the same length.

<!-- pages:end -->
