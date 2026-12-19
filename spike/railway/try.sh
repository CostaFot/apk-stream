#!/usr/bin/env bash
# Starts a phone on the staging front door, for testing a change end to end
# before it goes to main, and prints the page that shows it.
#
#   spike/railway/try.sh APP.apk            an APK or a split set (.apkm, .xapk, .apks)
#   spike/railway/try.sh --sample ID        one of the front door's samples (SAMPLES in frontdoor.py):
#                                           notaphone (one APK) or notaphone-split (a split set,
#                                           hidden from the page)
#
# Reads STAGING_URL and FRONTDOOR_PASSWORD from .env.staging at the repo root
# (gitignored; the staging test password, never production's). The phone
# lives while a page polls it: open the printed /s/<id> page, which frames the
# player and keeps it alive, or it stops after IDLE_SECONDS (90).
set -euo pipefail
cd "$(dirname "$0")/../.."
set -a; . ./.env.staging; set +a
enc() { python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"; }

headers=(-H "X-Password: $(enc "$FRONTDOOR_PASSWORD")")
if [ "${1:-}" = --sample ]; then
  headers+=(-H "X-Sample: ${2:?which sample}")
  body=()
else
  apk=${1:?usage: try.sh APP.apk | --sample ID}
  headers+=(-H "X-Filename: $(enc "$(basename "$apk")")" -H "Content-Type: application/octet-stream")
  body=(--data-binary "@$apk")
fi

out=$(curl -sS -X POST "$STAGING_URL/api/sessions" "${headers[@]}" "${body[@]}")
id=$(python3 -c 'import json, sys; d = json.loads(sys.argv[1]); print(d.get("id") or "")' "$out")
[ -n "$id" ] || { echo "try: the front door said: $out" >&2; exit 1; }

# Follow it to ready (or failed), printing each step as the page would.
shown=0
while :; do
  s=$(curl -sS "$STAGING_URL/api/sessions/$id")
  read -r state shown < <(python3 -c '
import json, sys
s, shown = json.loads(sys.argv[1]), int(sys.argv[2])
for st in s.get("steps", [])[shown:]:
    print("+{:5.1f}s  {:6}  {}".format(st["t"], st["name"], st["detail"]), file=sys.stderr)
print(s["state"], len(s.get("steps", [])))' "$s" "$shown")
  [ "$state" = starting ] || break
  sleep 1
done
echo "$state: $STAGING_URL/s/$id"
echo "end it: curl -sS -X POST $STAGING_URL/api/sessions/$id/end"
[ "$state" = ready ]
