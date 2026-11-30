#!/usr/bin/env python3
"""Run the full experiment matrix (E1 to E5), SEEDS repetitions each, with up to
SLOTS runs in parallel on separate Docker networks.

Shared default configuration: N=10, loss 0, no churn, k=3, T=2 s, warm-up 15 s,
send window 45 s, drain 20 s. Runs that would be identical across experiments
(e.g. E1 loss 0 = E2 "no churn" = E4 T=2) are run once, under E1.

Usage: python3 testbed/sweep.py [--seeds 1-5] [--slots 3] [--only E3]
"""
import argparse
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent

def matrix():
    runs = []
    for loss in (0, 5, 10, 20):
        runs.append(("E1", ["--system", "p2p", "--k", "3", "--loss", str(loss)]))
        runs.append(("E1", ["--system", "baseline", "--loss", str(loss)]))
    for churn in (120, 30):
        for k in (0, 1, 3, 8):  # k=8: every other peer holds a copy (epidemic-like upper bound)
            runs.append(("E2", ["--system", "p2p", "--k", str(k), "--churn-on", str(churn)]))
        runs.append(("E2", ["--system", "baseline", "--churn-on", str(churn)]))
    for d in (30, 60):
        runs.append(("E3", ["--system", "p2p", "--k", "3", "--partition", str(d)]))
        runs.append(("E3", ["--system", "baseline", "--partition", str(d)]))
    for T in (1, 5, 10):
        runs.append(("E4", ["--system", "p2p", "--k", "3", "--loc-interval", str(T)]))
        runs.append(("E4", ["--system", "baseline", "--loc-interval", str(T)]))
    runs.append(("E5", ["--system", "p2p", "--k", "3", "--central-fault", "30"]))
    runs.append(("E5", ["--system", "baseline", "--central-fault", "30"]))
    return runs


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--seeds", default="1-5")
    p.add_argument("--slots", type=int, default=3)
    p.add_argument("--only", default=None, help="run only this experiment label")
    a = p.parse_args()
    lo, hi = map(int, a.seeds.split("-"))
    jobs = [(exp, args, seed) for seed in range(lo, hi + 1) for exp, args in matrix()
            if a.only in (None, exp)]
    free = list(range(a.slots))
    print(f"{len(jobs)} runs, {a.slots} in parallel", flush=True)

    def work(job):
        exp, args, seed = job
        slot = free.pop()
        try:
            t0 = time.time()
            r = subprocess.run([sys.executable, str(HERE / "run.py"), "--exp", exp, "--seed", str(seed),
                                "--slot", str(slot), *args], capture_output=True, text=True)
            print(f"[{time.strftime('%H:%M:%S')}] {exp} seed{seed} {' '.join(args)} -> rc={r.returncode} "
                  f"{time.time() - t0:.0f}s {r.stdout.strip()[-80:]} {r.stderr.strip()[-200:]}", flush=True)
        finally:
            free.append(slot)

    with ThreadPoolExecutor(a.slots) as ex:
        list(ex.map(work, jobs))


if __name__ == "__main__":
    main()
