#!/usr/bin/env bash
# Run as root in the sandbox refresh.sh and setup.sh are about to save as the
# checkpoint, after the session files are in. It leaves two things on the
# disk that make every phone booted from it start faster:
#
#   droidsim's caches (/home/phone/.apksim/cache): the first start unpacks the
#     WebView's native library (186 MB) out of webview.apk, builds a font map,
#     compiles Mesa's shaders and unpacks the time zones. Without them in the
#     checkpoint, every phone did all that again.
#   /app/prefetch.list: what a phone's start reads from a cold disk, as
#     'offset length path' runs in the order the files were first opened.
#     The front door has session/prefetch.py read it ahead at the sandbox's
#     first exec.
#
# Both come from starting a phone the way the front door does (limits.sh,
# start.sh, /app/app.apk), waiting until it answers, and encoding a second of
# its screen as server.py's ffmpeg does. Twice: the first start makes the
# caches; then the page cache is dropped and every atime set to 0, and what
# the second start reads, with relatime stamping each file's first read, is
# the list. Afterwards everything the starts left is removed, so the
# checkpoint holds no running app's files. Needs pagemap.py next to it.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
APP_ROOTS=(/home/phone/.android /home/phone/.apksim/cache /usr /app /etc /root/.local)

start_phone() {
  APP_ONLINE=0 bash /app/limits.sh > /dev/null
  env PATH="/root/.local/bin:$PATH" ANDROID_CLI_APKSIM=1 APP_USER=phone \
    LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe PORT=8080 FPS=30 APP_EXTRAS= \
    STREAM_TOKEN=warm setsid nohup bash /app/start.sh > /tmp/session.log 2>&1 < /dev/null &
  local t0=$SECONDS
  until curl -fs -m 3 -o /dev/null "http://127.0.0.1:8080/display?t=warm"; do
    [ $((SECONDS - t0)) -lt 120 ] || { echo "warm: the phone didn't start" >&2; tail -20 /tmp/session.log >&2; exit 1; }
    sleep 0.2
  done
  # server.py starts this for the first viewer; its libraries are part of
  # what the visitor waits for too.
  timeout 10 ffmpeg -hide_banner -loglevel error -f x11grab -draw_mouse 0 -framerate 30 \
    -video_size 540x1200 -i :99+0,0 -c:v libx264 -preset ultrafast -tune zerolatency \
    -t 1 -f h264 -y /dev/null || true
  echo "warm: a phone answered after $((SECONDS - t0)) s"
}

# Leaves nothing of a start behind but droidsim's caches. The patterns are
# bracketed so they don't match this script's own command line.
stop_phone() {
  pkill -f '[s]tart\.sh' || true
  pkill -f '[s]erver\.py' || true
  pkill -f '[l]imits\.sh hold' || true
  pkill -f '[a]ndroid-cli' || true
  pkill -f '[a]pksim_engine' || true
  pkill -x Xvfb || true
  pkill -x ffmpeg || true
  for _ in $(seq 1 50); do
    pgrep -f '[a]pksim_engine|[a]ndroid-cli|[s]erver\.py|Xvfb' > /dev/null || break
    sleep 0.1
  done
  nft delete table inet apkstream 2>/dev/null || true
  rm -rf /home/phone/.apksim/run/s /tmp/app.out /tmp/session.log /tmp/limits.log /tmp/orientation \
    /tmp/profile-landscape.json /tmp/adbd.log /tmp/.X11-unix/X99 /tmp/.X99-lock
}

stop_phone
start_phone
stop_phone

find "${APP_ROOTS[@]}" -xdev -type f -print0 2>/dev/null | xargs -0 touch -a -h -d @0
sync
echo 3 > /proc/sys/vm/drop_caches
start_phone
# What the start read, less the app itself and its data (a phone has its own)
# and these tools.
/usr/bin/python3 "$here/pagemap.py" / |
  awk -v me="$here/warm.sh" -v map="$here/pagemap.py" \
    '$4 != me && $4 != map && $4 !~ "^(/home/phone/\\.apksim/run/|/app/app\\.apk$|/app/parts/|/app/samples/|/var/)" { print $2, $3, $4 }' \
  > /app/prefetch.list.new
mv /app/prefetch.list.new /app/prefetch.list
stop_phone
echo "warm: $(awk '{ s += $2 } END { printf "%.0f MB in %d runs", s / 1e6, NR }' /app/prefetch.list) in /app/prefetch.list;" \
  "caches $(du -sh /home/phone/.apksim/cache | cut -f1)"
