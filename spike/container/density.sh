#!/usr/bin/env bash
# How many players fit on this box: start N session containers at once (each is
# Xvfb + the app in a window + ffmpeg H.264 capture), sample CPU and memory with
# podman stats while they run, then report each one's frame rates.
#   density.sh N SECONDS APK [apksim extras...]
#   CPUS=2 density.sh ...     cap each container at 2 cores, like a small cloud box
set -uo pipefail
n=$1; secs=$2; apk=$3; shift 3
here=$(cd "$(dirname "$0")" && pwd)
spike=$(dirname "$here")
mkdir -p "$here/out"

for i in $(seq 1 "$n"); do
  podman rm -f "dens$i" >/dev/null 2>&1
  podman run -d --name "dens$i" \
    -v "$HOME/.local/bin/android:/opt/android-cli/android:ro" \
    -v "$HOME/.android/cli:/root/.android/cli:O" \
    -v "$HOME/.android/bin:/root/.android/bin:O" \
    -v "$spike:/spike" \
    ${CPUS:+--cpus $CPUS} ${RENDERER:+-e RENDERER=$RENDERER} ${LP_NUM_THREADS:+-e LP_NUM_THREADS=$LP_NUM_THREADS} \
    apk-stream-spike bash /spike/container/session.sh "$apk" "$secs" "$@" >/dev/null
done

# wait until every session is recording, then sample halfway through
for i in $(seq 1 "$n"); do
  until podman logs "dens$i" 2>/dev/null | grep -q READY; do sleep 1; done
done
sleep 3
# machine-wide CPU from /proc/stat over a window, minus nothing: run this on an
# otherwise quiet box. Reported in cores (100% = one core).
read -r _ u1 n1 s1 i1 w1 q1 sq1 st1 _ < /proc/stat
sleep $((secs / 2))
read -r _ u2 n2 s2 i2 w2 q2 sq2 st2 _ < /proc/stat
busy=$(( (u2+n2+s2+q2+sq2+st2) - (u1+n1+s1+q1+sq1+st1) )); idle=$(( (i2+w2) - (i1+w1) ))
ncpu=$(nproc)
awk -v b=$busy -v i=$idle -v c=$ncpu -v n=$n 'BEGIN {used=b/(b+i)*c; printf "MACHINE busy %.1f of %d cores with %d sessions = %.2f cores each\n", used, c, n, used/n}'
podman stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' $(seq -f 'dens%g' 1 "$n") \
  | sort -V | tee "$here/out/stats-$n.txt"
awk '{gsub("%","",$2); c+=$2} END {printf "TOTAL cpu %.0f%% of one core across %d sessions = %.0f%% each\n", c, NR, c/NR}' "$here/out/stats-$n.txt"

for i in $(seq 1 "$n"); do
  podman wait "dens$i" >/dev/null 2>&1
  echo "dens$i $(podman logs "dens$i" 2>/dev/null | grep -E 'RESULT|CRASH' | tr '\n' ' ')"
  podman rm "dens$i" >/dev/null
done
