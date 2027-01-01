"""Both machines changed something."""
import re

from rig import HUB, STATE, A, B, baseline, check, must, settle, sh, staged, sync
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
    check("b: the file is listed, with the way out", re.search(r"left alone:\n\s+proj1/file2\.txt\n\s+-> srcsync keep proj1 mine\|theirs", out), out)
    check("neither side is overwritten", must(B, "cat ~/src/proj1/file2.txt") == text_b and must(HUB, "cat /src/proj1/file2.txt") == text_a
          and must(A, "cat ~/src/proj1/file2.txt") == text_a)
    code, again = sync(B)
    check("b again: still exit 1, still listed", code == 1 and "proj1/file2.txt" in again, again)
    for term in ("env -u TERM", "TERM=dumb"):
        code, plain = sh(B, f"cd ~ && {term} srcsync")
        check(f"the same with `{term}` (Unison without colours)", code == 1 and plain.split("\n")[2:5] == out.split("\n")[2:5], plain)
    code, out = sh(B, "srcsync keep proj1 mine")
    check("`srcsync keep proj1 mine` on b exits 0", code == 0, out)
    check("it says what went where", "1 to remote, 0 from remote, 0 still in conflict" in out, out)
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
