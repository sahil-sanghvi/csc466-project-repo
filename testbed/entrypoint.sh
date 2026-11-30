#!/bin/bash
# Container entrypoint. Applies the requested fault settings, then runs the node.
#   LOSS_PCT: random packet drop on eth0 ingress (iptables statistic match).
#   ROLE: peer (P2P), client (baseline client) or server (baseline server).
set -e
if [ -n "$LOSS_PCT" ] && [ "$LOSS_PCT" != "0" ]; then
  P=$(awk "BEGIN { print $LOSS_PCT / 100 }")
  iptables -A INPUT -i eth0 -m statistic --mode random --probability "$P" -j DROP
fi
case "$ROLE" in
  peer)   exec node /app/p2p/peer.js ;;
  client) exec node /app/baseline/client.js ;;
  server) exec node /app/baseline/server.js ;;
  *) echo "unknown ROLE=$ROLE"; exit 1 ;;
esac
