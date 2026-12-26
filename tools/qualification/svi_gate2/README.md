# SVI 2.0 Pro against today's Continue: gate 2 (VIDEO-05B)

A screen, not product work. It reuses [CONT-6](../cont6_three_in_a_row/README.md)'s four pictures, parents, hand-off
frames, prompts, seeds, pass marks and questions by import. Both methods are generated fresh: today's Continue is the
A14B full-picture workflow the app runs now (1.3.0), and SVI Pro is workflow 1.15.0, carrying latents from piece to piece.
A parent clip's latents come from VAE-encoding it, so SVI Pro can carry on from a clip it did not make.

## Gate 2 (fixed before the first clip, in `verdict.py`)

SVI Pro passes on the four CONT-6 pictures when either:

1. it meets CONT-6's pass marks and is better than today's on identity (higher on 3 of 4, lower on none), or
2. it is lower on identity on no picture and has **fewer bad joins** than today's (a join not rated "Yes"). This is the
   owner's rule for a tie at the ceiling.

The verdict is the owner's blind sitting. `tools.ident_score` only sorts clips and never passes or fails.

## Hard cases

A profile turn, a brief occlusion, walking across the frame and a return from a wide shot (two pieces each, from a parent
made by today's workflow). They are reported as a separate group and never count for gate 2.

## Commands

See `__main__.py`. Pause the queue first.
