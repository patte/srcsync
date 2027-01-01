"""Which projects a machine syncs, and what becomes of deleted ones."""
import re

from rig import HUB, STAGE, A, B, baseline, check, control_characters, differ, logins, look, must, sh, staged, sync, tree
from scenarios import scenario


@scenario
def deleted_project():
    """Deleted on one side: left alone on the other, with a note and the ways out."""
    baseline()
    must(B, "srcsync add proj2 && srcsync && srcsync")
    hub_before = tree(HUB, "proj1")
    must(B, "rm -rf ~/src/proj1")
    must(A, f"echo 'edit on a' >> ~/src/proj2/two.txt && {STAGE} && srcsync")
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


@scenario
def removed_then_wanted_again():
    """rm, then the files go, then the project is wanted again."""
    baseline()
    hub_before = tree(HUB, "proj1")
    must(B, "srcsync rm proj1 && rm -rf ~/src/proj1")
    code, out = sh(B, "srcsync add proj1 && srcsync")
    check("rm, delete the files, add again: it comes back and the run exits 0",
          code == 0 and not differ("proj1", containers=(B, HUB)) and tree(HUB, "proj1") == hub_before, out)


@scenario
def deleted_where_everything_syncs():
    """On a machine with *, the note's own advice."""
    baseline()
    must(A, "rm -rf ~/src/proj2 && echo 'still syncing' >> ~/src/proj1/file1.txt")
    hub_before = tree(HUB, "proj2")
    codes = [sync(A)[0], sh(A, "srcsync rm proj2")[0]]
    code, out = sync(A)
    check("a (*) deleted proj2 and ran `srcsync rm proj2`: runs go on with the note, the rest syncs",
          codes == [1, 0] and code == 1 and "proj2: deleted here, still on remote" in out and "still syncing" in must(HUB, "cat /src/proj1/file1.txt")
          and tree(HUB, "proj2") == hub_before, f"{codes} {code}\n{out}")
    must(A, "echo proj2 >> ~/src/.srcsyncignore")
    code, out = sync(A)
    check("with proj2 in the root's .srcsyncignore the run exits 0, the hub keeps proj2", code == 0 and tree(HUB, "proj2") == hub_before, out)


@scenario
def keep_after_deleting():
    """`keep` is no way to delete a project."""
    baseline()
    hub_before = tree(HUB, "proj1")
    must(B, "rm -rf ~/src/proj1")
    code, out = sh(B, "srcsync keep proj1 mine")
    check("`keep proj1 mine` after deleting proj1: Unison's refusal is shown, the hub keeps it",
          code in (2, 3) and "completely emptied" in out and "wins" not in out and tree(HUB, "proj1") == hub_before, out)


@scenario
def nothing_picked():
    """No list, an empty one, or nothing that exists: nothing is synced."""
    baseline()
    must(A, "echo 'not synced yet' > ~/src/proj1/new.txt")
    hub_before, count = tree(HUB, "proj1", "proj2"), logins()
    for name, content in (("empty", ""), ("holding only a comment", "# nothing\\n\\n")):
        must(A, f"printf '{content}' > ~/.config/srcsync/projects")
        code, out = sync(A)
        check(f"a projects file that is {name}: refused", code not in (0, 1) and "no projects picked" in out, out)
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


@scenario
def emptied_on_the_hub():
    """A project folder without anything in it."""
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
