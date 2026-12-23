#!/usr/bin/env bash
# Reproducible CLI demo using real command output.
# Usage: bash demo/demo.sh
#        bash demo/demo.sh > demo/transcript.txt
#        python3 demo/render_svg.py demo/transcript.txt
set -euo pipefail

cd "$(dirname "$0")/.."

printf '\n$ %s\n' 'python3 spanpaw_lite.py --root demo/sample search "MCP" --max-results 2'
python3 spanpaw_lite.py --root demo/sample search "MCP" --max-results 2

printf '\n$ %s\n' 'python3 spanpaw_lite.py --root demo/sample outline notes.md'
python3 spanpaw_lite.py --root demo/sample outline notes.md

printf '\n$ %s\n' 'python3 spanpaw_lite.py --root demo/sample read notes.md --max-chars 40'
python3 spanpaw_lite.py --root demo/sample read notes.md --max-chars 40
