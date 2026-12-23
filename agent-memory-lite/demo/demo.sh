#!/usr/bin/env bash
# Reproducible CLI demo using real command output.
# Usage: bash demo/demo.sh
#        bash demo/demo.sh > demo/transcript.txt
#        python3 demo/render_svg.py demo/transcript.txt
set -euo pipefail

cd "$(dirname "$0")/.."

DEMO_DIR="$(mktemp -d)"
trap 'rm -rf "$DEMO_DIR"' EXIT
export AGENT_MEMORY_DB="$DEMO_DIR/memory.sqlite3"

printf '\n$ %s\n' 'python3 agent_memory_lite.py remember "用户喜欢喝绿茶，尤其是龙井" --tags 偏好,饮食 --topic 饮食 --importance 4'
python3 agent_memory_lite.py remember "用户喜欢喝绿茶，尤其是龙井" --tags 偏好,饮食 --topic 饮食 --importance 4

printf '\n$ %s\n' 'python3 agent_memory_lite.py recall "喜欢喝什么茶" --limit 3'
python3 agent_memory_lite.py recall "喜欢喝什么茶" --limit 3

printf '\n$ %s\n' 'python3 agent_memory_lite.py context "绿茶" --max-chars 200'
python3 agent_memory_lite.py context "绿茶" --max-chars 200

printf '\n$ %s\n' 'python3 agent_memory_lite.py stats'
python3 agent_memory_lite.py stats
