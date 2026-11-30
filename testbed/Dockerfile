# Image for P2P peers, baseline clients and the baseline server.
# Base image csc466-base:noble is a minimal Ubuntu 24.04 rootfs (debootstrap)
# with iproute2 + iptables + Node 22; see testbed/build-base-image.sh.
FROM csc466-base:noble
WORKDIR /app
COPY p2p/ /app/p2p/
COPY baseline/ /app/baseline/
COPY testbed/entrypoint.sh /app/entrypoint.sh
ENTRYPOINT ["/app/entrypoint.sh"]
