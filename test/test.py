#!/usr/bin/env python3
"""The scenarios for srcsync, run against the rig that run.sh brings up: test.py [SCENARIO...]

One `ok` or `FAIL` line per check, exit code 1 if any failed. The machines have git's defaults:
no core.checkStat, no GIT_OPTIONAL_LOCKS. Every scenario starts from wiped machines and hub.
"""
import difflib
import os
import re
import shlex
import shutil
import subprocess
import sys
import time

A, B, HUB = "srcsync-test-a", "srcsync-test-b", "srcsync-test-hub"
TEST = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(TEST)
STATE = "~/.local/state/srcsync"

failed = []
scenario = "0"


# --- plumbing -----------------------------------------------------------------------------------

def sh(container, script, user=None, timeout=900):
    """A bash script in a container, with a login's TERM but no terminal. -> (exit code, output)"""
    command = ["docker", "exec", "-e", "TERM=xterm-256color"] + (["-u", user] if user else [])
    r = subprocess.run(command + [container, "bash", "-c", script], stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def must(container, script, user=None):
    code, out = sh(container, script, user)
    if code != 0:
        raise RuntimeError("setup step failed (%d) in %s: %s\n%s" % (code, container, script, out))
    return out


def sync(container, arguments=""):
    return sh(container, "cd ~ && srcsync " + arguments)


def check(name, ok, detail=""):
    label = "%s %s" % (scenario, name)
    print(("ok   " if ok else "FAIL ") + label, flush=True)
    if not ok:
        failed.append(label)
        for line in str(detail).rstrip().splitlines()[-40:]:
            print("       | " + line, flush=True)
    return ok


def skip(name, why):
    print("skip %s %s (%s)" % (scenario, name, why), flush=True)


def root_of(container):
    return "/src" if container == HUB else "/home/dev/src"


def tree(container, *paths):
    """Type, mode, size, link target and hash of everything below these paths. Without git's message
    files, which don't travel."""
    q = " ".join(shlex.quote(p) for p in paths)
    return "".join(line for line in _tree(container, q).splitlines(True) if "_EDITMSG" not in line)


def _tree(container, q):
    return must(container, r"""cd %s && { find %s -mindepth 0 \( -type d -printf 'd %%p\n' -o -type l -printf 'l %%p -> %%l\n' """
                           r"""-o -type f -printf 'f %%p %%m %%s\n' \) ; find %s -type f -print0 | xargs -0 -r sha256sum; } 2>&1 | LC_ALL=C sort"""
                % (root_of(container), q, q))


def differ(*paths, containers=(A, B, HUB)):
    """'' when these paths are the same everywhere, else what differs."""
    first = tree(containers[0], *paths)
    out = ""
    for c in containers[1:]:
        other = tree(c, *paths)
        if other != first:
            delta = [line for line in difflib.unified_diff(first.splitlines(), other.splitlines(), containers[0], c, lineterm="", n=0)]
            out += "\n".join(delta[:30]) + "\n"
    return out


def logins():
    r = subprocess.run(["docker", "logs", HUB], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return r.stdout.decode("utf-8", "replace").count("Accepted publickey for")


def slow(container, mbit):
    """Limit what the container sends; None lifts it."""
    rule = "tc qdisc add dev eth0 root tbf rate %dmbit burst 256kb latency 400ms" % mbit if mbit else "true"
    must(container, "tc qdisc del dev eth0 root 2>/dev/null; " + rule, user="0")


def control_characters(text):
    return sorted({repr(c) for c in text if (ord(c) < 32 and c != "\n") or ord(c) == 127})


def fresh():
    slow(A, None)
    for c in (A, B):
        must(c, "rm -rf ~/src %s ~/.config/srcsync/projects && mkdir ~/src; "
                "git config --global --unset core.checkStat; git config --global --unset core.trustctime; true" % STATE)
    must(HUB, "find /src /home/srcsync/.unison -mindepth 1 -delete")


BASE = r"""set -e
cd ~/src && mkdir proj1 proj2
cd proj1 && git init -q
for i in 1 2 3; do echo "content $i" > file$i.txt; done
mkdir sub && echo data > sub/data.txt
git add -A && git commit -q -m one
echo more >> file3.txt && git commit -q -am two
cd ../proj2 && git init -q && echo two > two.txt && git add -A && git commit -q -m two
echo '*' > ~/.config/srcsync/projects
"""


def baseline(b_runs=2):
    """a has proj1 and proj2 and syncs everything; b picked proj1. Nothing in them is ignored."""
    fresh()
    must(A, BASE)
    must(A, "srcsync")
    must(B, "srcsync add proj1" + " && srcsync" * b_runs)


def index_sha(container, project="proj1"):
    return must(container, "sha256sum < %s/%s/.git/index" % (root_of(container), shlex.quote(project))).split()[0]


def look(container, project="proj1"):
    """git status and git diff, as a person or a prompt would run them. -> did .git/index change?"""
    before = index_sha(container, project)
    must(container, "cd ~/src/%s && git status >/dev/null && git diff >/dev/null" % shlex.quote(project))
    return index_sha(container, project) != before


def staged(container, project="proj1"):
    return must(container, "cd ~/src/%s && git diff --cached" % shlex.quote(project))


def git_state(container, project="proj1"):
    """What a handover must carry, read without writing the index."""
    return must(container, "cd ~/src/%s && export GIT_OPTIONAL_LOCKS=0 && git status --porcelain=v2 --branch && echo '## stash' && git stash list "
                           "&& echo '## staged' && git diff --cached && echo '## log' && git log --all --format='%%H %%D %%s'" % shlex.quote(project))


def settle(name="a, b and the hub agree", paths=("proj1",)):
    """Two more runs must leave nothing to do, and the three copies the same."""
    codes = [sync(A)[0], sync(B)[0], sync(A)[0]]
    check(name, codes == [0, 0, 0] and not differ(*paths), "exit codes %s\n%s" % (codes, differ(*paths)))


# --- 1 ------------------------------------------------------------------------------------------

def s1():
    r = subprocess.run(["docker", "build", "-q", "-t", "srcsync-test-hub:latest", "-f", TOP + "/hub/Containerfile", TOP + "/hub"],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    check("the image builds", r.returncode == 0, r.stdout.decode())
    user = subprocess.run(["docker", "inspect", "-f", "{{.Config.User}}", HUB], stdout=subprocess.PIPE).stdout.decode().strip()
    check("the container starts as an unprivileged user", user not in ("", "0", "root"), user)

    ssh = "ssh -p 2222 -o BatchMode=yes srcsync@hub "
    code, out = sh(A, ssh + "unison -version")
    check("login with an authorized key, unison answers", code == 0 and out.startswith("unison version 2.5"), out)
    here, there = must(A, "unison -version").strip(), out.strip()
    release = must(HUB, ". /etc/os-release && echo $PRETTY_NAME; /usr/sbin/sshd -V 2>&1 | cut -d, -f1").split("\n")
    check("Unison on a and b: %s; on the hub (%s, %s): %s" % (here, release[0], release[1], there),
          all(re.match(r"unison version 2\.5[2-9]\.", v) for v in (here, there)) and must(B, "unison -version").strip() == here)

    held = subprocess.Popen(["docker", "exec", A, "bash", "-c", ssh + "sleep 4"], stdin=subprocess.DEVNULL)
    time.sleep(1.5)
    procs = must(HUB, r"""for p in /proc/[0-9]*; do echo "$(awk '/^Uid:/ {print $2, $3}' $p/status) $(tr '\0' ' ' < $p/cmdline)"; done""")
    held.wait()
    uids = {line.split()[0] for line in procs.splitlines() if line.strip()} | {line.split()[1] for line in procs.splitlines() if line.strip()}
    check("no process runs as root, with a session open", uids == {"1000"} and "sleep 4" in procs and "sshd" in procs, procs)

    code, out = sh(A, "ssh -p 2222 -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/id_stranger srcsync@hub true")
    check("a key that is not in authorized_keys is refused", code == 255 and "Permission denied" in out, out)
    code, out = sh(A, "ssh -p 2222 -o BatchMode=yes -o PubkeyAuthentication=no -o PreferredAuthentications=password,keyboard-interactive srcsync@hub true")
    check("no login without a key", code == 255 and "Permission denied" in out, out)

    before = must(HUB, "sha256sum /etc/srcsync/* /etc/ssh/sshd_config; ls -la /etc/srcsync")
    attempts = {
        "append to authorized_keys": "echo 'ssh-ed25519 AAAA evil' >> /etc/srcsync/authorized_keys",
        "replace authorized_keys": "cp /etc/srcsync/authorized_keys /tmp/k && echo x >> /tmp/k && mv /tmp/k /etc/srcsync/authorized_keys; "
                                   "code=$?; rm -f /tmp/k; exit $code",
        "remove authorized_keys": "rm -f /etc/srcsync/authorized_keys",
        "overwrite the host key": "echo x > /etc/srcsync/ssh_host_ed25519_key",
        "add a file next to the keys": "touch /etc/srcsync/extra",
        "chmod the keys": "chmod 644 /etc/srcsync/ssh_host_ed25519_key",
        "change sshd_config": "echo 'AuthorizedKeysFile /src/keys' >> /etc/ssh/sshd_config",
    }
    for what, command in attempts.items():
        code, out = sh(A, ssh + shlex.quote(command))
        check("from a session: can't " + what, code != 0, out)
    check("keys and sshd_config are as before", must(HUB, "sha256sum /etc/srcsync/* /etc/ssh/sshd_config; ls -la /etc/srcsync") == before)
    code, out = sh(A, ssh + "unison -version")
    check("login still works afterwards", code == 0, out)


# --- 2 and 3 ------------------------------------------------------------------------------------

EVERYTHING = r"""set -e
cd ~/src
echo bigstuff > .srcsyncignore
mkdir bigstuff && head -c 2000 /dev/urandom > bigstuff/blob.bin
echo loose > loose.txt

mkdir proj1 && cd proj1 && git init -q
printf 'node_modules/\ntarget/\n/docker-dev/data/\n*.log\nlocal/\n.env\n.env.*\n' > .gitignore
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
echo noise > debug.log && echo noise > sub/deep/trace.log && echo noise > untracked-dir/deep.log
# git ignores these, they travel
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
printf 'dist/\nbuild/\n' > .gitignore && echo '!dist' > .srcsyncignore && echo s > src.txt && git add -A && git commit -q -m three
mkdir dist build && echo bundle > dist/bundle.js && echo o > build/out.o
echo '*' > ~/.config/srcsync/projects
"""

ON_HUB = """
.srcsyncignore loose.txt
plain plain/.srcsyncignore plain/notes.txt plain/skipme plain/skipme/b.txt
plain/sub plain/sub/deeper plain/sub/deeper/file.txt plain/sub/scratch plain/sub/scratch/keep.txt
proj1 proj1/.env proj1/.env.local proj1/.git proj1/.gitignore proj1/README.md proj1/docker-dev proj1/docker-dev/compose.yml
proj1/file1.txt proj1/file2.txt proj1/file3.txt proj1/link-to-readme proj1/local proj1/local/notes.md proj1/local/scratch.log
proj1/local/secret.txt proj1/packages proj1/packages/package.json proj1/packages/web proj1/packages/web/.env.production
proj1/packages/web/local proj1/packages/web/local/todo.md proj1/run.sh proj1/staged-new.txt proj1/sub proj1/sub/deep
proj1/sub/deep/data.txt proj1/untracked-dir proj1/untracked-dir/empty-dir proj1/untracked-dir/u.txt proj1/untracked.txt
proj2 proj2/.git proj2/two.txt
proj3 proj3/.git proj3/.gitignore proj3/.srcsyncignore proj3/dist proj3/dist/bundle.js proj3/src.txt
""".split()

GIT_DIRS = ("proj1/.git", "proj2/.git", "proj3/.git")


def s2():
    fresh()
    must(A, EVERYTHING)
    code, out = sync(A)
    check("first sync from a exits 0", code == 0, out)
    check("a reports what went to the hub", re.search(r"^to remote\n(?:  .*\n)*?  proj1\s+\d+", out, re.M) and re.search(r"done in \d+ s: [1-9]\d* transferred, 0 skipped, 0 failed", out), out)
    have = must(HUB, "cd /src && find . -mindepth 1 -not -path '*/.git/*' -printf '%P\\n'").split("\n")
    have = sorted(p for p in have if p)
    detail = "missing on the hub: %s\nnot expected on the hub: %s" % (sorted(set(ON_HUB) - set(have)), sorted(set(have) - set(ON_HUB)))
    check("the hub holds exactly the paths that travel", have == sorted(ON_HUB), detail)
    check("the hub's .git folders are a's", not differ(*GIT_DIRS, containers=(A, HUB)), differ(*GIT_DIRS, containers=(A, HUB)))
    modes = must(HUB, "cd /src/proj1 && stat -c '%A %n' local/secret.txt run.sh link-to-readme && readlink link-to-readme")
    check("mode 600, the executable and the symlink arrive as such",
          modes.split("\n")[:4] == ["-rw------- local/secret.txt", "-rwxr-xr-x run.sh", "lrwxrwxrwx link-to-readme", "README.md"], modes)

    code, out = sh(A, "srcsync ignores")
    lines = [line.split("\t")[0] for line in out.split("\n")]
    check("`srcsync ignores` lists what git ignores, without what is kept",
          code == 0 and {"proj1/debug.log", "proj1/docker-dev/data", "proj3/build", "plain/big.iso", "plain/scratch", "plain/sub/skipme"} <= set(lines)
          and not {"proj1/local", "proj1/.env", "proj3/dist", "plain/sub/scratch"} & set(lines), out)

    code, out = sh(B, "srcsync add proj1")
    check("b: `srcsync add proj1`", code == 0 and must(B, "cat ~/.config/srcsync/projects").split() == ["proj1"], out)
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
          code == 0 and re.search(r"^\* proj1\s+here and on remote$", out, re.M) and re.search(r"^  proj2\s+remote$", out, re.M), out)


def s3():
    """Continues where scenario 2 stopped."""
    everything = ("proj1", "proj2", "proj3", "plain", "loose.txt", ".srcsyncignore")
    before = tree(HUB, *everything)
    times = must(HUB, "cd /src && find . -type f -printf '%p %T@\\n' | LC_ALL=C sort")
    for c in (A, B):
        code, out = sync(c)
        check("second run on %s: nothing to do, exit 0" % c[-1], code == 0 and "nothing to do" in out, out)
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


# --- 4 ------------------------------------------------------------------------------------------

STAGE = "cd ~/src/proj1 && echo 'staged by a' >> file1.txt && git add file1.txt"


def looked_here(name, stage=STAGE):
    """b looks, a stages, a syncs, b syncs: b's index lost nothing, so the hub's is taken."""
    check(name + " setup: looking rewrote b's index", look(B))
    must(A, stage)
    want = staged(A)
    code, out = sync(A)
    check(name + " a syncs, exit 0", code == 0, out)
    code, out = sync(B)
    check(name + " b syncs: no conflict, exit 0", code == 0 and "left alone" not in out, out)
    check(name + " b says it took the hub's index", "only looked at here" in out, out)
    check(name + " b has what a staged", want.strip() and staged(B) == want, staged(B))
    settle(name + " a, b and the hub agree")
    check(name + " a's staged change is intact", staged(A) == want and index_sha(A) == index_sha(B) == index_sha(HUB))


def looked_there(name, stage=STAGE):
    """b looks and syncs first; a, who staged, syncs after: a's index wins."""
    check(name + " setup: looking rewrote b's index", look(B))
    must(A, stage)
    want = staged(A)
    code, out = sync(B)
    check(name + " b syncs first: its looked-at index goes to the hub", code == 0 and index_sha(HUB) == index_sha(B), out)
    code, out = sync(A)
    check(name + " a syncs: no conflict, exit 0", code == 0 and "left alone" not in out, out)
    check(name + " a says it kept its own index", "only looked at on the other machine" in out, out)
    check(name + " a's staged change is intact", want.strip() and staged(A) == want, staged(A))
    code, out = sync(B)
    check(name + " b syncs: exit 0, has what a staged", code == 0 and staged(B) == want, out + staged(B))
    settle(name + " a, b and the hub agree")


def s4():
    global scenario
    scenario = "4a"
    baseline()
    looked_here("looked-only,")

    scenario = "4a'"
    baseline()
    check("setup: looking rewrote b's index", look(B))
    must(A, "cd ~/src/proj1 && echo committed >> file2.txt && git commit -q -am three")
    code, out = sync(A)
    code, out = sync(B)
    check("b looked, a committed: b syncs without conflict", code == 0 and "left alone" not in out, out)
    check("b is on a's commit with a clean tree", must(B, "cd ~/src/proj1 && git log -1 --format=%H") == must(A, "cd ~/src/proj1 && git log -1 --format=%H")
          and not must(B, "cd ~/src/proj1 && git --no-optional-locks status --porcelain").strip())
    settle()

    scenario = "4b"
    baseline()
    looked_there("reverse order,")

    scenario = "4c"
    baseline()
    must(A, STAGE)
    want = staged(A)
    must(A, "srcsync")
    must(B, "srcsync")
    must(B, "rm -rf %s/index" % STATE)
    check("setup: looking rewrote b's index", look(B))
    before = index_sha(A)
    must(A, "cd ~/src/proj1 && sleep 1.1 && touch file2.txt && git status >/dev/null")
    check("setup: a's index was rewritten too, saying the same", index_sha(A) != before and staged(A) == want)
    code, out = sync(A)
    check("a syncs, exit 0", code == 0, out)
    code, out = sync(B)
    check("b, without saved copies: no conflict, exit 0", code == 0 and "left alone" not in out, out)
    settle()
    check("what a staged is still staged everywhere", staged(A) == want and staged(B) == want, staged(B))

    scenario = "4d"
    baseline()
    must(A, "cd ~/src/proj1 && ln -s file1.txt link && git add link && git commit -q -m link && srcsync")
    must(B, "srcsync")
    check("setup: the symlink is tracked and arrived", must(B, "cd ~/src/proj1 && readlink link && git ls-files link").split() == ["file1.txt", "link"])
    looked_here("tracked symlink,")
    looked_there("tracked symlink, reverse order,", "cd ~/src/proj1 && echo 'more from a' >> file2.txt && git add file2.txt")
    # With a tracked symlink every look rewrites the index. That may travel, it may not conflict.
    codes = []
    for c in (B, A, B, A):
        look(c)
        codes.append(sync(c)[0])
    check("tracked symlink: looking in turns never conflicts", codes == [0, 0, 0, 0], codes)

    scenario = "4e"
    baseline()
    must(A, 'cd ~/src/proj1 && for i in $(seq 30); do echo racy >> file1.txt; git add file1.txt; '
            '[ "$(stat -c %Y file1.txt)" = "$(stat -c %Y .git/index)" ] && exit 0; sleep 0.27; done; exit 1')
    must(A, "srcsync")
    must(B, "srcsync")
    time.sleep(3)
    looked_here("racy index,", "cd ~/src/proj1 && echo second >> file2.txt && git add file2.txt")
    check("racy index: both files are staged on b", must(B, "cd ~/src/proj1 && git diff --cached --name-only").split() == ["file1.txt", "file2.txt"])

    scenario = "4e'"
    # A machine that does have core.checkStat=minimal: there a look at a racy index changes its time only.
    baseline()
    must(B, "git config --global core.checkStat minimal && git config --global core.trustctime false")
    must(A, 'cd ~/src/proj1 && for i in $(seq 30); do echo racy >> file1.txt; git add file1.txt; '
            '[ "$(stat -c %Y file1.txt)" = "$(stat -c %Y .git/index)" ] && exit 0; sleep 0.27; done; exit 1')
    must(A, "srcsync")
    must(B, "srcsync")
    time.sleep(3)
    stamp = must(B, "stat -c %y ~/src/proj1/.git/index")
    rewritten = look(B)
    if rewritten or must(B, "stat -c %y ~/src/proj1/.git/index") == stamp:
        skip("time-only change of the index", "not reproduced: the look %s" % ("changed its content" if rewritten else "changed nothing"))
    else:
        must(A, "cd ~/src/proj1 && echo second >> file2.txt && git add file2.txt")
        want = staged(A)
        must(A, "srcsync")
        code, out = sync(B)
        check("index touched but not changed on b, staged on a: no conflict", code == 0 and "left alone" not in out, out)
        check("b has what a staged", staged(B) == want, staged(B))
        settle()
    must(B, "git config --global --unset core.checkStat; git config --global --unset core.trustctime")

    scenario = "4f"
    baseline(b_runs=1)
    looked_here("right after b's first sync,")

    scenario = "4g"
    # git init makes no index; it arrives later, into a .git that b already has.
    baseline()
    must(A, "mkdir ~/src/late && cd ~/src/late && git init -q && echo one > one.txt && test ! -e .git/index && srcsync")
    must(B, "srcsync add late && srcsync")
    must(A, "cd ~/src/late && git add -A && git commit -q -m one && srcsync")
    must(B, "srcsync")
    check("setup: looking rewrote b's index", look(B, "late"))
    must(A, "cd ~/src/late && echo two >> one.txt && git add one.txt && srcsync")
    code, out = sync(B)
    check("an index that arrived after the repo: b only looked, no conflict", code == 0 and "only looked at here" in out
          and staged(B, "late") == staged(A, "late"), out)


# --- 5 and 6 ------------------------------------------------------------------------------------

def s5():
    baseline()
    must(A, "cd ~/src/proj1 && echo 'a was here' >> file2.txt")
    must(B, "cd ~/src/proj1 && echo 'b was here, with more words' >> file2.txt")
    text_a, text_b = must(A, "cat ~/src/proj1/file2.txt"), must(B, "cat ~/src/proj1/file2.txt")
    code, out = sync(A)
    check("a syncs its edit, exit 0", code == 0, out)
    code, out = sync(B)
    check("b: exit 1", code == 1, out)
    check("b: the file is listed, with the way out", re.search(r"left alone:\n\s+proj1/file2\.txt\n\s+-> srcsync keep proj1 mine\|theirs", out), out)
    check("neither side is overwritten", must(B, "cat ~/src/proj1/file2.txt") == text_b and must(HUB, "cat /src/proj1/file2.txt") == text_a
          and must(A, "cat ~/src/proj1/file2.txt") == text_a)
    code, again = sync(B)
    check("b again: still exit 1, still listed", code == 1 and "proj1/file2.txt" in again, again)
    for term in ("env -u TERM", "TERM=dumb"):
        code, plain = sh(B, "cd ~ && %s srcsync" % term)
        check("the same with `%s` (Unison without colours)" % term, code == 1 and plain.split("\n")[2:5] == out.split("\n")[2:5], plain)
    code, out = sh(B, "srcsync keep proj1 mine")
    check("`srcsync keep proj1 mine` on b exits 0", code == 0, out)
    check("it says what went where", "1 to remote, 0 from remote, 0 still in conflict" in out, out)
    check("the hub has b's version", must(HUB, "cat /src/proj1/file2.txt") == text_b)
    code, out = sync(A)
    check("a syncs: exit 0, has b's version", code == 0 and must(A, "cat ~/src/proj1/file2.txt") == text_b, out)
    code, out = sh(A, "cat %s/unison/backup/proj1/file2.txt" % STATE)
    check("a's own version is in Unison's backup folder on a", code == 0 and out == text_a, out + must(A, "find %s/unison/backup 2>&1 | head -20" % STATE))
    settle()

    must(A, "cd ~/src/proj1 && echo 'a again' >> file3.txt && srcsync")
    must(B, "cd ~/src/proj1 && echo 'b again, longer' >> file3.txt")
    text_a, text_b = must(A, "cat ~/src/proj1/file3.txt"), must(B, "cat ~/src/proj1/file3.txt")
    sync(B)
    code, out = sh(B, "srcsync keep proj1 theirs")
    check("`keep proj1 theirs`: b has a's version, b's own is in b's backup folder",
          code == 0 and must(B, "cat ~/src/proj1/file3.txt") == text_a and sh(B, "cat %s/unison/backup/proj1/file3.txt" % STATE)[1] == text_b, out)
    code, out = sh(B, "srcsync keep proj1 sideways")
    check("`keep` with anything but mine or theirs is refused", code != 0 and "mine|theirs" in out, out)
    settle("afterwards a, b and the hub agree")

    # -i: Unison's own dialogue. "/" skips the index, "y" lets the rest go.
    global scenario
    scenario = "5'"
    baseline()
    must(A, "echo 'typed ahead' >> ~/src/proj1/file1.txt")
    code, out = sh(A, "cd ~ && printf y | timeout 60 script -qec 'srcsync -i' /dev/null")
    check("`srcsync -i`: Unison asks, y lets it go", code == 0 and "Proceed with propagating updates?" in out
          and "typed ahead" in must(HUB, "cat /src/proj1/file1.txt"), out[-800:])
    must(B, "srcsync")
    must(A, "cd ~/src/proj1 && echo a >> file2.txt && git add file2.txt && srcsync")
    must(B, "cd ~/src/proj1 && echo 'b, longer' >> file3.txt && git add file3.txt")
    want = staged(B)
    code, out = sh(B, "cd ~ && printf /y | timeout 60 script -qec 'srcsync -i' /dev/null")
    check("`srcsync -i` with the index skipped: Unison's exit code 1", code == 1 and "skipped: proj1/.git/index" in out, out[-800:])
    code, out = sync(B)
    check("the next run still shows that conflict and leaves b's index alone", code == 1 and "proj1: git's own state (1 files)" in out
          and staged(B) == want, out + staged(B))


def s6():
    baseline()
    must(A, "cd ~/src/proj1 && echo 'from a' >> file1.txt && git commit -q -am 'commit on a'")
    must(B, "cd ~/src/proj1 && echo 'from b' >> file2.txt && git commit -q -am 'commit on b'")
    head_a, head_b = must(A, "cd ~/src/proj1 && git rev-parse HEAD").strip(), must(B, "cd ~/src/proj1 && git rev-parse HEAD").strip()
    code, out = sync(A)
    check("a syncs its commit, exit 0", code == 0, out)
    code, out = sync(B)
    check("b: exit 1", code == 1, out)
    check("b: reported as git's own state, with the way out",
          re.search(r"proj1: git's own state \(\d+ files\)", out) and "-> srcsync keep proj1 mine|theirs" in out, out)
    check("each keeps its own branch", must(B, "cd ~/src/proj1 && git rev-parse main").strip() == head_b
          and must(HUB, "cat /src/proj1/.git/refs/heads/main").strip() == head_a and must(A, "cd ~/src/proj1 && git rev-parse main").strip() == head_a)
    code, out = sync(A)
    check("a again: exit 0, still on its commit", code == 0 and must(A, "cd ~/src/proj1 && git rev-parse HEAD").strip() == head_a, out)
    code, out = sh(B, "srcsync keep proj1 theirs")
    check("`srcsync keep proj1 theirs` on b exits 0", code == 0, out)
    code, fsck = sh(B, "cd ~/src/proj1 && git fsck --full --no-dangling")
    check("git fsck on b is clean", code == 0 and not re.search(r"error|missing|broken|fatal", fsck), fsck)
    check("git log -1 on b is a's", must(B, "cd ~/src/proj1 && git log -1") == must(A, "cd ~/src/proj1 && git log -1"))
    check("b's own commit is still in the object store", sh(B, "cd ~/src/proj1 && git cat-file -e %s" % head_b)[0] == 0)
    check("b's edit is still in its work tree", "from b" in must(B, "cat ~/src/proj1/file2.txt"))
    code, out = sync(B)
    check("the next run on b exits 0", code == 0, out)
    settle()

    global scenario
    scenario = "6'"
    # A project picked by a deeper path is named by that path, also in the way out.
    baseline()
    must(A, "mkdir -p ~/src/group/g && cd ~/src/group/g && for p in inner other; do mkdir $p && (cd $p && git init -q && echo $p > f.txt "
            "&& git add -A && git commit -q -m $p); done; srcsync")
    code, out = sh(B, "srcsync add group/g/inner && srcsync")
    found = sorted(must(B, "cd ~/src && find group -not -path '*/.git/*'").split())
    check("b picks group/g/inner and gets only that", code == 0 and found == ["group", "group/g", "group/g/inner", "group/g/inner/.git",
                                                                            "group/g/inner/f.txt"], out + str(found))
    must(A, "cd ~/src/group/g/inner && echo 'from a' >> f.txt && git commit -q -am a && srcsync")
    must(B, "cd ~/src/group/g/inner && echo 'from b, longer' >> f.txt && git commit -q -am b")
    code, out = sync(B)
    check("both committed there: the way out names the path b picked", code == 1 and "-> srcsync keep group/g/inner mine|theirs" in out
          and "\n  group/g/inner/f.txt\n" in out and "group/g/inner: git's own state" in out, out)
    code, out = sh(B, "srcsync keep group/g/inner theirs && srcsync")
    check("`keep group/g/inner theirs`: a's commit, next run exits 0, nothing else of group came along",
          code == 0 and must(B, "cd ~/src/group/g/inner && git log -1") == must(A, "cd ~/src/group/g/inner && git log -1")
          and sh(B, "test -e ~/src/group/g/other")[0] != 0, out)


# --- 7 and 8 ------------------------------------------------------------------------------------

def s7():
    baseline()
    must(B, "srcsync add proj2 && srcsync && srcsync")
    hub_before = tree(HUB, "proj1")
    must(B, "rm -rf ~/src/proj1")
    must(A, "echo 'edit on a' >> ~/src/proj2/two.txt && %s && srcsync" % STAGE)
    hub_before = tree(HUB, "proj1")
    code, out = sync(B)
    check("b deleted proj1: exit 1", code == 1, out)
    check("a note says so, and how to go on", re.search(r"proj1: deleted here, still on remote.*srcsync rm proj1.*srcsync add proj1", out), out)
    check("the other project still synced", "edit on a" in must(B, "cat ~/src/proj2/two.txt"), out)
    check("the hub keeps proj1, b stays without it", tree(HUB, "proj1") == hub_before and sh(B, "test -e ~/src/proj1")[0] != 0)
    code, out = sync(A)
    check("a: exit 0, still has proj1", code == 0 and not differ("proj1", containers=(A, HUB)), out)

    code, out = sh(B, "srcsync add proj1")
    check("`srcsync add proj1` brings it back on b", code == 0 and not differ("proj1", containers=(B, HUB)), out + differ("proj1", containers=(B, HUB)))
    check("it says how much it copied", re.search(r"proj1: copied from remote \([1-9]\d* items?\)", out), out)
    # What came back is what b and the hub agree on from here: b only looks, a takes its change out of the index.
    check("setup: looking rewrote b's index", look(B) and staged(B).strip())
    must(A, "cd ~/src/proj1 && git restore --staged file1.txt && srcsync")
    code, out = sync(B)
    check("after the copy back b only looked: it takes a's index, not its own", code == 0 and not staged(B).strip(), out + staged(B))
    code, out = sync(B)
    check("the next run on b exits 0", code == 0 and "deleted" not in out, out)

    code, out = sh(B, "srcsync rm proj1")
    check("`srcsync rm proj1`: off the list, files stay", code == 0 and must(B, "cat ~/.config/srcsync/projects").split() == ["proj2"]
          and not differ("proj1", containers=(B, HUB)), out)
    must(A, "echo new > ~/src/proj1/after-rm.txt && srcsync")
    code, out = sync(B)
    check("b no longer syncs proj1", code == 0 and sh(B, "test -e ~/src/proj1/after-rm.txt")[0] != 0 and sh(HUB, "test -e /src/proj1/after-rm.txt")[0] == 0, out)

    # The same from the other side: the hub lost a project that a has.
    must(HUB, "rm -rf /src/proj2")
    a_before = tree(A, "proj2")
    code, out = sync(A)
    check("missing on the hub: a exits 1 with a note, keeps its copy",
          code == 1 and re.search(r"proj2: deleted on remote, still here", out) and tree(A, "proj2") == a_before, out)
    code, out = sh(A, "srcsync add proj2")
    check("`srcsync add proj2` on a puts it back on the hub", code == 0 and not differ("proj2", containers=(A, HUB)), out)
    code, out = sync(A)
    check("then a's run exits 0", code == 0, out)

    global scenario
    scenario = "7'"
    # rm, then the files go, then the project is wanted again.
    baseline()
    hub_before = tree(HUB, "proj1")
    must(B, "srcsync rm proj1 && rm -rf ~/src/proj1")
    code, out = sh(B, "srcsync add proj1 && srcsync")
    check("rm, delete the files, add again: it comes back and the run exits 0",
          code == 0 and not differ("proj1", containers=(B, HUB)) and tree(HUB, "proj1") == hub_before, out)

    # On the machine that syncs everything, the note's own advice.
    baseline()
    must(A, "rm -rf ~/src/proj2 && echo 'still syncing' >> ~/src/proj1/file1.txt")
    hub_before = tree(HUB, "proj2")
    codes = [sync(A)[0], sh(A, "srcsync rm proj2")[0]]
    code, out = sync(A)
    check("a (*) deleted proj2 and ran `srcsync rm proj2`: runs go on with the note, the rest syncs",
          codes == [1, 0] and code == 1 and "proj2: deleted here, still on remote" in out and "still syncing" in must(HUB, "cat /src/proj1/file1.txt")
          and tree(HUB, "proj2") == hub_before, "%s %d\n%s" % (codes, code, out))
    must(A, "echo proj2 >> ~/src/.srcsyncignore")
    code, out = sync(A)
    check("with proj2 in the root's .srcsyncignore the run exits 0, the hub keeps proj2", code == 0 and tree(HUB, "proj2") == hub_before, out)

    baseline()
    hub_before = tree(HUB, "proj1")
    must(B, "rm -rf ~/src/proj1")
    code, out = sh(B, "srcsync keep proj1 mine")
    check("`keep proj1 mine` after deleting proj1: Unison's refusal is shown, the hub keeps it",
          code in (2, 3) and "completely emptied" in out and "wins" not in out and tree(HUB, "proj1") == hub_before, out)


def s8():
    baseline()
    must(A, "echo 'not synced yet' > ~/src/proj1/new.txt")
    hub_before, count = tree(HUB, "proj1", "proj2"), logins()
    for name, content in (("empty", ""), ("holding only a comment", "# nothing\\n\\n")):
        must(A, "printf '%s' > ~/.config/srcsync/projects" % content)
        code, out = sync(A)
        check("a projects file that is %s: refused" % name, code not in (0, 1) and "no projects picked" in out, out)
    must(A, "rm ~/.config/srcsync/projects")
    code, out = sync(A)
    check("no projects file: refused", code not in (0, 1) and "no projects picked" in out, out)
    check("nothing was synced, the hub not even contacted", tree(HUB, "proj1", "proj2") == hub_before and logins() == count)
    must(A, "echo nowhere > ~/.config/srcsync/projects")
    code, out = sync(A)
    check("only a project that exists nowhere: nothing synced", code != 0 and "nothing to sync" in out and tree(HUB, "proj1", "proj2") == hub_before, out)
    must(A, "echo '*' > ~/.config/srcsync/projects && sed -i s/:2222:/:2223:/ ~/.config/srcsync/config")
    code, out = sync(A)
    must(A, "sed -i s/:2223:/:2222:/ ~/.config/srcsync/config")
    check("a hub that doesn't answer: says so, exit code above 1", code not in (0, 1) and "can't connect to srcsync@hub" in out, out)
    code, out = sh(A, "SRCSYNC_CONFIG=/nonexistent srcsync")
    check("no config: says what it needs", code not in (0, 1) and "root = ~/src" in out and "remote = USER@HOST:PORT:/PATH" in out, out)


# --- 9, 10, 11 ----------------------------------------------------------------------------------

def s9():
    baseline()
    must(A, "head -c 24M /dev/urandom > ~/src/proj1/big.bin")
    slow(A, 16)
    first = subprocess.Popen(["docker", "exec", "-e", "TERM=xterm-256color", A, "bash", "-c", "srcsync"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(100):
        if sh(A, "pgrep -f 'unison srcsync' >/dev/null")[0] == 0:
            break
        time.sleep(0.1)
    code, out = sync(A)
    check("a second run while one is transferring: refused, says why", code not in (0, 1) and "another srcsync is running" in out, out)
    code, out = sh(A, "srcsync keep proj1 mine")
    check("`keep` meanwhile: refused the same way", code not in (0, 1) and "another srcsync is running" in out, out)
    check("the first is still running then", first.poll() is None)
    out = first.communicate()[0].decode("utf-8", "replace")
    slow(A, None)
    check("the first run finishes undisturbed", first.returncode == 0 and "1 transferred" in out
          and not differ("proj1/big.bin", containers=(A, HUB)), out)
    code, out = sync(A)
    check("afterwards a run works again", code == 0, out)


def s10():
    baseline()

    def one(name, container, command, expect=None):
        before = logins()
        code, out = sh(container, command)
        count = logins() - before
        check("%s: one login" % name, count == 1 and (expect is None or re.search(expect, out)), "%d logins, exit code %d\n%s" % (count, code, out))

    must(A, "echo change >> ~/src/proj1/file1.txt && echo new > ~/src/proj2/new.txt")
    one("a run that transfers", A, "srcsync", r"to remote\n  proj1\s+1\n  proj2\s+1\n")
    one("a run with nothing to do", A, "srcsync", "nothing to do")
    one("b's run", B, "srcsync", "from remote")
    look(B)
    must(A, STAGE)
    one("a's run after staging", A, "srcsync")
    one("a run that settles an index", B, "srcsync", "only looked at here")
    must(A, "echo 'a edit' >> ~/src/proj1/file2.txt")
    must(B, "echo 'b edit, longer' >> ~/src/proj1/file2.txt")
    one("a's run", A, "srcsync")
    one("a run that ends in a conflict", B, "srcsync", "left alone")
    one("`srcsync keep`", B, "srcsync keep proj1 mine", "this machine wins")
    one("`srcsync ls`", B, "srcsync ls")
    one("`srcsync add` of a new project", B, "srcsync add proj2")
    must(B, "srcsync && rm -rf ~/src/proj2")
    one("`srcsync add` that copies a project back", B, "srcsync add proj2", "copied from remote")

    # The one connection is closed again, also when the run is cut short.
    sessions = "grep -l 'sshd-sessio[n]' /proc/[0-9]*/cmdline | wc -l"
    check("no SSH session is left on the hub after all these runs", must(HUB, sessions).strip() == "0", must(HUB, sessions))
    must(A, "head -c 24M /dev/urandom > ~/src/proj1/big.bin")
    slow(A, 8)
    for name, signal in (("the terminal is closed (SIGHUP)", "HUP"), ("it is killed (SIGTERM)", "TERM")):
        run = subprocess.Popen(["docker", "exec", A, "bash", "-c", "srcsync"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
        for _ in range(100):
            if sh(A, "pgrep -f 'unison srcsync' >/dev/null")[0] == 0:
                break
            time.sleep(0.1)
        must(A, "sleep 1; pkill -%s -f 'python3 /usr/local/bin/srcsync'" % signal)
        run.wait()
        time.sleep(2)
        left = sh(A, "pgrep -a -x ssh; pgrep -a -f '^unison srcsync'; ls -d /tmp/srcsync-* 2>/dev/null")[1] + must(HUB, sessions).strip()
        check("%s mid-transfer: no ssh, no Unison, no session on the hub stays behind" % name, left == "0", left)
    slow(A, None)
    code, out = sync(A)
    check("the next run finishes the transfer", code == 0 and not differ("proj1/big.bin", containers=(A, HUB)), out)


def s11():
    summary = r"done in \d+ s: 1 transferred, 0 skipped, 0 failed"
    baseline()
    must(A, "head -c 48M /dev/urandom > ~/src/proj1/big1.bin")
    slow(A, 32)
    code, out = sh(A, "cd ~ && script -qec 'srcsync -y' /dev/null")
    pieces = [p for p in re.split(r"[\r\n]", out) if p.strip()]
    progress = [p for p in pieces if re.search(r"\d+%\s.*ETA", p)]
    check("on a terminal: exit 0", code == 0, out[-600:])
    check("on a terminal: a progress line that updates (%d updates)" % len(progress), len(progress) >= 5, repr(out[-1500:]))
    check("on a terminal: with amount, rate and time left",
          any(re.search(r"\d+%\s+\d+/\d+\s+\(.* of 48\.0 MiB\)\s+[\d.]+ [KM]iB/s\s+\d\d:\d\d:\d\d ETA", p) for p in progress), "\n".join(progress[-5:]))
    last = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", pieces[-1]).strip() if pieces else ""
    check("on a terminal: the summary line is the last thing shown", re.fullmatch(summary, last), repr(out[-400:]))
    check("on a terminal: each update fits the 80 columns", all(len(re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", p)) <= 80 for p in pieces),
          max(pieces, key=len))
    check("on a terminal: line wrapping is never left switched off", out.count("\x1b[?7l") == out.count("\x1b[?7h"), repr(out[:600]))

    must(A, "head -c 24M /dev/urandom > ~/src/proj1/big2.bin")
    code, out = sh(A, "cd ~ && set -o pipefail && srcsync | cat")
    slow(A, None)
    check("through a pipe: exit 0, ends with the summary line", code == 0 and re.fullmatch(summary, out.strip().split("\n")[-1]), out)
    check("through a pipe: no control characters", not control_characters(out), "%s\n%r" % (control_characters(out), out))
    check("both arrived", not differ("proj1/big1.bin", "proj1/big2.bin", containers=(A, HUB)))


# --- 12 -----------------------------------------------------------------------------------------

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


def s12():
    baseline()
    q = shlex.quote(ODD)
    must(A, NAMES)
    code, out = sync(A)
    check("a syncs a project full of awkward names, exit 0", code == 0, out)
    have = sorted(p for p in must(HUB, "cd /src/%s && find . -mindepth 1 -not -path './.git/*' -printf '%%P\\n'" % q).split("\n") if p)
    check("what travels arrived on the hub, what git ignores stayed", have == sorted(NAMES_ON_HUB),
          "missing: %s\nnot expected: %s" % (sorted(set(NAMES_ON_HUB) - set(have)), sorted(set(have) - set(NAMES_ON_HUB))))
    code, out = sh(B, "srcsync add %s && srcsync" % q)
    check("b adds it by name and gets it", code == 0 and not differ(ODD, containers=(B, HUB)), out + differ(ODD, containers=(B, HUB)))
    code, out = sh(B, "cd ~/src/%s && git fsck --full && git --no-optional-locks status --porcelain" % q)
    check("git on b: fsck clean, only the untracked file shows", code == 0 and out.strip() == '?? "my docs/un tracked [1] {x} *.txt"', out)
    code, out = sh(B, "srcsync ls")
    check("`srcsync ls` shows the name", code == 0 and re.search(r"^\* " + re.escape(ODD) + r"\s+here and on remote$", out, re.M), out)

    # b's own ignored files stay on b.
    must(B, "cd ~/src/%s && echo i > 'app/[slug]/b only.ign' && echo i > 'café/ö {1} *.ign' && echo n >> 'café/ü.txt'" % q)
    code, out = sync(B)
    have = sorted(p for p in must(HUB, "cd /src/%s && find . -mindepth 1 -not -path './.git/*' -printf '%%P\\n'" % q).split("\n") if p)
    check("b's ignored files with such names stay on b, its edit goes", code == 0 and have == sorted(NAMES_ON_HUB)
          and "n" in must(HUB, "cat /src/%s/café/ü.txt" % q), out)
    must(A, "srcsync")

    check("setup: looking rewrote b's index", look(B, ODD))
    must(A, "cd ~/src/%s && echo staged >> 'app/[slug]/page.tsx' && git add 'app/[slug]/page.tsx'" % q)
    want = staged(A, ODD)
    must(A, "srcsync")
    code, out = sync(B)
    check("a looked-only index in such a project is settled", code == 0 and "only looked at here" in out and staged(B, ODD) == want, out)

    must(A, "cd ~/src/%s && echo 'a edit' >> 'my docs/read me.txt' && echo 'a edit' >> 'star*name.txt' && srcsync" % q)
    must(B, "cd ~/src/%s && echo 'b edit, longer' >> 'my docs/read me.txt' && echo 'b edit, longer' >> 'star*name.txt'" % q)
    code, out = sync(B)
    check("a conflict in such files is listed by its full name",
          code == 1 and ("  %s/my docs/read me.txt\n" % ODD) in out and ("  %s/star*name.txt\n" % ODD) in out, out)
    code, out = sh(B, "srcsync keep %s mine" % q)
    check("`keep` works on the name", code == 0 and "2 to remote" in out and "b edit" in must(HUB, "cat /src/%s/star\\*name.txt" % q), out)
    settle("a, b and the hub agree on what travels", paths=tuple(ODD + "/" + p for p in NAMES_ON_HUB if not any(o.startswith(p + "/") for o in NAMES_ON_HUB)))


# --- 13 -----------------------------------------------------------------------------------------

def s13():
    baseline()
    must(B, "srcsync add proj2 && srcsync && srcsync")
    b_before = tree(B, "proj1")
    must(HUB, "find /src/proj1 -mindepth 1 -delete")
    must(B, "echo 'edit on b' >> ~/src/proj2/two.txt")
    code, out = sync(B)
    check("proj1 emptied on the hub: the run fails with Unison's exit code", code in (2, 3), out)
    check("Unison's own words are shown", "completely emptied in one replica" in out and "'proj1'" in out and "Aborting" in out, out)
    check("no control characters in that", not control_characters(out), control_characters(out))
    check("b's proj1 is untouched", tree(B, "proj1") == b_before)
    code, out = sh(B, "cd ~ && script -qec srcsync /dev/null")
    check("the same on a terminal", code in (2, 3) and "completely emptied in one replica" in out and "'proj1'" in out, out)
    must(HUB, "rmdir /src/proj1")
    code, out = sh(B, "srcsync add proj1 && srcsync")
    check("removing the empty folder on the hub and `srcsync add proj1` gets b going again",
          code == 0 and not differ("proj1", "proj2", containers=(B, HUB)), out)

    # A failed run synced nothing, so it may not count as "the last sync" for git's index.
    global scenario
    scenario = "13'"
    baseline()
    check("setup: looking rewrote b's index", look(B))
    must(B, "srcsync")
    must(A, STAGE)
    want = staged(A)
    must(HUB, "find /src/proj2 -mindepth 1 -delete")
    code, out = sync(A)
    check("a staged in proj1 and proj2 was emptied on the hub: the run fails", code in (2, 3) and "completely emptied" in out, out)
    must(HUB, "rmdir /src/proj2")
    must(A, "srcsync add proj2")
    code, out = sync(A)
    check("after the repair a's run exits 0", code == 0, out)
    check("what a staged before the failed run is still staged", staged(A) == want, staged(A))
    settle()
    check("and is staged on b too", staged(B) == want, staged(B))

    # Unison's fast check trusts size, time (to the second) and inode. A rewrite it can't see that way
    # is found when the file is about to be replaced: then Unison refuses, and the run must say so.
    scenario = "13''"
    baseline()
    must(B, "cd ~/src/proj1 && cp -p file2.txt /tmp/stamp && printf 'CONTENT 2\n' > file2.txt && touch -r /tmp/stamp file2.txt")
    code, out = sync(B)
    check("setup: Unison does not see b's same-size, same-second rewrite", code == 0 and "nothing to do" in out, out)
    must(A, "echo 'from a' >> ~/src/proj1/file2.txt && srcsync")
    code, out = sync(B)
    check("when a's version arrives, Unison refuses to replace b's file: exit 2, its reason and the file are shown",
          code == 2 and "Destination updated during synchronization" in out and "failed: proj1/file2.txt" in out, out)
    check("b's version is still there", must(B, "cat ~/src/proj1/file2.txt") == "CONTENT 2\n")
    must(B, "touch ~/src/proj1/file2.txt")
    code, out = sync(B)
    check("after a touch it is an ordinary conflict with a way out", code == 1 and re.search(r"left alone:\n\s+proj1/file2\.txt\n", out), out)

    # A git worktree points at its repo by absolute path. On a machine with another root (a Mac's
    # /Users/x/src next to a VM's /home/x/src) git fails there, and what it ignores is unknown.
    scenario = "13w"
    baseline()
    must(A, "cd ~/src/proj1 && git worktree add -q .wt/feature -b feature && srcsync")
    must(B, "rm -rf ~/src %s && mkdir ~/code && sed -i 's|^root = .*|root = ~/code|' ~/.config/srcsync/config && srcsync" % STATE)
    must(A, "echo 'from a' >> ~/src/proj1/file1.txt && srcsync")
    code, out = sync(B)
    must(B, "rm -rf ~/code && mkdir -p ~/src && sed -i 's|^root = .*|root = ~/src|' ~/.config/srcsync/config")
    check("a worktree whose repo path doesn't exist here is synced as a plain folder, and the run goes on",
          code in (0, 1) and "proj1/.wt/feature: git can't read" in out and "from remote" in out, out)


# --- 15: why, the keep-list, new rules, the switch, starting over -------------------------------

KEEP = r"""set -e
cd ~/src && mkdir keep && cd keep && git init -q
printf 'local/\n.env\n*.tfstate*\n.claude/settings.local.json\ndata/\n*.log\nnotes.md\nnode_modules/\n' > .gitignore
mkdir -p local .claude data tf src node_modules/dep
echo n > local/n.md; echo s > .env; echo t > tf/terraform.tfstate; echo b > tf/terraform.tfstate.backup
echo c > .claude/settings.local.json; echo d > data/d.bin; echo l > run.log; echo note > notes.md
echo x > src/x.txt; echo dep > node_modules/dep/index.js
git add -A && git commit -q -m one
mkdir -p ~/src/grp/inner && echo 'scratch' > ~/src/grp/.srcsyncignore && echo i > ~/src/grp/inner/i.txt && mkdir ~/src/grp/inner/scratch && echo s > ~/src/grp/inner/scratch/s.txt
echo '*' > ~/.config/srcsync/projects
"""


def hub_files(folder):
    return must(HUB, "cd /src && find %s -name .git -prune -o -type f -print | LC_ALL=C sort" % folder).split()


def s15():
    fresh()
    must(A, KEEP)
    code, out = sync(A)
    check("first run exits 0 and lists no new rules", code == 0 and "newly ignored" not in out, out)
    want = sorted("keep/" + f for f in (".gitignore", "local/n.md", ".env", "tf/terraform.tfstate", "tf/terraform.tfstate.backup",
                                       ".claude/settings.local.json", "src/x.txt"))
    check("what is always synced arrives, the rest of what git ignores doesn't", hub_files("keep") == want, hub_files("keep"))

    code, out = sh(A, "cd ~/src/keep && srcsync why local/n.md data run.log src/x.txt tf/terraform.tfstate node_modules/dep nothere /tmp . ~/src/grp/inner/scratch")
    lines = out.splitlines()

    def said(start, *words):
        return any(line.startswith(start) and all(w in line for w in words) for line in lines)
    check("why: synced although git ignores it, with the reason",
          said("synced   keep/local/n.md", "local/ is always synced") and said("synced   keep/tf/terraform.tfstate", "*.tfstate* is always synced"), out)
    check("why: ignored, with git's rule", said("ignored  keep/data", "keep/.gitignore: data/") and said("ignored  keep/run.log", "keep/.gitignore: *.log"), out)
    check("why: an ordinary file is synced", "synced   keep/src/x.txt" in lines, out)
    check("why: a never-synced name", said("ignored  keep/node_modules/dep", "node_modules is never synced"), out)
    check("why: a missing path and one outside the root", said("keep/nothere: no such file here") and said("/tmp: not inside"), out)
    check("why: a folder lists what is ignored below it", said("synced   keep") and said("  ignored  keep/data", "data/") and said("  ignored  keep/notes.md"), out)
    check("why: a .srcsyncignore rule", said("ignored  grp/inner/scratch", "grp/.srcsyncignore: scratch"), out)
    code, out2 = sh(A, "srcsync ignores")
    check("ignores lists paths with their rules", "keep/data\tkeep/.gitignore: data/" in out2 and "grp/inner/scratch\tgrp/.srcsyncignore: scratch" in out2, out2)

    must(A, "cd ~/src/keep && echo 'cache2/' >> .gitignore && mkdir cache2 && echo z > cache2/z && echo m > more.log")
    code, out = sync(A)
    check("a new rule is shown once, a new file under a known rule is not",
          code == 0 and "newly ignored" in out and "keep/cache2  (keep/.gitignore: cache2/)" in out and "more.log" not in out, out)
    code, out = sync(A)
    check("the next run doesn't repeat it", code == 0 and "newly ignored" not in out, out)

    must(A, "echo '!notes.md' > ~/src/keep/.srcsyncignore")
    code, out = sync(A)
    check("a !line syncs what git ignores", code == 0 and "keep/notes.md" in hub_files("keep"), out)
    code, out = sh(A, "srcsync why ~/src/keep/notes.md")
    check("why names that line", "synced   keep/notes.md  (git ignores it, but !notes.md in keep/.srcsyncignore)" in out, out)

    must(A, "echo 'gitignore = no' >> ~/.config/srcsync/config")
    code, out = sync(A)
    files = hub_files("keep")
    check("gitignore = no: everything is synced but the never-synced names",
          code == 0 and {"keep/data/d.bin", "keep/run.log", "keep/cache2/z"} <= set(files) and not any("node_modules" in f for f in files), out + str(files))
    code, out = sh(A, "cd ~/src/keep && srcsync why data node_modules")
    check("why agrees with the switch", "synced   keep/data  (git ignores it, but this machine doesn't follow .gitignore)" in out and "ignored  keep/node_modules" in out, out)
    must(A, "sed -i '/^gitignore/d' ~/.config/srcsync/config")

    # The two lists are settings: the built-in ones are only the default.
    code, out = sh(A, "srcsync defaults")
    check("`srcsync defaults` prints both lists, commented out", code == 0 and "#never = node_modules " in out and "#always = local/ .env " in out, out)
    must(A, "cd ~/src/keep && printf 'wanted/\\n*.keep\\n' >> .gitignore && mkdir wanted skipme1 && echo w > wanted/w.txt && echo k > x.keep "
            "&& echo s > skipme1/s.txt && echo 'changed' >> local/n.md && echo 'changed' >> .env "
            "&& printf 'never = node_modules skipme*\\nalways = wanted/ *.keep\\n' >> ~/.config/srcsync/config")
    code, out = sync(A)
    files = set(hub_files("keep"))
    check("`always` replaces the list: the new entries are synced",
          code == 0 and {"keep/wanted/w.txt", "keep/x.keep"} <= files, out + str(sorted(files)))
    check("what was on the old list is now ignored like anything git ignores",
          "changed" not in must(HUB, "cat /src/keep/local/n.md /src/keep/.env"), must(HUB, "cat /src/keep/local/n.md /src/keep/.env"))
    check("`never` replaces the list, and takes patterns", not any(f.startswith("keep/skipme1") for f in files), sorted(files))
    code, out = sh(A, "cd ~/src/keep && srcsync why wanted/w.txt local/n.md skipme1")
    check("why follows the settings", "synced   keep/wanted/w.txt  (git ignores it, but wanted/ is always synced)" in out
          and "ignored  keep/local" in out and "ignored  keep/skipme1  (skipme1 is never synced)" in out, out)
    must(A, "sed -i '/^never/d; /^always/d' ~/.config/srcsync/config && cd ~/src/keep && rm -rf skipme1 && srcsync")

    # A rule also holds for what only the remote has: nothing is deleted there, nothing comes here.
    must(HUB, "cd /src/keep && echo big > src/only-remote.bin && echo t > src/x.tmp && echo y > 'odd [1].dat' && echo s > src/stays.txt")
    must(A, "printf '!notes.md\\n/src/only-remote.bin\\n*.tmp\\nodd [[]1].dat\\n' > ~/src/keep/.srcsyncignore")
    code, out = sync(A, "-n -v")
    check("a rule for a file that only the remote has: the plan leaves it out, and still brings what no rule names",
          code == 0 and not re.search(r"only-remote|x\.tmp|odd \[1\]", out) and "keep/src/stays.txt" in out, out)
    code, out = sync(A, "--mine-wins")
    files = hub_files("keep")
    check("--mine-wins doesn't delete it on the remote", {"keep/src/only-remote.bin", "keep/src/x.tmp", "keep/odd [1].dat"} <= set(must(HUB, "cd /src && find keep -type f").splitlines())
          and "keep/src/stays.txt" not in files, out + str(files))
    code, out = sync(A)
    check("and a plain run doesn't bring it here", code == 0 and sh(A, "ls ~/src/keep/src/only-remote.bin ~/src/keep/src/x.tmp 2>/dev/null")[1].strip() == "", out)
    must(HUB, "cd /src/keep && rm -rf src/only-remote.bin src/x.tmp 'odd [1].dat'")
    must(A, "echo '!notes.md' > ~/src/keep/.srcsyncignore && srcsync")

    # A nested pick takes the ignore files above it along.
    must(B, "srcsync add grp/inner keep && srcsync")
    check("a nested pick gets the ignore file above it, and obeys it",
          must(B, "cd ~/src && find grp -type f | LC_ALL=C sort").split() == ["grp/.srcsyncignore", "grp/inner/i.txt"], must(B, "find ~/src/grp"))

    # A machine that lost its state (rebuilt), and one whose state is older than the hub's (rolled back).
    before = tree(HUB, "keep")
    must(B, "rm -rf %s" % STATE)
    code, out = sync(B)
    check("state lost on b: the run starts over by itself and changes nothing", code == 0 and tree(HUB, "keep") == before and not differ("keep", containers=(B, HUB)), out)
    must(B, "cp -a %s /tmp/old-state" % STATE)
    must(A, "echo later >> ~/src/keep/src/x.txt && srcsync")
    must(B, "srcsync && rm -rf %s && mv /tmp/old-state %s" % (STATE, STATE))
    code, out = sync(B)
    check("state rolled back on b: Unison refuses, and the way out is named", code >= 2 and "srcsync --fresh" in out, out)
    code, out = sync(B, "--fresh")
    check("--fresh goes through", code == 0 and not differ("keep", containers=(B, HUB)), out)

    # An emptied project folder is treated like a deleted one.
    must(B, "find ~/src/keep -mindepth 1 -delete")
    code, out = sync(B)
    check("an emptied folder: left alone with a note, the hub keeps it", code == 1 and "keep: deleted here" in out and tree(HUB, "keep") != "" and "keep/src/x.txt" in hub_files("keep"), out)
    code, out = sh(B, "rmdir ~/src/keep; srcsync add keep && srcsync")
    check("add brings it back", code == 0 and not differ("keep", containers=(B, HUB)), out)


# --- 16: the first sync against a copy -----------------------------------------------------------

def s16():
    """The hub holds yesterday's copy of a; Unison knows nothing of either yet."""
    baseline()
    # Yesterday's copy: an old version of a file, a file a has since deleted, a folder a has since deleted,
    # the same content with another time, and a project a no longer has.
    must(A, "rm -rf %s" % STATE)
    must(HUB, "rm -rf /home/srcsync/.unison/* && cd /src && echo 'content 1 yesterday' > proj1/file1.txt && touch -d '2026-12-31 09:00' proj1/file1.txt && echo gone > proj1/deleted-since.txt "
              "&& echo 'newer on the hub' > proj1/file3.txt && touch -d '2030-01-01 12:00' proj1/file3.txt && mkdir proj1/olddir && echo o > proj1/olddir/o.txt && touch -d '2026-12-30 10:00' proj1/file2.txt && mkdir oldproject && echo p > oldproject/p.txt")
    must(A, "echo 'new on a' > ~/src/proj1/new-on-a.txt")
    hub_before, a_before = tree(HUB, "proj1", "proj2", "oldproject"), tree(A, "proj1", "proj2")

    code, out = sync(A, "-n --mine-wins")
    check("-n --mine-wins: exit 0 and says what would go", code == 0 and re.search(r"^to remote\n  proj1\s+\d+\s+\(2 deletions on remote, 1 newer on remote\)$", out, re.M) and out.rstrip().endswith("dry run: nothing changed"), out)
    check("it warns about the file that is newer on the remote", re.search(r"^newer on remote than here.*\n  proj1/file3\.txt   \(here 20.*, remote 2030-01-01", out, re.M), out)
    code, out = sync(A, "-n --mine-wins -v")
    check("-v lists every file", code == 0 and "      proj1/deleted-since.txt   (will be deleted on remote)" in out and "      proj1/file3.txt   (newer on remote)" in out
          and "      proj1/new-on-a.txt\n" in out, out)
    code, out = sync(A, "-n --mine-wins")
    check("it names the project only the remote has, and what becomes of it",
          re.search(r"^only on remote: --mine-wins leaves it alone, a plain run would copy it here\n  oldproject$", out, re.M), out)
    check("nothing changed on either side", tree(HUB, "proj1", "proj2", "oldproject") == hub_before and tree(A, "proj1", "proj2") == a_before)
    code, out = sync(A, "-n")
    check("-n without --mine-wins shows what a plain first run would do: conflicts, and files coming back",
          code == 0 and "changed on both" in out and "from remote" in out and tree(A, "proj1", "proj2") == a_before, out)

    code, out = sync(A, "--mine-wins")
    check("--mine-wins: exit 1 for the project left alone, nothing else skipped", code == 1 and "changed on both" not in out and re.search(r"^only on remote:.*\n  oldproject$", out, re.M), out)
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
    check("-n counts a deletion", code == 0 and re.search(r"^to remote\n  proj1\s+2\s+\(1 deletion on remote\)$", out, re.M) and "dry run: nothing changed" in out and not differ("proj2", containers=(A, HUB)), out)
    code, out = sync(A)
    check("and the run after it does it", code == 0 and re.search(r"^to remote\n  proj1\s+2\s+\(1 deletion on remote\)$", out, re.M) and not differ("proj1", containers=(A, HUB)), out)


# --- 17: at a terminal ----------------------------------------------------------------------------

def s17():
    """A person at a terminal sees the plan and is asked; a script is not."""
    def terminal(container, command, answer=None):
        feed = "printf '%s\\n' %s | " % ("%s", answer) if answer else ""
        code, out = sh(container, "cd ~ && %stimeout 120 script -qec %s /dev/null" % (feed, shlex.quote(command)))
        # What a person sees: without the codes that redraw the progress line.
        return code, re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out).replace("\r\n", "\n").replace("\r", "\n")

    baseline()
    must(A, "echo 'edit on a' >> ~/src/proj1/file1.txt && rm ~/src/proj1/file2.txt")
    hub_before = tree(HUB, "proj1")
    code, out = terminal(A, "srcsync", "n")
    plan = re.search(r"^to remote\n  proj1\s+2\s+\(1 deletion on remote\)$", out, re.M)
    check("the plan is shown and the question asked", plan and "go ahead? [y/N]" in out, out)
    check("answered n: nothing changed, exit 1", code == 1 and "nothing changed" in out and tree(HUB, "proj1") == hub_before, out)
    code, out = terminal(A, "srcsync")
    check("no answer at all counts as no", code == 1 and "go ahead? [y/N]" in out and tree(HUB, "proj1") == hub_before, out)
    code, out = terminal(A, "srcsync", "y")
    check("answered y: it syncs", code == 0 and "go ahead? [y/N]" in out and re.search(r"done in \d+ s: 2 transferred, 0 skipped, 0 failed", out)
          and not differ("proj1", containers=(A, HUB)), out)
    check("the plan is not printed a second time", len(re.findall(r"^to remote$", out, re.M)) == 1, out)
    code, out = terminal(A, "srcsync")
    check("nothing to do: said so, no question", code == 0 and "nothing to do" in out and "go ahead" not in out, out)
    must(A, "echo 'again' >> ~/src/proj1/file1.txt")
    code, out = terminal(A, "srcsync -y")
    check("-y at a terminal: no question", code == 0 and "go ahead" not in out and re.search(r"^to remote\n  proj1\s+1$", out, re.M), out)
    must(A, "echo 'once more' >> ~/src/proj1/file1.txt")
    code, out = sync(A)
    check("without a terminal: no question, it syncs", code == 0 and "go ahead" not in out and not differ("proj1", containers=(A, HUB)), out)

    must(B, "srcsync && rm ~/src/proj1/sub/data.txt && srcsync")
    code, out = sync(A, "-n -v")
    check("a deletion coming from the remote says where it will happen",
          re.search(r"^from remote\n  proj1\s+1\s+\(1 deletion here\)\n      proj1/sub/data.txt   \(will be deleted here\)$", out, re.M), out)
    code, out = sync(A, "-v")
    check("and after the run that it did", code == 0 and "      proj1/sub/data.txt   (deleted here)" in out, out)

    # Two sides changed the same file: shown in the plan, nothing to confirm.
    must(B, "srcsync && echo 'b' >> ~/src/proj1/file3.txt && srcsync")
    must(A, "echo 'a' >> ~/src/proj1/file3.txt")
    code, out = terminal(A, "srcsync")
    check("only a conflict: listed, no question, exit 1", code == 1 and "changed on both machines, left alone" in out and "proj1/file3.txt" in out
          and "go ahead" not in out, out)

    # A machine without Unison's memory, and the same files as the remote: the run goes through unasked.
    must(A, "srcsync keep proj1 mine")
    must(B, "srcsync && rm -rf %s" % STATE)
    code, out = terminal(B, "srcsync")
    check("first run with nothing to copy: no question, and the memory is there afterwards",
          code == 0 and "go ahead" not in out and must(B, "ls %s/unison | grep -c '^ar'" % STATE).strip() != "0", out)


# --- 14: the Mac itself -------------------------------------------------------------------------

def s14():
    """Python 3.9, Unison 2.54 and macOS against the hub on 127.0.0.1:22022, in test/local only."""
    local = os.path.join(TEST, "local")
    if not shutil.which("unison") or not os.path.exists(os.path.join(local, "config", "config")):
        return skip("srcsync on this Mac", "no unison here, or no test/local/config")
    root, state = os.path.join(local, "src"), os.path.join(local, "state")
    env = dict(os.environ, SRCSYNC_CONFIG=os.path.join(local, "config"), SRCSYNC_STATE=state, GIT_CONFIG_GLOBAL="/dev/null",
               GIT_CONFIG_SYSTEM="/dev/null", GIT_AUTHOR_NAME="Test Dev", GIT_AUTHOR_EMAIL="dev@test.invalid",
               GIT_COMMITTER_NAME="Test Dev", GIT_COMMITTER_EMAIL="dev@test.invalid", TERM="xterm-256color")

    def mac(script, cwd=root):
        r = subprocess.run(["bash", "-c", script], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return r.returncode, r.stdout.decode("utf-8", "replace")

    srcsync = "/usr/bin/python3 " + shlex.quote(os.path.join(TOP, "srcsync"))
    fresh()
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(state, ignore_errors=True)
    os.makedirs(root)
    with open(os.path.join(local, "config", "projects"), "w") as f:
        f.write("*\n")
    code, out = mac("mkdir macproj && cd macproj && git init -q -b main && echo one > one.txt && printf 'local/\\nnode_modules/\\n' > .gitignore && "
                    "mkdir local node_modules && echo n > local/notes.md && echo x > node_modules/x.js && git add -A && git commit -q -m one")
    if code != 0:
        raise RuntimeError(out)
    version = mac("/usr/bin/python3 --version")[1].strip()
    code, out = mac(srcsync)
    check("first sync from the Mac (%s) exits 0" % version, code == 0 and re.search(r"^to remote\n  macproj\s+1$", out, re.M), out)
    have = sorted(must(HUB, "cd /src/macproj && find . -mindepth 1 -not -path './.git/*' -printf '%P\\n'").split())
    check("the hub has what travels", have == [".git", ".gitignore", "local", "local/notes.md", "one.txt"], have)
    code, out = mac(srcsync)
    check("second run: nothing to do", code == 0 and "nothing to do" in out, out)
    must(B, "srcsync add macproj && srcsync && cd ~/src/macproj && git status >/dev/null && echo two >> one.txt && git commit -q -am 'second, on b' && srcsync")
    code, out = mac("cd macproj && git status >/dev/null && git diff >/dev/null; cd .. && " + srcsync)
    check("b committed, the Mac only looked: exit 0, on b's commit",
          code == 0 and "left alone" not in out and mac("git -C macproj log -1 --format=%H")[1] == must(B, "cd ~/src/macproj && git log -1 --format=%H"), out)
    code, out = mac("git -C macproj --no-optional-locks status --porcelain")
    check("clean tree on the Mac", code == 0 and not out.strip(), out)
    code, out = mac(srcsync + " ls")
    check("`srcsync ls` on the Mac", code == 0 and re.search(r"^\* macproj\s+here and on remote$", out, re.M), out)

    # Decomposed names (u + combining dots): git on macOS reports them composed.
    mac("cd macproj && echo '*.pdf' >> .gitignore && git commit -q -am pdf")
    for name in ("U\u0308bersicht.pdf", "U\u0308bersicht.txt", "Notf\u00e4lle.pdf", "Notf\u00e4lle.txt"):
        with open(os.path.join(root, "macproj", name), "w") as f:
            f.write("x\n")
    mac("cd macproj && git add -A && git commit -q -m names")
    code, out = mac(srcsync)
    have = must(HUB, "cd /src/macproj && ls").split()
    check("names with an umlaut, composed or not: the ignored ones stay on the Mac, the tracked ones travel",
          code == 0 and have == ["Notf\u00e4lle.txt", "local", "one.txt", "\u00dcbersicht.txt"], "%s\n%r" % (out, have))
    code, out = sync(B)
    status = must(B, "cd ~/src/macproj && git --no-optional-locks status --porcelain")
    check("b gets them and git there sees a clean tree", code == 0 and "from remote" in out and not status.strip(), out + status)
    code, out = mac(srcsync)
    check("the Mac's next run has nothing to do", code == 0 and "nothing to do" in out, out)


SCENARIOS = {"1": s1, "2": s2, "3": s3, "4": s4, "5": s5, "6": s6, "7": s7, "8": s8, "9": s9, "10": s10, "11": s11, "12": s12,
             "13": s13, "14": s14, "15": s15, "16": s16, "17": s17}
TITLES = {"1": "the hub", "2": "first sync", "3": "second run", "4": "an index that was only looked at", "5": "conflict in a working file",
          "6": "both committed", "7": "a deleted project", "8": "empty projects file", "9": "two runs at once", "10": "one SSH login per run",
          "11": "progress", "12": "names", "13": "what Unison refuses", "14": "from the Mac",
          "15": "why, the keep-list, new rules, the switch, starting over", "16": "the first sync against a copy", "17": "at a terminal"}


def main(wanted):
    global scenario
    if "3" in wanted and "2" not in wanted:
        wanted = ["2"] + wanted
    for number in wanted or list(SCENARIOS):
        scenario = number
        print("--- %s: %s" % (number, TITLES[number]), flush=True)
        try:
            SCENARIOS[number]()
        except Exception as error:  # a broken scenario is a failed one, the others still run
            check("ran to its end", False, error)
    print("\n%d failed" % len(failed) if failed else "\nall ok", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
