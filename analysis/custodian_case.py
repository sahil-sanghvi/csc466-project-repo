#!/usr/bin/env python3
"""When do custodians (k > 0) matter? Analysis of E2 (churn).

The sender keeps every undelivered message in a persistent outbox and retries
every 2 s, so with k = 0 ("outbox only") a message still arrives as soon as
sender and recipient are online at the same time. Custodians can only help when
the SENDER is offline at the moment the RECIPIENT comes back.

1. Conditional analysis. Online intervals of every node are rebuilt from the
   testbed's docker stop / start events (orchestrator.jsonl). For each message
   that missed its first try because the recipient was offline:
     r = first time after sending that the recipient container was started again
         (delays below include its ~1 s boot time)
     case "sender away"    : the sender was offline at r
     case "sender present" : the sender was online at r
   and delay_after_return = delivered_at - r.
2. Paired-by-seed comparison. Runs with the same seed have the same workload and
   churn schedule, so R(k) - R(k=0) is computed per seed and averaged with a 95%
   t-interval over the 5 seeds.

Output: results/csv/custodian_case_messages.csv, custodian_case_summary.csv,
        paired_k.csv and results/plots/e2_custodian_case.png
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
RAW, CSV, OUT = REPO / "results" / "raw", REPO / "results" / "csv", REPO / "results" / "plots"
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}


def label(system, k):
    if system == "baseline":
        return "baseline"
    return "outbox only (k=0)" if k == 0 else f"P2P k={k}"


ORDER = ["outbox only (k=0)", "P2P k=1", "P2P k=3", "P2P k=8", "baseline"]
COLOR = {"outbox only (k=0)": "#00b894", "P2P k=1": "#f2a600", "P2P k=3": "#257de0",
         "P2P k=8": "#ee7fac", "baseline": "#f47230"}


def online_intervals(run_dir, names):
    """node -> list of [start, stop], from the orchestrator's docker stop/start events.
    The same schedule is used for both systems, so both get the same message subset.
    Every node is online from the beginning of the run until its first stop."""
    iv = {n: [[-np.inf, np.inf]] for n in names}
    with open(run_dir / "orchestrator.jsonl") as fh:
        for line in fh:
            e = json.loads(line)
            n = e.get("target")
            if n not in iv:
                continue
            if e["ev"] == "stop" and iv[n][-1][1] == np.inf:
                iv[n][-1][1] = e["t"]
            elif e["ev"] == "start" and iv[n][-1][1] != np.inf:
                iv[n].append([e["t"], np.inf])
    return iv


def online_at(iv, node, t):
    return any(a <= t < b for a, b in iv.get(node, []))


def next_start(iv, node, t):
    later = [a for a, _ in iv.get(node, []) if a > t]
    return min(later) if later else np.nan


def ci(x):
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    if len(x) < 2:
        return (x.mean() if len(x) else np.nan), np.nan
    return x.mean(), T95.get(len(x) - 1, 1.96) * x.std(ddof=1) / np.sqrt(len(x))


def main():
    msgs = pd.read_csv(CSV / "messages.csv")
    msgs = msgs[msgs.exp == "E2"]
    rows = []
    for (cfg, seed), g in msgs.groupby(["config", "seed"]):
        run_dir = RAW / "E2" / cfg / f"seed{seed}"
        iv = online_intervals(run_dir, [f"peer{i}" for i in range(10)])
        for m in g.itertuples():
            if m.first_try or online_at(iv, m.to, m.sent_at):
                continue  # only messages that waited because the recipient was offline
            r = next_start(iv, m.to, m.sent_at)
            rows.append(dict(config=cfg, seed=seed, system=m.system, k=m.k, churn_on=m.churn_on, id=m.id,
                             src=m.src, to=m.to, sent_at=m.sent_at, recipient_back_at=r,
                             case="sender away" if not online_at(iv, m.src, r) else "sender present",
                             delay_after_return_ms=m.delivered_at - r if not np.isnan(r) else np.nan))
    d = pd.DataFrame(rows)
    d["series"] = [label(s, k) for s, k in zip(d.system, d.k)]
    d.to_csv(CSV / "custodian_case_messages.csv", index=False)

    summ = (d.groupby(["churn_on", "series", "case"])
             .agg(n=("id", "size"),
                  delay_p50_s=("delay_after_return_ms", lambda x: x.median() / 1000),
                  delay_p90_s=("delay_after_return_ms", lambda x: x.quantile(0.9) / 1000),
                  within_10s=("delay_after_return_ms", lambda x: (x <= 10000).mean()))
             .reset_index())
    summ.to_csv(CSV / "custodian_case_summary.csv", index=False)

    # paired-by-seed differences in R vs outbox only (k=0)
    runs = pd.read_csv(CSV / "runs.csv")
    runs = runs[(runs.exp == "E2") & (runs.system == "p2p")]
    prow = []
    for churn in sorted(runs.churn_on.unique()):
        base = runs[(runs.churn_on == churn) & (runs.k == 0)].set_index("seed")
        for k in (1, 3, 8):
            other = runs[(runs.churn_on == churn) & (runs.k == k)].set_index("seed")
            for metric in ("R_within_10s", "R_before_drain", "R_within_2s"):
                diff = (other[metric] - base[metric]).dropna()
                m, h = ci(diff)
                prow.append(dict(churn_on=churn, k=k, metric=metric, seeds=len(diff),
                                 mean_diff_pp=100 * m, ci95_pp=100 * h,
                                 significant=bool(abs(m) > h) if not np.isnan(h) else False))
    paired = pd.DataFrame(prow)
    paired.to_csv(CSV / "paired_k.csv", index=False)

    # plot
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.4))
    sub = d[(d.churn_on == 30) & (d.case == "sender away")]
    for i, lab in enumerate(ORDER):
        y = sub[sub.series == lab].delay_after_return_ms.dropna() / 1000
        if y.empty:
            continue
        jitter = (np.random.default_rng(0).random(len(y)) - 0.5) * 0.3
        ax[0].scatter(i + jitter, y, s=14, color=COLOR[lab], alpha=0.8)
        ax[0].hlines(y.median(), i - 0.3, i + 0.3, color="#222222", linewidth=2)
        ax[0].annotate(f"n={len(y)}", (i, y.max()), textcoords="offset points", xytext=(0, 4),
                       ha="center", fontsize=7, color="#444444")
    ax[0].set_xticks(range(len(ORDER)))
    ax[0].set_xticklabels([o.replace(" (k=0)", "\n(k=0)") for o in ORDER], fontsize=7)
    ax[0].set_ylabel("delivery delay after the\nrecipient came back (s)")
    ax[0].set_title("sender offline when recipient returns\n(churn 30 s, all seeds, bar = median)")
    pr = paired[(paired.churn_on == 30) & (paired.metric == "R_within_10s")]
    ax[1].errorbar(pr.k, pr.mean_diff_pp, yerr=pr.ci95_pp, color=COLOR["P2P k=3"], marker="o", capsize=3,
                   linestyle="none")
    ax[1].axhline(0, color="#888888", linewidth=1)
    ax[1].set_xticks([1, 3, 8])
    ax[1].set_xlabel("replication factor k")
    ax[1].set_ylabel("R within 10 s minus outbox only\n(percentage points, paired by seed)")
    ax[1].set_title("all messages (churn 30 s)")
    for a in ax:
        a.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "e2_custodian_case.png", dpi=150)
    print(summ.to_string())
    print(paired.round(2).to_string())


if __name__ == "__main__":
    main()
