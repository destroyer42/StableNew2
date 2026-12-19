// PHONE-UX-01: the wording of the core shell, Review home, the run grid and the decide screen, a section per feature,
// by stable key. The phone tests read this file too: what stands between the two markers is strict JSON (double
// quotes, no comments, no trailing commas, no key twice). A {name} is filled in by t(). Another feature's wording
// moves here when its own package touches it.

export const LABELS =
  /* labels:begin */
  {
    "say": {
      "open": "Say what you want ✦", "title": "Say what you want",
      "placeholder": "e.g. make this a slow 5-second clip", "box": "What do you want done?",
      "about_picture": "The AI on the PC picks one action for this picture and suggests its settings. It does not see the picture. Nothing is queued until you do.",
      "about_clip": "The AI on the PC picks one action for this clip and suggests its settings. It does not see the clip. Nothing is queued until you do.",
      "ask": "Ask the AI", "empty": "Type what you want first.", "you_said": "You said: {said}",
      "none": "The phone can't do that from here.", "can": "It can:", "open_action": "Open {action}",
      "by": "From {by}{preview}.", "local": "the PC's AI", "remote": "the PC's remote AI", "preview": " (Preview)",
      "opened": "{action}: opened from what you said. Check it before you queue.",
      "use_words": "Use my words", "last": "Last answer ({age}) ▸",
      "no_settings_why": "No settings were suggested. {why}",
      "suggested": "Suggested from what you said. Tap the ones you want.",
      "use": "Use", "used": "Used", "kept": " (kept in range)",
      "retry": "Try with the uncensored model"
    },
    "core": {
      "app_title": "StableNew Review", "page_title": "{screen} · StableNew Review", "kit_page": "Component kit",
      "review": "Review", "cancel": "Close", "close": "Close", "try_again": "Try again", "batch": "Batch",
      "and": " and ", "show_more": "Show more",
      "reason": {
        "digest_mismatch": "the file changed on the PC",
        "unknown_item": "the PC no longer has this item",
        "revoked_device": "this phone was revoked",
        "not_granted": "not allowed",
        "invalid_record": "the PC rejected the request",
        "favorite_with_delete": "favorite and delete together",
        "archive_failed": "the PC could not move the file",
        "admission_refused": "the PC did not accept the action",
        "summary_changed": "the PC's summary changed",
        "action_unavailable": "the PC cannot do this for this picture",
        "prepare_required": "the summary expired; ask again",
        "already_decided": "it is already kept or deleted"
      },
      "section": {
        "pipeline": "Pipeline runs", "learning": "Learning runs", "reprocess": "Reprocess and rework",
        "video": "Movie clips", "testing": "Test runs", "other": "Other"
      },
      "to_review": "To review", "to_review_in": "To review: {section}",
      "just_now": "just now", "minutes_ago": "{n} min ago", "hours_ago": "{n} h ago",
      "minutes": "{n} min", "hours": "{n} h", "days": "{n} days",
      "update_available": "Update available{name}", "reload": "Reload",
      "not_allowed": "This phone is not allowed to review.",
      "offline": "Offline: could not reach the PC.", "unreachable": "Could not reach the PC.",
      "tab": { "create": "Create", "queue": "Queue", "more": "More" },
      "create_soon": "Running packs, clips and tests from here is coming soon.",
      "queue_soon": "Seeing and steering the PC's queue is coming soon.",
      "tabs": "Sections",
      "view": "View", "list": "List", "grid": "Grid", "thumbnail_size": "Thumbnail size",
      "smaller_thumbnails": "Smaller thumbnails", "larger_thumbnails": "Larger thumbnails",
      "show": "Show", "all": "All", "pictures": "Pictures", "clips": "Clips",
      "no_pictures": "No pictures here.", "no_clips": "No clips here.", "show_all": "Show all",
      "nothing_to_select": "Nothing to select", "selected": "{n} selected", "stop_selecting": "Stop selecting",
      "do": "Do", "do_with": "Do with {n} selected",
      "do_limit": "Actions take {max} at a time: the first {max} in screen order.", "applies": "{n} of {total}",
      "settings": "Settings", "unknown": "unknown",
      "repair_confirm": "The PC cannot be reached. Repair removes the saved app, so it will not open until the PC is back. Continue?",
      "pictures_saved": "Pictures saved on this phone: {count} ({mb} MB). Kept up to {days} days, at most {cap} MB.",
      "about": "About", "version": "Version {version} · commit {commit}",
      "saved": "The app is stored on this phone: it opens without a connection.",
      "not_saved_yet": "The app is not stored on this phone yet: it needs a connection to open.",
      "live_on": "Live updates: on", "live_off": "Live updates: fallback. This phone asks for changes on a timer.",
      "may_clear": "This phone may clear saved work under storage pressure. Install the app in Chrome to keep it.",
      "screen": {
        "title": "This screen", "size": "{width} × {height} CSS px", "ratio": "pixel ratio {ratio}",
        "safe": "safe area top {top}, bottom {bottom}", "installed": "installed app", "tab": "browser tab",
        "picture": "first picture {ms} ms", "no_picture": "first picture: open a run first",
        "copy": "Copy", "copied": "Copied", "not_copied": "Not copied: hold a line to select it"
      },
      "repair": "Repair", "repair_app": "Repair this app",
      "repair_explained": "Removes the saved copy of the app and fetches it again. Pairing, work saved on this phone and settings stay.",
      "not_saved": {
        "unknown_item": "the PC does not have this item",
        "not_granted": "this phone is not allowed to review",
        "idempotency_conflict": "it clashed with an earlier request",
        "not_an_image": "only pictures can be fixed",
        "too_many_pending": "too many requests from this phone are waiting",
        "already_decided": "it is already kept or deleted"
      },
      "unsent": "{n} saved on this phone", "lost": "Needs you: {n}", "undone": "Undone", "undo": "Undo",
      "request_lost": "Needs you: a request", "decision_lost": "Needs you: a decision",
      "choice": { "favorite": "Favorite", "keep": "Keep", "lane": "Lane", "delete": "Delete" },
      "was_not_saved": "Needs you: {choice}", "not_accepted": "the PC did not accept it",
      "dismiss": "Dismiss", "not_saved_title": "Needs you", "nothing_waiting": "Nothing is waiting.",
      "cancel_waiting": "Cancel waiting jobs",
      "stage": { "txt2img": "txt2img", "img2img": "img2img", "adetailer": "ADetailer", "upscale": "Upscale" },
      "stage_n": "stage {n}", "neither_kept": "Neither kept", "kept_both": "Kept both", "kept_all": "Kept all",
      "kept_names": "Kept {names}",
      "immich_waits": "Immich waits until it leaves {lane}",
      "keep_to_lane": "Deleted: Keep it to give it a lane", "lane_not_decided": " · not decided",
      "tag": {
        "face": "Face", "hands": "Hands", "anatomy": "Anatomy", "artifact": "Artifact", "prompt_miss": "Prompt miss",
        "needs_fix": "Needs fix"
      },
      "album": "album", "on_desk": "on the desk", "default_suffix": " (default)",
      "make_again": "Make again", "rework_desk": "Rework (on the desk)", "instead": "✚ {what} instead?",
      "at_most_reasons": "At most {max} reasons", "lane_for_item": "Lane for this item",
      "why_deleted": "Why it was deleted", "why_kept": "Why it was kept", "where_it_goes": "Where it goes",
      "back_lanes": "‹ Lanes", "back": "‹ Back", "why": "Why? +",
      "why_deleted_words": "Why it was deleted, in your words", "type_reason": "Type a reason…",
      "gallery_album": "Gallery album", "album_also": "It goes into its run's album as well, as always.",
      "new_album_name": "New album name", "new_album": "New album…",
      "bad_album_name": "A name of 1 to 80 characters, without / or \\.",
      "run_album_only": "Run album only", "add_album": "Add album",
      "immich_keeps": "Immich keeps it in the album it was added to",
      "reason_tags": "Reason tags", "at_most_at_once": "At most {max} at once", "apply_to": "Apply to {n}",
      "keep_n": "Keep {n}", "delete_n": "Delete {n}", "to_lane": "→ {lane}"
    },
    "inbox": {
      "tab": "Review",
      "kept": "{n} kept", "deleted": "{n} deleted", "in_rework": "{n} in rework", "in_lanes": "{n} in lanes",
      "delete_question": "Delete {n}?", "delete_archive": "The files go to the PC's archive.", "stay": " {list} stay.",
      "hidden_one": "This is the whole run: {n} of these is hidden by your filter.",
      "hidden_many": "This is the whole run: {n} of these are hidden by your filter.",
      "delete_button": "Delete {n}",
      "filter_label": "What to review", "review_n": "Review {n}", "review_all": "Review all ({n})",
      "chip": {
        "to_review": "to review", "kept": "kept", "favorite": "favorite", "deleted": "deleted", "rework": "in rework",
        "lanes": "in lanes", "pending": "sent", "applied": "done", "refused": "needs you"
      },
      "section_new": "{section}, {n} new", "section_todo": "{section}, {n} to review",
      "count_todo": "To review", "count_new": "New since opened",
      "nothing_yet": "Nothing to review yet. Items appear after the PC syncs.",
      "nothing_here": "Nothing here any more.",
      "held_state": "in a lane, not decided, {state}", "rework_state": "sent for rework",
      "undecided_state": "not decided", "versions": ", {n} versions", "selected_state": ", selected",
      "grid_todo": "To review ({n})", "grid_all": "All ({n})", "keep_rest": "Keep the rest ({n})",
      "delete_run": "Delete this run…", "hold_hint": "Press and hold a picture to select several.",
      "select": "Select", "select_all": "Select all", "select_undecided": "Select undecided", "nothing_selected": "Nothing selected",
      "lane_stays": "Items already in a lane stay there unless you choose one.",
      "run_changed": "This run has changed. Check the number and tap again.",
      "delete_menu": "Delete ▾", "keep_menu": "Keep ▾"
    },
    "triage": {
      "lane": "Lane", "a_lane": "a lane", "in_lane": "In {where} · not decided",
      "sent_for_rework": "Sent for rework", "which_to_keep": "Which to keep?",
      "no_original": "Not decided · original not found", "not_decided": "Not decided",
      "reprocess_result": "Reprocess result: which is better?", "rework_result": "Rework result: which is better?",
      "sending": " · saved on this phone", "waiting": " · sent", "refused": " needs you: {reason}",
      "no_reason": "no reason given", "not_saved": " needs you: {reason}", "not_accepted": "not accepted",
      "applied": " · done",
      "deleted_no_lane": "Deleted · Keep it to give it a lane", "still_loading": "Still loading",
      "swipe": { "keep": "KEEP", "delete": "DELETE", "favorite": "FAVORITE" },
      "delete": "Delete", "favorite_button": "★ Favorite", "favorite": "Favorite", "keep": "Keep",
      "load_failed": "This item could not be loaded.", "decide_unseen": "Decide without seeing it",
      "previous_item": "Previous item", "next_item": "Next item", "position": "{n} / {total}", "info": "More info", "more": "More", "full_size": "See it full size",
      "done_favorite": "★ Favorite", "done_keep": "Kept", "done_delete": "Deleted",
      "nothing_more": "Nothing more to review", "end_of_run": "End of this run",
      "summary_kept": "Kept: {n}", "summary_favorited": "Favorited: {n}", "summary_deleted": "Deleted: {n}",
      "summary_unsent": "Saved on this phone: {n}", "summary_refused": "Needs you: {n}",
      "summary_looking": "Looking for the next run…", "summary_next": "Review the next run", "summary_back": "Back to Review",
      "deleted": "Deleted", "kept": "Kept", "kept_favorite": "★ Kept", "clip_deleted_why": "Clip deleted · why?", "deleted_why": "Deleted · why?",
      "clip_kept_to": "Clip kept → {lane}", "kept_to": "Kept → {lane}",
      "why_not_others": "Why not the others? +", "why_not_other": "Why not the other? +",
      "ai_offer": "AI: {label}?", "ai_suggested": "Suggested by the AI",
      "close_chips": "Close the chips", "last_chips": "Chips for the last decision", "kept_for": "Kept for {what}",
      "place": {
        "rework": "Rework", "clip": "Make clip", "continue": "Continue", "again": "Again", "harvest": "Harvest"
      },
      "open": {
        "rework": "Fix ▸", "clip": "Make clip ▸", "continue": "Continue ▸", "again": "Again ▸", "harvest": "Harvest ▸"
      },
      "workflows": "Workflows", "place_open": "{place} ▸",
      "full_resolution": "Full resolution", "loading_full": "Loading full resolution…",
      "full_failed": "Could not load the full-resolution picture."
    },
    "kit": {
      "title": "Component kit", "tapped": "Tapped", "undo": "Undo", "put_back": "Put back", "close": "Close",
      "part": {
        "button": "Buttons", "chip": "Chips", "row": "Rows", "card": "Card", "tile": "Tiles", "decisions": "Decision bar",
        "segmented": "Segmented control", "status": "Status chips", "sheet": "Sheets", "snackbar": "Snackbar",
        "empty": "Empty state", "icons": "Icons"
      },
      "kind": {"plain": "Plain", "primary": "Primary", "keep": "Keep", "delete": "Delete", "favorite": "Favorite", "quiet": "Quiet"},
      "state": {"waiting": "Waiting", "running": "Running", "done": "Done", "failed": "Failed"},
      "view": {"list": "List", "grid": "Grid", "large": "Large"},
      "off": "Not available", "more": "More", "large": "Large button", "chip": "Choice", "chip_on": "Chosen",
      "chip_opens": "Opens a picker", "row": "A row", "row_opens": "A row that opens a sheet", "detail": "Second line of sample words",
      "card": "A card", "tile": "Picture", "tile_new": "New picture", "tile_chosen": "Chosen picture", "badge": "3",
      "open_half": "Half sheet", "open_full": "Full sheet", "open_fit": "Fitted sheet",
      "sheet_title": {"half": "Half-height sheet", "full": "Full-height sheet", "fit": "Fitted sheet"},
      "sheet_text": "Back, Escape or a tap outside closes this.", "field": "A field", "sheet_next": "Next sheet",
      "delete_sample": "Delete a sample", "deleted": "1 sample deleted",
      "empty": "Nothing here", "empty_text": "Sample pictures show up here.", "try_sample": "Try again"
    },
    "clips": {
      "suggested": "Suggested: {list}.",
      "not_set": "Not set: {list}.",
      "motion_only": "this PC takes only the motion words",
      "wait_suggested": "Wait for the PC's answer: the suggested prompts need it.",
      "helper_first": "choose the first helper to set this",
      "no_helper": "no helper is chosen there",
      "kind": "Kind",
      "line_prompt": "Prompt-driven: the scene can change, about 1.5 minutes.",
      "line_motion": "Motion-driven: holds the face and the place by following a movement, about 10 minutes.",
      "movement": "Movement", "movement_start": "Start in the movement (seconds)",
      "length": "Length", "movement_length": "Movement length",
      "no_movements": "The PC's Motion Library shows no movement to follow.",
      "movement_seconds": "{name} is {seconds} s long.", "choose_movement": "Choose a movement.",
      "bad_start": "Start in the movement at 0 seconds or later."
    },
    "rating": {
      "submit_title": "Submit ratings", "submit": "Submit",
      "submit_confirm": "Submit is final. The PC then records your answers. Submit now?"
    },
    "status": {
      "update_title": "Update the PC", "update": "Update", "after_job": "after the running job", "now": "now",
      "update_confirm": "Update the PC to {sha} and restart it {where}? Queued jobs resume after the restart. Nothing is installed."
    }
  }
  /* labels:end */;

// The label at a dotted key ("core.reason.unknown_item"), with each {name} filled from ``values``.
export function t(key, values = {}) {
  const text = key.split(".").reduce((node, part) => node[part], LABELS);
  return text.replace(/\{(\w+)\}/g, (whole, name) => (name in values ? values[name] : whole));
}
