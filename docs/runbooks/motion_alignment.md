# Aligning a driving motion to a source image

Use **Align Motion** when a driving clip's subject sits in a different part of the frame, or at a different size, than the subject in your source image, and you want to fix that explicitly before generating. It moves and scales the whole driving motion inside the source image's frame with one constant transform you can see and reproduce. Nothing here queues a job or uses the GPU, and the original driving video and the Motion Library asset are never changed.

Design record and exact contract: `docs/Subsystems/Video/PR-VID-MOTION-420_Subject_Alignment_and_Compatibility.md`.

**On by default.** Where the workflow can take it, **Queue** lines the movement up with your picture by itself (it finds the two people, never mirrors, and prepares the aligned frames), so the steps below are only for choosing the numbers yourself. Tick **Queue without lining up** to leave the movement's own framing. If the line-up cannot be done, the clip is still queued without it and says so.

## When alignment helps, and when it cannot

It can help when the difference is only **where** and **how large**: the figure is off-centre, much smaller or larger than yours, or the driving clip is framed tighter or wider.

It **cannot** fix a difference in the subjects themselves, and it does not try to:

* a different starting pose (arms down versus arms up, head turned versus facing the camera);
* a different viewpoint (front versus side), or a driver that shows a full body when your image is a close-up;
* a driver with a moving camera, several people, or a movement that needs room your image does not have;
* different body proportions. Alignment is not retargeting, pose estimation or tracking: no landmark is detected, the subject is never re-centred frame by frame, and no body part is moved on its own.

The **Compatibility** panel names these mismatches (always as advice, never as a block). It keeps four kinds of statement apart: what was *measured* from the files, what you or the Motion Library *reported* (never verified), what was *derived* from those by arithmetic (each with the named threshold and the observed value), and the *recorded evidence* for the workflow (each with its basis); it also lists what is *not known*, including that no one has tested whether alignment improves the generated motion. There is no score and no predicted chance of success. A preview that looks well aligned is not evidence that the generated motion will transfer; that is what an evaluation shows.

## What you need

A workflow that takes a driving video and whose resize is verified for alignment (today: **Wan-Animate-2 Driving Video Motion**, in the version the catalog offers, 1.3.0; each workflow version is checked on its own and the others say why they are not offered), a source image, a driving video (a Motion Library clip is fine), and the length you want. In **Follow a driving video**, the **Line up the movement** card appears under the Driving video card.

## Using the Line up card (VUX-5)

The card is the quick way to do steps 2, 3 and 7 below without opening a window. It drives the same alignment, so the prepared clip and what the job freezes are exactly what the window would produce for the same numbers.

* **The canvas** shows your picture with the driver's first prepared frame blended on top (the same render the clip uses). The **yellow box** is where the whole driving frame sits; the white line is your picture's frame.
* **Drag the box** to move the driver's person over yours. **Drag a corner** to resize it; the opposite corner stays where it is. While you drag, a quick preview moves; the exact frame follows when you let go. A move or size outside the supported range is refused with the reason, and the box stays at the last place that was accepted.
* **Centre** removes the shift. **Mirror** flips left to right (this reverses the direction of travel, and the card says so). **Crop driver...**: drag a box over the part of the driver that should fill your picture; it takes your picture's shape, because the size is uniform, and becomes the same zoom and shift. **Reset** returns to the driver as it is (no alignment). **Outline my person** draws the subject bounds of your picture with one drag (the window's *Subject bounds*).
* **See-through** sets how much of the driver shows; **Play the check frames** steps through the same sampled frames as the window.
* **Exact numbers**: Move right (% of the picture's width), Move down (% of its height), Size (% of the driver's fitted size), and Mirror.
* **Warnings** in words come from the same compatibility check as the window, and never block.
* **Fit to my subject** (VUX-10) finds the person in your picture and in the driver's first used frames, then sizes and places the driver's person over yours, exactly as if you had typed those numbers. It never mirrors by itself; when mirroring would be clearly closer it says so and offers **Use mirrored** (mirroring reverses the direction of travel). The dashed outline of your person is found automatically; one you draw replaces it. A fit outside the supported size or shift is refused with the reason. Detection is DWPose on the CPU (files under `<WebUI root>/models/StableNewAux/dwpose-onnx/`; StableNew never downloads them); without it the bundled face detector is used and the card says "Fitted from faces (less exact)". What DWPose found is kept in `keypoints/` under the Motion Library folder, so a driver is analysed once. The record says the numbers were detected, and from which points.
* About a second after your last change the alignment is applied and its frames are prepared on a worker; the status line says Preparing, Verified or Stale. An alignment still preparing holds Queue; a stale or failed one warns and queues the movement unaligned. **Prepare again** re-runs it for the current inputs.
* **More alignment tools...** opens the window below for point pairs, the subject questionnaire, inspection frames and the full compatibility text.

## Using the workspace window


1. **Open** `More alignment tools...` in the Line up card. The first, middle and last frames of the selected window are decoded (never the GPU). The left view is your prepared source image at its true frame size; the right is the driving frame as the workflow would use it today (**Original motion**) or after your changes (**Aligned motion**). White line: the target frame. Dashed yellow: where the whole driving frame sits; gray areas are fill.
2. **Position and size.** Scale is uniform (about the frame centre); Shift moves the motion right/down in target pixels (negative moves left/up); the arrows nudge by 10. Values outside the supported range are refused with a message, never quietly changed.
3. **Mirror** flips the motion left-to-right. It reverses the movement's direction and swaps left and right, so it is off unless you turn it on, it is flagged whenever on, and your motion prompt is never rewritten.
4. **Corresponding points** (optional). Choose a point type (head, shoulders, hip, feet or other), press *Mark pair*, click the point on the source image, then the same point on the driving frame. Mark one pair for position, two or more for position and scale. *Suggest alignment* fits scale and shift by least squares and shows the residual error and any conflict (for example points that disagree about size). It is only a proposal: *Accept* copies it into the controls, *Discard* drops it, and editing a number afterwards makes it your own. Pairs you mark are things you say, not detected landmarks.
5. **Check the whole movement, not only the first frame.** Step through or play the decoded frames (*Also inspect frame* adds one more). Enter the subject's bounds (`x0,y0,x1,y1`) for the source, for the driver at the first frame, and at other frames to see where they land and whether the frame boundary clips them. The report says how many frames it covered; sampled frames are never presented as proof the whole clip fits.
6. **Overlay** blends the two views with adjustable opacity; *Reset to unaligned* returns the controls to no change. If the source image, the driving clip, the window, the rate conversion or the workflow changes while the workspace is open, the frames are decoded again for the new inputs and the points and bounds you marked are cleared (they belonged to the old ones); *Reload frames* decodes again on demand. At most 12 frames (and about 60 megapixels) are decoded for inspection, always including the first and last.
7. **Apply and prepare.** This accepts the alignment for *this* source image, driving clip, window, workflow and length, and prepares the exact aligned frames (a lossless RGB clip, content-addressed). The same constant transform is applied to every selected frame. Preview and the published clip are the same pixels.

The status word says where you are: **Not applied**, **Editing** (unapplied changes), **Preparation required**, **Preparing**, **Verified**, **Stale** (something it depends on changed: the source image, the clip or either file's bytes, the window, the rate conversion, the workflow, its version or the length), **Failed or unsupported**. A running or unprepared alignment holds submission with the reason. A stale or failed one never blocks: the job queues unaligned, warns, and records `stale_fallback` or `failed_fallback`. *Prepare again* re-runs it; *Discard alignment* returns to the automatic line-up at Queue.

## What gets frozen

The job runs the aligned clip. It records: the original driving video's hash (unchanged; the Motion Library identity stays with it), the aligned clip's own hash, the source image and its prepared reference, the exact transform (including how the numbers were chosen), the frame selection, and the tool versions. Replay and Check inputs use the frozen clip and never recompute an alignment. The aligned clip belongs to one source image: another image needs its own alignment (a batch refuses a source the clip was not made for).

## Judging whether it helped

Use the evaluation kit, not the preview. A case declares its alignment and two arms differ only in whether it is applied (`docs/runbooks/video_eval_kit.md`, section 10; templates in `docs/runbooks/examples/video_eval_motion_alignment_*.suite.json`). The comparison verifies that the original driver, the frame selection, the seed and every other setting are identical; the prepared clip differs by design. The review rates action achievement, subject attachment, motion fidelity, identity, anatomy and continuity as for any motion case, and alignment success in the preview stays separate from generated-motion success.

## If something is refused

* *"outside the supported 0.25 to 4"* / *"more than one frame from the centred placement"*: the scale or shift is out of range.
* *"no longer overlaps the target frame"*: the placement moved the driving frame out of view.
* *"points too close together"* / *"disagree about the scale"*: re-mark the pairs further apart or check each marks the same body point.
* *"Alignment is not offered..."*: the selected workflow cannot honestly take an aligned clip (the reason is shown).
* *"different source image"* / *"out of date"*: align and prepare again for the current inputs, or let the clip queue unaligned.
* *"frame too large"* / *"distinct source frames"*: the clip exceeds the 9 megapixel or 96-frame preparation limits, so it queues unaligned.

## Experimental and unverified

Alignment is a preparation tool. That the aligned clip equals the declared transform of the selected frames is verified for every preparation; that aligned conditioning improves generated motion, or is better than leaving the clip alone, is **not** established. Wan-Animate-2 remains experimental and per-job opt-in, and nothing here promotes a workflow or changes a default.

Two limits showed up in the first physical runs. An unaligned 4K driving clip can exceed Comfy's 100 MiB upload limit once prepared (the job fails at upload with HTTP 413); pre-scale a same-aspect copy or choose a shorter window, since the aligned path stays far smaller. And a pair is refused when the matched scale also needs a shift of more than one frame, as for a driver subject far from the centre; use a reduced-scale alignment or another window. See section 8 of `docs/Subsystems/Video/PR-VID-MOTION-420_Subject_Alignment_and_Compatibility.md` for what was run and what it does not show.
