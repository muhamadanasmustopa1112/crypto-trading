from __future__ import annotations

from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    dry_run: bool = True
    initial_capital_usdt: float = 62.5
    usdt_to_idr_rate: float = 16000.0

    trading_pairs: str = "BTC/USDT,ETH/USDT,SOL/USDT"
    timeframe: str = "15m"
    loop_interval_seconds: int = 60

    # api.binance.com returns HTTP 451 from restricted regions (e.g. US VPS);
    # data-api.binance.vision is Binance's public market-data-only mirror.
    binance_spot_api_url: str = "https://data-api.binance.vision/api/v3"

    risk_per_trade_pct: float = 1.0
    max_open_positions: int = 2
    max_daily_loss_pct: float = 2.0
    losing_streak_limit: int = 2
    cooldown_hours: float = 24.0
    weekly_drawdown_pct: float = 5.0
    monthly_drawdown_pct: float = 8.0

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    # Optional HTTP Basic Auth (isi di VPS agar akses via IP:PORT terlindungi password)
    dashboard_user: str = ""
    dashboard_password: str = ""

    database_path: str = "./data/trading_bot.db"

    @property
    def pairs_list(self) -> List[str]:
        return [p.strip() for p in self.trading_pairs.split(",") if p.strip()]

    @property
    def db_file(self) -> Path:
        path = Path(self.database_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path


settings = Settings()
