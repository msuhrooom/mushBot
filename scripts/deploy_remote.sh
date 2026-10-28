#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-$(pwd)}"
APP_NAME="${APP_NAME:-mushbot}"

cd "$APP_DIR"

run_as_root() {
    if [[ "$(id -u)" == "0" ]]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1; then
        sudo -n "$@"
    else
        echo "Need root or passwordless sudo to install missing VPS packages."
        exit 1
    fi
}

install_apt_packages() {
    if ! command -v apt-get >/dev/null 2>&1; then
        echo "Missing required packages and apt-get is unavailable. Install them manually."
        exit 1
    fi
    run_as_root apt-get update
    run_as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y "$@"
}

ensure_command() {
    local command_name="$1"
    local package_name="$2"

    if ! command -v "$command_name" >/dev/null 2>&1; then
        echo "$command_name is not installed. Installing $package_name..."
        install_apt_packages "$package_name"
    fi
}

ensure_vosk_model() {
    local model_name="$1"
    local model_url="$2"
    local model_dir="models/$model_name"
    local tmp_dir="models/.${model_name}.tmp"
    local zip_path="models/${model_name}.zip"

    if [[ -f "$model_dir/am/final.mdl" ]]; then
        echo "Vosk model $model_name already installed"
        return
    fi

    echo "Installing Vosk model $model_name..."
    ensure_command curl curl
    ensure_command unzip unzip

    rm -rf "$tmp_dir"
    mkdir -p models "$tmp_dir"

    curl -L --fail --retry 3 --output "$zip_path" "$model_url"
    unzip -q -o "$zip_path" -d "$tmp_dir"

    if [[ ! -f "$tmp_dir/$model_name/am/final.mdl" ]]; then
        echo "Downloaded Vosk model $model_name did not contain expected files"
        exit 1
    fi

    rm -rf "$model_dir"
    mv "$tmp_dir/$model_name" "$model_dir"
    rm -rf "$tmp_dir" "$zip_path"
}

if [[ ! -f src/bot.py ]]; then
    echo "src/bot.py was not found in $APP_DIR"
    exit 1
fi

if [[ ! -f .env ]]; then
    echo "Warning: .env was not found in $APP_DIR. The bot must get DISCORD_TOKEN from the VPS environment or it will fail."
fi

if ! command -v pm2 >/dev/null 2>&1; then
    echo "pm2 is not installed. Installing nodejs, npm, and pm2..."
    install_apt_packages nodejs npm
    run_as_root npm install -g pm2
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "ffmpeg is not installed. Installing voice/media packages..."
    install_apt_packages ffmpeg libopus0 libopus-dev
fi

ensure_vosk_model \
    "vosk-model-small-en-us-0.15" \
    "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
ensure_vosk_model \
    "vosk-model-small-cn-0.22" \
    "https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip"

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
    pm2 start src/bot.py \
        --name "$APP_NAME" \
        --interpreter "$APP_DIR/.venv/bin/python" \
        --cwd "$APP_DIR"
fi

pm2 save

# Loading the speech models takes several seconds. Wait long enough to catch a
# startup crash instead of accepting PM2's brief "online" state between restarts.
sleep 15
health="$(pm2 jlist | APP_NAME="$APP_NAME" python -c '
import json, os, sys, time
apps = json.load(sys.stdin)
app = next((item for item in apps if item.get("name") == os.environ["APP_NAME"]), None)
if not app:
    print("missing 0")
else:
    env = app.get("pm2_env", {})
    uptime_ms = max(0, int(time.time() * 1000) - int(env.get("pm_uptime", 0)))
    print(env.get("status", "missing"), uptime_ms)
')"
read -r status uptime_ms <<<"$health"

if [[ "$status" != "online" || "$uptime_ms" -lt 12000 ]]; then
    echo "PM2 app '$APP_NAME' failed its stability check. Status: $status, uptime: ${uptime_ms}ms"
    pm2 logs "$APP_NAME" --lines 120 --nostream || true
    exit 1
fi

pm2 status "$APP_NAME"
