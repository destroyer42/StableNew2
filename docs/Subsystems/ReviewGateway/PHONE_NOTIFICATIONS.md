# Phone notifications: the push boundary

Amends [RG-100](../../work_packages/RG-100_phone_review_gateway.md) ([decision paper](../../roadmap/research/phone_notifications.md),
2026-12-20). The gateway sends Web Push itself. Code: `push_*.py`.

**The connection.** HTTPS (443) to `fcm.googleapis.com` and `web.push.apple.com`, only for phones that asked. The list
is in code (`push_store.HOSTS`): Proxmox cannot limit 443 by host name.

**What leaves the house.** The subscription's address, the time, and one encrypted byte with a fixed code
(`push_sender.CODES`). Never a name, picture, prompt or job. The contact names nobody.

**Controls**

- A phone's endpoint is untrusted: exact host, no port, user, query or fragment; checked when stored and when sent.
- Only to a checked public address of that host. No redirects or proxy; only the status and `Retry-After` are used.
- Time limits on every step, rate limits on sends and changes, no automatic repeats.
- The VAPID private key is made on the gateway, a 0600 file in its data directory, never logged or returned.
- A subscription belongs to the signed-in phone. It is dropped on 404 or 410, and once the phone is revoked.
- Without `cryptography` or a usable key, push reports itself unavailable; the rest works.

**Phone switch** (`core/notify.js`, `/api/push`): only a tap asks permission. "On" means permission, subscription and
gateway agree. Each start sends the subscription again and renews a dropped or old-key one. `sw-push.js` holds the words
and the screen a tap opens.

**PC switch** (Phone Review; `/sync/v1/push`, feature `push_switch`): the count and one switch for all, kept by the
gateway. Off: phones stay subscribed, nothing is sent, no missed push is repeated. A change not yet sent is lost when StableNew
closes.

When one is sent, and the quiet hours: [PHONE_NOTIFICATION_EVENTS.md](PHONE_NOTIFICATION_EVENTS.md).
