#!/usr/bin/env bash
# What one phone's app may cost, set as root before start.sh runs it. Railway
# only: a sandbox bills for what its VM uses (8 vCPU and 8 GB at most) and for
# every byte it sends, and an uploaded app is anybody's code.
#
#   limits.sh prepare   the user the app runs as; refresh.sh and setup.sh do it
#                       in the checkpoint, and a phone does it again if missing
#   limits.sh           at each phone start: prepare, then the caps
#
# The app runs as APP_USER (phone), not root, so it can't lift any of this:
#   cgroup /sys/fs/cgroup/app  APP_CPUS (2) vCPU, APP_MEMORY (3G), APP_PIDS (4096)
#   nft table inet apkstream   on eth0, from the app's sockets only: nothing at
#                              all, DNS included, unless APP_ONLINE=1 (the
#                              front door's password or an agent key). Online:
#                              no mail (25, 465, 587), nothing private
#                              (Railway's network, the metadata address) but
#                              DNS, and sending held to APP_EGRESS_KBPS (125
#                              kB/s, 1 Mbit/s) on average after an
#                              APP_EGRESS_BURST_MB (20) start
# The kernel has no qdiscs and no nft limit or quota, so sending is held by a
# loop here: once the app has sent more than its allowance, its packets are
# dropped until the allowance catches up. A memory overrun kills the app's
# whole group, and start.sh's loop starts the app again. The stream
# (server.py, root) is outside all of it; ffmpeg's -maxrate holds that to
# 2 Mbit/s.
set -euo pipefail
APP_USER=${APP_USER:-phone}
CG=/sys/fs/cgroup/app

prepare() {
  id "$APP_USER" >/dev/null 2>&1 || useradd -m -s /usr/sbin/nologin "$APP_USER"
  local home=/home/$APP_USER
  # The Android CLI and its apksim pack (~1 GB) were installed for root; the
  # app's user gets them in its home, and root keeps a link for its own runs.
  if [ -d /root/.android ] && [ ! -L /root/.android ]; then
    rm -rf "$home/.android"
    mv /root/.android "$home/.android"
    ln -s "$home/.android" /root/.android
    chown -R "$APP_USER:$APP_USER" "$home/.android"
  fi
  # The launcher sits in /root/.local/bin, which the app's user can't reach.
  # Copied once: a phone's start shouldn't read and write its 6 MB again.
  [ /usr/local/bin/android -nt /root/.local/bin/android ] ||
    install -m 755 /root/.local/bin/android /usr/local/bin/android
  # Flags in ~/.androidrc go on every call to the CLI: no usage metrics to
  # Google, also from a call typed by hand in the sandbox.
  printf -- '--no-metrics\n' > /root/.androidrc
  install -m 644 -o "$APP_USER" -g "$APP_USER" /root/.androidrc "$home/.androidrc"
}

caps() {
  mkdir -p "$CG"
  echo "$(( ${APP_CPUS:-2} * 100000 )) 100000" > "$CG/cpu.max"
  echo "${APP_MEMORY:-3G}" > "$CG/memory.max"
  echo 0 > "$CG/memory.swap.max" 2>/dev/null || true
  echo 1 > "$CG/memory.oom.group"
  echo "${APP_PIDS:-4096}" > "$CG/pids.max"

  # Offline, the app's packets are refused at once, so it says "no
  # connection" instead of waiting on timeouts.
  local offline=reject
  [ "${APP_ONLINE:-0}" = 1 ] && offline=
  nft delete table inet apkstream 2>/dev/null || true
  nft -f - <<EOF
table inet apkstream {
  counter sent {}
  chain gate {}
  chain app {
    jump gate
    counter name "sent"
    $offline
    ip6 daddr fd12::10 meta l4proto { tcp, udp } th dport 53 accept
    ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16 } reject
    ip6 daddr { fc00::/7, fe80::/10 } reject
    tcp dport { 25, 465, 587 } reject
  }
  chain out {
    type filter hook output priority 0; policy accept;
    oifname "eth0" meta skuid "$APP_USER" jump app
  }
}
EOF
}

# Holds the app's sending to its allowance.
hold() {
  local burst=$(( ${APP_EGRESS_BURST_MB:-20} * 1000000 )) rate=$(( ${APP_EGRESS_KBPS:-125} * 1000 ))
  local start=${EPOCHREALTIME/./} shut=0 sent allowed
  # Five times a second: between two looks the app sends at whatever the VM
  # manages (~40 MB/s from one thread on 2026-12-20).
  while sleep 0.2; do
    sent=$(nft list counter inet apkstream sent | awk '{ for (i = 1; i < NF; i++) if ($i == "bytes") print $(i + 1) }')
    allowed=$(( burst + rate * (${EPOCHREALTIME/./} - start) / 1000000 ))
    if [ "$shut" = 0 ] && [ "${sent:-0}" -gt "$allowed" ]; then
      nft add rule inet apkstream gate drop
      shut=1
      echo "limits: the app has sent $(( sent / 1000000 )) MB, more than its $(( allowed / 1000000 )) MB; holding it"
    elif [ "$shut" = 1 ] && [ "${sent:-0}" -le "$allowed" ]; then
      nft flush chain inet apkstream gate
      shut=0
      echo "limits: the app may send again"
    fi
  done
}

case "${1:-}" in
  prepare) prepare ;;
  hold) hold ;;
  "")
    prepare
    caps
    pkill -f 'limits[.]sh hold' || true
    if [ "${APP_ONLINE:-0}" = 1 ]; then
      # Its own output, so the exec that ran this one doesn't wait on it.
      setsid nohup bash "$0" hold > /tmp/limits.log 2>&1 < /dev/null &
      net="online, sending ${APP_EGRESS_KBPS:-125} kB/s after ${APP_EGRESS_BURST_MB:-20} MB"
    else
      net="offline"
    fi
    echo "limits: app as $APP_USER, ${APP_CPUS:-2} vCPU, ${APP_MEMORY:-3G}, $net" ;;
  *) echo "usage: limits.sh [prepare]" >&2; exit 2 ;;
esac
