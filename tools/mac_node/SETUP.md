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

## One PromptPack picture: prepared, not deployed

**Do none of this yet.** The picture helper `tools/mac_node/stablenew_mac_image.py` is only a file in
this repository. It is not on the Mac, its key does not exist, and the app has no switch that uses
it. It needs Richard's review first, and then the owner's specific approval of the new access. The
approval of the video helper above does not cover it.

The two helpers are separate: another file, another key, another line in `~/.ssh/authorized_keys`,
another approval. Nothing in the steps above changes, and the test clip works with or without this.

What it can do: send one fixed SDXL picture graph with one approved checkpoint to ComfyUI on the
Mac, say how it went, and hand back that one PNG. It has four commands: describe, submit, lookup
and fetch. It starts no other program and writes only in its own staging folder.

After both approvals:

1. **The checkpoint.** `<comfy root>/models/checkpoints/` holds the file under one of these names:
   `realvisxlV50_v50Bakedvae.safetensors` or `RealVisXL_V5.0_fp16.safetensors`. It is 6938065488 bytes, SHA-256
   `6a35a7855770ae9820a3c931d4964c3817b6d9e3c6f9c4dabb5b3a94e5643b80`. The helper hashes the file
   itself and refuses any other. ComfyUI must not have a second checkpoints folder
   (`extra_model_paths.yaml`): the helper cannot see which of two files ComfyUI would load.
2. **The helper and its staging folder.** Copy the file to a folder of its own, for example
   `~/stablenew-image/`, and make an empty folder `staging` in it that only the Mac account can
   open (`chmod 700`). Keep what is in there: it is how the helper knows that a picture was already
   sent. Without it the same picture could be made twice.
3. **A key of its own.** On the PC, a new key pair used for nothing else. Never reuse the pilot's key.
4. **Its key line** in `~/.ssh/authorized_keys`, one line, next to the video line:
   `restrict,command="<python> <image helper> forced --comfy-root <comfy root> --comfy-port <comfy port> --checkpoint-file <file name> --staging <staging folder>" ssh-ed25519 AAAA... stablenew-image`
   As with the video line, `command=` means the key can start only this helper with exactly these
   values. It has no `port-forwarding`, `permitopen` or `permitlisten`: this helper talks to
   ComfyUI itself, so the PC needs no tunnel. No tool prints this line yet.
5. **Its own approval.** The describe command answers the checkpoint's name and SHA-256, the
   helper's own SHA-256, and digests of ComfyUI's version and of its nodes. The owner compares and
   accepts these values. The Mac's answer never approves itself.

To undo only this: delete the `stablenew-image` line and the `~/stablenew-image/` folder on the
Mac, and the key pair on the PC. The plan and what the live test must check are in
`docs/work_packages/MAC-PROMPTPACK-IMAGE_plan.md`.

## Undo everything

Mac: turn Remote Login off, delete the `stablenew-pilot` line from
`~/.ssh/authorized_keys`, delete the `~/stablenew/` folder. PC: delete the key
file, its `.pub`, the pinned known_hosts file and the settings file.
