#!/usr/bin/env python3
"""Generate every headline number from the CSVs, so prose cannot go stale.

Reads results/csv/summary_*.csv, paired_k.csv, custodian_case_summary.csv,
runs.csv and superseded_preheartbeat_baseline_runs.csv. Writes
  results/csv/headline.json      key -> formatted string (used by the website)
  results/README.md              the block between the HEADLINE markers
Run after parse.py, plots.py and custodian_case.py.
"""
import json
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
CSV = REPO / "results" / "csv"
K0 = "outbox only (k=0)"
H = {}


def S(name):
    return pd.read_csv(CSV / f"summary_{name}.csv")


def get(df, series, xcol, x, col):
    row = df[(df.series == series) & (df[xcol] == x)]
    assert len(row) == 1, (series, xcol, x, col)
    return row.iloc[0][f"{col}_mean"], row.iloc[0][f"{col}_ci95"]


def put(key, m, h=None, fmt="{:.1f}", scale=1.0, unit=""):
    s = fmt.format(m * scale)
    if h is not None and h == h and h != 0:
        s += " ± " + fmt.format(h * scale)
    H[key] = s + unit
    return H[key]


def main():
    # E1
    e1 = S("e1_loss")
    for sys_ in ("P2P k=3", "baseline"):
        tag = "p2p" if sys_ != "baseline" else "bl"
        for loss in (0, 20):
            put(f"e1_{tag}_ft50_{loss}", *get(e1, sys_, "loss", loss, "lat_first_try_p50"), unit=" ms")
            put(f"e1_{tag}_p95_{loss}", *get(e1, sys_, "loss", loss, "lat_all_p95"), fmt="{:.0f}", unit=" ms")
            put(f"e1_{tag}_R2_{loss}", *get(e1, sys_, "loss", loss, "R_within_2s"), scale=100, unit="%")
    H["e1_minR"] = f"{100 * e1.delivery_ratio_mean.min():.1f}%"

    # E4 / E6 cost
    e4 = S("e4_location")
    for sys_, tag in (("P2P k=3", "p2p"), ("baseline", "bl")):
        for T in (1, 2, 5, 10):
            put(f"e4_{tag}_aoi_{T}", *get(e4, sys_, "loc_interval", T, "aoi_mean_ms"), fmt="{:.2f}", scale=1e-3, unit=" s")
            put(f"e4_{tag}_sys_{T}", *get(e4, sys_, "loc_interval", T, "tx_Bps_system_per_node"), scale=1e-3,
                fmt="{:.1f}" if tag == "p2p" else "{:.2f}", unit=" kB/s")
            put(f"e4_{tag}_cpu_{T}", *get(e4, sys_, "loc_interval", T, "cpu_pct_run_sum"), fmt="{:.0f}", unit="%")
        put(f"e4_{tag}_stale95_max", e4[e4.series == sys_].staleness_p95_mean.max(), fmt="{:.0f}", unit=" ms")
    for T in (1, 2, 10):
        put(f"e4_bl_client_{T}", *get(e4, "baseline", "loc_interval", T, "tx_Bps_per_client"), fmt="{:.2f}", scale=1e-3, unit=" kB/s")
        put(f"e4_bl_server_{T}", *get(e4, "baseline", "loc_interval", T, "tx_Bps_server"), scale=1e-3, unit=" kB/s")
    p2 = get(e4, "P2P k=3", "loc_interval", 2, "tx_Bps_system_per_node")[0]
    b2 = get(e4, "baseline", "loc_interval", 2, "tx_Bps_system_per_node")[0]
    H["cost_ratio_T2"] = f"{p2 / b2:.1f}x"
    e6 = S("e6_cost")
    for sys_, tag in (("P2P k=3", "p2p"), ("baseline", "bl")):
        put(f"e6_{tag}_off", *get(e6, sys_, "location", "off", "tx_Bps_system_per_node"), scale=1e-3, fmt="{:.2f}", unit=" kB/s")
    p_off = get(e6, "P2P k=3", "location", "off", "tx_Bps_system_per_node")[0]
    H["e6_p2p_loc_share_T2"] = f"{100 * (p2 - p_off) / p2:.0f}%"
    H["e6_p2p_loc_bytes_T2"] = f"{(p2 - p_off) / 1000:.1f} kB/s"

    # E2
    e2 = S("e2_churn")
    for lab, tag in ((K0, "k0"), ("P2P k=1", "k1"), ("P2P k=3", "k3"), ("P2P k=8", "k8"), ("baseline", "bl")):
        put(f"e2_{tag}_R10_30", *get(e2, lab, "churn_x", 2, "R_within_10s"), scale=100, unit="%")
        put(f"e2_{tag}_sys_30", *get(e2, lab, "churn_x", 2, "tx_Bps_system_per_node"), scale=1e-3, unit=" kB/s")
        if lab != "baseline":
            put(f"e2_{tag}_storage_30", get(e2, lab, "churn_x", 2, "storage_overhead")[0], fmt="{:.2f}")
            put(f"e2_{tag}_dup_30", get(e2, lab, "churn_x", 2, "dup_per_msg")[0], fmt="{:.2f}")
    cc = pd.read_csv(CSV / "custodian_case_summary.csv")
    for lab, tag in ((K0, "k0"), ("P2P k=1", "k1"), ("P2P k=3", "k3"), ("P2P k=8", "k8"), ("baseline", "bl")):
        for churn in (30, 120):
            row = cc[(cc.series == lab) & (cc.churn_on == churn) & (cc.case == "sender away")]
            if len(row):
                r = row.iloc[0]
                H[f"cc_{tag}_{churn}_n"] = f"{int(r.n)}"
                H[f"cc_{tag}_{churn}_p50"] = f"{r.delay_p50_s:.2f} s"
                H[f"cc_{tag}_{churn}_w10"] = f"{100 * r.within_10s:.0f}%"
            row = cc[(cc.series == lab) & (cc.churn_on == churn) & (cc.case == "sender present")]
            if len(row):
                H[f"cc_{tag}_{churn}_present_n"] = f"{int(row.iloc[0].n)}"
                H[f"cc_{tag}_{churn}_present_p50"] = f"{row.iloc[0].delay_p50_s:.2f} s"
    away = cc[(cc.churn_on == 30) & (cc.series != "baseline")]
    tot = away.groupby("case").n.sum()
    H["cc_30_away_share"] = f"{100 * tot.get('sender away', 0) / tot.sum():.0f}%"
    pk = pd.read_csv(CSV / "paired_k.csv")
    for churn in (30, 120):
        for k in (1, 3, 8):
            for metric, suffix in (("R_within_10s", ""), ("R_before_drain", "_drain")):
                r = pk[(pk.churn_on == churn) & (pk.k == k) & (pk.metric == metric)].iloc[0]
                H[f"pk_{churn}_k{k}{suffix}"] = (f"{r.mean_diff_pp:+.1f} ± {r.ci95_pp:.1f} pp"
                                                 + (" (significant)" if r.significant else " (not significant)"))

    # E3
    e3 = S("e3_partition")
    for sys_, tag in (("P2P k=3", "p2p"), ("baseline", "bl")):
        for d in (30, 60):
            put(f"e3_{tag}_R10_{d}", *get(e3, sys_, "partition", d, "R_within_10s"), scale=100, unit="%")
            put(f"e3_{tag}_loc_{d}", *get(e3, sys_, "partition", d, "loc_delivery_ratio"), scale=100, unit="%")
            put(f"e3_{tag}_max_{d}", *get(e3, sys_, "partition", d, "heal_ttd_max_s"), unit=" s")
            put(f"e3_{tag}_fracq_{d}", get(e3, sys_, "partition", d, "frac_queued_delivered")[0], scale=100, fmt="{:.0f}", unit="%")
    sup = pd.read_csv(CSV / "superseded_preheartbeat_baseline_runs.csv")
    r = sup[sup.config == "baseline_loss0_T2_part60"].iloc[0]
    H["e3_preheartbeat_undelivered"] = f"{100 * (1 - r.delivery_ratio):.0f}%"

    # E5
    e5 = S("e5_central")
    for sys_, tag in (("P2P k=3", "p2p"), ("baseline", "bl")):
        put(f"e5_{tag}_R2", *get(e5, sys_, "x", 0, "R_within_2s_in_fault"), scale=100, unit="%")
        put(f"e5_{tag}_R2surv", *get(e5, sys_, "x", 0, "R_within_2s_surviving"), scale=100, unit="%")
        v = get(e5, sys_, "x", 0, "lat_p50_in_fault")[0]
        H[f"e5_{tag}_p50"] = f"{v:.0f} ms" if v < 1000 else f"{v / 1000:.1f} s"
        put(f"e5_{tag}_loc", get(e5, sys_, "x", 0, "loc_delivery_ratio")[0], scale=100, unit="%")
    runs = pd.read_csv(CSV / "runs.csv")
    p5 = runs[(runs.exp == "E5") & (runs.system == "p2p")]
    H["e5_p2p_late_total"] = str(int(p5.n_late_in_fault.sum()))
    H["e5_p2p_late_peer0"] = str(int(p5.n_late_involving_peer0.sum()))

    # host load
    H["load1_range"] = f"{runs.host_load1.min():.1f} to {runs.host_load1.max():.1f}"
    H["cpu_p2p_mean"] = f"{runs[runs.system == 'p2p'].cpu_pct_run_sum.mean():.0f}%"
    H["cpu_bl_mean"] = f"{runs[runs.system == 'baseline'].cpu_pct_run_sum.mean():.0f}%"
    H["n_runs"] = str(len(runs))
    H["n_msgs"] = f"{int(runs.n_sent.sum()):,}"

    (CSV / "headline.json").write_text(json.dumps(H, indent=1))
    write_readme()
    print(f"{len(H)} headline values")


def write_readme():
    h = H
    text = f"""<!-- HEADLINE:START (generated by analysis/headline.py; do not edit by hand) -->
## Headline numbers

Mean ± 95% t-interval over 5 runs unless stated. Generated from `results/csv/` by
`analysis/headline.py`; the same values are in `csv/headline.json` for the website.

1. **Loss (E1)** [summary_e1_loss.csv]. Every message was delivered by the deadline in both
   systems at every loss level (lowest mean R: {h['e1_minR']}). TCP retransmission turns loss into
   latency: median first-try latency went from {h['e1_p2p_ft50_0']} (P2P) and {h['e1_bl_ft50_0']}
   (baseline) at 0% loss to {h['e1_p2p_ft50_20']} and {h['e1_bl_ft50_20']} at 20% loss; the 95th
   percentile of all messages from {h['e1_p2p_p95_0']} and {h['e1_bl_p95_0']} to {h['e1_p2p_p95_20']}
   and {h['e1_bl_p95_20']}. Host load (1-min average {h['load1_range']} on 2 vCPUs) makes
   few-millisecond differences between the systems unreliable.
2. **Cost (E4, E6)** [summary_e4_location.csv, summary_e6_cost.csv]. At T = 2 s with no faults,
   bytes sent per node (baseline includes the server's share) were {h['e4_p2p_sys_2']} for P2P and
   {h['e4_bl_sys_2']} for the baseline, a ratio of {h['cost_ratio_T2']}. The baseline server alone sent
   {h['e4_bl_server_2']} while each client sent {h['e4_bl_client_2']}. With location sharing off (E6),
   P2P still sent {h['e6_p2p_off']} and the baseline {h['e6_bl_off']}; location traffic was therefore
   {h['e6_p2p_loc_share_T2']} of P2P bytes at T = 2 s (measured). Caveats: this ratio holds for N = 10
   on a LAN; location fan-out costs about N^2 messages per interval in both designs, but the
   baseline puts all of it on one server, while in P2P each peer forwards about N x D of it (D =
   mesh degree), so the ratio will change with N; GossipSub ran with default, untuned parameters
   (mesh degree D = 6 is close to flooding at N = 10); the figures include TCP ACKs and libp2p
   identify and Yamux traffic. Container CPU (one mid-run sample, summed over a run's containers)
   averaged {h['cpu_p2p_mean']} for P2P runs vs {h['cpu_bl_mean']} for baseline runs.
3. **Freshness (E4)** [summary_e4_location.csv]. Mean Age of Information is about T/2 in both
   systems: P2P {h['e4_p2p_aoi_1']}, {h['e4_p2p_aoi_2']}, {h['e4_p2p_aoi_5']}, {h['e4_p2p_aoi_10']}
   and baseline {h['e4_bl_aoi_1']}, {h['e4_bl_aoi_2']}, {h['e4_bl_aoi_5']}, {h['e4_bl_aoi_10']} for
   T = 1, 2, 5, 10 s. On a LAN the interval, not the transport, decides freshness (p95 staleness at
   most {h['e4_p2p_stale95_max']} P2P, {h['e4_bl_stale95_max']} baseline).
4. **Churn and k (E2)** [summary_e2_churn.csv, paired_k.csv, custodian_case_summary.csv]. "Outbox
   only (k=0)" is already store-and-forward: the sender's persistent outbox retries every 2 s, so a
   message arrives whenever sender and recipient are online together. Over all messages at mean
   online time 30 s, delivery within 10 s was {h['e2_k0_R10_30']} (outbox only), {h['e2_k1_R10_30']}
   (k=1), {h['e2_k3_R10_30']} (k=3), {h['e2_k8_R10_30']} (k=8) and {h['e2_bl_R10_30']} (baseline).
   Paired by seed against outbox only (same workload and churn per seed), within 10 s:
   k=1 {h['pk_30_k1']}, k=3 {h['pk_30_k3']}, k=8 {h['pk_30_k8']}; delivered before the drain:
   k=1 {h['pk_30_k1_drain']}, k=3 {h['pk_30_k3_drain']}, k=8 {h['pk_30_k8_drain']}.
   Custodians can only matter when the sender is offline at the moment the recipient returns.
   In this churn model that was rare ({h['cc_30_away_share']} of P2P messages that waited for an
   offline recipient at churn 30 s; n = {h['cc_k0_30_n']}, {h['cc_k1_30_n']}, {h['cc_k3_30_n']},
   {h['cc_k8_30_n']} for k = 0, 1, 3, 8, pooled over 5 seeds; none at churn 120 s). Online
   intervals come from the testbed's docker stop/start events, so delays include about 1 s of
   container boot. For those messages the median delay
   after the recipient returned was {h['cc_k0_30_p50']} (outbox only), {h['cc_k1_30_p50']} (k=1),
   {h['cc_k3_30_p50']} (k=3), {h['cc_k8_30_p50']} (k=8) and {h['cc_bl_30_p50']} (baseline server queue);
   within 10 s: {h['cc_k0_30_w10']}, {h['cc_k1_30_w10']}, {h['cc_k3_30_w10']}, {h['cc_k8_30_w10']},
   {h['cc_bl_30_w10']}. So custodians help exactly in that case, and it is too rare here to move the
   overall ratio. The cost is paid on every stored message: custodian bytes / payload
   {h['e2_k1_storage_30']}, {h['e2_k3_storage_30']}, {h['e2_k8_storage_30']} and duplicate deliveries per
   message {h['e2_k1_dup_30']}, {h['e2_k3_dup_30']}, {h['e2_k8_dup_30']} for k = 1, 3, 8. With its server
   always up, the baseline matched P2P delivery while sending {h['e2_bl_sys_30']} per node against
   {h['e2_k0_sys_30']} to {h['e2_k8_sys_30']} for P2P.
5. **Partition (E3)** [summary_e3_partition.csv]. Over the whole run (not only the partition),
   {h['e3_p2p_R10_60']} (P2P) vs {h['e3_bl_R10_60']} (baseline) of messages arrived within 10 s with a
   60 s partition, and {h['e3_p2p_loc_60']} vs {h['e3_bl_loc_60']} of location updates arrived,
   because P2P peers keep working inside their half while baseline clients on the far side lose
   the server. After the heal both delivered every queued message ({h['e3_p2p_fracq_60']},
   {h['e3_bl_fracq_60']}); the last arrived {h['e3_p2p_max_60']} (P2P) and {h['e3_bl_max_60']}
   (baseline) after the heal. The P2P figure is bounded by its 5 s redial interval, a parameter,
   not an inherent property. Without a liveness heartbeat the baseline left
   {h['e3_preheartbeat_undelivered']} of messages undelivered 25 s after a 60 s partition healed
   (one run, seed 1, superseded; see below): a client-server design needs explicit liveness
   detection to recover from silent partitions.
6. **One node down for 30 s (E5)** [summary_e5_central.csv, runs.csv]. These faults are not
   equivalent. Stopping the baseline server stops everyone: {h['e5_bl_R2']} of messages sent during
   the fault arrived within 2 s (median {h['e5_bl_p50']}), and {h['e5_bl_loc']} of location updates
   arrived over the window. P2P has no component with the server's role: with a static contact
   list, the bootstrap peer0 is an ordinary peer after startup. Stopping it delayed only traffic to
   peer0: {h['e5_p2p_late_peer0']} of the {h['e5_p2p_late_total']} P2P messages that missed 2 s during
   the fault involved peer0, and {h['e5_p2p_R2surv']} of messages between the surviving peers arrived
   within 2 s ({h['e5_p2p_R2']} including those to peer0). E5 shows the absence of a single point of
   failure by design, not a better protocol.

**Answer to the research question, from these runs:** P2P keeps delivering when a central point
fails or the network splits, which is where the client-server baseline loses most. In the normal
case and under client churn it delivers the same share of messages as the baseline while sending
about {h['cost_ratio_T2']} more bytes at N = 10. A persistent sender outbox does most of the
store-and-forward work; custodian replicas (k > 0) cut the delay only when the sender is away at
the moment the recipient returns, which was rare in this churn model, and they cost storage and
duplicates on every stored message.
<!-- HEADLINE:END -->"""
    p = REPO / "results" / "README.md"
    s = p.read_text()
    a, b = "<!-- HEADLINE:START", "<!-- HEADLINE:END -->"
    if a in s:
        s = s[:s.index(a)] + text + s[s.index(b) + len(b):]
    else:
        s += "\n" + text + "\n"
    p.write_text(s)


if __name__ == "__main__":
    main()
