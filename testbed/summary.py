#!/usr/bin/env python3
"""Quick summary of one run: messages sent, delivered, and latency.

Usage: python3 testbed/summary.py results/raw/<exp>/<config>/seed<k>
Reads logs/*.jsonl (or .jsonl.gz) written by the peers or baseline clients.
"""
import gzip
import json
import statistics
import sys
from pathlib import Path


def lines(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt") as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    run = Path(sys.argv[1])
    sent, delivered = set(), {}
    loc_pub = loc_recv = 0
    for log in sorted((run / "logs").glob("*.jsonl*")):
        for e in lines(log):
            ev = e.get("ev") or e.get("event") or e.get("type")
            if ev == "send":
                sent.add(e["id"])
            elif ev == "deliver" and e["id"] not in delivered:
                delivered[e["id"]] = e.get("latency_ms")
            elif ev in ("loc_pub", "loc_publish"):
                loc_pub += 1
            elif ev in ("loc_recv", "loc_receive"):
                loc_recv += 1
    if not sent:
        sys.exit(f"no 'send' events found under {run / 'logs'}")
    lat = sorted(v for k, v in delivered.items() if k in sent and v is not None)
    print(f"run:        {run}")
    print(f"sent:       {len(sent)}")
    print(f"delivered:  {len(lat)} ({100 * len(lat) / len(sent):.1f}%)")
    if lat:
        p95 = lat[min(len(lat) - 1, int(0.95 * len(lat)))]
        print(f"latency ms: median {statistics.median(lat):.1f}, p95 {p95:.1f}, max {lat[-1]:.1f}")
    if loc_pub:
        print(f"location:   {loc_pub} published, {loc_recv} received")


if __name__ == "__main__":
    main()
