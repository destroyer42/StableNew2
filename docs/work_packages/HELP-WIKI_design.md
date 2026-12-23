# HELP-WIKI: one source for hover help, phone info and the wiki

Status: open

Goal: every setting and idea is explained where it is used, on the PC and the phone, and in one wiki that people and programs
can read. Survey (1), design (2), worked examples (3), build plan (4), owner's decisions (5). Surveyed at `f567d1728`.

## 1. Survey

### 1.1 How it was counted

- **PC:** a syntax-tree scan of `src/gui` and `src/gui_v2` for places that create a control: 592 settings (entry, list, tick,
  slider) and 783 buttons, with 251 calls that attach a tooltip or setting help. A control made in a loop counts once.
- **Phone:** 137 places in `static/` that make an input, and 66 settings the PC describes to the phone with `entry()` in
  `src/app/phone_control/`: 24 carry a `help` text, 42 do not. Several of the 24 only say what "blank" does.
- **Help that exists:** 130 texts in `stage_setting_help_v2.py` (base 12, txt2img 17, img2img 7, upscale 11, ADetailer 25, SVD 27,
  video workflow 20, movie clips 11), 7 panels in `workflow_guidance_v2.py`, 6 overviews in `tab_overview_panel_v2.py`. The
  header's "Help Mode" button unfolds these panels; there is no help place.
- **What is needed** was judged from the names on the screen. The tables name every item, so a text package can start from them.

### 1.2 Is the present help true?

Checked against code: base, ADetailer, finishing. Each text package checks its own screens.

| Text | Finding |
|---|---|
| CFG "around 5-9", Steps "around 20-35" as a common safe range (base; CFG and steps reused by ADetailer) | Wrong for few-step models: the app's own recipes (`evidence_baseline.py`) use CFG 1 to 2 and 4 to 12 steps, and say ordinary settings burn the picture |
| Deflicker pass: "It has not run here" (`comfy_finishing_passes.py`) | Out of date: measured on 22 December 2026 |
| ADetailer "Denoising" | True, but names no value. The card starts at 0.32 (0.30 for several faces), yet in the test 0.35 repaired nothing and 0.5 did |
| Clip upscale: "about 10 min more" (`video_workflow_finish_panel_v2.py`) | Out of date: now measured at 137 to 143 s for SeedVR2 and 14 to 21 s for RelayVSR, 81 frames |
| Shift | Not a setting on either screen: each video workflow fixes it. It needs a short idea page, no hover |
| SVI | Only the name of an experimental engine. It belongs on the engine page |

### 1.3 By screen

PC columns are settings / buttons / tooltip calls. "Has" is the number of help texts (dictionary keys, else tooltip calls).

| Screen | PC | Has | Needs a hover text | n | Needs a page |
|---|---|---|---|---|---|
| Generate, stage cards | 69/28/60 | 47 | Packs × Models; Queue-only execution; Global Positive; Global Negative; Save as Custom; Update Custom; Favorite for this model; Text and LoRAs; Use saved recipes; Add recipe text and LoRAs | 10 | Model families; CFG and steps; Hires fix; Refiner; Upscale; Profiles |
| ADetailer card | 10/2/12 | 25 | Face Handling; Edit Profile; Reset to suggested; Save as App Default | 4 | ADetailer; ADetailer denoise |
| Pose and ControlNet | 21/17/5 | 5 | Unit type; Weight; Start and end; Control mode; Resize; Use recommended; Map type; Make pose set; InstantID | 9 | ControlNet; InstantID |
| Prompt packs, matrix, AI | 35/70/13 | 13 | Chunk Warn; Bucket diagnostics; Style Consistency LoRA; Prompt Optimizer; Adapt for Target; Words for a Model; Matrix mode; Matrix limit; Sample seed; Insert Trigger Words; LoRA strength; Quick goals; Suggest variety | 13 | Prompt packs; Matrix; LoRA strength; AI Assist |
| Recipes | 8/21/0 | 0 | Use in Video; Check; Revert; Advanced helper LoRAs; No longer used by this form | 5 | Recipes |
| Video Workflow | 88/99/36 | 20 | Show experimental; Smoothing method; Factor; Upscale; RelayVSR detail; Deflicker; Deflicker direction; Deflicker strength; Deflicker threshold; Loop; Trim; Likeness strength; Follow strength; When following starts; When following ends; Pose cache; Join blend; When the driver runs out; Avoid; Helper LoRA strength; Vary | 21 | Which engine to use; Finishing; Deflicker; Smoothing; Clip upscale; Continue; Helper LoRAs; Shift |
| SVD | 14/11/16 | 27 | Clear Loaded Cache | 1 | SVD |
| Movie Clips | 16/13/10 | 11 | Set for Selected | 1 | Movie Clips |
| Storyboard | 21/34/13 | 13 | Parallel; Sequential; Takes; Export cut | 4 | Storyboards |
| Motion | 35/57/0 | 0 | Action window; Frame rate of the saved clip; Corresponding points; Suggest alignment; Mirror; Start pose; Subjects; Good for motion driving; Requested motion achieved; Longest clip; Preview Conditioning | 11 | Motion Library; Align Motion; Driving video |
| Review, re-work | 53/110/30 | 30 | Re-work; Lane; Hold; Retain and Discard; Write rating to file; Extend Canvas; Edit Mask; Smart Review; Face triage tier; ADetailer outcome; Rescue of a custom reason | 11 | Review and lanes; Re-work |
| Photo Optimize | 47/21/5 | 5 | Interrogate; Geometry; Positive mode; Negative mode; Max photos per job; Restore Previous Baseline; Selected candidate | 7 | Photo Optimize |
| Learning, evidence, characters | 90/124/11 | 11 | Variable Under Test; Images per Variant; Test Mode; Fixed strength; When I apply; Tier; Close Experiment; Clone as New; Compatibility Probe; What Should I Test Next; Today's Ten | 11 | Learning; Model evidence; Characters |
| Video evaluation | 17/26/0 | 0 | Suite; Baseline (A); Preferred arm; Build report | 4 | Comparing clips |
| Queue, History, Preview | 13/47/27 | 27 | Auto-run queue; Replay Job; Iterate; Re-run with tweaks; Explain Job; Compare with Parent | 6 | Queue and replay |
| Analytics | 7/1/0 | 0 | Warm/cold; Host RAM | 2 | Analytics |
| Settings, status, phone link | 48/102/13 | 13 | Image backend; Add required flags; Video runtime; Autostart WebUI; NSFW; Health Checks; Readiness; Crash Bundle; Queueing on/off; Update on/off; Extend 8 hours; Stop sharing output | 12 | Forge and ComfyUI; Phone link |
| **Total** | **592/783/251** | **247** | | **132** | **40 pages** |

The rest, very roughly 1,000 of 1,375 places, needs nothing: Close, Browse, Refresh and names that say it all. (Places and texts
are not the same unit, so this is a size, not a count.)

On the phone "Has" is a sentence beside the control. The pages are the same as the PC's.

| Phone screen | Inputs | Has | Needs an info button | n |
|---|---|---|---|---|
| Create, prompt packs | 13 | 7 | Sampler; Scheduler; VAE; CFG; Face strength; Keypoints strength; Keypoints start and end; Own words; Variations; Global prompts | 10 |
| Make a clip | 25 | 1 | Engine; Length; Motion preset; Negative prompt; Helpers; LTX LoRA; End picture; Vary; Show experimental | 9 |
| Finishing | 6 | 1 | Smooth playback; Smoothing method; Smoothing factor; Upscale; RelayVSR detail; Deflicker; Deflicker direction; Deflicker strength; Deflicker threshold | 9 |
| Continue, run again | 18 | 4 | Start from; Moment; Start in the movement; Extras; More motion; Less motion | 6 |
| Movements: follow, harvest, line up | 5 | 8 | Movement digest; Frame at; Line up; Whole movement; Join blend; Pose cache | 6 |
| Recipes | 13 | 0 | Extra LoRA; LoRA strength; Revision; Favorite | 4 |
| Review, lanes, compare, keepers, batch | 14 | 0 | Lane; Re-work; Delete reasons; Pick the keepers; Clip group best | 5 |
| To Rate | 7 | 0 | Why this is asked; Draw | 2 |
| Learning | 2 | 0 | Learned; Apply; Test this | 3 |
| Characters, pose set | 2 | 0 | Gate; Hidden pictures; Coach | 3 |
| Queue, status, update | 2 | 0 | Run next; Cancel waiting; Update the PC | 3 |
| Upload | 1 | 0 | Purpose of the upload | 1 |
| Analytics | 2 | 0 | Warm/cold | 1 |
| AI help, prompt edit, face match | 3 | 3 | Ask the AI; Prompt edit mode; Face match | 3 |
| Settings, pairing | 7 | 8 | (none: its notes are the phone's best help) | 0 |
| Shared pieces (fields, LoRA picker, lists) | 17 | 0 | (counted where they are used) | 0 |
| **Total** | **137** | **32** | | **65** |

### 1.4 The first thirty

Ranked by how likely a person is stuck: names that explain nothing, then costs and ways to spoil a result, then features easy to miss.

1. Deflicker, with its three settings
2. CFG
3. Denoise (ADetailer, img2img, hires, upscale)
4. Smooth playback, RIFE and FILM
5. LoRA strength
6. Which video engine to use, with SVI
7. Steps, for ordinary and few-step models
8. SeedVR2 and RelayVSR upscale
9. Helper LoRAs, high and low
10. InstantID face and keypoints strength
11. ControlNet weight, start and end
12. Sampler and scheduler
13. Hires fix
14. Follow strength and Likeness strength
15. When following starts and ends
16. Line up / Align Motion
17. Clip length: memory, time, drift
18. Continue: moment and extras
19. End picture
20. Negative prompt, and where it has no effect
21. Refiner
22. ADetailer confidence, padding, mask blur
23. Matrix: mode, limit, sample seed
24. Own words for a model
25. Lanes, Hold and Re-work
26. Motion presets
27. Learning: Variable Under Test, Apply
28. Replay, Iterate and Re-run with tweaks
29. Forge and ComfyUI: which one makes the picture
30. Shift (idea page)

## 2. Design

### 2.1 Decisions at a glance

| Question | Decision and reason | Rejected |
|---|---|---|
| Source | One Markdown file per page in `help/<area>/` with a YAML header; written by hand, shown by GitHub | Python dictionaries need a programmer; one JSON file makes every change collide |
| Size | One page per thing; its small settings are rows in the same file. About 45 pages | One file per control: over 300 |
| Link to code | Code names the help id (`"video.deflicker"`), so moving code breaks no page | File or class names in the page |
| Known facts | Default, range, choices and engines come from Python by name (2.3) | Typed again |
| PC | The existing tooltip, plus F1 and a Help window in Tk | A web view: new dependency |
| Phone | Generated script files, shipped with the site | Sent by the PC: gone when the PC is away |
| Search | Words in name, aliases and `what`, in memory | A search library |
| Upkeep | Tests in the normal suite and a gap list that may only shrink | A reminder in a guide |

### 2.2 The file

Areas: `image`, `faces`, `prompts`, `video`, `motion`, `review`, `learning`, `queue`, `engines`, `app`. `help/README.md` holds the
writing rules (2.9) and a generated index: the front page on GitHub.

| Field | Meaning |
|---|---|
| `id`, `name` * | Stable `area.thing(.setting)`, never reused; the name shown on the screen |
| `what` * | One line, at most 160 characters |
| `when`, `cost` * | When to use it and when not; what it costs or changes. Without a source: "Time: not measured." |
| `good`, `good_range` | Trusted settings in words; `[low, high]` inside the code's range |
| `watch_out`, `aliases` | What can go wrong; other words people search for |
| `facts` | Name of the fact in code |
| `measured` | `value`, `how`, `date`; needed for any time or percentage in `what` or `cost` |
| `settings` | Rows with the fields above; only `id`, `name` and `what` are required |
| `phone_keys` | Keys of settings the PC describes to the phone, so they find their help without new phone code |
| `where`, `checked` * | Where it is in the app; the date someone last compared the page with the app |
| `related`, `links` | Other ids; outside pages with `title` and `url` |
| `draft` | An old text moved over unchanged; the loader then lifts the length limits |

`*` = required. Below the header comes an optional longer text with only `##` headings, paragraphs, `-` lists, bold and links. The
loader turns it into plain blocks, so no screen needs a Markdown library and the phone writes no markup. Dates are quoted, or
YAML makes them date values. The schema, `docs/schemas/stablenew.help-page.v1.json`:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$ref": "#/$defs/page",
  "$defs": {
    "id": {"type": "string", "pattern": "^[a-z]+(\\.[a-z0-9_]+){1,3}$"},
    "line": {"type": "string", "minLength": 1, "maxLength": 160},
    "text": {"type": "string", "minLength": 1, "maxLength": 400},
    "day": {"type": "string", "pattern": "^20\\d\\d-\\d\\d-\\d\\d$"},
    "keys": {"type": "array", "items": {"type": "string"}, "uniqueItems": true},
    "entry": {
      "type": "object", "required": ["id", "name", "what"],
      "properties": {
        "id": {"$ref": "#/$defs/id"}, "name": {"$ref": "#/$defs/line"}, "what": {"$ref": "#/$defs/line"},
        "when": {"$ref": "#/$defs/text"}, "cost": {"$ref": "#/$defs/text"}, "good": {"$ref": "#/$defs/text"},
        "watch_out": {"$ref": "#/$defs/text"}, "facts": {"type": "string"}, "phone_keys": {"$ref": "#/$defs/keys"},
        "good_range": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
        "measured": {"type": "array", "items": {
          "type": "object", "additionalProperties": false, "required": ["value", "how", "date"],
          "properties": {"value": {"$ref": "#/$defs/line"}, "how": {"$ref": "#/$defs/text"}, "date": {"$ref": "#/$defs/day"}}}}
      }
    },
    "page": {
      "$ref": "#/$defs/entry", "unevaluatedProperties": false, "required": ["when", "cost", "where", "checked"],
      "properties": {
        "aliases": {"$ref": "#/$defs/keys"}, "where": {"$ref": "#/$defs/text"}, "checked": {"$ref": "#/$defs/day"},
        "draft": {"type": "boolean"}, "related": {"type": "array", "items": {"$ref": "#/$defs/id"}},
        "settings": {"type": "array", "items": {"$ref": "#/$defs/entry", "unevaluatedProperties": false}},
        "links": {"type": "array", "items": {
          "type": "object", "additionalProperties": false, "required": ["title", "url"],
          "properties": {"title": {"$ref": "#/$defs/line"}, "url": {"type": "string", "pattern": "^https://"}}}}
      }
    }
  }
}
```

### 2.3 Facts from code

`src/help_wiki/facts.py` maps a fact name to a function that returns default, range, step, choices and engines from the tables that
exist: `finishing_controls.py`, `site_create_settings.NUMBERS`, `adetailer_profiles.suggested_profile`, the video workflow catalog.
Where only a PC card knows its limits (the ADetailer sliders), HW-3 moves them to a table without Tk that the card reads too. The
display adds "Default 1. From 0 to 100."

**Measured numbers** stay in the page, with how and when. A text never promises more than was measured: it names clip length and size.

### 2.4 PC

- `src/help_wiki/` (no Tk) loads the pages on first use. A broken page is logged and left out; the app still starts.
- `attach_help(widget, "video.deflicker")` joins `what`, `when`, `good`, `cost`, `watch_out` and the fact line and gives that to the
  existing `attach_tooltip`. Look, delay and place do not change.
- **Moving the 130 texts:** each becomes a page or a row with `draft: true` and the old text whole in `what`, shown without a fact
  line. A test compares every shown text with the old one. The text packages then rewrite the drafts.
- **"More":** a hover closes when the pointer leaves the control, so a link in it cannot be clicked. When a page has more to say, the
  last line is "F1: more"; F1 opens the page of the control under the pointer, else of the focused one. Rejected: a tooltip that
  stays open, as it covers the next control.
- **Help window:** an ordinary window with search, areas and the page, opened by a "Help" button in the header or F1. "Help Mode"
  becomes a tick inside it. Related pages open there, with Back; outside links open in the browser.

### 2.5 Phone

- **Button:** `core/helpinfo.js` gives `info(id)`: the kit's `info` icon with a 44 px touch area, named "About Deflicker", or nothing
  for an unknown id. It stands beside the label, never inside it: inside a tick's label a tap would also change the tick.
- **Sheet:** name, the hover's words, "Read more". It opens over the form, as "About this engine" does, and closing it leaves the
  form as it was. `field()`, `tickBox()` and the shared `core.setting` row take an optional help id.
- **Help place:** a row "Help" under More: search, areas, pages. Each page has an address, so Back works.
- **Content:** `python tools/help_wiki.py build` writes `static/help/<area>.js` and an index. They are committed, because the deploy
  check compares the running page with a commit's static files. One file per area keeps side-by-side text packages apart. As
  static files they are behind the login and in the offline shell without extra work. About 45 pages at 2 to 3 KB is near 130 KB,
  on 1.4 MB today.
- **Different versions:** the phone shows the help of its gateway. A setting from a newer PC that this gateway does not know shows
  the PC's own `help` line and no button. If the form has a range or default from the PC, the sheet uses that, not the built-in one.

### 2.6 Reading it as a wiki

Both screens draw the same blocks: what, when, good settings, cost, watch out, settings, longer text, where, related, outside links,
"Checked 23 December 2026". GitHub shows the header as a table with the text below it: plain, but readable. Rejected: a generated
copy for GitHub, which would go stale.

### 2.7 Keeping it true

`tests/help_wiki/`, without network or display:

| Check | Fails when |
|---|---|
| Schema | A page breaks it, an id is used twice, a related id or fact does not exist |
| New control | A PC setting (by the scan of 1.1) or phone input has no help id and is not in the gap list. Buttons are not included |
| New feature | A tab, phone screen, finishing pass, video workflow or stage has no page and is not in the gap list |
| Dead entry | No code uses an id, and it is not an idea page (`where` starts with "Everywhere") |
| Range, numbers | `good_range` lies outside the code's range; a time or percentage has no `measured` |
| Built files | The phone files differ from a fresh build |
| Size, privacy | A page is over 4 KB or all are over 250 KB; a page holds a drive letter, home folder, e-mail address or job id |

**Gap list:** `help/gaps.json` starts with today's gaps. Compared with the merge base, as `doc_budget.py` does, a line may go but
never come. A control whose name says it all gets `none` with a short reason there; only that part may grow, in sight of the reviewer.

**Outside links:** pull requests check only the form of an address. `tools/help_wiki.py links` asks the sites, in a weekly workflow
that no pull request waits for.

**Package rule:** "A new or changed setting or feature changes its page in `help/` in the same pull request; run
`python tools/help_wiki.py build`." **Template,** under Focused validation: "Help pages: <ids | N/A>".

**Documentation budget:** `docs/` is for builders and keeps its budget. `help/` is part of the product and has the caps above.
Builder text does not go there. It is public: tools and settings only, no reports by path, people or descriptions of pictures.

### 2.8 Machine readable

`src/help_wiki` gives `get(id)`, `find(words)` and `as_dict(id)`. AI Assist can later answer "what is this?" by looking the page up
and showing its text with the page's name. A local model may shorten it but add no number; with no page, it says so.

### 2.9 Writing rules

1. Start with what a person sees: "Reduces flicker", not "Applies optical flow".
2. Plain words, short sentences. A technical word is explained once, on its own page.
3. `when` starts with the problem: "Turn this on when ...", and says when not to.
4. Say what gets better and what gets worse together, as the ADetailer texts do: "Raise it to ..., lower it if ...".
5. No number without a source. "Not measured" is a good answer.
6. Do not repeat a default or limit; the fact line shows it.
7. Say first when a setting acts differently per model. Say what "experimental" means for the reader.

## 3. Worked examples

### 3.1 `help/video/deflicker.md`

```yaml
---
id: video.deflicker
name: Deflicker
aliases: [flicker, flickering, brightness jumps]
what: Reduces quick changes in brightness from one frame to the next in a finished clip.
when: Turn this on when a clip flickers. Leave it off for a clip that looks steady; there it only costs time.
good: Start with the defaults. Raise the strength only when flicker is still visible.
cost: Added 8 to 13 seconds to clips of 81 frames. In one test it reduced strong flicker by about 40%, not all of it.
watch_out: It can soften fine detail. It does not repair a dark clip.
facts: finishing.deflicker
measured:
  - value: 8 to 13 seconds
    how: Two clips of 81 frames, 480x832 and 624x624, one pass each. Longer or larger clips were not measured.
    date: "2026-12-22"
  - value: about 40% less flicker
    how: Change in brightness between frames, on one clip with flicker added on purpose. Real flicker was not measured.
    date: "2026-12-22"
settings:
  - id: video.deflicker.strength
    name: Deflicker strength
    what: How strongly each frame follows its neighbours. Higher removes more flicker and softens more fine detail.
    facts: finishing.deflicker_strength
    phone_keys: [deflicker_strength]
  - id: video.deflicker.threshold
    name: Deflicker threshold
    what: Bigger changes than this count as real movement and are smoothed less. At 0 every change is smoothed alike.
    facts: finishing.deflicker_threshold
    phone_keys: [deflicker_threshold]
  - id: video.deflicker.direction
    name: Deflicker direction
    what: Both ways follows movement better. Forward only is faster but can trail behind it. Automatic is both ways.
    facts: finishing.deflicker_direction
    phone_keys: [deflicker_direction]
phone_keys: [deflicker]
where: "PC: Video Workflow, Finish. Phone: Make a clip, finishing choices."
related: [video.finishing, video.smoothing, video.clip_upscale]
links:
  - title: The Deflicker node in ComfyUI (source code)
    url: https://github.com/Comfy-Org/ComfyUI/blob/master/comfy_extras/nodes_video_deflicker.py
checked: "2026-12-23"
---
```

```markdown
## What to expect

Flicker is a fast jump in brightness. Deflicker follows the movement in the clip and evens the brightness out along it. On one
ordinary clip, the versions with and without it were rated equal.

## If it does not help

- The jump may be a change of shape, not of brightness. Try a new seed or another engine.
- Upscaling is no cure: neither RelayVSR nor SeedVR2 removed the flicker in the same test.
```

The hover and the phone sheet are `what`, `when`, `good`, `cost` and `watch_out` in that order, then "Default: off."

### 3.2 `help/faces/adetailer-denoise.md`

```yaml
---
id: faces.adetailer.denoise
name: Denoising
aliases: [ADetailer denoise, face denoise, denoising strength]
what: How strongly ADetailer redraws the face or hand it found. Low keeps the original, high makes a new one.
when: Raise it when a face or hand is still broken after the pass. Lower it when the person no longer looks like themselves.
good: About 0.5 to repair a face. The card starts lower, which is gentle but may repair nothing.
good_range: [0.5, 0.5]
cost: The higher it is, the more the face can change. The face pass adds about 8 seconds.
watch_out: From 0.65 it did harm in the test. The hand pass repaired no fingers at 0.25 or 0.40.
measured:
  - value: 0.5 repaired 6 of 6 small faces and 5 of 6 large ones; 0.2 and 0.35 repaired none
    how: SDXL pictures with the face_yolov8n finder. Nothing between 0.35 and 0.5 was tested.
    date: "2026-12-02"
  - value: about 8 seconds
    how: The same test, one face pass per picture.
    date: "2026-12-02"
facts: adetailer.denoise
where: "PC: Generate, ADetailer card, Face Pass and Hand Pass."
related: [faces.adetailer, faces.adetailer.confidence, image.denoise]
links:
  - title: ADetailer, the original project
    url: https://github.com/Bing-su/adetailer
checked: "2026-12-23"
---
```

```markdown
## How to find your value

- Keep the seed and change only this setting.
- The face is good but looks like someone else: go down.
- The eyes or teeth are still wrong: go up by 0.05. If that does not help, look at Confidence; the face may not be found.

## With a character

With "Character LoRA" on, StableNew uses 0.30 for the face unless you chose a value yourself. That value was not part of the test.
```

## 4. Build plan

S is a short session, M a normal one, L close to a full one.

| Package | What and where | Size | Waits on | Done when |
|---|---|---|---|---|
| HW-1 Source and Finishing | Loader, schema, facts, `build`, all checks of 2.7 except new control, new feature and dead entry; pages for finishing, Deflicker, smoothing, clip upscale. `src/help_wiki/`, `help/`, `tools/help_wiki.py`, `static/help/`, `core/helpinfo.js`, `finishing.js`, `video_workflow_finish_panel_v2.py`; `help/` in `NON_DOC_TREES` and the static line caps | L | nothing | Deflicker shows the same words as a hover on the PC and a sheet on the phone, also offline; a wrong range fails |
| HW-2 Gap list | The other three checks, `gaps.json`, package rule, template line, weekly link workflow. `tests/help_wiki/`, `.github/` | M | HW-1 | A new setting without help fails; the list cannot grow |
| HW-3 PC texts moved | 130 texts to drafts; `_attach_setting_help` takes an id; ADetailer limits in a table. `help_text/`, `stage_cards_v2/`, base panel, SVD, movie clips and video tabs | L | HW-1 | Every hover unchanged; the dictionaries are gone |
| HW-4 PC Help window | Window, search, F1, header button. New `help_window_v2.py`, `tooltip.py`, `main_window_v2.py` | M | HW-1 | F1 on Deflicker opens its page; Back, search and links work |
| HW-5 Phone buttons | Help ids in all forms. `core/controls.js`, `features/clips/`, `create/`, `recipes/`, `harvest/`, `follow/` | M | HW-1 | Every item of the phone table with a page has a button; the form is unchanged after closing |
| HW-6 Phone Help place | New `features/help/`, `core/labels/help.js` | M | HW-1 | Search finds "flicker", also offline |
| T-1 Video | `help/video/`: engines, length, Continue, helpers, end picture, shift | M | HW-3 | Its items of the first thirty are no drafts (so for every T package) |
| T-2 Image | `help/image/`: families, CFG, steps, sampler, denoise, hires, refiner, upscale, profiles | M | HW-3 | CFG and steps are right for few-step models |
| T-3 Faces | `help/faces/`: ADetailer, InstantID, ControlNet, characters | M | HW-3 | as T-1 |
| T-4 Prompts | `help/prompts/`: packs, matrix, own words, LoRA strength, AI Assist, recipes | S | HW-1 | as T-1 |
| T-5 Motion | `help/motion/`: library, driving video, align, harvest, presets, storyboards, movie clips | M | HW-3 | as T-1 |
| T-6 Review, Learning | `help/review/`, `help/learning/`: lanes, re-work, To Rate, Photo Optimize, evidence | M | HW-1 | as T-1 |
| T-7 Queue, engines, app | `help/queue/`, `engines/`, `app/`: replay, Forge and ComfyUI, settings, phone link, analytics | S | HW-1 | as T-1 |
| HW-7 AI Assist | "What is this?" in `src/ai_assist/` | M | HW-4, T-1, T-2 | An answer names its page; an unknown word gets no invented answer |

- **Side by side:** after HW-1, HW-2 to HW-6, T-4, T-6 and T-7 can run together; after HW-3, T-1, T-2, T-3 and T-5. The one shared
  file is `gaps.json`: each package removes only its own lines.
- **Text packages** add the missing ids to the controls they explain and check the old text against the code. Measured numbers come
  from the separate facts report, always with test and date.
- **Order of worth:** HW-1, HW-5, HW-3, T-1, T-2.

## 5. For the owner to decide

| # | Question | Recommendation |
|---|---|---|
| 1 | May a pull request fail because a new setting has no help? | Yes, for settings and features; not for buttons |
| 2 | May `help/` stay outside the documentation budget, with its own cap of 250 KB? | Yes: it is part of the product |
| 3 | May "Help Mode" in the header become "Help", with the old switch inside the window? | Yes: two help buttons would confuse |

## 6. Limits of this survey

Screens were read from code, not looked at while running. Hovers outside base, ADetailer and finishing were not checked for truth.
"Stuck without help" is a judgement. Deflicker's three settings are described from the node's own source; only the defaults were measured.
