# CHAIN-3: three Continues in a row, with and without a character LoRA (a screen, not product work)

Eight people, three joined clips each, two arms: `today` (today's Continue) and `lora` (the same graph with the person's
own Wan character LoRA after the speed LoRA of each expert). 48 clips when everyone has a LoRA. It runs on the code of
[CONT-5](../cont5_identity/README.md) and [CONT-6](../cont6_three_in_a_row/README.md); the settings, prompts, seeds and
verdict rules are in `plan.json`, fixed before any run.

- The first hop starts from the start picture; every later one from the sharpest of the last 8 frames of the hop before it,
  whose SHA-256 is recorded and checked.
- Both arms of a person share prompts, seeds, size and settings. **The trigger words are in both arms' prompts**, so the
  LoRA is the only difference.
- The arms take turns and the one that goes first changes with every pair, after one warm-up clip that is not counted.
- A person without a LoRA is in the today arm only: `check`, `summary` and `read` say so. A LoRA file that is named but
  missing is refused, and one file never serves two people. With one clip in its item, such a person's rating is not blind.
- The graph is the one the app's Make Video default resolves to when the run starts; `check` refuses if that has moved on.

## The people file

Private, outside the repository; `people.json` in the run folder (`~/qual/chain3`) or `--people`. Paths may be relative to
it. `check` prints the SHA-256 of a file that has none yet. `high`, `low` or both; strength 0.2 to 1.0.

```json
{
  "schema": "stablenew.chain3-people.v1",
  "people": [
    {
      "id": "p1",
      "description": "The person",
      "trigger": "word",
      "start_picture": {"path": "p1/start.png", "sha256": "..."},
      "original_picture": {"path": "p1/original.png", "sha256": "..."},
      "loras": {"low": {"path": "p1/low.safetensors", "sha256": "...", "strength": 1.0}}
    }
  ]
}
```

`description` opens every prompt in place of "The person". The seeds go by place in the file.

## Commands

`check`, `plan`, `run --canary --plan-digest <digest>`, `run --plan-digest <digest>`, `summary`, `sitting --register` and,
once every answer is in, `read`, each after `python -m tools.qualification.chain3_character_lora`. The digest covers the
plan and the people file, so a run folder belongs to one set of people.

`run --canary` makes the warm-up and one pair, which the full run keeps, and reports how far the two clips differ. Under
0.25% of the pixel range it says the LoRA changes nothing, and `run` refuses to go on. The first pair of every later person
is measured too: a LoRA that changes nothing ends that person's LoRA chain there.

`run` starts its own ComfyUI on port 8191, checks the app's queue before every job without changing it, and can be started
again after any stop.

## Verdict (fixed before the run)

CONT-6 asked for 3 of 4 pictures, 75%; of eight people that is **6 of 8**. Its limits of "none" stay none, which is stricter
over eight people than over four.

- **Passes:** "95% or more" on at least 6 of 8, nothing under 85%, joins "Yes" on at least 6 of 8, movement "No" on none.
- **Better than today's:** higher on identity on at least 6 of 8 and lower on none; a tie at the top is not better.
- Counts are always out of eight. An arm rated on fewer than 6 people is "not tested", and `read` states how many people
  each verdict rests on. Nothing becomes QUALIFIED.
