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
sudo apt install -y python3 python3-pip python3-venv python3-dev build-essential libffi-dev

# --- Install voice/media deps (FFmpeg + Opus) ---
echo "🎵 Installing FFmpeg and Opus..."
sudo apt install -y ffmpeg libopus0 libopus-dev

# --- Install git (optional) ---
sudo apt install -y git

# --- Create virtual environment ---
echo "📦 Creating Python virtual environment..."
python3 -m venv venv
source venv/bin/activate

# --- Install Python dependencies ---
echo "📦 Installing Python dependencies from requirements.txt..."
venv/bin/python -m pip install -U pip
venv/bin/python -m pip install -r src/requirements.txt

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
echo "1. Put your bot code in this VPS directory."
echo "2. Edit your bot to run with: python3 bot.py"
echo "3. Start bot with PM2:"
echo ""
echo "   pm2 start venv/bin/python --name mybot -- bot.py"
echo ""
echo "4. Save PM2 startup:"
echo ""
echo "   pm2 save"
echo ""
echo "Your bot will now auto-start on reboot!"
echo "========================================"
