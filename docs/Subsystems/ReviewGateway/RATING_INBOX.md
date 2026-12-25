# Rating inbox: nothing To Rate goes unnoticed

For sessions that register sittings and read the answers. The sittings themselves are in section 9 of
[Phone review gateway](REVIEW_GATEWAY.md). `tools/rating_inbox.py` works with the app closed and only reads the rating
folder; its one file is its read marks, beside that folder.

**Out.** The app's sync worker prepares and sends registered sets. While a job runs it makes one clip copy per sync step,
on the CPU with few threads at below-normal priority. Sets of pictures go first.

**Working order**

1. Register with a sidecar, so the answers can be read without searching: add `--key-file`, `--arm ARM=NAME`,
   `--package`, `--report`, `--score-command` and `--pass-rule` to the `tools.review_gateway_rating` commands, or call
   `tools.rating_inbox.write_sidecar` after `register_rating_task`. The last two are text; nothing runs them.
   A set with pictures or clips is refused unless each item shows its prompt (`--no-prompt "WHY"` for one that has
   none, such as a voice) and `--on-purpose TEXT` or `--on-purpose none` says what is on purpose.
2. Before saying a set is in To Rate, run `python tools/rating_inbox.py status`: it says whether each set is waiting to
   go (why, since when, files left), on the phone or answered. With the app closed nothing is sent and no answers arrive.
3. After the owner answers, `python tools/rating_inbox.py read <task_id>` (nothing is shown before that), then
   `python tools/rating_inbox.py mark-read <task_id> --outcome "What came of it"`: the History on the phone and the PC
   shows that sentence, also after the phone site has cleaned the set up. `status` lists answered sets without one, oldest first.
4. `python tools/rating_inbox.py wait` ends when a set is answered and unread, or has waited over 20 minutes to reach
   the phone; run it as a background wait. The orchestrator's state hook lists the same sets.

**First use.** Sets answered before the read marks existed count as read; `--since <ISO time>` overrides that.
