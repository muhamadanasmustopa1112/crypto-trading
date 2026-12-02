# Panduan Deploy VPS (CI/CD GitHub + GHCR + Nginx Existing, atau Docker + Caddy)

Cocok untuk VPS Linux Ubuntu/Debian (spek 2 vCPU / 4GB RAM sangat lega; bot hanya memakai ~150 MB RAM).

---

## Opsi A (Rekomendasi): GitHub Actions + GHCR + Akses via IP:PORT (Tanpa Subdomain)

Pola ini persis sama dengan service production lain di `/opt/*` (build dilakukan di GitHub Actions, tidak menyentuh Nginx port `80`/`443` sama sekali, dan login dashboard otomatis terlindungi **Basic Auth bawaan FastAPI**).

### 1. Push Project ke GitHub & Set GitHub Secrets
Buat repo GitHub baru (mis. `crypto-trading-bot`), lalu push dari lokal:
```bash
cd /home/anas/projects/crypto-trading-bot
git init -b main
git add .
git commit -m "chore: initial crypto spot trading bot + ci/cd"
git remote add origin git@github.com:muhamadanasmustopa1112/crypto-trading.git
git push -u origin main
```

Di GitHub repo $\rightarrow$ **Settings → Secrets and variables → Actions**, tambahkan Secrets:
- `VPS_HOST` = IP VPS Anda
- `VPS_PORT` = Port SSH VPS Anda
- `VPS_USER` = User SSH VPS Anda
- `VPS_SSH_KEY` = Private SSH key (rekomendasi) *atau* `VPS_PASSWORD`
- `GHCR_PAT` = GitHub PAT dengan scope `read:packages` (hanya perlu jika repo/package bersifat private)

### 2. Siapkan Folder `/opt/crypto-spot-bot` di VPS (Sekali Saja)
```bash
sudo mkdir -p /opt/crypto-spot-bot/data
sudo chown -R "$USER:$USER" /opt/crypto-spot-bot
# Salin docker-compose.production.yml & backend/.env.example (menjadi .env) ke /opt/crypto-spot-bot
```

Edit `/opt/crypto-spot-bot/.env` dan pastikan mengatur port & password login dashboard:
```env
BOT_PORT=18420
DASHBOARD_USER=admin
DASHBOARD_PASSWORD=GantiPasswordKuatAnda
```

Jika firewall UFW aktif, buka port `18420/tcp` saja:
```bash
sudo ufw allow 18420/tcp
```

Akses dashboard langsung di: **`http://<IP_VPS>:18420`** (browser akan otomatis meminta username & password).

Setiap `git push origin main`, GitHub Actions otomatis:
1. Menjalankan `pytest` (backend) + `npm run build` (frontend).
2. Mem-build Docker image & push ke `ghcr.io/<owner>/<repo>:latest`.
3. SSH ke VPS $\rightarrow$ `docker compose -f docker-compose.production.yml pull && up -d` $\rightarrow$ cek `http://127.0.0.1:${BOT_PORT}/api/health`.

---

## Opsi B (VPS Kosong Tanpa Nginx): Docker Compose + Caddy HTTPS

## 1. Arahkan Domain ke IP VPS
Di DNS provider domain Anda (Cloudflare, DomaiNesia, Namecheap, dll.), buat **A Record**:
- **Type:** `A`
- **Name:** `bot` (untuk `bot.domainanda.com`)
- **Value:** `<IP_PUBLIC_VPS_ANDA>`
- **Proxy (jika pakai Cloudflare):** pilih **DNS Only (awan abu-abu)** dulu saat pertama kali agar Let's Encrypt bisa menerbitkan sertifikat SSL otomatis.

---

## 2. Siapkan VPS (Docker + Firewall)
Login SSH ke VPS Ubuntu/Debian Anda, lalu jalankan:

```bash
# Install Docker Engine + Docker Compose plugin
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker "$USER"
newgrp docker

# Firewall: hanya buka SSH (22), HTTP (80), dan HTTPS (443)
# Port 8000 TIDAK perlu dibuka ke publik (terisolasi di internal Docker network)
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
```

---

## 3. Salin Project ke VPS
Dari laptop Anda, salin folder project (tanpa `.venv`, `node_modules`, dan `dist`):

```bash
rsync -avz --exclude '.venv' --exclude 'node_modules' --exclude 'frontend/dist' --exclude 'backend/data' \
  /home/anas/projects/crypto-trading-bot/ user@IP_VPS:~/crypto-trading-bot/
```

*(Opsional)* Jika ingin langsung membawa database + sesi login Antigravity OAuth dari laptop ke VPS:
```bash
scp /home/anas/projects/crypto-trading-bot/backend/data/trading_bot.db \
  user@IP_VPS:~/crypto-trading-bot/backend/data/trading_bot.db
```

---

## 4. Konfigurasi Telegram & Jalankan Deploy
Di dalam VPS:

```bash
cd ~/crypto-trading-bot

# Buat & edit backend/.env (isi TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID jika mau laporan ke HP)
cp -n backend/.env.example backend/.env
nano backend/.env

# Jalankan setup interaktif (isi domain + username/password dashboard, lalu build & start)
chmod +x deploy/init-vps.sh
./deploy/init-vps.sh
```

Tunggu ~1–2 menit untuk build pertama. Setelah selesai, buka:
`https://bot.domainanda.com` $\rightarrow$ masukkan username & password yang baru Anda buat.

---

## 5. Login Antigravity OAuth di VPS (Jika Belum Copy Database)
1. Buka `https://bot.domainanda.com` $\rightarrow$ **Settings → AI / LLM Provider**.
2. Pilih provider **Antigravity Direct (Google OAuth)** $\rightarrow$ klik **Login Google Antigravity**.
3. Login di tab Google yang terbuka. Setelah browser redirect ke `http://localhost:51121/oauth-callback?...` (halaman *cannot connect* karena bot ada di VPS—itu normal), **salin seluruh URL di address bar browser**.
4. Tempel ke kolom **Paste Callback URL (Mode VPS)** lalu klik **Selesaikan Login**.
5. Klik **Cek Daftar Model**, pilih model, aktifkan **Aktifkan AI Analyst** + **Risk Veto Gate**, lalu **Simpan Pengaturan**.
6. Aktifkan tombol **`AUTO: ON`** di header dashboard.

---

## Perintah Operasional Harian di VPS
```bash
# Cek status container
docker compose ps

# Lihat log bot live
docker compose logs -f bot

# Lihat log SSL / Caddy
docker compose logs -f caddy

# Restart setelah edit backend/.env
docker compose restart bot

# Rebuild setelah update kode
docker compose up -d --build

# Backup database SQLite
cp backend/data/trading_bot.db backend/data/trading_bot.backup.$(date +%F).db
```
