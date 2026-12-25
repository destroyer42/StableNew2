// PHONE-NOTIFY: the service worker's part of the notifications. Like sw-media.js it is added to the end of sw.js. A push
// is one character (push_sender.py, CODES); the words and the screen a tap opens are here, so no name, picture or prompt
// ever goes through a push service. It touches no cache and no request.

const PUSH_SCREENS = {
  1: ["Something needs you", "A new rating task is ready.", "#/rate"],
  2: ["A run is finished", "Its results are ready to look at.", "#/"],
  3: ["A job is in trouble", "A job failed or the queue is held.", "#/queue"],
  4: ["The PC is away", "It has not been heard from for a while.", "#/queue"],
  5: ["The queue is empty", "The PC has nothing left to do.", "#/queue"],
  6: ["Good morning", "Something happened during the night.", "#/"],
  7: ["The queue is still paused", "Jobs have been waiting for half an hour. Queue says who paused it.", "#/queue"],
};
const PUSH_UNKNOWN = ["StableNew Review", "Something happened. Open the app to see it.", "#/"]; // a newer gateway's code

// Every push shows something: a browser takes the permission back from a page that stays silent.
self.addEventListener("push", (event) => {
  const code = event.data?.text() ?? "";
  const known = Object.hasOwn(PUSH_SCREENS, code);
  const [title, body, hash] = known ? PUSH_SCREENS[code] : PUSH_UNKNOWN;
  const icon = `${PREFIX}icons/icon-192.png`;
  // One notification for each kind: a second one takes the first one's place, and still sounds.
  event.waitUntil(
    self.registration.showNotification(title, { body, icon, tag: `rg-push-${known ? code : "other"}`, renotify: true, data: { hash } }),
  );
});

// The open app goes to the screen by itself (core/notify.js), without loading again; else it is opened there.
async function openPushed(hash) {
  const pages = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  const page = pages.find((one) => one.visibilityState === "visible") || pages[0];
  if (!page) return self.clients.openWindow(`/${hash}`);
  page.postMessage({ type: "OPEN_SCREEN", hash });
  return page.focus();
}

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(openPushed(event.notification.data?.hash || "#/"));
});
