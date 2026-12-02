#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if ! command -v docker >/dev/null 2>&1; then
  echo "[error] Docker belum terpasang. Install Docker Engine & Docker Compose plugin dulu."
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "[error] Docker Compose plugin belum terpasang."
  exit 1
fi

if [ ! -f "$ROOT_DIR/backend/.env" ]; then
  cp "$ROOT_DIR/backend/.env.example" "$ROOT_DIR/backend/.env"
  chmod 600 "$ROOT_DIR/backend/.env"
  echo "[init] Membuat backend/.env dari backend/.env.example"
fi

mkdir -p "$ROOT_DIR/backend/data"

CADDY_ENV="$ROOT_DIR/deploy/.env.caddy"
if [ ! -f "$CADDY_ENV" ]; then
  echo ""
  echo "=== Setup Domain HTTPS & Password Dashboard (Caddy) ==="
  read -r -p "Domain dashboard (contoh: bot.domainanda.com): " BOT_DOMAIN
  if [ -z "$BOT_DOMAIN" ]; then
    echo "[error] Domain tidak boleh kosong."
    exit 1
  fi

  read -r -p "Username login dashboard [admin]: " DASHBOARD_USER
  DASHBOARD_USER="${DASHBOARD_USER:-admin}"

  read -r -s -p "Password login dashboard (minimal 10 karakter): " RAW_PASS
  echo ""
  if [ "${#RAW_PASS}" -lt 8 ]; then
    echo "[error] Password terlalu pendek (minimal 8 karakter)."
    exit 1
  fi

  echo "[init] Meng-hash password menggunakan Caddy..."
  HASHED_PASS="$(docker run --rm caddy:2.8-alpine caddy hash-password --plaintext "$RAW_PASS")"

  cat > "$CADDY_ENV" <<EOF
BOT_DOMAIN=${BOT_DOMAIN}
DASHBOARD_USER=${DASHBOARD_USER}
DASHBOARD_PASSWORD_HASH=${HASHED_PASS}
EOF
  chmod 600 "$CADDY_ENV"
  echo "[ok] Konfigurasi tersimpan di deploy/.env.caddy (permission 600)."
else
  echo "[info] Menggunakan deploy/.env.caddy yang sudah ada."
fi

echo ""
echo "[deploy] Membangun image dan menjalankan container..."
docker compose up -d --build

echo ""
echo "========================================================"
echo "Deploy selesai! Cek status container:"
docker compose ps
echo ""
echo "Tips:"
echo "  - Lihat log bot   : docker compose logs -f bot"
echo "  - Lihat log HTTPS : docker compose logs -f caddy"
echo "  - Edit Telegram   : nano backend/.env && docker compose restart bot"
echo "========================================================"
