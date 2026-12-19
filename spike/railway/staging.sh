#!/usr/bin/env bash
# Switches the staging front door on while we work on it, and off after, so
# its URL serves nothing the rest of the time. Off keeps everything else: the service's settings and password,
# the domain, the staging branch and staging's phone checkpoint.
#
#   spike/railway/staging.sh up       deploy the staging branch's latest commit, wait until it serves
#   spike/railway/staging.sh down     remove the deployment and any phones left in staging
#   spike/railway/staging.sh status
#
# A push to staging that changes frontdoor/ deploys it too, so it is up after
# one of those whatever it was before: take it down again when done.
# Reads STAGING_URL from .env.staging at the repo root (gitignored).
set -euo pipefail
cd "$(dirname "$0")/../.."
P=(-p "${RAILWAY_PROJECT:-c10f0f4e-758b-45ff-b493-8bd29fa8ff36}" -e staging)
set -a; . ./.env.staging; set +a
URL=$STAGING_URL
q() { grep -v '^Warning: Railway' || true; }

latest() {  # "ID STATUS" of the newest deployment (a push that skipped frontdoor/ leaves a SKIPPED one)
  railway deployment list -s frontdoor "${P[@]}" --json 2>/dev/null | python3 -c '
import json, sys
d = json.load(sys.stdin)
d = [x for x in (d if isinstance(d, list) else d.get("deployments", [])) if x["status"] != "SKIPPED"]
print(*(d[0]["id"], d[0]["status"]) if d else ("-", "NONE"))'
}

case "${1:-status}" in
  up)
    read -r before _ < <(latest)
    railway redeploy --from-source -s frontdoor "${P[@]}" -y 2>&1 | q
    st=NONE
    for _ in $(seq 1 60); do
      read -r id st < <(latest)
      if [ "$id" != "$before" ]; then
        case "$st" in
          SUCCESS) break ;;
          FAILED|CRASHED|REMOVED) echo "staging: deploy $st" >&2; exit 1 ;;
        esac
      fi
      sleep 5
    done
    [ "$st" = SUCCESS ] || { echo "staging: still $st after 5 minutes" >&2; exit 1; }
    until curl -fsS -o /dev/null "$URL/api/config"; do sleep 2; done
    echo "staging: up at $URL"
    ;;
  down)
    railway down -s frontdoor "${P[@]}" -y 2>&1 | q
    # Phones the front door started outlive it until their idle timeout.
    railway sandbox list "${P[@]}" --json 2>/dev/null |
      python3 -c 'import json, sys; [print(b["id"]) for b in json.load(sys.stdin)]' |
      while read -r id; do
        railway sandbox destroy --id "$id" "${P[@]}" </dev/null 2>&1 | q
      done
    echo "staging: down ($(curl -s -o /dev/null -w '%{http_code}' "$URL/") at $URL)"
    ;;
  status)
    echo "staging: newest deployment $(latest | cut -d' ' -f2); $URL answers $(curl -s -o /dev/null -w '%{http_code}' "$URL/api/config")"
    ;;
  *) echo "usage: staging.sh up|down|status" >&2; exit 2 ;;
esac
