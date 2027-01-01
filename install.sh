#!/bin/sh
# Sets up srcsync on this machine, a Mac or a Debian or Ubuntu box: Unison, the command, its
# settings. Changes nothing that is already in place, so it can be run again.
#
#   ./install.sh --remote USER@HOST:PORT:/PATH [--root DIR] [--copy] [--git-settings]
set -eu

REMOTE=""
ROOT="$HOME/src"
COPY=no
GIT_SETTINGS=no

while [ $# -gt 0 ]; do
  case "$1" in
    --remote) REMOTE=$2; shift 2 ;;
    --root) ROOT=$2; shift 2 ;;
    --copy) COPY=yes; shift ;;
    --git-settings) GIT_SETTINGS=yes; shift ;;
    -h|--help) sed -n '2,5p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "install.sh: unknown option $1" >&2; exit 2 ;;
  esac
done

here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$ROOT"
ROOT=$(CDPATH='' cd -- "$ROOT" && pwd)
did() { printf '  %-9s %s\n' "$1" "$2"; }
has() { command -v "$1" >/dev/null 2>&1; }

echo "packages"
missing=""
for tool in unison git python3 ssh; do has "$tool" || missing="$missing $tool"; done
if [ -z "$missing" ]; then
  did ok "unison, git, python3 and ssh are here"
elif [ "$(uname -s)" = Darwin ]; then
  # git, python3 and ssh come with Apple's command line tools.
  case "$missing" in *git*|*python3*|*ssh*) echo "install.sh: run xcode-select --install first (missing:$missing)" >&2; exit 1 ;; esac
  has brew || { echo "install.sh: Unison comes from Homebrew (https://brew.sh), which isn't installed" >&2; exit 1; }
  HOMEBREW_NO_AUTO_UPDATE=1 brew install unison
  did installed unison
elif has apt-get; then
  as_root=""; [ "$(id -u)" = 0 ] || as_root=sudo
  packages=$(echo "$missing" | sed 's/ssh/openssh-client/')
  $as_root apt-get update -qq
  # shellcheck disable=SC2086
  DEBIAN_FRONTEND=noninteractive $as_root apt-get install -y -qq $packages >/dev/null
  did installed "$packages"
else
  echo "install.sh: install these yourself, then run this again:$missing" >&2; exit 1
fi

# Every Unison from 2.52 on talks to every other; older ones only to their own version.
version=$(unison -version | sed -n 's/^unison version \([0-9]*\)\.\([0-9]*\).*/\1 \2/p')
# shellcheck disable=SC2086
set -- $version
if [ "${1:-0}" -lt 2 ] || { [ "$1" -eq 2 ] && [ "${2:-0}" -lt 52 ]; }; then
  echo "install.sh: $(unison -version) is too old, srcsync needs 2.52 or newer" >&2; exit 1
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "install.sh: python3 is older than 3.9" >&2; exit 1; }
did ok "$(unison -version), $(python3 --version), $(git --version)"

echo "the command"
mkdir -p "$HOME/.local/bin"
target="$HOME/.local/bin/srcsync"
if [ "$COPY" = yes ]; then
  rm -f "$target" && cp "$here/srcsync" "$target" && chmod 755 "$target"
  did copied "$target"
else
  # A link: the command is updated by updating this folder.
  ln -sfn "$here/srcsync" "$target"
  did linked "$target -> $here/srcsync"
fi
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) did note "$HOME/.local/bin is not on your PATH: add it in ~/.zshenv or ~/.profile" ;;
esac

echo "settings"
config="$HOME/.config/srcsync"
mkdir -p "$config"
if [ -e "$config/config" ]; then
  did kept "$config/config ($(grep '^remote' "$config/config" || echo 'no remote line'))"
elif [ -z "$REMOTE" ]; then
  echo "install.sh: no settings yet: say where the hub is with --remote USER@HOST:PORT:/PATH" >&2; exit 2
else
  { printf 'root = %s\nremote = %s\n' "$ROOT" "$REMOTE"; "$here/srcsync" defaults; } > "$config/config"
  did wrote "$config/config"
fi
if [ -e "$config/projects" ]; then did kept "$config/projects"; else did note "no projects tracked yet"; fi

if [ "$GIT_SETTINGS" = yes ]; then
  echo "git settings"
  # So that looking at a repo (git status, git diff) doesn't rewrite its index, which would travel.
  git config --global core.checkStat minimal
  git config --global core.trustctime false
  git config --global diff.autoRefreshIndex false
  did set "core.checkStat, core.trustctime, diff.autoRefreshIndex in ~/.gitconfig"
  for rc in "$HOME/.zshenv" "$HOME/.profile"; do
    [ "$rc" = "$HOME/.profile" ] && [ -e "$HOME/.zshenv" ] && continue
    grep -qs GIT_OPTIONAL_LOCKS "$rc" || echo 'export GIT_OPTIONAL_LOCKS=0' >> "$rc"
    did set "GIT_OPTIONAL_LOCKS=0 in $rc"
  done
fi

cat <<NEXT

next
  srcsync ls                   what the remote has (the first connection asks to accept its host key)
  srcsync track PROJECT        track projects, or put * into $config/projects for everything
  srcsync                      sync
NEXT
