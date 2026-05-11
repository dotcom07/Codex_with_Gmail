#!/usr/bin/env zsh
set -euo pipefail

cd "$(dirname "$0")"
mkdir -p .state logs

if [[ -f .state/agent.pid ]] && kill -0 "$(cat .state/agent.pid)" 2>/dev/null; then
  echo "Gmail Codex agent is already running: pid $(cat .state/agent.pid)"
  exit 0
fi

nohup python3 gmail_codex_agent.py >> logs/agent.log 2>&1 &
echo "$!" > .state/agent.pid
echo "Started Gmail Codex agent: pid $(cat .state/agent.pid)"
echo "Log: $(pwd)/logs/agent.log"
