"""The Mac itself."""
import os
import re
import shlex
import shutil
import subprocess

from rig import HUB, RIG, TEST, TOP, B, check, fresh, must, sh, skip, sync
from scenarios import scenario


@scenario
def on_this_mac():
    """Python 3.9, Unison 2.54 and macOS against the hub, in test/local only."""
    local = os.path.join(TEST, "local", RIG)
    if not shutil.which("unison") or not os.path.exists(os.path.join(local, "config", "config")):
        return skip("srcsync on this Mac", f"no unison here, or no {local}/config")
    root, state = os.path.join(local, "src"), os.path.join(local, "state")
    env = dict(os.environ, SRCSYNC_CONFIG=os.path.join(local, "config"), SRCSYNC_STATE=state, GIT_CONFIG_GLOBAL="/dev/null",
               GIT_CONFIG_SYSTEM="/dev/null", GIT_AUTHOR_NAME="Test Dev", GIT_AUTHOR_EMAIL="dev@test.invalid",
               GIT_COMMITTER_NAME="Test Dev", GIT_COMMITTER_EMAIL="dev@test.invalid", TERM="xterm-256color")

    def mac(script, cwd=root):
        r = subprocess.run(["bash", "-c", script], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        return r.returncode, r.stdout.decode("utf-8", "replace")

    srcsync = "/usr/bin/python3 " + shlex.quote(os.path.join(TOP, "srcsync"))
    fresh()
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(state, ignore_errors=True)
    os.makedirs(root)
    with open(os.path.join(local, "config", "projects"), "w") as f:
        f.write("*\n")
    code, out = mac("mkdir macproj && cd macproj && git init -q -b main && echo one > one.txt && printf 'local/\\nnode_modules/\\n' > .gitignore && "
                    "mkdir local node_modules && echo n > local/notes.md && echo x > node_modules/x.js && git add -A && git commit -q -m one")
    if code != 0:
        raise RuntimeError(out)
    version = mac("/usr/bin/python3 --version")[1].strip()
    code, out = mac(srcsync)
    check(f"first sync from the Mac ({version}) exits 0", code == 0 and re.search(r"^to remote\n  macproj\s+1$", out, re.MULTILINE), out)
    have = sorted(must(HUB, "cd /src/macproj && find . -mindepth 1 -not -path './.git/*' -printf '%P\\n'").split())
    check("the hub has what travels", have == [".git", ".gitignore", "local", "local/notes.md", "one.txt"], have)
    code, out = mac(srcsync)
    check("second run: nothing to do", code == 0 and "nothing to do" in out, out)
    must(B, "srcsync track macproj && srcsync && cd ~/src/macproj && git status >/dev/null && echo two >> one.txt && git commit -q -am 'second, on b' && srcsync")
    code, out = mac("cd macproj && git status >/dev/null && git diff >/dev/null; cd .. && " + srcsync)
    check("b committed, the Mac only looked: exit 0, on b's commit",
          code == 0 and "changed here" not in out and mac("git -C macproj log -1 --format=%H")[1] == must(B, "cd ~/src/macproj && git log -1 --format=%H"), out)
    code, out = mac("git -C macproj --no-optional-locks status --porcelain")
    check("clean tree on the Mac", code == 0 and not out.strip(), out)
    code, out = mac(srcsync + " ls")
    check("`srcsync ls` on the Mac", code == 0 and re.search(r"^\* macproj\s+here and on remote$", out, re.MULTILINE), out)

    # Decomposed names (u + combining dots): Unison sends them composed.
    mac("echo '*.pdf' | tee macproj/.srcsyncignore >> macproj/.gitignore")
    for name in ("U\u0308bersicht.pdf", "U\u0308bersicht.txt", "Notf\u00e4lle.pdf", "Notf\u00e4lle.txt"):
        with open(os.path.join(root, "macproj", name), "w") as f:
            f.write("x\n")
    mac("cd macproj && git add -A && git add -f .srcsyncignore && git commit -q -m names")
    code, out = mac(srcsync)
    have = must(HUB, "cd /src/macproj && ls").split()
    check("names with an umlaut, composed or not: the ignored ones stay on the Mac, the tracked ones travel",
          code == 0 and have == ["Notf\u00e4lle.txt", "local", "one.txt", "\u00dcbersicht.txt"], f"{out}\n{have!r}")
    code, out = sync(B)
    status = must(B, "cd ~/src/macproj && git --no-optional-locks status --porcelain")
    check("b gets them and git there sees a clean tree", code == 0 and "from remote" in out and not status.strip(), out + status)
    code, out = mac(srcsync)
    check("the Mac's next run has nothing to do", code == 0 and "nothing to do" in out, out)

    # As soon as a Mac takes part, Unison ignores case, in the rules too.
    mac("mkdir -p macproj/Target macproj/Docs && echo x > macproj/Target/f && echo x > macproj/Docs/f && echo docs > .srcsyncignore")
    code, out = mac(f"{srcsync}; {srcsync} why macproj/Target macproj/Docs")
    check("Target/ and a rule in another case: they stay, and `why` says so", sh(HUB, "ls -d /src/macproj/Target /src/macproj/Docs")[1].count("No such file") == 2
          and "ignored  macproj/Target  (target is never synced)" in out and "ignored  macproj/Docs  (.srcsyncignore: docs)" in out, out)

    # A rule means a name in both its forms, \u00fc as one letter or as u and its dots.
    folder = os.path.join(root, "macproj", "Bu\u0308ro")
    os.mkdir(folder)
    with open(os.path.join(folder, ".srcsyncignore"), "w") as f:
        f.write("\u00dcbung\nMu\u0308ll\n")
    for name in ("U\u0308bung", "M\u00fcll", "U\u0308bung 2"):
        with open(os.path.join(folder, name), "w") as f:
            f.write("x\n")
    code, out = mac(f"{srcsync}; {srcsync} why macproj/B*/*")
    have = must(HUB, "ls /src/macproj/B*").splitlines()
    check("a rule with an umlaut holds for both forms of it, for Unison and for `why`", have == ["\u00dcbung 2"] and out.count("\nignored  ") == 2
          and re.search("^synced   macproj/.* 2$", out, re.MULTILINE), f"{out}\n{have!r}")

    must(HUB, "find /src/macproj -mindepth 1 -delete")
    code, out = mac(f"{srcsync}; {srcsync} track macproj && {srcsync} && ls macproj")
    check("emptied on the hub, `track` on the Mac: it is copied back there and stays here", code == 0 and "deleted on the remote" in out and "one.txt" in out.split("done in")[-1].split()
          and must(HUB, "cat /src/macproj/one.txt").startswith("one"), out)

    # A project, and a repo below one, with an umlaut in two parts.
    for name in ("Bu\u0308ro", "plain/Mu\u0308ll", "Tu\u0308r"):
        os.makedirs(os.path.join(root, name))
        mac("git init -q -b main && echo one > f && git add -A && git commit -q -m one", cwd=os.path.join(root, name))
    first = mac(srcsync)[1]
    must(B, "srcsync track B\u00fcro plain && srcsync && cd ~/src && for d in B\u00fcro plain/M\u00fcll; do (cd $d && echo two >> f && git commit -q -a -m two); done && srcsync")
    for name in ("Bu\u0308ro", "plain/Mu\u0308ll"):
        mac("chmod u+x f && chmod u-x f && git status", cwd=os.path.join(root, name))
    code, out = mac(srcsync)
    check("an umlaut in a project's name: one and the same project on both sides, and a repo that the Mac only looked at gets b's commit", code == 0
          and re.search("^  B\u00fcro +1$", first, re.MULTILINE) and out.count("only looked at here, the remote's is taken") == 2 and "deleted" not in out
          and mac("cat Bu\u0308ro/f plain/Mu\u0308ll/f")[1] == "one\ntwo\n" * 2, first + out)
    must(HUB, "rm -r /src/T\u00fcr")
    code, out = mac(f"{srcsync}; {srcsync} ls")
    check("deleted on the hub after its first copy: it isn't copied back there, and `ls` has each project once", "\ndeleted on the remote, still here\n  T\u00fcr\n" in out
          and re.search("^\\* B\u00fcro +here and on remote$", out, re.MULTILINE) and re.search("^\\* T\u00fcr +here$", out, re.MULTILINE) and sh(HUB, "test -e /src/T\u00fcr")[0] != 0, out)
