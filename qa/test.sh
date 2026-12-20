#!/usr/bin/env bash
# One agent tests the app on one phone to one charter and writes a report
# (COS-431). The phone is already running with its app (the session image
# anywhere, a front door's phone); this needs bash, python3 and the agent.
#
#   PHONE_URL=http://127.0.0.1:8080 PHONE_TOKEN=local qa/test.sh stability
#   qa/test.sh path/to/my-charter.md
#
# The charter is a markdown file, or the name of one in qa/charters. The
# agent gets prompt.md, then INSTRUCTIONS if there is one, then the charter.
# Settings, from the environment:
#
#   INSTRUCTIONS  a file about the app, from the people who built it: what it
#             is, a test login, what to leave alone. Goes to every agent.
#   PHONE_URL, PHONE_TOKEN  the phone (http://127.0.0.1:8080, no token)
#   REPORT    where the report goes (report.json). What the agent printed is
#             kept beside it as <REPORT>.agent.out, for when there is none.
#   MINUTES   how long the agent tests (3). Its tools tell it the time used;
#             it is stopped 4 minutes past this.
#   MODEL     for the default agent (sonnet)
#   BUDGET    for the default agent, in dollars (5)
#   AGENT     the command that is the agent, run by bash in an empty folder.
#             The default is Claude Code with only the phone's tools. Any
#             other must do the same job: read the prompt, use the MCP server
#             and leave a report that follows the schema, on its stdout or in
#             $QA_REPORT. It gets:
#               QA_PROMPT  a file, the prompt and the charter
#               QA_SCHEMA  a file, the report's JSON schema
#               QA_MCP     a file, an MCP config with the phone's server
#                          ({"mcpServers": {"phone": ...}}, over stdio)
#               QA_REPORT  where it may write the report instead of printing it
#               QA_MODEL, QA_BUDGET, QA_MINUTES  the settings above
#
# The default agent signs in with ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN
# (from `claude setup-token`), or whatever Claude Code is set up for where
# this runs (Bedrock, Vertex, a gateway: its own environment variables).
#
# With GITHUB_STEP_SUMMARY set (in a workflow) the summary goes there too.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
charter=${1:?"Which charter? A file, or one of: $(cd "$here/charters" && ls | sed 's/\.md$//' | tr '\n' ' ')"}
[ -f "$charter" ] || charter="$here/charters/$charter.md"
[ -f "$charter" ] || { echo "No charter at $1 or $charter." >&2; exit 2; }
[ -z "${INSTRUCTIONS:-}" ] || [ -f "$INSTRUCTIONS" ] || { echo "No instructions at $INSTRUCTIONS." >&2; exit 2; }
name=$(basename "$charter" .md)

REPORT=${REPORT:-report.json}
case $REPORT in /*) ;; *) REPORT="$PWD/$REPORT" ;; esac
MINUTES=${MINUTES:-3}
AGENT=${AGENT:-'claude -p "$(cat "$QA_PROMPT")" --model "$QA_MODEL" --tools "" --strict-mcp-config --mcp-config "$QA_MCP" --allowedTools mcp__phone --output-format json --json-schema "$(cat "$QA_SCHEMA")" --max-budget-usd "$QA_BUDGET"'}

# An empty folder: the agent is a tester, and a repo's CLAUDE.md or AGENTS.md
# is written for someone changing the code (ours says what the Crash test is).
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export QA_PROMPT="$work/prompt.md" QA_SCHEMA="$work/schema.json" QA_MCP="$work/mcp.json" \
  QA_REPORT="$work/report.json" QA_MODEL="${MODEL:-sonnet}" QA_BUDGET="${BUDGET:-5}" QA_MINUTES="$MINUTES"

{ sed "s/{minutes}/$MINUTES/g; s/{floor}/$(( MINUTES > 1 ? MINUTES - 1 : 0 ))/g" "$here/prompt.md"
  [ -z "${INSTRUCTIONS:-}" ] || { printf '\n## About the app\n\n'; cat "$INSTRUCTIONS"; }
  printf '\n## Your charter\n\n'; cat "$charter"; } > "$QA_PROMPT"
python3 "$here/report.py" schema "$here/report.schema.json" > "$QA_SCHEMA"
SERVER="$here/../mcp/phone_mcp.py" URL="${PHONE_URL:-http://127.0.0.1:8080}" TOKEN="${PHONE_TOKEN:-}" \
  python3 -c '
import json, os
print(json.dumps({"mcpServers": {"phone": {
    "command": "python3", "args": [os.path.realpath(os.environ["SERVER"])],
    "env": {"PHONE_URL": os.environ["URL"], "PHONE_TOKEN": os.environ["TOKEN"],
            "PHONE_MINUTES": os.environ["QA_MINUTES"]}}}}))' > "$QA_MCP"

# A secret that isn't set arrives from a workflow as an empty variable, which
# Claude Code would take for a key.
[ -n "${ANTHROPIC_API_KEY:-}" ] || unset ANTHROPIC_API_KEY
[ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] || unset CLAUDE_CODE_OAUTH_TOKEN

echo "== $name: $MINUTES minutes on ${PHONE_URL:-http://127.0.0.1:8080}" >&2
SECONDS=0
code=0
(cd "$work" && timeout $(( (MINUTES + 4) * 60 )) bash -c "$AGENT" < /dev/null) > "$REPORT.agent.out" || code=$?
[ "$code" != 124 ] || echo "The agent was stopped $(( MINUTES + 4 )) minutes in." >&2
[ "$code" = 0 ] || echo "The agent ended with code $code." >&2

summary=$(python3 "$here/report.py" write "$here/report.schema.json" "$REPORT.agent.out" "$REPORT" \
  "$name" "$SECONDS" "$QA_REPORT") || exit 1
echo "$summary"
[ -z "${GITHUB_STEP_SUMMARY:-}" ] || echo "$summary" >> "$GITHUB_STEP_SUMMARY"
