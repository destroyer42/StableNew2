# DETACH-VIEWER: a detached media window that stays open

Status: closed

Owner request 2026-11-28: detaching a picture to see it at a better size should not have to be repeated for every picture.
The detached window stays until the operator closes it, follows whatever is selected, and offers Previous / Next and the
rating controls underneath the picture.

Execution class: Standard (GUI presentation; no queue, runner, record or schema change).
Model recommendation: Claude Code Sonnet 5.5, high (Codex: GPT-5.5, high).
Controller Surface Assessment: no controller or coordinator file is changed.
Token-Efficient Validation Plan: `tests/gui_v2/test_detached_viewer.py` while building; then `tests/gui_v2`, the ratchets,
code map, controller surface, PR gate and `tests/system` + `tests/tools` once, without the app-booting journeys.

## Cause

`MediaInspector.set_media` docked, which destroys the window, whenever the path changed. Clearing the selection did the
same. Job History also used two inspectors (image, clip), so changing kind hid the one whose window was open.

## Behaviour

- Only the operator closes the window: its close button, Esc, **Return to dock** (in the window or the panel). Closing
  the panel or the application closes it. One window per inspector; **Detach** again brings it forward.
- A new selection loads into the open window. Position, size and maximised state are untouched. Fit / 100% / zoom carries
  over while detached; docked selections still reset to Fit. A cleared or hidden selection shows a placeholder.
- The old clip is stopped before the next item loads.
- Existing rules still apply: content visibility wins over **Show media**; switching away from the owning tab blanks the
  window ("Workspace hidden") until the tab is shown again; **Show media** still resets to its default per selection.

## Host interface

`MediaInspector.set_viewer_host(navigator=..., rating_controls=...)`; both optional.

- `ViewerNavigator(position, select)` (`view_contracts/media_inspector_contract.py`): the host's list as
  `(index, count)` plus "select this entry". The list stays the selection authority. It gives **Previous** / **Next**,
  Left / Right, and translucent edge arrows on hover (a click changes the item; a drag still pans). All are disabled or
  absent at the ends; there is no wrap-around.
- `rating_controls(strip)` (`widgets/media_viewer_controls.ViewerStrip`): `mirror(button)` and `radios(...)` invoke the
  host's own control and copy its enabled state; `key(...)` binds the host's shortcut on the window. There is no second
  rating path, and advance-after-rating is whatever the host already does.

The window re-reads the host's position and rating state every 200 ms while open.

## Panels

| Panel | Stays open | Previous / Next, arrows | Rating row under the picture |
| --- | --- | --- | --- |
| Learning > Discovered Outputs | yes | item table | 1★-5★, Clear (no auto-advance) |
| Learning result review (rate / compare) | yes | image list of the variant | 1-5, Save & Next, Save Rating, Discard Draft |
| Learning > Staged Curation | yes | candidate table | Reject, Hold, To Refine, To Face, To Upscale, Final Keep |
| Qualification Compare & Rate (each card) | yes | pairs / images | 1-5, Save & Next Pair |
| Review | yes | Images list | Retain (R), Discard (D), Re-work (W), Restore, rating, Save rating; R/D/W/U |
| Job History (and Browse All) | yes, across image and clip | history rows | none |
| SVD recent runs | yes | runs table | none |
| Video Workflow recent outputs | yes | outputs table | none |
| Motion Library | yes | clip table | none |
| Photo Optimize, selected candidate | yes | result list | none |
| Photo Optimize original; Pipeline Preview; Video Workflow source; Harvest Motion; Inspect & Improve; History Compare; Learning comparison cards | yes | none | none |

## Limits

- Not mirrored (still in the panel): Review's quality, subscores and notes; Learning's rating details, **Save All
  Drafts** and **Send Selected to Curation**; Staged Curation's reason tags and notes. A rating saved from the viewer
  uses whatever those fields hold.
- Learning's **Previous / Next** stay within the shown variant; **Save & Next** crosses variants as before.
- Qualification **Save & Next Pair** needs both cards rated, as in the panel; one window shows one card.
- The window is an ordinary window, not always-on-top: clicking the main window can cover it.
- Size and position are not remembered after the window is closed.
- Review's own **Compare** viewer is a separate window and is unchanged.
- Review's double-click-to-compare on the docked preview is lost after a Detach / dock cycle (older than this change).
- Not checked in the running application; see the pull request for the operator checklist.
