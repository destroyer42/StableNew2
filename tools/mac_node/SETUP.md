# Mac pilot: one-time setup (VIDEO-ADAPT-150H)

This lets the PC check the MacBook over SSH. Nothing here sends a job: the
app has no Mac button yet. Values in `<angle brackets>` are yours to choose;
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
4. **Allow the PC's key, restricted to one forward.** Add one line to
   `~/.ssh/authorized_keys` (the public key comes from step 6):
   `restrict,port-forwarding,permitopen="127.0.0.1:<comfy port>" ssh-ed25519 AAAA... stablenew-pilot`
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

## What the check does not prove

- The model hashes are computed once and then trusted while the file's size,
  change time and inode stay the same. A file rewritten in place with its old
  time restored would not be noticed.
- "No AI model running" only means none of the listed program names is running.
- It is a snapshot: the Mac can become busy right after.

## Undo everything

Mac: turn Remote Login off, delete the `stablenew-pilot` line from
`~/.ssh/authorized_keys`, delete the `~/stablenew/` folder. PC: delete the key
file, its `.pub`, the pinned known_hosts file and the settings file.
