# srcsync

Stop working on one machine and continue on another. `srcsync` syncs a folder of projects between
your machines through a hub you run yourself. It is one command around
[Unison](https://github.com/bcpierce00/unison), made for git repos with unfinished work in them.

A new tool, in use by its author.

```
$ srcsync
remote: connecting
3 projects, 12 paths ignored (0.1 s)
to remote
  notes       1
  proj1       5   (2 deletions on remote)
from remote
  proj2       3   (1 deletion here)
go ahead? [y/N] y
  63%  4/9  (2.6 MiB of 4.1 MiB)  1.2 MiB/s  00:00:01 ETA
done in 6 s: 9 transferred, 0 skipped, 0 failed
```

- **Everything needed to continue comes along**: `.git` with its branch, index and stashes,
  uncommitted changes, untracked files.
- **What belongs to one machine is ignored**: `node_modules`, build output, caches, and whatever git
  ignores, except a short list that is always synced, such as `local/` and `.env`.
- **It runs when you run it.** It shows what it will do, asks, and does it. No daemon.
- **A file changed on two machines is left alone and shown**, never settled silently.
- **Each machine picks its projects.** One may sync everything, another two or three.
- **One SSH connection per run**, so a hardware key is touched once.

It is meant for one person who works on one machine at a time per project.

## How it is set up

Every machine syncs with the hub: a small container with sshd and Unison on a machine that is always
on ([`hub/`](hub/README.md)). The machines never talk to each other.

A machine needs Unison 2.52 or newer, git, Python 3.9 or newer and ssh; macOS, Debian and Ubuntu are
tested.

```sh
git clone https://github.com/patte/srcsync ~/src/srcsync
~/src/srcsync/install.sh --remote srcsync@HOST:PORT:/src
```

`install.sh` installs what is missing (Unison from Homebrew or apt), links `~/.local/bin/srcsync` to
the command and writes `~/.config/srcsync/config`. It changes nothing that is already in place.
`--root DIR` syncs another folder than `~/src`, `--copy` copies the command instead of linking it,
`--git-settings` also sets the [git settings](#git-and-its-index) below.

Then pick what this machine syncs:

```sh
srcsync ls                               # what the remote has
srcsync add proj1 group/proj2            # this machine's projects ...
echo '*' > ~/.config/srcsync/projects    # ... or everything
srcsync
```

## Commands

| | |
|---|---|
| `srcsync` | Show what will be synced, one project per line, ask, then sync. |
| `srcsync -y`, `--yes` | Sync without asking. Also what happens when nobody is at a terminal. |
| `srcsync -n` | Dry run: show it, change nothing. |
| `srcsync -v` | With any of these: also list every file. |
| `srcsync ls` | The projects on the remote and here. |
| `srcsync add PROJECT`, `rm PROJECT` | Start or stop syncing a project here. `rm` deletes nothing. |
| `srcsync why PATH` | Is this path synced or ignored, and which rule says so. |
| `srcsync ignores` | Everything that is ignored here, with its rule. |
| `srcsync keep PROJECT mine\|theirs` | After a conflict: one side wins for what both changed. |
| `srcsync --mine-wins` | For a first sync against an existing copy, see [below](#the-first-sync-and-starting-over). |
| `srcsync --fresh` | Sync without Unison's memory of the last sync. |
| `srcsync -i` | Ask about every conflict: mine, theirs, skip, or show the difference. |

## What is synced

1. **Never synced, anywhere**: `node_modules`, `.venv`, `target`, `__pycache__`, caches and the like.
2. **In a git repo, what git ignores is ignored**, except what is always synced: folders named
   `local`, files named `.env`, `.env.*` or `*.tfstate*`, and `.claude/settings.local.json`.
3. **Everything else is synced**, `.git` included.

**`.env` files and Terraform state usually hold secrets, and they are synced by default.** They go
to the hub and to every machine that picks the project.

Both lists are settings in `~/.config/srcsync/config`; `srcsync defaults` prints them:

```
never = node_modules .venv target …
always = local/ .env .env.* *.tfstate* .claude/settings.local.json
gitignore = no      # don't follow .gitignore at all: only `never` and the ignore files count
```

The config is per machine. Rules that should hold on every machine go into a `.srcsyncignore`, which
can sit in any folder, holds for the tree below it and is synced itself:

```
go                  # a name, at any depth below this folder
/videos/raw         # a path from this folder
*.iso
!dist               # sync this although git ignores it
```

A rule holds on both sides: a file that only the remote has and a rule names is neither deleted
there nor copied here.

To see what the rules do:

```
$ srcsync why go proj1/local proj1/docker/data
ignored  go  (.srcsyncignore: go)
synced   proj1/local  (git ignores it, but local/ is always synced)
ignored  proj1/docker/data  (proj1/.gitignore: docker/data)
```

A run also names every rule it meets for the first time ("newly ignored").

## When both machines changed something

What changed on one side crosses. What changed on both is left alone and listed, and each side keeps
its own; nothing is overwritten. `srcsync keep PROJECT mine|theirs` then lets one side win for those
files. If both machines committed in a repo, each keeps its branch, and the other's file changes
arrive as uncommitted changes.

## Deletions

- Inside a project they are synced. Unison keeps the working files it deletes or overwrites as
  backups, three versions, on the machine that loses them (`~/.local/state/srcsync/unison/backup`).
- A whole project that was deleted on one side is left alone on the other, with a note.
- A folder deleted elsewhere takes this machine's ignored files inside it along.

## The first sync, and starting over

- **A machine that already holds copies** of the projects, when the remote does too: Unison knows
  nothing yet about what the two have in common, so every difference counts as changed on both.
  `srcsync --mine-wins` declares this machine right: its version wins where they differ, and what
  only the remote has inside a project is removed there. Projects only the remote has are left alone
  and named. With `-n` it first shows all of that, including the files that are newer on the remote.
- **A rebuilt machine** starts over by itself. **A machine rolled back** to an older state is refused
  by Unison, and `srcsync --fresh` compares everything anew.

## Git and its index

Looking at a repo is a write: `git status` and `git diff` refresh `.git/index`. When the other
machine staged or committed meanwhile, Unison sees that file changed on both sides. `srcsync` keeps a
copy of each index as of the last sync and compares what the indexes say, without the file times
they cache: one that still says what it said at the last sync was only looked at, and the other
side's is taken.

These settings (`install.sh --git-settings`) are not needed, but they keep looked-at indexes from
being synced back and forth:

```
git config --global core.checkStat minimal
git config --global core.trustctime false
git config --global diff.autoRefreshIndex false
export GIT_OPTIONAL_LOCKS=0
```

## Limits

- **Sync while git is idle**, and from one machine at a time per project. Files are copied one by
  one; a repo that is being rebased during a run arrives half-way.
- **A git worktree or submodule** names its repo by absolute path. Where the synced folder has
  another path (`/Users/you/src` and `/home/you/src`), git can't read it; it is then synced as a plain
  folder, with a note. git 2.48 can write such links relative (`worktree.useRelativePaths`).
- **What git ignores only on the remote** is not known here: the list comes from the repos on this
  machine.
- **Unison's fast check** goes by size and time: a file rewritten in place at the same size within a
  second of the version it knows is missed until it changes again.
- **All machines log in to the hub as one user.** Each can read the whole synced folder and the
  hub's host key.
- Names that differ only in case, or only in Unicode form, can't both exist on a Mac; they are
  skipped with a message.

## Tests

The scenarios in [`test/scenarios/`](test/scenarios) run against real machines: a hub and two machines in
containers, several such rigs side by side. One scenario runs on the host itself.

```sh
test/run.sh test                 # everything
test/run.sh test index           # one topic, or one scenario: index.racy_index
test/run.sh clean                # remove the containers
```

## License

MIT
