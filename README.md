# Crypto Spot Desk — Dry-Run Bot + Linux Web App

Bot simulasi (*Dry-Run / Paper Trading*) untuk **Crypto Spot** menggunakan data publik **Binance (`ccxt`)**, pelaporan **Telegram**, dan dashboard **Linux Web App (FastAPI + React/Vite)**.

Arsitektur manajemen risiko dan analisisnya mengadaptasi logika dari `tradermonty/claude-trading-skills`:
- **Crypto Regime Analyzer (`crypto-regime-analyzer`)**: Skor 0–100 dari 6 komponen (`BTC Trend`, `Alt Breadth`, `BTC Dominance`, `Perp Funding`, `Drawdown & Vol`, `30D Momentum`) $\rightarrow$ `RISK_ON` / `NEUTRAL` / `RISK_OFF`.
- **Drawdown Circuit Breaker (`drawdown-circuit-breaker`)**: Memblokir entry baru jika rugi harian (`-2%`), *losing streak* (`2x`), drawdown mingguan (`-5%`), atau bulanan (`-8%`) terlewati.
- **Position Sizer (`position-sizer`)**: Menghitung ukuran posisi berdasarkan jarak *stop-loss* dan batas risiko per transaksi (`1%` dari equity, dikurangi di kondisi `NEUTRAL`).
- **Postmortem (`signal-postmortem` / `trader-memory-core`)**: Mencatat alasan entry, hasil `R-multiple`, dan catatan evaluasi setiap kali posisi ditutup.

## Menjalankan di Linux

```bash
cd /home/anas/projects/crypto-trading-bot
./start.sh
```

Lalu buka di browser Linux: **http://localhost:5173**

## Setup Laporan Telegram (Opsional)

1. Buat bot di Telegram lewat `@BotFather` (`/newbot`) untuk mendapatkan `TELEGRAM_BOT_TOKEN`.
2. Dapatkan `TELEGRAM_CHAT_ID` Anda (misal lewat `@userinfobot`).
3. Edit `backend/.env`:
   ```env
   TELEGRAM_BOT_TOKEN=123456:ABC...
   TELEGRAM_CHAT_ID=987654321
   ```
4. Klik tombol **Test Telegram** di dashboard untuk memastikan pesan masuk.

## Verifikasi Manual / Test

- Jalankan unit test backend:
  ```bash
  cd /home/anas/projects/crypto-trading-bot/backend
  .venv/bin/pytest -v
  ```
- Build frontend:
  ```bash
  cd /home/anas/projects/crypto-trading-bot/frontend
  npm run build
  ```
