#!/usr/bin/env python3
"""Make the result plots from results/csv/{runs,messages}.csv.

Every point is the mean over seeds; error bars are 95% Student-t intervals
across runs (the run is the unit of replication). Output: results/plots/*.png
and results/csv/summary_*.csv with the exact numbers behind each plot.
"""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
CSV = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "results" / "csv"
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else REPO / "results" / "plots"

# 95% two-sided t quantiles by degrees of freedom
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}

# Fixed colour per entity (validated categorical palette, never re-cycled).
K0 = "outbox only (k=0)"  # P2P with no custodians: the sender's own outbox still retries
COLOR = {"P2P k=3": "#257de0", "baseline": "#f47230", K0: "#00b894",
         "P2P k=1": "#f2a600", "P2P k=8": "#ee7fac"}
MARK = {"P2P k=3": "o", "baseline": "s", K0: "^", "P2P k=1": "v", "P2P k=8": "D"}

plt.rcParams.update({
    "font.family": "monospace", "font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.6, "axes.edgecolor": "#888888",
    "axes.titlesize": 10, "axes.titleweight": "bold", "legend.frameon": False, "figure.dpi": 150,
    "lines.linewidth": 2, "lines.markersize": 6,
})


SUMMARIES = {}  # name -> list of records, dumped to summary.json for the website


def ci(series):
    x = series.dropna().to_numpy(dtype=float)
    n = len(x)
    if n == 0:
        return np.nan, np.nan, 0
    if n == 1:
        return x[0], 0.0, 1
    return x.mean(), T95.get(n - 1, 1.96) * x.std(ddof=1) / np.sqrt(n), n


def label(row):
    if row.system == "baseline":
        return "baseline"
    return K0 if int(row.k) == 0 else f"P2P k={int(row.k)}"


def summarize(df, xcol, ycols, name):
    """Mean and CI half-width per (series, x); also written to CSV."""
    rows = []
    for (lab, x), g in df.groupby(["series", xcol]):
        r = {"series": lab, xcol: x}
        for y in ycols:
            m, h, n = ci(g[y])
            r[f"{y}_mean"], r[f"{y}_ci95"], r["runs"] = m, h, n
        rows.append(r)
    s = pd.DataFrame(rows, columns=["series", xcol]) if not rows else pd.DataFrame(rows)
    s = s.sort_values(["series", xcol])
    s.to_csv(CSV / f"summary_{name}.csv", index=False)
    SUMMARIES[name] = json.loads(s.round(4).to_json(orient="records"))
    return s


def line_panel(ax, s, xcol, y, ylabel, xlabel, series_order, xticks=None, xticklabels=None, dodge=0.0):
    """dodge shifts series sideways a little so overlapping points stay visible."""
    present = [lab for lab in series_order if (s.series == lab).any()]
    for i, lab in enumerate(present):
        g = s[s.series == lab]
        off = (i - (len(present) - 1) / 2) * dodge
        ax.errorbar(g[xcol] + off, g[f"{y}_mean"], yerr=g[f"{y}_ci95"], label=lab, color=COLOR[lab],
                    marker=MARK[lab], capsize=3, elinewidth=1)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    if xticks is not None:
        ax.set_xticks(xticks)
        ax.set_xticklabels(xticklabels or xticks)


def base_filter(r, **kw):
    q = (r.partition == 0) & (r.central_fault == 0)
    for k, v in kw.items():
        q &= r[k] == v
    return r[q]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    r = pd.read_csv(CSV / "runs.csv")
    r["series"] = r.apply(label, axis=1)
    msgs = pd.read_csv(CSV / "messages.csv")
    msgs["series"] = np.where(msgs.system == "baseline", "baseline", "P2P k=" + msgs.k.astype(int).astype(str))
    msgs.loc[msgs.series == "P2P k=0", "series"] = K0
    two = ["P2P k=3", "baseline"]

    # ---- E1: packet loss ----
    e1 = base_filter(r, churn_on=0, loc_interval=2)
    e1 = e1[(e1.series.isin(two))]
    s = summarize(e1, "loss", ["delivery_ratio", "R_within_2s", "lat_first_try_p50", "lat_all_p95",
                               "loc_delivery_ratio", "tx_Bps_system_per_node"], "e1_loss")
    fig, ax = plt.subplots(1, 3, figsize=(11, 3.3))
    line_panel(ax[0], s, "loss", "delivery_ratio", "delivery ratio R (by deadline)", "packet loss (%)", two, [0, 5, 10, 20], dodge=0.4)
    line_panel(ax[1], s, "loss", "lat_first_try_p50", "median first-try latency (ms)", "packet loss (%)", two, [0, 5, 10, 20], dodge=0.4)
    line_panel(ax[2], s, "loss", "lat_all_p95", "95th percentile latency,\nall messages (ms)", "packet loss (%)", two, [0, 5, 10, 20], dodge=0.4)
    ax[0].set_ylim(0, 1.05)
    ax[0].legend(loc="lower left")
    fig.suptitle("E1: delivery vs packet loss (TCP retransmits, so loss shows up as latency)", fontsize=10)
    fig.tight_layout()
    fig.savefig(OUT / "e1_loss.png")
    plt.close(fig)

    # ---- latency CDF (messages pooled over seeds) ----
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.3), sharey=True)
    for a, (title, sel) in zip(ax, [
        ("no faults (E1, loss 0%)", (msgs.exp == "E1") & (msgs.loss == 0)),
        ("churn, mean online 30 s (E2)", (msgs.exp == "E2") & (msgs.churn_on == 30)),
    ]):
        order = ["P2P k=3", "baseline"] if "no faults" in title else [K0, "P2P k=1", "P2P k=3", "P2P k=8", "baseline"]
        for lab in order:
            lat = msgs[sel & (msgs.series == lab)].latency_ms.dropna().sort_values()
            n_all = (sel & (msgs.series == lab)).sum()
            if n_all == 0:
                continue
            y = np.arange(1, len(lat) + 1) / n_all  # undelivered messages keep the CDF below 1
            a.step(np.maximum(lat, 1), y, where="post", color=COLOR[lab], label=lab)
        a.set_xscale("log")
        a.set_xlabel("end-to-end latency (ms, log)")
        a.set_title(title)
    ax[0].set_ylabel("fraction of sent messages delivered")
    ax[1].legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(OUT / "latency_cdf.png")
    plt.close(fig)

    # ---- E2: churn and replication factor k ----
    e2 = base_filter(r, loss=0, loc_interval=2)
    e2 = e2.assign(churn_x=e2.churn_on.map({0: 0, 120: 1, 30: 2}))
    s = summarize(e2, "churn_x", ["delivery_ratio", "R_within_2s", "R_within_10s", "R_before_drain", "lat_delayed_p50",
                                   "storage_overhead", "dup_per_msg", "tx_Bps_system_per_node"], "e2_churn")
    order = [K0, "P2P k=1", "P2P k=3", "P2P k=8", "baseline"]
    fig, ax = plt.subplots(2, 2, figsize=(10, 6.4))
    ax = ax.ravel()
    ticks, tl, xl = [0, 1, 2], ["none", "120 s", "30 s"], "churn (mean online time)"
    s2 = s.copy()
    s2["tx_Bps_system_per_node_mean"] /= 1000
    s2["tx_Bps_system_per_node_ci95"] /= 1000
    line_panel(ax[0], s2, "churn_x", "R_within_10s", "fraction delivered within 10 s", xl, order, ticks, tl, dodge=0.06)
    line_panel(ax[1], s2, "churn_x", "R_before_drain", "fraction delivered before\nnodes are restored (drain)", xl, order, ticks, tl, dodge=0.06)
    line_panel(ax[2], s2, "churn_x", "lat_delayed_p50", "median latency of messages\nnot delivered on first try (ms)", xl, order, ticks, tl, dodge=0.06)
    line_panel(ax[3], s2, "churn_x", "tx_Bps_system_per_node", "bytes sent per node (kB/s)", xl, order, ticks, tl, dodge=0.06)
    ax[0].set_ylim(0, 1.05)
    ax[1].set_ylim(0, 1.05)
    ax[0].legend(loc="lower left", fontsize=8)
    fig.suptitle("E2: delivery under churn (exponential on/off, mean offline 15 s)", fontsize=10)
    fig.tight_layout()
    fig.savefig(OUT / "e2_churn.png")
    plt.close(fig)

    # k vs delivery and storage overhead at churn 30 s
    e2k = e2[(e2.churn_on == 30) & (e2.system == "p2p")]
    s = summarize(e2k, "k", ["R_within_10s", "R_within_2s", "storage_overhead", "dup_per_msg"], "e2_k")
    fig, ax = plt.subplots(1, 2, figsize=(9, 3.3))
    ax[0].errorbar(s.k, s.R_within_10s_mean, yerr=s.R_within_10s_ci95, color=COLOR["P2P k=3"], marker="o", capsize=3, label="within 10 s")
    ax[0].errorbar(s.k, s.R_within_2s_mean, yerr=s.R_within_2s_ci95, color=COLOR[K0], marker="^", capsize=3, label="within 2 s")
    ax[0].set_xlabel("replication factor k (custodian copies; k=0 = outbox only)")
    ax[0].set_ylabel("fraction delivered")
    ax[0].set_ylim(0, 1.05)
    ax[0].legend(loc="lower right")
    ax[0].set_xticks([0, 1, 3, 8])
    ax[1].errorbar(s.k, s.storage_overhead_mean, yerr=s.storage_overhead_ci95, color=COLOR["P2P k=3"], marker="o", capsize=3, label="custodian bytes / payload bytes")
    ax[1].errorbar(s.k, s.dup_per_msg_mean, yerr=s.dup_per_msg_ci95, color=COLOR["P2P k=1"], marker="v", capsize=3, label="duplicate deliveries per message")
    ax[1].set_xlabel("replication factor k")
    ax[1].set_ylabel("overhead (ratio)")
    ax[1].set_xticks([0, 1, 3, 8])
    ax[1].legend(loc="upper left")
    fig.suptitle("E2: replication factor k vs delivery and cost (churn: mean online 30 s)", fontsize=10)
    fig.tight_layout()
    fig.savefig(OUT / "e2_k_tradeoff.png")
    plt.close(fig)

    # ---- E4: location update interval: freshness vs bandwidth (two panels, no dual axis) ----
    e4 = base_filter(r, loss=0, churn_on=0)
    e4 = e4[e4.series.isin(two) & (e4.loc_interval < 1000)]  # T=100000 s means location off (E6)
    s = summarize(e4, "loc_interval", ["aoi_mean_ms", "aoi_p95_ms", "staleness_p50", "staleness_p95",
                                        "tx_Bps_per_client", "tx_Bps_server", "tx_Bps_system_per_node", "loc_delivery_ratio",
                                        "cpu_pct_run_sum"], "e4_location")
    fig, ax = plt.subplots(1, 3, figsize=(11, 3.3))
    s2 = s.copy()
    for c in ("aoi_mean_ms", "aoi_p95_ms"):
        s2[c + "_mean"] /= 1000
        s2[c + "_ci95"] /= 1000
    for c in ("tx_Bps_system_per_node",):
        s2[c + "_mean"] /= 1000
        s2[c + "_ci95"] /= 1000
    line_panel(ax[0], s2, "loc_interval", "aoi_mean_ms", "mean Age of Information (s)", "update interval T (s)", two, [1, 2, 5, 10])
    line_panel(ax[1], s2, "loc_interval", "tx_Bps_system_per_node", "bytes sent per node (kB/s)", "update interval T (s)", two, [1, 2, 5, 10])
    for lab in two:
        g = s2[s2.series == lab]
        ax[2].errorbar(g.tx_Bps_system_per_node_mean, g.aoi_mean_ms_mean, xerr=g.tx_Bps_system_per_node_ci95,
                       yerr=g.aoi_mean_ms_ci95, color=COLOR[lab], marker=MARK[lab], capsize=3, label=lab)
        for _, row in g.iterrows():
            ax[2].annotate(f"T={row.loc_interval:g}s", (row.tx_Bps_system_per_node_mean, row.aoi_mean_ms_mean),
                           textcoords="offset points", xytext=(4, 4), fontsize=7, color="#444444")
    ax[2].set_xscale("log")
    ax[2].set_xlabel("bytes sent per node (kB/s, log)")
    ax[2].set_ylabel("mean Age of Information (s)")
    ax[0].legend(loc="upper left")
    fig.suptitle("E4: location freshness vs cost (baseline cost includes the server's share)", fontsize=10)
    fig.tight_layout()
    fig.savefig(OUT / "e4_aoi_bandwidth.png")
    plt.close(fig)

    # ---- E6: cost with location sharing off vs on (T = 2 s), no faults ----
    e6 = base_filter(r, loss=0, churn_on=0)
    e6 = e6[e6.series.isin(two) & e6.loc_interval.isin([2, 100000])]
    e6 = e6.assign(location=np.where(e6.loc_interval == 2, "on (T=2 s)", "off"))
    summarize(e6, "location", ["tx_Bps_per_client", "tx_Bps_server", "tx_Bps_system_per_node", "cpu_pct_run_sum"], "e6_cost")

    # ---- E3: partition then heal ----
    e3 = r[(r.partition > 0) & r.series.isin(two)]
    if not e3.empty:
        s = summarize(e3, "partition", ["heal_ttd_p50_s", "heal_ttd_max_s", "n_queued_at_heal", "frac_queued_delivered",
                                         "R_within_10s", "delivery_ratio", "loc_delivery_ratio"], "e3_partition")
        fig, ax = plt.subplots(1, 3, figsize=(11, 3.3))
        line_panel(ax[0], s, "partition", "heal_ttd_max_s", "time after heal until the last\nqueued message arrived (s)", "partition length (s)", two, [30, 60], dodge=1.0)
        line_panel(ax[1], s, "partition", "n_queued_at_heal", "messages sent during the partition\nand still undelivered at heal", "partition length (s)", two, [30, 60], dodge=1.0)
        line_panel(ax[2], s, "partition", "loc_delivery_ratio", "location updates received\n/ expected (whole window)", "partition length (s)", two, [30, 60], dodge=1.0)
        ax[2].set_ylim(0, 1.05)
        ax[0].legend(loc="upper left")
        fig.suptitle("E3: two-way partition (iptables DROP), then heal; baseline server is on side A", fontsize=10)
        fig.tight_layout()
        fig.savefig(OUT / "e3_partition.png")
        plt.close(fig)

    # ---- E5: central node down for 30 s ----
    e5 = r[(r.central_fault > 0) & r.series.isin(two)]
    if not e5.empty:
        s = summarize(e5.assign(x=0), "x", ["R_within_2s_in_fault", "R_within_2s_surviving", "lat_p50_in_fault",
                                             "lat_max_in_fault", "n_late_in_fault", "n_late_involving_peer0",
                                             "delivery_ratio", "loc_delivery_ratio"], "e5_central")
        fig, ax = plt.subplots(1, 3, figsize=(10, 3.3))
        for a, (y, yl) in zip(ax, [("R_within_2s_surviving", "fraction delivered within 2 s, sent\nduring fault between surviving nodes"),
                                   ("lat_p50_in_fault", "median latency of messages\nsent during fault (ms)"),
                                   ("loc_delivery_ratio", "location updates received\n/ expected (whole window)")]):
            for i, lab in enumerate(two):
                g = s[s.series == lab]
                a.bar(i, g[f"{y}_mean"], yerr=g[f"{y}_ci95"], color=COLOR[lab], width=0.6, capsize=4,
                      edgecolor="white", linewidth=2)
            a.set_xticks([0, 1])
            a.set_xticklabels(["P2P (peer0 down;\nno server role)", "baseline\n(server down)"])
            a.set_ylabel(yl)
        fig.suptitle("E5: one node down for 30 s (baseline: the server; P2P: bootstrap peer0, an ordinary peer after startup)", fontsize=9)
        fig.tight_layout()
        fig.savefig(OUT / "e5_central_fault.png")
        plt.close(fig)

    (CSV / "summary.json").write_text(json.dumps(SUMMARIES, indent=1))
    print("plots ->", OUT)


if __name__ == "__main__":
    main()
