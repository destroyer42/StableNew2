# SVI-TEST: long-clip head-to-head (plain A14B, SVI 2.0, LTX-2.5)

Status: closed

Status: **run and rated 2026-11-28: SVI ranked last (section 7).** Docs only: no source, schema, test or catalog change. The owner asked "Are long
clip adapters being used?"; the experimental SVI workflow had run once and had never been rated.

## 1. Question and arms

Over a long sequence, does an adapter or another engine keep the person and the details better than plain A14B with
exact-frame carry?

| Arm | Workflow | Per segment | Notes |
|---|---|---|---|
| `plain_ck` | `wan22_i2v_a14b_4step_full_picture_v1` 1.1.0 (the default) | 480x832, 81 frames at 16 fps | CK attention, CFG 1 |
| `svi` | `wan22_i2v_a14b_svi` 1.0.0 (experimental) | 480x832, 81 frames at 16 fps | derived bf16 SVI 2.0 LoRAs, CFG 1.5, reference pad, standard attention |
| `ltx` | `ltx25_distilled_i2v_v1` 1.1.0, silent (experimental) | 768x1344, 121 frames at 24 fps | plain carry |

- SVI 1.0.0 is the published recipe. The first plan used 1.2.0 (the highest version number, but a CFG 1.0 ablation); it
  was changed before any 1.2.0 job ran.
- LTX was added by the owner ("Add LTX"). It offers no 480x832 (its sizes are multiples of 64), so it ran at 768x1344,
  about 2.6 times the pixels. Its jobs carry the usual attestation (`ltx25-non-explicit-1`), on the authority "owner
  instruction 2026-11-28 ('Add LTX'); sources are owner-labelled SFW". The record is in each job's NJR provenance; the
  segment and assembly manifests of these sequence jobs do not carry it (section 5).
- The comparison is between the workflows as shipped. SVI also differs from the plain arm in attention and in the
  high-noise lightx2v strength (0.5 against 1.0), so a difference is not the adapter alone.

## 2. Cases

Three owner-labelled SFW full-body pictures (576x1024, sitting `eval-sources-stormlight-2`), opened and hash-checked
before use. Three segments each, seeds 561, 562, 563 in every arm, no smoothing.

| Case | Source SHA-256 | Segments | What is hard |
|---|---|---|---|
| `turnaround` | `d068b3ef...` | turn until the back faces the camera; walk away seen from behind; turn back and walk toward the camera | the face is out of sight at both joins |
| `shield` | `12c15a88...` | set the shield on the sand; walk around behind it, back turned; pick it up again | an object leaves the hands and must come back unchanged |
| `spin_crouch` | `459ed8c5...` | spin holding the staff; crouch with the face hidden; spring up, spin, face the camera | fast motion, then a hidden face at the second join |

Exact prompts and suite files are in the evidence folder (section 6).

## 3. Rules

The run started with VRAM (11,500 MiB) and host-RAM (3 GiB) stop lines. The owner then replaced them for every arm
(2026-11-28, relayed word for word):

> "Why even have a stop rule? If it's able to complete (even if it takes longer or is at max usage), just let it go.
> Only hard stops or failures should be cause for concern, not arbitrarily setting limits on the hardware. If it works,
> it works." / "That should be true for any engine or model." / "That we test." / "That's what a test is for. To see if
> it works."

An earlier LTX-only form of the same decision was "Record only, for LTX (Recommended)".

In force for the results below: peak VRAM and the host-RAM low are recorded, never a stop. A job fails only on a real
failure (an error or out-of-memory, a crash, a hang past 75 minutes, a retry, or output that is not the requested
clip). A failed job is recorded and the next one runs. Device loss or an `nvlddmkm` event still halts the run (the
device-loss hold in `STATUS.md`); none occurred. No job in this run was stopped by a VRAM or RAM line.

## 4. Results

Eval harness (own process, queue database, output folder and a copy of the settings), code `b507ba50`, production
admission and runner. Times are wall time; the first segment of each job includes the model load. Each job starts a new
ComfyUI. Peak VRAM is the whole card (about 1,100 MiB in use before a job).

| Case | Arm | Start | Wall s | Segment s | Peak VRAM MiB | RAM low GiB | Frames | Poll misses | Result |
|---|---|---|---|---|---|---|---|---|---|
| turnaround | plain_ck | 19:54 | 430 | 209 / 106 / 102 | 11,079 | 5.73 | 241 | 0 | pass |
| turnaround | svi | 20:02 | 342 | - | 9,237 | 8.80 | - | 0 | FAIL |
| turnaround | svi | 21:05 | 669 | 258 / 201 / 201 | 9,524 | 8.84 | 241 | 0 | pass |
| turnaround | ltx | 20:46 | 380 | 152 / 102 / 102 | 11,894 | 13.74 | 361 | 0 | pass |
| shield | plain_ck | 20:11 | 342 | 145 / 96 / 92 | 9,977 | 8.70 | 241 | 0 | pass |
| shield | svi | 20:17 | 681 | 247 / 213 / 212 | 10,585 | 8.86 | 241 | 0 | pass |
| shield | ltx | 20:53 | 352 | 132 / 98 / 99 | 11,883 | 14.40 | 361 | 0 | pass |
| spin_crouch | plain_ck | 20:28 | 361 | 146 / 98 / 108 | 10,041 | 9.81 | 241 | 0 | pass |
| spin_crouch | svi | 20:34 | 680 | 253 / 213 / 206 | 9,728 | 9.56 | 241 | 0 | pass |
| spin_crouch | ltx | 20:59 | 345 | 131 / 97 / 96 | 11,839 | 14.10 | 361 | 0 | pass |

- All nine case-arm combinations produced a clip. The one `FAIL` row is the first `turnaround` / `svi` attempt
  (section 5); its re-run is the row below it. No other job failed, none retried, and no device loss or `nvlddmkm`
  event occurred.
- Per warm segment: plain A14B about 92-108 s, SVI about 201-213 s (about twice as long), LTX about 96-102 s (for 121
  frames at 24 fps and the larger size). Per job: plain 342-430 s, SVI 669-681 s, LTX 345-380 s.
- Peak VRAM: plain 9,977-11,079 MiB, SVI 9,524-10,585 MiB, LTX 11,839-11,894 MiB. LTX was over 11,500 MiB for a few
  seconds per job (8, 5 and 2 one-second samples) and completed; the old line would have cancelled all three.
- Lowest free host RAM in any job: 5.73 GiB.
- Frames: A14B arms 241 (3 x 81 less the two repeated carry frames, 15.1 s); LTX 361 (15.0 s).
- Every segment and assembled clip decoded cleanly at its declared size. The plain arm's jobs record a verified CK
  launch; the other arms record none.

Quality is the owner's blind ranking (section 7).

## 5. What went wrong in the run (harness and agent, not the engines)

1. **A first launch was stopped** about a minute into its first job, before any clip, when SVI 1.0.0 and the LTX arm
   replaced the plan.
2. **A false stop.** The harness treated any "lora key not loaded" line as a skipped adapter. The approved A14B graph
   logs 331 such lines per clip (image-branch keys of the lightx2v LoRAs that Wan 2.2 has no layer for). The check was
   narrowed to other keys and the unstarted jobs ran. No SVI key failed to load in any SVI job.
3. **`turnaround` / `svi` failed, most likely because of the agent.** A `GET /history` read timed out (10 s) as the
   first segment went to VAE decode. At that moment a dry run of the LTX suite, started by the agent alongside the job,
   had sent `GET /object_info` to the same ComfyUI (20:08:02 to 20:08:27; the job failed at 20:08:28). This is a
   correlation, not a proof. ComfyUI had saved no frame. The orchestrator approved one re-run, which is the `svi` row
   for that case with the later start time. The failed attempt stays in the table.
4. After that, nothing else was run beside a job, and the harness (not the product) retried `/history` read timeouts
   with backoff. No job needed it. The VRAM and RAM lines were also lifted inside the already-running harness.

**Product follow-up (not done here):** one `GET /history` read timeout of 10 s fails a whole video job in the product
(`ComfyApiClient.get_history`, `_wait_for_history_entry`), however long the job has run. A GET is safe to repeat; a
bounded retry of read timeouts would be a small separate change with a backend test.

**Second follow-up (seen, not investigated):** a single clip's manifest copies `licence_attestation` from the job's
provenance, but the segment path of a sequence (`run_sequence_stage`) does not pass provenance to the segment requests,
so no manifest of the three LTX sequence jobs records the confirmation. The job records do.

## 6. Rating and evidence

Sitting `svi-long-clips` (RG-170, kind ranking, 3 items of 3 clips; registered 2026-11-28, rated on the phone): per case the
clips are shuffled as A, B, C and ranked on same person
throughout, details kept (object or accessory), clean joins, motion natural and overall pick. Clip metadata is stripped.
Blinding is partial: LTX is sharper and runs at 24 fps. Before the owner rated it, a scratch copy of the folder was
answered once to check the sheet is written and the reveal built.

Reading it: nothing is promoted by this screen. Three pictures with one seed each is a screen, not a qualification.

Evidence: `%USERPROFILE%\Videos\StableNewAcceptance\SVI-TEST\` (suites, harness, shim, run folders with
`evidence.json`, per-job telemetry and ComfyUI logs, and `blind\`).

## 7. Owner ranking (unblinded 2026-11-30)

Blind phone sitting `svi-long-clips`, sheet written 2026-11-28 22:48 local, unblinded with `blind/ranking_key.json`.
Times each arm was ranked 1st / 2nd / 3rd over the three cases:

| Point | plain_ck | svi | ltx |
|---|---|---|---|
| Same person throughout | 1 / 0 / 2 | 2 / 1 / 0 | 0 / 2 / 1 |
| Details kept | 2 / 0 / 1 | 1 / 0 / 2 | 0 / 3 / 0 |
| Clean joins | 2 / 1 / 0 | 0 / 0 / 3 | 1 / 2 / 0 |
| Motion natural | 2 / 1 / 0 | 0 / 0 / 3 | 1 / 2 / 0 |
| **Overall pick** | **2 / 1 / 0** | **0 / 0 / 3** | **1 / 2 / 0** |

- **Overall:** plain A14B won `shield` and `spin_crouch`, LTX won `turnaround`; SVI was last in all three. (Sitting items
  p01, p02, p03 are `shield`, `spin_crouch`, `turnaround`.)
- **Identity:** SVI ranked first on "same person" twice (`shield`, `turnaround`). On `shield` the owner noted it kept
  identity because it did not do the motion. The notes say LTX lost identity in all three cases and plain A14B lost it
  on `shield` and `turnaround`; on `spin_crouch` plain A14B kept it.
- **Ghosting:** the owner noted translucent or superimposed images in all three SVI clips (on `turnaround`: "fighting
  ghosts ... phasing in and out").
- **What it changes:** neither the adapter nor LTX clearly beat plain A14B with exact-frame carry. The default stays;
  SVI stays experimental and is not recommended for long clips. Retiring the SVI versions is an owner decision, not
  taken. The document defines no promotion rule; three pictures with one seed each is a screen (section 6).

**Agent observation sealed until the rating** (nine sampled frames per clip, not watched in motion), which matches the
owner's notes: all three SVI clips showed a see-through copy of the subject near the source pose over the generated
figure, strongest mid-clip; plain A14B and LTX did not in the sampled frames. Ruled out: the dispatched SVI graph matches
the WAN-BENCH-373 active-SVI graph (19/19 nodes), the installed derived LoRAs match their SHA-256 pins, no SVI key was
reported unloaded, and assembly blends nothing. Untested hypothesis: the reference pad (segment 0's source, in every
segment) bleeds through when the subject moves far from the source pose; the bench clip that looked clean barely moved.
Also untested: the Kijai fp16 adapters (1.1.0), CFG 1.0 (1.2.0), and more steps without lightx2v. Any further SVI run
needs its own approval.
