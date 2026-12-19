#!/usr/bin/env bash
# One player's whole stack inside one container: Xvfb, the app in a window on it,
# and ffmpeg recording that display to H.264 for SECONDS. Prints the app's own
# frame rate and the encoder's at the end.
#   session.sh APK SECONDS [apksim extras after --, e.g. --ei fps 30]
set -uo pipefail
apk=$1; secs=$2; shift 2
W=540; H=1200

Xvfb :99 -screen 0 ${W}x${H}x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
sleep 1
export DISPLAY=:99

android --no-metrics apksim -- "$apk" --window --scale 1 --audio null \
  --profile /spike/profiles/stream.json --timeout $((secs + 20)) --instance s \
  ${RENDERER:+--renderer $RENDERER} -- "$@" >/tmp/s.log 2>/tmp/s.err &
for _ in $(seq 1 60); do sleep 0.5; [ -S /root/.apksim/run/s/control.sock ] && break; done
sleep 3
echo "READY $(date +%s)"

ffmpeg -hide_banner -loglevel error -f x11grab -draw_mouse 0 -framerate 30 \
  -video_size ${W}x${H} -i :99 -t "$secs" \
  -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p \
  -b:v 2M -maxrate 2M -bufsize 1M -g 60 -threads 2 -f mpegts -y /tmp/s.ts
frames=$(ffprobe -v error -count_frames -select_streams v:0 -show_entries stream=nb_read_frames -of csv=p=0 /tmp/s.ts)
app_fps=$(grep -o 'fps=[0-9]*' /tmp/s.err | tail -$((secs / 2)) | cut -d= -f2 | awk '{s+=$1; n++} END {if (n) printf "%.0f", s/n; else print "?"}')
echo "RESULT encoded_fps=$(awk -v f="$frames" -v s="$secs" 'BEGIN {printf "%.1f", f/s}') app_fps=$app_fps mbit=$(awk -v b="$(stat -c %s /tmp/s.ts)" -v s="$secs" 'BEGIN {printf "%.2f", b*8/s/1e6}')"
grep -q 'FATAL\|crashed' /tmp/s.err && echo "CRASH: $(grep -m1 'FATAL' /tmp/s.err)"
exit 0
