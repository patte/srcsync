"""The run itself: one at a time, one login, progress, the question, and what can go wrong."""
import difflib
import os
import re
import subprocess
import time

from rig import (
    HUB,
    STAGE,
    STATE,
    TOP,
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
    screen,
    settle,
    sh,
    slow,
    staged,
    sync,
    terminal,
    tree,
)
from scenarios import scenario
from scenarios.rules import hub_files, keep_repo


def fake_unison(script):
    """A Unison on A, found first in ~/fake, that says what the script says."""
    must(A, f"rm -rf ~/fake && mkdir ~/fake && cat > ~/fake/unison <<'END'\n#!/bin/bash\n{script}\nEND\nchmod +x ~/fake/unison")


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
    one("a run that ends in a conflict", B, "srcsync", "changed here and on the remote")
    one("`srcsync keep`", B, "srcsync keep proj1 mine", "this machine wins")
    one("`srcsync ls`", B, "srcsync ls")
    one("`srcsync track` of a new project", B, "srcsync track proj2")
    must(B, "srcsync && rm -rf ~/src/proj2")
    one("`srcsync track` that copies a project back", B, "srcsync track proj2", "brings it over")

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
    check("a run says the same before it does it", code == 0 and "      proj1/sub/data.txt   (will be deleted here)" in out
          and sh(A, "test -e ~/src/proj1/sub/data.txt")[0] != 0, out)

    # Two sides changed the same file: shown in the plan, nothing to confirm.
    must(B, "srcsync && echo 'b' >> ~/src/proj1/file3.txt && srcsync")
    must(A, "echo 'a' >> ~/src/proj1/file3.txt")
    code, out = terminal(A, "srcsync")
    check("only a conflict: listed, no question, exit 1", code == 1 and "\nchanged here and on the remote\n  proj1/file3.txt\n" in out
          and "go ahead" not in out, out)

    # A machine without Unison's memory, and the same files as the remote: the run goes through unasked.
    must(A, "srcsync keep proj1 mine")
    must(B, f"srcsync && rm -rf {STATE}")
    code, out = terminal(B, "srcsync")
    check("first run with nothing to copy: no question, and the memory is there afterwards",
          code == 0 and "go ahead" not in out and must(B, f"ls {STATE}/unison | grep -c '^ar'").strip() != "0", out)


@scenario
def question_left_open():
    """What was shown is what happens, however long the answer takes."""
    def meanwhile(container, action, answer="y"):
        """The answer comes after the action."""
        typing = f"(for i in $(seq 100); do test -e /tmp/go && break; sleep 0.1; done; echo {answer})"
        run = subprocess.Popen(["docker", "exec", container, "bash", "-c", f"cd; {typing} | timeout 40 script -qefc srcsync /tmp/said"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        must(container, "for i in $(seq 100); do grep -q 'go ahead' /tmp/said 2>/dev/null && exit; sleep 0.1; done; cat /tmp/said; exit 1")
        action()
        must(container, "touch /tmp/go")
        out = screen(run.communicate()[0].decode("utf-8", "replace"))
        must(container, "rm -f /tmp/go /tmp/said")
        return run.returncode, out

    baseline()
    must(B, "srcsync track proj2 && srcsync && srcsync")
    must(A, "echo 'from a' >> ~/src/proj1/file1.txt")
    code, out = meanwhile(A, lambda: must(B, "rm ~/src/proj2/two.txt && srcsync"))
    check("b deletes a file and syncs meanwhile: not part of a's run", code == 0 and re.search(r"^to remote\n  proj1\s+1$", out, re.MULTILINE) and "1 transferred" in out
          and sh(A, "test -e ~/src/proj2/two.txt")[0] == 0, out)
    code, out = sync(A, "-n")
    check("the next one shows it", "1 deletion here" in out, out)
    code, out = meanwhile(A, lambda: must(A, "echo precious > ~/src/proj2/two.txt"))
    check("a file that the plan deletes is edited meanwhile: it stays, and the run says so", code == 2 and "failed: proj2/two.txt" in out
          and must(A, "cat ~/src/proj2/two.txt") == "precious\n", out)

    # The connection breaks: a failed run synced nothing, so it may not count as "the last sync" for git's index.
    baseline()
    check("setup: looking rewrote b's index", look(B))
    must(B, "srcsync")
    must(A, STAGE)
    want = staged(A)
    code, out = meanwhile(A, restart_hub)
    check("the hub goes away meanwhile: the run fails and says why", code > 1 and "Unison gave up" in out and "Lost connection" in out, out)
    code, out = sync(A)
    check("the next run exits 0, what a staged is still staged", code == 0 and staged(A) == want, out + staged(A))
    settle()
    check("and is staged on b too", staged(B) == want, staged(B))


@scenario
def repeated_question():
    """Unison repeats its question when ssh says something while it is open. It gets one answer: a second one would
    be taken for the next question's."""
    baseline()
    fake_unison(r"""
stty -echo
printf 'local          srcsync-r...\n'
for file in one two; do
  printf 'changed  <-?-> changed    proj1/%s  [] ' $file
  if [ $file = one ]; then sleep 1; printf 'ssh says something\nchanged  <-?-> changed    proj1/%s  [] ' $file; touch ~/fake/repeated; fi
  read -r -n 1 answer; sleep 0.3; echo; echo "$file $answer" >> ~/fake/answers
done
printf 'Proceed with propagating updates? [] '; read -r -n 1 answer; echo; echo "proceed $answer" >> ~/fake/answers
exit 3""")
    out = sh(A, "cd ~ && (until test -e ~/fake/repeated; do sleep 0.1; done; printf 'm\\nt\\ny\\n') | PATH=~/fake:$PATH timeout 30 script -qec 'srcsync -i' /dev/null")[1]
    check("each file is asked about once and gets its own answer", must(A, "cat ~/fake/answers") == "one >\ntwo <\nproceed y\n"
          and out.count("one changed on both") == 1 and out.count("two changed on both") == 1, must(A, "cat ~/fake/answers") + out)


@scenario
def unknown_question():
    """A question srcsync doesn't know ends the run: an answer could do anything."""
    baseline()
    fake_unison("""
printf 'Shall I delete everything? [] '
read -r -n 1 answer; echo; echo "$answer" >> ~/fake/answers
printf 'Proceed with propagating updates? [] '
read -r -n 1 answer; echo; echo "$answer" >> ~/fake/answers
exit 3""")
    code, out = sh(A, "cd ~ && PATH=~/fake:$PATH timeout 20 srcsync")
    check("it answers q and shows the question, and no later question gets a yes", code > 1 and must(A, "cat ~/fake/answers").strip() == "q" and "srcsync doesn't know: Shall I delete everything?" in out, out)


@scenario
def many_conflicts():
    """Each conflict is a question to answer. Thousands of them may not take minutes."""
    baseline()
    for c, text in ((A, "a"), (B, "b, longer")):
        must(c, f"mkdir -p ~/src/many && cd ~/src/many && for i in $(seq 2000); do echo '{text}' > f$i; done; echo many > ~/.config/srcsync/projects")
    must(A, "srcsync")
    started = time.time()
    code, out = sync(B)
    took = time.time() - started
    check(f"2000 conflicts on a first sync: {took:.1f} s", code == 1 and "2000 skipped" in out and took < 15, out[-600:])
    code, out = sh(B, "srcsync keep many theirs")
    check("and all of them are settled by one `keep`", code == 0 and "2000 transferred" in out and not differ("many", containers=(B, HUB)), out[-600:])


EVERYTHING = """remote: connecting
7 projects, 3 paths ignored (N s)

to remote
  proj1       1
  proj2       2

large, and new on the remote
  proj2/data/dump.sql    150 MiB

  to leave it out: a line /data/dump.sql in proj2/.srcsyncignore

newly ignored
  proj1/debug.log   (*.log)
  proj1/dist

deleted here, still on the remote
  lost1
  lost2

  commands                  here             on the remote
    (do nothing)            stays deleted    stays, shown again next time
    srcsync track NAME      copied back      stays
    srcsync untrack NAME    stays deleted    stays, not shown again
    srcsync delete NAME     stays deleted    deleted for good
    srcsync delete          stay deleted     all of these deleted for good

deleted on the remote, still here
  photos

  commands                  here                      on the remote
    (do nothing)            stays, shown again        stays deleted
    srcsync track NAME      stays                     copied back
    srcsync untrack NAME    stays, not shown again    stays deleted
    rm -r ~/src/NAME        deleted                   stays deleted

changed here and on the remote
  proj1/file3.txt

  commands                       here                  on the remote
    (do nothing)                 stays, shown again    stays
    srcsync keep proj1 mine      stays                 replaced by yours
    srcsync keep proj1 theirs    replaced by theirs    stays

done in N s: 3 transferred, 1 skipped, 0 failed
"""
ONLY_THERE = """
only on the remote
  theirs

  commands                  here                         on the remote
    (do nothing)            copied by a plain srcsync    stays
    srcsync untrack NAME    not copied                   stays
    srcsync delete NAME     not copied                   deleted for good

"""


@scenario
def what_it_says():
    """Word for word: a heading, one thing per line, what each command does on which side. The README shows the same."""
    baseline()
    must(A, "cd ~/src && for p in lost1 lost2 photos; do mkdir $p && echo 1 > $p/f; done && srcsync")
    must(B, "echo b >> ~/src/proj1/file3.txt && srcsync")
    must(HUB, "rm -r /src/photos")
    must(A, "cd ~/src && rm -r lost1 lost2 && echo 'a, longer' >> proj1/file3.txt && echo 2 >> proj2/two.txt && mkdir proj2/data && truncate -s 150M proj2/data/dump.sql && cd proj1 && printf '*.log\\ndist\\n' > .srcsyncignore "
            "&& mkdir dist node_modules && touch dist/x node_modules/x debug.log other.log")
    code, out = sync(A)
    said = re.sub(r"\d+(\.\d)? s\b", "N s", out)
    diff = "\n".join(difflib.unified_diff(EVERYTHING.replace("7 projects", "N projects").splitlines(), re.sub(r"^\d+ projects", "N projects", said, flags=re.MULTILINE).splitlines(), "expected", "said", lineterm=""))
    check("every kind of thing at once, exit 1", code == 1 and not diff, diff)
    must(HUB, "mkdir /src/theirs && echo 1 > /src/theirs/f && chown -R srcsync: /src/theirs")
    code, out = terminal(A, "srcsync --mine-wins", "n")
    check("with --mine-wins: what only the remote has, then the question on its own", ONLY_THERE in out and "\n\ngo ahead? [y/N]" in out, out)
    with open(os.path.join(TOP, "README.md")) as f:
        examples = [block for block in re.split(r"^```.*\n", f.read(), flags=re.MULTILINE)[1::2] if "on the remote" in block]
    check("the README's examples are what it says", len(examples) == 3 and all(e.strip() in EVERYTHING for e in examples), examples)


@scenario
def large_and_new():
    """What is big and new is named before it is copied: the folder somebody knows, and only once."""
    baseline()

    def named(out):
        """-> the lines under a heading about what is large"""
        return [re.sub(r"(\.git .*) \d+ files", r"\1", " ".join(line.split())) for part in re.findall(r"^large, .*\n((?:  .*\n)+)", out, re.MULTILINE) for line in part.splitlines()]
    must(A, "cd ~/src && mkdir -p proj1/db/store/x/y/z proj1/parts/a proj1/node_modules 'new one' && git init -q 'new one' && truncate -s 101M proj1/db/store/x/y/z/blob proj1/node_modules/big 'new one/.git/objects/pack/p' "
            "&& truncate -s 60M proj1/parts/a/1 proj1/parts/a/2 && truncate -s 99M proj1/almost && truncate -s 101M proj1/skipped && echo skipped > proj1/.srcsyncignore")
    code, out = sync(A, "-n")
    want = ["proj1/parts/a 120 MiB 2 files", "new one/.git 101 MiB", "proj1/db/store/x 101 MiB"]
    check("new folders and files from 100 MiB on, at most three names deep, without what is ignored", code == 0 and named(out) == want, f"{named(out)}\n{out}")
    check("with the line that leaves the largest out", "\n\n  to leave it out: a line /parts/a in proj1/.srcsyncignore\n" in out, out)
    must(A, "echo /parts/a >> ~/src/proj1/.srcsyncignore")
    code, out = sync(A, "-n")
    check("that line does it", code == 0 and named(out) == want[1:], out)
    code, out = sync(A)
    check("a script isn't stopped by it", code == 0 and named(out) == want[1:] and sh(HUB, "test -e /src/proj1/db/store/x/y/z/blob && ! test -e /src/proj1/parts/a/1")[0] == 0, out)
    must(A, "echo more >> ~/src/proj1/db/store/x/y/z/blob && rm ~/src/proj1/almost")
    code, out = sync(A, "-v")
    check("a large file that changed and a deleted one aren't new", code == 0 and not named(out) and "proj1/db/store/x/y/z/blob" in out, out)

    must(HUB, "cd /src && mkdir -p theirs/a/data theirs/node_modules theirs/project.inlang/cache && truncate -s 130M theirs/a/data/d.bin theirs/node_modules/big theirs/project.inlang/cache/big theirs/left.iso && echo '*.iso' > .srcsyncignore")
    must(B, "echo '*.iso' > ~/src/.srcsyncignore && echo theirs >> ~/.config/srcsync/projects")
    code, out = sync(B, "-n")
    check("what comes from the remote too, without what a rule holds back there", "\nlarge, and new here\n  theirs/a/data/d.bin    130 MiB\n" in out and "left.iso" not in out and "node_modules" not in out and "inlang" not in out, f"{code}\n{out}")
    check("and what a brought in the meantime", "proj1/db/store/x 101 MiB" in named(out), out)
    sync(B)
    must(B, "rm -r ~/src/proj1 && srcsync track proj1")
    code, out = sync(B, "-n")
    check("a project that is brought back is new again", named(out) == ["proj1/db/store/x 101 MiB"], f"{code}\n{out}")

    must(HUB, "rm -r /src/theirs /src/.srcsyncignore")
    must(A, "cd ~/src && rm -r proj1/db && mkdir many && for i in $(seq 12); do mkdir -p many/$i && truncate -s 100M many/$i/f; done")
    code, out = sync(A, "-n")
    check("ten of them, and how many more", len(named(out)) == 11 and "\n  and 2 more: add -v to see them all\n" in out, out)
    code, out = sync(A, "-n -v")
    check("all of them with -v", len(named(out)) == 12, out)


@scenario
def one_file_fails():
    """A file that can't be replaced fails alone: the rest arrives, and counts as synced."""
    baseline()
    must(B, "srcsync track proj2 && srcsync && srcsync")
    must(B, "cd ~/src/proj1 && cp -p file2.txt /tmp/stamp && printf 'CONTENT 2\n' > file2.txt && touch -r /tmp/stamp file2.txt")
    must(A, "echo 'from a' >> ~/src/proj1/file2.txt && cd ~/src/proj2 && echo 'from a' >> two.txt && git add two.txt && srcsync")
    code, out = sync(B)
    check("exit 2, with the count and the file, and without \"gave up\"", code == 2 and re.search(r"done in \d+ s: \d+ transferred, 0 skipped, 1 failed", out)
          and "failed: proj1/file2.txt" in out and "gave up" not in out, out)
    check("proj2 arrived", staged(B, "proj2") == staged(A, "proj2") and "from a" in must(B, "cat ~/src/proj2/two.txt"), out)
    check("setup: looking rewrote b's index", look(B, "proj2"))
    must(A, "cd ~/src/proj2 && git restore --staged two.txt && srcsync")
    code, out = sync(B)
    check("its index counts as of that run: b only looked, a's is taken", "proj2   only looked at here" in out and not staged(B, "proj2").strip(), out)


@scenario
def brackets_in_a_name():
    """Unison gives a reason in brackets: those of a file's name aren't the start of one."""
    baseline()
    must(A, "cd ~/src/proj1 && echo a | tee 'report (1).pdf' > 'report (2).pdf' && srcsync")
    must(B, "srcsync && cd ~/src/proj1 && for f in 'report (1).pdf' 'report (2).pdf'; do cp -p \"$f\" /tmp/stamp && echo X > \"$f\" && touch -r /tmp/stamp \"$f\"; done")
    must(A, "cd ~/src/proj1 && echo more | tee -a 'report (1).pdf' >> 'report (2).pdf' && srcsync")
    code, out = sync(B)
    check("two files fail: both are named and counted", code == 2 and all(f"\n  failed: proj1/report ({n}).pdf\n" in out for n in (1, 2)) and " 2 failed" in out, out)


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
    check("after a touch it is an ordinary conflict with a way out", code == 1 and "\nchanged here and on the remote\n  proj1/file2.txt\n" in out and "srcsync keep proj1 mine " in out, out)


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
def unreadable_files():
    """What can't be read stays behind, with its reason. The rest syncs, and nothing of it looks deleted later."""
    baseline()
    must(A, "cd ~/src && mkdir newone locked && echo 1 > newone/f && echo 2 > newone/secret && echo 3 > locked/x && echo 4 > proj1/secret && echo 5 >> proj1/file1.txt "
            "&& chmod 000 newone/secret locked proj1/secret")
    code, out = sync(A)
    check("a new project with an unreadable file is in the plan and arrives without it", re.search(r"^to remote\n  newone +1\n  proj1 +1$", out, re.MULTILINE)
          and must(HUB, "cd /src/newone && find . -type f") == "./f\n" and "newone: not all of it can be read" in out, out)
    check("the others are named with the reason, exit 1", code == 1 and "gave up" not in out and out.count("Permission denied") == 2
          and re.search(r"^  skipped: proj1/secret \(.*Permission denied\)$", out, re.MULTILINE) and "done in" in out and " 2 skipped, 0 failed" in out, out)
    check("the rest of proj1 synced", "5" in must(HUB, "tail -1 /src/proj1/file1.txt"))
    code, out = sync(A)
    check("the next run names the file in the new project too", code == 1 and "skipped: newone/secret (" in out and "deleted" not in out, out)
    must(A, "cd ~/src && chmod 700 locked && chmod 600 newone/secret proj1/secret")
    code, out = sync(A)
    check("readable again: everything arrives", code == 0 and not differ("newone", "locked", "proj1", containers=(A, HUB)), out)


@scenario
def state_lost_or_rolled_back():
    """A machine that was rebuilt, and one whose state is older than the hub's."""
    keep_repo()
    must(B, "srcsync track grp/inner keep && srcsync")
    before = tree(HUB, "keep")
    must(B, f"rm -rf {STATE}")
    code, out = sync(B)
    check("state lost on b: the run starts over by itself and changes nothing", code == 0 and tree(HUB, "keep") == before and not differ("keep", containers=(B, HUB)), out)
    must(B, f"cp -a {STATE} /tmp/old-state")
    must(A, "echo later >> ~/src/keep/src/x.txt && srcsync")
    must(B, f"srcsync && rm -rf {STATE} && mv /tmp/old-state {STATE}")
    code, out = sync(B)
    check("state rolled back on b: Unison refuses, and the way out is named", code >= 2 and "srcsync --first-sync" in out, out)
    code, out = sync(B, "--first-sync")
    check("--first-sync goes through", code == 0 and not differ("keep", containers=(B, HUB)), out)


@scenario
def nothing_of_it_arrived():
    """A new project counts as synced once something of it arrived, whatever Unison calls what went wrong."""
    baseline()
    must(HUB, "mkdir /src/newone && chown srcsync: /src/newone")
    must(A, "mkdir ~/src/newone && echo mine > ~/src/newone/f && chmod 000 ~/src/newone/f")
    for run in ("its only file can't be read, and the hub has an empty folder of that name", "the next run"):
        code, out = sync(A)
        check(f"{run}: named with the reason, not taken for deleted", code == 1 and "newone/f (" in out and "Permission denied" in out and "deleted" not in out, out)
    must(A, "chmod 600 ~/src/newone/f")
    code, out = sync(A)
    check("readable again: it arrives", code == 0 and not differ("newone", containers=(A, HUB)), out)


@scenario
def emptied_here():
    """An emptied project folder is treated like a deleted one."""
    keep_repo()
    must(B, "srcsync track grp/inner keep && srcsync")
    must(B, "find ~/src/keep -mindepth 1 -delete")
    code, out = sync(B)
    check("an emptied folder: left alone with a note, the hub keeps it", code == 1 and "\ndeleted here, still on the remote\n  keep\n" in out and tree(HUB, "keep") != "" and "keep/src/x.txt" in hub_files("keep"), out)
    code, out = sh(B, "rmdir ~/src/keep; srcsync track keep && srcsync")
    check("add brings it back", code == 0 and not differ("keep", containers=(B, HUB)), out)
