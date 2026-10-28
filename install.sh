#!/bin/bash
set -euo pipefail

echo "========================================"
echo "🚀 Starting Discord Bot VPS Setup"
echo "========================================"

# --- Update system ---
echo "🔧 Updating system packages..."
sudo apt update && sudo apt upgrade -y

# --- Install Python & pip ---
echo "🐍 Installing Python + pip..."
sudo apt install -y python3 python3-pip python3-venv python3-dev build-essential libffi-dev rsync

# --- Install voice/media deps (FFmpeg + Opus) ---
echo "🎵 Installing FFmpeg and Opus..."
sudo apt install -y ffmpeg libopus0 libopus-dev

# --- Install git (optional) ---
sudo apt install -y git

# --- Install PM2 ---
echo "🛠 Installing PM2 (Node.js required)..."
sudo apt install -y nodejs npm
sudo npm install -g pm2

# --- PM2 setup ---
echo "⚙ Configuring PM2 startup service..."
pm2 startup systemd -u $USER --hp $HOME

echo "========================================"
echo "🚀 Setup Complete!"
echo "========================================"
echo "Next steps:"
echo "1. Put your .env file in /home/$USER/mushBot/.env once, or export the env vars on the VPS."
echo "2. Start bot with:"
echo ""
echo "   bash scripts/deploy_remote.sh"
echo ""
echo "GitHub Actions will restart the PM2 bot on each deployment."
echo "========================================"
