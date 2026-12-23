# Phone notifications: the push boundary

Amends [RG-100](../../work_packages/RG-100_phone_review_gateway.md) (owner decision, 2026-12-20; choice and options:
[decision paper](../../roadmap/research/phone_notifications.md)). The gateway sends Web Push itself. Code: `push_*.py`.

**The connection.** Gateway to the phone makers' push services: HTTPS on port 443 to `fcm.googleapis.com` and
`web.push.apple.com`, and only for phones that asked for it. The list is in the code (`push_store.HOSTS`), because
Proxmox cannot limit 443 by host name; no firewall rule changes.

**What leaves the house.** The subscription's address, the time, and one encrypted byte with a fixed code
(`push_sender.CODES`). Never a name, picture, prompt or job. The contact sent with it names nobody.

**Controls**

- An endpoint from a phone is untrusted: exact host, no port, user, query or fragment; checked when stored and when sent.
- The connection goes to a checked public address of that host. No redirects, no proxy; only the answer's status and
  `Retry-After` are used.
- Time limits on every step, rate limits on sends and on changes, no automatic repeats.
- The VAPID private key is made on the gateway and kept as a 0600 file in its data directory. It is never logged or returned.
- A subscription belongs to the signed-in phone. It is dropped on 404 or 410, and once the phone is revoked.
- Without the `cryptography` package or a usable key, push reports itself unavailable and the rest works.

**Phone routes** (review session): `GET /api/push`, `PUT` and `DELETE /api/push/subscription`. The phone's and the
PC's switch are a separate package: until a phone subscribes, nothing runs and nothing is sent.

When one is sent, and the quiet hours: [PHONE_NOTIFICATION_EVENTS.md](PHONE_NOTIFICATION_EVENTS.md).
