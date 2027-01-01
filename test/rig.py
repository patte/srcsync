"""The machines the scenarios run on (see run.sh), and what the scenarios share."""
import difflib
import os
import re
import shlex
import subprocess

RIG = os.environ.get("RIG", "1")
A, B, HUB = (f"srcsync-test-{RIG}-{name}" for name in ("a", "b", "hub"))
TEST = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(TEST)
STATE = "~/.local/state/srcsync"

failed = []


# --- plumbing -----------------------------------------------------------------------------------

def sh(container, script, user=None, timeout=900):
    """A bash script in a container, with a login's TERM but no terminal. -> (exit code, output)"""
    script = "exec 2>&1; " + script  # docker forwards two streams in any order
    command = ["docker", "exec", "-e", "TERM=xterm-256color"] + (["-u", user] if user else [])
    r = subprocess.run(command + [container, "bash", "-c", script], stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, check=False)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def must(container, script, user=None):
    code, out = sh(container, script, user)
    if code != 0:
        raise RuntimeError(f"setup step failed ({code}) in {container}: {script}\n{out}")
    return out


def sync(container, arguments=""):
    return sh(container, "cd ~ && srcsync " + arguments)


def screen(text):
    """What a person sees: without the codes that redraw the progress line."""
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text).replace("\r\n", "\n").replace("\r", "\n")


def terminal(container, command, *answers):
    """A command at a terminal, with someone who types these answers. -> (exit code, what they see)"""
    feed = f"printf '%s\\n' {' '.join(shlex.quote(a) for a in answers)} | " if answers else ""
    code, out = sh(container, f"cd ~ && {feed}timeout 60 script -qec {shlex.quote(command)} /dev/null")
    return code, screen(out)


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name, flush=True)
    if not ok:
        failed.append(name)
        for line in str(detail).rstrip().splitlines()[-40:]:
            print("       | " + line, flush=True)
    return ok


def skip(name, why):
    print(f"skip {name} ({why})", flush=True)


def root_of(container):
    return "/src" if container == HUB else "/home/dev/src"


def tree(container, *paths):
    """Type, mode, size, link target and hash of everything below these paths. Without git's message
    files, which don't travel."""
    q = " ".join(shlex.quote(p) for p in paths)
    return "".join(line for line in _tree(container, q).splitlines(True) if "_EDITMSG" not in line)


def _tree(container, q):
    return must(container, rf"""cd {root_of(container)} && {{ find {q} -mindepth 0 \( -type d -printf 'd %p\n' -o -type l -printf 'l %p -> %l\n' """
                           rf"""-o -type f -printf 'f %p %m %s\n' \) ; find {q} -type f -print0 | xargs -0 -r sha256sum; }} 2>&1 | LC_ALL=C sort""")


def differ(*paths, containers=(A, B, HUB)):
    """'' when these paths are the same everywhere and hold files, else what differs. Two empty folders are equal too,
    but never what a scenario wants to see."""
    first = tree(containers[0], *paths)
    out = "".join(f"{p}: no files\n" for p in paths if not re.search("^f ", tree(containers[0], p), re.MULTILINE))
    for c in containers[1:]:
        other = tree(c, *paths)
        if other != first:
            delta = [line for line in difflib.unified_diff(first.splitlines(), other.splitlines(), containers[0], c, lineterm="", n=0)]
            out += "\n".join(delta[:30]) + "\n"
    return out


def logins():
    r = subprocess.run(["docker", "logs", HUB], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    return r.stdout.decode("utf-8", "replace").count("Accepted publickey for")


def slow(container, mbit):
    """Limit what the container sends; None lifts it."""
    rule = f"tc qdisc add dev eth0 root tbf rate {mbit}mbit burst 256kb latency 400ms" if mbit else "true"
    must(container, "tc qdisc del dev eth0 root 2>/dev/null; " + rule, user="0")


def restart_hub():
    """A new container with the same data and another hostname. -> the two hostnames"""
    before = must(HUB, "cat /etc/hostname")
    subprocess.run([os.path.join(TEST, "run.sh"), "hub"], check=True)
    must(A, "for i in $(seq 50); do ssh-keyscan -p 2222 hub 2>/dev/null | grep -q . && exit; sleep 0.1; done; exit 1")
    return before, must(HUB, "cat /etc/hostname")


def control_characters(text):
    return sorted({repr(c) for c in text if (ord(c) < 32 and c != "\n") or ord(c) == 127})


def fresh():
    slow(A, None)
    for c in (A, B):
        must(c, f"rm -rf ~/src {STATE} ~/.config/srcsync/projects && mkdir ~/src; "
                "sed -i -E '/^(never|always|gitignore) *=/d' ~/.config/srcsync/config; git config --global --unset core.checkStat; git config --global --unset core.trustctime; rm -f ~/.config/git/ignore")
    must(HUB, "find /src /home/srcsync/.unison -mindepth 1 -delete")


def follow_gitignore(*containers):
    """Until the next fresh(): what git ignores isn't synced."""
    for c in containers:
        must(c, "echo 'gitignore = yes' >> ~/.config/srcsync/config")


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
    must(B, "srcsync track proj1" + " && srcsync" * b_runs)


STAGE = "cd ~/src/proj1 && echo 'staged by a' >> file1.txt && git add file1.txt"  # a stages a change


def index_sha(container, project="proj1"):
    return must(container, f"sha256sum < {root_of(container)}/{shlex.quote(project)}/.git/index").split()[0]


def look(container, project="proj1"):
    """git status and git diff, as a person or a prompt would run them. -> did .git/index change?"""
    before = index_sha(container, project)
    must(container, f"cd ~/src/{shlex.quote(project)} && git status >/dev/null && git diff >/dev/null")
    return index_sha(container, project) != before


def staged(container, project="proj1"):
    return must(container, f"cd ~/src/{shlex.quote(project)} && git diff --cached")


def git_state(container, project="proj1"):
    """What a handover must carry, read without writing the index."""
    return must(container, f"cd ~/src/{shlex.quote(project)} && export GIT_OPTIONAL_LOCKS=0 && git status --porcelain=v2 --branch && echo '## stash' && git stash list "
                           "&& echo '## staged' && git diff --cached && echo '## log' && git log --all --format='%H %D %s'")


def settle(name="a, b and the hub agree", paths=("proj1",)):
    """Two more runs must leave nothing to do, and the three copies the same."""
    codes = [sync(A)[0], sync(B)[0], sync(A)[0]]
    check(name, codes == [0, 0, 0] and not differ(*paths), f"exit codes {codes}\n{differ(*paths)}")
