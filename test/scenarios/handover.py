"""A project moves from one machine to another."""
import difflib
import re
import shlex

from rig import HUB, STATE, A, B, baseline, check, differ, follow_gitignore, fresh, git_state, look, must, settle, sh, staged, sync, tree
from scenarios import scenario

EVERYTHING = r"""set -e
cd ~/src
echo bigstuff > .srcsyncignore
mkdir bigstuff && head -c 2000 /dev/urandom > bigstuff/blob.bin
echo loose > loose.txt

mkdir proj1 && cd proj1 && git init -q
printf 'node_modules/\ntarget/\n/docker-dev/data/\n*.log\nlocal/\n.env\n.env.*\n' > .gitignore && echo /docker-dev/data > .srcsyncignore
for i in 1 2 3; do echo "line $i" >> README.md; echo "content $i" > file$i.txt; git add -A; git commit -q -m "main $i"; done
printf '#!/bin/sh\necho hi\n' > run.sh && chmod +x run.sh
ln -s README.md link-to-readme
mkdir -p sub/deep docker-dev packages && echo data > sub/deep/data.txt && echo 'services: {}' > docker-dev/compose.yml && echo '{}' > packages/package.json
git add -A && git commit -q -m "executable, symlink, folders"
git switch -q -c feature && echo f1 > feature.txt && git add -A && git commit -q -m "feature 1"
echo f2 >> feature.txt && git commit -q -am "feature 2" && git switch -q main
echo "stash me" >> file3.txt && echo stash-new > stashed-untracked.txt && git stash push -q -u -m "wip stash"
echo staged > staged-new.txt && echo "staged change" >> file1.txt && git add staged-new.txt file1.txt
echo unstaged >> README.md && echo "unstaged on top of staged" >> file1.txt
echo untracked > untracked.txt && mkdir -p untracked-dir/empty-dir && echo u > untracked-dir/u.txt
# belongs to this machine
mkdir -p node_modules/pkg target/debug docker-dev/data/db packages/web/node_modules/p
echo x > node_modules/pkg/index.js && echo x > target/debug/bin && echo x > docker-dev/data/db/file.bin && echo x > packages/web/node_modules/p/i.js
# git ignores these, they travel
echo noise > debug.log && echo noise > sub/deep/trace.log && echo noise > untracked-dir/deep.log
mkdir -p local/node_modules packages/web/local
echo notes > local/notes.md && echo secret > local/secret.txt && chmod 600 local/secret.txt && echo s > local/scratch.log
echo x > local/node_modules/x.js
echo TOKEN=synthetic > .env && echo A=1 > .env.local && echo B=2 > packages/web/.env.production && echo todo > packages/web/local/todo.md

mkdir ~/src/proj2 && cd ~/src/proj2 && git init -q && echo two > two.txt && git add -A && git commit -q -m two
mkdir target && echo x > target/out.bin

mkdir -p ~/src/plain/sub/scratch ~/src/plain/scratch ~/src/plain/node_modules ~/src/plain/sub/deeper ~/src/plain/sub/bigstuff && cd ~/src/plain
printf '*.iso\n/scratch\nsub/skipme\n' > .srcsyncignore
mkdir -p sub/skipme skipme && echo s > sub/skipme/a.txt && echo s > skipme/b.txt
echo n > notes.txt && echo i > big.iso && echo i > sub/other.iso && echo t > scratch/tmp.txt && echo k > sub/scratch/keep.txt
echo x > node_modules/x.js && echo f > sub/deeper/file.txt && echo b > sub/bigstuff/inner.txt

mkdir ~/src/proj3 && cd ~/src/proj3 && git init -q
printf 'dist/\nbuild/\n' > .gitignore && echo build > .srcsyncignore && echo s > src.txt && git add -A && git commit -q -m three
mkdir dist build && echo bundle > dist/bundle.js && echo o > build/out.o
echo '*' > ~/.config/srcsync/projects
"""


ON_HUB = [".srcsyncignore", "loose.txt", "plain", "plain/.srcsyncignore", "plain/notes.txt", "plain/skipme", "plain/skipme/b.txt", "plain/sub", "plain/sub/deeper", "plain/sub/deeper/file.txt", "plain/sub/scratch", "plain/sub/scratch/keep.txt", "proj1", "proj1/.env", "proj1/.env.local", "proj1/.git", "proj1/.gitignore", "proj1/.srcsyncignore", "proj1/README.md", "proj1/debug.log", "proj1/docker-dev", "proj1/docker-dev/compose.yml", "proj1/file1.txt", "proj1/file2.txt", "proj1/file3.txt", "proj1/link-to-readme", "proj1/local", "proj1/local/notes.md", "proj1/local/scratch.log", "proj1/local/secret.txt", "proj1/packages", "proj1/packages/package.json", "proj1/packages/web", "proj1/packages/web/.env.production", "proj1/packages/web/local", "proj1/packages/web/local/todo.md", "proj1/run.sh", "proj1/staged-new.txt", "proj1/sub", "proj1/sub/deep", "proj1/sub/deep/data.txt", "proj1/sub/deep/trace.log", "proj1/untracked-dir", "proj1/untracked-dir/deep.log", "proj1/untracked-dir/empty-dir", "proj1/untracked-dir/u.txt", "proj1/untracked.txt", "proj2", "proj2/.git", "proj2/two.txt", "proj3", "proj3/.git", "proj3/.gitignore", "proj3/.srcsyncignore", "proj3/dist", "proj3/dist/bundle.js", "proj3/src.txt"]


GIT_DIRS = ("proj1/.git", "proj2/.git", "proj3/.git")


@scenario
def first_and_second_sync():
    """Everything needed to continue arrives, nothing else does, and a second run finds nothing to do."""
    fresh()
    must(A, EVERYTHING)
    code, out = sync(A)
    check("first sync from a exits 0", code == 0, out)
    check("a reports what went to the hub", re.search(r"^to remote\n(?:  .*\n)*?  proj1\s+\d+", out, re.MULTILINE) and re.search(r"done in \d+ s: [1-9]\d* transferred, 0 skipped, 0 failed", out), out)
    have = must(HUB, "cd /src && find . -mindepth 1 -not -path '*/.git/*' -printf '%P\\n'").split("\n")
    have = sorted(p for p in have if p)
    detail = f"missing on the hub: {sorted(set(ON_HUB) - set(have))}\nnot expected on the hub: {sorted(set(have) - set(ON_HUB))}"
    check("the hub holds exactly the paths that travel", have == sorted(ON_HUB), detail)
    check("the hub's .git folders are a's", not differ(*GIT_DIRS, containers=(A, HUB)), differ(*GIT_DIRS, containers=(A, HUB)))
    modes = must(HUB, "cd /src/proj1 && stat -c '%A %n' local/secret.txt run.sh link-to-readme && readlink link-to-readme")
    check("mode 600, the executable and the symlink arrive as such",
          modes.split("\n")[:4] == ["-rw------- local/secret.txt", "-rwxr-xr-x run.sh", "lrwxrwxrwx link-to-readme", "README.md"], modes)

    code, out = sh(A, "srcsync ignores")
    lines = [line.split("\t")[0] for line in out.split("\n")]
    check("`srcsync ignores` lists what the ignore files name, not what git ignores",
          code == 0 and {"proj1/docker-dev/data", "proj3/build", "plain/big.iso", "plain/scratch", "plain/sub/skipme"} <= set(lines)
          and not {"proj1/debug.log", "proj1/local", "proj1/.env", "proj3/dist", "plain/sub/scratch"} & set(lines), out)

    code, out = sh(B, "srcsync track proj1")
    check("b: `srcsync track proj1`", code == 0 and must(B, "cat ~/.config/srcsync/projects").split() == ["proj1"], out)
    code, out = sync(B)
    check("b: first sync exits 0", code == 0, out)
    top = sorted(must(B, "ls -A ~/src").split())
    check("b has proj1 and the root's ignore file, nothing else", top == [".srcsyncignore", "proj1"], top)
    check("b's proj1 is the hub's, .git included", not differ("proj1", containers=(B, HUB)), differ("proj1", containers=(B, HUB)))
    state_a, state_b = git_state(A), git_state(B)
    check("git status --porcelain=v2 --branch, stash list, staged diff and log are a's", state_a == state_b and "wip stash" in state_b
          and "staged-new.txt" in state_b, "\n".join(difflib.unified_diff(state_a.splitlines(), state_b.splitlines(), "a", "b", lineterm="")))
    code, out = sh(B, "cd ~/src/proj1 && git fsck --full")
    check("git fsck on b is clean", code == 0 and not re.search(r"error|missing|broken|fatal", out), out)
    code, out = sh(B, "cd ~/src/proj1 && git stash show -p --include-untracked 'stash@{0}' | sha256sum")
    check("the stash holds the same on b", out == must(A, "cd ~/src/proj1 && git stash show -p --include-untracked 'stash@{0}' | sha256sum"), out)
    code, out = sh(B, "srcsync ls")
    check("`srcsync ls` on b marks proj1 and shows what else the hub has",
          code == 0 and re.search(r"^\* proj1\s+here and on remote$", out, re.MULTILINE) and re.search(r"^  proj2\s+remote$", out, re.MULTILINE), out)

    # The second run.
    everything = ("proj1", "proj2", "proj3", "plain", "loose.txt", ".srcsyncignore")
    before = tree(HUB, *everything)
    times = must(HUB, "cd /src && find . -type f -printf '%p %T@\\n' | LC_ALL=C sort")
    for c in (A, B):
        code, out = sync(c)
        check(f"second run on {c[-1]}: nothing to do, exit 0", code == 0 and "nothing to do" in out, out)
    check("the hub is untouched", tree(HUB, *everything) == before
          and must(HUB, "cd /src && find . -type f -printf '%p %T@\\n' | LC_ALL=C sort") == times)
    check("b's saved git state is still a's", git_state(A) == git_state(B))
    code, out = sh(A, "cd ~ && echo 'for the next command' | { srcsync >/dev/null; cat; }")
    check("a run leaves its standard input alone", out == "for the next command\n", out)

    # What a hub may have next to the projects: a Finder file, a stray dependency folder.
    must(HUB, "mkdir /src/node_modules && touch /src/.DS_Store /src/node_modules/marker")
    runs = [sync(A), sync(A)]
    check("never-synced names at the hub's top level are not projects: two more runs exit 0",
          [r[0] for r in runs] == [0, 0] and "nothing to do" in runs[1][1], runs[0][1] + runs[1][1])
    check("and they don't come to a", not must(A, "ls -A ~/src | grep -E 'DS_Store|node_modules' || true").strip())


ODD = "odd [n] {b} *é"


NAMES = r"""set -e
mkdir ~/src/'odd [n] {b} *é' && cd ~/src/'odd [n] {b} *é' && git init -q
printf '*.ign\n' > .gitignore && printf '*.skip\n' > .srcsyncignore
mkdir -p 'my docs' 'app/[slug]' app/s '{braces}' braces 'café' 'a*b' aXb
echo t > 'my docs/read me.txt' && echo t > 'app/[slug]/page.tsx' && echo t > '{braces}/x.txt' && echo t > 'star*name.txt' && echo t > 'café/ü.txt' && echo t > 'a*b/file.txt'
git add -A && git commit -q -m names
# git ignores these: they stay
mkdir 'app/[slug]/out.ign' && echo i > 'app/[slug]/out.ign/o.js' && echo i > 'app/[slug]/x.ign' && echo i > 'my docs/cache file.ign'
echo i > '{braces}/y.ign' && echo i > 'star*name.ign' && echo i > 'café/é.ign' && echo i > 'a*b/z.ign' && echo i > 'a{b,c}d.ign' && echo i > 'x -> y.ign'
# tracked all the same: an ignore that isn't taken literally would hold these back
echo c > app/s/x.ign && echo c > braces/y.ign && echo c > starXXname.ign && echo c > aXb/z.ign && echo c > abd.ign && echo c > 'x -> z.ign'
git add -f app/s/x.ign braces/y.ign starXXname.ign aXb/z.ign abd.ign 'x -> z.ign' && git commit -q -m controls
echo u > 'my docs/un tracked [1] {x} *.txt' && echo s > 'my docs/a b.skip'
"""


NAMES_ON_HUB = [".git", ".gitignore", ".srcsyncignore", "a*b", "a*b/file.txt", "aXb", "aXb/z.ign", "abd.ign", "app", "app/[slug]", "app/[slug]/page.tsx",
                "app/s", "app/s/x.ign", "braces", "braces/y.ign", "café", "café/ü.txt", "my docs", "my docs/read me.txt",
                "my docs/un tracked [1] {x} *.txt", "star*name.txt", "starXXname.ign", "x -> z.ign", "{braces}", "{braces}/x.txt"]


@scenario
def awkward_names():
    """Spaces, brackets, globs, arrows and umlauts are taken literally, also in what git says it ignores."""
    baseline()
    follow_gitignore(A, B)
    q = shlex.quote(ODD)
    must(A, NAMES)
    code, out = sync(A)
    check("a syncs a project full of awkward names, exit 0", code == 0, out)
    have = sorted(p for p in must(HUB, f"cd /src/{q} && find . -mindepth 1 -not -path './.git/*' -printf '%P\\n'").split("\n") if p)
    check("what travels arrived on the hub, what git ignores stayed", have == sorted(NAMES_ON_HUB),
          f"missing: {sorted(set(NAMES_ON_HUB) - set(have))}\nnot expected: {sorted(set(have) - set(NAMES_ON_HUB))}")
    code, out = sh(B, f"srcsync track {q} && srcsync")
    check("b adds it by name and gets it", code == 0 and not differ(ODD, containers=(B, HUB)), out + differ(ODD, containers=(B, HUB)))
    code, out = sh(B, f"cd ~/src/{q} && git fsck --full && git --no-optional-locks status --porcelain")
    check("git on b: fsck clean, only the untracked file shows", code == 0 and out.strip() == '?? "my docs/un tracked [1] {x} *.txt"', out)
    code, out = sh(B, "srcsync ls")
    check("`srcsync ls` shows the name", code == 0 and re.search(r"^\* " + re.escape(ODD) + r"\s+here and on remote$", out, re.MULTILINE), out)

    # b's own ignored files stay on b.
    must(B, f"cd ~/src/{q} && echo i > 'app/[slug]/b only.ign' && echo i > 'café/ö {{1}} *.ign' && echo n >> 'café/ü.txt'")
    code, out = sync(B)
    have = sorted(p for p in must(HUB, f"cd /src/{q} && find . -mindepth 1 -not -path './.git/*' -printf '%P\\n'").split("\n") if p)
    check("b's ignored files with such names stay on b, its edit goes", code == 0 and have == sorted(NAMES_ON_HUB)
          and "n" in must(HUB, f"cat /src/{q}/café/ü.txt"), out)
    must(A, "srcsync")

    check("setup: looking rewrote b's index", look(B, ODD))
    must(A, f"cd ~/src/{q} && echo staged >> 'app/[slug]/page.tsx' && git add 'app/[slug]/page.tsx'")
    want = staged(A, ODD)
    must(A, "srcsync")
    code, out = sync(B)
    check("a looked-only index in such a project is settled", code == 0 and "only looked at here" in out and staged(B, ODD) == want, out)

    must(A, f"cd ~/src/{q} && echo 'a edit' >> 'my docs/read me.txt' && echo 'a edit' >> 'star*name.txt' && srcsync")
    must(B, f"cd ~/src/{q} && echo 'b edit, longer' >> 'my docs/read me.txt' && echo 'b edit, longer' >> 'star*name.txt'")
    code, out = sync(B)
    check("a conflict in such files is listed by its full name",
          code == 1 and (f"  {ODD}/my docs/read me.txt\n") in out and (f"  {ODD}/star*name.txt\n") in out, out)
    code, out = sh(B, f"srcsync keep {q} mine")
    check("`keep` works on the name", code == 0 and "2 transferred" in out and "b edit" in must(HUB, f"cat /src/{q}/star\\*name.txt"), out)
    settle("a, b and the hub agree on what travels", paths=tuple(ODD + "/" + p for p in NAMES_ON_HUB if not any(o.startswith(p + "/") for o in NAMES_ON_HUB)))


@scenario
def first_sync_against_a_copy():
    """The hub holds yesterday's copy of a; Unison knows nothing of either yet."""
    baseline()
    # Yesterday's copy: an old version of a file, a file a has since deleted, a folder a has since deleted,
    # the same content with another time, and a project a no longer has.
    must(A, f"rm -rf {STATE}")
    must(HUB, "rm -rf /home/srcsync/.unison/* && cd /src && echo 'content 1 yesterday' > proj1/file1.txt && touch -d '2026-12-31 09:00' proj1/file1.txt && echo gone > proj1/deleted-since.txt "
              "&& echo 'newer on the hub' > proj1/file3.txt && touch -d '2030-01-01 12:00' proj1/file3.txt && mkdir proj1/olddir && echo o > proj1/olddir/o.txt && touch -d '2026-12-30 10:00' proj1/file2.txt && mkdir oldproject && echo p > oldproject/p.txt")
    must(A, "echo 'new on a' > ~/src/proj1/new-on-a.txt")
    hub_before, a_before = tree(HUB, "proj1", "proj2", "oldproject"), tree(A, "proj1", "proj2")

    code, out = sync(A, "-n --mine-wins")
    check("-n --mine-wins: exit 0 and says what would go", code == 0 and re.search(r"^to remote\n  proj1\s+\d+\s+\(2 deletions on remote, 1 newer on remote\)$", out, re.MULTILINE) and out.rstrip().endswith("dry run: nothing changed"), out)
    check("it warns about the file that is newer on the remote", re.search(r"^newer on the remote, replaced because of --mine-wins\n  proj1/file3\.txt   \(here 20.*, remote 2030-01-01", out, re.MULTILINE), out)
    code, out = sync(A, "-n --mine-wins -v")
    check("-v lists every file", code == 0 and "      proj1/deleted-since.txt   (will be deleted on remote)" in out and "      proj1/file3.txt   (newer on remote)" in out
          and "      proj1/new-on-a.txt\n" in out, out)
    code, out = sync(A, "-n --mine-wins")
    check("it names the project only the remote has, and what becomes of it",
          re.search(r"^only on the remote\n  oldproject\n\n  commands +here +on the remote$", out, re.MULTILINE), out)
    check("nothing changed on either side", tree(HUB, "proj1", "proj2", "oldproject") == hub_before and tree(A, "proj1", "proj2") == a_before)
    code, out = sync(A, "-n")
    check("-n without --mine-wins shows what a plain first run would do: conflicts, and files coming back",
          code == 0 and "changed here and on the remote" in out and "from remote" in out and tree(A, "proj1", "proj2") == a_before, out)

    code, out = sync(A, "--mine-wins")
    check("--mine-wins: exit 1 for the project left alone, nothing else skipped", code == 1 and "changed here" not in out and re.search(r"^only on the remote\n  oldproject$", out, re.MULTILINE), out)
    check("the hub's proj1 and proj2 are a's", not differ("proj1", "proj2", containers=(A, HUB)), differ("proj1", "proj2", containers=(A, HUB)))
    check("a itself is unchanged", tree(A, "proj1", "proj2") == a_before)
    check("the hub keeps the project only it has", must(HUB, "cat /src/oldproject/p.txt").strip() == "p")
    code, out = sh(HUB, "find /home/srcsync/.unison/backup -type f | LC_ALL=C sort")
    check("what was removed or overwritten on the hub is in its backup folder",
          all(name in out for name in ("deleted-since.txt", "olddir/o.txt", "file1.txt")), out)
    must(A, "sed -i 's/^\\*$/proj1\\nproj2/' ~/.config/srcsync/projects")
    code, out = sync(A)
    check("the next plain run has nothing to do", code == 0 and "nothing to do" in out, out)
    code, out = sync(A, "-n")
    check("-n on a synced machine: nothing to do", code == 0 and "nothing to do" in out, out)
    must(A, "echo more >> ~/src/proj1/file1.txt && rm ~/src/proj1/file2.txt")
    code, out = sync(A, "-n")
    check("-n counts a deletion", code == 0 and re.search(r"^to remote\n  proj1\s+2\s+\(1 deletion on remote\)$", out, re.MULTILINE) and "dry run: nothing changed" in out and not differ("proj2", containers=(A, HUB)), out)
    code, out = sync(A)
    check("and the run after it does it", code == 0 and re.search(r"^to remote\n  proj1\s+2\s+\(1 deletion on remote\)$", out, re.MULTILINE) and not differ("proj1", containers=(A, HUB)), out)


@scenario
def worktree_elsewhere():
    """A git worktree points at its repo by absolute path. On a machine with another root (a Mac's /Users/x/src next to
    a VM's /home/x/src) git fails there, and what it ignores is unknown."""
    baseline()
    follow_gitignore(B)
    must(A, "cd ~/src/proj1 && git worktree add -q .wt/feature -b feature && srcsync")
    must(B, f"rm -rf ~/src {STATE} && mkdir ~/code && sed -i 's|^root = .*|root = ~/code|' ~/.config/srcsync/config && srcsync")
    must(A, "echo 'from a' >> ~/src/proj1/file1.txt && srcsync")
    code, out = sync(B)
    must(B, "sed -i '/^gitignore/d' ~/.config/srcsync/config")
    must(A, "echo 'from a' >> ~/src/proj1/file2.txt && srcsync")
    code2, out2 = sync(B)
    must(B, "rm -rf ~/code && mkdir -p ~/src && sed -i 's|^root = .*|root = ~/src|' ~/.config/srcsync/config")
    check("a worktree whose repo path doesn't exist here is synced as a plain folder, and the run goes on",
          code in (0, 1) and "whose repo git can't find here\n  proj1/.wt/feature\n" in out and "from remote" in out, out)
    check("without following .gitignore nobody asks git there", code2 in (0, 1) and "git can't" not in out2 and "from remote" in out2, out2)
