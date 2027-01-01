#!/bin/bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
  echo "Python 3.9 or newer is needed to uninstall." >&2
  exit 1
fi
exec python3 "$HERE/uninstaller.py" "$@"
