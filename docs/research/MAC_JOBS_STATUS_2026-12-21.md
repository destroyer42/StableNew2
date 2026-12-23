# StableNew: sending jobs to the MacBook

Status: a snapshot of 21 December 2026, kept as written. It is not the current state.

Changed since then: the SSH connection, the Mac readiness check and the switch in the PC app are built and merged (off by
default; pull requests 1140 and 1182). They send one fixed test clip, not queue jobs yet. To set the Mac up, follow
[the setup guide](../../tools/mac_node/SETUP.md). The open steps are in [the roadmap](../roadmap/ROADMAP.md).

## How close it is

StableNew cannot send a job to the MacBook yet. The safety groundwork Codex built is merged (8 PRs, 19 to 20 December), but the part that actually sends work, a connection to the Mac and a check that the Mac is ready, does not exist yet. It is also switched off by design.

Of the six steps in the video plan (VIDEO-ADAPT 100 to 150), steps 100, 110 and 120 are done. Step 130 (graph experiments) and step 140 (the matched Windows and Mac test) have not started. Step 150 (pointing a job at another ComfyUI) has three of its pieces built and switched off: the job record that survives a crash, the result collector, and startup and close handling. Still missing are the transport, the Mac readiness check and the wiring between them.

The next real step is yours: the matched test in step 140, run once on Windows and once on the Mac. After that it is two or three coding packages and your approval of the SSH link before a first real job can go to the Mac.

The AI gateway (LLM side) has no Mac support at all. It talks to one fixed worker. The pasted Gemma plan is a separate, new piece of work.

## What is already on main

Everything below is merged and off by default. Nothing in the app, settings or phone can start a Mac job, and ordinary Windows jobs behave as before. Times are US Eastern.

| Merged | PR | What it adds |
| --- | --- | --- |
| 20 Dec, 3:36 PM | 1070 (VIDEO-ADAPT-150C) | Startup recovery and close handling for a remote attempt, behind an injected switch that defaults to off. No setting, screen or real adapter. |
| 20 Dec, 10:36 AM | 1059 (VIDEO-ADAPT-150B) | Result collector: takes 17 PNG frames back, checks size, count and hashes, encodes locally at 24 fps and publishes. Nothing calls it yet. |
| 20 Dec, 10:35 AM | 1010 (VIDEO-ADAPT-120) | Checks the Windows Wan 2.2 5B graph translation before it is sent. Windows only. |
| 20 Dec, 8:34 AM | 1028 (VIDEO-ADAPT-150A) | A crash-safe record of one remote attempt in the job database: the intent is saved before sending, a lost answer is never resent. No network code. |
| 20 Dec, 8:33 AM | 1006 (VIDEO-ADAPT-110) | Freezes what a video job means when it is admitted, marked local only. |
| 19 Dec | 997 (VIDEO-ADAPT-100) | A typed description of a single-image 5B request and a checker for it. |
| 19 Dec | 991 | Offline checkers for graphs, frames and target evidence (Codex work left uncommitted, taken over by Claude). |
| 19 Dec | 989 | The plan itself: docs/work\_packages/VIDEO-ADAPT\_unified\_video.md. |

The architecture doc (section 5.1) records your 19 December approval of a serial pilot: Windows stays the only queue, history and media owner, one render at a time, and the proposed link is SSH to the Mac’s own ComfyUI. It says that link is “not implemented or authorized”.

The plan also records what was found on the Mac on 19 December, as reported by Codex: ComfyUI 0.49.0, Python 3.13.18, Apple MPS with one shared 64 GiB pool, listening on the Mac only. The 5B model and VAE files match Windows byte for byte. The Mac had only the FP16 text encoder; the graph needs the FP8 one, and a checked copy of that file was put on the NAS.

## Open PRs, branches and unfinished work

There is no open or half-done Mac work in the repo. All five Codex Mac branches (codex/mac-serial-pilot-150a, 150b, 150c and codex/video-adapt-110, 120) have no commits that are not on main. No unmerged pull request touches the Mac, serial attempts or remote targets.

What is left is in the plan documents, not in code:

| Item | State | What it still needs |
| --- | --- | --- |
| VIDEO-ADAPT-130, graph experiments | Not started | A coding package. It does not need the Mac. |
| VIDEO-ADAPT-140, matched test | Not started | Your two runs, Windows and Mac, and your review (next section). |
| 150: tie the admitted job to an attempt | Not built | Coding package: bind the frozen request to the attempt record. |
| 150: transport to the Mac | Not built | SSH to the Mac’s ComfyUI, with your separate approval of credentials and endpoint. |
| 150: Mac readiness check | Not built | Check the Mac’s ComfyUI version, nodes, model hashes and shared memory, not Windows CUDA figures. |
| 150: monitoring worker and a setting to switch it on | Not built | Then a physical test of close, restart and a dropped SSH link, then a separate activation review. |

Housekeeping that is out of date:

- The roadmap rows for VIDEO-ADAPT-120 and 150 still say PRs 1010 and 1028 are open; both are merged. 150B and 150C have no roadmap row.
- The plan’s 150 section still says Mac only, though you widened it on 19 December to any ComfyUI (desktop, Mac, cloud). The roadmap flags this.
- A roadmap row (CI-VIDEO-ADAPTER-FLAKE) says a test in test\_video\_adapter\_contract.py can crash a whole CI shard, and is waiting for Codex to fix it.

## What you run or test, in order

Nothing you can run today sends a job from StableNew to the Mac. What you can run now is the matched test (step 140), done by hand with the private kit. The plan says you handle the Mac side, and that you already allowed one idle Windows baseline.

1. **Mac, text encoder:** copy the FP8 text encoder (umt5\_xxl\_fp8\_e4m3fn\_scaled.safetensors, the checked NAS copy) into the Mac ComfyUI’s text\_encoders folder, then see whether its CLIPLoader lists it. This is a change on your Mac, so it’s your call. If the Mac can’t load or run it, the plan says to record that as a blocked result, not to swap in FP16.
2. **Both machines, check the kit:** confirm the picture and graph hashes in the kit match the plan, and that the model hashes match on each machine.
3. **Windows:** one run of the kit graph with the queue idle (seed 1219, 17 frames, 20 steps, CFG 5).
4. **Mac:** the same graph and seed on the Mac’s ComfyUI. Save run times, memory seen, request IDs and output hashes.
5. **Windows:** encode both frame sets the same way (24 fps, CRF 16) and compare them side by side for motion and artifacts. Equal seeds won’t give equal pixels.
6. **Your review:** accept or reject the Mac result for this exact setup. The plan treats that as the release gate before any Mac route.

Then the decisions only you can make:

- Approve the next coding packages (130, and the 150 transport and readiness work). The plan has Codex keeping VIDEO-ADAPT.
- Approve the SSH link to the Mac, its key and the endpoint. The docs say this needs its own approval.
- Later, approve the physical test of close, restart and a dropped link, and then switching the feature on.

## Gaps and risks

- **No transport:** no SSH client, credentials or endpoint setting exists. The Mac’s ComfyUI listens on the Mac only, so an SSH tunnel is the only route the plan allows.
- **No Mac readiness check:** today’s memory checks read Windows CUDA and system RAM. The Mac’s shared 64 GiB pool needs its own check.
- **FP8 on the Mac is unproven:** the matched graph needs the FP8 text encoder, and whether the Mac’s MPS backend runs it is untested. If it can’t, the matched test fails and a separate FP16 path would need its own approval.
- **Narrow scope:** the pilot covers one job type (Wan 2.2 5B, single image, 17 frames) and one job at a time. Other video jobs, images and LoRAs stay Windows only.
- **No way back mid-job:** the docs say rolling back to older code while a Mac attempt is pending is not supported. A version check is needed before switching it on.

## The AI gateway and the pasted Gemma plan

The pasted answers suggest using the MacBook as a second worker for larger language models. The repo has nothing for this yet.

- **One fixed worker:** AI Assist’s remote preview talks to one address, 127.0.0.1 port 11435 through an SSH tunnel (src/ai\_assist/remote\_transport.py). There is no second worker, no routing between workers and no Mac.
- **Pinned models:** Ollama 0.40.16 and three models, Qwen3.5 4B (default), LFM3 1.7B and an uncensored Qwen3.5 4B (src/ai\_assist/worker\_pins.py). Adding Gemma means new pins and approvals.
- **Gemma 4 12B is already a candidate:** it is in the local visual-evaluation list (config/ai\_visual\_candidates.json), unqualified. That matches the second paste’s note about finishing its testing first.
- **Proxmox RAM:** the repo’s deploy notes say the host has reported 38.8 GiB since 30 November (from your screenshot), and the AI container’s share was not changed. The first paste’s 16 GB is out of date; the second paste’s 40 to 48 GB is close but not confirmed.

I checked the pasted model claims against Ollama’s own pages:

| Claim in the pastes | Ollama page shows |
| --- | --- |
| gemma4:e4b-it-qat, 6.1 GB | Exists, 6.1 GB |
| gemma4:e2b-it-q4\_K\_M, 4.6 GB | Exists, 4.6 GB |
| gemma4:12b-it-q4\_K\_M, 8 GB | Exists, 8.0 GB, a tight fit on an 8 GB card |
| Gemma 4 26B MoE Q4, 16 GB | 16 GB is the QAT build; Q4\_K\_M is 18 GB |
| Gemma 4 31B, 19 GB | QAT 19 GB, Q4\_K\_M 20 GB |
| embeddinggemma-2:270m-bf16-text, 574 MB | Exists, 574 MB |
| embeddinggemma-2:740m, 1.3 GB, text, image, video and audio | 1.3 GB, but Ollama lists text and image input only |

Ollama also has MLX builds for Apple Silicon (for example gemma4:26b-mlx, 18 GB), which suit the Mac. I did not check whether the pinned Ollama 0.40.16 runs Gemma 4, the Amazon Ergo claims, or any speed figures.

How it fits: an LLM worker on the Mac is a separate track from the video work above, and simpler, since each request stands alone. It still needs new code: a second endpoint and tunnel, per-worker model pins and approvals, and a rule for which worker gets which request. None of that is planned in the repo yet.

## Where I looked

- A fresh copy of the StableNew2 repo at main ee75b089c (20 December, 6:48 PM), with every branch and every pull request’s head commit, compared against main.
- docs/work\_packages/VIDEO-ADAPT\_unified\_video.md and VIDEO-ADAPT-150A, 150B and 150C, docs/ARCHITECTURE\_v2.6.md section 5.1, docs/roadmap/ROADMAP.md, src/ai\_assist, config/ai\_visual\_candidates.json and docs/work\_packages/DEPLOY-PROXMOX\_containers.md.
- Your recent Claude Code sessions: none is working on the Mac. Codex sessions don’t show there.
- I couldn’t open GitHub’s pull request pages from here, so open or closed status comes from the git history, not GitHub. Nothing in the repo was changed.

Sources for the model check, opened 21 December 2026:

- [Ollama: gemma4](https://www.ollama.com/library/gemma4) and [its tags](https://ollama.com/library/gemma4/tags)
- [Ollama: embeddinggemma-2](https://ollama.com/library/embeddinggemma-2) and [its tags](https://ollama.com/library/embeddinggemma-2/tags)
