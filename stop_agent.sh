#!/usr/bin/env zsh
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -f .state/agent.pid ]]; then
  echo "No pid file found. The Gmail Codex agent may not be running."
  exit 0
fi

pid="$(cat .state/agent.pid)"
if kill -0 "$pid" 2>/dev/null; then
  kill "$pid"
  echo "Stopped Gmail Codex agent: pid $pid"
else
  echo "Pid $pid is not running."
fi

rm -f .state/agent.pid
