"""IMG-BAKEOFF-H: the offline harness of the cross-family image comparison (``docs/work_packages/IMG-BAKEOFF_cross_family_image_comparison.md``).

Qualification-only and operator-run. It plans (``plan``), translates one spec into each family's prompt form (``translate``),
compiles every job offline through the existing product path and runs a chunk behind the owner's explicit go (``run``, built on
``tools/acceptance/image_model_smoke.py``), keeps a resumable job log (``state``), builds the blind rank sittings (``blind``) and
writes the speed table and a first metrics pass (``analyze``). It is a plan, a driver and a post-run builder: never a second queue,
runner, compiler or history. Nothing in this package prints or stores prompt text outside the private run folder.
"""
