#!/bin/bash
set -euo pipefail

# Recreate virtualenv, install deps, and run the bot

# Check if ffmpeg is installed, if not install it
if ! command -v ffmpeg &> /dev/null; then
    echo "ffmpeg not found, installing..."
    brew install ffmpeg
else
    echo "ffmpeg already installed"
fi

python3.12 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -r src/requirements.txt
python -u src/bot.py
