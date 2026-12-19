#!/usr/bin/env bash
# Runs inside the spike container (../container): one APK in a window on Xvfb,
# as a session runs it, for SECS seconds. Writes to OUT: exit (apksim's exit
# status), out.log and err.log (its output), shot.png (the display SECS-4 s in,
# if the app was still up) and screen.txt (how much of that frame is one colour).
#   probe.sh APK OUT [SECS]          APKSIM_ARGS adds options, e.g. --anr-timeout 0
set -uo pipefail
apk=$1; out=$2; secs=${3:-30}
W=540; H=1200
mkdir -p "$out"

Xvfb :99 -screen 0 ${W}x${H}x24 -nolisten tcp >/dev/null 2>&1 &
sleep 1
# No SDL_VIDEODRIVER: it reaches the app too, and an app's own SDL (built for
# Android) then fails with "x11 not available". With only DISPLAY set, apksim
# picks X11 by itself.
export DISPLAY=:99

start=$(date +%s.%N)
android --no-metrics apksim -- "$apk" --window --scale 1 --audio null \
  --profile /spike/profiles/stream.json --timeout "$secs" --instance s ${APKSIM_ARGS:-} \
  >"$out/out.log" 2>"$out/err.log" &
pid=$!

sleep $((secs - 4))
if kill -0 $pid 2>/dev/null; then
  ffmpeg -hide_banner -loglevel error -f x11grab -draw_mouse 0 -video_size ${W}x${H} \
    -i :99 -frames:v 1 -y "$out/shot.png"
  # Share of pixels in the commonest colour, and how many colours there are,
  # on a 135x300 copy: a blank or single-colour screen is ~1.0 and a handful.
  ffmpeg -hide_banner -loglevel error -i "$out/shot.png" -vf scale=135:300:flags=neighbor \
    -f rawvideo -pix_fmt rgb24 - | python3 -c '
import sys, collections
b = sys.stdin.buffer.read()
c = collections.Counter(b[i:i+3] for i in range(0, len(b), 3))
print(f"dominant={c.most_common(1)[0][1] / (len(b) // 3):.3f} colours={len(c)}")' >"$out/screen.txt"
fi
wait $pid
code=$?
echo "$code $(awk -v s="$start" -v e="$(date +%s.%N)" 'BEGIN {printf "%.1f", e - s}')" >"$out/exit"
