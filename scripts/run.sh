#!/bin/zsh
set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "Usage: $0 <recording_path> <out_transcript.md> [--model small|medium|large-v3]" >&2
  exit 1
fi

D="$(cd "$(dirname "$0")" && pwd)"
V="$D/../.venv"
SENTINEL="$V/.installed"

if [ ! -x "$V/bin/python" ] || [ ! -f "$SENTINEL" ]; then
  trap 'rm -rf "$V"' ERR INT TERM
  rm -rf "$V"
  python3 -m venv "$V"
  "$V/bin/pip" install -q --upgrade pip
  "$V/bin/pip" install -q "faster-whisper>=1.1.0,<2.0.0" "numpy>=1.26.0,<3.0.0"
  touch "$SENTINEL"
  trap - ERR INT TERM
fi

exec "$V/bin/python" "$D/transcribe.py" "$@"
