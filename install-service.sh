#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_DIR="$HOME/.config/systemd/user"
SERVICE_FILE="$SERVICE_DIR/crypto-spot-bot.service"

if [ ! -f "$ROOT_DIR/backend/.env" ]; then
  cp "$ROOT_DIR/backend/.env.example" "$ROOT_DIR/backend/.env"
fi

echo "[build] Building frontend production bundle..."
(cd "$ROOT_DIR/frontend" && npm run build)

mkdir -p "$SERVICE_DIR"
cp "$ROOT_DIR/deploy/crypto-spot-bot.service" "$SERVICE_FILE"

systemctl --user daemon-reload
systemctl --user enable crypto-spot-bot.service

echo ""
echo "Service berhasil dipasang di: $SERVICE_FILE"
echo "Catatan: Jika ./start.sh masih berjalan, hentikan dulu (Ctrl+C), lalu jalankan:"
echo "  systemctl --user start crypto-spot-bot.service"
echo "  systemctl --user status crypto-spot-bot.service"
echo ""
echo "Setelah aktif, buka UI Linux di: http://127.0.0.1:8000"
