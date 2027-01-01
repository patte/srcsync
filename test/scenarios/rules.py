"""What is ignored, and how srcsync explains it."""
import re

from rig import HUB, A, B, baseline, check, differ, follow_gitignore, fresh, must, sh, sync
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


def keep_repo(follow=False):
    fresh()
    if follow:
        follow_gitignore(A)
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
    check("the end of a path on the built-in list: that folder stays, others of its name travel",
          code == 0 and files == {"keep/app/project.inlang/settings.json", "keep/app/cache/x", "keep/cache/x"}, out2 + str(files))
    code, out2 = sh(A, "cd ~/src/keep && srcsync why app/project.inlang/cache app/project.inlang/cache/plugins/x app/cache")
    check("why says so", out2.count("(project.inlang/cache is never synced)\n") == 2 and "synced   keep/app/cache\n" in out2, out2)
    check("and is named once", "\nnewly ignored\n  keep/out\n  keep/run.log   (*.log)\n" in out and "newly ignored" not in sync(A)[1], out)
    must(B, "srcsync track keep && srcsync && echo 'from b' >> ~/src/keep/notes.md && srcsync")
    code, out = sync(A)
    check("an edit to what git ignores comes back from b", code == 0 and "from b" in must(A, "cat ~/src/keep/notes.md"), out)


@scenario
def explained():
    """gitignore = yes: `why`, `ignores` and the rules a run names for the first time."""
    code, out = keep_repo(follow=True)
    check("first run exits 0 and lists no new rules", code == 0 and "newly ignored" not in out, out)
    want = sorted("keep/" + f for f in (".gitignore", "local/n.md", ".env", "tf/terraform.tfstate", "tf/terraform.tfstate.backup",
                                       ".claude/settings.local.json", "src/x.txt"))
    check("what is always synced arrives, the rest of what git ignores doesn't", hub_files("keep") == want, hub_files("keep"))

    code, out = sh(A, "cd ~/src/keep && srcsync why local/n.md data run.log src/x.txt tf/terraform.tfstate node_modules/dep nothere /tmp . ~/src/grp/inner/scratch")
    lines = out.splitlines()

    def said(start, *words):
        return any(line.startswith(start) and all(w in line for w in words) for line in lines)
    check("why: synced although git ignores it, with the reason",
          said("synced   keep/local/n.md", "local/ is always synced") and said("synced   keep/tf/terraform.tfstate", "*.tfstate* is always synced"), out)
    check("why: ignored, with git's rule", said("ignored  keep/data", "keep/.gitignore: data/") and said("ignored  keep/run.log", "keep/.gitignore: *.log"), out)
    check("why: an ordinary file is synced", "synced   keep/src/x.txt" in lines, out)
    check("why: a never-synced name", said("ignored  keep/node_modules/dep", "node_modules is never synced"), out)
    check("why: a missing path and one outside the root", said("keep/nothere: no such file here") and said("/tmp: not inside"), out)
    check("why: a folder lists what is ignored below it", said("synced   keep") and said("  ignored  keep/data", "data/") and said("  ignored  keep/notes.md"), out)
    check("why: a .srcsyncignore rule", said("ignored  grp/inner/scratch", "grp/.srcsyncignore: scratch"), out)
    code, out2 = sh(A, "srcsync ignores")
    check("ignores lists paths with their rules", "keep/data\tkeep/.gitignore: data/" in out2 and "grp/inner/scratch\tgrp/.srcsyncignore: scratch" in out2, out2)

    must(A, "cd ~/src/keep && echo 'cache2/' >> .gitignore && mkdir cache2 && echo z > cache2/z && echo m > more.log")
    code, out = sync(A)
    check("a new rule is shown once, a new file under a known rule is not",
          code == 0 and "newly ignored" in out and "\nnewly ignored\n  keep/cache2\n" in out and "more.log" not in out, out)
    code, out = sync(A)
    check("the next run doesn't repeat it", code == 0 and "newly ignored" not in out, out)

    must(A, "echo '!notes.md' > ~/src/keep/.srcsyncignore")
    code, out = sync(A)
    check("a !line syncs what git ignores", code == 0 and "keep/notes.md" in hub_files("keep"), out)
    code, out = sh(A, "srcsync why ~/src/keep/notes.md")
    check("why names that line", "synced   keep/notes.md  (git ignores it, but !notes.md in keep/.srcsyncignore)" in out, out)

    must(A, "mkdir -p ~/.config/git && echo .srcsyncignore > ~/.config/git/ignore && echo '# changed' >> ~/src/keep/.srcsyncignore")
    code, out = sync(A)
    check("the ignore files are synced although git is told to ignore them", code == 0 and "# changed" in must(HUB, "cat /src/keep/.srcsyncignore")
          and "synced   keep/.srcsyncignore  (git ignores it, but .srcsyncignore is always synced)" in must(A, "srcsync why ~/src/keep/.srcsyncignore"), out)

    must(A, "sed -i '/^gitignore/d' ~/.config/srcsync/config")
    code, out = sync(A)
    files = hub_files("keep")
    check("without that line everything is synced but the never-synced names",
          code == 0 and {"keep/data/d.bin", "keep/run.log", "keep/cache2/z"} <= set(files) and not any("node_modules" in f for f in files), out + str(files))


@scenario
def lists_in_the_config():
    """`never` and `always` are settings: the built-in lists are only the default."""
    keep_repo(follow=True)
    code, out = sh(A, "srcsync defaults")
    check("`srcsync defaults` prints both lists, commented out", code == 0 and "#never = node_modules " in out and "#always = local/ .env " in out and "\n#gitignore = yes\n" in out, out)
    must(A, "cd ~/src/keep && printf 'wanted/\\n*.keep\\n' >> .gitignore && mkdir wanted skipme1 && echo w > wanted/w.txt && echo k > x.keep "
            "&& echo s > skipme1/s.txt && echo 'changed' >> local/n.md && echo 'changed' >> .env "
            "&& printf 'never = node_modules skipme* gen/*.out\\nalways = wanted/ *.keep\\n' >> ~/.config/srcsync/config")
    code, out = sync(A)
    files = set(hub_files("keep"))
    check("`always` replaces the list: the new entries are synced",
          code == 0 and {"keep/wanted/w.txt", "keep/x.keep"} <= files, out + str(sorted(files)))
    check("what was on the old list is now ignored like anything git ignores",
          "changed" not in must(HUB, "cat /src/keep/local/n.md /src/keep/.env"), must(HUB, "cat /src/keep/local/n.md /src/keep/.env"))
    check("`never` replaces the list, and takes patterns", not any(f.startswith("keep/skipme1") for f in files), sorted(files))
    must(A, "mkdir -p ~/src/keep/src/gen ~/src/keep/src/other && touch ~/src/keep/src/gen/a.out ~/src/keep/src/gen/a.txt ~/src/keep/src/other/a.out")
    code, out = sync(A)
    check("also in the end of a path", code == 0 and {f for f in hub_files("keep/src") if "/a." in f} == {"keep/src/gen/a.txt", "keep/src/other/a.out"}, out)
    code, out = sh(A, "cd ~/src/keep && srcsync why wanted/w.txt local/n.md skipme1")
    check("why follows the settings", "synced   keep/wanted/w.txt  (git ignores it, but wanted/ is always synced)" in out
          and "ignored  keep/local" in out and "ignored  keep/skipme1  (skipme1 is never synced)" in out, out)
    must(A, "sed -i 's/^never = .*/never = *_cache/' ~/.config/srcsync/config && mkdir ~/src/keep/.foo_cache && echo x > ~/src/keep/.foo_cache/f")
    code, out = sync(A)
    check("a `never` pattern holds for names with a leading dot too", code == 0 and sh(HUB, "test -e /src/keep/.foo_cache")[0] != 0
          and "never synced" in must(A, "srcsync why ~/src/keep/.foo_cache"), out)


@scenario
def only_on_the_remote():
    """A rule also holds for what only the remote has: nothing is deleted there, nothing comes here."""
    keep_repo()
    must(HUB, "cd /src/keep && echo big > src/only-remote.bin && echo t > src/x.tmp && echo y > 'odd [1].dat' && echo s > src/stays.txt")
    must(A, "printf '!notes.md\\n/src/only-remote.bin\\n*.tmp\\nodd [[]1].dat\\n' > ~/src/keep/.srcsyncignore")
    code, out = sync(A, "-n -v")
    check("a rule for a file that only the remote has: the plan leaves it out, and still brings what no rule names",
          code == 0 and not re.search(r"only-remote|x\.tmp|odd \[1\]", out) and "keep/src/stays.txt" in out, out)
    code, out = sync(A, "--mine-wins")
    files = hub_files("keep")
    check("--mine-wins doesn't delete it on the remote", {"keep/src/only-remote.bin", "keep/src/x.tmp", "keep/odd [1].dat"} <= set(must(HUB, "cd /src && find keep -type f").splitlines())
          and "keep/src/stays.txt" not in files, out + str(files))
    code, out = sync(A)
    check("and a plain run doesn't bring it here", code == 0 and sh(A, "ls ~/src/keep/src/only-remote.bin ~/src/keep/src/x.tmp 2>/dev/null")[1].strip() == "", out)
    must(HUB, "cd /src/keep && rm -rf src/only-remote.bin src/x.tmp 'odd [1].dat'")
    must(A, "echo '!notes.md' > ~/src/keep/.srcsyncignore && srcsync")


PATTERNS = ["a", "a*", "*", "?", "??", "*b", ".*", ".a*", "[ab]", "[!a]*", "x[!a]z", "x[a-]z", "x[a!]z", "a.b", "a+b", "a(b)", "$a", "^a", "a\\b", "a|b",
            "{a}", "{a,b}", "[[]a]", "a]", "?->*", "a,b", "/a", "/s/a", "s/a*", "/s/*", "s", "a[", "*'*", "/*/ab", "*>b"]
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
    """One repo git can't read: what it ignores is unknown, so its project stays behind. The others don't."""
    baseline()
    follow_gitignore(A)
    must(A, "mkdir -p ~/src/broken/.git && echo x > ~/src/broken/f.txt && echo edit >> ~/src/proj1/file1.txt")
    code, out = sync(A)
    check("it is left out with a note, the rest syncs, exit 1", code == 1 and re.search(r"^left out this time\n  broken   git can't read broken \(", out, re.MULTILINE)
          and "edit" in must(HUB, "cat /src/proj1/file1.txt") and sh(HUB, "test -e /src/broken")[0] != 0, out)
    must(A, "sed -i '/^gitignore/d' ~/.config/srcsync/config")
    code, out = sync(A, "-n")
    check("without following .gitignore it doesn't matter", code == 0 and "git can't" not in out and re.search(r"^  broken +1$", out, re.MULTILINE), out)
    must(A, "rm -r ~/src/broken/.git")
    follow_gitignore(A)
    code, out = sync(A)
    check("repaired: it syncs", code == 0 and not differ("broken", containers=(A, HUB)), out)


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
    check("why says so", "ignored  proj1/.git/.DS_Store  (.DS_Store is never synced)" in must(A, "srcsync why ~/src/proj1/.git/.DS_Store"))


@scenario
def nested_pick():
    """A nested pick takes the ignore files above it along."""
    keep_repo()
    must(B, "srcsync track grp/inner keep && srcsync")
    check("a nested pick gets the ignore file above it, and obeys it",
          must(B, "cd ~/src && find grp -type f | LC_ALL=C sort").split() == ["grp/.srcsyncignore", "grp/inner/i.txt"], must(B, "find ~/src/grp"))
