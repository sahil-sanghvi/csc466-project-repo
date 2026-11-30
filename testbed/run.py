#!/usr/bin/env python3
"""Run one experiment configuration for one seed.

Launches N P2P peers (or N baseline clients + 1 server) as Docker containers on
a private bridge network, injects faults on a schedule, then collects the
JSON-lines logs into results/raw/<exp>/<config>/seed<k>/.

Faults (netem is not available on the experiment host kernel, see README):
  loss       iptables statistic match: drop each incoming packet with prob p
  churn      docker stop / docker start with exponential on/off times
  partition  iptables DROP between the two halves of the network, then heal
  central    stop the baseline server (or the P2P bootstrap peer0) for a window

Example:
  python3 testbed/run.py --exp E2 --system p2p --k 3 --churn-on 30 --seed 1
"""
import argparse
import json
import os
import random
import shutil
import subprocess
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
IMAGE = "csc466-node:latest"
PREFIX, NET = "s0-", "csc466net-s0"  # set per slot in main()


def sh(*args, check=True):
    return subprocess.run(args, check=check, capture_output=True, text=True).stdout.strip()


def config_name(a):
    parts = [a.system]
    if a.system == "p2p":
        parts.append(f"k{a.k}")
    parts += [f"loss{a.loss:g}", f"T{a.loc_interval:g}"]
    if a.churn_on:
        parts.append(f"churn{a.churn_on:g}")
    if a.partition:
        parts.append(f"part{a.partition:g}")
    if a.central_fault:
        parts.append(f"central{a.central_fault:g}")
    return "_".join(parts)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--exp", required=True, help="experiment label, e.g. E1")
    p.add_argument("--system", choices=["p2p", "baseline"], required=True)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--k", type=int, default=3, help="store-and-forward replicas (p2p)")
    p.add_argument("--loss", type=float, default=0, help="packet loss percent")
    p.add_argument("--loc-interval", type=float, default=2, help="location update interval T (s)")
    p.add_argument("--msg-interval", type=float, default=2, help="mean gap between messages per node (s)")
    p.add_argument("--churn-on", type=float, default=0, help="mean online time (s); 0 = no churn")
    p.add_argument("--churn-off", type=float, default=15, help="mean offline time (s)")
    p.add_argument("--partition", type=float, default=0, help="partition length (s); 0 = none")
    p.add_argument("--central-fault", type=float, default=0, help="central node down time (s)")
    p.add_argument("--warmup", type=float, default=15)
    p.add_argument("--measure", type=float, default=45)
    p.add_argument("--drain", type=float, default=20)
    p.add_argument("--fault-at", type=float, default=5, help="fault start, seconds into the measure window")
    p.add_argument("--out", default=str(REPO / "results" / "raw"))
    p.add_argument("--slot", type=int, default=0, help="lets several runs share the host: own network + name prefix")
    a = p.parse_args()

    cfg = config_name(a)
    out = Path(a.out) / a.exp / cfg / f"seed{a.seed}"
    if out.exists():
        shutil.rmtree(out)
    (out / "logs").mkdir(parents=True)
    data_dir = Path("/tmp/csc466-data") / a.exp / cfg / f"seed{a.seed}"
    shutil.rmtree(data_dir, ignore_errors=True)
    data_dir.mkdir(parents=True)

    names = [f"peer{i}" for i in range(a.n)]
    global PREFIX, NET
    PREFIX, NET = f"s{a.slot}-", f"csc466net-s{a.slot}"
    role = "peer" if a.system == "p2p" else "client"
    # A partition must end before the deadline, with time to deliver after heal.
    fault_start = a.warmup + a.fault_at
    fault_len = a.partition or a.central_fault
    drain = max(a.drain, fault_start + fault_len - (a.warmup + a.measure) + 25) if fault_len else a.drain
    boot = 8  # seconds for containers to start before t=0
    run_start_ms = int((time.time() + boot) * 1000)
    total = a.warmup + a.measure + drain

    orch_log = open(out / "orchestrator.jsonl", "w")

    def ev(name, **kw):
        orch_log.write(json.dumps({"t": int(time.time() * 1000), "ev": name, **kw}) + "\n")
        orch_log.flush()

    cleanup(names)
    sh("docker", "network", "create", NET, check=False)

    common_env = {
        "N": a.n, "SEED": a.seed, "RUN_START": run_start_ms, "WARMUP_S": a.warmup,
        "MEASURE_S": a.measure, "MSG_INTERVAL_MS": int(a.msg_interval * 1000),
        "LOC_INTERVAL_MS": int(a.loc_interval * 1000), "K": a.k, "LOSS_PCT": a.loss,
        "LOG_DIR": "/logs", "DATA_DIR": "/data", "SERVER": "ws://server:8080",
    }

    def launch(name, role_, index):
        env = dict(common_env, NAME=name, INDEX=index, ROLE=role_)
        cmd = ["docker", "run", "-d", "--name", PREFIX + name, "--hostname", name, "--network", NET,
               "--network-alias", name,
               "--cap-add", "NET_ADMIN", "-v", f"{out / 'logs'}:/logs", "-v", f"{data_dir}:/data"]
        for k_, v in env.items():
            cmd += ["-e", f"{k_}={v}"]
        sh(*cmd, IMAGE)

    if a.system == "baseline":
        launch("server", "server", -1)
        time.sleep(1)
    for i, n in enumerate(names):
        launch(n, role, i)

    # ---- build the fault schedule: list of (time offset s, action, target) ----
    sched = []
    rnd = random.Random(a.seed * 7 + 1)  # same seed -> same churn in both systems
    if a.churn_on:
        t_end = a.warmup + a.measure
        for n in names:
            t = a.warmup + rnd.expovariate(1 / a.churn_on)
            while t < t_end:
                sched.append((t, "stop", n))
                off = max(3.0, rnd.expovariate(1 / a.churn_off))  # >= 3 s so stop completes first
                sched.append((min(t + off, t_end), "start", n))
                t += off + rnd.expovariate(1 / a.churn_on)
    if a.partition:
        sched.append((fault_start, "partition", None))
        sched.append((fault_start + a.partition, "heal", None))
    if a.central_fault:
        central = "server" if a.system == "baseline" else "peer0"
        sched.append((fault_start, "stop", central))
        sched.append((fault_start + a.central_fault, "start", central))
    sched.sort(key=lambda x: x[0])

    meta = dict(vars(a), config=cfg, run_start_ms=run_start_ms, drain_effective=drain,
                send_start_ms=run_start_ms + int(a.warmup * 1000),
                send_end_ms=run_start_ms + int((a.warmup + a.measure) * 1000),
                deadline_ms=run_start_ms + int(total * 1000), schedule=sched,
                loss_method="iptables statistic random drop on eth0 ingress (netem unavailable)",
                kernel=os.uname().release,
                image_id=sh("docker", "image", "inspect", "-f", "{{.Id}}", IMAGE, check=False))

    # CPU sample in the middle of the measure window (single-host contention check)
    def cpu_sample():
        time.sleep(max(0, run_start_ms / 1000 + a.warmup + a.measure / 2 - time.time()))
        out_ = sh("docker", "stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}} {{.MemUsage}}", check=False)
        meta["docker_stats_mid"] = out_.splitlines()  # all containers on the host
        meta["loadavg_mid"] = os.getloadavg()
    th = threading.Thread(target=cpu_sample)
    th.start()

    partition_rules = {}
    workers = []
    for t, action, target in sched:
        wait = run_start_ms / 1000 + t - time.time()
        if wait > 0:
            time.sleep(wait)
        ev(action, target=target, at_s=round(t, 2))
        if action == "stop":  # run in the background so the schedule stays on time
            workers.append(bg(sh, "docker", "stop", "-t", "2", PREFIX + target, check=False))
        elif action == "start":
            workers.append(bg(sh, "docker", "start", PREFIX + target, check=False))
        elif action == "partition":
            partition_rules = partition(names, a.system)
        elif action == "heal":
            apply_rules(partition_rules, "-D")
        ev(action + "_done", target=target)

    # Deadline: every node is online again during the drain period.
    for w in workers:
        w.join()
    time.sleep(max(0, run_start_ms / 1000 + a.warmup + a.measure - time.time()))
    for n in names + (["server"] if a.system == "baseline" else []):
        if sh("docker", "inspect", "-f", "{{.State.Running}}", PREFIX + n, check=False) != "true":
            sh("docker", "start", PREFIX + n, check=False)
            ev("start", target=n, reason="drain")
    time.sleep(max(0, run_start_ms / 1000 + total - time.time()))
    ev("deadline")
    th.join()
    cleanup(names)
    orch_log.close()
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    shutil.rmtree(data_dir, ignore_errors=True)
    print(f"done {out}")


def ip_of(name):
    return sh("docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", PREFIX + name)


def bg(fn, *args, **kw):
    th = threading.Thread(target=fn, args=args, kwargs=kw)
    th.start()
    return th


def partition(names, system):
    """Split nodes into halves A and B with iptables DROP rules in every container.
    Baseline: the server is on side A, so side B loses the server."""
    half = len(names) // 2
    a_side, b_side = names[:half], names[half:]
    if system == "baseline":
        a_side = a_side + ["server"]
    ips = {n: ip_of(n) for n in a_side + b_side}
    rules = {}  # container -> list of iptables rules
    for mine, other in ((a_side, b_side), (b_side, a_side)):
        for n in mine:
            rules[n] = []
            for o in other:
                rules[n].append(f"INPUT -s {ips[o]} -j DROP")
                rules[n].append(f"OUTPUT -d {ips[o]} -j DROP")
    apply_rules(rules, "-I")
    return rules


def apply_rules(rules, op):
    """op = -I to insert (partition) or -D to delete (heal); one docker exec per container, in parallel."""
    threads = [bg(sh, "docker", "exec", PREFIX + n, "sh", "-c", "; ".join(f"iptables {op} {r}" for r in rs), check=False)
               for n, rs in rules.items()]
    for th in threads:
        th.join()


def cleanup(names):
    sh("docker", "rm", "-f", *[PREFIX + n for n in names + ["server"]], check=False)


if __name__ == "__main__":
    main()
