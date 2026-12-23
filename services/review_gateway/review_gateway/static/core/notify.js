// PHONE-NOTIFY: notifications on this phone. Three have to agree before they are on: the browser's permission, its
// subscription, and the gateway (GET /api/push). What a push says is in sw-push.js.

import { api } from "./api.js";
import { readSetting, writeSetting } from "./settings.js";

// Whether the owner turned them on here: true, false or never said. Reload can drop the browser's subscription, and
// this is what tells a dropped one from one that was turned off.
const WANTED = "rg.notify";
const ADDRESS = "/api/push/subscription";
const WAIT_MS = 10000; // for the gateway's answer, and for the worker of a page just opened

const installed = () => navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
// An iPad calls itself a Mac, but no Mac has a touch screen.
const isApple = () =>
  /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
const canPush = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

// The browser takes and gives the gateway's key as bytes, the gateway as base64url text.
const bytesOf = (key) =>
  Uint8Array.from(atob(key.replaceAll("-", "+").replaceAll("_", "/")), (letter) => letter.charCodeAt(0));
const textOf = (bytes) =>
  btoa(String.fromCharCode(...new Uint8Array(bytes))).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");

// A browser that does not say which key it used is believed: the gateway says whether that phone is subscribed.
function madeFor(subscription, key) {
  const used = subscription.options?.applicationServerKey;
  return !used || textOf(used) === key;
}

const held = async () => (await navigator.serviceWorker.getRegistration())?.pushManager.getSubscription();

async function worker() {
  const late = new Promise((_, reject) => setTimeout(() => reject(new Error("no worker")), WAIT_MS));
  return Promise.race([navigator.serviceWorker.ready, late]);
}

// How it is now: {state, paused}. "hidden" is a gateway from before notifications; "on" and "off" have a switch, every
// other state is one sentence. ``paused``: the PC's switch for all phones is off.
export async function notifyState() {
  let server;
  try {
    server = await api("/api/push", undefined, { limit: WAIT_MS });
  } catch (error) {
    return { state: error.status === 404 ? "hidden" : "unreachable" };
  }
  if (!canPush()) return { state: isApple() && !installed() ? "install" : "unsupported" };
  if (!server.available) return { state: "unavailable" };
  if (Notification.permission === "denied") return { state: "blocked" };
  const subscription = Notification.permission === "granted" && (await held().catch(() => null));
  const on = Boolean(subscription && server.subscribed && madeFor(subscription, server.public_key));
  return { state: on ? "on" : "off", paused: server.allowed === false };
}

// Subscribes where needed and tells the gateway. A subscription for another key can never work, so it goes first.
async function subscribe() {
  const server = await api("/api/push", undefined, { limit: WAIT_MS });
  if (!server.available) throw new Error("push is unavailable");
  const { pushManager } = await worker();
  let subscription = await pushManager.getSubscription();
  if (subscription && !madeFor(subscription, server.public_key)) {
    await subscription.unsubscribe();
    subscription = null;
  }
  const made = !subscription;
  subscription ??= await pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: bytesOf(server.public_key),
  });
  try {
    await api(ADDRESS, subscription.toJSON(), { method: "PUT", limit: WAIT_MS });
  } catch (error) {
    if (made) await subscription.unsubscribe().catch(() => {}); // the gateway does not know it: nothing would come
    throw error;
  }
  writeSetting(WANTED, true);
}

// One change at a time: the start's own and the owner's taps never cross.
let last = Promise.resolve();
const inTurn = (change) => (last = last.then(change, change));

// From a tap only: the browser asks its question here, before anything is waited for.
export async function turnOn() {
  const answer = await Notification.requestPermission();
  if (answer === "granted") await inTurn(subscribe);
}

// Either half alone already ends them, so one that fails does not stop the other.
export const turnOff = () =>
  inTurn(async () => {
    writeSetting(WANTED, false); // first: the next start must not bring them back
    const told = api(ADDRESS, {}, { method: "DELETE", limit: WAIT_MS });
    const ended = held().then((subscription) => subscription?.unsubscribe());
    const results = await Promise.allSettled([told, ended]);
    if (results.every((result) => result.status === "rejected")) throw results[0].reason;
  });

// A tap on a notification while the app is open: the worker (sw-push.js) names the screen.
export function followTaps() {
  navigator.serviceWorker?.addEventListener("message", ({ data }) => {
    if (data?.type === "OPEN_SCREEN" && /^#\//.test(data.hash)) location.hash = data.hash;
  });
}

// At every start: what the browser holds is sent again, and one that Reload dropped is made again. It never asks for
// permission, and a failure waits for the next start.
export async function renewAtStart() {
  if (!canPush()) return;
  if (Notification.permission !== "granted") return;
  await inTurn(async () => {
    const wanted = readSetting(WANTED, null);
    const subscription = await held();
    if (wanted === false) await subscription?.unsubscribe();
    else if (wanted || subscription) await subscribe();
  }).catch((error) => console.warn("notifications", error));
}
