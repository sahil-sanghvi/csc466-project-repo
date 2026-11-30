#!/usr/bin/env python3
"""Parse raw JSON-lines logs into CSVs.

Input : results/raw/<exp>/<config>/seed<k>/{meta.json, orchestrator.jsonl, logs/*.jsonl}
Output: results/csv/runs.csv      one row per run (all per-run metrics)
        results/csv/messages.csv  one row per sent message (for latency CDFs)

Metric definitions (also in results/README.md):
  delivery ratio R      unique message ids delivered by the deadline / unique ids sent.
                        Only messages sent in the send window are counted (no sends
                        happen during warm-up). Each id counts once; duplicates are
                        counted separately as overhead.
  R_within_10s          fraction of sent ids delivered within 10 s of sending.
  R_before_drain        fraction delivered before the end of the send window, i.e.
                        before the testbed brings every node back online.
  first-try latency     deliveries where the first attempt succeeded (P2P: sender got
                        send_ok; baseline: the server relayed it within 3 s of sending
                        and the recipient was connected). Not symmetric: P2P needs an
                        end-to-end ack, the baseline a relay. Reported separately from
  delayed latency       everything else (store-and-forward, outbox, server queue).
  staleness             t_r - t_s for each received location update (one-way delay).
  AoI                   sampled every 100 ms at each receiver for each sender:
                        now - t_s of the newest update held, averaged over the send window.
                        Sampling for a (receiver, sender) pair starts at its first receipt,
                        and offline receivers are not sampled, so AoI is optimistic under
                        faults (E4, which has no faults, is unaffected).
  bandwidth             bytes on the wire per node per online second (tx_bytes deltas
                        from /sys/class/net/eth0 inside the send window, divided by the
                        time those deltas cover). Baseline values are reported for clients
                        and for the server; tx_Bps_system_per_node = client + server / N.
"""
import glob
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent


def load_events(run_dir):
    rows = []
    files = glob.glob(str(run_dir / "logs" / "*.jsonl")) + glob.glob(str(run_dir / "logs" / "*.jsonl.gz"))
    for f in files:
        with (gzip.open(f, "rt") if f.endswith(".gz") else open(f)) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass  # a line cut off by SIGKILL during churn
    return pd.DataFrame(rows)


def tx_rate(ev, nodes, t0, t1):
    """Bytes sent per node per second while online, from interface counters sampled every 5 s.

    Uses consecutive sample pairs that both fall inside [t0, t1]. A pair is skipped if the
    counter went down or the gap is > 7 s (the container restarted in between, which resets
    the counter). Rate = sum of byte deltas / sum of the time those pairs cover, so the
    denominator is exactly the time the bytes were counted over, and offline time is excluded.
    """
    net = ev[(ev.ev == "net") & ev.node.isin(nodes)].sort_values("t")
    nbytes, secs = 0.0, 0.0
    for _, g in net.groupby("node"):
        g = g[(g.t >= t0) & (g.t <= t1)]
        d, dt = g.tx_bytes.diff(), g.t.diff()
        ok = (d >= 0) & (dt <= 7000)
        nbytes += d[ok].sum()
        secs += dt[ok].sum() / 1000
    return nbytes / secs if secs > 0 else np.nan


def aoi(ev, t0, t1, step_ms=100):
    loc = ev[ev.ev == "loc_recv"].sort_values("t")
    grid = np.arange(t0, t1, step_ms)
    ages = []
    for _, g in loc.groupby(["node", "from"]):
        tr = g.t.to_numpy()
        ts = np.maximum.accumulate(g.ts.to_numpy())  # newest generation time held so far
        idx = np.searchsorted(tr, grid, side="right") - 1
        ok = idx >= 0
        ages.append(grid[ok] - ts[idx[ok]])
    if not ages:
        return np.nan, np.nan
    a = np.concatenate(ages)
    return a.mean(), np.percentile(a, 95)


def parse_run(run_dir):
    meta = json.load(open(run_dir / "meta.json"))
    ev = load_events(run_dir)
    s0, s1, deadline = meta["send_start_ms"], meta["send_end_ms"], meta["deadline_ms"]
    clients = [f"peer{i}" for i in range(meta["n"])]

    sends = ev[ev.ev == "send"].drop_duplicates("id").set_index("id")
    dl = ev[(ev.ev == "deliver") & (ev.t <= deadline)].sort_values("t").drop_duplicates("id").set_index("id")
    if meta["system"] == "p2p":
        first_try = set(ev[ev.ev == "send_ok"].id)
    else:
        # first try = the server relayed it on the client's first send (no outbox
        # wait, i.e. within the 3 s dial timeout) and the recipient was connected
        relays = ev[ev.ev == "relay"].sort_values("t").drop_duplicates("id").set_index("id")
        wait = relays.t - sends.t.reindex(relays.index)
        first_try = set(relays.index[(relays.online == True) & (wait < 3000)])  # noqa: E712

    msgs = sends[["node", "to", "t"]].rename(columns={"node": "src", "t": "sent_at"})
    msgs["delivered_at"] = dl.t.reindex(msgs.index)
    msgs["latency_ms"] = msgs.delivered_at - msgs.sent_at
    msgs["via"] = dl.via.reindex(msgs.index)
    msgs["first_try"] = msgs.index.isin(first_try) & msgs.delivered_at.notna()
    n_sent = len(msgs)
    delivered = msgs.delivered_at.notna()
    lat_ft = msgs.latency_ms[msgs.first_try]
    lat_dl = msgs.latency_ms[delivered & ~msgs.first_try]

    row = {k: meta[k] for k in ("exp", "config", "system", "seed", "n", "k", "loss", "loc_interval",
                               "churn_on", "partition", "central_fault", "measure", "warmup")}
    row.update(
        n_sent=n_sent,
        n_delivered=int(delivered.sum()),
        delivery_ratio=delivered.mean() if n_sent else np.nan,
        R_within_2s=(msgs.latency_ms <= 2000).mean() if n_sent else np.nan,
        R_within_10s=(msgs.latency_ms <= 10000).mean() if n_sent else np.nan,
        # delivered before the drain (i.e. before the testbed brings every node back online)
        R_before_drain=(msgs.delivered_at <= s1).mean() if n_sent else np.nan,
        frac_first_try=msgs.first_try.mean() if n_sent else np.nan,
        lat_first_try_p50=lat_ft.median(), lat_first_try_p95=lat_ft.quantile(0.95),
        lat_delayed_p50=lat_dl.median(), lat_delayed_p95=lat_dl.quantile(0.95),
        lat_all_p50=msgs.latency_ms.median(), lat_all_p95=msgs.latency_ms.quantile(0.95),
        n_dup=int((ev.ev == "dup").sum()),
        n_custody_copies=int((ev.ev == "store_ok").sum()),
        custody_bytes=float(ev.loc[ev.ev == "store_ok", "bytes"].sum()) if "bytes" in ev else 0.0,
        payload_bytes=float(sends.payload_bytes.sum()),
    )
    row["dup_per_msg"] = row["n_dup"] / n_sent if n_sent else np.nan
    row["storage_overhead"] = row["custody_bytes"] / row["payload_bytes"] if row["payload_bytes"] else np.nan

    # location
    if "ts" not in ev:  # location sharing off (E6)
        ev["ts"] = np.nan
    pubs = ev[(ev.ev == "loc_pub") & (ev.ts >= s0) & (ev.ts < s1)]  # same ts filter as receipts
    recv = ev[(ev.ev == "loc_recv") & (ev.ts >= s0) & (ev.ts < s1)]
    row["loc_delivery_ratio"] = len(recv) / (len(pubs) * (meta["n"] - 1)) if len(pubs) else np.nan
    row["staleness_p50"] = recv.staleness_ms.median() if len(recv) else np.nan
    row["staleness_p95"] = recv.staleness_ms.quantile(0.95) if len(recv) else np.nan
    row["aoi_mean_ms"], row["aoi_p95_ms"] = aoi(ev, s0, s1)

    # cost
    row["tx_Bps_per_client"] = tx_rate(ev, clients, s0, s1)
    row["tx_Bps_server"] = tx_rate(ev, ["server"], s0, s1) if meta["system"] == "baseline" else 0.0
    row["tx_Bps_system_per_node"] = row["tx_Bps_per_client"] + row["tx_Bps_server"] / meta["n"]

    # partition: time from heal until each queued message is delivered
    orch = pd.read_json(run_dir / "orchestrator.jsonl", lines=True)
    heal = orch[orch.ev == "heal"].t
    start_ev = orch[orch.ev.isin(["partition", "stop"])].t
    if meta["partition"] and len(heal):
        h = heal.iloc[0]  # heal time; max time-to-deliver is over delivered messages only,
        # so frac_queued_delivered must be read alongside it
        ps = orch[orch.ev == "partition"].t.iloc[0]
        q = msgs[(msgs.sent_at >= ps) & (msgs.sent_at < h) & ~(msgs.delivered_at < h)]
        after = (q.delivered_at - h) / 1000
        row.update(n_queued_at_heal=len(q), n_queued_delivered=int(q.delivered_at.notna().sum()),
                   frac_queued_delivered=q.delivered_at.notna().mean() if len(q) else np.nan,
                   heal_ttd_p50_s=after.median(), heal_ttd_max_s=after.max())
    if meta["central_fault"]:
        fs = start_ev.iloc[0] if len(start_ev) else np.nan
        fe = fs + meta["central_fault"] * 1000
        inw = msgs[(msgs.sent_at >= fs) & (msgs.sent_at < fe)]
        late = inw[~(inw.latency_ms <= 2000)]
        # P2P: the stopped node is peer0, which is also a user; "surviving" = neither end is peer0.
        # Baseline: the stopped node is the server, so every pair is a surviving pair.
        surv = inw[(inw.src != "peer0") & (inw.to != "peer0")] if meta["system"] == "p2p" else inw
        row.update(n_sent_in_fault=len(inw),
                   R_within_2s_in_fault=(inw.latency_ms <= 2000).mean(),
                   lat_p50_in_fault=inw.latency_ms.median(),
                   lat_max_in_fault=inw.latency_ms.max(),
                   n_late_in_fault=len(late),
                   n_late_involving_peer0=int(((late.src == "peer0") | (late.to == "peer0")).sum()),
                   n_surviving_in_fault=len(surv),
                   R_within_2s_surviving=(surv.latency_ms <= 2000).mean())

    # single-host load check
    prefix = f"s{meta.get('slot', 0)}-"
    cpu = [float(l.split()[1].rstrip("%")) for l in meta.get("docker_stats_mid", []) if l.startswith(prefix)]
    row["cpu_pct_run_sum"] = sum(cpu) if cpu else np.nan
    row["host_load1"] = (meta.get("loadavg_mid") or [np.nan])[0]

    msgs = msgs.reset_index().rename(columns={"index": "id"})
    for k in ("exp", "config", "system", "seed", "k", "loss", "churn_on", "partition", "central_fault"):
        msgs[k] = meta[k]
    return row, msgs


def main(raw=REPO / "results" / "raw", out=REPO / "results" / "csv"):
    raw, out = Path(raw), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows, all_msgs = [], []
    for meta_file in sorted(raw.glob("*/*/seed*/meta.json")):
        try:
            r, m = parse_run(meta_file.parent)
        except Exception as e:  # keep going, but report it
            print("FAILED", meta_file.parent, e, file=sys.stderr)
            continue
        rows.append(r)
        all_msgs.append(m)
    runs = pd.DataFrame(rows)
    runs.to_csv(out / "runs.csv", index=False)
    pd.concat(all_msgs).to_csv(out / "messages.csv", index=False)
    print(f"{len(runs)} runs -> {out}")


if __name__ == "__main__":
    main(*sys.argv[1:])
