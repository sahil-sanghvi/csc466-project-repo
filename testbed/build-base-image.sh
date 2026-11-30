#!/bin/bash
# Builds csc466-base:noble without Docker Hub (it was not reachable from the
# machine the experiments ran on): debootstrap a minimal Ubuntu 24.04 rootfs
# with iproute2 + iptables, copy in a Node 22 install, and docker import it.
# Usage: sudo testbed/build-base-image.sh [/path/to/node-install-dir]
set -euo pipefail
NODE_DIR=${1:-$(dirname "$(dirname "$(readlink -f "$(which node)")")")}
ROOT=$(mktemp -d)
debootstrap --variant=minbase --include=iproute2,iptables,ca-certificates noble "$ROOT" http://archive.ubuntu.com/ubuntu
rm -rf "$ROOT"/var/cache/apt/archives/*.deb
mkdir -p "$ROOT/opt" && cp -a "$NODE_DIR" "$ROOT/opt/node22"
tar -C "$ROOT" -c . | docker import \
  -c 'ENV PATH=/opt/node22/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin' - csc466-base:noble
rm -rf "$ROOT"
# If Docker Hub is reachable, a simpler equivalent is:
#   FROM node:22-slim + apt-get install -y iproute2 iptables
