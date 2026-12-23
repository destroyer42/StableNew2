// PHONE-UPLOAD: one upload per purpose, kept while the page is open whatever screen is shown. The file goes in pieces;
// after a lost connection the gateway is asked how much it holds and the rest follows. What was started is noted on the
// phone (never the file), so after a reload the same file goes on under the same upload id.

import { api, ApiError } from "../../core/api.js";
import { refreshSection, section } from "../../core/catalog.js";
import { readSetting, writeSetting } from "../../core/settings.js";
import { startPage } from "../../core/startpictures.js";
import { uploadEntry } from "../../core/uploads.js";
import { prepare } from "./file.js";

const KEPT = "rg.upload.";
const ANSWER_MS = 60000; // start and finish: a check of the whole file on the gateway
const PIECE_MS = 75000; // a little over the gateway's own limit
const LONGEST_PAUSE = 15000;
const LOOK_AGAIN = 4000;
const HELD_S = 25;
const FIELDS = ["media_type", "size", "sha256"];

const jobs = new Map(); // purpose -> {purpose, stage, sent, total, code, item, found, run, panels}
const STOPPED = Symbol("stopped");

const kept = (job) => readSetting(KEPT + job.purpose, null);
const keep = (job, note) => writeSetting(KEPT + job.purpose, note);

function set(job, changes) {
  Object.assign(job, changes);
  job.panels.forEach((panel) => panel.draw());
}

// A step of a run that was cancelled or replaced goes no further.
const still = (job, run) => {
  if (job.run !== run) throw STOPPED;
};

function pause(ms) {
  return new Promise((done) => {
    const end = () => {
      clearTimeout(timer);
      window.removeEventListener("online", end);
      done();
    };
    const timer = setTimeout(end, ms);
    window.addEventListener("online", end);
  });
}

// Every call here may be repeated: the gateway answers a repeat with the state it already has.
async function call(method, path, body, limit = ANSWER_MS) {
  const guard = new AbortController();
  const timer = setTimeout(() => guard.abort(), limit);
  const piece = body instanceof Blob;
  try {
    const response = await fetch(path, {
      method,
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Review-Gateway": "1", "Content-Type": piece ? "application/octet-stream" : "application/json" },
      body: piece ? body : body && JSON.stringify(body),
      signal: guard.signal,
    });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) await api("/api/runs"); // the core's own answer to a phone that is not paired any more
    if (!response.ok) throw new ApiError(response.status, data.error || "other");
    return data;
  } finally {
    clearTimeout(timer);
  }
}

const passing = (error) => !(error instanceof ApiError) || error.status === 408 || (error.status >= 500 && error.status !== 507);

// Asks until there is an answer; only a refusal ends it.
async function steady(job, run, ask) {
  for (let tries = 0; ; tries += 1) {
    try {
      const view = await ask();
      still(job, run);
      return view;
    } catch (error) {
      still(job, run);
      if (error === STOPPED || !passing(error)) throw error;
      set(job, { stage: "offline" });
      await pause(Math.min(LONGEST_PAUSE, 1000 * 2 ** tries));
      still(job, run);
    }
  }
}

const address = (note) => `/api/uploads/${note.upload_id}`;

// The upload this same file already has, else a new one.
async function begin(job, run, file) {
  const facts = Object.fromEntries(FIELDS.map((name) => [name, file[name]]));
  const old = kept(job);
  if (old && FIELDS.every((name) => old[name] === facts[name])) {
    try {
      const view = await steady(job, run, () => call("POST", "/api/uploads", { upload_id: old.upload_id, purpose: job.purpose, ...facts }));
      if (["open", "finished", "applied"].includes(view.state)) return view;
    } catch (error) {
      if (error === STOPPED || ![404, 409].includes(error.status)) throw error;
    }
  } else if (old && !old.record_id) {
    call("DELETE", address(old)).catch(() => {}); // it would count against this phone's waiting files for a day
  }
  const body = { upload_id: crypto.randomUUID(), purpose: job.purpose, ...facts };
  keep(job, body);
  return steady(job, run, () => call("POST", "/api/uploads", body));
}

async function transfer(job, run, file) {
  let view = await begin(job, run, file);
  const note = kept(job) || { upload_id: view.upload_id, purpose: job.purpose };
  while (!view.record_id) {
    if (view.state !== "open") throw new ApiError(422, view.code || "not_open");
    const from = view.received;
    set(job, { stage: "sending", sent: from, total: file.size });
    const piece = file.blob.slice(from, from + view.piece_bytes);
    view = await steady(job, run, () =>
      (from < file.size ? call("PUT", `${address(note)}/${from}`, piece, PIECE_MS) : call("POST", `${address(note)}/finish`, {})).catch((error) => {
        if (error.status !== 409) throw error;
        return call("GET", address(note)); // an answer that was lost: go on from what the gateway holds
      }),
    );
  }
  keep(job, { ...note, record_id: view.record_id });
}

function failed(job, run, error) {
  if (error === STOPPED || job.run !== run) return;
  if (!(error instanceof ApiError)) console.warn("upload", error);
  set(job, { stage: "failed", code: error.code || "other" });
}

export async function send(job, picked) {
  const run = (job.run += 1);
  set(job, { stage: "reading", file: picked, sent: 0, total: 0, code: "", item: null, found: null });
  try {
    const entry = uploadEntry(job.purpose);
    if (!entry) throw new ApiError(409, "pc_unsupported");
    const file = await prepare(picked, entry);
    still(job, run);
    await transfer(job, run, file);
    set(job, { stage: "waiting", file: null });
    follow(job);
  } catch (error) {
    failed(job, run, error);
  }
}

export async function cancel(job) {
  const note = kept(job);
  job.run += 1;
  keep(job, null);
  set(job, { stage: "cancelled", file: null });
  if (!note) return;
  // A finished upload is cancelled through its request; one that just finished says so with 409.
  const request = (id) => call("POST", `/api/actions/${id}/cancel`, {});
  try {
    if (note.record_id) return await request(note.record_id);
    await call("DELETE", address(note)).catch(async (error) => {
      if (error.status !== 409) throw error;
      const { record_id: id } = await call("GET", address(note));
      if (id) await request(id);
    });
  } catch (error) {
    console.warn("upload cancel", error); // the gateway drops it by itself after a day
  }
}

const watched = (job) => {
  job.panels = job.panels.filter((panel) => panel.node.isConnected);
  return job.panels.length > 0;
};

// The item the PC made of the file, once this phone's own lists have it.
async function arrived({ library_id: picture, motion_id: motion }) {
  if (picture) return (await startPage("image"))?.items.find((item) => item.library_id === picture);
  await refreshSection("motions", 0);
  return section("motions")?.body?.motions?.find((item) => item.id === motion);
}

// Waits for the PC's answer and then for the item, while a panel shows it. The next panel takes it up again.
export async function follow(job) {
  if (job.following || !["waiting", "arriving"].includes(job.stage)) return;
  job.following = true;
  const { run } = job;
  try {
    while (watched(job) && job.run === run && job.stage !== "ready") {
      if (job.stage === "waiting") await answer(job, run);
      else {
        const item = await arrived(job.found);
        still(job, run);
        if (item) {
          keep(job, null);
          set(job, { stage: "ready", item });
        }
      }
      if (job.stage !== "ready") await pause(job.stage === "waiting" ? 1000 : LOOK_AGAIN);
    }
  } catch (error) {
    if (error !== STOPPED && job.run === run) keep(job, null);
    failed(job, run, error);
  } finally {
    job.following = false;
  }
  if (job.run !== run) follow(job); // another file was sent meanwhile
}

async function answer(job, run) {
  let found;
  try {
    found = await api(`/api/actions/${kept(job)?.record_id}?wait=${HELD_S}`);
  } catch (error) {
    still(job, run);
    if (error.status === 404) throw new ApiError(404, "request_expired");
    if (!passing(error)) throw error;
    return;
  }
  still(job, run);
  if (found.state === "pending") return;
  if (found.state === "cancelled") {
    keep(job, null);
    set(job, { stage: "cancelled" });
    throw STOPPED;
  }
  const result = found.receipt?.result?.file_upload || {};
  if (found.state === "refused") throw new ApiError(422, result.code || found.reason_code || "other");
  if (!result.library_id && !result.motion_id) throw new ApiError(422, "other");
  set(job, { stage: "arriving", found: result });
}

export function jobFor(purpose) {
  if (!jobs.has(purpose)) {
    const job = { purpose, stage: "idle", sent: 0, total: 0, code: "", item: null, found: null, file: null, run: 0, panels: [] };
    const note = kept(job);
    if (note) job.stage = note.record_id ? "waiting" : "unfinished";
    jobs.set(purpose, job);
  }
  return jobs.get(purpose);
}
