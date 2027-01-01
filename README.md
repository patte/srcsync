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

newly ignored
  proj1/debug.log   (*.log)
  proj1/dist

go ahead? [y/N] y
  63%  4/9  (2.6 MiB of 4.1 MiB)  1.2 MiB/s  00:00:01 ETA
done in 6 s: 9 transferred, 0 skipped, 0 failed
```

- **Everything needed to continue comes along**: `.git` with its branch, index and stashes,
  uncommitted changes, files git doesn't know yet, and those it ignores, such as `.env`.
- **What belongs to one machine is ignored**: `node_modules`, `target`, caches and the like by a built-in
  list, anything else by a line in a `.srcsyncignore`.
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
`--git-settings` also sets the [git settings](#git-and-its-index) below. A line such as
`ssh_options = -i ~/.ssh/srcsync` in the config gives ssh more arguments.

Ignore files for `srcsync` lie in the projects. So that git doesn't list them as new in every repo:

```sh
mkdir -p ~/.config/git && echo .srcsyncignore >> ~/.config/git/ignore
```

To commit one in a repo of your own, `git add -f` it.

Then choose what this machine tracks:

```sh
srcsync ls                               # what the remote has
srcsync track proj1 group/proj2          # this machine's projects ...
echo '*' > ~/.config/srcsync/projects    # ... or everything
srcsync untrack proj3                    # ... but this one
srcsync
```

The list is `~/.config/srcsync/projects`: a project per line, `*` for all of them, and `!NAME` for all
but that one.

## Commands

| | |
|---|---|
| `srcsync` | Show what will be synced, one project per line, ask, then sync. |
| `srcsync ls` | The projects on the remote and here. |
| `srcsync track PROJECT` | Sync a project here. Where it is missing, the next run copies it. |
| `srcsync untrack PROJECT` | Stop syncing a project here. Deletes nothing. |
| `srcsync delete PROJECT` | Delete the remote's copy of a project that isn't here (any more). Asks first. |
| `srcsync delete` | The same for all projects that were deleted here: lists them and asks once. |
| `srcsync keep PROJECT mine\|theirs` | After a conflict: one side wins for what both changed. |
| `srcsync why PATH` | Is this path synced or ignored, and which rule says so. |
| `srcsync ignores` | Everything that is ignored here, with its rule. |
| `srcsync defaults` | The built-in list of what is never synced. |

A plain `srcsync` takes these, also combined (`-vn`):

| | |
|---|---|
| `-n`, `--dry-run` | Show it, change nothing. |
| `-y`, `--yes` | Don't ask. Also what happens when nobody is at a terminal. |
| `-v`, `--verbose` | List every file. |
| `-q`, `--quiet` | No progress line. |
| `-i`, `--interactive` | Ask about every conflict: mine, theirs, skip, or show the difference. |
| `--mine-wins` | For a first sync against an existing copy, see [below](#the-first-sync-and-starting-over). |
| `--first-sync` | As if it were the first one, without Unison's memory of the last. |

What you confirm is what happens: a file that changes while the question is open is left alone.

Exit codes: `0` all in sync; `1` something was left alone and is named, such as a conflict or a deleted
project, or you said no; `2` single files failed, the rest is synced; `3` or more, the run didn't finish. With
`-n` it is `0` once the plan was shown, whatever is in it.

## What is synced

1. **Never synced, anywhere**: `node_modules`, `.venv`, `target`, `__pycache__`, caches, test reports and the
   like. `srcsync defaults` prints the list; `never = …` in `~/.config/srcsync/config` replaces it, with
   patterns like those below.
2. **What a `.srcsyncignore` names** isn't synced either.
3. **Everything else is synced**: `.git`, and also what git ignores. A `.env`, notes or a local database aren't
   in git for good reasons, but you need them to continue.

**`.env` files, Terraform state and other secrets that git ignores are synced.** They go to the hub and to
every machine that tracks the project.

Build output such as `dist` and `build`, and a database's data folder, need a line in a `.srcsyncignore`: in
another project a folder of that name is source, so they aren't on the list.

Where a rule belongs depends on what it is about:

| | |
|---|---|
| This machine doesn't want a project | `srcsync untrack PROJECT`, which writes `projects` |
| No machine should sync something | a `.srcsyncignore` in the project, or in the synced folder itself for all projects |

A `.srcsyncignore` can sit in any folder, holds for the tree below it and is synced itself:

```
scratch             # a name, at any depth below this folder
/videos/raw         # a path from this folder
*.iso
**/gen/*.js         # a path at any depth; ** stands for any folders, or none
!/tools/target      # synced all the same
```

A slash at the end makes no difference. A line with `!` beats every other rule, the built-in list included, wherever it stands.
As in git it can't bring back what is inside a folder that is ignored itself.

A rule holds on both sides: a file that only the remote has and a rule names is neither deleted
there nor copied here. Inside `.git` only the one for `.DS_Store` counts: a branch
may be called `target`.

A project that is on a machine's list although a rule names it isn't synced there. Every run says so, until one of the two is
gone.

To see what the rules do:

```
$ srcsync why scratch proj1/local proj1/docker/data
ignored  scratch  (.srcsyncignore: scratch)
synced   proj1/local  (git ignores it, but srcsync doesn't follow .gitignore)
ignored  proj1/docker/data  (proj1/.srcsyncignore: /docker/data)
```

The first time a rule holds something back, a run shows it under "newly ignored", so that you notice when
something is missing on the other machine. The other way round, a run names new files and folders from 100 MiB on before
it copies them:

```
large, and new on the remote
  proj2/data/dump.sql    150 MiB

  to leave it out: a line /data/dump.sql in proj2/.srcsyncignore
```

## When both machines changed something

What changed on one side crosses. What changed on both is shown, and each side keeps its own; nothing is
overwritten:

```
changed here and on the remote
  proj1/file3.txt

  commands                       here                  on the remote
    (do nothing)                 stays, shown again    stays
    srcsync keep proj1 mine      stays                 replaced by yours
    srcsync keep proj1 theirs    replaced by theirs    stays
```

`srcsync -i` asks about each file and can show the difference. If both machines committed in
a repo, each keeps its branch, and the other's file changes arrive as uncommitted changes.

## Deletions

- Inside a project they are synced. Unison keeps the working files it deletes or overwrites as
  backups, three versions, on the machine that loses them (`~/.local/state/srcsync/unison/backup`).
- A whole project that was deleted on one side stays on the other. Every run shows it and syncs the rest,
  until you choose, see below.
- A folder deleted elsewhere takes this machine's ignored files inside it along.

```
deleted here, still on the remote
  lost1
  lost2

  commands                  here             on the remote
    (do nothing)            stays deleted    stays, shown again next time
    srcsync track NAME      copied back      stays
    srcsync untrack NAME    stays deleted    stays, not shown again
    srcsync delete NAME     stays deleted    deleted for good
    srcsync delete          stay deleted     all of these deleted for good
```

`srcsync delete` without a name lists them again, with their sizes, and asks once. When none of the machine's projects are
there it refuses: a disk that isn't mounted looks as if everything had been deleted. After a delete other machines keep their copy, and a run there shows the project as deleted on the
remote, with the commands for that.

## The first sync, and starting over

- **A machine that already holds copies** of the projects, when the remote does too: Unison knows
  nothing yet about what the two have in common, so every difference counts as changed on both.
  `srcsync --mine-wins` declares this machine right: its version wins where they differ, and what
  only the remote has inside a project is removed there. Projects only the remote has are left alone
  and named. With `-n` it first shows all of that, including the files that are newer on the remote.
- **A rebuilt machine** starts over by itself. **A machine rolled back** to an older state is refused
  by Unison, and `srcsync --first-sync` compares everything as if for the first time.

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
  folder. git 2.48 can write such links relative (`worktree.useRelativePaths`).
- **Unison's fast check** goes by size and time: a file rewritten in place at the same size within a
  second of the version it knows is missed until it changes again.
- **All machines log in to the hub as one user.** Each can read the whole synced folder and the
  hub's host key, and by changing `.git/hooks` or `.git/config` in a project it can run code on the others.
- **Files committed inside a never-synced folder**, such as `node_modules`, don't travel: git on the other
  machine shows them as deleted. A line such as `!/tools/target` in a `.srcsyncignore` lets that folder travel.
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
