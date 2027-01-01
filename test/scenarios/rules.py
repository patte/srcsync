"""What is ignored, and how srcsync explains it."""
import re

from rig import HUB, A, B, baseline, check, differ, fresh, must, sh, sync
from scenarios import scenario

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
    return must(HUB, f"cd /src && find {folder} -name .git -prune -o -type f -print | LC_ALL=C sort").split()


def keep_repo():
    fresh()
    must(A, KEEP)
    return sync(A)


@scenario
def what_git_ignores_travels():
    """Only the never-synced names and the ignore files hold something back."""
    code, out = keep_repo()
    want = sorted("keep/" + f for f in (".gitignore", "local/n.md", ".env", "tf/terraform.tfstate", "tf/terraform.tfstate.backup", ".claude/settings.local.json",
                                       "src/x.txt", "data/d.bin", "run.log", "notes.md"))
    check("what git ignores arrives, node_modules doesn't", code == 0 and hub_files("keep") == want, out + str(hub_files("keep")))
    code, out = sh(A, "cd ~/src/keep && srcsync why data src/x.txt node_modules; srcsync ignores")
    check("why says so", "synced   keep/data  (git ignores it, but srcsync doesn't follow .gitignore)\n" in out and "synced   keep/src/x.txt\n" in out
          and "ignored  keep/node_modules  (node_modules is never synced)\n" in out and "\tkeep/.gitignore" not in out, out)
    must(A, "cd ~/src/keep && mkdir -p out test-results && touch out/x test-results/x paper.aux paper.tex && printf 'out\\n*.log\\n' > .srcsyncignore && echo more >> run.log")
    code, out = sync(A)
    files = set(hub_files("keep"))
    check("a .srcsyncignore holds back what it names, the built-in patterns too", code == 0 and {"keep/paper.tex", "keep/.srcsyncignore"} <= files
          and not files & {"keep/out/x", "keep/test-results/x", "keep/paper.aux"} and "more" not in must(HUB, "cat /src/keep/run.log"), out + str(sorted(files)))
    must(A, "cd ~/src/keep && mkdir -p app/project.inlang/cache/plugins app/cache cache && touch app/project.inlang/settings.json app/project.inlang/cache/plugins/x app/cache/x cache/x")
    code, out2 = sync(A)
    files = {f for f in hub_files("keep") if "cache" in f or "inlang" in f}
    check("a path on the built-in list: that folder stays at any depth, others of its name travel",
          code == 0 and files == {"keep/app/project.inlang/settings.json", "keep/app/cache/x", "keep/cache/x"}, out2 + str(files))
    code, out2 = sh(A, "cd ~/src/keep && srcsync why app/project.inlang/cache app/project.inlang/cache/plugins/x app/cache")
    check("why says so", out2.count("(**/project.inlang/cache is never synced)\n") == 2 and "synced   keep/app/cache\n" in out2, out2)
    check("and is named once", "\nnewly ignored\n  keep/out\n  keep/run.log   (*.log)\n" in out and "newly ignored" not in sync(A)[1], out)
    must(B, "srcsync track keep && srcsync && echo 'from b' >> ~/src/keep/notes.md && srcsync")
    code, out = sync(A)
    check("an edit to what git ignores comes back from b", code == 0 and "from b" in must(A, "cat ~/src/keep/notes.md"), out)


@scenario
def explained():
    """`why`, `ignores` and the rules a run names for the first time."""
    keep_repo()
    must(A, "cd ~/src/keep && printf 'data/\\n*.log\\n' > .srcsyncignore && mkdir -p ~/.config/git && echo .srcsyncignore > ~/.config/git/ignore")
    code, out = sh(A, "cd ~/src/keep && srcsync why local/n.md data run.log src/x.txt node_modules/dep nothere /tmp . ~/src/grp/inner/scratch")
    lines = out.splitlines()

    def said(start, *words):
        return any(line.startswith(start) and all(w in line for w in words) for line in lines)
    check("why: synced although git ignores it", said("synced   keep/local/n.md", "git ignores it, but srcsync doesn't follow .gitignore"), out)
    check("why: ignored, with the rule", said("ignored  keep/data", "(keep/.srcsyncignore: data/)") and said("ignored  keep/run.log", "(keep/.srcsyncignore: *.log)"), out)
    check("why: an ordinary file is synced", "synced   keep/src/x.txt" in lines, out)
    check("why: a never-synced name", said("ignored  keep/node_modules/dep", "node_modules is never synced"), out)
    check("why: a missing path and one outside the root", said("keep/nothere: no such file here") and said("/tmp: not inside"), out)
    check("why: a folder lists what is ignored below it", "synced   keep" in lines and said("  ignored  keep/data", "data/") and said("  ignored  keep/run.log"), out)
    check("why: a rule from a folder above the project", said("ignored  grp/inner/scratch", "(grp/.srcsyncignore: scratch)"), out)
    code, out = sh(A, "srcsync ignores")
    check("ignores lists paths with their rules", "keep/data\tkeep/.srcsyncignore: data/\n" in out and "grp/inner/scratch\tgrp/.srcsyncignore: scratch\n" in out, out)

    code, out = sync(A)
    check("a run names the new rules, and syncs the ignore file although git is told to ignore it", code == 0 and "\nnewly ignored\n  keep/data\n  keep/run.log   (*.log)\n" in out
          and "*.log" in must(HUB, "cat /src/keep/.srcsyncignore"), out)
    must(A, "cd ~/src/keep && echo cache2 >> .srcsyncignore && mkdir cache2 && echo z > cache2/z && echo m > more.log")
    code, out = sync(A)
    check("a new rule is shown once, a new file under a known rule is not", code == 0 and "\nnewly ignored\n  keep/cache2\n" in out and "more.log" not in out, out)
    code, out = sync(A)
    check("the next run doesn't repeat it", code == 0 and "newly ignored" not in out, out)


@scenario
def list_in_the_config():
    """`never` is a setting: the built-in list is only the default."""
    keep_repo()
    code, out = sh(A, "srcsync defaults")
    check("`srcsync defaults` prints the list, commented out", code == 0 and "\n#never = node_modules " in out, out)
    must(A, "cd ~/src/keep && mkdir -p skipme1 .venv src/gen src/other && touch skipme1/s.txt .venv/v src/gen/a.out src/gen/a.txt src/other/a.out "
            "&& echo 'never = node_modules/ skipme* **/gen/*.out' >> ~/.config/srcsync/config")
    code, out = sync(A)
    files = set(hub_files("keep"))
    check("`never` replaces the list, and takes the patterns of an ignore file", code == 0 and {"keep/.venv/v", "keep/src/gen/a.txt", "keep/src/other/a.out"} <= files
          and not files & {"keep/skipme1/s.txt", "keep/src/gen/a.out", "keep/node_modules/dep/index.js"}, out + str(sorted(files)))
    check("why follows the setting", "ignored  keep/skipme1  (skipme* is never synced)" in must(A, "srcsync why ~/src/keep/skipme1"))
    must(A, "sed -i 's/^never = .*/never = *_cache/' ~/.config/srcsync/config && mkdir ~/src/keep/.foo_cache && echo x > ~/src/keep/.foo_cache/f")
    code, out = sync(A)
    check("a `never` pattern holds for names with a leading dot too", code == 0 and sh(HUB, "test -e /src/keep/.foo_cache")[0] != 0
          and "never synced" in must(A, "srcsync why ~/src/keep/.foo_cache"), out)


@scenario
def only_on_the_remote():
    """A rule also holds for what only the remote has: nothing is deleted there, nothing comes here."""
    keep_repo()
    must(HUB, "cd /src/keep && echo big > src/only-remote.bin && echo t > src/x.tmp && echo y > 'odd [1].dat' && echo s > src/stays.txt")
    must(A, "printf '/src/only-remote.bin\\n*.tmp\\nodd [[]1].dat\\n' > ~/src/keep/.srcsyncignore")
    code, out = sync(A, "-n -v")
    check("a rule for a file that only the remote has: the plan leaves it out, and still brings what no rule names",
          code == 0 and not re.search(r"only-remote|x\.tmp|odd \[1\]", out) and "keep/src/stays.txt" in out, out)
    code, out = sync(A, "--mine-wins")
    files = hub_files("keep")
    check("--mine-wins doesn't delete it on the remote", {"keep/src/only-remote.bin", "keep/src/x.tmp", "keep/odd [1].dat"} <= set(must(HUB, "cd /src && find keep -type f").splitlines())
          and "keep/src/stays.txt" not in files, out + str(files))
    code, out = sync(A)
    check("and a plain run doesn't bring it here", code == 0 and sh(A, "ls ~/src/keep/src/only-remote.bin ~/src/keep/src/x.tmp 2>/dev/null")[1].strip() == "", out)


PATTERNS = ["a", "a*", "*", "?", "??", "*b", ".*", ".a*", "[ab]", "[!a]*", "x[!a]z", "x[a-]z", "x[a!]z", "a.b", "a+b", "a(b)", "$a", "^a", "a\\b", "a|b",
            "{a}", "{a,b}", "[[]a]", "a]", "?->*", "a,b", "/a", "/s/a", "s/a*", "/s/*", "s", "a[", "*'*", "/*/ab", "*>b", "a/", "**/a", "**/s/a", "s/**", "s/**/a", "**/s/**/ab", "**", "*\n!a", "!ab\na*", "s\n!/s", "s\n!/s/a", "/s/*\n!**/ab", "a*\n!*b\nab"]
NAMES = ["a", "ab", "abc", "a.b", "a-b", "a b", ".a", ".ab", "[a]", "a]", "{a}", "a,b", "a+b", "a(b)", "$a", "^a", "a\\b", "a|b", "xaz", "x-z", "x!z", "a->b",
         "#a", "a'b", "A"]


@scenario
def same_answer_as_unison():
    """srcsync explains the rules, Unison applies them: for every pattern and name the two must agree."""
    fresh()
    must(A, f"cat > /tmp/make.py <<'END'\npatterns, names = {PATTERNS!r}, {NAMES!r}" + """
import os
for i, pattern in enumerate(patterns):
    for folder in ("", "/s"):
        os.makedirs(f"src/x/{i:02}{folder}")
        for name in names:
            open(f"src/x/{i:02}{folder}/{name}", "w").close()
    with open(f"src/x/{i:02}/.srcsyncignore", "w") as f:
        f.write(pattern)
END
cd ~ && python3 /tmp/make.py && echo x > ~/.config/srcsync/projects""")
    files = set(must(A, "cd ~/src && find x -type f").splitlines())
    ignored = {line.split("\t")[0] for line in must(A, "srcsync ignores").splitlines()}
    expected = {f for f in files if not any("/".join(f.split("/")[:n]) in ignored for n in range(1, f.count("/") + 2))}
    code, out = sync(A)
    there = set(must(HUB, "cd /src && find x -type f").splitlines())
    check(f"{len(PATTERNS)} patterns, {len(files)} files, {len(files) - len(expected)} of them ignored: Unison does what srcsync says",
          code == 0 and there == expected and "Warning" not in out,
          f"missing: {sorted(expected - there)[:20]}\nthere although ignored: {sorted(there - expected)[:20]}\n{out[-500:]}")


@scenario
def unreadable_repo():
    """A repo that git can't read is synced like any other folder."""
    baseline()
    must(A, "mkdir -p ~/src/broken/.git && echo x > ~/src/broken/f.txt && touch ~/src/broken/.git/index")
    code, out = sync(A)
    check("it arrives, and the next run has nothing to do", code == 0 and not differ("broken", containers=(A, HUB)) and "nothing to do" in sync(A)[1], out)


@scenario
def not_inside_git():
    """Branches and worktrees carry names people choose. A rule for a folder of that name is not meant for them."""
    baseline()
    must(A, "printf 'go\\nlogs\\nconfig\\n' > ~/src/.srcsyncignore && cd ~/src/proj1 && mkdir logs target && touch logs/x target/x "
            "&& git switch -q -c target && echo t > t.txt && git add t.txt && git commit -q -m t && git branch feature/go && git branch venv "
            "&& git worktree add -q .wt/target feature/go && srcsync")
    code, out = sync(B)
    check("branches, their history and the config arrive", code == 0 and must(B, "cd ~/src/proj1 && git branch --format='%(refname:short)'").split() == ["feature/go", "main", "target", "venv"]
          and must(A, "cd ~/src/proj1 && git reflog") == must(B, "cd ~/src/proj1 && git reflog") and not differ("proj1/.git"), out + differ("proj1/.git"))
    check("the folders of that name don't", sh(B, "ls -d ~/src/proj1/logs ~/src/proj1/target ~/src/proj1/.wt/target")[1].count("No such file") == 3)
    code, out = sh(A, "cd ~/src/proj1 && srcsync why .git/refs/heads/target .git/refs/heads/feature/go target")
    check("why says so", out.count("synced   proj1/.git/refs") == 2 and "ignored  proj1/target" in out, out)

    # Names that nobody gives a branch, and branches that merely end like one.
    must(A, "cd ~/src/proj1 && touch .git/.DS_Store .git/refs/heads/.DS_Store && git branch restore && git branch AppStore && git branch COMMIT_MSG && srcsync")
    code, out = sync(B)
    check("a .DS_Store that Finder leaves in .git stays, branches that end like it arrive", code == 0 and sh(HUB, "find /src -name .DS_Store | grep .")[0] != 0
          and {"restore", "AppStore", "COMMIT_MSG"} <= set(must(B, "cd ~/src/proj1 && git branch --format='%(refname:short)'").split()), out)
    must(A, "cd ~/src/proj1 && touch NOTES_EDITMSG && srcsync")
    check("git's message files stay, a file of such a name outside .git travels", sh(HUB, "cd /src/proj1 && test -e NOTES_EDITMSG && ! test -e .git/COMMIT_EDITMSG")[0] == 0)
    out = must(A, "cd ~/src/proj1 && srcsync why .git/.DS_Store .git/COMMIT_EDITMSG NOTES_EDITMSG")
    check("why says so", out == "ignored  proj1/.git/.DS_Store  (.DS_Store is never synced)\nignored  proj1/.git/COMMIT_EDITMSG  (*_EDITMSG is never synced)\nsynced   proj1/NOTES_EDITMSG\n", out)


@scenario
def first_copy():
    """A project's rules hold for its first copy too, when they are still on the remote."""
    baseline()
    must(A, "mkdir -p ~/src/late ~/src/grp/inner/scratch ~/src/proj1/data ~/src/proj1/sub/gen && cd ~/src && touch late/f grp/inner/i.txt grp/inner/scratch/s proj1/data/d proj1/sub/gen/g proj1/sub/gen/keep && srcsync")
    must(A, "cd ~/src && echo late > .srcsyncignore && echo scratch > grp/.srcsyncignore && echo /data > proj1/.srcsyncignore && printf '# made\\ngen/*\\n!keep' > proj1/sub/.srcsyncignore && srcsync")
    must(HUB, "truncate -s 130M /src/proj1/data/d")
    must(B, "srcsync untrack proj1 && rm -r ~/src/proj1 && srcsync track proj1 grp/inner")
    code, out = sync(B)
    have = must(B, "cd ~/src && find . -name .git -prune -o -type f -printf '%P\\n' | LC_ALL=C sort").split()
    check("what they name isn't copied, nor called large", code == 0 and "large" not in out and have == [
        ".srcsyncignore", "grp/.srcsyncignore", "grp/inner/i.txt", "proj1/.srcsyncignore", "proj1/file1.txt", "proj1/file2.txt", "proj1/file3.txt", "proj1/sub/.srcsyncignore",
        "proj1/sub/data.txt", "proj1/sub/gen/keep"], f"{out}\n{have}")
    code, out = sync(B)
    check("the next run has nothing to do", code == 0 and "nothing to do" in out, out)
    must(B, "rm -rf ~/src ~/.local/state/srcsync && mkdir ~/src && echo '*' > ~/.config/srcsync/projects")
    code, out = sync(B)
    check("a new machine that syncs everything: a project that the root's ignore file names stays there, without a word", code == 0 and "late" not in out
          and sorted(must(B, "ls -A ~/src").split()) == [".srcsyncignore", "grp", "proj1", "proj2"], out)


@scenario
def synced_all_the_same():
    """A ! line beats every other rule, on both sides."""
    baseline()
    must(A, "cd ~/src/proj1 && mkdir -p tools/target/node_modules target logs && touch tools/target/keep.cfg tools/target/node_modules/x target/out logs/keep.log logs/other.log "
            "&& printf '!/tools/target\\n*.log\\n!keep.log\\n' > .srcsyncignore && mkdir ~/src/venv && echo 1 > ~/src/venv/f && echo '!/venv' > ~/src/.srcsyncignore")
    code, out = sync(A)
    want = ["proj1/.srcsyncignore", "proj1/file1.txt", "proj1/file2.txt", "proj1/file3.txt", "proj1/logs/keep.log", "proj1/sub/data.txt", "proj1/tools/target/keep.cfg"]
    check("what it names travels, never-synced names included, and nothing else", code == 0 and hub_files("proj1") == want and sh(HUB, "test -e /src/venv/f")[0] == 0, out + str(hub_files("proj1")))
    code, out = sh(A, "cd ~/src/proj1 && srcsync why tools/target/keep.cfg tools/target/node_modules target logs/keep.log logs/other.log; srcsync ls")
    check("why names the line", "synced   proj1/tools/target/keep.cfg  (proj1/.srcsyncignore: !/tools/target)\n" in out and "synced   proj1/logs/keep.log  (proj1/.srcsyncignore: !keep.log)\n" in out
          and "(node_modules is never synced)" in out and "(target is never synced)" in out and "ignored  proj1/logs/other.log  (proj1/.srcsyncignore: *.log)\n" in out, out)
    check("ls shows a project of such a name", re.search(r"^\* venv +here and on remote$", out, re.MULTILINE), out)
    must(HUB, "cd /src/proj1 && mkdir new && truncate -s 130M new/keep.log new/other.log new/ok && chown -R srcsync: new")
    code, out = sync(A, "-n")
    check("what is large there is named by the same rules", "\n  proj1/new/keep.log    130 MiB\n  proj1/new/ok          130 MiB\n" in out and "other" not in out, out)
    must(HUB, "cd /src/proj1/new && truncate -s 1 keep.log other.log ok")
    code, out = sync(A)
    check("and comes by them", code == 0 and must(A, "ls ~/src/proj1/new").split() == ["keep.log", "ok"], out)


@scenario
def project_named_by_a_rule():
    """A project that is on the list although a rule holds it back: named by every run until that is settled, and never
    taken for a deleted one."""
    baseline()
    must(A, "mkdir -p ~/src/group/inner ~/src/late && echo 1 | tee ~/src/group/inner/f ~/src/late/f && echo inner > ~/src/group/.srcsyncignore")
    code, out = sh(A, "srcsync track group/inner")
    check("a rule in a folder above it: not tracked, with the rule", code == 1 and "group/inner: not tracked, it is ignored on every machine (group/.srcsyncignore: inner)" in out, out)
    must(A, "printf 'proj1\\nlate\\ngroup/inner\\ntarget\\n' > ~/.config/srcsync/projects && mkdir ~/src/target && touch ~/src/target/x && srcsync; true")
    must(A, "echo late > ~/src/.srcsyncignore && echo more | tee -a ~/src/late/f >> ~/src/proj1/file1.txt")
    for run in ("the run", "the next run"):
        code, out = sync(A)
        check(f"{run} names them, each with its rule and the way out, exit 1", code == 1 and "deleted" not in out and "\nleft out this time\n"
              "  group/inner   group/.srcsyncignore: inner. `srcsync untrack group/inner` takes it off this machine's list\n"
              "  late   .srcsyncignore: late. `srcsync untrack late` takes it off this machine's list\n"
              "  target   target is never synced. `srcsync untrack target` takes it off this machine's list\n" in out, out)
    check("the rest synced, they didn't", "more" in must(HUB, "cat /src/proj1/file1.txt") and must(HUB, "cat /src/late/f") == "1\n" and sh(HUB, "ls -d /src/target /src/group/inner")[1].count("No such file") == 2)
    code, out = sh(A, "cd ~/src && srcsync why late/f group/inner target")
    check("why says the same", out == "ignored  late/f  (.srcsyncignore: late)\nignored  group/inner  (group/.srcsyncignore: inner)\nignored  target  (target is never synced)\n", out)
    code, out = sh(A, "srcsync untrack late group/inner target && srcsync")
    check("off the list: exit 0, not a word", code == 0 and "late" not in out.split("remote: connecting")[1], out)


@scenario
def nested_pick():
    """A nested pick takes the ignore files above it along."""
    keep_repo()
    must(B, "srcsync track grp/inner keep && srcsync")
    check("a nested pick gets the ignore file above it, and obeys it",
          must(B, "cd ~/src && find grp -type f | LC_ALL=C sort").split() == ["grp/.srcsyncignore", "grp/inner/i.txt"], must(B, "find ~/src/grp"))
