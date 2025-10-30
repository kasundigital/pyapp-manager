#!/bin/bash
set -euo pipefail
APP_NAME="${1:-}"; ZIP_FILE="${2:-}"
if [[ -z "$APP_NAME" ]]; then echo "❌ Usage: deploy_python_app.sh <app_name> <zip_file>"; exit 1; fi
if [[ -z "${ZIP_FILE:-}" || ! -f "$ZIP_FILE" ]]; then echo "❌ ZIP not found: $ZIP_FILE"; exit 1; fi

PYTHON="/usr/bin/python3"
BASE_DIR="/var/www/py_apps"
APP_DIR="$BASE_DIR/$APP_NAME"
PORT_RANGE_START=5100; PORT_RANGE_END=5200
LAST_PORT_FILE="$BASE_DIR/.last_port"
TIMESTAMP="$(date +\"%Y%m%d_%H%M%S\")"
LOG_FILE="/var/log/pyapp_deploy_${APP_NAME}_${TIMESTAMP}.log"
SERVICE_NAME="pyapp_${APP_NAME}"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

mkdir -p "$(dirname "$LOG_FILE")"; exec > >(tee -a "$LOG_FILE") 2>&1

echo "🚀 Deploying app: $APP_NAME"; echo "📄 Log: $LOG_FILE"
command -v unzip >/dev/null || { echo "📦 Installing unzip"; apt-get update -y && apt-get install -y unzip; }
command -v ss >/dev/null || { echo "📦 Installing iproute2 for 'ss'"; apt-get update -y && apt-get install -y iproute2; }

mkdir -p "$APP_DIR"
find "$APP_DIR" -mindepth 1 -maxdepth 1 -type f -delete || true
unzip -q "$ZIP_FILE" -d "$APP_DIR"

TOPDIRS=$(find "$APP_DIR" -mindepth 1 -maxdepth 1 -type d | wc -l || true)
TOPFILES=$(find "$APP_DIR" -mindepth 1 -maxdepth 1 -type f | wc -l || true)
if [[ "$TOPDIRS" -eq 1 && "$TOPFILES" -eq 0 ]]; then
  INNER_DIR="$(find "$APP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n1)"
  shopt -s dotglob; mv "$INNER_DIR"/* "$APP_DIR"/; rmdir "$INNER_DIR"; shopt -u dotglob
fi

cd "$APP_DIR"
if [[ -f "requirements.txt" ]]; then
  echo "📚 Installing dependencies from requirements.txt"
  "$PYTHON" -m pip install --upgrade pip || true
  "$PYTHON" -m pip install -r requirements.txt
else
  echo "ℹ️ No requirements.txt, skipping deps"
fi

if [[ -f "app.py" ]]; then MAIN_BASENAME="app.py"
elif [[ -f "main.py" ]]; then MAIN_BASENAME="main.py"
else MAIN_BASENAME="$(find "$APP_DIR" -maxdepth 1 -name "*.py" | head -n1 | xargs -r -n1 basename)"
fi
[[ -z "${MAIN_BASENAME:-}" ]] && { echo "❌ No Python file found"; exit 1; }
echo "🧭 Entry point: $MAIN_BASENAME"

is_port_free(){ local p="$1"; ss -ltn "( sport = :$p )" | grep -q ":$p" && return 1 || return 0; }
START_PORT=$PORT_RANGE_START; [[ -f "$LAST_PORT_FILE" ]] && START_PORT=$(( $(cat "$LAST_PORT_FILE") + 1 ))
(( START_PORT > PORT_RANGE_END )) && START_PORT=$PORT_RANGE_START
PORT=""
for ((p=$START_PORT; p<=$PORT_RANGE_END; p++)); do is_port_free "$p" && { PORT="$p"; break; }; done
if [[ -z "$PORT" ]]; then for ((p=$PORT_RANGE_START; p<START_PORT; p++)); do is_port_free "$p" && { PORT="$p"; break; }; done; fi
[[ -z "$PORT" ]] && { echo "❌ No free port in $PORT_RANGE_START–$PORT_RANGE_END"; exit 1; }
echo "$PORT" > "$LAST_PORT_FILE"; echo "✅ Assigned port: $PORT"

chown -R www-data:www-data "$APP_DIR" || true

cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=Python App - $APP_NAME
After=network.target

[Service]
WorkingDirectory=$APP_DIR
ExecStart=$PYTHON $APP_DIR/$MAIN_BASENAME --port $PORT
Restart=always
User=www-data
Environment=PYTHONUNBUFFERED=1
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || true
systemctl restart "$SERVICE_NAME"

echo "✅ Deployment complete!"
echo "🔌 Service: $SERVICE_NAME"
echo "🌐 Access your app at: http://$(hostname -I 2>/dev/null | awk '{print $1}'):$PORT"
