#!/usr/bin/env bash
# Inside the container: run an APK with a real window on Xvfb, record the
# display with ffmpeg, and measure both sides.
#   window-test.sh APK [RENDERER] [SECONDS]
set -uo pipefail
apk=$1; renderer=${2:-auto}; secs=${3:-10}
W=540; H=1200

Xvfb :99 -screen 0 ${W}x${H}x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
sleep 1
export DISPLAY=:99

android --no-metrics apksim -- "$apk" --window --scale 1 --renderer "$renderer" \
  --audio null --profile /spike/profiles/stream.json --timeout $((secs + 15)) --instance w1 \
  >/tmp/w1.log 2>/tmp/w1.err &
for _ in $(seq 1 40); do sleep 0.5; [ -S /root/.apksim/run/w1/control.sock ] && break; done
sleep 4

grep -E 'renderer=|SPIN.*renderer' /tmp/w1.log /tmp/w1.err | sed 's/.*\(DROIDSIM-RUN\|SPIN\)/\1/' | cut -c1-120
xwininfo -root -tree | grep -E '[0-9]+x[0-9]+\+' | head -3

cd /spike
python3 capture.py :99 ${W}x${H} "$secs" 30 /spike/container/out/w1.ts &
cap=$!
sleep 2
python3 measure.py $((secs - 4))
wait $cap
grep SPIN /tmp/w1.err | tail -2 | sed 's/.*SPIN/SPIN/'
ffmpeg -hide_banner -loglevel error -sseof -1 -i /spike/container/out/w1.ts -frames:v 1 -y /spike/container/out/w1-last.png
echo "last frame: /spike/container/out/w1-last.png"
