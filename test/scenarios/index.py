"""An index that was only looked at is no conflict."""
import time

from rig import HUB, STAGE, STATE, A, B, baseline, check, index_sha, look, must, settle, skip, staged, sync
from scenarios import scenario


def looked_here(name, stage=STAGE):
    """b looks, a stages, a syncs, b syncs: b's index lost nothing, so the hub's is taken."""
    check(name + " setup: looking rewrote b's index", look(B))
    must(A, stage)
    want = staged(A)
    code, out = sync(A)
    check(name + " a syncs, exit 0", code == 0, out)
    code, out = sync(B)
    check(name + " b syncs: no conflict, exit 0", code == 0 and "changed here" not in out, out)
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
    check(name + " a syncs: no conflict, exit 0", code == 0 and "changed here" not in out, out)
    check(name + " a says it kept its own index", "only looked at on the other machine" in out, out)
    check(name + " a's staged change is intact", want.strip() and staged(A) == want, staged(A))
    code, out = sync(B)
    check(name + " b syncs: exit 0, has what a staged", code == 0 and staged(B) == want, out + staged(B))
    settle(name + " a, b and the hub agree")


@scenario
def only_looked_here():
    """b looked at the repo, a staged: a's index wins."""
    baseline()
    looked_here("looked-only,")


@scenario
def looked_here_committed_there():
    """b looked, a committed."""
    baseline()
    check("setup: looking rewrote b's index", look(B))
    must(A, "cd ~/src/proj1 && echo committed >> file2.txt && git commit -q -am three")
    code, out = sync(A)
    code, out = sync(B)
    check("b looked, a committed: b syncs without conflict", code == 0 and "changed here" not in out, out)
    check("b is on a's commit with a clean tree", must(B, "cd ~/src/proj1 && git log -1 --format=%H") == must(A, "cd ~/src/proj1 && git log -1 --format=%H")
          and not must(B, "cd ~/src/proj1 && git --no-optional-locks status --porcelain").strip())
    settle()


@scenario
def only_looked_there():
    """The same in the other order: b's looked-at index is on the hub when a syncs."""
    baseline()
    looked_there("reverse order,")


@scenario
def without_saved_copies():
    """Both indexes were rewritten and say the same; b has no saved copy to compare with."""
    baseline()
    must(A, STAGE)
    want = staged(A)
    must(A, "srcsync")
    must(B, "srcsync")
    must(B, f"rm -rf {STATE}/index")
    check("setup: looking rewrote b's index", look(B))
    before = index_sha(A)
    must(A, "cd ~/src/proj1 && sleep 1.1 && touch file2.txt && git status >/dev/null")
    check("setup: a's index was rewritten too, saying the same", index_sha(A) != before and staged(A) == want)
    code, out = sync(A)
    check("a syncs, exit 0", code == 0, out)
    code, out = sync(B)
    check("b, without saved copies: no conflict, exit 0", code == 0 and "changed here" not in out, out)
    settle()
    check("what a staged is still staged everywhere", staged(A) == want and staged(B) == want, staged(B))


@scenario
def tracked_symlink():
    """With a tracked symlink every look rewrites the index."""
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


@scenario
def racy_index():
    """A file staged within the second in which the index was written."""
    baseline()
    must(A, 'cd ~/src/proj1 && for i in $(seq 30); do echo racy >> file1.txt; git add file1.txt; '
            '[ "$(stat -c %Y file1.txt)" = "$(stat -c %Y .git/index)" ] && exit 0; sleep 0.27; done; exit 1')
    must(A, "srcsync")
    must(B, "srcsync")
    time.sleep(3)
    looked_here("racy index,", "cd ~/src/proj1 && echo second >> file2.txt && git add file2.txt")
    check("racy index: both files are staged on b", must(B, "cd ~/src/proj1 && git diff --cached --name-only").split() == ["file1.txt", "file2.txt"])


@scenario
def only_the_time_changed():
    """A machine with core.checkStat=minimal: there a look at a racy index changes its time only."""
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
        skip("time-only change of the index", "not reproduced: the look " + ("changed its content" if rewritten else "changed nothing"))
    else:
        must(A, "cd ~/src/proj1 && echo second >> file2.txt && git add file2.txt")
        want = staged(A)
        must(A, "srcsync")
        code, out = sync(B)
        check("index touched but not changed on b, staged on a: no conflict", code == 0 and "changed here" not in out, out)
        check("b has what a staged", staged(B) == want, staged(B))
        settle()
    must(B, "git config --global --unset core.checkStat; git config --global --unset core.trustctime")


@scenario
def right_after_the_first_sync():
    """b looks before its second run."""
    baseline(b_runs=1)
    looked_here("right after b's first sync,")


@scenario
def index_arrived_after_the_repo():
    """git init makes no index; it arrives later, into a .git that b already has."""
    baseline()
    must(A, "mkdir ~/src/late && cd ~/src/late && git init -q && echo one > one.txt && test ! -e .git/index && srcsync")
    must(B, "srcsync track late && srcsync")
    must(A, "cd ~/src/late && git add -A && git commit -q -m one && srcsync")
    must(B, "srcsync")
    check("setup: looking rewrote b's index", look(B, "late"))
    must(A, "cd ~/src/late && echo two >> one.txt && git add one.txt && srcsync")
    code, out = sync(B)
    check("an index that arrived after the repo: b only looked, no conflict", code == 0 and "only looked at here" in out
          and staged(B, "late") == staged(A, "late"), out)
