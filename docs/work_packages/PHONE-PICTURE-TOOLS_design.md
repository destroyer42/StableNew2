# PHONE-PICTURE-TOOLS: use a picture to guide a new one, from the phone

Status: open

Slice 1 is built with this document; slices 2 to 4 are designed here and not built.
Goal: pose, outlines, depth, same face, change a part and make it larger, each reachable from any picture in plain
words, with sensible settings already filled in.

## 1. What each tool can do today

| Tool | Phone before this | PC | Missing on the phone | Models |
| --- | --- | --- | --- | --- |
| Copy the pose (OpenPose) | Run-only unit of a pack row, from pictures already in the PC's pose library | Prompt tab ControlNet editor; "Create map" makes a skeleton from any picture (`src/conditioning/reference_map/`) | From any picture; words and model beside it | SDXL checkpoints on Forge, with an installed SDXL OpenPose ControlNet and the pose detector's files |
| Keep the outlines (canny) | Nothing | Same editor and map maker; needs no detector files | Everything | SDXL on Forge, with an installed SDXL canny ControlNet |
| Keep the depth | Nothing | Same; needs the depth estimator's files | Everything | SDXL on Forge, with an installed SDXL depth ControlNet |
| Same face | Run-only unit of a pack row, from the reference folder or library | Identity unit in the same editor | From any picture | SDXL on Forge, with the default face model and its companion files |
| Change a part (inpaint) | Nothing: no way to mark the part | Review's mask editor (`masked_edit_service.py`, `mask_editor_dialog.py`) | Drawing on a picture; the request | What Review's mask editor accepts: Forge img2img families |
| Make it larger (outpaint) | "Aspect ratio" on the Rework sheet | Review's outpaint editor (`outpaint_edit_service.py`) | A name people understand | What the existing action accepts |

`src/app/batch_inbox/image_edits.py` already compiles mask, outpaint and ControlNet blocks for one picture. The phone
uses its ControlNet half; slice 2 uses its mask half. Neither needs a second pipeline.

## 2. One way in

**Use this picture** is one button on a picture's Rework sheet and one choice under Create > From a picture or clip.
It opens a list of cards in this order: Copy the pose, Keep the outlines, Keep the depth, Same face, Change a part
(slice 2), Make it larger. A card says in one line what it does. A tool the PC cannot run is greyed and says why.

One step per screen:

1. **Choose the tool.**
2. **Say what the new picture shows.** The words are the picture's own when the PC knows them, else empty. The model is
   the picture's own when it can run the tool, else the first that can. A model that cannot run the tool is not listed.
   **More** holds strength, how long it guides, steps, CFG and seed, filled in.
3. **Check with the PC**, then **Queue**: the flow every phone request uses (`core/flow.js`).

Make it larger skips step 2: it opens the existing `aspect_ratio` picker, now named "Make it larger" everywhere.

### Numbers filled in

| Setting | Start value |
| --- | --- |
| Strength | The PC editor's default for the kind of map; 0.8 for a face |
| Guides from / to | 0 to 1 |
| Steps, CFG, sampler, scheduler, negative prompt | The picture's own while its own checkpoint is the one chosen; else 28, 6, DPM++ 2M, Karras, none. A checkpoint with locked sampling keeps its lock |
| Size | About one megapixel in the picture's own shape, so a map is not stretched |
| Seed | Random |

## 3. The request (slice 1)

- Item action `use_picture`, an extension action like `replay_job`, with `params.settings`:
  `tool` (`pose`, `outlines`, `depth`, `face`), `positive`, `checkpoint`, `strength`, `start`, `end`, `steps`, `cfg`,
  `seed`. A request without `positive` is answered `prompt_required` with the filled-in form, as `prompt_edit`'s edit
  mode is; no map is made for it.
- Section and gateway feature `use_picture`: the tools with `available` and `why`, and the checkpoints that can run them.
  An older PC or gateway has neither, and the phone shows no entry.
- Making a map takes seconds, so it runs in one background slot (`prep_worker`) and the request stays unanswered
  meanwhile. The map is kept in memory by picture digest and kind, because the confirm step compiles again.
- The PC compiles through `build_cli_njr` and `compile_units`, as a batch file's ControlNet block does. Every check is
  repeated there. The job records the tool, the source digest and how the map was made.
- `receipt.result.use_picture.why` is one plain sentence with no path in it.

## 4. The shared drawing component (slice 2)

`static/core/kit/draw.js`: one canvas laid over a fitted picture. It knows nothing about what the drawing is for.

```
drawOn({ src, width, height, tools: ["brush", "erase", "path", "box"], value }) -> { node, value(), clear(), undo() }
```

- `value` is strokes, never pixels: `{v: 1, strokes: [{tool, size, points: [[x, y], ...]}]}`, with coordinates and size
  as fractions of the picture from 0 to 1. The PC draws the mask, so the phone uploads no image and the request stays small.
- One finger draws, two fingers zoom and move, and Undo and Clear are always in reach. The brush has three sizes.
- Limits, checked on the phone and again on the PC: 60 strokes, 4,000 points together, at most 24 KB.
- PC side: `src/pipeline/drawn_strokes.py` checks the strokes and draws them to a mask PNG with Pillow.

| Use | Tools | What the PC does with it |
| --- | --- | --- |
| Change a part | brush, erase | Mask for `prepare_mask_edit` |
| PHONE-DRAG-DRAW | brush for the cut-out, path for the movement | Cut-out and path for `src/video/drag_video_maker.py` |
| DELETE-DEFECT-MARK | box or brush | Stored with the delete reason; no job |

## 5. The same choice on the PC

The PC can already do all six, in three places: the Prompt tab's ControlNet editor, Review's mask editor and Review's
outpaint editor. Slice 3 adds **Use this picture** to Review's picture actions with the same names and order. Pose,
outlines, depth and face call the same compile function the phone does; change a part and make it larger open the
existing editors.

## 6. Slices

| Slice | What | Main files | Size |
| --- | --- | --- | --- |
| 1 (this change) | The entry, pose, outlines, depth, same face, and Make it larger as a name for `aspect_ratio` | `phone_control/use_picture.py`, `batch_inbox/image_edits.py`, `static/features/usepicture/`, contract file | about 1,000 lines |
| 2 | The drawing component and Change a part | `static/core/kit/draw.js`, `pipeline/drawn_strokes.py`, `phone_control/use_picture.py` | about 900 lines |
| 3 | Use this picture in the PC's Review | Review's action row and one dialog | about 400 lines |
| 4 | PHONE-DRAG-DRAW and DELETE-DEFECT-MARK on the component, each its own package | Their own | about 500 lines each |

Order: 1, 2, 3, then 4. Slice 3 does not need slice 2.

## 7. Questions for the owner

1. **Which picture does Same face use as the start for the words?** Recommendation: the picture's own words, as for the
   other tools. They are easy to replace.
2. **Should the PC keep the maps the phone makes in its pose library?** Recommendation: no. Each job freezes its own
   copy, and the library stays the set chosen on the PC.
3. **Should InstantID be offered under Same face?** Recommendation: not yet. It needs its own CFG and a second unit, and
   the pack screen already offers it. Add it under More if the default face model disappoints.
