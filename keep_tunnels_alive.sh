#!/usr/bin/env bash
set -u

# 1. Keep Tailscale WireGuard/DERP session with Android phone (100.117.42.124) warm
(
  while true; do
    /Applications/Tailscale.app/Contents/MacOS/Tailscale ping --until-direct=false --timeout=5s -c 1 100.117.42.124 >/dev/null 2>&1 || true
    sleep 20
  done
) &

# 2. Keep persistent SSH reverse tunnel to my-vps (127.0.0.1:18760 -> Mac 127.0.0.1:8765)
while true; do
  echo "[$(date)] Connecting SSH reverse tunnel to my-vps..."
  ssh -N \
    -o BatchMode=yes \
    -o ExitOnForwardFailure=yes \
    -o ServerAliveInterval=15 \
    -o ServerAliveCountMax=3 \
    -o ConnectTimeout=10 \
    -R 127.0.0.1:18760:127.0.0.1:8765 \
    my-vps || true
  echo "[$(date)] SSH tunnel disconnected, reconnecting in 2s..."
  sleep 2
done
