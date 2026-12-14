# StableNew phone app redesign and recommended changes

Review of 12 December 2026. A dated record: [ROADMAP.md](../ROADMAP.md) has the current state.

The redesign keeps the app's fast core and rebuilds what surrounds it. One tap or swipe still decides a picture, the send queue still survives a lost signal, and the PC still checks every request before it uses the GPU. What changes: one decide screen for every kind of item, one request flow, one status language, a shared design system, and live updates in place of polling. The 33 numbered changes at the end are yours to pick from by number.

This is a design from a static read of the code, tests and design docs. Nothing was run, and I have not seen the app in a browser or on your phone. The last section lists what that leaves unchecked.

## What stays

These parts already work well, and every change below keeps them.

- **One action per decision.** A tap or a swipe decides. Reasons come after, never before.
- **A send queue you can trust.** Decisions are stored on the phone, retried with the same key, and can be undone for 8 seconds.
- **The PC checks before it works.** Every request gets the PC's own summary before anything is queued.
- **The picture comes first.** Tests hold the picture to at least three quarters of the screen height.
- **A tight security posture.** The app loads no outside scripts, puts text on screen safely, and the PC starts every sync.
- **Small modules and many tests.** 28 features plug into named slots under size caps, with 498 phone tests and 689 gateway tests.
- **Your standing choices.** Five tabs in their order, no build step, no framework, and warn but don't block.

## What gets in the way today

Seven root causes explain almost every rough edge I found.

| # | Root cause | What it looks like on the phone | Evidence in the code |
| --- | --- | --- | --- |
| 1 | No shared design system | Small targets, weak contrast, no pressed or focus feedback | Reason and lane chips are about 27 to 31 px, Close and More info about 24 px. Text on Keep is 2.85:1 and on primary buttons 2.81:1. No style file has a pressed, focus, motion or screen-size rule |
| 2 | The same job is done differently on each screen | You relearn every item screen | Delete is on the left in three places and on the right in three. Swipes decide on some item screens only. Stage pairs put seven buttons in one row |
| 3 | The middle band of the decide screen mixes two pictures | Chips for this picture's lanes sit above chips about the previous picture | One 64 px band holds both rows. Undo is a strip about 25 px tall in the home gesture zone |
| 4 | Plumbing shows through | Words describe the sync machinery, not your work | Six sync words, three header badges, two lists called waiting, a Settings screen with no settings, tabs that say “coming soon” |
| 5 | Confirmation does not match risk | Big batch actions run at once, with no way back | “Keep the rest” decides a whole run with no confirm and no Undo. Cancel sits beside Run next. Delete confirms use the blue primary style |
| 6 | The platform lags the interface | The phone shows old state and waits before it draws | The app asks for news every 20 s, 5 s in Queue and 60 s per list. Lists load whole. Decisions send only while the app is open. Offline review is planned but not built |
| 7 | Change is expensive | A wording fix breaks tests, and a new feature touches many files | 498 phone tests find elements by visible wording with no test hooks. A new phone feature is declared in at least nine places. The main gateway document is 251 KB against a 40 KB cap |

## Principles and targets

Eight rules drive every screen in the redesign.

1. **The picture is the screen.** Controls never cover it, and the stage keeps at least three quarters of the height.
2. **One thumb, bottom third.** Frequent actions sit at the bottom and are at least 56 px tall. Nothing tappable is under 44 px.
3. **One grammar everywhere.** Reject is on the left and keep is on the right, and a gesture means the same thing on every item screen.
4. **Decide first, explain after.** Reasons, lanes and notes never block the next picture.
5. **Undo in proportion to risk.** A risky action gets a longer Undo, not another question, in line with warn, don't block.
6. **One word per thing.** Three status words replace six, and each object has one name.
7. **Honest about the PC.** The app always says in plain words whether the PC has seen a decision or a request.
8. **Evolve, don't rewrite.** Every change fits the current modules, with no build step and no framework.

| Measure | Today | Target |
| --- | --- | --- |
| Taps to decide a picture | 1 | 1 |
| Tap size of a reason or lane chip | about 27 px | 44 px |
| Smallest tap target anywhere | about 24 px | 44 px |
| Label contrast on Keep and on primary buttons | 2.85:1 and 2.81:1 | at least 4.5:1 |
| Smallest text | 10.4 px | 12 px |
| Side of Delete | changes by screen | always left |
| Names for the first step of a request | 4 | 1 |
| Status words | 6 | 3, plus “Needs you” |
| How far the phone runs behind the PC | up to 20 s, and 60 s for lists | a few seconds |
| Calls to the gateway at start | about 15 to 20 (inferred) | 1, then a live stream |
| Time to the first picture | a 1 s goal that was never timed on a real phone | timed on your phone, under 1 s at home |

## The redesign

### The five tabs

The tab bar and its order stay as you set them, and what each tab holds gets clearer.

| Tab | Today | Redesigned |
| --- | --- | --- |
| Review | Two start buttons, folder rows, and rows for Lanes, Learned, Update and Settings | One start button with a filter, a “Needs you” strip, continue where you left off, folder rows |
| Lanes | The lanes and their items | The same content on the shared item layout |
| Create | Five feature buttons, hidden or “coming soon” when unavailable | A launchpad: every way to start work, recent requests, greyed cards that give the reason |
| Queue | PC jobs, with this phone's unanswered requests behind the last row | One activity list, from what needs you to what finished today |
| More | Mixed rows, and a Settings screen that holds only About and Repair | Three groups: Improve, PC and This phone, with real settings |

### The decide screen

Every item screen uses one layout of five zones, top to bottom.

&#91;embedded content: item screen · today and redesigned, to scale\]

Today one band carries chips about two different pictures. The redesign gives each its own zone and moves the arrows out of the decision row.

| Zone | Height | Holds |
| --- | --- | --- |
| Context strip | 44 px | Close, previous, “3 / 12” over a progress line, next, a status chip when something is unsent, Info, More |
| Stage | at least 75% | The picture or clip on true black, with nothing over it |
| Tray | 48 px | This picture only: the AI look chip first, then lane chips on one line that scrolls sideways |
| Decision bar | 60 px | Delete on the left, Favorite in the middle, Keep on the right |
| Last decision | 48 px | The previous picture only: its thumbnail, what you chose, reason chips, Undo with a countdown |

At 812 px of height the four control zones take 200 px, which leaves the stage just over 75%.

- **The app header leaves this screen.** That returns 48 px to the picture. The strip carries the count and the status.
- **Previous and next move to the strip.** The decision bar then holds only decisions, each about a third of the width.
- **The tray acts on this picture only.** A lane tap gets the same feedback and Undo as a decision.
- **The last decision bar replaces two things.** It takes over the second chip row and the thin Undo strip. Its space is always reserved, so buttons never move.
- **Reasons stay optional and after the fact.** The likeliest reasons show first, with the AI's guess in front, and the rest scroll sideways.
- **Info opens a half-height sheet from its own button.** A single tap on the picture does nothing, so the picture is never covered by accident.
- **Zoom happens in place.** Double tap or pinch zooms, and the full-size file loads only then.
- **The small picture shows at once.** The buttons stay off until the large one has loaded, as today.
- **A run ends on a summary.** It shows the counts, anything not yet sent, and the next run to review.

Gestures follow one rule: a swipe decides only when one item is on screen. Right keeps, left deletes, up favorites.

### Other item screens

Compare, pairs, groups and lane items take the same five zones and the same sides.

| Screen | Left, reject | Middle | Right, keep | Change from today |
| --- | --- | --- | --- | --- |
| Picture or clip | Delete | Favorite | Keep | The arrows leave the bar |
| Lane item | Delete | Favorite | Keep | Delete moves from right to left. The screen gains swipes, previous, next and Info |
| Rework compare | Neither | Original, Both | Rework | Neither moves from right to left. A swipe still flips between the two pictures |
| Stage pair | Neither | This, Both | Final | Seven buttons become four. Favorite becomes a tray chip. Swipes flip and no longer decide |
| Clip group | Delete | Best; Best, delete rest | Keep | The same sides as everywhere else, with the arrows in the strip |
| Clip review | Delete | Favorite | Keep | Rating chips say their state in words and grow to 44 px |

### Run grid and selection

The grid gets a visible Select button and safer batch actions. Long press still starts selection. “Keep the rest” and “Delete this run” each sit under one Undo, and the delete sheet uses the red style.

### Review home

Home answers one question: what should I look at now.

&#91;embedded content: Review home and Queue · redesigned layout\]

Both screens put what needs you above everything else. Queue, described further down, then follows the order you would act in.

- One start button, “Review all (N)”, with a filter for All, Pictures and Clips. The separate clips button goes.
- A “Needs you” strip appears only when something does: decisions not saved, warnings from the PC, tests to rate, an update.
- “Continue” reopens the run you left, at the picture you left.
- Folder rows stay. The Lanes row, Settings and Update leave home, since each has its own tab or group.
- Home draws at once from the last saved lists and then refreshes.

### Create

Create becomes the one place to start any work. Each way in is a short card that expands, as you asked for earlier.

- **From a picture or clip:** pick an item, then fix face or hands, edit the prompt, make or continue a clip, or run it again with changes.
- **Prompt packs, Movements, Learning tests and Recipes:** the cards that exist today.
- **Recent:** your last few requests, each ready to run again with changes.
- A card that cannot run is greyed with the reason. It is never hidden and never says “coming soon”.
- “Ask the AI for variations” moves onto the pack row. Today it sits at the bottom of the Edit words sheet, about nine taps from opening the app.

### One request flow

Every request to the PC uses the same three steps and the same names.

&#91;embedded content: request flow · three steps, one branch\]

With the PC away the check is skipped for one tap, and its warnings arrive under Needs you once the PC is back.

1. **Set up.** Options collapse to a one-line summary of what differs from last time.
2. **Check with the PC.** The PC answers with what will run, how many jobs, and any warnings.
3. **Queue.** One button named for the outcome: Queue, Queue 12, Save or Update.

When the PC is away, the check is replaced by “Queue for later”, one tap as you decided. The PC's warnings then show under “Needs you” when it returns.

### Queue

Queue becomes one list in the order you would act on it.

1. **The PC:** on, away or busy, with the running job and its Stop button. Stop still asks first.
2. **Needs you:** refused or unsaved items and PC warnings, each with its fix.
3. **From this phone:** requests the PC has not picked up yet.
4. **Up next on the PC:** waiting jobs with Run next and Cancel job.
5. **Done today:** finished jobs with Retry.

Cancel job stays one tap, moves away from Run next, and gets a short Undo. One status chip in the header replaces the three badges and opens this list.

### More and Settings

More is grouped by purpose, and Settings gains settings.

- **Improve:** Tests to rate, Learned.
- **PC:** Update the PC, About this engine.
- **This phone:** left-handed layout, vibration, Undo length, data saver and clip autoplay, text size, storage used, pairing and device details, About and Repair.

### Status words and names

Three words say where anything stands, and “Needs you” marks the exceptions.

| Today | Redesigned |
| --- | --- |
| unsent, sending | Saved on this phone |
| waiting for PC | Sent |
| applied | Done |
| refused, not saved | Needs you, with the reason and Try again or Dismiss |
| picture, image | picture |
| clip, video | clip |
| PC, desktop, StableNew, gateway | the PC |
| Edit prompt, Tweak prompt | Edit prompt |
| variants, variations, values | variations |
| waiting, for PC jobs and for phone requests | a request until the PC takes it, then a job |
| recipe, for a saved preset and for a picture's own settings | recipe for the preset, “settings used” for the picture |
| Cancel, which closes a sheet and also removes a job | Close for sheets, Cancel job for jobs |
| Settings, Adjust settings | Settings for this phone, Options for one request |

## Design system

One set of tokens and about a dozen components replace per-feature styling.

| Token | Today | Label contrast today | Redesigned | Label contrast redesigned |
| --- | --- | --- | --- | --- |
| Keep green | #22a35a | 2.85:1 | #1a7f45 | 5.04:1 |
| Delete red | #d0453e | 4.00:1 | #c43a33 | 5.25:1 |
| Primary blue | #4c8dff | 2.81:1 | #2f6fe6 | 4.63:1 |
| Favorite amber, dark label | #e0a100 | 8.03:1 | unchanged | 8.03:1 |
| Control borders, against the background | #2b303a | 1.42:1 | #5c6575 | 3.19:1 |

Contrast is computed with the standard formula for a light label on the colour. The stage behind pictures becomes true black.

- **Type:** five sizes, 12, 14, 16, 18 and 22 px, and nothing smaller than 12.
- **Size and space:** decisions 56 to 64 px, every other target at least 44 px with 8 px between, and spacing in steps of 4.
- **Components:** button, chip, row, card, sheet, snackbar with Undo, tile, decision bar, segmented control, status chip, empty state.
- **Icons:** one small set of drawn icons shipped inside the app, one icon per meaning. Today four text glyphs mean “opens something” and two mean “close”.
- **Feedback:** a pressed state on everything tappable, motion of 120 to 220 ms, and reduced motion honoured everywhere.
- **Access:** a visible focus ring, sheets that take and return focus and close on Back, a page title per screen, and chips that say their state in words.

## Platform

Eight platform changes make the interface feel live and quick.

| Area | Today | Redesigned |
| --- | --- | --- |
| Freshness | The phone asks every 20 s, 5 s in Queue and 60 s per list | The gateway tells the phone when something changes, and asking stays as the fallback |
| Start-up | Home waits for lists, access, status and feature set-up before it draws | Home draws from saved lists, makes one start-up call, then listens |
| Lists | Whole lists every time, counted outside the database, with an extra lookup per linked item | Pages, counts in the database, and a short answer when nothing changed |
| Sending | Decisions sit in the browser's small key-value store and send only while the app is open | Sturdier storage, and sending in the background when signal returns |
| Offline | Pictures you have seen are cached, but reviewing a run without signal is not built | Download a run, review it anywhere, send when back |
| Loading | All 28 features load at start, 140 script files | Core and the current tab at start, the rest on demand |
| Clips | A phone-sized version is made only for large or unusual files | A phone-sized version of every clip, and a data saver mode |
| Connection | The runbook notes a relayed path between phone and gateway | A direct path, checked on your network |

The live stream is the one piece to prove on staging first. I could not see how the secure front door treats a long-lived connection.

## Making change cheap

Four changes lower the cost of every later change.

- **Labels in one file.** The app and the tests read the same labels, and tests find structure by stable hooks. Rewording stops breaking tests.
- **A gallery and saved pictures.** One page shows every component and state, and each change saves pictures of key screens at your phone's size.
- **The contract from one source.** The repo audit already lists this, and it was not picked. It matters more once screens start to change.
- **A short as-built page per screen** in place of the 251 KB document.

## Recommended changes

The 33 changes are grouped in the order I would do them. Value and effort are my estimates from reading. S touches a few files, M one feature area, and L several areas and their tests.

### A. Foundations

| # | Change | Why | Value | Effort |
| --- | --- | --- | --- | --- |
| 1 | Put every on-screen label in one file that the app and the tests both read, and give tests stable hooks | 498 phone tests find elements by visible wording, 1,375 times, with no hooks. This comes before any renaming | High | M |
| 2 | Adopt the design tokens: colours, type scale, spacing and a 44 px minimum target | Keep and primary labels sit at 2.85:1 and 2.81:1. Chips are 27 to 31 px. Text goes down to 10.4 px | High | S |
| 3 | Build the component kit and icon set in the core | No pressed, focus or motion rules exist. Four glyphs mean “opens something”. Sheets do not manage focus | High | M |
| 4 | Add a gallery page, and save pictures of key screens on every change | The docs say one group screen was written without a browser to look at it. Pictures let you and Claude Code review looks | High | M |
| 5 | Measure the app's real screen area on your phone once, test at that size, and keep a short real-phone checklist | Tests use two generic sizes, and many late features are marked as not verified on a phone. This one needs you and the phone | High | S |
| 6 | Quick fixes: Undo for “Keep the rest”, red delete confirms, a visible Select button, in-app sheets in place of the three browser confirm boxes, correct Back and tab highlight on Recipes, Learned and requests | “Keep the rest” decides a whole run with no confirm and no Undo. Delete confirms use the blue primary style | High | S |

### B. The decide screen

| # | Change | Why | Value | Effort |
| --- | --- | --- | --- | --- |
| 7 | Rebuild the item screen on the five zones, with previous and next in the strip and no app header | Decisions share their row with two arrows, and the header and status line take height from the picture. This changes two earlier choices, listed below | High | L |
| 8 | Add the last decision bar, with reasons and a full-size Undo | The band mixes two pictures today, and Undo is about 25 px tall in the home gesture zone | High | M |
| 9 | Move compare, pairs, groups, clip review and lane items to the same layout, sides and swipe rule | Delete changes side between screens. Stage pairs have seven buttons in a row. Swipes decide on some screens only | High | M |
| 10 | Show the small picture at once while the large one loads | A picture stays blank until the large file arrives, even when the small one is already on the phone | Medium | S |
| 11 | Open Info as a half-height sheet from its own button, and zoom in place | A single tap covers up to 55% of the picture after a 300 ms wait. The Info control is about 24 px tall | Medium | M |
| 12 | End each run on a summary card | A run ends with a short toast and a jump back to the list | Medium | S |

### C. Requests, Queue and words

| # | Change | Why | Value | Effort |
| --- | --- | --- | --- | --- |
| 13 | One request flow with one set of names: Set up, Check with the PC, Queue, and Queue for later | The first step has four names today, the second five and the deferred one five | High | M |
| 14 | Rebuild Queue as one activity list, and replace the three header badges with one status chip | Two lists are both called waiting. This phone's own requests hide behind the last row. Three badges use three wordings | High | M |
| 15 | Give Cancel job a short Undo and move it away from Run next | Opposite actions sit side by side and act in one tap. One tap stays, as you decided | Medium | S |
| 16 | One vocabulary: three status words plus “Needs you”, and one word per thing | Six sync words, picture and image, clip and video, four meanings of More. Depends on 1 | Medium | M |

### D. Home, Create and More

| # | Change | Why | Value | Effort |
| --- | --- | --- | --- | --- |
| 17 | Simplify Review home: one start button with a filter, a “Needs you” strip, Continue, and no duplicate rows | Home has two primary buttons and rows that repeat the Lanes tab and the More tab | High | M |
| 18 | Turn Create into a launchpad with a card for every way to start, Recent, and greyed cards that give the reason | Create lists five feature buttons. Fixes, Edit prompt, Continue and Again with changes have no way in from there | High | M |
| 19 | Group More, and add real settings for this phone | Settings holds only About and Repair. Nothing lets you mirror the layout, change Undo length or save data | Medium | M |

### E. Platform

| # | Change | Why | Value | Effort |
| --- | --- | --- | --- | --- |
| 20 | Live updates from the gateway to the phone, with asking kept as the fallback | The phone runs up to 20 s behind, and nothing push-like exists. Prove it on staging first | High | M |
| 21 | Open from saved lists with one start-up call | Home waits on several answers before it draws, and start-up makes about 15 to 20 calls (inferred) | High | M |
| 22 | Page the lists and count in the database | The sections and runs lists load every ready item. The docs record a home screen showing 2,237 to review | High | M |
| 23 | Move the send queue to sturdier storage with background sending | Decisions send only while the app is open | Medium | M |
| 24 | Offline review of a downloaded run | Planned in the docs and, as far as I can see, not built | Medium | L |
| 25 | Load screens on demand | All 28 features load at start. One of the app's own static rules has to change to allow it | Medium | S |
| 26 | Make a phone-sized version of every clip, and add a data saver mode | Most clips play from the original file, and away from home that travels over a relay | Medium | M |
| 27 | Get a direct connection in place of the relay | The runbook notes the relayed path as open. This one is a check on your network | Medium | S |
| 28 | Renew the sign-in quietly, and drop look-alike characters from pairing codes | The sign-in lasts a year with no renewal. The runbook lists codes misread between similar characters | Low | S |

### F. Cost of change

| # | Change | Why | Value | Effort |
| --- | --- | --- | --- | --- |
| 29 | Generate the phone contract from one source | A new phone feature is declared in at least nine places. The audit lists this already, and it was not picked | High | L |
| 30 | Replace the 251 KB gateway document with a short as-built page per screen | It is six times its own cap, with stale status lines and superseded wireframes | Medium | M |

### Larger bets

| # | Change | Why | Value | Effort |
| --- | --- | --- | --- | --- |
| 31 | Pick the keepers: a four-up screen for a batch of variations, where you tap the ones to keep | It could cut decisions per batch from four to one or two. An idea to try on real runs | Unknown | M |
| 32 | Notifications when a run finishes or something needs you | You would not have to open the app to find out. It adds an outside push service, so it is your call | Medium | L |
| 33 | Allow landscape on item screens for wide clips | The app is locked to portrait. The need is inferred, not observed | Low | S |

My first slice would be 1 to 9, with 20 and 22 alongside. Group A makes everything after it cheaper, and group B is where your review time goes.

## Earlier decisions this touches

Your recorded decisions are kept, apart from the three rows marked Changes.

| Earlier decision | In the redesign |
| --- | --- |
| Five tabs in this order, with Rate under More (29 Nov) | Kept |
| The picture gets three quarters of the height, decisions sit at the bottom, fixes live in sheets | Kept |
| Lane chips on one line that scrolls sideways (28 Nov) | Kept, at 44 px |
| A lane can be chosen for any item, decided or not (30 Nov) | Kept, with Undo |
| Chips, not 1 to 5 scores, for clip review | Kept, with the state in words |
| Unavailable actions are greyed with a reason | Extended to Create |
| An 8 second Undo | Kept as the default, adjustable in Settings |
| Any queue job in one tap, and ask before stopping the running one (28 Nov) | Kept, with a short Undo on Cancel job |
| PC away: one tap, warnings after (27 Nov) | Kept, and the warnings land in “Needs you” |
| Batches of up to 50, with no Undo after Queue | Kept |
| One Best per group of clip variations (5 Dec) | Kept |
| No build step and no framework | Kept |
| Warn, don't block, and no caps on phone work | Kept |
| PC status as one small header line, in a 48 px header | Changes on item screens only: the header goes and a status chip sits in the strip |
| Previous and next at the two ends of the decision row. Tests fix this, and I did not find who chose it | Changes: the arrows move to the strip |
| Portrait only | Changes only if you pick 33 |

## What I read and what I could not check

Everything here comes from reading the repository at the commit of 12 December 2026 that completed audit package 11.

- **Read:** the gateway's own guide, the app shell and core, all 28 feature folders, the server routes, store and sync, the service worker, the design docs and work packages, and both test suites.
- **How:** four parallel read-throughs, whose findings I spot-checked against the code before relying on them.
- **Not run:** no code, no tests, and nothing installed.
- **Not seen:** the app in a browser or on a phone. Screens are reconstructed from code and tests, and the drawings show layout, not the exact look.
- **Computed:** tap sizes from the style rules at the default text size, and contrast from the colour values.
- **Inferred:** tap counts, the number of start-up calls, the few-seconds freshness target and the need for landscape.
- **Unknown:** real timings on your phone, list sizes with your library, the lane and reason names your PC supplies, and the shapes of the pictures you make.
- **May have moved:** the audit packages are being worked on separately, so the main branch may differ from what I read.
