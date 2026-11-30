# csc466-project

CSC 466 (Overlay and Peer-to-Peer Networking, UVic, Fall 2026) term project by Sahil Sanghvi:
**Resilient Peer-to-Peer Messaging and Location Sharing Under Churn and Network Partitions.**

Research question: how well does a P2P messaging and location sharing system deliver messages and
fresh location data under churn, packet loss and partitions, and what does it cost compared with a
client-server design?

Implementation, testbed, analysis and experiment runs were produced with Claude (Anthropic) in an AI-assisted session on 2026-11-26, directed by Sahil. Sahil is reviewing the code and re-running experiments before submission.

This repo holds the implementation, testbed, analysis and results. Project website and logbook:
https://csc466.sahilmitsanghvi.com

| Path | What |
|---|---|
| `p2p/` | Headless js-libp2p peer: E2E chat, k-custodian store-and-forward, GossipSub location sharing |
| `baseline/` | Client-server version of the same app (WebSocket relay server + clients) |
| `testbed/` | Docker image, one-run orchestrator (`run.py`) and experiment matrix (`sweep.py`) |
| `analysis/` | `parse.py` (logs to CSV) and `plots.py` (CSV to PNG) |
| `results/` | Raw logs, CSVs, plots and `results/README.md` (parameters, environment, headline numbers) |

## Architecture

```mermaid
flowchart LR
  subgraph P2P["P2P system (one Docker container per peer)"]
    A[peer A] -- "/csc466/chat/1.0.0<br/>nacl.box ciphertext + ack" --> B[peer B]
    A -- "store (B offline)" --> C1[custodian 1]
    A -- "store" --> C2[custodian k]
    C1 -. "push when B is back" .-> B
    A <-- "GossipSub topic loc/friends<br/>secretbox + rotating id" --> M((mesh))
    M <--> B
  end
  subgraph CS["Client-server baseline"]
    a[client A] -- "WebSocket" --> S[(server<br/>queue + fan-out)]
    S -- "push / queued until ack" --> b[client B]
  end
```

Text version:

```
 P2P peer (Node.js, js-libp2p 3)                       Baseline
 +------------------------------------------+          +-----------+      +-----------+
 | workload (seeded sends, synthetic walk)  |          | client.js | <--> | server.js |
 | crypto: nacl.box (DM), secretbox (loc)   |          | same      |  WS  | queue for |
 | chat protocol + outbox + custodian store |          | workload  |      | offline,  |
 | GossipSub loc/friends (StrictNoSign)     |          | + outbox  |      | fan-out   |
 | TCP + Noise + Yamux                      |          +-----------+      +-----------+
 | JSON-lines log + eth0 byte counters      |
 +------------------------------------------+
```

Store-and-forward: if the direct stream to the recipient fails, the sender keeps the message in its
own persistent outbox (k = 0, "outbox only", stops here) and stores copies on the k peers whose SHA-256(peer ID) is closest by XOR to the
recipient's. Every holder retries every 2 s and as soon as the recipient connects. The recipient
dedupes by message id. Custodians see only ciphertext plus from, to and id.

## Live chat demo

Five peers (Alice, Bob, Carol, Dave, Erin) each run in their own container with a chat page.
The right half of every page shows the network and animates each message: green for direct
delivery, red when the recipient is unreachable, purple for sealed copies stored on custodians,
orange when a custodian forwards its copy. Custodians only ever see ciphertext.
The left panel also has a live map of friends' locations: every peer publishes its position
(a simulated walk around downtown Victoria) every 2 s, encrypted with the group key over
GossipSub, under a sender ID that rotates every 60 s. When a friend goes offline, their marker
goes grey and shows when they were last seen.

```bash
docker build -t csc466-node:latest -f testbed/Dockerfile.hub .
docker compose -f testbed/docker-compose.demo.yml up
```

Open http://localhost:8081 (Alice) and http://localhost:8082 (Bob) side by side.

A demo script that shows every path:

1. Alice sends Bob a message: delivered directly (green).
2. On Bob's page, click **Go offline**. Alice sends again: the direct attempt fails (red), and
   sealed copies go to two custodians (purple, lock badges on their nodes).
3. On Alice's page, click **Go offline**, so only the custodians can deliver.
4. On Bob's page, click **Come back online**: a custodian forwards its copy (orange) and the
   message appears on Bob's page "via Carol" (or whichever custodian is first). Extra copies
   are dropped as duplicates.

Clicking any node in the network view also takes that peer offline or back. Stop the demo with
Ctrl+C and clean up with `docker compose -f testbed/docker-compose.demo.yml down`.

![Demo: Bob is offline, so Alice's message goes to two custodians](p2p/demo/screenshot.png)

## Try it yourself (about 5 minutes)

Needs only Docker and Python 3. On Windows, use Docker Desktop with WSL 2 and run everything
from an Ubuntu (WSL) terminal. Clone the repo inside WSL (for example in `~/`), not on `C:`.

```bash
git clone https://github.com/sahil-sanghvi/csc466-project-repo && cd csc466-project-repo
docker build -t csc466-node:latest -f testbed/Dockerfile.hub .

# 5 peers, about 50 s: send messages and location updates, then summarise
python3 testbed/run.py --exp demo --system p2p --n 5 --warmup 10 --measure 20 --drain 10 --out /tmp/demo
python3 testbed/summary.py /tmp/demo/demo/p2p_k3_loss0_T2/seed1

# same, with peers going offline and back (mean online time 15 s)
python3 testbed/run.py --exp demo --system p2p --n 5 --warmup 10 --measure 20 --drain 10 --churn-on 15 --out /tmp/demo
python3 testbed/summary.py /tmp/demo/demo/p2p_k3_loss0_T2_churn15/seed1

# the client-server baseline, with its server down for 15 s
python3 testbed/run.py --exp demo --system baseline --n 5 --warmup 10 --measure 20 --drain 10 --central-fault 15 --out /tmp/demo
```

`run.py` prints the run folder when it finishes; pass that folder to `summary.py`. The raw
per-node logs are JSON lines in `<run folder>/logs/`. Other options: `python3 testbed/run.py --help`.
`summary.py` also works on the committed runs, for example
`python3 testbed/summary.py results/raw/E5/baseline_loss0_T2_central30/seed1`.

## Running the testbed

Requirements: Docker, Node 22, Python 3 with pandas and matplotlib.

```bash
# 1. peer dependencies (installed on the host, copied into the image)
(cd p2p && npm ci) && (cd baseline && npm ci)

# 2. base image. Docker Hub was not reachable on the experiment machine, so the base
#    image is built with debootstrap (needs root). With Docker Hub you can instead
#    change testbed/Dockerfile to FROM node:22-slim plus apt-get install iproute2 iptables.
sudo testbed/build-base-image.sh
docker build -t csc466-node:latest -f testbed/Dockerfile .

# 3. one run, or the whole matrix
python3 testbed/run.py --exp E2 --system p2p --k 3 --churn-on 30 --seed 1
python3 testbed/sweep.py --seeds 1-5 --slots 3
```

Fault injection: tc netem is not available on the experiment machine (`CONFIG_NET_SCH_NETEM` is
not set in its kernel), so random packet loss uses `iptables -m statistic --mode random` on each
container's eth0 ingress and no extra delay is added. Partitions are iptables DROP rules between
the two halves of the network. Churn is `docker stop` / `docker start` with exponential on/off
times. On a normal Linux host the same testbed could use netem for delay and jitter.

## Reproducing the plots

```bash
python3 analysis/parse.py   # results/raw -> results/csv/runs.csv, messages.csv
python3 analysis/plots.py   # results/csv -> results/plots/*.png, results/csv/summary_*.csv
python3 analysis/custodian_case.py  # E2: sender offline at recipient return, paired-by-seed k
python3 analysis/headline.py        # every headline number -> results/csv/headline.json + results/README.md
```
