#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/home/ubuntu/stocklab"

echo "1. Installing system packages (Python, Node.js 20, Nginx)..."
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip nginx curl git

if ! command -v node >/dev/null 2>&1 || [ "$(node -v | cut -d. -f1 | tr -d v)" -lt 18 ]; then
  curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
  sudo apt-get install -y nodejs
fi

echo "2. Setting up Python backend..."
cd "$APP_DIR/backend"
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

echo "3. Building React frontend..."
cd "$APP_DIR/frontend"
npm ci
npm run build

echo "4. Configuring systemd service and Nginx..."
sudo cp "$APP_DIR/deploy/stocklab-backend.service" /etc/systemd/system/stocklab-backend.service
sudo systemctl daemon-reload
sudo systemctl enable --now stocklab-backend

sudo cp "$APP_DIR/deploy/nginx.conf" /etc/nginx/sites-available/stocklab
sudo ln -sf /etc/nginx/sites-available/stocklab /etc/nginx/sites-enabled/stocklab
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl restart nginx

echo "Done! StockLab is now running on port 80."
