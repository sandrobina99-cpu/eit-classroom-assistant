#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
echo "Starting EIT Classroom Assistant Gateway on 0.0.0.0:8765 ..."
exec /opt/homebrew/bin/python3 "$DIR/backend/server.py"
