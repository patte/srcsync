"""The run itself: one at a time, one login, progress, the question, and what can go wrong."""
import re
import shlex
import subprocess
import time

from rig import (
    HUB,
    STAGE,
    STATE,
    A,
    B,
    baseline,
    check,
    control_characters,
    differ,
    logins,
    look,
    must,
    restart_hub,
    settle,
    sh,
    slow,
    staged,
    sync,
    tree,
)
from scenarios import scenario
from scenarios.rules import hub_files, keep_repo


@scenario
def two_at_once():
    """A second run is refused."""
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


@scenario
def one_login():
    """One SSH login per command, closed again whatever happens."""
    baseline()

    def one(name, container, command, expect=None):
        before = logins()
        code, out = sh(container, command)
        count = logins() - before
        check(f"{name}: one login", count == 1 and (expect is None or re.search(expect, out)), f"{count} logins, exit code {code}\n{out}")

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
        must(A, f"sleep 1; pkill -{signal} -f 'python3 /usr/local/bin/srcsync'")
        run.wait()
        time.sleep(2)
        left = sh(A, "pgrep -a -x ssh; pgrep -a -f '^unison srcsync'; ls -d /tmp/srcsync-* 2>/dev/null")[1] + must(HUB, sessions).strip()
        check(f"{name} mid-transfer: no ssh, no Unison, no session on the hub stays behind", left == "0", left)
    slow(A, None)
    code, out = sync(A)
    check("the next run finishes the transfer", code == 0 and not differ("proj1/big.bin", containers=(A, HUB)), out)


@scenario
def progress():
    """On a terminal and through a pipe."""
    summary = r"done in \d+ s: 1 transferred, 0 skipped, 0 failed"
    baseline()
    must(A, "head -c 48M /dev/urandom > ~/src/proj1/big1.bin")
    slow(A, 32)
    code, out = sh(A, "cd ~ && script -qec 'srcsync -y' /dev/null")
    pieces = [p for p in re.split(r"[\r\n]", out) if p.strip()]
    progress = [p for p in pieces if re.search(r"\d+%\s.*ETA", p)]
    check("on a terminal: exit 0", code == 0, out[-600:])
    check(f"on a terminal: a progress line that updates ({len(progress)} updates)", len(progress) >= 5, repr(out[-1500:]))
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
    check("through a pipe: no control characters", not control_characters(out), f"{control_characters(out)}\n{out!r}")
    check("both arrived", not differ("proj1/big1.bin", "proj1/big2.bin", containers=(A, HUB)))


@scenario
def at_a_terminal():
    """A person at a terminal sees the plan and is asked; a script is not."""
    def terminal(container, command, answer=None):
        feed = "printf '{}\\n' {} | ".format("%s", answer) if answer else ""
        code, out = sh(container, f"cd ~ && {feed}timeout 120 script -qec {shlex.quote(command)} /dev/null")
        # What a person sees: without the codes that redraw the progress line.
        return code, re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out).replace("\r\n", "\n").replace("\r", "\n")

    baseline()
    must(A, "echo 'edit on a' >> ~/src/proj1/file1.txt && rm ~/src/proj1/file2.txt")
    hub_before = tree(HUB, "proj1")
    code, out = terminal(A, "srcsync", "n")
    plan = re.search(r"^to remote\n  proj1\s+2\s+\(1 deletion on remote\)$", out, re.MULTILINE)
    check("the plan is shown and the question asked", plan and "go ahead? [y/N]" in out, out)
    check("answered n: nothing changed, exit 1", code == 1 and "nothing changed" in out and tree(HUB, "proj1") == hub_before, out)
    code, out = terminal(A, "srcsync")
    check("no answer at all counts as no", code == 1 and "go ahead? [y/N]" in out and tree(HUB, "proj1") == hub_before, out)
    code, out = terminal(A, "srcsync", "y")
    check("answered y: it syncs", code == 0 and "go ahead? [y/N]" in out and re.search(r"done in \d+ s: 2 transferred, 0 skipped, 0 failed", out)
          and not differ("proj1", containers=(A, HUB)), out)
    check("the plan is not printed a second time", len(re.findall(r"^to remote$", out, re.MULTILINE)) == 1, out)
    code, out = terminal(A, "srcsync")
    check("nothing to do: said so, no question", code == 0 and "nothing to do" in out and "go ahead" not in out, out)
    must(A, "echo 'again' >> ~/src/proj1/file1.txt")
    code, out = terminal(A, "srcsync -y")
    check("-y at a terminal: no question", code == 0 and "go ahead" not in out and re.search(r"^to remote\n  proj1\s+1$", out, re.MULTILINE), out)
    must(A, "echo 'once more' >> ~/src/proj1/file1.txt")
    code, out = sync(A)
    check("without a terminal: no question, it syncs", code == 0 and "go ahead" not in out and not differ("proj1", containers=(A, HUB)), out)

    must(B, "srcsync && rm ~/src/proj1/sub/data.txt && srcsync")
    code, out = sync(A, "-n -v")
    check("a deletion coming from the remote says where it will happen",
          re.search(r"^from remote\n  proj1\s+1\s+\(1 deletion here\)\n      proj1/sub/data.txt   \(will be deleted here\)$", out, re.MULTILINE), out)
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
    must(B, f"srcsync && rm -rf {STATE}")
    code, out = terminal(B, "srcsync")
    check("first run with nothing to copy: no question, and the memory is there afterwards",
          code == 0 and "go ahead" not in out and must(B, f"ls {STATE}/unison | grep -c '^ar'").strip() != "0", out)


@scenario
def failed_run_is_no_sync():
    """A failed run synced nothing, so it may not count as "the last sync" for git's index."""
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


@scenario
def rewrite_unison_cannot_see():
    """Unison's fast check trusts size, time (to the second) and inode. A rewrite it can't see that way is found when
    the file is about to be replaced: then Unison refuses, and the run must say so."""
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


@scenario
def hostnames_change():
    """The hub's container gets a new hostname at every start, a Mac one with every network. Both keep their memory."""
    baseline()
    must(A, "cd ~/src/proj1 && rm file1.txt && echo more >> file2.txt && srcsync")
    names = restart_hub()
    check("setup: the restarted hub has another hostname", names[0] != names[1], names)
    code, out = sync(B)
    check("hub restarted: a's deletion arrives on b and the file stays gone", code == 0 and "1 deletion here" in out
          and sh(HUB, "test -e /src/proj1/file1.txt")[0] != 0 and not differ("proj1"), out)
    must(A, "cd ~/src/proj1 && rm file3.txt && echo more >> file2.txt && srcsync")
    subprocess.run(["docker", "exec", "-u", "0", B, "python3", "-c", "import socket; socket.sethostname('elsewhere')"], check=True)
    code, out = sync(B)
    name = must(B, "hostname").strip()
    subprocess.run(["docker", "exec", "-u", "0", B, "python3", "-c", "import socket; socket.sethostname('b')"], check=True)
    check("b has another hostname: the same", name == "elsewhere" and code == 0 and "1 deletion here" in out and not differ("proj1"), name + out)
    settle()


@scenario
def state_lost_or_rolled_back():
    """A machine that was rebuilt, and one whose state is older than the hub's."""
    keep_repo()
    must(B, "srcsync add grp/inner keep && srcsync")
    before = tree(HUB, "keep")
    must(B, f"rm -rf {STATE}")
    code, out = sync(B)
    check("state lost on b: the run starts over by itself and changes nothing", code == 0 and tree(HUB, "keep") == before and not differ("keep", containers=(B, HUB)), out)
    must(B, f"cp -a {STATE} /tmp/old-state")
    must(A, "echo later >> ~/src/keep/src/x.txt && srcsync")
    must(B, f"srcsync && rm -rf {STATE} && mv /tmp/old-state {STATE}")
    code, out = sync(B)
    check("state rolled back on b: Unison refuses, and the way out is named", code >= 2 and "srcsync --fresh" in out, out)
    code, out = sync(B, "--fresh")
    check("--fresh goes through", code == 0 and not differ("keep", containers=(B, HUB)), out)


@scenario
def emptied_here():
    """An emptied project folder is treated like a deleted one."""
    keep_repo()
    must(B, "srcsync add grp/inner keep && srcsync")
    must(B, "find ~/src/keep -mindepth 1 -delete")
    code, out = sync(B)
    check("an emptied folder: left alone with a note, the hub keeps it", code == 1 and "keep: deleted here" in out and tree(HUB, "keep") != "" and "keep/src/x.txt" in hub_files("keep"), out)
    code, out = sh(B, "rmdir ~/src/keep; srcsync add keep && srcsync")
    check("add brings it back", code == 0 and not differ("keep", containers=(B, HUB)), out)
