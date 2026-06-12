#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-$(pwd)}"
APP_NAME="${APP_NAME:-mushbot}"

cd "$APP_DIR"

if [[ ! -f src/bot.py ]]; then
    echo "src/bot.py was not found in $APP_DIR"
    exit 1
fi

if [[ ! -f .env ]]; then
    echo "Warning: .env was not found in $APP_DIR. DISCORD_TOKEN and other secrets must exist on the VPS."
fi

if ! command -v pm2 >/dev/null 2>&1; then
    echo "pm2 is not installed. Run ./install.sh on the VPS first."
    exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "Warning: ffmpeg is not installed. Voice and media features may fail."
fi

if [[ -n "${PYTHON_BIN:-}" ]]; then
    python_bin="$PYTHON_BIN"
elif command -v python3.12 >/dev/null 2>&1; then
    python_bin="python3.12"
elif command -v python3.11 >/dev/null 2>&1; then
    python_bin="python3.11"
elif command -v python3.10 >/dev/null 2>&1; then
    python_bin="python3.10"
elif command -v python3 >/dev/null 2>&1; then
    python_bin="python3"
else
    echo "Python 3.10 or newer is required."
    exit 1
fi

mkdir -p data

"$python_bin" -m venv .venv
. .venv/bin/activate

python -m pip install --upgrade pip setuptools wheel
python -m pip install -r src/requirements.txt

if pm2 describe "$APP_NAME" >/dev/null 2>&1; then
    pm2 restart "$APP_NAME" --update-env
else
    pm2 start src/bot.py --name "$APP_NAME" --interpreter "$APP_DIR/.venv/bin/python"
fi

pm2 save
pm2 status "$APP_NAME"
