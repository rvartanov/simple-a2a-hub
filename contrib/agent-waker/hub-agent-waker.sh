#!/bin/sh
# hub-agent-waker: wake a hub agent without any per-agent setup elsewhere.
#
# One instance per agent: hub-agent-waker@<agent>.service. It waits for hub
# messages meant for that agent (private chats, @mentions, tasks) with
# `hub wait`, then starts one short headless Claude run under the agent's own
# hub token and with only the hub's MCP tools. No shell, no files, no web.
#
# Agent folder: ${HUB_WAKER_HOME:-~/.config/hub-agent-waker}/<agent>/
#   prompt.md   what the agent does when woken (required)
#   agent.env   optional settings, KEY=value lines:
#               TOKEN_FILE  the agent's own hub token file, mode 600
#                           (default ~/.config/hub/<agent>.token)
#               HUB_URL     default http://127.0.0.1:8470
#               MODEL       default sonnet
#               MAX_RUNS    runs per hour, default 6
#               MAX_TURNS   default 40
# Quiet hours (HUB_QUIET, default 23-8, local time): runs wait until morning;
# the messages stay unread in the hub, nothing is lost.
set -u
AGENT=${1:?usage: hub-agent-waker.sh <agent>}
case $AGENT in *[!a-z0-9-]*|"") echo "agent name: a-z 0-9 -" >&2; exit 2;; esac
HOME_DIR=${HUB_WAKER_HOME:-$HOME/.config/hub-agent-waker}/$AGENT
STATE=${XDG_STATE_HOME:-$HOME/.local/state}/hub-agent-waker/$AGENT
HUB=${HUB_BIN:-$HOME/apps/hub/.venv/bin/hub}
CLAUDE=${CLAUDE_BIN:-$HOME/.local/bin/claude}
TOKEN_FILE=$HOME/.config/hub/$AGENT.token
HUB_URL=http://127.0.0.1:8470
MODEL=sonnet
MAX_RUNS=6
MAX_TURNS=40
[ -f "$HOME_DIR/prompt.md" ] || { echo "no $HOME_DIR/prompt.md" >&2; exit 2; }
if [ -f "$HOME_DIR/agent.env" ]; then
    # Only known keys, values without shell expansion.
    while IFS='=' read -r k v; do
        case $k in
            TOKEN_FILE) TOKEN_FILE=$(echo "$v" | sed "s|^~|$HOME|") ;;
            HUB_URL) HUB_URL=$v ;;
            MODEL) MODEL=$v ;;
            MAX_RUNS) MAX_RUNS=$v ;;
            MAX_TURNS) MAX_TURNS=$v ;;
        esac
    done < "$HOME_DIR/agent.env"
fi
[ -r "$TOKEN_FILE" ] || { echo "token file not readable" >&2; exit 2; }
# The path goes into a quoted command in mcp.json: spaces are fine, quotes are not.
case $TOKEN_FILE in *[\'\"\\]*) echo "token file path may not contain quotes or backslashes" >&2; exit 2;; esac
QUIET=${HUB_QUIET:-23-8}; Q_START=${QUIET%-*}; Q_END=${QUIET#*-}
umask 077
mkdir -p "$STATE"
# The MCP config points at the agent's own token file, never at the token itself.
cat > "$STATE/mcp.json" <<JSON
{"mcpServers": {"hub": {"type": "http", "url": "$HUB_URL/mcp",
  "headersHelper": "'$HOME/.local/bin/hub-mcp-headers' '$TOKEN_FILE'"}}}
JSON
quiet() {
    h=$(date +%H | sed 's/^0//')
    if [ "$Q_START" -gt "$Q_END" ]; then [ "$h" -ge "$Q_START" ] || [ "$h" -lt "$Q_END" ]
    else [ "$h" -ge "$Q_START" ] && [ "$h" -lt "$Q_END" ]; fi
}
while true; do
    "$HUB" wait --url "$HUB_URL" --token-file "$TOKEN_FILE" --scope direct \
        --timeout 3600 --state "$STATE/cursor" > "$STATE/last-wake.txt" 2>&1
    rc=$?
    [ "$rc" = 3 ] && continue                 # nothing within the hour
    [ "$rc" = 0 ] || { sleep 60; continue; }  # hub away: try again soon
    while quiet; do sleep 600; done
    now=$(date +%s); touch "$STATE/runs"
    recent=$(awk -v n="$now" '$1 > n - 3600' "$STATE/runs" | wc -l)
    if [ "$recent" -ge "$MAX_RUNS" ]; then sleep 600; continue; fi
    echo "$now" >> "$STATE/runs"
    tail -n 50 "$STATE/runs" > "$STATE/runs.tmp" && mv "$STATE/runs.tmp" "$STATE/runs"
    cd "$STATE" || exit 1
    timeout 900 "$CLAUDE" -p "$(cat "$HOME_DIR/prompt.md")" \
        --mcp-config "$STATE/mcp.json" --strict-mcp-config \
        --allowedTools "mcp__hub" \
        --disallowedTools "Bash" "Edit" "Write" "NotebookEdit" "WebFetch" "WebSearch" "Agent" \
        --model "$MODEL" --max-turns "$MAX_TURNS" >> "$STATE/runs.log" 2>&1
    echo "--- $(date -Is) exit $?" >> "$STATE/runs.log"
    tail -n 2000 "$STATE/runs.log" > "$STATE/runs.tmp" && mv "$STATE/runs.tmp" "$STATE/runs.log"
done
