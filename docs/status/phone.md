# Status: phone

Part of `STATUS.md`; the rules in its "Keeping this file true" cover this file.

**Phone** (`docs/Subsystems/ReviewGateway/REVIEW_GATEWAY.md`, `docs/runbooks/review_gateway.md`)

- Self-hosted review gateway (Proxmox, Tailscale, outbound-only PC sync, keepers to Immich) is deployed and in use; last recorded deploy `1127ce623` (staging and production, 2026-12-22). The Operator Site (`docs/runbooks/stablenew_operator_site.md`) is to
  retire.
- Review, Lanes, Create (packs, clips, recipes, movements, Learning tests, AI help), Queue and rating; requests wait for an away PC. Queueing is on per phone by default with no quota. The AI buttons say whether the AI would answer, and an answer outlives its sheet (REVIEW_GATEWAY 20). Motion ideas follow saved and kept phrases (section 26).
- The phone makes a Storyboard from a picture or clip (nothing is queued) and branches a take. Do ▾ continues or redoes selected clips (BATCH-CONTINUE, REVIEW_GATEWAY 54). Batch motion lines (65). Run again replays or varies an image job (PHONE-RERUN, 55). Not tried on a phone.
- Make a clip's About this engine sheet shows an engine's state, warnings, length, last 10 results and ratings, and offers Align on the Follow engine (PHONE-ENGINE, REVIEW_GATEWAY 60).
- Many phone features had hermetic and headless-browser tests only at merge; the gateway document records which.
- Update and restart of the live checkout (desktop and phone) has not yet updated the owner's real checkout.
