// The page's side of the service worker (PHONE-CORE 2.3): registration through the one Trusted Types policy, noticing
// a new version, persistent storage and Repair.

const WORKER = "/sw.js";
const CHECK_MS = 30 * 60 * 1000;
const ANSWER_MS = 3000;
const SENDING_MS = 3000; // the longest Reload waits for what is being sent; it is sent again after the reload
const SETTLE_MS = 300; // what the page reads once an answer is in
const TAKEOVER_MS = 3000; // an undisturbed worker is let in after about one second

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

let waiting = null; // a new version's worker: installed, and waiting to be let in
const listeners = [];

// The only script address this page may hand the browser; the CSP allows no other policy (trusted-types rg-sw).
function workerUrl() {
  if (!window.trustedTypes) return WORKER;
  const policy = window.trustedTypes.createPolicy("rg-sw", {
    createScriptURL(url) {
      if (url !== WORKER) throw new TypeError("not the service worker");
      return url;
    },
  });
  return policy.createScriptURL(WORKER);
}

// A worker's answer to one message, or null when it does not answer in time.
export function ask(worker, message, limit = ANSWER_MS) {
  return new Promise((resolve) => {
    const channel = new MessageChannel();
    const timer = setTimeout(() => resolve(null), limit);
    channel.port1.onmessage = (event) => {
      clearTimeout(timer);
      resolve(event.data);
    };
    worker.postMessage(message, [channel.port2]);
  });
}

// What a worker says it is: {version, commit}, or null.
export const describe = (worker) => (worker ? ask(worker, { type: "VERSION" }) : Promise.resolve(null));

async function offer(worker) {
  if (waiting === worker) return;
  waiting = worker;
  const found = await describe(worker);
  for (const listener of listeners) listener(found);
}

// A worker installed beside an active one is an update; the very first one is not.
function watch(registration, worker) {
  if (!worker) return;
  const check = () => {
    if (worker.state === "installed" && registration.active && registration.active !== worker) offer(worker);
  };
  worker.addEventListener("statechange", check);
  check();
}

// fn({version, commit} or null) is told of a new version waiting.
export function onUpdate(fn) {
  listeners.push(fn);
  if (waiting) describe(waiting).then(fn);
}

export async function register() {
  if (!("serviceWorker" in navigator)) return;
  const registration = await navigator.serviceWorker.register(workerUrl(), { scope: "/", updateViaCache: "none" });
  watch(registration, registration.waiting);
  watch(registration, registration.installing);
  registration.addEventListener("updatefound", () => watch(registration, registration.installing));
  // The browser also checks on every opening of the app and at least daily.
  const check = () => registration.update().catch(() => {}); // unreachable: the next check will do
  document.addEventListener("visibilitychange", () => document.hidden || check());
  setInterval(check, CHECK_MS);
  await persist();
}

// PHONE-UX-23: asks for the worker to send what waits once there is a signal, also with the app closed. False where the
// browser has no Background Sync: the open app then is the only sender.
export async function sendInBackground() {
  try {
    const registration = await navigator.serviceWorker?.getRegistration();
    if (!registration?.sync || !navigator.locks) return false;
    await registration.sync.register("rg-outbox");
    return true;
  } catch {
    return false; // switched off by the owner or the browser
  }
}

// Asks the browser not to evict this phone's saved work under storage pressure.
export async function persist() {
  if (!navigator.storage?.persist) return false;
  return (await navigator.storage.persisted()) || navigator.storage.persist();
}

let reloading = false;
function reload() {
  if (!reloading) location.reload();
  return (reloading = true);
}

// Lets the waiting version in and reloads onto it; false when that cannot be done now. ``sent`` ends when what the
// page still held has been sent.
//
// The browser lets the new worker in only while the old one has nothing to do. A request that reaches the old worker
// just as it is being stopped starts it again, and Chromium then tries again only after five minutes; a request that
// never ends holds it as long. So the sending comes first, and a worker that is not let in within TAKEOVER_MS is not
// waited for: without the registration, the reload fetches the new version from the gateway and saves it again.
export async function applyUpdate(sent) {
  await Promise.race([sent.catch(() => {}).then(() => pause(SETTLE_MS)), pause(SENDING_MS)]);
  const worker = waiting;
  // Already let in (from another tab), or replaced by a newer one: a reload shows where things stand.
  if (!worker || worker.state !== "installed") return reload();
  navigator.serviceWorker.addEventListener("controllerchange", reload);
  worker.addEventListener("statechange", () => worker.state === "activated" && reload());
  worker.postMessage({ type: "SKIP_WAITING" });
  await pause(TAKEOVER_MS);
  if (reloading || worker.state !== "installed") return reload();
  // Without the gateway there is nothing to fetch the app from: the saved copy stays.
  const answer = await fetch("/sw.js", { cache: "no-store", signal: AbortSignal.timeout(ANSWER_MS) }).catch(() => null);
  if (!answer?.ok) return reloading; // let in meanwhile, or not
  const registration = await navigator.serviceWorker.getRegistration();
  await registration?.unregister();
  return reload();
}

// The way out of a bad saved copy. The pairing cookie, unsent work and settings are not touched.
export async function repair() {
  const registrations = (await navigator.serviceWorker?.getRegistrations()) || [];
  await Promise.all(registrations.map((registration) => registration.unregister()));
  const saved = (await window.caches?.keys()) || [];
  await Promise.all(saved.filter((name) => /^rg-(shell|media)-/.test(name)).map((name) => caches.delete(name)));
  location.reload();
}
