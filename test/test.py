#!/usr/bin/env python3
"""Runs the scenarios: test.py [TOPIC|TOPIC.SCENARIO...], started by run.sh.

Every scenario gets a rig for itself, several run side by side (RIGS, default 6). One `ok` or `FAIL` line per
check, exit code 1 if any failed. The machines have git's defaults: no core.checkStat, no GIT_OPTIONAL_LOCKS.
"""
import importlib
import os
import queue
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

TEST = os.path.dirname(os.path.abspath(__file__))
# These take longest, so they start first.
LONG = ("run.one_login", "run.progress", "index.tracked_symlink", "index.racy_index", "run.at_a_terminal", "run.two_at_once")


def chosen(wanted):
    import scenarios
    for topic in scenarios.TOPICS:
        importlib.import_module("scenarios." + topic)
    names = [n for n in scenarios.ALL if not wanted or n in wanted or n.split(".")[0] in wanted]
    unknown = [w for w in wanted if not any(w in (n, n.split(".")[0]) for n in scenarios.ALL)]
    if unknown:
        sys.exit("no such scenario: {}\nthere are: {}".format(", ".join(unknown), " ".join(scenarios.ALL)))
    return sorted(names, key=lambda n: n not in LONG)


def run_here(name):
    """One scenario on the rig this process was given (RIG)."""
    chosen([name])
    import rig
    import scenarios
    try:
        scenarios.ALL[name]()
    except Exception as error:  # noqa: BLE001  a broken scenario is a failed one, the others still run
        rig.check("ran to its end", False, error)
    return 1 if rig.failed else 0


def run_all(names):
    rigs = queue.Queue()

    def start(number):
        env = dict(os.environ, RIG=str(number))
        r = subprocess.run([os.path.join(TEST, "run.sh"), "rig"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
        if r.returncode != 0:
            sys.exit(f"rig {number} doesn't start:\n{r.stdout}")
        rigs.put(env)

    def run(name):
        env, started = rigs.get(), time.time()
        r = subprocess.run([sys.executable, __file__, "--here", name], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
        rigs.put(env)
        return name, r, time.time() - started

    count = min(int(os.environ.get("RIGS", "6")), len(names))
    ok = failed = 0
    with ThreadPoolExecutor(max_workers=2 * count) as pool:
        starting = [pool.submit(start, n + 1) for n in range(count)]
        for done in as_completed([pool.submit(run, name) for name in names]):
            name, r, took = done.result()
            print(f"--- {name} ({took:.0f} s)\n{r.stdout}", end="", flush=True)
            ok += r.stdout.count("\nok   ") + r.stdout.startswith("ok   ")
            failed += r.returncode != 0
        for s in starting:
            s.result()
    print(f"\n{len(names)} scenarios, {ok} checks ok, " + (f"{failed} scenarios failed" if failed else "none failed"), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run_here(sys.argv[2]) if sys.argv[1:2] == ["--here"] else run_all(chosen(sys.argv[1:])))
