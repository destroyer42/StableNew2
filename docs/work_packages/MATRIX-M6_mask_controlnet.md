# MATRIX-M6: mask, outpaint and ControlNet cells

Status: open

The matrix plans, writes and checks three more image features. Nothing here runs a GPU job, writes the ledger or changes a
default.

## Inbox (`src/app/batch_inbox/`)

An `image_recipe` intent may carry one of three blocks. Unknown keys, values outside the limits and paths outside the batch's
source folders are refused before anything is queued; the exact limits are in `schema.py` and the JSON schema.

| block | needs | planned by (`image_edits.py`) |
|---|---|---|
| `mask` {`path`, `denoise`, `blur`, `padding`} | `source` | `prepare_mask_edit`, Review's mask editor |
| `outpaint` {`left`, `right`, `top`, `bottom`, `denoise`, `blur`} | `source` | `prepare_outpaint_edit`, Review's outpaint editor |
| `controlnet` {`modality`, `model`, `map`, `weight`, `guidance_start`, `guidance_end`} | no `source` | `compile_units`, the PromptPack compiler |

A mask of another size, in colour or empty is refused, and so is a ControlNet model of another family or for another map
type. A model that is not installed is `model_missing`. The inputs are frozen by content hash when the job is planned.

## Cells

`probes.v1.yaml` version 3 has `inpaint`, `outpaint` and `controlnet` for every image family. The probe asks the product's own
SDXL-target verdict and quotes its refusal. Today SDXL takes all three and Z-Image takes inpaint and outpaint; FLUX.1 is
refused by its profile, and the other families do not run on Forge. A ControlNet cell also needs an installed Canny model whose
header proves SDXL. All pictures (source, mask, map) are generated; the plan names their hashes, not their folder, so the same
plan twice gives the same bytes.

## Checks (`tools/matrix/checks/edits.py`)

| check | passes when |
|---|---|
| `outside_mask_unchanged` | outside the mask (less a margin for the blended edge) the picture is the source within the tolerance, and something changed inside |
| `outpaint_size` | the size is the planned one and the original lies in it pixel for pixel |
| `controlnet_recorded` | exactly one unit is recorded as sent, with the asked type, model, weight and map hash |

- **The mask tolerance is provisional.** The numbers are in one place, `MASK_TOLERANCE`, and every result says they are not
  yet measured on a real picture. Measure one, set the numbers, then change its `note`.
- **Where a ControlNet unit is read.** The picture's own metadata first. When it names no unit, which is how the app saves
  pictures today, the manifest beside the picture is accepted and the result says so. That is the app's record about the
  picture, not proof from the picture.
