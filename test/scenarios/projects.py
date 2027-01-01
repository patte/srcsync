"""Which projects a machine syncs, and what becomes of deleted ones."""
import re
import shlex

from rig import HUB, STAGE, A, B, baseline, check, differ, logins, look, must, settle, sh, staged, sync, terminal, tree
from scenarios import scenario


@scenario
def deleted_project():
    """Deleted on one side: left alone on the other, with a note and the ways out."""
    baseline()
    must(B, "srcsync track proj2 && srcsync && srcsync")
    hub_before = tree(HUB, "proj1")
    must(B, "rm -rf ~/src/proj1")
    must(A, f"echo 'edit on a' >> ~/src/proj2/two.txt && {STAGE} && srcsync")
    hub_before = tree(HUB, "proj1")
    code, out = sync(B)
    check("b deleted proj1: exit 1", code == 1, out)
    check("a note says so, and how to go on", all(line in out for line in ("\ndeleted here, still on the remote\n  proj1\n\n  commands ", "    srcsync track NAME ", "    srcsync untrack NAME ", "    srcsync delete NAME ")), out)
    check("the other project still synced", "edit on a" in must(B, "cat ~/src/proj2/two.txt"), out)
    check("the hub keeps proj1, b stays without it", tree(HUB, "proj1") == hub_before and sh(B, "test -e ~/src/proj1")[0] != 0)
    code, out = sync(A)
    check("a: exit 0, still has proj1", code == 0 and not differ("proj1", containers=(A, HUB)), out)

    code, out = sh(B, "srcsync track proj1 && srcsync")
    check("`srcsync track proj1` brings it back on b", code == 0 and not differ("proj1", containers=(B, HUB)), out + differ("proj1", containers=(B, HUB)))
    check("the run shows it", re.search(r"^from remote\n  proj1\s+1$", out, re.MULTILINE), out)
    # What came back is what b and the hub agree on from here: b only looks, a takes its change out of the index.
    check("setup: looking rewrote b's index", look(B) and staged(B).strip())
    must(A, "cd ~/src/proj1 && git restore --staged file1.txt && srcsync")
    code, out = sync(B)
    check("after the copy back b only looked: it takes a's index, not its own", code == 0 and not staged(B).strip(), out + staged(B))
    code, out = sync(B)
    check("the next run on b exits 0", code == 0 and "deleted" not in out, out)

    code, out = sh(B, "srcsync untrack proj1")
    check("`srcsync untrack proj1`: off the list, files stay", code == 0 and must(B, "cat ~/.config/srcsync/projects").split() == ["proj2"]
          and not differ("proj1", containers=(B, HUB)), out)
    must(A, "echo new > ~/src/proj1/after-rm.txt && srcsync")
    code, out = sync(B)
    check("b no longer syncs proj1", code == 0 and sh(B, "test -e ~/src/proj1/after-rm.txt")[0] != 0 and sh(HUB, "test -e /src/proj1/after-rm.txt")[0] == 0, out)

    # The same from the other side: the hub lost a project that a has.
    must(HUB, "rm -rf /src/proj2")
    a_before = tree(A, "proj2")
    code, out = sync(A)
    check("missing on the hub: a exits 1 with a note, keeps its copy",
          code == 1 and "\ndeleted on the remote, still here\n  proj2\n" in out and tree(A, "proj2") == a_before, out)
    code, out = sh(A, "srcsync track proj2 && srcsync")
    check("`srcsync track proj2` on a puts it back on the hub", code == 0 and not differ("proj2", containers=(A, HUB)), out)
    code, out = sync(A)
    check("then a's run exits 0", code == 0, out)


@scenario
def removed_then_wanted_again():
    """rm, then the files go, then the project is wanted again."""
    baseline()
    hub_before = tree(HUB, "proj1")
    must(B, "srcsync untrack proj1 && rm -rf ~/src/proj1")
    code, out = sh(B, "srcsync track proj1 && srcsync")
    check("rm, delete the files, add again: it comes back and the run exits 0",
          code == 0 and not differ("proj1", containers=(B, HUB)) and tree(HUB, "proj1") == hub_before, out)


@scenario
def delete_all_that_was_deleted():
    """`srcsync delete` without a name: what a run lists as deleted here, with one question, and nothing else."""
    def there():
        return must(HUB, "cd /src && find * -name .git -prune -o -type f -print | LC_ALL=C sort").splitlines()
    baseline()
    must(A, "cd ~/src && mkdir -p p3 p4 left grp/in 'my old' && for p in p3 p4 left grp/in 'my old'; do echo 1 > \"$p/f\"; done && srcsync")
    must(HUB, "cd /src && mkdir theirs && echo 1 > theirs/f && chown -R srcsync: theirs && rm -r p4")
    code, out = terminal(A, "srcsync delete", "y")
    check("nothing was deleted here: it says so, exit 0", code == 0 and "nothing to delete" in out and "[y/N]" not in out, out)
    must(A, "srcsync untrack left && cd ~/src && rm -r p3 left 'my old'")
    before = there()
    for what, run in (("-y", lambda: sh(A, "srcsync delete -y")), ("no terminal", lambda: sh(A, "srcsync delete")), ("Enter", lambda: terminal(A, "srcsync delete", "")), ("n", lambda: terminal(A, "srcsync delete", "n"))):
        code, out = run()
        check(f"{what}: nothing deleted, and not exit 0", code != 0 and "nothing deleted" in out and there() == before, out)
    check("it listed them with their sizes, and asked once", re.search(r"^deleted here, still on the remote\n  my old   \S+, 1 files, last changed \S+\n  p3       \S+, 1 files, last changed \S+\n\n"
          r"Other machines keep their copies\.\ndelete these 2 on the remote for good\? \[y/N\]", out, re.MULTILINE) and out.count("[y/N]") == 1, out)
    code, out = terminal(A, "srcsync delete", "y")
    check("y: those two are gone", code == 0 and there() == [f for f in before if not f.startswith(("p3/", "my old/"))] and sh(HUB, "ls -d /src/p3 '/src/my old'")[1].count("No such file") == 2, out)
    code, out = sync(A)
    check("the untracked one, the one that only the remote has and the one deleted there weren't touched", sh(HUB, "cat /src/left/f /src/theirs/f")[1] == "1\n1\n" and "deleted here" not in out
          and "\ndeleted on the remote, still here\n  p4\n" in out, out)
    must(A, "srcsync untrack p4; srcsync; mv ~/src ~/elsewhere && mkdir ~/src && touch ~/src/.DS_Store")
    before = there()
    code, out = terminal(A, "srcsync delete", "y")
    empty = code == 3 and "None of this machine's projects are in" in out and "[y/N]" not in out
    must(A, "rmdir ~/src 2>/dev/null || rm -r ~/src")
    code, out2 = terminal(A, "srcsync delete", "y")
    check("none of the projects are there, or not even the folder: it refuses", empty and code == 3 and "[y/N]" not in out2 and there() == before, out + out2)
    must(A, "mv ~/elsewhere ~/src && printf 'proj1\\n# mine\\ngrp/in\\n' > ~/.config/srcsync/projects && srcsync && rm -r ~/src/grp/in")
    code, out = terminal(A, "srcsync delete", "y")
    check("one that is on the list by its path: asked as one, and it leaves the list", code == 0 and "delete it on the remote for good?" in out
          and must(A, "cat ~/.config/srcsync/projects") == "proj1\n# mine\n" and sh(HUB, "test -e /src/grp/in")[0] != 0, out)


@scenario
def deleted_where_everything_syncs():
    """Several projects deleted on a machine with *: one note, at every run, until each has its answer."""
    baseline()
    must(A, "cd ~/src && for p in p3 p4; do mkdir $p && echo $p > $p/f; done && srcsync")
    must(A, "cd ~/src && rm -rf p3 p4 proj2 && echo 'still syncing' >> proj1/file1.txt")
    hub_before = tree(HUB, "proj2", "p3", "p4")
    outs = [sync(A) for _ in range(2)]
    check("one note for all three, again at the next run, exit 1",
          all(code == 1 and out.count("still on the remote") == 1 and "\ndeleted here, still on the remote\n  p3\n  p4\n  proj2\n\n" in out for code, out in outs), outs)
    check("the rest syncs, the hub keeps all three", "still syncing" in must(HUB, "cat /src/proj1/file1.txt") and tree(HUB, "proj2", "p3", "p4") == hub_before)
    must(A, "srcsync untrack proj2")
    check("`srcsync untrack proj2` writes !proj2", must(A, "cat ~/.config/srcsync/projects") == "*\n!proj2\n", must(A, "cat ~/.config/srcsync/projects"))
    must(A, "srcsync track p3")
    code, out = sync(A)
    check("after rm and add only p4 is left in the note, p3 is back", code == 1 and "still on the remote\n  p4\n\n" in out and not differ("p3", containers=(A, HUB)), out)
    must(A, "srcsync delete -y p4")
    code, out = sync(A)
    check("after delete there is no note and the run exits 0", code == 0 and "deleted" not in out and sh(HUB, "test -e /src/p4")[0] != 0, out)
    check("the hub still has proj2", not sh(HUB, "test -e /src/proj2/two.txt")[0])


@scenario
def left_out():
    """* and !name: everything but that one, on this machine only."""
    baseline()
    must(B, "srcsync track proj2 && srcsync")
    must(A, "mkdir ~/src/go && echo x > ~/src/go/big && printf '# mine\\n*\\n\\n# only on this machine\\n!go\\n' > ~/.config/srcsync/projects "
            "&& cd ~/src/proj1 && git branch go && git switch -q go && mkdir go && echo y > go/main.go")
    code, out = sync(A)
    check("the folder stays here, exit 0", code == 0 and sh(HUB, "test -e /src/go")[0] != 0, out)
    settle()
    check("a folder and a branch of that name in a project travel", must(B, "cat ~/src/proj1/go/main.go; cd ~/src/proj1 && git branch --show-current") == "y\ngo\n")
    code, out = sh(A, "srcsync ls; cd ~/src && srcsync why go/big proj1/go; srcsync ignores")
    check("ls and why say so", re.search(r"^  go +here$", out, re.MULTILINE) and "(everything but go)" in out and "ignored  go/big  (go isn't tracked on this machine: `srcsync track go`)" in out
          and "synced   proj1/go" in out, out)

    must(A, "srcsync untrack proj2")
    must(B, "echo 'from b' >> ~/src/proj2/two.txt && srcsync")
    code, out = sync(A)
    check("`srcsync untrack proj2`: b and the hub go on with it, a's copy stays as it is", code == 0 and "from b" in must(HUB, "cat /src/proj2/two.txt")
          and "from b" not in must(A, "cat ~/src/proj2/two.txt"), out)
    code, out = sh(A, "srcsync keep proj2 mine")
    check("`keep proj2` is refused", code > 1 and "proj2 isn't tracked here. This machine tracks: everything but go, proj2" in out, out)
    must(A, "srcsync track proj2")
    check("`srcsync track proj2` takes the line out again, comments and order stay", must(A, "cat ~/.config/srcsync/projects") == "# mine\n*\n\n# only on this machine\n!go\n",
          must(A, "cat ~/.config/srcsync/projects"))
    code, out = sync(A)
    check("and the run brings b's change", code == 0 and "from b" in must(A, "cat ~/src/proj2/two.txt"), out)
    code, out = sh(A, "srcsync untrack proj1/sub")
    check("a part of a project can't be left out", code == 1 and "still synced, as a part of proj1" in out, out)
    must(A, "echo '!proj1/sub' >> ~/.config/srcsync/projects")
    code, out = sync(A)
    check("nor by hand: refused instead of ignored", code > 1 and "!proj1/sub" in out and "only a whole top-level folder" in out, out)


@scenario
def deleted_for_good():
    """`srcsync delete`: the remote's copy of what was deleted here."""
    baseline()
    must(A, "mkdir -p ~/src/old/ro ~/src/'my old one' && echo 1 > ~/src/old/ro/f && echo 2 > ~/src/old/g && echo 3 > ~/src/'my old one'/f && chmod 555 ~/src/old/ro && srcsync")
    must(B, "srcsync track old && srcsync")
    code, out = sh(A, "srcsync delete -y old")
    check("still here: refused, nothing is deleted on either side", code == 1 and "still here" in out and not differ("old", containers=(A, HUB)), out)
    must(A, "cd ~/src && chmod -R u+w old && rm -r old 'my old one'")
    code, out = sh(A, "srcsync delete old")
    check("no terminal and no -y: refused", code > 1 and "-y" in out and sh(HUB, "test -e /src/old/g")[0] == 0, out)
    code, out = terminal(A, "srcsync delete old", "")
    check("at a terminal it says what is there and asks; enter means no", code == 1 and re.search(r"old on the remote: \S+, 2 files, last changed \d{4}-\d\d-\d\d", out)
          and "for good?" in out and "nothing deleted" in out and sh(HUB, "test -e /src/old/g")[0] == 0, out)
    code, out = terminal(A, "srcsync delete old 'my old one'", "y", "y")
    check("y: gone on the hub, a read-only folder and a name with spaces too", code == 0 and out.count("deleted on the remote") == 2
          and sh(HUB, "ls -d /src/old /src/my*")[0] != 0 and not sh(HUB, "test -e /src/proj1/file1.txt")[0], out)
    code, out = sync(A)
    check("a's next run has nothing to say", code == 0 and "old" not in out, out)

    code, out = sync(B)
    check("b keeps its copy and learns about it", code == 1 and "\ndeleted on the remote, still here\n  old\n" in out and must(B, "cat ~/src/old/g") == "2\n", out)
    must(B, "chmod -R u+w ~/src/old && rm -r ~/src/old")
    code, out = sync(B)
    check("deleted there too, but still on b's list: named, with the way out", code == 1 and "\nnothing to sync, neither here nor on the remote\n  old   `srcsync untrack old`" in out, out)
    must(B, "srcsync untrack old")
    check("then b's run exits 0", sync(B)[0] == 0)
    must(B, "mkdir ~/src/old && echo new > ~/src/old/f && srcsync track old && srcsync")
    code, out = sync(A)
    check("a new project of that name arrives on a like any other", code == 0 and must(A, "cat ~/src/old/f") == "new\n", out)


@scenario
def nothing_in_it_that_syncs():
    """A folder that holds only what never travels is as good as empty, on either side. It is no deleted project, and
    a project that was deleted down to such a rest is one."""
    baseline()
    must(A, "cd ~/src && echo '*.iso' > .srcsyncignore && mkdir finder images && touch finder/.DS_Store images/big.iso")
    must(HUB, "mkdir /src/finder /src/images /src/seeded && touch /src/seeded/.DS_Store && mkdir /src/seeded/node_modules && chown -R srcsync: /src")
    must(A, """python3 - <<'END'
import json, os
p = os.path.expanduser("~/.local/state/srcsync/known.json")
json.dump(json.load(open(p)) + ["finder", "images", "seeded"], open(p, "w"))
END""")
    outs = [sync(A), sync(A)]
    check("synced before, now only a .DS_Store or ignored files here and an empty folder there, or the other way round: not a word",
          all(code == 0 and not re.search("finder|images|seeded|deleted", out) for code, out in outs), outs)
    must(HUB, "echo 1 > /src/finder/new && chown srcsync: /src/finder/new")
    code, out = sync(A)
    check("when another machine puts something in it, it arrives", code == 0 and must(A, "cat ~/src/finder/new") == "1\n" and sh(A, "test -e ~/src/finder/.DS_Store")[0] == 0, out)

    must(A, "cd ~/src && rm -rf proj2/.git proj2/* && mkdir proj2/node_modules && touch proj2/.DS_Store && echo more >> proj1/file1.txt")
    hub_before = tree(HUB, "proj2")
    code, out = sync(A)
    check("deleted in Finder, a .DS_Store stays behind: named as deleted here, the hub keeps it, the rest syncs", code == 1 and "deleted here" in out and "proj2" in out
          and tree(HUB, "proj2") == hub_before and "more" in must(HUB, "tail -1 /src/proj1/file1.txt"), out)
    code, out = sh(A, "srcsync delete -y proj2")
    check("and `srcsync delete` takes it as deleted", code == 0 and sh(HUB, "test -e /src/proj2")[0] != 0, out)
    must(HUB, "find /src/proj1 -mindepth 1 -delete; touch /src/proj1/.DS_Store; chown srcsync: /src/proj1/.DS_Store")
    code, out = sync(A)
    check("the same on the remote", code == 1 and "deleted on the remote" in out and sh(A, "test -e ~/src/proj1/file1.txt")[0] == 0, out)
    code, out = sh(A, "srcsync track proj1 && srcsync")
    must(HUB, "rm /src/proj1/.DS_Store")
    check("`srcsync track` copies it back there", code == 0 and not differ("proj1", containers=(A, HUB)), out + differ("proj1", containers=(A, HUB)))


@scenario
def brought_back():
    """`srcsync track` copies a project to the side that lost it, never the loss to the side that has it. Whatever the
    losing side still has of the folder, and with Unison remembering the time when both had it."""
    baseline()
    must(A, "cd ~/src && mkdir -p 'we{ird, na*me/sub' && echo 1 > 'we{ird, na*me/sub/f' && echo 2 > 'we{ird, na*me/g' && srcsync")
    names = ("proj1", "we{ird, na*me")

    def files(container):
        return [line for line in tree(container, *names).splitlines() if ".DS_Store" not in line]
    before = files(A)
    for where, container, root in (("the remote", HUB, "/src"), ("this machine", A, "~/src")):
        for leftover, then in (("nothing", "rm -r {}"), ("an empty folder", "find {} -mindepth 1 -delete"), ("a .DS_Store", "find {} -mindepth 1 -delete; touch {}/.DS_Store")):
            for name in names:
                must(container, f"cd {root} && " + then.replace("{}", shlex.quote(name)), user="srcsync" if container == HUB else None)
            noted = sync(A)[1]
            must(A, "srcsync track proj1 'we{ird, na*me'")
            shown = sync(A, "-n")[1]
            code, out = sync(A)
            check(f"{where} has {leftover} left of two projects: noted, and both come back whole", code == 0 and "deleted" in noted and "\n  proj1\n  we{ird, na*me\n\n" in noted
                  and files(A) == before and files(HUB) == before, noted + out)
            check("the plan doesn't call that a deletion", "deletion" not in shown and ("to remote" if container == HUB else "from remote") in shown, shown)


@scenario
def deleted_without_ever_being_here():
    """`srcsync delete` for what only the remote has: possible, with a warning, because nobody here knows where else it is."""
    baseline()
    must(HUB, "mkdir -p /src/theirs/sub && echo 1 > /src/theirs/f && echo 2 > /src/theirs/sub/g && chown -R srcsync: /src/theirs")
    must(A, "mkdir ~/src/ours && echo 1 > ~/src/ours/f && srcsync --mine-wins; rm -r ~/src/ours")
    code, out = terminal(A, "srcsync delete theirs", "")
    check("it says that this may be the only copy, and enter means no", code == 1 and re.search(r"^theirs on the remote: \S+, 2 files, last changed \S+\n"
          r"It was never synced here, so this may be the only copy\.\ndelete it there for good\? \[y/N\] ", out, re.MULTILINE) and sh(HUB, "test -e /src/theirs/f")[0] == 0, out)
    code, out = terminal(A, "srcsync delete ours theirs", "y", "y")
    check("one that was synced here has no such warning; y deletes both", code == 0 and "Other machines keep their copies." in out.split("theirs on the remote")[0]
          and "only copy" not in out.split("theirs on the remote")[0] and sh(HUB, "ls -d /src/ours /src/theirs")[1].count("No such file") == 2, out)
    code, out = sync(A, "--mine-wins")
    check("the next run has nothing to say about them", code == 0 and "ours" not in out and "theirs" not in out, out)


@scenario
def gone_on_both_sides():
    """A project that both sides deleted is forgotten: the next one of that name is a new one."""
    baseline()
    must(A, "rm -rf ~/src/proj2")
    must(HUB, "rm -rf /src/proj2")
    code, out = sync(A)
    check("nothing to say about it, exit 0", code == 0 and "proj2" not in out, out)
    must(HUB, "mkdir /src/proj2 && echo new > /src/proj2/f && chown -R srcsync: /src/proj2")
    code, out = sync(A)
    check("the new one arrives", code == 0 and must(A, "cat ~/src/proj2/f") == "new\n", out)
    must(A, "mkdir ~/src/just-made")
    code, out = sync(A)
    check("an empty new folder is no reason for a note", code == 0 and "just-made" not in out, out)


@scenario
def names():
    """What can't be a project is refused, before it is on the list and breaks every later run."""
    baseline()
    must(B, "printf '# the one I work on\\nproj1\\n\\n# sometimes\\n' > ~/.config/srcsync/projects")
    before, hub_before = must(B, "cat ~/.config/srcsync/projects"), tree(HUB, "proj1", "proj2")
    for command in ("track {}", "untrack {}", "keep {} mine", "delete -y {}"):
        outs = {name: sh(B, "cd ~/src/proj1 && srcsync " + command.format(shlex.quote(name))) for name in (".", "/", "..", "../x", "./proj1", "/etc", "a/../b", "", "!x", "#x")}
        check(f"`srcsync {command.format('NAME')}`: refused for {' '.join(outs)}", all(code > 1 and "is not a project" in out for code, out in outs.values()), outs)
    code, out = sh(B, "srcsync track node_modules; srcsync track nosuch")
    check("what is never synced or doesn't exist isn't added", "node_modules is never synced" in out and "nosuch: neither here nor on remote" in out, out)
    must(B, "echo proj2 >> ~/src/.srcsyncignore")
    code, out = sh(B, "srcsync track proj2")
    check("nor what an ignore file holds back, with the rule", code == 1 and "ignored on every machine (.srcsyncignore: proj2)" in out, out)
    must(B, "rm ~/src/.srcsyncignore")
    check("the list is as it was, and so is the hub", must(B, "cat ~/.config/srcsync/projects") == before and tree(HUB, "proj1", "proj2") == hub_before)
    must(B, "srcsync track proj2/ && srcsync untrack proj1")
    after = must(B, "cat ~/.config/srcsync/projects")
    check("track and untrack change their own line only", after == "# the one I work on\n\n# sometimes\nproj2\n", after)


@scenario
def overlapping():
    """A folder and something in it, both picked."""
    baseline()
    must(A, "mkdir -p ~/src/group/x ~/src/group/y && echo 1 | tee ~/src/group/x/f ~/src/group/y/f && srcsync")
    must(B, "printf 'group/x\\n' > ~/.config/srcsync/projects && srcsync && srcsync track group")
    code, out = sync(B)
    check("the folder includes it: everything arrives once", code == 0 and not differ("group", containers=(B, HUB)) and re.search(r"^1 projects", out, re.MULTILINE), out)
    must(B, "rm -r ~/src/group/x")
    code, out = sh(B, "srcsync keep group/x mine")
    check("`keep` of a part that was deleted here doesn't bring it back", sh(B, "test -e ~/src/group/x")[0] != 0 and sh(HUB, "test -e /src/group/x/f")[0] == 0, out)
    code, out = sync(B)
    check("the deletion inside the project syncs as always", code == 0 and sh(HUB, "test -e /src/group/x")[0] != 0, out)
    must(A, "srcsync && cd ~/src/group && rm -r y && echo 1 > xy && srcsync")
    code, out = sync(B)
    check("what is left there starts with the name of the part that is gone: it is the folder's", code == 0 and "deleted on the remote" not in out and not differ("group", containers=(B, HUB)), out)


@scenario
def keep_after_deleting():
    """`keep` is no way to delete a project."""
    baseline()
    hub_before = tree(HUB, "proj1")
    must(B, "rm -rf ~/src/proj1")
    code, out = sh(B, "srcsync keep proj1 mine")
    check("`keep proj1 mine` after deleting proj1: nothing happens, the note names the ways out",
          code == 1 and "\ndeleted here, still on the remote\n  proj1\n" in out and "nothing to sync" in out and tree(HUB, "proj1") == hub_before, out)


@scenario
def nothing_picked():
    """No list, an empty one, or nothing that exists: nothing is synced."""
    baseline()
    must(A, "echo 'not synced yet' > ~/src/proj1/new.txt")
    hub_before, count = tree(HUB, "proj1", "proj2"), logins()
    for name, content in (("empty", ""), ("holding only a comment", "# nothing\\n\\n")):
        must(A, f"printf '{content}' > ~/.config/srcsync/projects")
        code, out = sync(A)
        check(f"a projects file that is {name}: refused", code not in (0, 1) and "no projects tracked yet" in out, out)
    must(A, "rm ~/.config/srcsync/projects")
    code, out = sync(A)
    check("no projects file: refused", code not in (0, 1) and "no projects tracked yet" in out, out)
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
    """A project folder without anything in it is treated like a deleted one, and doesn't stop the others."""
    baseline()
    must(B, "srcsync track proj2 && srcsync && srcsync")
    b_before = tree(B, "proj1")
    must(HUB, "find /src/proj1 -mindepth 1 -delete")
    must(B, "echo 'edit on b' >> ~/src/proj2/two.txt")
    code, out = sync(B)
    check("proj1 emptied on the hub: a note, exit 1, b's proj1 is untouched", code == 1 and "\ndeleted on the remote, still here\n  proj1\n" in out
          and tree(B, "proj1") == b_before, out)
    check("proj2 syncs", "edit on b" in must(HUB, "cat /src/proj2/two.txt"), out)
    code, out = sh(B, "srcsync track proj1 && srcsync")
    check("`srcsync track proj1` puts it back", code == 0 and not differ("proj1", "proj2", containers=(B, HUB)), out)
