#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "Usage: $0 <recording_path> <out_transcript.md> [--model small|medium|large-v3] [--device auto|mps|cuda|cpu]" >&2
  exit 1
fi

D="$(cd "$(dirname "$0")" && pwd -P)"
V="$D/../.venv"
SENTINEL="$V/.installed"

if [ ! -x "$V/bin/python" ] || [ ! -f "$SENTINEL" ]; then
  TMP_V="${V}.tmp.$$"
  cleanup_tmp() {
    rm -rf "$TMP_V"
  }
  trap cleanup_tmp EXIT INT TERM
  rm -rf "$TMP_V"
  python3 -m venv "$TMP_V"
  "$TMP_V/bin/pip" install -q --upgrade pip
  "$TMP_V/bin/pip" install -q "faster-whisper>=1.1.0,<2.0.0" "numpy>=1.26.0,<3.0.0"
  touch "$TMP_V/.installed"
  rm -rf "$V"
  mv "$TMP_V" "$V"
  trap - EXIT INT TERM
fi

exec "$V/bin/python" "$D/transcribe.py" "$@"
