#!/bin/sh
set -eu

APP_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
HOST="${HOST:-127.0.0.1}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "python3 was not found. Install Python 3.9 or newer, then run this script again." >&2
  exit 1
fi

if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "Python 3.9 or newer is required." >&2
  "$PYTHON_BIN" --version >&2 || true
  exit 1
fi

find_mtr() {
  if command -v mtr >/dev/null 2>&1; then
    command -v mtr
    return 0
  fi
  for candidate in /opt/homebrew/sbin/mtr /usr/local/sbin/mtr /opt/homebrew/bin/mtr /usr/local/bin/mtr; do
    if [ -x "$candidate" ]; then
      echo "$candidate"
      return 0
    fi
  done
  return 1
}

print_mtr_install_commands() {
  USER_SHELL="${SHELL:-unknown}"
  SHELL_NAME="${USER_SHELL##*/}"

  echo "Detected shell: $USER_SHELL" >&2
  echo >&2
  echo "Install it before running diagnostics:" >&2
  echo >&2

  case "$SHELL_NAME" in
    zsh)
      cat >&2 <<'EOF'
  echo "$SHELL"
  brew install mtr
  echo 'export PATH="/opt/homebrew/sbin:/usr/local/sbin:$PATH"' >> ~/.zshrc
  source ~/.zshrc
EOF
      ;;
    bash)
      cat >&2 <<'EOF'
  echo "$SHELL"
  brew install mtr
  if [ "$(uname)" = "Darwin" ]; then PROFILE="$HOME/.bash_profile"; else PROFILE="$HOME/.bashrc"; fi
  echo 'export PATH="/opt/homebrew/sbin:/usr/local/sbin:$PATH"' >> "$PROFILE"
  . "$PROFILE"
EOF
      ;;
    fish)
      cat >&2 <<'EOF'
  echo "$SHELL"
  brew install mtr
  fish_add_path /opt/homebrew/sbin /usr/local/sbin
EOF
      ;;
    csh|tcsh)
      cat >&2 <<'EOF'
  echo "$SHELL"
  brew install mtr
  echo 'setenv PATH /opt/homebrew/sbin:/usr/local/sbin:$PATH' >> ~/.cshrc
  source ~/.cshrc
EOF
      ;;
    *)
      cat >&2 <<'EOF'
  echo "$SHELL"
  brew install mtr
  echo 'export PATH="/opt/homebrew/sbin:/usr/local/sbin:$PATH"' >> ~/.profile
  . ~/.profile
EOF
      ;;
  esac
}

if ! MTR_PATH="$(find_mtr)"; then
  cat >&2 <<'EOF'
mtr is not installed or not visible in PATH.
EOF
  print_mtr_install_commands
  cat >&2 <<'EOF'
The web app will open, but Start diagnostics will remain blocked until mtr is installed.
EOF
else
  echo "mtr found: $MTR_PATH"
fi

if [ -z "${PORT:-}" ]; then
  PORT="$("$PYTHON_BIN" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
fi

URL="http://$HOST:$PORT/"

(
  sleep 1
  if command -v open >/dev/null 2>&1; then
    if ! open -a "Google Chrome" "$URL" >/dev/null 2>&1; then
      open "$URL"
    fi
  fi
) &

echo "Opening $URL"
echo "Press Ctrl-C in this terminal to stop the local server."
exec "$PYTHON_BIN" "$APP_DIR/app.py" --host "$HOST" --port "$PORT"
