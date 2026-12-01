"""ADS-1: the face-only ADetailer fix-strength pilot, an operator-only harness.

Design: ``docs/work_packages/ADETAILER-STUDY_fix_strength_design.md``. Everything is kept in one study folder outside
the repository. Jobs go ``NJR -> JobService -> SQLite -> queue runner -> PipelineRunner.run_njr`` on the study's own
queue; nothing here calls a backend directly, writes Learning evidence or creates a preset. A GPU phase runs only
with the plan digest the operator approved.
"""
