#!/bin/zsh
set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "Usage: $0 <recording_path> <out_transcript.md> [--model small|medium|large-v3]" >&2
  exit 1
fi

D="$(cd "$(dirname "$0")" && pwd)"
V="$D/../.venv"

if [ ! -x "$V/bin/python" ]; then
  python3 -m venv "$V"
  "$V/bin/pip" install -q --upgrade pip
  "$V/bin/pip" install -q faster-whisper numpy
fi

exec "$V/bin/python" "$D/transcribe.py" "$@"
