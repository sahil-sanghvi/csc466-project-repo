# Results

This file was started on 2026-11-26 before the experiment sweep ran, so the metric
definitions below were fixed before any numbers were seen. The "What was run" and
"Headline numbers" sections are filled in from the committed CSVs after the sweep.

## Metric definitions

- **Delivery ratio R** = unique message ids delivered by the run deadline / unique ids sent.
  Messages are only sent inside the send window (no sends during warm-up). Each id counts
  once; duplicate deliveries are counted separately (`n_dup`) as overhead. At the start of
  the drain period every node is brought back online, so R measures "eventually delivered
  by the deadline".
- **R_within_2s / R_within_10s**: fraction of sent ids delivered within 2 s / 10 s of being sent.
  This separates "delivered quickly" from "delivered eventually".
- **First-try latency**: delivery time for messages whose first attempt succeeded
  (P2P: the sender's direct stream to the recipient got an ack; baseline: the server relayed
  it within 3 s of sending and the recipient was connected).
- First-try is not defined symmetrically: P2P needs an end-to-end ack from the recipient, the
  baseline needs the server to relay it within 3 s while the recipient is connected.
- **Delayed latency**: all other deliveries (P2P sender outbox or custodian, baseline client
  outbox or server queue). First-try and delayed latency are never mixed.
- **Staleness** = t_r - t_s per received location update (one-way delay of the update).
- **Age of Information (AoI)**: at every receiver, for every sender, sampled every 100 ms over
  the send window: now - t_s of the newest update held. Mean and 95th percentile. Sampling for a
  pair starts at its first receipt and offline receivers are not sampled, so AoI is optimistic
  under faults; E4 (the AoI experiment) has no faults.
- **Bandwidth**: bytes sent on the wire per node per online second, from the container's
  `/sys/class/net/eth0/statistics/tx_bytes` (sampled every 5 s) inside the send window, divided by
  the time the counted samples cover (offline time is excluded; corrected after review, see below). This includes TCP/IP,
  Noise, Yamux and GossipSub control traffic. For the baseline the server is reported
  separately (`tx_Bps_server`) and as a share per node (`tx_Bps_system_per_node`).
- **Storage overhead** (P2P) = bytes stored on custodians / payload bytes sent.
- **R_before_drain**: fraction delivered before the end of the send window, i.e. before the
  testbed restarts every stopped node.
- **E5 surviving pairs**: messages sent during the fault whose sender and recipient are both not
  the stopped node (P2P: not peer0; baseline: every pair, since the server is not a user).
- **Custodian case (E2)**: messages that waited because the recipient was offline, split by
  whether the sender was online when the recipient's process started again (online intervals
  from each node's own start/stop log events). Delay after return = delivery time - that start.
- **Time to deliver after heal**: for messages sent during a partition and not delivered
  before the heal, delivery time minus heal time (median and max per run).
- **Confidence intervals**: the unit of replication is the run. Plots show the mean over
  seeds with a 95% Student-t interval across runs (not across messages).

## What was run (2026-11-26)

All runs: `python3 testbed/sweep.py --seeds 1-5 --slots 3` (3 runs at a time on separate Docker
networks), plus the 15 baseline re-runs listed under "Changes during the sweep". 30 configurations x
5 seeds = 150 runs, all exit code 0, plus E6 (2 configurations x 5 seeds) run afterwards: 160 runs.

Shared parameters (unless the experiment changes them):

| Parameter | Value |
|---|---|
| Nodes | N = 10 peers (P2P) or 10 clients + 1 server (baseline) |
| Timeline | 15 s warm-up (no messages), 45 s send window, 20 s drain, then the deadline |
| Messages | each node sends to a uniformly random other node, exponential gaps, mean 2 s |
| Location | update every T = 2 s, rotating identifier period 60 s |
| Store-and-forward | k = 3 custodians, retry every 2 s, dial/request timeout 3 s |
| Faults start | 5 s into the send window (partition and central fault) |
| Seeds | 1, 2, 3, 4, 5 (workload, movement and churn schedule all derive from the seed) |

During the drain every stopped node is started again, so "delivered by the deadline" means
"eventually delivered once everyone is back". For partitions longer than the send window the
drain is extended so that it ends 25 s after the heal.

| Exp | Varied | Systems |
|---|---|---|
| E1 loss | loss 0, 5, 10, 20 % | P2P k=3, baseline |
| E2 churn | mean online time none / 120 s / 30 s (offline time exponential, mean 15 s, min 3 s) | P2P outbox only (k=0), k = 1, 3, 8; baseline. "none" reuses the E1 loss 0 runs (k=3 and baseline only, since k has no effect without failures) |
| E3 partition | 30 s or 60 s split into peers 0-4 and 5-9, then heal | P2P k=3, baseline (server on the peer0-4 side) |
| E4 location | T = 1, 5, 10 s (T = 2 s reuses the E1 loss 0 runs) | P2P k=3, baseline |
| E5 node fault | one node stopped for 30 s: the baseline server, or P2P bootstrap peer0 (an ordinary peer after startup, so not an equivalent fault) | P2P k=3, baseline |
| E6 cost breakdown | location sharing off (T set to 100000 s, so no update is published in the run) vs T = 2 s (E1 loss 0 runs) | P2P k=3, baseline |

k = 8 means every other peer holds a copy (epidemic-style upper bound for N = 10).

## Environment

- Single host: Docker 29.9.3, kernel 6.18.44, 2 vCPUs, 7.8 GB RAM, Ubuntu 24.04 base image built
  with debootstrap (Docker Hub was not reachable), Node 22.23.5, js-libp2p 3.5.2,
  @libp2p/gossipsub 17.2.2, tweetnacl 1.0.3, ws 8.
- **netem: no.** `tc qdisc add dev eth0 root netem ...` fails with "Specified qdisc kind is
  unknown"; the kernel config has `# CONFIG_NET_SCH_NETEM is not set`. Packet loss therefore uses
  `iptables -A INPUT -i eth0 -m statistic --mode random --probability p -j DROP` in every container
  (both systems, server included). This is real kernel packet loss, so TCP retransmits; it is
  applied on ingress, so each hop loses packets with probability p. **No delay or jitter is
  injected**, so latencies are LAN plus CPU scheduling on one host.
- Partitions: iptables DROP rules (INPUT -s and OUTPUT -d) in every container for every IP on the
  other side, removed to heal. Churn: `docker stop -t 2` / `docker start`. Containers share the
  host clock, so latency and staleness need no clock sync.
- Load: container CPU in a run is sampled once mid-window (`cpu_pct_run_sum`) and the host
  1-minute load average with it (`host_load1`); ranges are given in the headline numbers. With
  3 runs in parallel on 2 vCPUs, millisecond-level latencies include scheduling delay.

## Changes during the sweep (disclosed)

- After seed 1 the baseline E3 60 s partition left about a third of messages undelivered by the
  deadline: the WebSocket connections of the cut-off clients never noticed the partition and TCP's
  exponential retransmission backoff kept them stuck after the heal. Real clients use heartbeats,
  and the P2P side already redials every 5 s, so a 5 s ping / 10 s timeout heartbeat was added to
  the baseline (commit "Baseline: WebSocket heartbeat ..."). The image was rebuilt at 20:21 UTC and
  all 15 baseline runs that had started before then were re-run with the new image. **The raw logs
  of the superseded baseline runs were overwritten by the re-runs and not kept.** Their per-run
  metrics survive only for the 12 seed-1 runs, parsed at 20:20 UTC, in
  `csv/superseded_preheartbeat_baseline_runs.csv`; the pre-heartbeat partition result in the
  headline numbers comes from that file (one run).
- The 21 P2P runs that had used the earlier image (identical P2P code) were re-run at about
  21:30 UTC so that every committed run records the image it used (`image_id` in meta.json).
- After a review, the bandwidth metric was corrected (it divided bytes counted over about 50 s by
  45 s, inflating every kB/s figure by about 10% in both systems; e.g. P2P at T = 2 s went from 25.2 to 23.0 kB/s per node; under churn the new metric also excludes offline time, which raises the P2P churn figures), `loc_delivery_ratio` now filters
  publications and receipts by the same timestamp, and E6 (location off, cost breakdown) was added.
  All CSVs, plots and headline numbers were regenerated.

## Files

- `raw/<exp>/<config>/seed<k>/`: `meta.json` (all parameters, fault schedule, CPU sample, image id),
  `orchestrator.jsonl` (fault timestamps), `logs/*.jsonl.gz` (one JSON event per line per node).
- `csv/runs.csv`: one row per run, every metric above. `csv/messages.csv`: one row per sent message.
- `csv/summary_*.csv` and `csv/summary.json`: mean and 95% CI per plotted point (what the plots and
  the website tables show). `plots/*.png`: figures.
- Regenerate: `python3 analysis/parse.py && python3 analysis/plots.py`.

<!-- HEADLINE:START (generated by analysis/headline.py; do not edit by hand) -->
## Headline numbers

Mean ± 95% t-interval over 5 runs unless stated. Generated from `results/csv/` by
`analysis/headline.py`; the same values are in `csv/headline.json` for the website.

1. **Loss (E1)** [summary_e1_loss.csv]. Every message was delivered by the deadline in both
   systems at every loss level (lowest mean R: 100.0%). TCP retransmission turns loss into
   latency: median first-try latency went from 5.7 ± 1.0 ms (P2P) and 3.0 ms
   (baseline) at 0% loss to 226.8 ± 17.7 ms and 30.9 ± 21.2 ms at 20% loss; the 95th
   percentile of all messages from 38 ± 14 ms and 20 ± 6 ms to 1495 ± 291 ms
   and 1186 ± 444 ms. Host load (1-min average 0.6 to 10.7 on 2 vCPUs) makes
   few-millisecond differences between the systems unreliable.
2. **Cost (E4, E6)** [summary_e4_location.csv, summary_e6_cost.csv]. At T = 2 s with no faults,
   bytes sent per node (baseline includes the server's share) were 23.0 ± 0.2 kB/s for P2P and
   2.38 ± 0.03 kB/s for the baseline, a ratio of 9.7x. The baseline server alone sent
   16.4 ± 0.1 kB/s while each client sent 0.73 ± 0.02 kB/s. With location sharing off (E6),
   P2P still sent 3.11 ± 0.12 kB/s and the baseline 0.56 ± 0.03 kB/s; location traffic was therefore
   86% of P2P bytes at T = 2 s (measured). Caveats: this ratio holds for N = 10
   on a LAN; location fan-out costs about N^2 messages per interval in both designs, but the
   baseline puts all of it on one server, while in P2P each peer forwards about N x D of it (D =
   mesh degree), so the ratio will change with N; GossipSub ran with default, untuned parameters
   (mesh degree D = 6 is close to flooding at N = 10); the figures include TCP ACKs and libp2p
   identify and Yamux traffic. Container CPU (one mid-run sample, summed over a run's containers)
   averaged 23% for P2P runs vs 5% for baseline runs.
3. **Freshness (E4)** [summary_e4_location.csv]. Mean Age of Information is about T/2 in both
   systems: P2P 0.51 ± 0.01 s, 1.01 ± 0.00 s, 2.51 ± 0.01 s, 5.02 ± 0.07 s
   and baseline 0.51 ± 0.00 s, 1.00 ± 0.01 s, 2.50 ± 0.01 s, 5.00 ± 0.02 s for
   T = 1, 2, 5, 10 s. On a LAN the interval, not the transport, decides freshness (p95 staleness at
   most 17 ms P2P, 14 ms baseline).
4. **Churn and k (E2)** [summary_e2_churn.csv, paired_k.csv, custodian_case_summary.csv]. "Outbox
   only (k=0)" is already store-and-forward: the sender's persistent outbox retries every 2 s, so a
   message arrives whenever sender and recipient are online together. Over all messages at mean
   online time 30 s, delivery within 10 s was 86.3 ± 4.8% (outbox only), 85.8 ± 3.3%
   (k=1), 87.5 ± 4.0% (k=3), 86.8 ± 4.7% (k=8) and 87.7 ± 4.2% (baseline).
   Paired by seed against outbox only (same workload and churn per seed), within 10 s:
   k=1 -0.6 ± 2.5 pp (not significant), k=3 +1.2 ± 1.9 pp (not significant), k=8 +0.5 ± 1.1 pp (not significant); delivered before the drain:
   k=1 -0.7 ± 2.1 pp (not significant), k=3 +0.7 ± 0.4 pp (significant), k=8 +0.9 ± 0.7 pp (significant).
   Custodians can only matter when the sender is offline at the moment the recipient returns.
   In this churn model that was rare (10% of P2P messages that waited for an
   offline recipient at churn 30 s; n = 22, 23, 24,
   20 for k = 0, 1, 3, 8, pooled over 5 seeds; none at churn 120 s). Online
   intervals come from the testbed's docker stop/start events, so delays include about 1 s of
   container boot. For those messages the median delay
   after the recipient returned was 8.32 s (outbox only), 4.66 s (k=1),
   1.20 s (k=3), 0.93 s (k=8) and 1.25 s (baseline server queue);
   within 10 s: 55%, 91%, 96%, 100%,
   100%. So custodians help exactly in that case, and it is too rare here to move the
   overall ratio. The cost is paid on every stored message: custodian bytes / payload
   0.33, 0.97, 1.76 and duplicate deliveries per
   message 0.27, 0.83, 1.51 for k = 1, 3, 8. With its server
   always up, the baseline matched P2P delivery while sending 1.5 ± 0.2 kB/s per node against
   14.9 ± 3.0 kB/s to 19.1 ± 2.1 kB/s for P2P.
5. **Partition (E3)** [summary_e3_partition.csv]. Over the whole run (not only the partition),
   53.8 ± 3.3% (P2P) vs 34.0 ± 4.5% (baseline) of messages arrived within 10 s with a
   60 s partition, and 51.9 ± 0.0% vs 32.5 ± 0.8% of location updates arrived,
   because P2P peers keep working inside their half while baseline clients on the far side lose
   the server. After the heal both delivered every queued message (100%,
   100%); the last arrived 4.8 ± 2.7 s (P2P) and 1.7 ± 0.2 s
   (baseline) after the heal. The P2P figure is bounded by its 5 s redial interval, a parameter,
   not an inherent property. Without a liveness heartbeat the baseline left
   32% of messages undelivered 25 s after a 60 s partition healed
   (one run, seed 1, superseded; see below): a client-server design needs explicit liveness
   detection to recover from silent partitions.
6. **One node down for 30 s (E5)** [summary_e5_central.csv, runs.csv]. These faults are not
   equivalent. Stopping the baseline server stops everyone: 2.5 ± 1.2% of messages sent during
   the fault arrived within 2 s (median 16.3 s), and 30.4% of location updates
   arrived over the window. P2P has no component with the server's role: with a static contact
   list, the bootstrap peer0 is an ordinary peer after startup. Stopping it delayed only traffic to
   peer0: 52 of the 52 P2P messages that missed 2 s during
   the fault involved peer0, and 100.0% of messages between the surviving peers arrived
   within 2 s (91.9 ± 3.1% including those to peer0). E5 shows the absence of a single point of
   failure by design, not a better protocol.

**Answer to the research question, from these runs:** P2P keeps delivering when a central point
fails or the network splits, which is where the client-server baseline loses most. In the normal
case and under client churn it delivers the same share of messages as the baseline while sending
about 9.7x more bytes at N = 10. A persistent sender outbox does most of the
store-and-forward work; custodian replicas (k > 0) cut the delay only when the sender is away at
the moment the recipient returns, which was rare in this churn model, and they cost storage and
duplicates on every stored message.
<!-- HEADLINE:END -->

## Threats to validity

- One host, 2 vCPUs, 3 runs in parallel: no WAN delay, no NAT, no real radio links; CPU contention
  inflates millisecond latencies (host 1-minute load average per run is in `host_load1`).
- Cost ratio measured at N = 10 only, with default GossipSub parameters.
- E5 faults are not equivalent: P2P has no node with the server's role.
- First-try latency is defined differently in the two systems (see definitions).
- No netem: loss via iptables only, no added delay or jitter.
- TCP masks loss: delivery ratio does not drop with loss, latency does.
- Synthetic workload and movement (seeded exponential sends, smooth pseudo-random path).
- Static contact list instead of a DHT; peer keys derived from names (testbed shortcut).
- N = 10 only; GossipSub mesh degree and overhead behave differently at larger N.
- The drain brings every node back online, so "delivered by deadline" is optimistic; the
  within-2 s / within-10 s metrics are the ones that separate the systems.
