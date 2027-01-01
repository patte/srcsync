"""Both machines changed something."""
import re

from rig import HUB, STAGE, STATE, A, B, baseline, check, look, must, settle, sh, staged, sync, terminal
from scenarios import scenario


@scenario
def same_file_changed():
    """Left alone and listed, until `keep` decides."""
    baseline()
    must(A, "cd ~/src/proj1 && echo 'a was here' >> file2.txt")
    must(B, "cd ~/src/proj1 && echo 'b was here, with more words' >> file2.txt")
    text_a, text_b = must(A, "cat ~/src/proj1/file2.txt"), must(B, "cat ~/src/proj1/file2.txt")
    code, out = sync(A)
    check("a syncs its edit, exit 0", code == 0, out)
    code, out = sync(B)
    check("b: exit 1", code == 1, out)
    check("b: the file is listed, with the way out", "\nchanged here and on the remote\n  proj1/file2.txt\n\n  commands" in out and "srcsync keep proj1 mine " in out and "srcsync keep proj1 theirs " in out, out)
    check("neither side is overwritten", must(B, "cat ~/src/proj1/file2.txt") == text_b and must(HUB, "cat /src/proj1/file2.txt") == text_a
          and must(A, "cat ~/src/proj1/file2.txt") == text_a)
    code, again = sync(B)
    check("b again: still exit 1, still listed", code == 1 and "proj1/file2.txt" in again, again)
    for term in ("env -u TERM", "TERM=dumb"):
        code, plain = sh(B, f"cd ~ && {term} srcsync")
        check(f"the same with `{term}` (Unison without colours)", code == 1 and plain.split("\n")[2:5] == out.split("\n")[2:5], plain)
    code, out = sh(B, "srcsync keep proj1 mine")
    check("`srcsync keep proj1 mine` on b exits 0", code == 0, out)
    check("it says what went where", re.search(r"^to remote\n  proj1\s+1$", out, re.MULTILINE) and "1 transferred, 0 skipped" in out, out)
    check("the hub has b's version", must(HUB, "cat /src/proj1/file2.txt") == text_b)
    code, out = sync(A)
    check("a syncs: exit 0, has b's version", code == 0 and must(A, "cat ~/src/proj1/file2.txt") == text_b, out)
    code, out = sh(A, f"cat {STATE}/unison/backup/proj1/file2.txt")
    check("a's own version is in Unison's backup folder on a", code == 0 and out == text_a, out + must(A, f"find {STATE}/unison/backup 2>&1 | head -20"))
    settle()

    must(A, "cd ~/src/proj1 && echo 'a again' >> file3.txt && srcsync")
    must(B, "cd ~/src/proj1 && echo 'b again, longer' >> file3.txt")
    text_a, text_b = must(A, "cat ~/src/proj1/file3.txt"), must(B, "cat ~/src/proj1/file3.txt")
    sync(B)
    code, out = sh(B, "srcsync keep proj1 theirs")
    check("`keep proj1 theirs`: b has a's version, b's own is in b's backup folder",
          code == 0 and must(B, "cat ~/src/proj1/file3.txt") == text_a and sh(B, f"cat {STATE}/unison/backup/proj1/file3.txt")[1] == text_b, out)
    code, out = sh(B, "srcsync keep proj1 sideways")
    check("`keep` with anything but mine or theirs is refused", code != 0 and "mine|theirs" in out, out)
    settle("afterwards a, b and the hub agree")


@scenario
def decided_by_hand():
    """-i asks about every conflict."""
    baseline()
    must(A, "cd ~/src/proj1 && for i in 1 2 3; do echo \"from a\" >> file$i.txt; done; git add file1.txt && srcsync")
    must(B, "cd ~/src/proj1 && for i in 1 2 3; do echo \"from b, longer\" >> file$i.txt; done; git add file2.txt")
    want = staged(B)
    # In this order: the index, file1, file2, file3, the last question.
    code, out = terminal(B, "srcsync -i", "s", "d", "m", "t", "", "y")
    check("it asks about each of them", all(f"{p} changed on both: mine, theirs, skip, or show the difference?" in out
                                            for p in ("proj1/.git/index", "proj1/file1.txt", "proj1/file2.txt", "proj1/file3.txt")), out)
    check("d shows the difference and asks again", re.search(r"--- remote\n +\+\+\+ mine\n +@@.*\n +content 1\n +-from a\n +\+from b, longer\n\s*proj1/file1\.txt changed", out)
          and out.count("proj1/file1.txt changed on both") == 2, out)
    check("mine, theirs and skip do what they say", "b, longer" in must(HUB, "cat /src/proj1/file1.txt") and must(B, "tail -1 ~/src/proj1/file2.txt") == "from a\n"
          and must(B, "tail -1 ~/src/proj1/file3.txt") == "from b, longer\n" and must(HUB, "tail -1 /src/proj1/file3.txt") == "from a\n", out)
    check("what was skipped is listed, exit 1", code == 1 and "proj1/file3.txt" in out.split("changed here and on the remote")[1] and "git's own state (1 files)" in out, out)
    code, out = sync(B)
    check("the next run still shows both and leaves b's index alone", code == 1 and "proj1/file3.txt" in out and "proj1   git's own state (1 files)" in out
          and staged(B) == want, out + staged(B))
    code, out = terminal(B, "srcsync -i", "s", "t", "n")
    check("n at the end: nothing changed", code == 1 and "nothing changed" in out and must(B, "tail -1 ~/src/proj1/file3.txt") == "from b, longer\n", out)


@scenario
def keep_is_a_sync():
    """`keep` has what every run has: the look at git's index, and only what this machine syncs."""
    baseline()
    check("setup: looking rewrote b's index", look(B))
    must(A, STAGE + " && echo 'from a' >> file2.txt && srcsync")
    must(B, "echo 'from b, longer' >> ~/src/proj1/file2.txt")
    want = staged(A)
    code, out = sh(B, "srcsync keep proj1 mine")
    check("b's file wins, its index that was only looked at doesn't", code == 0 and "from b" in must(HUB, "tail -1 /src/proj1/file2.txt") and staged(B) == want
          and "only looked at here" in out, out + staged(B))
    settle()
    check("what a staged is still staged there", staged(A) == want, staged(A))

    must(A, "mkdir -p ~/src/group/x ~/src/group/y && echo 1 | tee ~/src/group/x/f ~/src/group/y/f && srcsync")
    must(B, "srcsync track group/x && srcsync")
    for name in ("group", "nosuch"):
        code, out = sh(B, f"srcsync keep {name} mine")
        check(f"`keep {name}`, which b didn't pick: refused, with what it did pick", code not in (0, 1) and f"{name} isn't tracked here" in out and "group/x" in out, out)
    check("nothing came along", sh(B, "test -e ~/src/group/y")[0] != 0)


@scenario
def both_committed():
    """Each keeps its branch, until `keep` decides."""
    baseline()
    must(A, "cd ~/src/proj1 && echo 'from a' >> file1.txt && git commit -q -am 'commit on a'")
    must(B, "cd ~/src/proj1 && echo 'from b' >> file2.txt && git commit -q -am 'commit on b'")
    head_a, head_b = must(A, "cd ~/src/proj1 && git rev-parse HEAD").strip(), must(B, "cd ~/src/proj1 && git rev-parse HEAD").strip()
    code, out = sync(A)
    check("a syncs its commit, exit 0", code == 0, out)
    code, out = sync(B)
    check("b: exit 1", code == 1, out)
    check("b: reported as git's own state, with the way out",
          re.search(r"^  proj1   git's own state \(\d+ files\)", out, re.MULTILINE) and "srcsync keep proj1 mine " in out, out)
    check("each keeps its own branch", must(B, "cd ~/src/proj1 && git rev-parse main").strip() == head_b
          and must(HUB, "cat /src/proj1/.git/refs/heads/main").strip() == head_a and must(A, "cd ~/src/proj1 && git rev-parse main").strip() == head_a)
    code, out = sync(A)
    check("a again: exit 0, still on its commit", code == 0 and must(A, "cd ~/src/proj1 && git rev-parse HEAD").strip() == head_a, out)
    code, out = sh(B, "srcsync keep proj1 theirs")
    check("`srcsync keep proj1 theirs` on b exits 0", code == 0, out)
    code, fsck = sh(B, "cd ~/src/proj1 && git fsck --full --no-dangling")
    check("git fsck on b is clean", code == 0 and not re.search(r"error|missing|broken|fatal", fsck), fsck)
    check("git log -1 on b is a's", must(B, "cd ~/src/proj1 && git log -1") == must(A, "cd ~/src/proj1 && git log -1"))
    check("b's own commit is still in the object store", sh(B, f"cd ~/src/proj1 && git cat-file -e {head_b}")[0] == 0)
    check("b's edit is still in its work tree", "from b" in must(B, "cat ~/src/proj1/file2.txt"))
    code, out = sync(B)
    check("the next run on b exits 0", code == 0, out)
    settle()


@scenario
def in_a_nested_project():
    """A project picked by a deeper path is named by that path, also in the way out."""
    baseline()
    must(A, "mkdir -p ~/src/group/g && cd ~/src/group/g && for p in inner other; do mkdir $p && (cd $p && git init -q && echo $p > f.txt "
            "&& git add -A && git commit -q -m $p); done; srcsync")
    code, out = sh(B, "srcsync track group/g/inner && srcsync")
    found = sorted(must(B, "cd ~/src && find group -not -path '*/.git/*'").split())
    check("b picks group/g/inner and gets only that", code == 0 and found == ["group", "group/g", "group/g/inner", "group/g/inner/.git",
                                                                            "group/g/inner/f.txt"], out + str(found))
    must(A, "cd ~/src/group/g/inner && echo 'from a' >> f.txt && git commit -q -am a && srcsync")
    must(B, "cd ~/src/group/g/inner && echo 'from b, longer' >> f.txt && git commit -q -am b")
    code, out = sync(B)
    check("both committed there: the way out names the path b picked", code == 1 and "srcsync keep group/g/inner mine " in out
          and "\n  group/g/inner/f.txt\n" in out and "\n  group/g/inner   git's own state" in out, out)
    code, out = sh(B, "srcsync keep group/g/inner theirs && srcsync")
    check("`keep group/g/inner theirs`: a's commit, next run exits 0, nothing else of group came along",
          code == 0 and must(B, "cd ~/src/group/g/inner && git log -1") == must(A, "cd ~/src/group/g/inner && git log -1")
          and sh(B, "test -e ~/src/group/g/other")[0] != 0, out)
