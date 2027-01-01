"""The command line: what it takes, and what it says to the rest."""
from rig import HUB, A, B, baseline, check, must, sh, sync, terminal, tree
from scenarios import scenario


@scenario
def combined():
    """Options go together in any way, short ones in one word."""
    baseline()
    must(A, "echo new > ~/src/proj1/new.txt")
    hub_before = tree(HUB, "proj1")
    outs = {o: sync(A, o) for o in ("-vn", "-nv", "-n -v", "--dry-run --verbose", "-ynv", "-qvn")}
    check("-vn and its like: list every file, change nothing", all(code == 0 and "      proj1/new.txt" in out and "dry run" in out for code, out in outs.values())
          and tree(HUB, "proj1") == hub_before, outs)
    code, out = terminal(A, "srcsync -yq")
    check("-yq at a terminal: no question, no progress", code == 0 and "go ahead" not in out and "%" not in out and "1 transferred" in out, out)
    code, out = terminal(A, "srcsync -y", "n")
    check("-y has nothing against answers typed ahead", code == 0, out)


@scenario
def mistakes():
    """A mistake says what was wrong with it, and does nothing."""
    baseline()
    must(A, "echo new > ~/src/proj1/new.txt")
    hub_before = tree(HUB, "proj1")
    for arguments, says in (("-x", "-x"), ("--mine", "--mine"), ("-n ls", "ls"), ("sycn", "sycn"), ("track", "PROJECT"), ("keep proj1", "mine|theirs"),
                            ("keep proj1 ours", "ours"), ("ls proj1", "proj1"), ("why", "PATH"), ("delete -n proj1", "-n")):
        code, out = sh(A, "srcsync " + arguments)
        check(f"`srcsync {arguments}`: named, with the usage, exit 3", code == 3 and says in out and "usage: srcsync" in out and "Traceback" not in out, out)
    for command, instead in (("add proj2", "untrack"), ("rm proj1", "untrack")):
        code, out = sh(A, "srcsync " + command)
        check(f"`srcsync {command}`: no such command, the ones there are get named", code == 3 and "invalid choice" in out and "track" in out and instead in out, out)
    check("nothing was synced, and the list is as it was", tree(HUB, "proj1") == hub_before and must(A, "cat ~/.config/srcsync/projects") == "*\n")
    for arguments in ("-h", "--help", "help"):
        code, out = sh(A, "srcsync " + arguments)
        check(f"`srcsync {arguments}` explains everything", code == 0 and all(w in out for w in ("--mine-wins", "-q, --quiet", "srcsync delete", "Exit code")), out)
    must(A, "cp ~/.config/srcsync/config /tmp/config && sed -i 's|^root = .*|root = src|' ~/.config/srcsync/config")
    code, out = sync(A)
    must(A, "cp /tmp/config ~/.config/srcsync/config")
    check("a root that depends on where you are: refused", code == 3 and "must start with / or ~" in out, out)


@scenario
def files_that_cannot_be_written():
    """What srcsync remembers is replaced whole or not at all."""
    baseline()
    must(B, "printf '# mine\\nproj1\\n' > ~/.config/srcsync/projects")
    code, out = sh(B, "ulimit -f 0; srcsync untrack proj1")
    check("a full disk while the list is written: it says so, the list is as it was", code == 3 and "can't write" in out and "Traceback" not in out
          and must(B, "cat ~/.config/srcsync/projects") == "# mine\nproj1\n", out)
    must(B, "mkdir -p ~/dotfiles && mv ~/.config/srcsync/projects ~/dotfiles/ && ln -s ~/dotfiles/projects ~/.config/srcsync/projects && srcsync track proj2")
    check("a list that is a link stays one", must(B, "readlink ~/.config/srcsync/projects").strip().endswith("dotfiles/projects")
          and must(B, "cat ~/dotfiles/projects") == "# mine\nproj1\nproj2\n")


@scenario
def fresh_dry_run():
    """-n changes nothing, Unison's memory included."""
    baseline()
    must(A, "rm ~/src/proj1/file1.txt")
    code, out = sync(A, "-n --first-sync")
    check("-n --first-sync: without the memory the deleted file would come back", code == 0 and "from remote" in out, out)
    code, out = sync(A)
    check("the plain run after it still knows that it was deleted here", code == 0 and "1 deletion on remote" in out and sh(HUB, "test -e /src/proj1/file1.txt")[0] != 0, out)
