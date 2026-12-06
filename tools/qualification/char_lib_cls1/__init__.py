"""CHAR-LIB CL-S1 identity-screen harness: the frozen plan and its digest, the offline compile, the guarded run, the blind
sitting and the pass rule.

Qualification-only and operator-run (``docs/work_packages/CHAR-LIB_character_library_design.md`` section 3.7). It compiles every
job through the product path (PromptPack builder with the CL-0 identity units; Review's Klein edit builder) and runs them on
the existing queue, runner and ``PipelineRunner``; it is a plan, a driver and a post-run builder, never a second queue, runner
or compiler.
"""
