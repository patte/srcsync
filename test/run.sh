#!/usr/bin/env bash
# The test rigs for srcsync:
#   ./run.sh test [TOPIC|TOPIC.SCENARIO...]   run the scenarios, spread over RIGS rigs (default 6)
#   ./run.sh up, ./run.sh down                one rig, number RIG (default 1), to try things by hand
#   ./run.sh hub                              recreate one rig's hub, as a restart of the quadlet does
#   ./run.sh clean                            remove every rig
# A rig is three containers on a private network: the hub (built from ../hub) and the machines a and b.
set -euo pipefail
cd "$(dirname "$0")"
TEST=$(pwd)
TOP=$(dirname "$TEST")

HUB_IMAGE=srcsync-test-hub:latest
MACHINE_IMAGE=srcsync-test-machine:latest
RIG=${RIG:-1}
NET=srcsync-test-$RIG-net
KEYS=srcsync-test-$RIG-keys  # a volume: the hub's keys, mounted read-only like in the quadlet
SRC=srcsync-test-$RIG-src
MEMORY=srcsync-test-$RIG-memory
HUB=srcsync-test-$RIG-hub
PORT=$((22021 + RIG))

down() {
  docker rm -f -v "$HUB" "srcsync-test-$RIG-a" "srcsync-test-$RIG-b" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker volume rm "$KEYS" "$SRC" "$MEMORY" >/dev/null 2>&1 || true
}

# keys SCRIPT: run a script on the hub's key folder, as its owner
keys() {
  docker run --rm -i -u 0 -v "$KEYS:/k" "$MACHINE_IMAGE" bash -c "$1; chown -R 1000:1000 /k && chmod 700 /k && chmod 600 /k/authorized_keys /k/ssh_host_ed25519_key"
}

# Like the quadlet: a new container with a hostname of its own at every start, its data on volumes, no
# capabilities, no new privileges, keys read-only.
hub() {
  docker rm -f "$HUB" >/dev/null 2>&1 || true
  docker run -d --name "$HUB" --network "$NET" --network-alias hub \
    --cap-drop ALL --security-opt no-new-privileges \
    -p "127.0.0.1:$PORT:2222" -v "$SRC:/src" -v "$MEMORY:/home/srcsync/.unison" -v "$KEYS:/etc/srcsync:ro" "$HUB_IMAGE" >/dev/null
}

build() {
  # SRCSYNC_TEST_HUB_FILE: another Containerfile for the hub, to compare base images.
  docker build -q -t "$HUB_IMAGE-base" -f "${SRCSYNC_TEST_HUB_FILE:-$TOP/hub/Containerfile}" "$TOP/hub" >/dev/null
  # The image has no user: Podman gives the quadlet's User= a name (--passwd-entry). Docker can't,
  # so this layer does, and gives the new volumes their owner.
  printf 'FROM %s\nRUN echo "srcsync:*:1000:1000:srcsync:/home/srcsync:/bin/sh" >> /etc/passwd && chown 1000:1000 /src /home/srcsync/.unison\nUSER 1000:1000\n' "$HUB_IMAGE-base" \
    | docker build -q -t "$HUB_IMAGE" - >/dev/null
  docker build -q -t "$MACHINE_IMAGE" -f "$TEST/machine.Dockerfile" "$TEST" >/dev/null
}

up() {
  down
  docker network create "$NET" >/dev/null
  docker volume create "$KEYS" >/dev/null
  keys 'ssh-keygen -q -t ed25519 -N "" -C srcsync-hub -f /k/ssh_host_ed25519_key && touch /k/authorized_keys'

  hub
  for c in a b; do
    # NET_ADMIN so a scenario can slow eth0 down with tc, SYS_ADMIN so one can change the hostname.
    docker run -d --init --name "srcsync-test-$RIG-$c" --hostname "$c" --network "$NET" --cap-add NET_ADMIN --cap-add SYS_ADMIN \
      -v "$TOP/srcsync:/usr/local/bin/srcsync:ro" "$MACHINE_IMAGE" >/dev/null
    docker exec "srcsync-test-$RIG-$c" bash -c '
      mkdir -p ~/src ~/.ssh ~/.config/srcsync && chmod 700 ~/.ssh &&
      ssh-keygen -q -t ed25519 -N "" -C "dev@$(hostname)" -f ~/.ssh/id_ed25519 &&
      git config --global user.name "Test Dev" && git config --global user.email dev@test.invalid &&
      git config --global init.defaultBranch main &&
      printf "root = ~/src\nremote = srcsync@hub:2222:/src\n" > ~/.config/srcsync/config'
    docker exec "srcsync-test-$RIG-$c" cat /home/dev/.ssh/id_ed25519.pub | keys 'cat >> /k/authorized_keys'
  done
  # A key the hub doesn't know, for the refusal test.
  docker exec "srcsync-test-$RIG-a" ssh-keygen -q -t ed25519 -N "" -C stranger -f /home/dev/.ssh/id_stranger

  # The Mac itself can try the command against this hub.
  local="$TEST/local/$RIG"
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

  for _ in $(seq 50); do
    docker exec "srcsync-test-$RIG-a" bash -c 'ssh-keyscan -p 2222 -t ed25519 hub 2>/dev/null | grep -q .' && break
    sleep 0.2
  done
  for c in a b; do
    docker exec "srcsync-test-$RIG-$c" bash -c 'ssh-keyscan -p 2222 -t ed25519 hub > ~/.ssh/known_hosts 2>/dev/null'
  done
  ssh-keyscan -p "$PORT" -t ed25519 127.0.0.1 > "$local/known_hosts" 2>/dev/null
  echo "up: $HUB (also on 127.0.0.1:$PORT), srcsync-test-$RIG-a, srcsync-test-$RIG-b"
  echo "from the Mac: SRCSYNC_CONFIG=$local/config SRCSYNC_STATE=$local/state $TOP/srcsync"
}

clean() {
  for hub in $(docker ps -a --format '{{.Names}}' --filter 'name=^srcsync-test-[0-9]+-hub$'); do
    RIG=${hub//[^0-9]/} "$TEST/run.sh" down
  done
}

case "${1:-}" in
  up) build; up ;;
  down) down; echo "down: rig $RIG" ;;
  hub) hub ;;
  rig) up ;;  # without building: test.py starts several at once
  test)
    shift
    build
    /usr/bin/python3 "$TEST/test.py" "$@" ;;
  clean) clean ;;
  *) echo "usage: $0 test [TOPIC|TOPIC.SCENARIO...] | up | down | hub | clean" >&2; exit 2 ;;
esac
