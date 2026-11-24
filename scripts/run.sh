#!/bin/zsh
# Creates a durable venv on first use, then runs transcribe.py.
D="$(cd "$(dirname "$0")" && pwd)"
V="$D/../.venv"
if [ ! -x "$V/bin/python" ]; then
  python3 -m venv "$V" && "$V/bin/pip" install -q faster-whisper numpy || exit 1
fi
exec "$V/bin/python" "$D/transcribe.py" "$@"
