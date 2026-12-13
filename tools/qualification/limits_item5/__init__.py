"""LIMITS-AUDIT item 5 re-baseline harness: the declared host against the V34, V35, I8 and Q8 limit records.

Plans the runs (digest-pinned), writes the inbox-routable ones as one idle-GPU batch, reads the results back and writes the
re-baseline report. Run with ``python -m tools.qualification.limits_item5 --dry-run``. See the package ``__main__``.
"""
