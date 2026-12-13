// PHONE-UX-20: the gateway's live updates. It says which part changed, never what: the screens ask again through the
// endpoints they already use. The stream is a help, not a need: without it every timer runs as it always did, and
// while it is healthy they slow down to a safety refresh (``pace``).

import { api } from "./api.js";
import { bus } from "./bus.js";
import { view } from "./dom.js";

const SILENT_MS = 45000; // two missed heartbeats: the stream is dead, or something in between holds it back
const STEADY_MS = 60000; // a stream that lived this long was a good one
const RETRY_MS = [2000, 5000, 15000, 60000, 300000];
const SLOW_MS = 60000; // the least a stretched timer waits
// A change is told at once. The ones that follow on its heels are told together, at growing intervals that stop at
// about the pace of the old timers, so deciding quickly or a busy PC does not make a screen ask more than it did.
const GAP_MS = 1000;
const WIDEST_MS = { queue: 5000, status: 5000 };
const WIDEST = 20000;

let on = false; // the stream has said hello and is not silent
let followed = Infinity; // since when every change has been seen: the first hello of this page
let known = null; // the number of each topic, as last heard
let stream = null; // the AbortController of the stream that is open or opening
let retry = 0;
let failures = 0;

export const isLive = () => on;

// How long a timer waits: ``ms``, or a slow safety refresh while changes are told. What was last asked for (``since``)
// before the first hello may have missed a change, so it is asked for once more at the ordinary pace.
export const pace = (ms, since) => (on && since >= followed ? Math.max(ms * 3, SLOW_MS) : ms);

// The topic of one review list. A stream of many runs, and a clip group, follow every list.
export const runTopic = (run) => (/^(all$|all:|clipgroup:)/.test(run) ? "lists" : `run/${run}`);

function setOn(value) {
  if (on === value) return;
  on = value;
  bus.emit("live:state", on);
}

// --- telling the screens ------------------------------------------------------------------------------------------

const telling = new Map(); // topic without its name -> {at, gap, timer, topics}

function tell(topic) {
  const base = topic.split("/")[0];
  if (!telling.has(base)) telling.set(base, { at: -Infinity, gap: GAP_MS, timer: 0, topics: new Set() });
  const one = telling.get(base);
  one.topics.add(topic);
  if (one.timer) return;
  const quiet = Date.now() - one.at;
  one.gap = quiet > 2 * one.gap ? GAP_MS : Math.min(2 * one.gap, WIDEST_MS[base] || WIDEST);
  one.timer = setTimeout(() => {
    const topics = [...one.topics];
    one.topics.clear();
    one.timer = 0;
    one.at = Date.now();
    bus.emit("live:changed", topics);
  }, Math.max(0, one.gap - quiet));
}

function heard(event, counters) {
  if (event === "changed" && known) {
    for (const [topic, number] of Object.entries(counters)) {
      known[topic.split("/")[0]] = number;
      tell(topic);
    }
  } else if (event === "hello") {
    // What changed while nobody listened: the numbers differ from the last ones heard.
    if (known) Object.keys(counters).filter((topic) => counters[topic] !== known[topic]).forEach(tell);
    else followed = Date.now();
    known = counters;
    setOn(true);
  }
}

// --- the stream ---------------------------------------------------------------------------------------------------

// Reads until the stream ends. ``true``: the gateway ended it to have it opened again.
async function read(body, alive) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let text = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return false;
    alive();
    const frames = (text + decoder.decode(value, { stream: true })).split("\n\n");
    text = frames.pop();
    for (const frame of frames) {
      const [, event, data] = /^event: (\w+)\ndata: (.*)$/.exec(frame) || []; // anything else is a heartbeat
      if (event === "bye") return true;
      if (event) heard(event, JSON.parse(data));
    }
  }
}

// The gateway no longer knows this phone: the ordinary way there wipes what it kept and shows the pairing screen. One
// it never let in stays where it is: Settings and Repair work without pairing.
async function signedOut() {
  const wasIn = known !== null;
  known = null;
  if (!wasIn || view.querySelector(".pair")) return;
  await api("/api/session").catch((error) => error.status === 401 && bus.emit("session:lost"));
}

async function open() {
  clearTimeout(retry);
  retry = 0;
  if (stream || document.hidden) return;
  const mine = (stream = new AbortController());
  let silence = 0;
  const alive = () => {
    clearTimeout(silence);
    silence = setTimeout(() => mine.abort(), SILENT_MS);
  };
  alive();
  const began = Date.now();
  let again = false; // the gateway asked for a new connection: nothing is wrong
  let status = 0;
  try {
    const response = await fetch("/api/events", {
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Review-Gateway": "1" },
      signal: mine.signal,
    });
    status = response.status;
    if (response.ok && response.headers.get("Content-Type")?.startsWith("text/event-stream")) {
      again = await read(response.body, alive);
    }
  } catch {
    // Offline, silent for too long or closed by the page: all the same from here.
  }
  clearTimeout(silence);
  mine.abort();
  if (stream !== mine) return; // the page closed it
  stream = null;
  const steady = Date.now() - began >= STEADY_MS;
  if (steady) failures = 0;
  if (again && steady) return void open();
  setOn(false);
  if (status === 401) return void signedOut(); // the next screen, after pairing, tries again
  retry = setTimeout(open, RETRY_MS[Math.min(failures, RETRY_MS.length - 1)]);
  failures += 1;
}

function close() {
  clearTimeout(retry);
  retry = 0;
  stream?.abort();
  stream = null;
  setOn(false);
}

// Called once the first screen is drawn. Nobody looks at a hidden page, so it holds no stream.
export function startLive() {
  document.addEventListener("visibilitychange", () => (document.hidden ? close() : open()));
  window.addEventListener("online", open);
  bus.on("route:start", () => stream || retry || open());
  if (!view.querySelector(".pair")) open();
}
