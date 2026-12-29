#!/usr/bin/env bash
# One-command installer for Talkdive on macOS (14.4+):
#   curl -fsSL https://raw.githubusercontent.com/GalaxyGamingFR/talkdive/main/install.sh | bash
# Or inside a cloned repo:
#   ./install.sh
set -euo pipefail

REPO_URL="https://github.com/GalaxyGamingFR/talkdive.git"
SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/HeyClaude.py" ]; then
  ROOT="$SCRIPT_DIR"
elif [ -f "./HeyClaude.py" ]; then
  ROOT="$(pwd)"
else
  if ! command -v git >/dev/null 2>&1; then
    echo "Git is required. Install Xcode Command Line Tools: xcode-select --install" >&2
    exit 1
  fi
  ROOT="$(pwd)/talkdive"
  if [ ! -d "$ROOT" ]; then
    echo "Cloning Talkdive into $ROOT ..."
    git clone "$REPO_URL" "$ROOT"
  fi
fi

cd "$ROOT"

PY=""
for cand in python3.12 python3.13 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'; then
      PY="$cand"
      break
    fi
  fi
done

if [ -z "$PY" ]; then
  echo "Python 3.12+ is required. Install with: brew install python@3.12" >&2
  exit 1
fi

echo "Using $($PY --version) ($PY)"
if [ ! -x "venv/bin/python" ]; then
  echo "Creating virtual environment..."
  "$PY" -m venv venv
fi

echo "Installing Python dependencies..."
venv/bin/python -m pip install --upgrade pip -q
venv/bin/pip install -r requirements.txt

# When piped (`curl ... | bash`), stdin is EOF; attach /dev/tty only if a controlling terminal exists.
if [ ! -t 0 ] && (: </dev/tty) 2>/dev/null; then
  venv/bin/python install.py "$@" </dev/tty
else
  venv/bin/python install.py "$@"
fi
