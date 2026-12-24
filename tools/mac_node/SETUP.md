# Mac pilot: one-time setup (VIDEO-ADAPT-150H)

This lets the PC check the MacBook over SSH and, only when you switch it on and
confirm, send one fixed test clip. Values in `<angle brackets>` are yours to choose;
keep them in the settings file on the PC, never in this repository.

## On the Mac

1. **Turn on Remote Login.** System Settings > General > Sharing > Remote Login:
   on. Under "Allow access for", choose *Only these users* and add only the
   Mac account that runs ComfyUI.
2. **Copy the helper.** Put `tools/mac_node/stablenew_mac_node.py` from this
   repository in a folder of its own, for example `~/stablenew/`. It needs
   only the Python that ships with the Mac (`/usr/bin/python3`). It is not a
   service: it runs only while the PC is connected and stops with the connection.
3. **Start ComfyUI on loopback only:**
   `python main.py --listen 127.0.0.1 --port <comfy port>`
   (leaving out `--listen` is also loopback). Never `--listen 0.0.0.0`.
4. **Allow the PC's key, for the helper only.** After steps 6 to 8, run this on the PC:
   `python -m src.video.mac_ssh_forward key-line --settings <settings file>`
   It contacts nothing. Add the one line it prints to `~/.ssh/authorized_keys`:
   `restrict,port-forwarding,permitopen="127.0.0.1:<comfy port>",permitlisten="127.0.0.1:1",command="<python> <helper> forced ..." ssh-ed25519 AAAA... stablenew-pilot`
   `command=` means this key can start only the helper with exactly these folders, and
   `permitopen` allows only the forward to ComfyUI. The key cannot run anything else.
   If you change the settings file later, print the line again and replace the old one;
   otherwise the connection is refused.
5. **Read the Mac's host key on the Mac's own screen:**
   `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` and
   `cat /etc/ssh/ssh_host_ed25519_key.pub`.

## On the PC

6. **Make a key for this only** (no passphrase, because no agent is used):
   `ssh-keygen -t ed25519 -f <key file> -N "" -C stablenew-pilot`
   and put the `.pub` line on the Mac (step 4).
7. **Pin the host key.** Make a file `<known_hosts file>` with exactly one line:
   `<mac address> ssh-ed25519 AAAA...` copied from step 5. Do not fill it with
   `ssh-keyscan` unless the fingerprint matches what the Mac's screen showed.
8. **Write the settings file** (JSON, outside the repository), all fields required:
   `host, user, ssh_port, key_file, known_hosts_file, remote_python, helper_path,
   comfy_root, comfy_port, listener_port, reserve_bytes, cache_path,
   inference_processes`. `listener_port` is a free port on the PC;
   `reserve_bytes` is memory you want kept free for the Mac itself;
   `inference_processes` lists local AI programs that must not be running
   (for example `["ollama", "LM Studio"]`). `cache_path` is where the helper
   keeps its model hash list on the Mac, e.g. `~/stablenew/hash-cache.json`
   written as a full path.
9. **Run the check** (read-only; the first run hashes the three model files,
   which takes minutes):
   `python -m src.video.mac_ssh_forward check --settings <settings file>`
   from the StableNew folder. Every line should say PASS. It then prints the
   proposed approval values. You decide whether to accept them and choose
   `minimum_available_bytes` yourself; the Mac's answer never approves itself.

## Free memory looks low

The check shows the measured number. It is macOS's "Pages free" minus your reserve.
macOS keeps that low on purpose: it fills unused memory with recently read files, most
of all right after the check has read the three large model files. The number is
deliberately strict: it does not count file memory that macOS could give back. If it is
low, restart the Mac, start ComfyUI and check again (the model hashes are remembered).
Choose `minimum_available_bytes` from a number seen that way. The minimum counts only for
sending. Collecting a finished clip does not need free memory or an idle Mac.

## In the app

Engine Settings > Mac pilot… (everything is off until you switch it on):

- **Check the Mac** is step 9 in a window. It works while the pilot is off.
- **Approved values:** paste the seven `name=value` lines, with your own minimum, tick
  "Use the Mac pilot" and Save. They cannot change while a Mac job is open.
- **Send the Mac test clip** shows a summary first and sends nothing until you confirm.
- **Check again** looks once more at the open job. It only reads.
- **I checked the Mac: release this job** records the open job as failed and lets the
  Windows queue go on. It never sends the job again. Use it when ComfyUI on the Mac was
  restarted, or when the app does not know whether the job arrived.

## What the check does not prove

- The model hashes are computed once and then trusted while the file's size,
  change time, inode and a few small samples of its content stay the same. A file
  rewritten in place with its old time restored is noticed only if a sample changed.
- "No AI model running" only means none of the listed program names is running.
- It is a snapshot: the Mac can become busy right after.

## One PromptPack picture: not available yet

There is no switch for this and nothing can be sent. The approved helper above knows only the
three Wan model files, and changing it would undo its approval. Pictures will get a helper, a key
line and an approval of their own, so the test clip keeps working as it is. The plan, how it will
be switched on and what the live test must check are in
`docs/work_packages/MAC-PROMPTPACK-IMAGE_plan.md`.

## Undo everything

Mac: turn Remote Login off, delete the `stablenew-pilot` line from
`~/.ssh/authorized_keys`, delete the `~/stablenew/` folder. PC: delete the key
file, its `.pub`, the pinned known_hosts file and the settings file.
