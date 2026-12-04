from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

import ccxt
import httpx
import pandas as pd

from app.config import settings

# exchangeInfo is ~18 MB and each new ccxt instance pays for market parsing plus a fresh
# TLS handshake, which made every API request take seconds. Markets are loaded once per
# process (refreshed after the TTL) and each worker thread reuses its own ccxt instance,
# since the sync ccxt/requests session is not guaranteed thread-safe.
_MARKETS_TTL_SECONDS = 6 * 3600
_markets_lock = threading.Lock()
_markets_cache: Optional[Dict[str, Any]] = None
_markets_loaded_at = 0.0
_thread_local = threading.local()


def _new_exchange() -> ccxt.binance:
    exchange = ccxt.binance(
        {
            "enableRateLimit": True,
            "options": {
                "defaultType": "spot",
                # Default also loads futures markets via fapi/dapi, which are geo-blocked too.
                "fetchMarkets": {"types": ["spot"]},
            },
        }
    )
    exchange.urls["api"]["public"] = settings.binance_spot_api_url
    return exchange


class BinancePublicClient:
    """Public market data client for Binance Spot (no API key required)."""

    def __init__(self) -> None:
        exchange = getattr(_thread_local, "exchange", None)
        if exchange is None:
            exchange = _new_exchange()
            _thread_local.exchange = exchange
        self.exchange = exchange

    def _ensure_markets(self) -> None:
        global _markets_cache, _markets_loaded_at
        with _markets_lock:
            if _markets_cache is None or time.time() - _markets_loaded_at >= _MARKETS_TTL_SECONDS:
                self.exchange.load_markets(reload=True)
                _markets_cache = self.exchange.markets
                _markets_loaded_at = time.time()
            elif getattr(self.exchange, "_shared_markets_loaded_at", None) != _markets_loaded_at:
                self.exchange.set_markets(_markets_cache)
            self.exchange._shared_markets_loaded_at = _markets_loaded_at

    def fetch_ohlcv_df(self, symbol: str, timeframe: str = "15m", limit: int = 250) -> pd.DataFrame:
        self._ensure_markets()
        raw = self.exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        if not raw:
            raise ValueError(f"Empty OHLCV returned for {symbol} ({timeframe})")
        df = pd.DataFrame(raw, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        return df

    def fetch_historical_ohlcv_df(
        self,
        symbol: str,
        timeframe: str = "1h",
        days: int = 90,
        max_candles: int = 4000,
    ) -> pd.DataFrame:
        self._ensure_markets()
        tf_ms = int(self.exchange.parse_timeframe(timeframe) * 1000)
        now_ms = int(self.exchange.milliseconds())
        # Add warmup bars (215 bars) before the requested window so EMA200/RSI14 are ready from bar 0
        warmup_ms = 215 * tf_ms
        since_ms = now_ms - int(days * 86_400_000) - warmup_ms

        all_rows: List[List[Any]] = []
        cursor = since_ms
        while len(all_rows) < max_candles:
            batch = self.exchange.fetch_ohlcv(symbol, timeframe=timeframe, since=cursor, limit=1000)
            if not batch:
                break
            all_rows.extend(batch)
            last_ts = int(batch[-1][0])
            if len(batch) < 1000 or last_ts >= now_ms - tf_ms:
                break
            next_cursor = last_ts + tf_ms
            if next_cursor <= cursor:
                break
            cursor = next_cursor

        if not all_rows:
            raise ValueError(f"Empty historical OHLCV returned for {symbol} ({timeframe}, {days}d)")

        df = pd.DataFrame(all_rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        return df

    def fetch_tickers(self, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        self._ensure_markets()
        tickers = self.exchange.fetch_tickers(symbols)
        result: Dict[str, Dict[str, Any]] = {}
        for sym in symbols:
            if sym in tickers and tickers[sym].get("last") is not None:
                result[sym] = {
                    "symbol": sym,
                    "last": float(tickers[sym]["last"]),
                    "percentage": float(tickers[sym].get("percentage") or 0.0),
                    "quoteVolume": float(tickers[sym].get("quoteVolume") or 0.0),
                }
        return result

    def fetch_last_price(self, symbol: str) -> float:
        self._ensure_markets()
        ticker = self.exchange.fetch_ticker(symbol)
        last = ticker.get("last")
        if last is None:
            raise ValueError(f"Missing last price for {symbol}")
        return float(last)


def _to_okx_swap_inst(symbol: str) -> str:
    clean = symbol.replace("/", "").upper()
    if clean.endswith("USDT"):
        return f"{clean[:-4]}-USDT-SWAP"
    return f"{clean}-USDT-SWAP"


def fetch_okx_funding_rates(symbols: Optional[List[str]] = None) -> Dict[str, float]:
    """Fetch latest perpetual swap funding rates from OKX public API (works on US VPS)."""
    targets = symbols or ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    rates: Dict[str, float] = {}
    try:
        with httpx.Client(timeout=8.0) as client:
            for sym in targets:
                inst_id = _to_okx_swap_inst(sym)
                resp = client.get(
                    "https://www.okx.com/api/v5/public/funding-rate",
                    params={"instId": inst_id},
                )
                resp.raise_for_status()
                rows = resp.json().get("data") or []
                if rows and rows[0].get("fundingRate") is not None:
                    rates[sym] = float(rows[0]["fundingRate"])
    except Exception:
        return rates
    return rates


def fetch_perp_open_interest(symbols: Optional[List[str]] = None) -> Dict[str, float]:
    """Best-effort fetch of perpetual Open Interest (USD) via OKX public API."""
    targets = symbols or ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    oi_map: Dict[str, float] = {}
    try:
        with httpx.Client(timeout=8.0) as client:
            for sym in targets:
                inst_id = _to_okx_swap_inst(sym)
                resp = client.get(
                    "https://www.okx.com/api/v5/public/open-interest",
                    params={"instType": "SWAP", "instId": inst_id},
                )
                resp.raise_for_status()
                rows = resp.json().get("data") or []
                if rows and rows[0].get("oiUsd") is not None:
                    oi_map[sym] = float(rows[0]["oiUsd"])
    except Exception:
        return oi_map
    return oi_map


def fetch_binance_funding_rates(symbols: Optional[List[str]] = None) -> Dict[str, float]:
    """Best-effort fetch of perpetual funding rates: Binance fapi first, OKX SWAP fallback."""
    targets = symbols or ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    rates: Dict[str, float] = {}
    try:
        with httpx.Client(timeout=6.0) as client:
            resp = client.get("https://fapi.binance.com/fapi/v1/premiumIndex")
            resp.raise_for_status()
            data = resp.json()
            by_sym = {
                row["symbol"]: float(row["lastFundingRate"])
                for row in data
                if "symbol" in row and "lastFundingRate" in row
            }
            for s in targets:
                if s in by_sym:
                    rates[s] = by_sym[s]
    except Exception:
        rates = {}

    if not rates:
        return fetch_okx_funding_rates(targets)
    return rates
