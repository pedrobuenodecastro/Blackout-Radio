#!/bin/bash
cd "$(dirname "$0")" || exit 1
[ -x .venv/bin/python ] || { echo "Run this first:  bash install.sh"; exit 1; }
# keep the Mac awake while the radio runs
if command -v caffeinate >/dev/null; then exec caffeinate -i .venv/bin/python -m blackout "$@"; fi
exec .venv/bin/python -m blackout "$@"
