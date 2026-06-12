#!/bin/bash
set -euo pipefail

# Recreate virtualenv, install deps, and run the bot

# Check if ffmpeg is installed, if not install it
if ! command -v ffmpeg &> /dev/null; then
    echo "ffmpeg not found, installing..."
    if [[ "$OSTYPE" == "linux-gnu"* ]]; then
        # Linux
        if command -v apt-get &> /dev/null; then
            sudo apt-get update && sudo apt-get install -y ffmpeg
        elif command -v yum &> /dev/null; then
            sudo yum install -y ffmpeg
        elif command -v pacman &> /dev/null; then
            sudo pacman -S --noconfirm ffmpeg
        else
            echo "Warning: Unknown Linux package manager. Please install ffmpeg manually."
        fi
    elif [[ "$OSTYPE" == "darwin"* ]]; then
        # macOS
        brew install ffmpeg
    else
        echo "Warning: Unknown OS. Please install ffmpeg manually."
    fi
else
    echo "ffmpeg already installed"
fi

# Find available Python 3 version
if command -v python3.12 &> /dev/null; then
    PYTHON=python3.12
elif command -v python3.11 &> /dev/null; then
    PYTHON=python3.11
elif command -v python3.10 &> /dev/null; then
    PYTHON=python3.10
elif command -v python3 &> /dev/null; then
    PYTHON=python3
else
    echo "Error: Python 3 not found. Please install Python 3.10 or higher."
    exit 1
fi

echo "Using $PYTHON"
$PYTHON -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -r src/requirements.txt
exec python -u src/bot.py
