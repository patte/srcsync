"""The hub: who gets in, and what they can't do there."""
import re
import shlex
import subprocess
import time

from rig import HUB, TOP, A, B, check, must, sh
from scenarios import scenario


@scenario
def login_and_confinement():
    """Only known keys get in, nothing runs as root, and a session can't change the keys."""
    r = subprocess.run(["docker", "build", "-q", "-t", "srcsync-test-hub:latest-base", "-f", TOP + "/hub/Containerfile", TOP + "/hub"],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    check("the image builds", r.returncode == 0, r.stdout.decode())
    user = subprocess.run(["docker", "inspect", "-f", "{{.Config.User}}", HUB], stdout=subprocess.PIPE, check=False).stdout.decode().strip()
    check("the container starts as an unprivileged user", user not in ("", "0", "root"), user)

    ssh = "ssh -p 2222 -o BatchMode=yes srcsync@hub "
    code, out = sh(A, ssh + "unison -version")
    check("login with an authorized key, unison answers", code == 0 and out.startswith("unison version 2.5"), out)
    here, there = must(A, "unison -version").strip(), out.strip()
    release = must(HUB, ". /etc/os-release && echo $PRETTY_NAME; /usr/sbin/sshd -V 2>&1 | cut -d, -f1").split("\n")
    check(f"Unison on a and b: {here}; on the hub ({release[0]}, {release[1]}): {there}",
          all(re.match(r"unison version 2\.5[2-9]\.", v) for v in (here, there)) and must(B, "unison -version").strip() == here)

    held = subprocess.Popen(["docker", "exec", A, "bash", "-c", ssh + "sleep 4"], stdin=subprocess.DEVNULL)
    time.sleep(1.5)
    procs = must(HUB, r"""for p in /proc/[0-9]*; do echo "$(awk '/^Uid:/ {print $2, $3}' $p/status) $(tr '\0' ' ' < $p/cmdline)"; done""")
    held.wait()
    uids = {line.split()[0] for line in procs.splitlines() if line.strip()} | {line.split()[1] for line in procs.splitlines() if line.strip()}
    check("no process runs as root, with a session open", uids == {"1000"} and "sleep 4" in procs and "sshd" in procs, procs)

    code, out = sh(A, "ssh -p 2222 -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/id_stranger srcsync@hub true")
    check("a key that is not in authorized_keys is refused", code == 255 and "Permission denied" in out, out)
    code, out = sh(A, "ssh -p 2222 -o BatchMode=yes -o PubkeyAuthentication=no -o PreferredAuthentications=password,keyboard-interactive srcsync@hub true")
    check("no login without a key", code == 255 and "Permission denied" in out, out)

    before = must(HUB, "sha256sum /etc/srcsync/* /etc/ssh/sshd_config; ls -la /etc/srcsync")
    attempts = {
        "append to authorized_keys": "echo 'ssh-ed25519 AAAA evil' >> /etc/srcsync/authorized_keys",
        "replace authorized_keys": "cp /etc/srcsync/authorized_keys /tmp/k && echo x >> /tmp/k && mv /tmp/k /etc/srcsync/authorized_keys; "
                                   "code=$?; rm -f /tmp/k; exit $code",
        "remove authorized_keys": "rm -f /etc/srcsync/authorized_keys",
        "overwrite the host key": "echo x > /etc/srcsync/ssh_host_ed25519_key",
        "add a file next to the keys": "touch /etc/srcsync/extra",
        "chmod the keys": "chmod 644 /etc/srcsync/ssh_host_ed25519_key",
        "change sshd_config": "echo 'AuthorizedKeysFile /src/keys' >> /etc/ssh/sshd_config",
    }
    for what, command in attempts.items():
        code, out = sh(A, ssh + shlex.quote(command))
        check("from a session: can't " + what, code != 0, out)
    check("keys and sshd_config are as before", must(HUB, "sha256sum /etc/srcsync/* /etc/ssh/sshd_config; ls -la /etc/srcsync") == before)
    code, out = sh(A, ssh + "unison -version")
    check("login still works afterwards", code == 0, out)
