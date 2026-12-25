#!/usr/bin/env bash
# Amazon Linux 2023 deployment script for the Live Classroom Quiz & Q&A Platform.
# Usage: chmod +x deploy_ec2.sh && ./deploy_ec2.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "==> [1/6] Installing Python 3.12 on Amazon Linux 2023..."
sudo dnf install -y python3.12 python3.12-pip

echo "==> [2/6] Creating virtual environment (.venv) with python3.12..."
if [ ! -d ".venv" ]; then
  python3.12 -m venv .venv
fi

echo "==> [3/6] Installing Python dependencies..."
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo "==> [4/6] Checking .env configuration..."
if [ ! -f ".env" ]; then
  echo "ERROR: .env file not found in $APP_DIR."
  echo "Copy .env.example to .env and configure RDS, SECRET_KEY, and Lambda settings first."
  exit 1
fi

echo "==> [5/6] Initializing database tables..."
.venv/bin/python -c "from app import app; from models import db; app.app_context().push(); db.create_all(); print('Database schema ready.')"

echo "==> [6/6] Restarting Gunicorn detached in the background..."
if pgrep -f "gunicorn.*app:app" >/dev/null 2>&1; then
  echo "Stopping existing Gunicorn process(es)..."
  pkill -f "gunicorn.*app:app" || true
  sleep 2
fi

nohup .venv/bin/gunicorn -w 2 -b 0.0.0.0:5000 --access-logfile - --error-logfile - app:app > gunicorn.log 2>&1 < /dev/null &
GUNICORN_PID=$!
sleep 2

if ! kill -0 "$GUNICORN_PID" >/dev/null 2>&1; then
  echo "ERROR: Gunicorn failed to stay running. Recent logs:"
  tail -n 30 gunicorn.log || true
  exit 1
fi

echo "Gunicorn started (PID: $GUNICORN_PID). Logs: $APP_DIR/gunicorn.log"
if command -v curl >/dev/null 2>&1; then
  echo "Health check response:"
  curl -fsS http://127.0.0.1:5000/health && echo ""
fi
echo "Follow logs with: tail -f $APP_DIR/gunicorn.log"
