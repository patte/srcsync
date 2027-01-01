# The hub

A container with sshd and Unison on a machine that is always on. Your machines connect to it and
sync their projects with the one folder it can see. Everything in it runs as one unprivileged user,
the owner of that folder.

What a machine with a key can do: read and change everything in the synced folder, and read the hub's
host key, so it could pose as the hub to the other machines. What it changes reaches the others, git
hooks included, so it can run code there. Nothing else on the host: no other folder is mounted, and
the keys are read-only.

Made for Podman's quadlets; tested as a rootful quadlet with Podman 5.2 and SELinux enforcing.

## Set up

As root on the host, in this folder. Set these once; every command below uses them.

```sh
SRC=/path/to/src              # the synced folder
HUB=/path/to/srcsync          # the hub's own folder: Unison's memory and the keys
OWNER_UID=1000                # who owns the synced files
OWNER_GID=1000
ADDRESS=192.0.2.10            # sshd listens here only: best an address only your machines reach
PORT=2222                     # any free port; the machines' config names it
```

1. The folders:

   ```sh
   install -d -o "$OWNER_UID" -g "$OWNER_GID" -m 755 "$SRC" "$HUB" "$HUB/unison"
   install -d -o "$OWNER_UID" -g "$OWNER_GID" -m 700 "$HUB/keys"
   ```

2. The hub's host key, and the file for the keys that may log in:

   ```sh
   ssh-keygen -q -t ed25519 -N '' -C srcsync-hub -f "$HUB/keys/ssh_host_ed25519_key"
   install -m 600 /dev/null "$HUB/keys/authorized_keys"
   chown "$OWNER_UID:$OWNER_GID" "$HUB"/keys/*
   ```

   Then one public key per line in `$HUB/keys/authorized_keys`.

3. The image:

   ```sh
   podman build -t srcsync-hub .
   ```

4. The quadlet, with the values filled in:

   ```sh
   sed -e "s|SRC_FOLDER|$SRC|" -e "s|HUB_FOLDER|$HUB|" -e "s|HUB_ADDRESS|$ADDRESS|" -e "s|HUB_PORT|$PORT|" \
       -e "s|OWNER_UID|$OWNER_UID|g" -e "s|OWNER_GID|$OWNER_GID|g" \
       srcsync.container > /etc/containers/systemd/srcsync.container
   systemctl daemon-reload && systemctl start srcsync
   ```

5. Check, on the host:

   ```sh
   systemctl is-active srcsync && podman top srcsync user huser comm
   ss -ltn | grep ":$PORT "
   ```

   That shows `sshd` alone, running as `srcsync`, and the port open on that one address. Then from a
   machine: `ssh -p PORT srcsync@HOST unison -version`.

6. On each machine: `./install.sh --remote srcsync@HOST:PORT:/src`.

## Keys

Add or remove a line in `$HUB/keys/authorized_keys`; sshd reads it at every login. A session that is
already open stays open.

## Updates

```sh
podman build --no-cache -t srcsync-hub . && systemctl restart srcsync
```

Unison here is Debian 13's 2.53. Every Unison from 2.52 on works with every other.

## After a machine was rebuilt

Unison keeps its memory of each machine's last sync in `$HUB/unison`. A machine that lost its own half
of that memory starts over by itself, and one that was rolled back runs `srcsync --first-sync` once; nothing
needs to be deleted here.
