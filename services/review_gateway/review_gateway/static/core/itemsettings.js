// MORE-INFO-2 and CLIP-OPEN-SOURCE: what the PC is asked about one item, and the buttons that open its pictures inside
// the app. Nothing here opens a new window: the installed app would open one without this phone's cookie.

import { api, idempotencyKey } from "./api.js";
import { pcAway, sendRequest, waitFor } from "./ask.js";
import { hasSource } from "./clipratings.js";
import { el } from "./dom.js";
import { reviewLists } from "./lists.js";
import { canQueue } from "./session.js";
import { openViewer } from "./viewer.js";

const MAX_KEPT = 40;
const kept = new Map(); // the PC's answers this session, by the item's digest: the job behind a file never changes

export const settingsClaimed = () => reviewLists()?.body?.item_settings === true;
const againClaimed = () => reviewLists()?.body?.again_engine === true; // PHONE-REDO-ENGINE
export const clipStartClaimed = () => reviewLists()?.body?.start_picture === true;

// What the PC answers for one item: {found} or {text}; nothing is queued, and an ask is never left waiting for the PC.
export async function askSettings(item, alive) {
  if (kept.has(item.sha256)) return kept.get(item.sha256);
  if (await pcAway()) return { text: "The full prompt and the settings used appear here when the PC is back." };
  try {
    const { record_id: recordId } = await sendRequest({
      control: "item_settings",
      target: { item: { library_id: item.library_id, sha256: item.sha256 } },
      params: { step: "prepare", ...(clipStartClaimed() ? { start_picture: true } : {}), ...(againClaimed() && item.kind === "video" ? { again: true } : {}) },
      idempotency_key: idempotencyKey(),
    });
    const answer = await waitFor(recordId, alive);
    if (!answer) {
      await api(`/api/actions/${recordId}/cancel`, {}).catch(() => null);
      return null;
    }
    if (answer.state === "pending") return { text: "The PC has not answered. Open More info again later." };
    const result = answer.receipt?.result?.item_settings;
    const known = answer.state === "applied" && result?.kind ? { found: result } : null;
    const told = known || { text: result?.code ? "The PC has no record of how this was made." : "The PC could not read how this was made." };
    if (kept.size >= MAX_KEPT) kept.delete(kept.keys().next().value);
    kept.set(item.sha256, told);
    return told;
  } catch (error) {
    if (error.status === 429) return { text: "Too many requests from this phone for now." };
    return { text: "The full prompt and the settings used appear here when the PC is back." };
  }
}

// -- the buttons ------------------------------------------------------------------------------------------------------

const NOT_HERE = "The start picture is not on the phone site.";
const NO_ANSWER = "The PC could not say which picture this clip was made from. Try again when the PC is back.";
const CAPTIONS = { picture: "Start picture", frame: "Start frame, taken from an earlier clip" };

const opener = (text, hook, onclick) => el("button", { type: "button", class: "open-item", text, hook, onclick });

// The clip's start picture, asked of the PC (once: More info's own answer is the same one) and shown in the viewer.
function startButton(item) {
  const status = el("p", { class: "muted", role: "status", hidden: "", hook: "info.start-status" });
  const say = (text) => {
    status.textContent = text;
    status.hidden = !text;
  };
  const button = opener("Open start picture", "info.start", async () => {
    button.disabled = true;
    say("Asking the PC for the start picture…");
    const told = await askSettings(item, () => button.isConnected).catch(() => null);
    button.disabled = false;
    const start = told?.found?.start_item;
    if (!start) return say(!told ? "" : told.found ? NOT_HERE : NO_ANSWER);
    say("");
    openViewer({ ...start, kind: "image" }, { caption: CAPTIONS[told.found.start_kind] || CAPTIONS.picture, failed: NOT_HERE });
  });
  return [button, status];
}

// A picture: "Open full size". A clip: its own full file, and the picture it was made from where the PC can name it.
export function itemLinks(item) {
  if (item.kind !== "video") return [opener("Open full size", "info.original", () => openViewer(item))];
  const start = hasSource(item) && item.sha256 && clipStartClaimed() && settingsClaimed() && canQueue() ? startButton(item) : [];
  return [...start, opener("Open full clip", "info.original", () => openViewer(item))];
}
