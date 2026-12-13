#!/bin/sh
# organizer-ultra one-line installer for macOS / Linux:
#   curl -fsSL https://raw.githubusercontent.com/Paradox-ultra/organizer-ultra/main/install.sh | sh
set -e
REPO="https://github.com/Paradox-ultra/organizer-ultra.git"
DIR="$HOME/.organizer-ultra/src"

PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 8))'; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "organizer-ultra needs Python 3.8+ (python3)." >&2; exit 1; }
command -v git >/dev/null 2>&1 || { echo "organizer-ultra needs git." >&2; exit 1; }

# Running from inside a checkout? Use it. Otherwise fetch a fresh copy.
HERE="$(cd "$(dirname "$0")" 2>/dev/null && pwd || echo "")"
if [ -n "$HERE" ] && [ -f "$HERE/install.py" ]; then
  SRC="$HERE"
else
  rm -rf "$DIR"
  git clone --depth 1 --quiet "$REPO" "$DIR"
  SRC="$DIR"
fi
exec "$PY" "$SRC/install.py" "$@"
