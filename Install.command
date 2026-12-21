#!/bin/bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
  echo "Installing Apple's Command Line Tools (Git, Swift and Python). Finish the system dialog, then run this installer again."
  /usr/bin/xcode-select --install
  exit 2
fi
PYTHON="$(command -v python3 || true)"
if [ -z "$PYTHON" ]; then
  echo "Python 3.9 or newer is required. Install it from https://www.python.org/downloads/macos/ and rerun." >&2
  exit 1
fi
"$PYTHON" -c 'import sys; assert sys.version_info >= (3, 9), "Python 3.9 or newer is required"'
exec "$PYTHON" "$HERE/installer.py" "$@"
