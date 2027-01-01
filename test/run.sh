#!/usr/bin/env bash
# The test rig for srcsync: ./run.sh up | down | test [SCENARIO...]
# Three containers on a private network: the hub (built from ../hub) and the machines a and b.
set -euo pipefail
cd "$(dirname "$0")"
TEST=$(pwd)
TOP=$(dirname "$TEST")

HUB_IMAGE=srcsync-test-hub:latest
MACHINE_IMAGE=srcsync-test-machine:latest
NET=srcsync-test-net
KEYS=srcsync-test-keys  # a volume: the hub's keys, mounted read-only like in the quadlet
HUB=srcsync-test-hub
PORT=22022

down() {
  docker rm -f -v "$HUB" srcsync-test-a srcsync-test-b >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker volume rm "$KEYS" >/dev/null 2>&1 || true
}

# keys SCRIPT: run a script on the hub's key folder, as its owner
keys() {
  docker run --rm -i -u 0 -v "$KEYS:/k" "$MACHINE_IMAGE" bash -c "$1; chown -R 1000:1000 /k && chmod 700 /k && chmod 600 /k/authorized_keys /k/ssh_host_ed25519_key"
}

up() {
  # SRCSYNC_TEST_HUB_FILE: another Containerfile for the hub, to compare base images.
  docker build -q -t "$HUB_IMAGE-base" -f "${SRCSYNC_TEST_HUB_FILE:-$TOP/hub/Containerfile}" "$TOP/hub" >/dev/null
  # The image has no user: Podman gives the quadlet's User= a name (--passwd-entry). Docker can't,
  # and no volumes are mounted here, so this layer stands in for both.
  printf 'FROM %s\nRUN echo "srcsync:*:1000:1000:srcsync:/home/srcsync:/bin/sh" >> /etc/passwd && chown 1000:1000 /src /home/srcsync/.unison\nUSER 1000:1000\n' "$HUB_IMAGE-base" \
    | docker build -q -t "$HUB_IMAGE" - >/dev/null
  docker build -q -t "$MACHINE_IMAGE" -f "$TEST/machine.Dockerfile" "$TEST" >/dev/null
  down
  docker network create "$NET" >/dev/null
  docker volume create "$KEYS" >/dev/null
  keys 'ssh-keygen -q -t ed25519 -N "" -C srcsync-hub -f /k/ssh_host_ed25519_key && touch /k/authorized_keys'

  # Confined like the quadlet: no capabilities, no new privileges, keys read-only.
  docker run -d --name "$HUB" --hostname hub --network "$NET" --network-alias hub \
    --cap-drop ALL --security-opt no-new-privileges \
    -p "127.0.0.1:$PORT:2222" -v "$KEYS:/etc/srcsync:ro" "$HUB_IMAGE" >/dev/null
  for c in a b; do
    # NET_ADMIN only so a scenario can slow eth0 down with tc.
    docker run -d --init --name "srcsync-test-$c" --hostname "$c" --network "$NET" --cap-add NET_ADMIN \
      -v "$TOP/srcsync:/usr/local/bin/srcsync:ro" "$MACHINE_IMAGE" >/dev/null
    docker exec "srcsync-test-$c" bash -c '
      mkdir -p ~/src ~/.ssh ~/.config/srcsync && chmod 700 ~/.ssh &&
      ssh-keygen -q -t ed25519 -N "" -C "dev@$(hostname)" -f ~/.ssh/id_ed25519 &&
      git config --global user.name "Test Dev" && git config --global user.email dev@test.invalid &&
      git config --global init.defaultBranch main &&
      printf "root = ~/src\nremote = srcsync@hub:2222:/src\n" > ~/.config/srcsync/config'
    docker exec "srcsync-test-$c" cat /home/dev/.ssh/id_ed25519.pub | keys 'cat >> /k/authorized_keys'
  done
  # A key the hub doesn't know, for the refusal test.
  docker exec srcsync-test-a ssh-keygen -q -t ed25519 -N "" -C stranger -f /home/dev/.ssh/id_stranger

  # The Mac itself can try the command against this hub.
  local="$TEST/local"
  mkdir -p "$local/config" "$local/src"
  rm -f "$local/id_test" "$local/id_test.pub" "$local/known_hosts"
  ssh-keygen -q -t ed25519 -N "" -C srcsync-test-mac -f "$local/id_test"
  keys 'cat >> /k/authorized_keys' < "$local/id_test.pub"
  cat > "$local/config/config" <<CONFIG
root = $local/src
remote = srcsync@127.0.0.1:$PORT:/src
ssh_options = -F /dev/null -i $local/id_test -o IdentitiesOnly=yes -o UserKnownHostsFile=$local/known_hosts
CONFIG
  [ -e "$local/config/projects" ] || echo '*' > "$local/config/projects"

  for i in $(seq 50); do
    docker exec srcsync-test-a bash -c 'ssh-keyscan -p 2222 -t ed25519 hub 2>/dev/null | grep -q .' && break
    sleep 0.2
  done
  for c in a b; do
    docker exec "srcsync-test-$c" bash -c 'ssh-keyscan -p 2222 -t ed25519 hub > ~/.ssh/known_hosts 2>/dev/null'
  done
  ssh-keyscan -p "$PORT" -t ed25519 127.0.0.1 > "$local/known_hosts" 2>/dev/null
  echo "up: $HUB (also on 127.0.0.1:$PORT), srcsync-test-a, srcsync-test-b"
  echo "from the Mac: SRCSYNC_CONFIG=$local/config SRCSYNC_STATE=$local/state $TOP/srcsync"
}

case "${1:-}" in
  up) up ;;
  down) down; echo "down" ;;
  test)
    shift
    # A bind-mounted file can go stale when an editor replaces it.
    mounted=$(docker exec srcsync-test-a sha256sum /usr/local/bin/srcsync 2>/dev/null | cut -d' ' -f1 || true)
    [ "$mounted" = "$(shasum -a 256 "$TOP/srcsync" | cut -d' ' -f1)" ] || up
    if [ $# -eq 0 ]; then
      set -o pipefail
      /usr/bin/python3 "$TEST/test.py" 2>&1 | tee "$TEST/last-run.txt"
    else
      /usr/bin/python3 "$TEST/test.py" "$@"
    fi ;;
  *) echo "usage: $0 up|down|test [SCENARIO...]" >&2; exit 2 ;;
esac
