"""install.sh on a new machine."""
import os
import subprocess

from rig import TOP, A, check, fresh, must, sh
from scenarios import scenario


@scenario
def new_machine():
    """In a home of its own, so that the machine's own settings stay."""
    fresh()
    must(A, "rm -rf /tmp/tool /tmp/home && mkdir /tmp/tool /tmp/home")
    for name in ("install.sh", "srcsync"):
        subprocess.run(["docker", "cp", "-q", os.path.join(TOP, name), f"{A}:/tmp/tool/{name}"], check=True)
    run = "export HOME=/tmp/home CDPATH=/tmp; cd ~ && /tmp/tool/install.sh"
    code, out = sh(A, f"{run} --root code")
    check("without --remote: says what is missing", code == 2 and "--remote USER@HOST:PORT:/PATH" in out, out)
    code, out = sh(A, f"{run} --root code --remote dev@hub:2222:/src")
    config = must(A, "cat /tmp/home/.config/srcsync/config")
    check("a relative --root becomes a full path, and the folder is made", code == 0 and "root = /tmp/home/code\n" in config and "remote = dev@hub:2222:/src\n" in config
          and sh(A, "test -d /tmp/home/code")[0] == 0, out + config)
    check("the lists are in the config, commented out", "\n#never = node_modules " in config and "\n#always = local/ " in config, config)
    code, out = sh(A, "export HOME=/tmp/home; cd / && ~/.local/bin/srcsync why ~/code/x; ~/.local/bin/srcsync -h")
    check("the linked command runs with it", code == 0 and "code/x" not in out.split("no such file")[0].split("x:")[0] and "srcsync keep" in out, out)
    must(A, "echo proj1 > /tmp/home/.config/srcsync/projects")
    code, out = sh(A, f"{run} --remote other@else:1:/x --copy --git-settings")
    check("a second time: config and list are kept, --copy replaces the link", code == 0 and must(A, "cat /tmp/home/.config/srcsync/config") == config
          and must(A, "cat /tmp/home/.config/srcsync/projects") == "proj1\n" and sh(A, "test -L /tmp/home/.local/bin/srcsync")[0] != 0
          and sh(A, "cmp /tmp/home/.local/bin/srcsync /tmp/tool/srcsync")[0] == 0, out)
    check("--git-settings sets them", must(A, "HOME=/tmp/home git config --global core.checkStat") == "minimal\n")
